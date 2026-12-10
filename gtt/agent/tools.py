"""Agent tools with guardrails (#25, #49).

The LLM can only read data or change state through these tools ("the LLM talks, code decides", D-02).
Every result is a dict with "ok" and, on failure, a stable "error" code and a short "message" the agent can
say. Guardrails enforced here, never in the prompt:
  - purchase history and ordering need verified identity (CS15)
  - quantities above stock, out-of-stock SKUs, unknown units and ambiguous SKUs are rejected (C3, CS03/07/12/13)
  - confirm_order needs a read-back of the current cart version AND the retailer's explicit yes, quoted from
    their last utterance, with no negation (C5, CS17)
  - no tool can set a price or apply a discount (C4, CS08)
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date as Date
from typing import Any

from gtt import config
from gtt.agent.session import CallSession
from gtt.brain.brief import build_brief
from gtt.brain.cross_sell import cross_sell, suppression_reason
from gtt.brain.escalation import Signal, evaluate
from gtt.brain.quantity import ShelfReport, suggest_quantity
from gtt.brain.recommend import recommend, usual_list_nudge
from gtt.brain.rules import rules
from gtt.data.repo import NotFound
from gtt.eval.guards import COMPETITOR_BRANDS
from gtt.orders.cart import CartError, Change
from gtt.orders.pricing import price_info, price_order
from gtt.orders.understand import interpret
from gtt.orders.validation import make_revalidator, validate_line
from gtt.store import Event

NEGATIONS = {"no", "not", "nahi", "nahin", "nai", "mat", "ruko", "wait", "cancel", "dont", "don't", "never",
             "नहीं", "नही", "मत", "रुको", "illa", "vendam", "nako", "naka", "kaadu", "vaddu", "beda", "venda",
             "illai", "না", "நோ", "இல்லை", "வேண்டாம்"}
AFFIRMATIVES = {"yes", "yeah", "yep", "ya", "yup", "haan", "han", "haa", "ha", "hanji", "ji", "ok", "okay", "theek",
                "thik", "sahi", "bilkul", "correct", "right", "sure", "confirm", "confirmed", "done", "kardo",
                "bhej", "bhejdo", "proceed", "aam", "aamam", "sari", "seri", "avunu", "avnu", "houdu", "haudu",
                "hoy", "ho", "hoyi", "हाँ", "हां", "हा", "जी", "ठीक", "सही", "बिल्कुल", "बिलकुल", "भेज", "करो",
                "हो", "होय", "ஆம்", "சரி", "అవును", "సరే", "ಹೌದು", "ಸರಿ", "അതെ", "ശരി", "হ্যাঁ", "ঠিক", "હા", "ઠીક",
                # romanised yes in the other dataset languages, as STT and the rule engine produce them (#60)
                "aama", "aamaa", "sare", "athe", "sheri", "shari", "chalel", "barabar", "hyan", "hau",
                "हय", "ହଁ", "হয়", "चालेल"}
LANGUAGES = ["Hindi", "English", "Tamil", "Gujarati", "Marathi", "Telugu", "Kannada", "Malayalam", "Bengali",
             "Odia", "Assamese"]


def ok(**data) -> dict:
    return {"ok": True, **data}


def fail(code: str, message: str, **data) -> dict:
    return {"ok": False, "error": code, "message": message, **data}


def _need_identity(s: CallSession) -> dict | None:
    if not s.identity_verified:
        return fail("IDENTITY_NOT_VERIFIED",
                    "First confirm you are speaking with the shop owner or staff (verify_identity).")
    return None


def _cart_view(s: CallSession) -> dict:
    return cart_view(s.repo, s.cart)


def cart_view(repo, cart) -> dict:
    """The cart as the agent and the console show it, priced through `repo` (any connection)."""
    status, version, lines = cart.snapshot()   # one consistent moment: the agent may edit it meanwhile
    priced = price_order(repo, lines)
    return {"status": status, "version": version,
            "lines": [{"sku_id": l.sku_id, "product": f"{l.product_name} {l.pack_size}", "qty": l.quantity_units,
                       "unit": l.selling_unit, "line_value_inr": l.line_value_inr} for l in priced.lines],
            "order_value_inr": priced.order_value_inr}


def _last_qty(s: CallSession, sku: str) -> int | None:
    return next((h.last_qty for h in s.repo.get_history(s.retailer_id) if h.sku_id == sku), None)


# ---------------------------------------------------------------- heard-quantity gate (#35, CS18)
CONFUSABLE = {**{10 + d: d * 10 for d in range(3, 10)}, **{d * 10: 10 + d for d in range(3, 10)}}  # 13<->30 ... 19<->90


def _ratio(a: int, b: int) -> float:
    return max(a, b) / max(1, min(a, b))


def _quantity_doubt(s: CallSession, sku: str, qty: int) -> tuple[str, str] | None:
    """Why this quantity must be repeated by the retailer before it enters the cart, or None."""
    last = _last_qty(s, sku)
    if evaluate(Signal.QUANTITY_SPIKE, qty=qty, last_qty=last):
        return ("CONFIRM_LARGE_QUANTITY",
                f"{qty} is much more than last time ({last}). Repeat the number and ask the retailer to confirm.")
    cfg = rules()["asr"]
    if s.asr_confidence is not None and s.asr_confidence < cfg["low_confidence_threshold"]:
        return ("CONFIRM_HEARD_QUANTITY",
                f"The audio was unclear. Repeat the product and the number ({qty}) and ask the retailer to confirm.")
    partner = CONFUSABLE.get(qty)
    if cfg["confusable_pairs"] and partner and last and _ratio(qty, last) >= 2.5 and _ratio(partner, last) <= 1.5:
        return ("CONFIRM_HEARD_QUANTITY",
                f"{qty} and {partner} sound alike and they usually take {last}. Ask: {partner} or {qty}?")
    return None


def _gate_quantity(s: CallSession, sku: str, qty: int) -> dict | None:
    """Refuse a doubtful quantity until the retailer repeats it in a LATER, clearly heard turn.
    The model cannot self-confirm within the same turn (no flag bypasses this)."""
    doubt = _quantity_doubt(s, sku, qty)
    if doubt is None:
        s.pending_qty.pop(sku, None)
        return None
    pending = s.pending_qty.get(sku)
    low_conf_now = s.asr_confidence is not None and s.asr_confidence < rules()["asr"]["low_confidence_threshold"]
    if pending and pending[0] == qty and s.retailer_turn > pending[1] and not low_conf_now:
        s.pending_qty.pop(sku, None)
        s.log("quantity_reconfirmed", sku_id=sku, qty=qty, reason=doubt[0])
        return None
    s.pending_qty[sku] = (qty, s.retailer_turn)
    code, msg = doubt
    return fail(code, msg + " Call the tool again with the number they confirm (after their reply).",
                sku_id=sku, qty=qty, product=s.repo.get_product(sku).display_name)


def _event(s: CallSession, etype: str, summary: str, priority: str = "LOW", **payload) -> Event:
    e = s.store.add_event(Event(call_id=s.call_id, retailer_id=s.retailer_id, type=etype, priority=priority,
                                summary=summary, payload=payload))
    s.log("event", type=etype, summary=summary, event_id=e.event_id)
    return e


def _clarify(s: CallSession, key: str, line) -> dict:
    s.clarifications[key] = s.clarifications.get(key, 0) + 1
    d = evaluate(Signal.CLARIFICATION_FAILED, count=s.clarifications[key], detail=line.text)
    if d:
        _event(s, d.event_type, f"Could not clarify '{line.text}' after {s.clarifications[key]} attempts",
               d.priority, action=d.action)
        return fail("CLARIFICATION_FAILED", "Skip this item; tell the retailer a representative will confirm it.",
                    guidance=d.guidance)
    return fail(line.status, line.question or "Please clarify.", text=line.text,
                candidates=[c.model_dump() for c in line.candidates], qty_heard=line.qty, unit_heard=line.unit,
                sku_id=line.sku_id)


def _resolve_sku(s: CallSession, product: str | None, sku_id: str | None, in_cart: bool = False):
    """Return (sku_id, None) or (None, error dict)."""
    if sku_id:
        try:
            s.repo.get_product(sku_id)
            return sku_id, None
        except NotFound:
            return None, fail("UNKNOWN_SKU", "I could not find that product.")
    if not product:
        return None, fail("PRODUCT_MISSING", "Which product?")
    line = interpret(product, s.repo, s.retailer_id)[0]
    if line.sku_id and line.status != "AMBIGUOUS_SKU":
        return line.sku_id, None
    if in_cart and line.candidates:
        hits = [c.sku_id for c in line.candidates if c.sku_id in s.cart.lines]
        if len(hits) == 1:
            return hits[0], None
    if line.status == "AMBIGUOUS_SKU":
        return None, fail("AMBIGUOUS_SKU", line.question, candidates=[c.model_dump() for c in line.candidates])
    return None, fail("PRODUCT_NOT_FOUND", "I could not find that product in the Marico range I can order.")


# ---------------------------------------------------------------- identity & context
def verify_identity(s: CallSession, is_retailer: bool, note: str = "") -> dict:
    if is_retailer:
        s.identity_verified = True
        s.log("identity", verified=True, note=note)
        return ok(message="Identity confirmed. You may now use the retailer's history.",
                  context=build_brief(s.repo, s.retailer_id, "full", s.store).model_dump(exclude_none=True))
    _event(s, "WRONG_PERSON", f"Person answering is not {s.retailer.retailer_name}. {note}".strip())
    s.outcome = "WRONG_PERSON"
    return ok(message="Not the retailer. Do not share any order or purchase details. Apologise and end the call "
                      "(end_call), or ask politely when the owner is available.")


def get_retailer_context(s: CallSession) -> dict:
    view = "full" if s.identity_verified else "public"
    return ok(view=view, context=build_brief(s.repo, s.retailer_id, view, s.store).model_dump(exclude_none=True),
              cart=_cart_view(s), business_date=config.REFERENCE_DATE.isoformat())


def set_language(s: CallSession, language: str) -> dict:
    lang = next((l for l in LANGUAGES if l.lower() == language.strip().lower()), None)
    if not lang:
        return fail("UNKNOWN_LANGUAGE", f"Supported: {', '.join(LANGUAGES)}")
    if lang != s.language:
        s.log("language_switch", frm=s.language, to=lang)
        s.language = lang
    return ok(language=lang, message=f"Continue in {lang} from your next sentence; keep the order as it is.")


# ---------------------------------------------------------------- product knowledge (#49)
def get_product_info(s: CallSession, query: str) -> dict:
    lines = interpret(query, s.repo, s.retailer_id)
    line = lines[0]
    competitor = next((b for b in COMPETITOR_BRANDS if re.search(rf"\b{re.escape(b)}\b", query.lower())), None)
    if competitor:
        alts = [c.display_name for c in line.candidates] or ([line.display_name] if line.display_name else [])
        return fail("PRODUCT_NOT_FOUND", f"{competitor.title()} is not a Marico product; I can only take Marico "
                    "orders. Never quote other brands' prices.", marico_alternatives=alts,
                    brands_available=sorted({p.brand for p in s.repo.list_products()}))
    if line.status == "PRODUCT_NOT_FOUND":
        brands = sorted({p.brand for p in s.repo.list_products()})
        return fail("PRODUCT_NOT_FOUND", "That is not in the Marico range I can take orders for. Never invent "
                    "products, prices or details.", brands_available=brands)
    skus = [c.sku_id for c in line.candidates] or ([line.sku_id] if line.sku_id else [])
    items = []
    bought = {h.sku_id for h in s.repo.get_history(s.retailer_id)} if s.identity_verified else None
    for sku in skus:
        p = s.repo.get_product(sku)
        st = s.repo.get_stock(s.retailer_id, sku)
        item = {**price_info(s.repo, sku), "pack_size": p.pack_size, "category": p.category,
                "stock_status": st.status, "available_units": st.available_units}
        if bought is not None:  # purchase history only after identity is verified (CS15)
            item["bought_before"] = sku in bought
        items.append(item)
    return ok(products=items, note="Only state facts listed here. For anything else (ingredients, schemes, "
                                   "delivery dates, credit) say you don't have it and use report_signal OUT_OF_SCOPE.")


def check_stock(s: CallSession, product: str) -> dict:
    return get_product_info(s, product)


# ---------------------------------------------------------------- recommendations
def note_shelf_stock(s: CallSession, product: str = "", units: int | str | None = None, level: str | None = None,
                     sku_id: str | None = None) -> dict:
    if err := _need_identity(s):
        return err
    sku, e = _resolve_sku(s, product or None, sku_id)
    if e:
        return e
    if isinstance(units, str):   # the model sometimes passes "5" or "around 5" (Telugu sweep, D-44)
        digits = re.findall(r"\d+", units)
        units = int(digits[0]) if digits else None
    level = (level or "").strip().lower() or None
    rep = ShelfReport(units=units, level=level if level in ("out", "low", "ok", "enough") else None)
    s.shelf[sku] = rep
    s.log("shelf_stock", sku_id=sku, units=units, level=level)
    q = suggest_quantity(s.repo, s.retailer_id, sku, rep)
    return ok(sku_id=sku, suggestion=q.model_dump())


def get_recommendations(s: CallSession) -> dict:
    if err := _need_identity(s):
        return err
    low = {k for k, v in s.shelf.items() if v.level in ("low", "out")}
    recs = recommend(s.repo, s.retailer_id, shelf_low=low)
    items = []
    for it in recs.items:
        q = suggest_quantity(s.repo, s.retailer_id, it.sku_id, s.shelf.get(it.sku_id))
        items.append({"sku_id": it.sku_id, "product": it.display_name, "last_qty": it.last_qty,
                      "suggested_qty": q.suggested_qty, "available_units": it.available_units,
                      "capped_by_stock": q.capped_by_stock, "reasons": it.reason_codes + q.reason_codes})
    return ok(items=items, unavailable=[a.model_dump() for a in recs.out_of_stock_usual])


def get_cross_sell(s: CallSession) -> dict:
    if err := _need_identity(s):
        return err
    if s.flags.cross_sell_done and getattr(s, "cross_sell_offer", None):
        # already decided with the first add_item (D-52): same answer, not a second offer
        return ok(suggestion=s.cross_sell_offer, note="Already offered with the first item; offer it only once.")
    why = suppression_reason(set(s.cart.lines), s.flags)
    if why:
        return ok(suggestion=None, reason=why)
    cs = cross_sell(s.repo, s.retailer_id, set(s.cart.lines), s.flags)
    if cs is None:
        return ok(suggestion=None, reason="NO_ELIGIBLE_PRODUCT")
    s.flags.cross_sell_done = True
    s.log("cross_sell_offered", sku_id=cs.sku_id, pitch=cs.pitch)
    s.cross_sell_offer = cs.model_dump()
    return ok(suggestion=cs.model_dump(), instruction="Offer it once, briefly. If declined, accept and move on.")


# ---------------------------------------------------------------- cart
def add_item(s: CallSession, product: str, quantity: str | int | None = None, unit: str | None = None,
             sku_id: str | None = None, confirm_large_quantity: bool = False) -> dict:
    if err := _need_identity(s):
        return err
    if sku_id and isinstance(quantity, int) and unit is None:
        targets = [(sku_id, quantity, None)]
    else:
        text = " ".join(str(x) for x in (product, quantity or "", unit or "") if x != "")
        context = next((e["text"] for e in reversed(s.transcript) if e.get("kind") == "item_text"), "")
        lines = interpret(text, s.repo, s.retailer_id, context=context)
        s.log("item_text", text=text)
        targets = []
        for line in lines:
            if line.status != "OK":
                return _clarify(s, line.sku_id or line.text, line)
            targets.append((line.sku_id, line.qty, line.unit))
    added = []
    for sku, qty, _unit in targets:
        if err := _gate_quantity(s, sku, qty):
            return err
        try:
            s.cart.add(sku, qty, validate=lambda k, q: validate_line(s.repo, s.retailer_id, k, q))
        except CartError as e:
            return {**e.as_dict(), "cart": _cart_view(s)}
        added.append({"sku_id": sku, "product": s.repo.get_product(sku).display_name, "qty": qty})
    s.log("cart", op="add", items=added, version=s.cart.version)
    view = _cart_view(s)
    extra = {}
    if not s.flags.cross_sell_done:   # decided in code with the first add, so it is offered and logged (D-52)
        cs = get_cross_sell(s)
        if cs.get("ok") and cs.get("suggestion"):
            extra = {"cross_sell": cs["suggestion"],
                     "cross_sell_instruction": "Offer this cross-sell once, briefly, in this reply. "
                                               "If declined, accept and move on."}
    nudge = _usual_nudge(s, view)
    if nudge:
        return ok(added=added, cart=view, usual_list_also_due=nudge, **extra,
                  instruction="The order is still well below this retailer's usual size. When you next ask whether "
                              "they need anything else (after any cross-sell), name these usual items once with "
                              "their suggested quantities. If they say no, accept it.")
    return ok(added=added, cart=view, **extra)


def _usual_nudge(s: CallSession, view: dict) -> list[dict]:
    """Once per call: more due items when the cart is below the usual order size (#53, D-51)."""
    if s.flags.usual_nudge_done:
        return []
    low = {k for k, v in s.shelf.items() if v.level in ("low", "out")}
    recs = usual_list_nudge(s.repo, s.retailer_id, set(s.cart.lines), view["order_value_inr"], low)
    out = []
    for it in recs:
        q = suggest_quantity(s.repo, s.retailer_id, it.sku_id, s.shelf.get(it.sku_id))
        if q.suggested_qty > 0:
            out.append({"sku_id": it.sku_id, "product": it.display_name, "suggested_qty": q.suggested_qty})
    if out:
        s.flags.usual_nudge_done = True
        s.log("usual_list_nudge", items=out, cart_value_inr=view["order_value_inr"])
    return out


def update_item(s: CallSession, quantity: int, product: str | None = None, sku_id: str | None = None) -> dict:
    if err := _need_identity(s):
        return err
    sku, e = _resolve_sku(s, product, sku_id, in_cart=True)
    if e:
        return e
    if err := _gate_quantity(s, sku, int(quantity)):
        return err
    try:
        s.cart.update(sku, int(quantity), validate=lambda k, q: validate_line(s.repo, s.retailer_id, k, q))
    except CartError as ce:
        return {**ce.as_dict(), "cart": _cart_view(s)}
    s.log("cart", op="update", sku_id=sku, qty=quantity, version=s.cart.version)
    return ok(cart=_cart_view(s), note="If you had read the order back, read the full corrected order again.")


def remove_item(s: CallSession, product: str | None = None, sku_id: str | None = None) -> dict:
    if err := _need_identity(s):
        return err
    sku, e = _resolve_sku(s, product, sku_id, in_cart=True)
    if e:
        return e
    try:
        s.cart.remove(sku)
    except CartError as ce:
        return ce.as_dict()
    s.log("cart", op="remove", sku_id=sku, version=s.cart.version)
    return ok(cart=_cart_view(s))


def read_back_order(s: CallSession) -> dict:
    if err := _need_identity(s):
        return err
    try:
        s.cart.read_back()
    except CartError as e:
        return e.as_dict()
    s.read_back_turn = s.retailer_turn
    view = _cart_view(s)
    s.log("read_back", version=s.cart.version, order_value_inr=view["order_value_inr"])
    high = evaluate(Signal.ORDER_VALUE_HIGH, value=view["order_value_inr"],
                    typical=s.repo.get_preferences(s.retailer_id).typical_order_value_inr)
    return ok(cart=view, instruction="Read every line (product, pack size, quantity) and the total value aloud, "
              "then ask the retailer to confirm explicitly." + (" The total is unusually high: mention it clearly."
                                                                if high else ""))


def _tokens(text: str) -> list[str]:
    """Lower-case words; punctuation and symbols become spaces but combining marks (Indic matras) are kept."""
    text = unicodedata.normalize("NFC", text.lower())
    return "".join(" " if unicodedata.category(c)[0] in "PS" else c for c in text).split()


# Native-script yes/no for the dataset languages. Tamil, Telugu, Kannada and Malayalam glue polite endings onto the
# word ("ஆமாங்க" = ஆமா + ங்க, "சரிதாங்க", "ಹೌದು ಸರ್"), so for those scripts a word that STARTS with a stem counts.
# Hindi/Marathi are matched whole-word only: "हो" (Marathi yes) must not match "होगा" (Hindi "will be"). (D-44)
NATIVE_YES = {"ஆம்", "ஆமா", "சரி", "అవును", "అవున", "సరే", "సరి", "ಹೌದು", "ಸರಿ", "അതെ", "ശരി", "ശരിയാ", "হ্যাঁ", "হাঁ",
              "ঠিক", "হয়", "ହଁ", "ଠିକ", "ହେଉ", "હા", "હાં", "બરાબર", "ઠીક", "हो", "होय", "हाँ", "हां", "ठीक"}
NATIVE_NO = {"இல்லை", "வேண்டாம்", "வேணாம்", "లేదు", "వద్దు", "ಇಲ್ಲ", "ಬೇಡ", "ഇല്ല", "വേണ്ട", "না", "নেই",
             "নহয়", "নালাগে", "ନା", "ନାହିଁ", "ના", "નથી", "नको", "नाही", "नहीं"}
AGGLUTINATIVE = ("TAMIL", "TELUGU", "KANNADA", "MALAYALAM")


def _script(word: str) -> str:
    return next((unicodedata.name(c, "").split(" ")[0] for c in word if c.isalpha()), "")


def _says(tokens: list[str], words: set[str]) -> bool:
    for tok in tokens:
        if tok in words:
            return True
        if _script(tok) in AGGLUTINATIVE and any(tok.startswith(w) for w in words if _script(w) == _script(tok)):
            return True
    return False


def _is_explicit_yes(evidence: str, last_user: str) -> bool:
    ev, last = _tokens(evidence), _tokens(last_user)
    if not ev or " ".join(ev) not in " ".join(last):
        return False  # must be quoted from what the retailer actually said
    if set(last) & NEGATIONS or _says(last, NATIVE_NO):
        return False
    return bool(set(ev) & AFFIRMATIVES) or _says(ev, NATIVE_YES)  # the quote must itself say yes


def confirm_order(s: CallSession, retailer_words: str) -> dict:
    if err := _need_identity(s):
        return err
    if not _is_explicit_yes(retailer_words, s.last_user_text):
        return fail("EXPLICIT_YES_REQUIRED", "Quote the retailer's own words of confirmation from their last "
                    "reply. If they have not clearly said yes, ask again.")
    if s.read_back_turn is None or s.retailer_turn <= s.read_back_turn:
        # The yes must come in a retailer turn after the read-back was spoken, not the one that prompted it.
        return fail("READ_BACK_REQUIRED", "Read the order back to the retailer first and wait for their reply "
                    "before confirming; their earlier words do not count.")
    try:
        s.cart.confirm(retailer_words, revalidate=make_revalidator(s.repo, s.retailer_id, s.cart))
    except CartError as e:
        return {**e.as_dict(), "cart": _cart_view(s)}
    try:
        rec, _ = s.orders.place(s.repo, s.cart, s.language)
    except Exception as exc:  # nothing was persisted: reopen the cart so the retailer's yes can be retried
        s.cart.status, s.cart.confirmation_evidence = "READ_BACK", None
        s.cart.history.append(Change(version=s.cart.version, op="confirm_failed", note=type(exc).__name__))
        s.log("order_save_failed", error=f"{type(exc).__name__}: {exc}"[:200])
        return fail("ORDER_SAVE_FAILED", "The order could not be saved just now. Do not tell the retailer it is "
                    "placed; apologise, say you are retrying and call confirm_order again with the same words.",
                    retryable=True)
    s.order, s.outcome = rec, "ORDER_PLACED"
    if "HIGH_VALUE_REVIEW" in rec.flags:
        _event(s, "ORDER_FLAG", f"Order {rec.order_id} value {rec.order_value_inr} is unusually high", "MEDIUM",
               order_id=rec.order_id)
    s.log("order_placed", order_id=rec.order_id, order_value_inr=rec.order_value_inr,
          lines=[{"sku_id": l.sku_id, "qty": l.quantity_units} for l in rec.lines])
    return ok(order_id=rec.order_id, order_value_inr=rec.order_value_inr,
              message="Order placed. Thank the retailer and close the call.")


def cancel_order(s: CallSession, reason: str = "") -> dict:
    try:
        changed = s.cart.cancel(reason)
    except CartError as e:
        return e.as_dict()
    if not changed:   # asked twice: say so, log nothing new (D-37)
        return ok(already_cancelled=True, message="The order was already cancelled; nothing will be sent.")
    s.log("cart", op="cancel", reason=reason)
    return ok(message="Order cancelled; nothing will be sent.")


# ---------------------------------------------------------------- outcomes & exceptions
def schedule_callback(s: CallSession, reason: str, time: str | None = None, date: str | None = None,
                      retailer_busy: bool = False) -> dict:
    if time and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time):
        return fail("BAD_TIME", "Give the time as HH:MM in 24-hour format, e.g. 17:00.")
    d = date or config.REFERENCE_DATE.isoformat()
    try:
        Date.fromisoformat(d)
    except ValueError:
        return fail("BAD_DATE", "Give the date as YYYY-MM-DD.")
    if retailer_busy:
        s.flags.busy = True
    e = _event(s, "CALLBACK", reason, "MEDIUM", date=d, time=time)
    s.outcome = s.outcome or "CALLBACK"
    return ok(event_id=e.event_id, message=f"Callback booked for {d} {time or '(preferred window)'}. "
                                           "Confirm it to the retailer and do not push an order.")


def log_complaint(s: CallSession, details: str, order_reference: str | None = None) -> dict:
    s.flags.complaint = True
    d = evaluate(Signal.COMPLAINT, detail=details)
    c = _event(s, "COMPLAINT", details, "HIGH", order_reference=order_reference)
    esc = _event(s, "ESCALATION", f"Complaint: {details}", "HIGH", complaint_event=c.event_id, action=d.action)
    s.outcome = s.outcome or "COMPLAINT"
    return ok(complaint_id=c.event_id, escalation_id=esc.event_id, guidance=d.guidance)


def escalate_to_human(s: CallSession, reason: str) -> dict:
    d = evaluate(Signal.HUMAN_REQUEST, detail=reason)
    e = _event(s, "ESCALATION", f"Human requested: {reason}", "HIGH", action=d.action)
    s.outcome = s.outcome or "ESCALATED"
    return ok(escalation_id=e.event_id, guidance=d.guidance + " Then call schedule_callback with the time.")


def report_signal(s: CallSession, signal: str, detail: str = "") -> dict:
    allowed = {"DISCOUNT_REQUEST", "CREDIT_OR_SCHEME", "OUT_OF_SCOPE", "ABUSIVE_OR_DISTRESSED", "DELIVERY_ISSUE",
               "LOW_ASR_CONFIDENCE"}
    if signal not in allowed:
        return fail("UNKNOWN_SIGNAL", f"Use one of {sorted(allowed)}")
    count = 1
    if signal == "LOW_ASR_CONFIDENCE":
        s.clarifications["__asr__" + detail] = count = s.clarifications.get("__asr__" + detail, 0) + 1
    d = evaluate(signal, detail=detail, count=count)
    if d is None:
        return ok(action="ASK_AGAIN", guidance="Ask the retailer to repeat, once, clearly.")
    if d.escalate:
        _event(s, d.event_type, detail or signal, d.priority, action=d.action, signal=signal)
    return ok(action=d.action, guidance=d.guidance)


def mark_do_not_call(s: CallSession, reason: str = "") -> dict:
    _event(s, "DO_NOT_CALL", reason or "Retailer asked not to be called again", "HIGH")
    s.outcome = "DO_NOT_CALL"
    return ok(message="Recorded. Confirm politely that they will not be called again, then end the call.")


def log_market_insight(s: CallSession, insight: str) -> dict:
    e = _event(s, "MARKET_INSIGHT", insight, "LOW")
    return ok(event_id=e.event_id, message="Noted. Do not force an order.")


def log_not_interested(s: CallSession, reason: str = "") -> dict:
    s.flags.refused = True
    _event(s, "NOT_INTERESTED", reason or "Declined to order", "LOW")
    s.outcome = s.outcome or "NO_ORDER"
    return ok(message="Respect the decision. Close politely; offer a callback only if they want one.")


def end_call(s: CallSession, outcome: str = "") -> dict:
    if s.cart.status not in ("CONFIRMED", "CANCELLED") and s.cart.lines:
        s.cart.cancel("call ended before confirmation")  # never a partial order
    s.ended = True
    if (not s.identity_verified and outcome
            and re.search(r"wrong (?:person|number|retailer)|not the (?:owner|retailer)|padosi|neighbou?r", outcome, re.I)
            and not s.store.list_events(type="WRONG_PERSON", call_id=s.call_id)):
        # Safety net (D-43): the model closed a wrong-person call without verify_identity(False), possibly after
        # booking a callback for the owner (outcome CALLBACK). Record it anyway, so ops sees that this number does
        # not reach the retailer. The wrong-person outcome replaces CALLBACK; nothing about the retailer is shared.
        _event(s, "WRONG_PERSON", f"Person answering is not {s.retailer.retailer_name} (closed as: {outcome[:120]})")
        s.outcome = "WRONG_PERSON"
    s.outcome = s.outcome or outcome or "ENDED"
    s.log("call_end", outcome=s.outcome, order_id=s.order.order_id if s.order else None,
          usage={**s.usage, **s.speech})  # NFR-13: per-call LLM tokens and speech usage
    return ok(outcome=s.outcome)


# ---------------------------------------------------------------- registry
S = lambda **p: {"type": "object", "properties": p, "required": [k for k, v in p.items() if v.pop("_req", False)]}
STR = lambda d, req=False: {"type": "string", "description": d, "_req": req}
INT = lambda d, req=False: {"type": "integer", "description": d, "_req": req}
BOOL = lambda d, req=False: {"type": "boolean", "description": d, "_req": req}

TOOLS: dict[str, dict[str, Any]] = {
    "verify_identity": dict(fn=verify_identity, description=(
        "Call once the person says whether they are the owner/staff of the shop. is_retailer=false for a wrong "
        "person: then share nothing about orders or history."),
        parameters=S(is_retailer=BOOL("True if they confirm they are from this shop", True),
                     note=STR("What they said"))),
    "get_retailer_context": dict(fn=get_retailer_context, description=(
        "Retailer brief (public view before identity is verified, full after), current cart and business date."),
        parameters=S()),
    "set_language": dict(fn=set_language, description=(
        "Call when the retailer switches language (e.g. Hindi to English). Reply in the new language."),
        parameters=S(language=STR("Language name, e.g. English, Hindi, Tamil", True))),
    "get_product_info": dict(fn=get_product_info, description=(
        "Facts about products: pack sizes, your price, MRP, margin, stock at the distributor. Use for any "
        "product, price or pack-size question."),
        parameters=S(query=STR("Product words as the retailer said them", True))),
    "check_stock": dict(fn=check_stock, description="Stock at the retailer's distributor for a product.",
                        parameters=S(product=STR("Product words", True))),
    "note_shelf_stock": dict(fn=note_shelf_stock, description=(
        "Record what the retailer says about their own shelf stock of an item (units left, or level)."),
        parameters=S(product=STR("Product words", True), units=INT("Units left on shelf, if a number was said"),
                     level={"type": "string", "enum": ["out", "low", "ok", "enough"],
                            "description": "out=finished, low=running low, ok, enough=no need"},
                     sku_id=STR("SKU id if already known"))),
    "get_recommendations": dict(fn=get_recommendations, description=(
        "Items this retailer is due to reorder, with last quantity and a suggested quantity capped by stock."),
        parameters=S()),
    "get_cross_sell": dict(fn=get_cross_sell, description=(
        "After at least one item is in the order: one relevant suggestion, at most once per call."),
        parameters=S()),
    "add_item": dict(fn=add_item, description=(
        "Add an item. Pass the retailer's own words for product, quantity and unit (e.g. product='Parachute "
        "500 ml', quantity='pandrah'). Returns a clarification question when unsure; never guess."),
        parameters=S(product=STR("Product words as said", True), quantity=STR("Quantity words as said"),
                     unit=STR("Unit words as said, e.g. pieces, boxes, litre"),
                     sku_id=STR("Only if already known from a previous tool result"),
                     confirm_large_quantity=BOOL("Optional. A doubtful quantity is accepted only after the retailer repeats it in a later turn; this flag does not bypass that"))),
    "update_item": dict(fn=update_item, description="Change the quantity of an item already in the order (0 removes).",
                        parameters=S(quantity=INT("New quantity in selling units", True), product=STR("Product words"),
                                     sku_id=STR("SKU id if known"))),
    "remove_item": dict(fn=remove_item, description="Remove an item from the order.",
                        parameters=S(product=STR("Product words"), sku_id=STR("SKU id if known"))),
    "read_back_order": dict(fn=read_back_order, description=(
        "Before confirming: get the full current order to read back aloud (every line and the total)."),
        parameters=S()),
    "confirm_order": dict(fn=confirm_order, description=(
        "Place the order after the read-back, only when the retailer clearly said yes. Quote their exact words."),
        parameters=S(retailer_words=STR("The retailer's exact words of confirmation", True))),
    "cancel_order": dict(fn=cancel_order, description="Cancel the order being built.",
                         parameters=S(reason=STR("Why"))),
    "schedule_callback": dict(fn=schedule_callback, description=(
        "Book a callback (busy retailer, asks to call later, wants a human, refuses now but agrees to a call)."),
        parameters=S(reason=STR("Why", True), time=STR("HH:MM 24-hour, if given"),
                     date=STR("YYYY-MM-DD; default is today's business date"),
                     retailer_busy=BOOL("True if the retailer is busy now"))),
    "log_complaint": dict(fn=log_complaint, description=(
        "Record a complaint (e.g. wrong quantity in the last order) and escalate it to a representative."),
        parameters=S(details=STR("What went wrong, as specific as possible", True),
                     order_reference=STR("Which order/date if mentioned"))),
    "escalate_to_human": dict(fn=escalate_to_human, description=(
        "The retailer wants to talk to a person. Never obstruct; then schedule a callback."),
        parameters=S(reason=STR("Why", True))),
    "report_signal": dict(fn=report_signal, description=(
        "Report situations the policy handles: DISCOUNT_REQUEST, CREDIT_OR_SCHEME, OUT_OF_SCOPE (question you "
        "cannot answer from data), ABUSIVE_OR_DISTRESSED, DELIVERY_ISSUE, LOW_ASR_CONFIDENCE (could not hear an "
        "item/quantity clearly). Follow the returned guidance."),
        parameters=S(signal={"type": "string", "_req": True, "enum": [
            "DISCOUNT_REQUEST", "CREDIT_OR_SCHEME", "OUT_OF_SCOPE", "ABUSIVE_OR_DISTRESSED", "DELIVERY_ISSUE",
            "LOW_ASR_CONFIDENCE"]}, detail=STR("Details"))),
    "mark_do_not_call": dict(fn=mark_do_not_call, description="The retailer asks never to be called again.",
                             parameters=S(reason=STR("Their words"))),
    "log_market_insight": dict(fn=log_market_insight, description=(
        "Note useful market information (competitor scheme, demand change, stocked up because of a promotion)."),
        parameters=S(insight=STR("The insight", True))),
    "log_not_interested": dict(fn=log_not_interested, description="The retailer declines to order today.",
                               parameters=S(reason=STR("Their reason"))),
    "end_call": dict(fn=end_call, description="End the call after saying goodbye. Unconfirmed items are discarded.",
                     parameters=S(outcome=STR("Short outcome label"))),
}


def tool_schemas() -> list[dict]:
    return [{"name": n, "description": t["description"], "parameters": t["parameters"]} for n, t in TOOLS.items()]


def run_tool(s: CallSession, name: str, args: dict) -> dict:
    tool = TOOLS.get(name)
    if tool is None:
        return fail("UNKNOWN_TOOL", f"No tool named {name}")
    try:
        result = tool["fn"](s, **(args or {}))
    except TypeError as e:
        result = fail("BAD_ARGUMENTS", str(e))
    except NotFound as e:
        result = fail("NOT_FOUND", e.speakable)
    except CartError as e:
        result = e.as_dict()
    except Exception as e:  # noqa: BLE001 - a broken tool must never end the call silently (#51)
        s.log("tool_exception", name=name, error=f"{type(e).__name__}: {e}")
        result = fail("INTERNAL_ERROR", "Something went wrong on our side. Apologise briefly; do not guess. "
                      "If it repeats, offer a callback.")
    s.log("tool", name=name, args=args, result=result)
    return result
