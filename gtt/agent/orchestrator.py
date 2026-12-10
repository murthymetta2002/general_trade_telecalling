"""Conversation loop (#24): LLM <-> tools, one CallSession per call.

    agent = Agent(session, provider)
    agent.start()            -> the agent's opening line (outbound: the agent speaks first)
    agent.respond("haan")    -> the agent's next line, after running any tool calls

If the LLM keeps failing (timeouts, rate limits after retries), the agent degrades gracefully: it apologises
in the retailer's language, books a TECH_FAILURE callback, keeps the cart unconfirmed and ends (#51).
"""
from __future__ import annotations

import time

from gtt import config
from gtt.agent.llm import LLMError, LLMProvider
from gtt.agent.prompt import PROMPT_VERSION, system_prompt
from gtt.agent.session import CallSession
from gtt.brain.rules import rules
from gtt.agent.tools import end_call, run_tool, tool_schemas
from gtt.store import Event

MAX_TOOL_ROUNDS = 8
OPENING_CUE = "(The retailer has picked up the phone and said hello. Start the call.)"

GOODBYE_NO_CALLBACK = {   # a technical failure after a do-not-call or wrong-person outcome: close, promise nothing
    "Hindi": "Theek hai, aapki baat note kar li hai. Dhanyavaad.",
    "English": "Understood, that is noted. Thank you.",
    "Tamil": "Sari, ungal vishayam padhivu seiyyappattadhu. Nandri.",
    "Telugu": "Sare, mee maata namodu chesanu. Dhanyavaadalu.",
    "Kannada": "Sari, nimma maatu daakhalisalaagide. Dhanyavaada.",
    "Malayalam": "Sheri, ningal paranjathu rekhappeduthi. Nanni.",
    "Marathi": "Theek aahe, tumchi goshta nondavli aahe. Dhanyavaad.",
    "Gujarati": "Saru, tamari vaat nondhi lidhi chhe. Aabhaar.",
    "Bengali": "Thik achhe, apnar kotha likhe rakhlam. Dhonnobad.",
    "Odia": "Thik achhi, apananka kotha lekhi neli. Dhanyabaad.",
    "Assamese": "Thik ase, apunar kotha likhi lolo. Dhonyobad.",
}
GOODBYE_AFTER_ORDER = {
    "Hindi": "Aapka order ho gaya hai. Dhanyavaad, namaste!",
    "English": "Your order is placed. Thank you, goodbye!",
}
APOLOGY = {
    "Hindi": "Maaf kijiye, abhi technical dikkat aa rahi hai. Hum aapko thodi der mein dobara call karenge. Dhanyavaad.",
    "English": "Sorry, we are having a technical problem. We will call you back shortly. Thank you.",
    "Tamil": "Mannikkavum, ippodhu technical problem irukku. Konjam neram kazhithu meendum call seigirom. Nandri.",
    "Telugu": "Kshaminchandi, technical samasya undi. Konchem sepatlo malli call chestamu. Dhanyavaadalu.",
    "Kannada": "Kshamisi, technical samasye ide. Swalpa samayadalli matte call maadutteve. Dhanyavaadagalu.",
    "Malayalam": "Kshamikkanam, technical prashnam undu. Kurachu kazhinju veendum vilikkaam. Nanni.",
    "Marathi": "Maaf kara, technical adchan aahe. Thodya veLane parat call karu. Dhanyavaad.",
    "Gujarati": "Maaf karjo, technical takleef chhe. Thodi vaar maa pachho call karishu. Aabhaar.",
    "Bengali": "Dukkhito, ekhon technical somossa hocche. Kichhukkhon pore abar call korbo. Dhonnobad.",
    "Odia": "Khyama karibe, technical samasya achhi. Kichhi samaya pare punarbar call karibu. Dhanyabaad.",
    "Assamese": "Khyoma koribo, technical xomoxya hoise. Olop pisot aako call korim. Dhonyobad.",
}


class Agent:
    def __init__(self, session: CallSession, provider: LLMProvider):
        self.s = session
        bind = getattr(provider, "for_session", None)
        self.llm = bind(session) if bind else provider   # per-call state (rule-based provider, D-30)
        self.messages: list[dict] = []
        self.s.log("agent_config", provider=provider.name, model=provider.model, prompt_version=PROMPT_VERSION)

    def start(self) -> str:
        return self._turn(OPENING_CUE, record_user=False)

    def respond(self, user_text: str, asr_confidence: float | None = None) -> str:
        """One retailer turn. `asr_confidence` comes from the STT (voice); in text mode a turn containing
        "[unclear]" is treated as low confidence so CS18 can be exercised without audio (#35)."""
        if self.s.ended:
            return ""
        if asr_confidence is None and "[unclear]" in user_text.lower():
            asr_confidence = rules()["asr"]["unclear_marker_confidence"]
        self.s.asr_confidence = asr_confidence
        return self._turn(user_text)

    def _turn(self, user_text: str, record_user: bool = True) -> str:
        if record_user:
            extra = {} if self.s.asr_confidence is None else {"asr_confidence": self.s.asr_confidence}
            self.s.say("retailer", user_text, **extra)
            self.s.last_user_text = user_text
        self.messages.append({"role": "user", "text": user_text})
        t0 = time.perf_counter()
        for _ in range(MAX_TOOL_ROUNDS):
            try:
                resp = self.llm.generate(system_prompt(self.s), self.messages, tool_schemas())
            except LLMError as e:
                return self._degrade(str(e))
            except Exception as e:  # noqa: BLE001 - unexpected provider/SDK error: degrade, never crash (#51)
                return self._degrade(f"{type(e).__name__}: {e}")
            self.s.usage["llm_calls"] += 1
            for k in ("input_tokens", "output_tokens"):
                self.s.usage[k] += resp.usage.get(k, 0)
            self.messages.append({"role": "assistant", "text": resp.text, "raw": resp.raw,
                                  "tool_calls": [{"id": c.id, "name": c.name, "args": c.args}
                                                 for c in resp.tool_calls]})
            if not resp.tool_calls:
                text = resp.text or "..."
                self.s.say("agent", text)
                self.s.log("latency", stage="llm_turn_total_ms", ms=round((time.perf_counter() - t0) * 1000))
                if self.s.ended:   # final totals, including the goodbye after end_call (NFR-13)
                    self.s.log("usage", **self.s.usage, **self.s.speech)
                return text
            results = [{"id": c.id, "name": c.name, "result": run_tool(self.s, c.name, c.args)}
                       for c in resp.tool_calls]
            self.messages.append({"role": "tool", "results": results})
            if resp.text and self.s.ended:
                self.s.say("agent", resp.text)
                return resp.text
        text = "Ek second, main aapko dobara confirm karta hoon." if self.s.language == "Hindi" \
            else "One moment, let me confirm that again."
        self.s.say("agent", text)
        return text

    def _degrade(self, error: str) -> str:
        self.s.log("llm_failure", error=error)
        if self.s.outcome in ("DO_NOT_CALL", "WRONG_PERSON"):
            # Never promise a call back to someone who asked not to be called, or who isn't the retailer: no
            # CALLBACK event, no "we will call you again" (found in the DeepSeek run, CS16).
            self.s.store.add_event(Event(call_id=self.s.call_id, retailer_id=self.s.retailer_id, type="TECH_FAILURE",
                                         priority="LOW", summary=f"LLM unavailable after {self.s.outcome}: "
                                                                 f"{error[:160]}"))
            end_call(self.s, self.s.outcome)
            text = GOODBYE_NO_CALLBACK.get(self.s.language, GOODBYE_NO_CALLBACK["English"])
            self.s.say("agent", text)
            return text
        if self.s.order is None and self.s.cart.status != "CONFIRMED":
            self.s.store.add_event(Event(call_id=self.s.call_id, retailer_id=self.s.retailer_id, type="TECH_FAILURE",
                                         priority="MEDIUM", summary=f"LLM unavailable: {error[:200]}"))
            self.s.store.add_event(Event(call_id=self.s.call_id, retailer_id=self.s.retailer_id, type="CALLBACK",
                                         priority="MEDIUM", summary="Technical failure during call",
                                         payload={"reason": "TECH_FAILURE", "date": config.REFERENCE_DATE.isoformat(),
                                                  "time": None}))
            self.s.outcome = "TECH_FAILURE"
            end_call(self.s, "TECH_FAILURE")
        else:   # the order is already placed: keep ORDER_PLACED, book no failure or callback, say goodbye
            end_call(self.s, "ORDER_PLACED")
            text = GOODBYE_AFTER_ORDER.get(self.s.language, GOODBYE_AFTER_ORDER["English"])
            self.s.say("agent", text)
            return text
        text = APOLOGY.get(self.s.language, APOLOGY["English"])
        self.s.say("agent", text)
        return text
