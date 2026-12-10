"""Rule-based dialogue manager (#56, #58, #59): the sales call with no LLM and no API key.

`RuleBasedProvider` implements the LLMProvider interface, so the Agent, the guarded tools, logging, metrics, the
console, the CLI and the eval harness run unchanged (D-30). Every state change still goes through the tools,
which enforce the business rules (D-02); this module only decides which tool to call and what to say.

How a turn runs: `generate()` receives the conversation. On a new retailer message it starts `_turn()`, a
generator that yields tool calls (the Agent executes them and sends the results back in the next
`generate()`), and finally returns the text to speak.

Call flow: GREET -> ASK_TIME -> STOCK -> ORDER -> READ_BACK -> confirmed. `pending` remembers the question the
agent just asked (which SKU in an ambiguous request, the alternative it offered, the quantity it asked the
retailer to repeat, ...), so a bare "haan" or "200 ml wali" is read as an answer to that question.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Generator

from gtt import config
from gtt.agent.llm import LLMResponse, ToolCall
from gtt.agent.rules.nlg import say, when
from gtt.agent.rules.nlu import ORDER_VERBS, Analysis, _find_sizes, _norm, _shelf, analyse, has_any, normalise
from gtt.orders.understand import interpret

WRONG_PERSON = ["padosi", "neighbour", "neighbor", "wrong number", "galat number", "not the owner", "koi aur",
                "customer hoon", "nahi hai yeh", "yeh nahi", "पड़ोसी", "गलत नंबर"]
STAFF = ["main hi", "main hoon", "bol raha", "bol rahi", "speaking", "staff", "maalik", "malik", "owner", "this is",
         "haan ji", "ji haan", "yes", "haan", "हाँ", "मैं ही"]
MAX_MISUNDERSTOOD = 3

Turn = Generator[list[ToolCall], list[dict], str]


@dataclass
class DialogueState:
    phase: str = "GREET"
    pending: dict | None = None
    focus_sku: str | None = None              # the product being discussed (bare quantities refer to it)
    last: tuple[str, dict] | None = None      # last question asked, re-asked after a language switch or "robot?"
    recs: list[dict] = field(default_factory=list)
    refusals: int = 0
    objection_answered: bool = False
    complaint_logged: bool = False
    delivery_logged: bool = False
    insight_logged: bool = False
    identity_asks: int = 0
    misunderstood: int = 0
    unclear_count: int = 0
    english_streak: int = 0
    nudge: list[dict] = field(default_factory=list)
    cs: dict | None = None   # the cross-sell add_item attached to the first add (D-52)   # more usual items to name at the next "anything else?" (#53)


class RuleBasedProvider:
    """Deterministic, keyword-driven agent. One instance per call (`for_session`)."""
    name = "rules"
    model = "rules-v1"

    def __init__(self, session=None):
        self.s = session
        self.st = DialogueState()
        self._gen: Turn | None = None
        self._ids = 0

    def for_session(self, session) -> "RuleBasedProvider":
        return RuleBasedProvider(session)

    # ------------------------------------------------------------------ LLMProvider
    def generate(self, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        if self.s is None:
            raise RuntimeError("RuleBasedProvider needs a session: the Agent binds it with for_session()")
        last = messages[-1]
        try:
            if last["role"] == "user":
                self._gen = self._turn(last["text"])
                step = next(self._gen)
            else:
                step = self._gen.send(last["results"])
        except StopIteration as done:
            return LLMResponse(text=done.value or "")
        calls = []
        for name, args in step:
            self._ids += 1
            calls.append(ToolCall(name=name, args=args, id=f"r{self._ids}"))
        return LLMResponse(tool_calls=calls)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def call(name: str, **args):
        results = yield [(name, args)]
        return results[0]["result"]

    def _render(self, parts: list[tuple[str, dict]]) -> str:
        lang = self.s.language
        st = self.st
        # #53: the first "anything else?" after the tool flagged a small order names more usual items instead
        if st.nudge and parts and parts[-1][0] in ("more", "declined") and (st.pending or {}).get("kind") == "more":
            parts = parts[:-1] + [("more_usual", {"items": [{"product": x["product"], "qty": x["suggested_qty"]}
                                                            for x in st.nudge]})]
            st.pending, st.nudge = {"kind": "usual", "items": st.nudge}, []
        for key, kw in reversed(parts):  # remember the question so it can be re-asked
            if key not in ("switched", "didnt_get", "robot", "out_of_scope", "added", "changed", "info_one",
                           "info_sizes"):
                self.st.last = (key, kw)
                break
        return " ".join(say(lang, k, **self._localise(kw)) for k, kw in parts)

    def _localise(self, kw: dict) -> dict:
        """Item lists are kept as data and formatted in the current language, so a re-asked question after a
        language switch is fully in the new language."""
        out = dict(kw)
        for key in ("items", "lines"):
            if isinstance(out.get(key), list):
                out[key] = ", ".join(say(self.s.language, "line", product=x["product"], qty=x["qty"]) for x in out[key])
        return out

    def _name(self, sku: str) -> str:
        return self.s.repo.get_product(sku).display_name

    def _last_qty(self, sku: str) -> int | None:
        return next((h.last_qty for h in self.s.repo.get_history(self.s.retailer_id) if h.sku_id == sku), None)

    @staticmethod
    def _items(added: list[dict]) -> list[dict]:
        return [{"product": a["product"], "qty": a["qty"]} for a in added]

    def _end(self, outcome: str = ""):
        yield from self.call("end_call", outcome=outcome)

    def _address(self) -> dict:
        from gtt.brain.brief import build_brief
        b = build_brief(self.s.repo, self.s.retailer_id, "public")
        return {"address": b.address_as, "shop": b.retailer_name}

    # ------------------------------------------------------------------ the turn
    def _turn(self, text: str) -> Turn:
        st, s = self.st, self.s
        if text.startswith("(The retailer has picked up"):
            st.phase = "GREET"
            return self._render([("greet", self._address())])
        a = analyse(text, s.language, config.REFERENCE_DATE, set(s.cart.lines))
        parts: list[tuple[str, dict]] = []

        # English turns count up, Hindi/Indic turns reset, short neutral turns ("Yes", "Bas") leave it as is
        st.english_streak = st.english_streak + 1 if a.english else 0 if a.indic else st.english_streak
        if not a.language and s.language != "English" and (st.english_streak >= 2 or a.clearly_english):
            a.language = "English"  # two plain-English turns in a row: mirror the retailer (FR-03)
            a.intents.add("LANGUAGE")
        if a.language:
            yield from self.call("set_language", language=a.language)
            parts.append(("switched", {}))
            others = a.intents - {"LANGUAGE", "YES", "NO"}
            if a.language_explicit and not others and st.last:   # "let's talk in English": re-ask in English
                return self._render(parts + [st.last])

        if a.has("DNC"):
            yield from self.call("mark_do_not_call", reason=text)
            yield from self._end("DO_NOT_CALL")
            return self._render(parts + [("dnc", {})])

        if st.phase == "GREET":
            reply = yield from self._greet(a, text)
            if reply is not None:
                return self._render(parts + reply)

        reply = yield from self._main(a, text)
        return self._render(parts + reply)

    # ------------------------------------------------------------------ GREET: who picked up?
    def _greet(self, a: Analysis, text: str):
        st, t = self.st, a.norm
        if a.has("ROBOT"):
            return [("robot", {}), ("reask_identity", self._address())]
        # "Not now / busy / call later / I want a person" are answers to the call, not to "is this the shop?":
        # handle them in the main flow (callback etc.). Only a bare "no" (or "wrong number") means wrong person.
        if not has_any(t, WRONG_PERSON) and (a.has("BUSY", "CALLBACK", "HUMAN", "NOT_INTERESTED") or a.time or a.date):
            return None
        wrong = has_any(t, WRONG_PERSON) or (a.no and not has_any(t, STAFF))
        if wrong:
            yield from self.call("verify_identity", is_retailer=False, note=text)
            yield from self._end("WRONG_PERSON")
            return [("wrong_person", {})]
        if a.has("YES") or has_any(t, STAFF):
            yield from self.call("verify_identity", is_retailer=True, note=text)
            st.phase = "ASK_TIME"
            actionable = a.intents - {"YES", "NO", "LANGUAGE"}
            if not actionable:
                return [("ask_time", {})]
            return None  # they already said something else ("haan, Parachute ke 10"): handle it now
        if a.has("BUSY", "CALLBACK", "HUMAN"):
            return None
        st.identity_asks += 1
        if st.identity_asks >= MAX_MISUNDERSTOOD:
            yield from self._end("IDENTITY_UNCONFIRMED")
            return [("no_order_close", {})]
        return [("didnt_get", {}), ("reask_identity", self._address())]

    # ------------------------------------------------------------------ everything after identity
    def _main(self, a: Analysis, text: str):
        st, s = self.st, self.s
        pend = st.pending or {}
        kind = pend.get("kind")

        if a.has("UNCLEAR"):
            st.unclear_count += 1
            r = yield from self.call("report_signal", signal="LOW_ASR_CONFIDENCE", detail=kind or "item")
            if r.get("action") == "ASK_AGAIN":
                return [("unclear", {})]
            st.pending = None
            return [("clar_failed", {})]

        if a.has("HUMAN"):
            yield from self.call("escalate_to_human", reason=text)
            if a.time or (a.date and a.date > config.REFERENCE_DATE):
                return (yield from self._book(a, "Retailer asked for a sales representative"))
            st.pending = {"kind": "callback_time", "reason": "Retailer asked for a sales representative"}
            return [("human", {})]

        if kind == "callback_time" and (a.time or a.date or not a.has("ITEM")):
            return (yield from self._book(a, pend["reason"], busy=pend.get("busy", False)))

        if a.has("ROBOT"):
            return [("robot", {})] + ([st.last] if st.last else [])

        if a.has("CALLBACK") or (a.has("BUSY") and not a.has("ITEM")):
            busy = a.has("BUSY")
            if a.time or a.date:
                return (yield from self._book(a, "Retailer asked to be called back" + (" (busy)" if busy else ""),
                                              busy=busy))
            st.pending = {"kind": "callback_time", "reason": "Retailer busy, asked for a callback", "busy": busy}
            return [("ask_callback_time", {})]

        if a.has("COMPLAINT") and not st.complaint_logged:
            st.complaint_logged = True
            yield from self.call("log_complaint", details=text)
            if not (a.has("ITEM") and has_any(a.norm, ORDER_VERBS)):
                st.pending = {"kind": "want_order"}
                return [("complaint", {})]

        if a.has("DELIVERY") and not st.delivery_logged:
            st.delivery_logged = st.objection_answered = True
            yield from self.call("report_signal", signal="DELIVERY_ISSUE", detail=text)
            st.pending = {"kind": "want_order"}
            return [("delivery", {})]

        if a.has("CREDIT"):
            st.objection_answered = True
            yield from self.call("report_signal", signal="CREDIT_OR_SCHEME", detail=text)
            st.pending = {"kind": "offer_human"}
            return [("credit", {})]

        if a.has("DISCOUNT"):
            yield from self.call("report_signal", signal="DISCOUNT_REQUEST", detail=text)
            st.objection_answered = True
            line = self._first_line(a)
            if line:
                st.focus_sku = line.sku_id
                qty = line.qty or self._last_qty(line.sku_id) or 1
                st.pending = {"kind": "suggest", "sku": line.sku_id, "qty": qty}
                p = s.repo.get_product(line.sku_id)
                return [("discount", {"price": _num(p.billing_price_inr), "product": p.display_name, "qty": qty})]
            st.pending = {"kind": "want_order"}
            return [("discount_noqty", {})]

        if a.has("COMPETITOR"):
            if not st.insight_logged:
                st.insight_logged = True
                yield from self.call("log_market_insight", insight=text)
            if st.objection_answered or (a.has("NOT_INTERESTED") and st.refusals):
                return (yield from self._final_refusal(text))
            st.objection_answered = True
            st.pending = {"kind": "want_order"}
            return [("competitor", {})]

        if a.has("PRICE_OBJECTION") and a.products:
            line = self._first_line(a)
            if line:
                r = yield from self.call("get_product_info", query=line.text)
                info = (r.get("products") or [{}])[0] if r.get("ok") else {}
                if info:
                    st.objection_answered = True
                    st.focus_sku = info["sku_id"]
                    st.pending = {"kind": "suggest", "sku": info["sku_id"], "qty": None}
                    return [("price_objection", {"product": info["product"], "price": _num(info["your_price_inr"]),
                                                 "mrp": _num(info["mrp_inr"])})]

        if a.has("SLOW_MOVING"):
            st.pending = {"kind": "more"}
            return [("slow_moving", {})]

        if a.has("OUT_OF_SCOPE"):
            yield from self.call("report_signal", signal="OUT_OF_SCOPE", detail=text)
            return [("out_of_scope", {})] + ([st.last] if st.last else [("more", {})])

        if a.has("OTHER_BRAND"):
            yield from self.call("get_product_info", query=text)   # refuses: not a Marico product
            return [("not_found", {})] + ([st.last] if st.last else [])

        if a.has("PRODUCT_QUESTION"):
            return (yield from self._answer_product(a, text))

        if a.has("REMOVE") and s.cart.lines:
            reply = yield from self._remove(a)
            if reply is not None:
                return reply

        if a.has("CORRECTION") and s.cart.lines:
            reply = yield from self._correct(a)
            if reply is not None:
                return reply

        # an answer to the question the agent just asked
        if kind in ("unit", "qty", "ambiguous", "reconfirm", "exceeds", "alt", "suggest", "cross_sell", "stock_q",
                    "usual") \
                and not (a.products and a.has("ITEM") and kind not in ("ambiguous",)):
            reply = yield from self._answer_pending(a, text, pend)
            if reply is not None:
                return reply

        if a.has("ITEM"):
            return (yield from self._add_items(a))

        if a.has("SHELF"):
            return (yield from self._shelf_stock(a, text))

        if kind in ("want_order", "offer_human", "callback_offer", "more"):
            reply = yield from self._answer_yes_no(a, text, kind)
            if reply is not None:
                return reply

        if st.phase == "READ_BACK":
            return (yield from self._read_back_reply(a, text))

        if a.has("NOT_INTERESTED") or (a.no and st.phase in ("ASK_TIME", "STOCK") and not a.has("DONE")):
            return (yield from self._refusal(a, text))

        if a.has("DONE") or (a.no and st.phase == "ORDER"):
            return (yield from self._finish_order())

        if st.phase == "ASK_TIME" and a.yes:
            return (yield from self._open_order())

        if a.products and a.item_clauses:   # a bare product name ("Parachute 500 ml"): ask how many
            return (yield from self._add_items(a))

        st.misunderstood += 1
        if st.misunderstood >= MAX_MISUNDERSTOOD:
            yield from self.call("schedule_callback", reason="Could not understand the retailer on this call")
            yield from self._end("CALLBACK")
            return [("callback_window", {})]
        return [("didnt_get", {})] + ([st.last] if st.last else [("more", {})])

    # ------------------------------------------------------------------ flows
    def _open_order(self):
        """After 'do you have two minutes?' -> yes: ask about stock of the top due item."""
        st = self.st
        st.phase = "STOCK"
        r = yield from self.call("get_recommendations")
        st.recs = r.get("items", []) if r.get("ok") else []
        if not st.recs:
            st.pending = {"kind": "more"}
            return [("ask_need", {})]
        top = st.recs[0]
        st.focus_sku = top["sku_id"]
        st.pending = {"kind": "stock_q", "sku": top["sku_id"], "qty": top["suggested_qty"]}
        if top.get("last_qty"):
            return [("ask_stock", {"product": top["product"], "last": top["last_qty"]})]
        return [("suggest", {"product": top["product"], "qty": top["suggested_qty"]})]

    def _shelf_stock(self, a: Analysis, text: str, sku: str | None = None):
        st = self.st
        line = self._first_line(a)
        sku = (line.sku_id if line else None) or sku or st.focus_sku
        if not sku:
            st.pending = {"kind": "more"}
            return [("ask_need", {})]
        level, units = a.shelf_level, a.shelf_units
        if level is None and units is None:
            level, units = _shelf(a.norm)
        r = yield from self.call("note_shelf_stock", product=self._name(sku), units=units,
                                 level=level if level in ("out", "low", "ok", "enough") else None)
        st.focus_sku = sku
        q = (r.get("suggestion") or {}).get("suggested_qty") if r.get("ok") else None
        if not q or level == "enough":
            nxt = next((x for x in st.recs if x["sku_id"] != sku and x["suggested_qty"] > 0), None)
            if nxt and level == "enough":
                st.focus_sku = nxt["sku_id"]
                st.pending = {"kind": "suggest", "sku": nxt["sku_id"], "qty": nxt["suggested_qty"]}
                return [("suggest", {"product": nxt["product"], "qty": nxt["suggested_qty"]})]
            st.pending = {"kind": "more"}
            return [("more", {})]
        st.pending = {"kind": "suggest", "sku": sku, "qty": q}
        last = self._last_qty(sku)
        if last:
            return [("suggest_last", {"product": self._name(sku), "qty": q, "last": last})]
        return [("suggest", {"product": self._name(sku), "qty": q})]

    def _add_items(self, a: Analysis):
        st, s = self.st, self.s
        if st.phase in ("ASK_TIME", "STOCK"):
            st.phase = "ORDER"
        if a.has("SHELF") and a.shelf_level:
            line = self._first_line(a)
            if line:
                yield from self.call("note_shelf_stock", product=self._name(line.sku_id), units=a.shelf_units,
                                     level=a.shelf_level)
        added: list[dict] = []
        for clause in a.item_clauses:
            c = analyse(clause, s.language, config.REFERENCE_DATE)
            in_cart = self._cart_sku(clause) if c.quantity else None
            if in_cart:
                was_read_back = st.phase == "READ_BACK"
                r = yield from self.call("update_item", quantity=int(c.quantity), sku_id=in_cart)
                if not r.get("ok"):
                    return self._tool_error({**r, "sku_id": r.get("sku_id", in_cart)}, added)
                st.focus_sku = in_cart
                if was_read_back:
                    return (yield from self._finish_order(prefix=[("changed", {})]))
                added.append({"sku_id": in_cart, "product": self._name(in_cart), "qty": int(c.quantity)})
                continue
            if not c.products and not _has_size(clause) and c.quantity and st.focus_sku:
                r = yield from self.call("add_item", product=self._name(st.focus_sku), quantity=c.quantity,
                                         sku_id=st.focus_sku)
            else:
                r = yield from self.call("add_item", product=clause)
            if not r.get("ok"):
                reply = self._tool_error(r, added)
                if reply is not None:
                    return reply
                continue
            added += r["added"]
            st.nudge = r.get("usual_list_also_due") or st.nudge
            st.cs = r.get("cross_sell") or st.cs
            st.focus_sku = r["added"][-1]["sku_id"]
        if not added:
            st.pending = {"kind": "more"}
            return [("which_product", {})]
        return (yield from self._after_add(added))

    def _after_add(self, added: list[dict]):
        st, s = self.st, self.s
        if st.phase == "READ_BACK" or s.cart.read_back_version is not None and st.phase != "ORDER":
            return (yield from self._finish_order(prefix=[("changed", {})]))
        st.phase = "ORDER"
        items = self._items(added)
        cs, st.cs = st.cs, None
        if cs is None and not s.flags.cross_sell_done:
            r = yield from self.call("get_cross_sell")
            cs = r.get("suggestion") if r.get("ok") else None
        if cs:
            st.pending = {"kind": "cross_sell", "sku": cs["sku_id"], "qty": cs["suggested_qty"]}
            return [("cross_sell", {"items": items, "product": cs["display_name"], "qty": cs["suggested_qty"]})]
        st.pending = {"kind": "more"}
        return [("added", {"items": items}), ("more", {})]

    def _add_sku(self, sku: str, qty: int):
        r = yield from self.call("add_item", product=self._name(sku), quantity=int(qty), sku_id=sku)
        if not r.get("ok"):
            return self._tool_error(r, []) or [("didnt_get", {}), ("more", {})]
        self.st.nudge = r.get("usual_list_also_due") or self.st.nudge
        self.st.cs = r.get("cross_sell") or self.st.cs
        self.st.focus_sku = sku
        return (yield from self._after_add(r["added"]))

    def _tool_error(self, r: dict, added: list[dict]) -> list | None:
        """Turn a tool refusal into exactly one question, and remember what it was about."""
        st, err = self.st, r.get("error")
        if st.phase == "READ_BACK":
            st.phase = "ORDER"   # a new question: a later "haan" must not confirm the old read-back
        prefix = [("added", {"items": self._items(added)})] if added else []
        sku = r.get("sku_id")
        name = r.get("product") or (self._name(sku) if sku else "")
        if err == "OUT_OF_STOCK":
            if r.get("alternative_sku_id"):
                st.pending = {"kind": "alt", "sku": r["alternative_sku_id"], "qty": None}
                return prefix + [("oos_alt", {"product": name, "alt": r["alternative"]})]
            st.pending = {"kind": "more"}
            return prefix + [("oos", {"product": name})]
        if err == "EXCEEDS_STOCK":
            st.pending = {"kind": "exceeds", "sku": sku, "qty": r["available"]}
            return prefix + [("exceeds", {"product": name, "available": r["available"]})]
        if err in ("CONFIRM_LARGE_QUANTITY", "CONFIRM_HEARD_QUANTITY"):
            st.pending = {"kind": "reconfirm", "sku": sku, "qty": r["qty"]}
            msg = r.get("message", "")
            if " sound alike" in msg:
                partner = int(msg.split(" and ")[1].split()[0])
                return prefix + [("confusable", {"product": name, "a": partner, "b": r["qty"]})]
            key = "confirm_large" if err == "CONFIRM_LARGE_QUANTITY" else "confirm_heard"
            return prefix + [(key, {"product": name, "qty": r["qty"]})]
        if err == "AMBIGUOUS_SKU":
            cands = r.get("candidates") or []
            names = [c["display_name"] for c in cands]
            common = _common_words(names)
            opts = [n[len(common):].strip() or n for n in names]
            st.pending = {"kind": "ambiguous", "cands": cands, "qty": r.get("qty_heard")}
            return prefix + [("ambiguous", {"product": common or r.get("text", ""), "options": ", ".join(opts)})]
        if err == "UNIT_NEEDS_CLARIFICATION":
            st.pending = {"kind": "unit", "sku": sku, "boxes": r.get("qty_heard"), "unit": r.get("unit_heard")}
            return prefix + [("unit_clarify", {"unit": r.get("unit_heard") or "box"})]
        if err in ("QUANTITY_NEEDS_CLARIFICATION", "QUANTITY_MISSING", "UNKNOWN_UNIT"):
            st.pending = {"kind": "qty", "sku": sku}
            if sku:
                st.focus_sku = sku
            last = self._last_qty(sku) if sku else None
            if last:
                return prefix + [("qty_clarify_last", {"product": name, "last": last})]
            return prefix + [("qty_clarify", {"product": name})]
        if err == "PRODUCT_NOT_FOUND":
            st.pending = {"kind": "more"}
            return prefix + [("not_found", {})]
        if err == "CLARIFICATION_FAILED":
            st.pending = {"kind": "more"}
            return prefix + [("clar_failed", {})]
        if err == "ORDER_CLOSED":
            return prefix + [("no_order_close", {})]
        st.pending = {"kind": "more"}
        return prefix + [("didnt_get", {}), ("more", {})]

    def _answer_pending(self, a: Analysis, text: str, pend: dict):
        """A reply to the agent's last specific question. Returns None when it isn't an answer to it."""
        st, kind = self.st, pend["kind"]
        qty = a.pieces if a.pieces else a.quantity
        if kind == "usual":   # "your usual list also has X and Y; add those too?" (#53)
            if a.yes and not a.no:
                added = []
                for it in pend["items"]:
                    r = yield from self.call("add_item", product=it["product"], quantity=it["suggested_qty"],
                                             sku_id=it["sku_id"])
                    if not r.get("ok"):
                        return self._tool_error(r, added)
                    added += r["added"]
                return (yield from self._after_add(added))
            if a.no or a.has("DONE"):
                return (yield from self._finish_order())
            return None
        if kind == "unit":
            n = a.pieces or (a.per_box * pend["boxes"] if a.per_box and pend.get("boxes") else None) or \
                (a.quantity if not a.per_box else None)
            if n and pend.get("sku"):
                return (yield from self._add_sku(pend["sku"], n))
            return None
        if kind == "ambiguous":
            chosen = _choose(pend["cands"], text)
            if chosen:
                q = qty if (qty and not _has_size_only_number(text, qty)) else pend.get("qty")
                if not q:
                    st.pending, st.focus_sku = {"kind": "qty", "sku": chosen}, chosen
                    return [("qty_clarify", {"product": self._name(chosen)})]
                return (yield from self._add_sku(chosen, q))
            return None
        if kind == "qty":
            if qty and pend.get("sku"):
                return (yield from self._add_sku(pend["sku"], qty))
            return None
        if kind == "reconfirm":
            if qty:
                return (yield from self._add_sku(pend["sku"], qty))
            if a.yes:
                return (yield from self._add_sku(pend["sku"], pend["qty"]))
            if a.no:
                st.pending = {"kind": "qty", "sku": pend["sku"]}
                return [("qty_clarify", {"product": self._name(pend["sku"])})]
            return None
        if kind in ("exceeds", "alt", "suggest", "cross_sell", "stock_q"):
            if kind == "stock_q" and (a.has("SHELF") or a.shelf_level or _shelf(a.norm)[0] or a.has("NO")
                                      and not qty):
                return (yield from self._shelf_stock(a, text, sku=pend["sku"]))
            size = _find_sizes(_norm(text))[0]
            if size and size != self.s.repo.get_product(pend["sku"]).pack_size:
                return None  # "1 litre wala 3" after we offered the 200 ml: a different item
            if qty and not a.products:
                return (yield from self._add_sku(pend["sku"], qty))
            if a.yes and not a.has("DONE"):
                q = pend.get("qty") or self._last_qty(pend["sku"])
                if q:
                    return (yield from self._add_sku(pend["sku"], q))
                st.pending = {"kind": "qty", "sku": pend["sku"]}
                st.focus_sku = pend["sku"]
                return [("qty_clarify", {"product": self._name(pend["sku"])})]
            if a.has("DONE"):
                return (yield from self._finish_order())
            if a.has("NO", "NOT_INTERESTED"):
                if kind == "stock_q" or (kind == "suggest" and st.phase in ("ASK_TIME", "STOCK") and not self.s.cart.lines
                                         and a.has("NOT_INTERESTED") and not st.objection_answered):
                    return None
                st.pending = {"kind": "more"}
                return [("declined", {})]
        return None

    def _answer_yes_no(self, a: Analysis, text: str, kind: str):
        st = self.st
        if kind == "want_order":
            if a.no or (a.has("NOT_INTERESTED") and not a.yes):
                return (yield from self._final_refusal(text))
            if a.yes:
                return (yield from self._open_order())
        if kind == "offer_human":
            if a.yes:
                yield from self.call("escalate_to_human", reason="Credit/scheme request: " + text)
                st.pending = {"kind": "callback_time", "reason": "Credit or scheme discussion with a representative"}
                return [("human", {})]
            if a.no:
                return (yield from self._final_refusal(text))
        if kind == "callback_offer":
            if a.yes:
                d = (config.REFERENCE_DATE + timedelta(days=7)).isoformat()
                yield from self.call("schedule_callback", reason="Retailer agreed to a call next week", date=d)
                yield from self._end("CALLBACK")
                return [("callback_booked", {"when": when(self.s.language, d, None, config.REFERENCE_DATE)})]
            if a.no or a.has("NOT_INTERESTED", "DONE"):
                return (yield from self._final_refusal(text))
        if kind == "more":
            if a.has("DONE") or a.no:
                return (yield from self._finish_order())
            if a.yes:
                return [("which_product", {})]
        return None

    def _refusal(self, a: Analysis, text: str):
        st = self.st
        if a.has("STOCKED") and not st.insight_logged:
            st.insight_logged = True
            yield from self.call("log_market_insight", insight="Retailer says they are fully stocked: " + text)
        if st.objection_answered or st.refusals >= 1:
            return (yield from self._final_refusal(text))
        st.refusals += 1
        st.objection_answered = True
        st.pending = {"kind": "callback_offer"}
        return [("refusal_push", {})]

    def _final_refusal(self, text: str):
        yield from self.call("log_not_interested", reason=text)
        yield from self._end("NO_ORDER")
        return [("refusal_close", {})]

    def _finish_order(self, prefix: list | None = None):
        st, s = self.st, self.s
        prefix = prefix or []
        if not s.cart.lines:
            yield from self._end("NO_ORDER")
            return prefix + [("no_order_close", {})]
        r = yield from self.call("read_back_order")
        if not r.get("ok"):
            return prefix + [("didnt_get", {}), ("more", {})]
        st.phase, st.pending = "READ_BACK", None
        view = r["cart"]
        lines = [{"product": l["product"], "qty": l["qty"]} for l in view["lines"]]
        return prefix + [("read_back", {"lines": lines, "total": _num(view["order_value_inr"])})]

    def _read_back_reply(self, a: Analysis, text: str):
        st = self.st
        if self.s.cart.status != "READ_BACK" or not st.last or st.last[0] not in ("read_back", "ask_confirm"):
            return (yield from self._finish_order())   # the last question was something else: read back again
        if a.yes and not a.has("NO"):   # a standalone yes: "sahi nahi hai" / "theek hai, lekin galat" never confirm
            r = yield from self.call("confirm_order", retailer_words=text)
            if r.get("ok"):
                yield from self._end("ORDER_PLACED")
                return [("confirmed", {"order_id": r["order_id"], **self._address()})]
            if r.get("error") in ("READ_BACK_REQUIRED", "REVALIDATION_FAILED"):
                return (yield from self._finish_order())
            if r.get("error") == "ORDER_SAVE_FAILED":
                r = yield from self.call("confirm_order", retailer_words=text)
                if r.get("ok"):
                    yield from self._end("ORDER_PLACED")
                    return [("confirmed", {"order_id": r["order_id"], **self._address()})]
            return [("ask_confirm", {})]
        if a.no or a.has("NOT_INTERESTED"):
            st.phase, st.pending = "ORDER", {"kind": "more"}
            return [("ask_change", {})]
        return [("ask_confirm", {})]

    def _correct(self, a: Analysis):
        """'Parachute 20 nahi, 25 kar do' / '10 nahi, 15' / 'Nihar 6 nahi 8': change a line already in the cart."""
        st, s = self.st, self.s
        qty = a.quantity
        if not qty:
            return None
        sku = None
        if a.products:
            product_clause = next((c for c in a.item_clauses if analyse(c, s.language).products), a.text)
            line = interpret(product_clause, s.repo, s.retailer_id)[0]
            cands = [c.sku_id for c in line.candidates] or ([line.sku_id] if line.sku_id else [])
            in_cart = [c for c in cands if c in s.cart.lines]
            sku = in_cart[0] if len(in_cart) == 1 else None
            if sku is None:
                return None  # a new product: add it instead
        else:
            sku = st.focus_sku if st.focus_sku in s.cart.lines else next(reversed(s.cart.lines))
        was_read_back = st.phase == "READ_BACK"
        r = yield from self.call("update_item", quantity=int(qty), sku_id=sku)
        if not r.get("ok"):
            return self._tool_error({**r, "sku_id": r.get("sku_id", sku)}, [])
        st.focus_sku = sku
        if was_read_back:
            return (yield from self._finish_order(prefix=[("changed", {})]))
        st.pending = {"kind": "more"}
        return [("changed", {}), ("more", {})]

    def _cart_sku(self, clause: str) -> str | None:
        """The one cart line a clause refers to ("Parachute 15 kar do" -> P001 when only P001 is in the cart)."""
        s = self.s
        if not s.cart.lines or not analyse(clause, s.language).products:
            return None
        line = interpret(clause, s.repo, s.retailer_id)[0]
        cands = ([line.sku_id] if line.sku_id and line.status != "AMBIGUOUS_SKU" else []) or \
            [c.sku_id for c in line.candidates]
        hits = [c for c in cands if c in s.cart.lines]
        return hits[0] if len(hits) == 1 else None

    def _remove(self, a: Analysis):
        st = self.st
        sku = next((x for x in (self._cart_sku(c) for c in a.item_clauses or [a.text]) if x), None) or \
            self._cart_sku(a.text)
        if sku is None:
            return None
        was_read_back = st.phase == "READ_BACK"
        r = yield from self.call("remove_item", sku_id=sku)
        if not r.get("ok"):
            return None
        if not self.s.cart.lines:
            st.phase, st.pending = "ORDER", {"kind": "more"}
            return [("changed", {}), ("more", {})]
        if was_read_back:
            return (yield from self._finish_order(prefix=[("changed", {})]))
        st.pending = {"kind": "more"}
        return [("changed", {}), ("more", {})]

    def _answer_product(self, a: Analysis, text: str):
        st = self.st
        line = self._first_line(a, allow_ambiguous=True)
        r = yield from self.call("get_product_info", query=line.text if line else text)
        if not r.get("ok"):
            st.pending = {"kind": "more"}
            return [("not_found", {})]
        items = r["products"]
        lang = self.s.language
        if len(items) == 1:
            i = items[0]
            st.focus_sku = i["sku_id"]
            st.pending = {"kind": "suggest", "sku": i["sku_id"], "qty": None}
            stock = say(lang, "in_stock" if i["available_units"] > 0 else "out_of_stock")
            return [("info_one", {"product": i["product"], "price": _num(i["your_price_inr"]),
                                  "mrp": _num(i["mrp_inr"]), "stock": stock}), ("more", {})]
        names = [i["product"] for i in items]
        common = _common_words(names)
        sizes = ", ".join(f"{i['product'][len(common):].strip() or i['pack_size']} "
                          f"({_num(i['your_price_inr'])}, MRP {_num(i['mrp_inr'])})" for i in items)
        return [("info_sizes", {"name": common or names[0], "sizes": sizes}), ("more", {})]

    def _book(self, a: Analysis, reason: str, busy: bool = False):
        d = a.date.isoformat() if a.date else None
        r = yield from self.call("schedule_callback", reason=reason, time=a.time, date=d, retailer_busy=busy)
        self.st.pending = None
        yield from self._end("CALLBACK")
        if not r.get("ok"):
            return [("callback_window", {})]
        if a.time or a.date:
            return [("callback_booked", {"when": when(self.s.language, d, a.time, config.REFERENCE_DATE)})]
        return [("callback_window", {})]

    def _first_line(self, a: Analysis, allow_ambiguous: bool = False):
        for c in a.item_clauses or [a.text]:
            for line in interpret(c, self.s.repo, self.s.retailer_id):
                if line.sku_id and (allow_ambiguous or line.status != "AMBIGUOUS_SKU"):
                    return line
                if allow_ambiguous and line.candidates:
                    return line
        return None


# ---------------------------------------------------------------- small helpers
def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:.2f}"


def _common_words(names: list[str]) -> str:
    """Shared leading words: ['Saffola Oats 1 kg', 'Saffola Masala Oats 40 g'] -> 'Saffola'."""
    if not names:
        return ""
    split = [n.split() for n in names]
    out = []
    for words in zip(*split, strict=False):  # stop at the shortest name
        if len(set(words)) != 1:
            break
        out.append(words[0])
    return " ".join(out)


def _has_size(text: str) -> bool:
    from gtt.orders.understand import _find_sizes, _norm
    return _find_sizes(_norm(text))[0] is not None


def _has_size_only_number(text: str, qty: int) -> bool:
    """'200 ml wali' contains 200 only as a pack size, not a quantity."""
    from gtt.orders.understand import _find_sizes, _norm
    size, rest = _find_sizes(_norm(text))
    return size is not None and str(qty) not in rest


def _choose(cands: list[dict], text: str) -> str | None:
    """Pick the candidate the retailer named: by pack size ("200 ml wali"), by a word only one candidate has
    ("jasmine wala"), or by position ("pehla", "doosra")."""
    from gtt.orders.understand import _find_sizes, _norm
    size, _ = _find_sizes(_norm(text))
    if size:
        hits = [c["sku_id"] for c in cands if c["display_name"].lower().endswith(size)]
        if len(hits) == 1:
            return hits[0]
    words = set(normalise(text).split())
    ordinals = {"pehla": 0, "pehli": 0, "first": 0, "doosra": 1, "dusra": 1, "doosri": 1, "dusri": 1, "second": 1,
                "teesra": 2, "teesri": 2, "third": 2}
    for w, i in ordinals.items():
        if w in words and i < len(cands):
            return cands[i]["sku_id"]
    shared = set.intersection(*(set(c["display_name"].lower().split()) for c in cands)) if cands else set()
    distinct = [c["sku_id"] for c in cands if (set(c["display_name"].lower().split()) - shared) & words]
    return distinct[0] if len(distinct) == 1 else None
