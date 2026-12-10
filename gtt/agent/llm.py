"""LLM provider interface (#24).

Provider-neutral messages:
  {"role": "user", "text": str}
  {"role": "assistant", "text": str, "tool_calls": [{"id", "name", "args"}], "raw": <provider object>}
  {"role": "tool", "results": [{"id", "name", "result": dict}]}
Providers: GeminiProvider (google-genai), RuleBasedProvider (no LLM, no key: gtt.agent.rules, D-30),
ScriptedProvider (deterministic test double). GTT_LLM_PROVIDER=auto (default) picks Gemini when GEMINI_API_KEY
is set and the rule-based agent otherwise.
Every call has a timeout; HTTP 429/5xx are retried with exponential backoff (NFR-05, NFR-17).
"""
from __future__ import annotations

import json
import random
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from gtt import config


@dataclass
class ToolCall:
    name: str
    args: dict
    id: str | None = None


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None
    usage: dict = field(default_factory=dict)


class LLMError(RuntimeError):
    """Raised when the provider still fails after retries. The agent degrades gracefully (#51)."""


class LLMProvider(Protocol):
    name: str
    model: str

    def generate(self, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse: ...


def server_retry_after(e: Exception) -> float | None:
    """Seconds the server asked us to wait ("Please retry in 52.5s" / RetryInfo retryDelay "52s"), if any."""
    m = re.search(r"retry in ([\d.]+)\s*s|retryDelay['\"]?:\s*['\"]([\d.]+)s", str(e))
    if not m:
        return None
    return float(m.group(1) or m.group(2))


def with_retries(fn: Callable[[], LLMResponse], *, attempts: int = 4, base_delay: float = 0.8,
                 retryable: Callable[[Exception], bool], sleep: Callable[[float], None] = time.sleep,
                 max_wait: float | None = None) -> LLMResponse:
    """Retry with exponential backoff. When the server says how long to wait (429 quota), wait that long, but only
    up to `max_wait` (GTT_LLM_MAX_RETRY_WAIT): a live call would rather degrade than leave a retailer in silence
    for a minute, while an eval run can afford to wait (D-36)."""
    max_wait = config.LLM_MAX_RETRY_WAIT if max_wait is None else max_wait
    last: Exception | None = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            last = e
            if not retryable(e) or i == attempts - 1:
                break
            asked = server_retry_after(e)
            if asked is not None and asked > max_wait:
                break   # waiting that long is worse than degrading gracefully
            sleep(max(asked or 0.0, base_delay * (2 ** i)) + random.uniform(0, 0.25))
    raise LLMError(f"LLM call failed: {last}") from last


class RateLimiter:
    """Spaces requests to at most `rpm` per minute across the process (free-tier quotas, NFR-17). rpm <= 0: off."""

    def __init__(self, rpm: float, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.interval = 60.0 / rpm if rpm and rpm > 0 else 0.0
        self.clock, self.sleep = clock, sleep
        self.next_at = 0.0
        self.lock = threading.Lock()

    def wait(self) -> float:
        if not self.interval:
            return 0.0
        with self.lock:
            now = self.clock()
            delay = max(0.0, self.next_at - now)
            self.next_at = max(now, self.next_at) + self.interval
        if delay:
            self.sleep(delay)
        return delay


LIMITER = RateLimiter(config.LLM_RPM)


class GeminiProvider:
    """Google Gemini through the google-genai SDK with manual function calling."""
    name = "gemini"

    def __init__(self, model: str | None = None, api_key: str | None = None, timeout_s: float = 20.0,
                 temperature: float = 0.3):
        from google import genai
        from google.genai import types
        key = api_key or config.GEMINI_API_KEY
        if not key:
            raise LLMError("GEMINI_API_KEY is not set. Copy .env.example to .env and add the key.")
        self.types = types
        self.model = model or config.LLM_MODEL
        self.temperature = temperature
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=int(timeout_s * 1000)))

    def _contents(self, messages: list[dict]):
        t = self.types
        out = []
        for m in messages:
            if m["role"] == "user":
                out.append(t.Content(role="user", parts=[t.Part(text=m["text"])]))
            elif m["role"] == "assistant":
                if m.get("raw") is not None:
                    out.append(m["raw"])  # keeps thought signatures intact
                else:
                    parts = [t.Part(text=m["text"])] if m.get("text") else []
                    parts += [t.Part(function_call=t.FunctionCall(name=c["name"], args=c["args"], id=c.get("id")))
                              for c in m.get("tool_calls", [])]
                    out.append(t.Content(role="model", parts=parts))
            elif m["role"] == "tool":
                out.append(t.Content(role="tool", parts=[
                    t.Part(function_response=t.FunctionResponse(name=r["name"], id=r.get("id"),
                                                                response={"result": r["result"]}))
                    for r in m["results"]]))
        return out

    def generate(self, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        t = self.types
        decls = [t.FunctionDeclaration(name=x["name"], description=x["description"],
                                       parameters_json_schema=x["parameters"]) for x in tools]
        cfg = t.GenerateContentConfig(
            system_instruction=system, temperature=self.temperature,
            tools=[t.Tool(function_declarations=decls)] if decls else None,
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True))

        def call() -> LLMResponse:
            LIMITER.wait()
            resp = self.client.models.generate_content(model=self.model, contents=self._contents(messages),
                                                       config=cfg)
            cand = resp.candidates[0] if resp.candidates else None
            calls = [ToolCall(name=fc.name, args=dict(fc.args or {}), id=fc.id) for fc in (resp.function_calls or [])]
            text = "".join(p.text for p in (cand.content.parts if cand and cand.content and cand.content.parts else [])
                           if getattr(p, "text", None) and not getattr(p, "thought", False))
            um = resp.usage_metadata
            usage = {"input_tokens": getattr(um, "prompt_token_count", 0) or 0,
                     "output_tokens": getattr(um, "candidates_token_count", 0) or 0} if um else {}
            return LLMResponse(text=text.strip(), tool_calls=calls, raw=cand.content if cand else None, usage=usage)

        return with_retries(call, retryable=is_retryable)


def is_retryable(e: Exception) -> bool:
    """Transient failures worth another try: rate limits, server errors, timeouts, and network blips such as a
    failed DNS lookup or a reset connection (found in the Gemini spike, D-36). Auth and bad-request errors are not."""
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    if code in (408, 429, 500, 502, 503, 504):
        return True
    if isinstance(code, int):
        return False   # 400/401/403/404: retrying cannot help
    text, name = str(e).lower(), type(e).__name__.lower()
    network = ("getaddrinfo", "name resolution", "connection reset", "connection aborted", "connection refused",
               "remote end closed", "temporarily unavailable", "network is unreachable", "timed out",
               "forcibly closed", "server disconnected")
    try:
        import httpx
        if isinstance(e, httpx.TransportError):   # ReadError, ConnectError, timeouts, protocol errors
            return True
    except ImportError:  # pragma: no cover
        pass
    return "timeout" in name or "connect" in name or isinstance(e, ConnectionError) or any(s in text for s in network)


class ScriptedProvider:
    """Deterministic stand-in: each turn returns the next scripted LLMResponse (or a callable producing one)."""
    name = "scripted"
    model = "scripted"

    def __init__(self, script: list[LLMResponse | Callable[[str, list[dict]], LLMResponse]]):
        self.script = list(script)
        self.calls: list[dict] = []

    def generate(self, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        self.calls.append({"system": system, "messages": list(messages), "tools": [t["name"] for t in tools]})
        if not self.script:
            return LLMResponse(text="(script exhausted)")
        step = self.script.pop(0)
        return step(system, messages) if callable(step) else step


class FaultInjectingProvider:
    """Wraps a provider and fails on purpose (GTT_FAULT=llm, optionally after N good calls) for resilience tests (#51)."""

    def __init__(self, inner: LLMProvider, after_calls: int = 0):
        self.inner, self.after, self.n = inner, after_calls, 0
        self.name, self.model = f"{inner.name}+fault", inner.model

    def generate(self, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        self.n += 1
        if self.n > self.after:
            raise LLMError("Injected fault: LLM unavailable (GTT_FAULT=llm)")
        return self.inner.generate(system, messages, tools)

    def for_session(self, session) -> "FaultInjectingProvider":
        bind = getattr(self.inner, "for_session", None)
        if bind is None:
            return self
        wrapped = FaultInjectingProvider(bind(session), self.after)
        return wrapped


class ProviderHTTPError(RuntimeError):
    """An HTTP error from an OpenAI-compatible API, carrying the status code for is_retryable()."""

    def __init__(self, code: int, body: str, retry_after: str | None = None):
        hint = f" Please retry in {retry_after}s." if retry_after and retry_after.replace(".", "").isdigit() else ""
        super().__init__(f"HTTP {code}: {body[:500]}{hint}")
        self.code = code


class OpenCodeProvider:
    """DeepSeek V4.1 Flash through OpenCode Zen's OpenAI-compatible chat-completions API (D-39).

    Strictly this one model: the user chose it, and the eval results and cost model are measured against it, so a
    stray GTT_LLM_MODEL can never silently switch the agent to something else. Tool calling uses the standard
    OpenAI format; assistant messages are replayed exactly as returned (including any reasoning_content), so a
    thinking model keeps its context between tool rounds."""
    name = "opencode"
    MODEL = "deepseek-v4.1-flash"

    USER_AGENT = "gt-telecalling-agent/0.1 (+https://github.com/murthymetta2002/general_trade_telecalling)"

    def __init__(self, api_key: str | None = None, base_url: str | None = None, timeout_s: float = 30.0,
                 temperature: float = 0.3, model: str | None = None, transport=None, session_id: str | None = None):
        import httpx
        if model and model != self.MODEL:
            raise LLMError(f"The OpenCode provider runs only {self.MODEL!r}; got {model!r} (D-39).")
        key = api_key or config.OPENCODE_API_KEY
        if not key:
            raise LLMError("OPENCODE_API_KEY is not set. Add it to .env (never to .env.example).")
        self._args = dict(api_key=key, base_url=base_url, timeout_s=timeout_s, temperature=temperature,
                          transport=transport)
        self.model = self.MODEL
        self.temperature = temperature
        self.url = (base_url or config.OPENCODE_BASE_URL).rstrip("/") + "/chat/completions"
        # OpenCode asks clients to identify themselves and to send one stable session id per conversation
        # (x-opencode-session) for routing and prompt caching; the Go endpoint refuses requests without it (D-40).
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": self.USER_AGENT}
        if session_id:
            headers["x-opencode-session"] = session_id
        self.http = httpx.Client(timeout=timeout_s, transport=transport, headers=headers)

    def for_session(self, session) -> "OpenCodeProvider":
        """One provider per call, carrying that call's id as its session id."""
        return OpenCodeProvider(**self._args, session_id=session.call_id)

    @staticmethod
    def _messages(system: str, messages: list[dict]) -> list[dict]:
        out: list[dict] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                out.append({"role": "user", "content": m["text"]})
            elif m["role"] == "assistant":
                if isinstance(m.get("raw"), dict):
                    out.append(m["raw"])   # exactly as the model returned it
                else:
                    msg: dict = {"role": "assistant", "content": m.get("text") or None}
                    if m.get("tool_calls"):
                        msg["tool_calls"] = [{"id": c.get("id") or f"call_{i}", "type": "function",
                                              "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                                             for i, c in enumerate(m["tool_calls"])]
                    out.append(msg)
            elif m["role"] == "tool":
                for r in m["results"]:
                    out.append({"role": "tool", "tool_call_id": r.get("id") or "", "name": r["name"],
                                "content": json.dumps(r["result"], ensure_ascii=False, default=str)})
        return out

    def generate(self, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        body = {"model": self.model, "temperature": self.temperature,
                "messages": self._messages(system, messages)}
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                               "parameters": t["parameters"]}} for t in tools]

        def call() -> LLMResponse:
            LIMITER.wait()
            r = self.http.post(self.url, json=body)
            if r.status_code >= 400:
                raise ProviderHTTPError(r.status_code, r.text, r.headers.get("retry-after"))
            data = r.json()
            msg = (data.get("choices") or [{}])[0].get("message") or {}
            calls = []
            for c in msg.get("tool_calls") or []:
                fn = c.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {"__unparsed_arguments__": fn.get("arguments")}   # the tool reports BAD_ARGUMENTS
                calls.append(ToolCall(name=fn.get("name", ""), args=args if isinstance(args, dict) else {},
                                      id=c.get("id")))
            raw = {k: v for k, v in msg.items() if v is not None and k in ("role", "content", "tool_calls",
                                                                            "reasoning_content")}
            raw.setdefault("role", "assistant")
            u = data.get("usage") or {}
            return LLMResponse(text=(msg.get("content") or "").strip(), tool_calls=calls, raw=raw,
                               usage={"input_tokens": u.get("prompt_tokens", 0) or 0,
                                      "output_tokens": u.get("completion_tokens", 0) or 0})

        return with_retries(call, retryable=is_retryable)


def resolve_provider_name(name: str | None = None) -> str:
    """auto -> opencode (DeepSeek V4.1 Flash) when OPENCODE_API_KEY is set, else rules (no key at all).
    Gemini runs only when explicitly selected (GTT_LLM_PROVIDER=gemini): never picked automatically (D-39)."""
    name = (name or config.LLM_PROVIDER or "auto").strip().lower()
    if name == "auto":
        return "opencode" if config.OPENCODE_API_KEY else "rules"
    return name


def get_provider(name: str | None = None) -> LLMProvider:
    import os
    name = resolve_provider_name(name)
    if name == "opencode":
        provider: LLMProvider = OpenCodeProvider()
    elif name == "gemini":
        provider = GeminiProvider()
    elif name == "rules":
        from gtt.agent.rules import RuleBasedProvider
        provider = RuleBasedProvider()
    else:
        raise LLMError(f"Unknown LLM provider {name!r}")
    fault = os.getenv("GTT_FAULT", "")
    if fault.startswith("llm"):
        after = int(fault.split(":")[1]) if ":" in fault else 0
        provider = FaultInjectingProvider(provider, after)
    return provider
