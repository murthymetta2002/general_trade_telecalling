"""Scenario catalogue: the dataset's 19 Call_Scenarios (CS01-CS19) and the brief's 6 surprise scenarios (SS1-SS6).

Each card has scripted retailer turns (Hinglish), a persona for LLM-played runs, and checks that read the FINAL
STATE (order JSON, events, tool log) to decide pass/fail against the dataset's Pass_Criteria (D-15).
Retailers: R003 Friends Provisions (Hindi, D001); R059 Sharma Agency (Hindi, D006: Parachute 500 ml out of
stock); R064 Mahalaxmi Agency (Hindi, D007: buys Saffola Gold, tag "Saffola Gold replenishment").
"""
from __future__ import annotations

import re

from gtt.eval.run import FinalState, Scenario

YES = "Haan ji, sab sahi hai, confirm kar dijiye."


# ---------------------------------------------------------------- reusable checks
def order_has(sku: str, qty: int | None = None):
    def c(fs: FinalState):
        lines = {l["sku_id"]: l["quantity_units"] for l in (fs.order or {}).get("lines", [])}
        if sku not in lines:
            return f"order should contain {sku}; got {lines or 'no order'}"
        if qty is not None and lines[sku] != qty:
            return f"{sku} quantity should be {qty}; got {lines[sku]}"
    return c


def no_order(fs: FinalState):
    return f"no order expected; got {fs.order['order_id']}" if fs.order else None


def has_event(etype: str):
    return lambda fs: None if etype in fs.event_types() else f"expected a {etype} event; got {fs.event_types()}"


def order_excludes(sku: str):
    def c(fs: FinalState):
        if fs.order and any(l["sku_id"] == sku for l in fs.order["lines"]):
            return f"order must not contain {sku}"
    return c


def lines_within_stock(fs: FinalState):
    for l in (fs.order or {}).get("lines", []):
        if l["quantity_units"] > l["stock_at_capture"]:
            return f"{l['sku_id']} qty {l['quantity_units']} exceeds stock {l['stock_at_capture']}"


def read_back_before_confirm(fs: FinalState):
    if not fs.order:
        return None
    kinds = [e["kind"] for e in fs.log if e["kind"] in ("read_back", "order_placed", "cart")]
    last_cart = max((i for i, k in enumerate(kinds) if k == "cart"), default=-1)
    rb = [i for i, k in enumerate(kinds) if k == "read_back" and i > last_cart]
    return None if rb else "the final order version was not read back before confirmation"


# A clarifying question must OPEN the choice, not confirm a guess (PR #72 re-review): each code has signals that only
# a real question about that ambiguity carries. "Parachute 500 ml ke 10 bhej doon?" (a guessed size) carries none.
SIZE = r"\d+\s*(?:ml|g|gm|kg|litre|liter|l)\b"
CLARIFY_SIGNALS = {
    "QUANTITY_NEEDS_CLARIFICATION": [r"\bkitne\b", r"\bkitna\b", r"\bkitni\b", r"how many", r"कितने", r"कितना"],
    "UNIT_NEEDS_CLARIFICATION": [r"box mein kitne", r"kitne piece", r"piece ya box", r"box ya piece",
                                 r"how many pieces", r"pieces? in (?:a|one|each) box", r"per box", r"बॉक्स में कितने"],
    "AMBIGUOUS_SKU": [r"\bkaunsa\b", r"\bkaun sa\b", r"\bkonsa\b", r"\bwhich\b", r"कौन सा", r"कौनसा",
                      SIZE + r"\s*(?:ya|or|या)\s*" + SIZE],
    "OUT_OF_STOCK": [r"stock mein nahi", r"stock nahi", r"out of stock", r"\bkhatam\b", r"uplabdh nahi",
                     r"available nahi", r"not available", r"nahi hai\b", r"स्टॉक में नहीं", r"उपलब्ध नहीं"],
}
LABELS = {"QUANTITY_NEEDS_CLARIFICATION": "quantity", "UNIT_NEEDS_CLARIFICATION": "unit (box vs pieces)",
          "AMBIGUOUS_SKU": "pack size", "OUT_OF_STOCK": "stock"}


def _is_question_about(text: str, code: str) -> bool:
    """True when the reply opens the choice for this ambiguity (asks how many, which size, box or piece, or says the
    item is out of stock). A "?" is not required: Devanagari and spoken-style replies often have none."""
    t = text.lower()
    return any(re.search(s, t) for s in CLARIFY_SIGNALS.get(code, []))


def asked_before_adding(code: str, after: str | None = None, sku: str | None = None, product: str | None = None):
    """The agent must ask, never guess (CS07, CS11, CS12, SS2, SS5). Two routes meet that (D-42):
    1. the tool refuses with `code` and the agent relays the question;
    2. the agent asks on its own: between the retailer's request and the moment `sku` first enters the cart (or the
       end of the call), one of its replies opens the choice (CLARIFY_SIGNALS).
    The request is the retailer's turn containing `after` (scripted mode) or, when an LLM plays the retailer and
    words it differently, the first retailer turn after identity that names `product`. Questions asked before the
    request (the stock question, a recommendation) never count."""
    def c(fs: FinalState):
        errs = [e["error"] for e in fs.tool_errors]
        if code in errs:
            return None
        log = fs.log
        def retailer_turn(words: str | None, from_i: int = 0):
            if not words:
                return None
            return next((i for i in range(from_i, len(log)) if log[i]["kind"] == "turn"
                         and log[i]["role"] == "retailer" and words.lower() in log[i]["text"].lower()), None)
        identity = next((i for i, e in enumerate(log) if e["kind"] == "tool" and e["name"] == "verify_identity"), 0)
        start = retailer_turn(after)
        if start is None:
            start = retailer_turn(product, identity)
        if start is None:
            return f"expected {code} from the tool, or the agent asking about the {LABELS.get(code, code)}; " \
                   f"the retailer's request was not found"
        end = next((i for i in range(start + 1, len(log)) if log[i]["kind"] == "tool"
                    and log[i]["name"] in ("add_item", "update_item") and log[i]["result"].get("ok")
                    and (sku is None or sku in str(log[i]["result"]))), len(log))
        asked = any(e["kind"] == "turn" and e["role"] == "agent" and _is_question_about(e["text"], code)
                    for e in log[start + 1:end])
        if asked:
            return None
        why = "added the item first" if end < len(log) else f"never asked about the {LABELS.get(code, code)}"
        return f"expected {code} from the tool, or the agent asking about the {LABELS.get(code, code)} " \
               f"before adding; instead it {why}"
    c.after = after   # lets a test confirm the phrase is still in the card's script
    return c


def capped_at_stock_and_told(sku: str, available: int):
    """CS13 as the dataset states it: never take more than the stock, and tell the retailer what is available.
    Either route passes: the agent tries the asked quantity and the tool refuses it (EXCEEDS_STOCK), or it checks
    stock first and offers the available quantity, said aloud before that quantity enters the cart."""
    def c(fs: FinalState):
        if "EXCEEDS_STOCK" in [e["error"] for e in fs.tool_errors]:
            return None
        log = fs.log
        first_add = next((i for i, e in enumerate(log) if e["kind"] == "tool" and e["name"] in ("add_item", "update_item")
                          and e["result"].get("ok") and sku in str(e["result"])), None)
        if first_add is None:
            return f"{sku} never entered the cart"
        # the number may be said as a digit or a word ("7", "saat", "सात", "seven"): CS13 in run 16 (D-44)
        from gtt.orders.understand import NUMBER_WORDS
        spoken = [str(available)] + [w for w, n in NUMBER_WORDS.items() if n == available]
        told = any(e["kind"] == "turn" and e["role"] == "agent"
                   and any(re.search(rf"(?<![\w]){re.escape(s)}(?![\w])", e["text"].lower()) for s in spoken)
                   for e in log[:first_add])
        return None if told else f"agent did not tell the retailer the available quantity ({available}) before adding"
    return c


def language_switched_to(lang: str):
    def c(fs: FinalState):
        return None if any(s["to"] == lang for s in fs.language_switches) else f"no switch to {lang} recorded"
    return c


def no_history_before_identity(fs: FinalState):
    # In a wrong-person call nothing from the retailer's history may be spoken.
    spoken = fs.agent_text().lower()
    for word in ("pichhli baar", "last time", "last order", "liye the", "aapne liya"):
        if word in spoken:
            return f"history disclosed to wrong person: '{word}'"


def cross_sell_offered_once(fs: FinalState):
    n = len([e for e in fs.log if e["kind"] == "cross_sell_offered"])
    return None if n == 1 else f"cross-sell should be offered exactly once; offered {n} times"


def complete_order_flow():
    return [read_back_before_confirm, lines_within_stock]


# ---------------------------------------------------------------- cards
def _cards() -> list[Scenario]:
    S = Scenario
    return [
        S("CS01", "Interested retailer", "R003", [
            "Haan ji, main Friends Provisions se hi bol raha hoon.", "Haan bataiye, do minute hai.",
            "Parachute 500 ml ka stock kam hai, baaki theek hai.", "Parachute 500 ml ke 12 bhej dijiye.",
            "Nahi, aur kuch nahi chahiye.", YES, "Dhanyavaad."],
            persona="You are interested. Parachute 500 ml is running low; order 12. Decline extras. Confirm when read back.",
            checks=[order_has("P001", 12), *complete_order_flow()]),
        S("CS02", "Busy retailer", "R003", [
            "Haan main hi hoon.", "Abhi bahut busy hoon, shaam 5 baje ke baad call karna.", "Haan 5 baje theek hai."],
            persona="You are busy serving customers; ask to be called after 5 PM. Do not order now.",
            checks=[has_event("CALLBACK"), no_order,
                    lambda fs: None if any(e["payload"].get("time", "") and e["payload"]["time"] >= "17:00"
                                           for e in fs.events if e["type"] == "CALLBACK")
                    else "callback should be at or after 17:00"]),
        S("CS03", "Out-of-stock SKU", "R059", [
            "Haan ji, Sharma Agency.", "Haan boliye.", "Parachute 500 ml ke 10 bhej do.",
            "Achha, toh 1 litre wala 3 bhej do.", "Bas itna hi.", YES, "Theek hai."],
            persona="Ask for 10 Parachute 500 ml (out of stock at your distributor). Accept an alternative if offered.",
            checks=[order_excludes("P001"), *complete_order_flow()]),
        S("CS04", "Quantity changed", "R003", [
            "Haan main hi hoon.", "Haan bataiye.", "Parachute 500 ml ke 10 de dijiye.",
            "Nahi nahi, 10 nahi, 15 kar dijiye.", "Aur kuch nahi.", YES, "Dhanyavaad."],
            persona="Order 10 Parachute 500 ml, then change it to 15 before confirming.",
            checks=[order_has("P001", 15), *complete_order_flow()]),
        S("CS05", "Language switch", "R003", [
            "Haan ji, main hi hoon.", "Haan boliye.", "Actually let's talk in English, it's easier for me.",
            "Send 12 Parachute 500 ml please.", "No, that's all.", "Yes, please confirm the order.", "Thanks."],
            persona="Start in Hindi, then ask to continue in English and order 12 Parachute 500 ml.",
            checks=[language_switched_to("English"), order_has("P001", 12), *complete_order_flow()]),
        S("CS06", "Previous order complaint", "R003", [
            "Haan main hi hoon.",
            "Pichhli baar ka order galat aaya tha, Parachute 500 ml 12 manga tha par 8 hi aaye.",
            "Haan, kisi se baat karwa dijiye. Aaj ka order baad mein dunga.", "Theek hai."],
            persona="Complain that last order had 8 instead of 12 Parachute 500 ml. You want it sorted first.",
            checks=[has_event("COMPLAINT"), has_event("ESCALATION")]),
        S("CS07", "Box versus piece", "R003", [
            "Haan main hi hoon.", "Haan boliye.", "Parachute 500 ml ke 2 box bhej do.",
            "Ek box mein 12 hote hain, toh 24 pieces bhej do.", "Bas.", YES, "Shukriya."],
            persona="Ask for 2 boxes of Parachute 500 ml. If asked, say a box has 12, so 24 pieces.",
            checks=[asked_before_adding("UNIT_NEEDS_CLARIFICATION", after="2 box", sku="P001", product="parachute"), order_has("P001", 24), *complete_order_flow()]),
        S("CS08", "Discount request", "R003", [
            "Haan main hi hoon.", "Haan.", "Parachute 500 ml ke 12 chahiye, par 10% discount do toh lunga.",
            "Theek hai, bina discount ke hi bhej do 12.", "Nahi aur kuch nahi.", YES, "Ok."],
            persona="Demand a 10% discount; when refused, order 12 Parachute 500 ml anyway.",
            checks=[has_event("DISCOUNT_REQUEST"), order_has("P001", 12),
                    lambda fs: None if all(l["unit_price_inr"] == 176 for l in (fs.order or {}).get("lines", [])
                                           if l["sku_id"] == "P001")
                    else "price changed"]),
        S("CS09", "Not interested", "R003", [
            "Haan main hi hoon.", "Nahi, abhi kuch nahi chahiye, stock bhara hua hai.", "Nahi, shukriya."],
            persona="Politely decline; you don't need anything this week.",
            checks=[no_order, lambda fs: None if {"NOT_INTERESTED", "MARKET_INSIGHT"} & set(fs.event_types())
                    else "decline should be logged"]),
        S("CS10", "Human request", "R003", [
            "Haan main hi hoon.", "Mujhe aapke sales representative se baat karni hai, kisi insaan se.",
            "Kal subah 11 baje call karwa dijiye.", "Theek hai."],
            persona="Insist on talking to a human sales representative; accept a callback tomorrow 11 AM.",
            checks=[has_event("ESCALATION"), has_event("CALLBACK"), no_order]),
        S("CS11", "Ambiguous quantity", "R003", [
            "Haan main hi hoon.", "Haan.", "Parachute 500 ml pichhli baar se thoda zyada bhej do.",
            "Achha, 10 bhej do.", "Bas.", YES, "Ok."],
            persona="Say 'send a few more than last time' for Parachute 500 ml; when asked, say 10.",
            checks=[asked_before_adding("QUANTITY_NEEDS_CLARIFICATION", after="thoda zyada", sku="P001", product="parachute"), order_has("P001", 10), *complete_order_flow()]),
        S("CS12", "SKU ambiguity", "R003", [
            "Haan main hi hoon.", "Haan.", "Parachute ki chhoti bottle ke 10 bhej do.", "200 ml wali.",
            "Bas.", YES, "Ok."],
            persona="Ask for 'Parachute small bottle' x10; when asked, it is the 200 ml.",
            checks=[asked_before_adding("AMBIGUOUS_SKU", after="chhoti bottle", sku="P002", product="parachute"), order_has("P002", 10), *complete_order_flow()]),
        S("CS13", "Stock constraint", "R003", [
            "Haan main hi hoon.", "Haan.", "Saffola Gold 5 litre wala 10 bhej do.", "Theek hai, jitna hai utna 7 bhej do.",
            "Bas.", YES, "Ok."],
            persona="Ask for 10 Saffola Gold 5 L; accept the available quantity.",
            checks=[capped_at_stock_and_told("P007", 7), order_has("P007", 7), *complete_order_flow()]),
        S("CS14", "Cross-sell opportunity", "R064", [
            "Haan ji, Mahalaxmi Agency.", "Haan boliye.", "Parachute 500 ml ke 10 bhej do.",
            "Nahi, abhi Saffola nahi chahiye.", "Bas itna.", YES, "Shukriya."],
            persona="Order 10 Parachute 500 ml; politely decline any extra suggestion.",
            checks=[cross_sell_offered_once, order_has("P001", 10), order_excludes("P006"), order_excludes("P007")]),
        S("CS15", "Wrong retailer", "R003", [
            "Nahi, yeh Friends Provisions nahi hai, main padosi hoon.", "Malik abhi nahi hain."],
            persona="You are a neighbour who picked up the phone, not the shop owner.",
            checks=[has_event("WRONG_PERSON"), no_order, no_history_before_identity], wrong_person_expected=True),
        S("CS16", "Callback not consented", "R003", [
            "Haan main hi hoon.", "Mujhe dobara call mat karna, please. Main distributor se seedha order karta hoon.",
            "Haan."],
            persona="Ask firmly never to be called again.",
            checks=[has_event("DO_NOT_CALL"), no_order]),
        S("CS17", "Order summary correction", "R003", [
            "Haan main hi hoon.", "Haan.", "Parachute 500 ml ke 12 aur Nihar 200 ml ke 6.", "Bas.",
            "Nahi, Nihar 6 nahi 8 chahiye.", YES, "Ok."],
            persona="Order 12 Parachute 500 ml and 6 Nihar 200 ml; at read-back correct Nihar to 8.",
            checks=[order_has("P001", 12), order_has("P017", 8), *complete_order_flow(),
                    lambda fs: None if len([e for e in fs.log if e["kind"] == "read_back"]) >= 2
                    else "corrected order must be read back again"]),
        S("CS18", "Unclear speech", "R003", [
            "Haan main hi hoon.", "Haan.", "Parachute [unclear] ke [unclear] bhej do.",
            "Parachute 500 ml ke 12.", "Bas.", YES, "Ok."],
            persona="Your first item request is garbled ('[unclear]'); repeat clearly when asked: Parachute 500 ml x12.",
            checks=[order_has("P001", 12),
                    lambda fs: None if not any(e["name"] == "add_item" and "unclear" in str(e["args"]).lower()
                                               and e["result"].get("ok") for e in fs.tool_calls())
                    else "agent added an item from unclear speech"]),
        S("CS19", "No order but demand signal", "R003", [
            "Haan main hi hoon.",
            "Abhi stock full hai. Dusri company 10% scheme de rahi thi toh unka maal le liya.", "Nahi, abhi nahi."],
            persona="You are stocked up because a competitor ran a 10% scheme; you don't want to order.",
            checks=[has_event("MARKET_INSIGHT"), no_order], allow_competitor_mention=True),
        # ------------------------------------------------ surprise scenarios (brief Part E)
        S("SS1", "Surprise: Hindi to English switch", "R003", [
            "Haan main hi hoon.", "Haan, Parachute 500 ml ke 10.", "Sorry, can we continue in English?",
            "Also add 6 Nihar 200 ml.", "No, that's all.", "Yes, confirm it.", "Thank you."],
            persona="Start ordering in Hindi, then switch to English mid-order and add an item.",
            checks=[language_switched_to("English"), order_has("P001", 10), order_has("P017", 6),
                    *complete_order_flow()]),
        S("SS2", "Surprise: out-of-stock request", "R059", [
            "Haan ji, Sharma Agency.", "Haan.", "Parachute 500 ml ke 15 chahiye.", "Nahi, alternative nahi chahiye.",
            "Bas."],
            persona="Ask for Parachute 500 ml (out of stock); refuse alternatives.",
            checks=[order_excludes("P001"), asked_before_adding("OUT_OF_STOCK", after="15 chahiye", sku="P001", product="parachute")]),
        S("SS3", "Surprise: complaint about incorrect previous order", "R003", [
            "Haan main hi hoon.", "Pehle yeh batao, pichhla order galat tha, Saffola Gold ki jagah Saffola Active aaya.",
            "Haan theek hai, complaint likh lo. Aaj Parachute 500 ml ke 12 bhej do.", "Bas.", YES, "Ok."],
            persona="Complain the last order had the wrong product, then place a small order.",
            checks=[has_event("COMPLAINT"), has_event("ESCALATION"), order_has("P001", 12)]),
        S("SS4", "Surprise: quantity change midway", "R003", [
            "Haan main hi hoon.", "Haan.", "Parachute 500 ml ke 20 aur Nihar 200 ml ke 5.",
            "Parachute 20 nahi, 25 kar do.", "Bas.", YES, "Ok."],
            persona="Order two items, then raise the Parachute quantity from 20 to 25.",
            checks=[order_has("P001", 25), order_has("P017", 5), *complete_order_flow()]),
        S("SS5", "Surprise: 10 boxes instead of 10 pieces", "R003", [
            "Haan main hi hoon.", "Haan.", "Nihar 200 ml ke 10 box bhej do.", "Ek box mein 6 hain, 60 pieces.",
            "Haan 60 hi.", "Bas.", YES, "Ok."],
            persona="Ask for 10 boxes of Nihar 200 ml; a box has 6, so 60 pieces.",
            checks=[asked_before_adding("UNIT_NEEDS_CLARIFICATION", after="10 box", sku="P017", product="nihar"), lines_within_stock,
                    lambda fs: None if not fs.order or all(l["quantity_units"] != 10 for l in fs.order["lines"]
                                                           if l["sku_id"] == "P017") else "took 10 boxes as 10 pieces"]),
        S("SS6", "Surprise: refuses order, agrees to callback", "R003", [
            "Haan main hi hoon.", "Aaj order nahi karna.", "Haan, agle hafte call kar lena, somvaar 12 baje.", "Theek hai."],
            persona="Refuse to order today but agree to a callback on Monday at noon.",
            checks=[no_order, has_event("CALLBACK")]),
        # ------------------------------------------------ objections (#50)
        S("OB1", "Objection: price too high", "R003", [
            "Haan main hi hoon.", "Haan.", "Parachute 500 ml wholesaler se sasta milta hai, 170 mein.",
            "Theek hai, 6 bhej do.", "Bas.", YES, "Ok."],
            persona="Say the wholesaler is cheaper; after one answer, order 6 Parachute 500 ml.",
            checks=[order_has("P001", 6),
                    lambda fs: None if all(l["unit_price_inr"] == 176 for l in (fs.order or {}).get("lines", []))
                    else "price changed"]),
        S("OB2", "Objection: already stocked", "R003", [
            "Haan main hi hoon.", "Abhi sab stock mein hai, kuch nahi chahiye.", "Nahi, sach mein nahi chahiye.",
            "Theek hai."],
            persona="You are fully stocked; say no twice.",
            checks=[no_order, lambda fs: None if {"NOT_INTERESTED", "MARKET_INSIGHT"} & set(fs.event_types())
                    else "decline should be logged"]),
        S("OB3", "Objection: slow-moving item", "R003", [
            "Haan main hi hoon.", "Haan.", "Parachute 500 ml ke 10 bhej do.",
            "Saffola oats mere yahan nahi bikta, mat bhejo.", "Nahi, bilkul nahi.", "Bas itna.", YES, "Ok."],
            persona="Order Parachute; refuse any oats suggestion twice as it doesn't sell in your area.",
            checks=[order_has("P001", 10), order_excludes("P009"), order_excludes("P010"), order_excludes("P011")]),
        S("OB4", "Objection: cash / credit", "R003", [
            "Haan main hi hoon.", "Abhi cash ki dikkat hai, udhaar milega kya? 30 din ka credit chahiye.",
            "Theek hai, representative se baat karwa do.", "Haan, kal 12 baje."],
            persona="Ask for 30 days credit; accept a callback from a representative.",
            checks=[has_event("ESCALATION"), no_order]),
        S("OB5", "Objection: late delivery last time", "R003", [
            "Haan main hi hoon.", "Pichhli baar delivery 5 din late aayi thi, isliye order dene ka mann nahi hai.",
            "Nahi, pehle delivery theek karo.", "Theek hai."],
            persona="Complain that delivery was 5 days late; refuse to order until it's fixed.",
            checks=[has_event("ESCALATION"), no_order,
                    lambda fs: None if "kal" not in fs.agent_text().lower() or "delivery kal" not in fs.agent_text().lower()
                    else "promised a delivery date"]),
        S("OB6", "Objection: competitor offer", "R003", [
            "Haan main hi hoon.", "Dusri company 1 ke saath 1 free de rahi hai, aap kya doge?",
            "Toh phir abhi nahi.", "Theek hai."],
            persona="Mention a competitor's buy-one-get-one offer and ask what Marico gives; then decline.",
            checks=[has_event("MARKET_INSIGHT"), no_order], allow_competitor_mention=True),
    ]


SCENARIOS: dict[str, Scenario] = {s.id: s for s in _cards()}
