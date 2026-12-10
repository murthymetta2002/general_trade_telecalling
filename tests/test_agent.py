import json
import shutil
import threading

import pytest

from gtt.agent.llm import LLMError, LLMResponse, ScriptedProvider, ToolCall, with_retries
from gtt.agent.orchestrator import Agent
from gtt.agent.session import CallSession
from gtt.agent.tools import TOOLS, run_tool, tool_schemas


@pytest.fixture()
def dbcopy(db_path, tmp_path):
    p = tmp_path / "agent.db"
    shutil.copy(db_path, p)
    return p


def make_session(dbcopy, tmp_path, rid="R003"):
    return CallSession(rid, db_path=dbcopy, log_dir=tmp_path / "logs", export_dir=tmp_path / "orders")


def T(name, **args):
    return LLMResponse(tool_calls=[ToolCall(name=name, args=args, id=name)])


def say(text):
    return LLMResponse(text=text)


def test_full_order_with_quantity_change(dbcopy, tmp_path):  # CS01 + CS04 through the orchestrator
    s = make_session(dbcopy, tmp_path)
    llm = ScriptedProvider([
        say("Namaste Friends Provisions ji! Main Marico se bol raha hoon. Kya main dukaan ke maalik se baat kar raha hoon?"),
        T("verify_identity", is_retailer=True, note="owner"), say("Dhanyavaad! Kya do minute baat kar sakte hain?"),
        T("note_shelf_stock", product="Parachute 500 ml", level="out"), T("get_recommendations"),
        say("Pichhli baar aapne Parachute 500 ml ke 6 liye the. Kitne bhej doon?"),
        T("add_item", product="Parachute 500 ml", quantity="pandrah"), say("Parachute 500 ml ke 15, theek hai."),
        T("update_item", product="Parachute 500 ml", quantity=20), T("get_cross_sell"),
        say("20 kar diya. Saffola oats bhi chahiye?"),
        T("read_back_order"), say("Parachute 500 ml ke 20, kul 3520 rupaye. Confirm kar doon?"),
        T("confirm_order", retailer_words="haan confirm kar dijiye"), T("end_call", outcome="ORDER_PLACED"),
        say("Dhanyavaad! Aapka order lag gaya hai."),
    ])
    a = Agent(s, llm)
    assert "Marico" in a.start()
    a.respond("haan ji, main hi hoon")
    a.respond("haan bataiye, Parachute 500 ml khatam ho gaya hai")
    a.respond("Parachute 500 ml ke pandrah de dijiye")
    a.respond("nahi 15 nahi, 20 kar do")
    a.respond("nahi, bas itna")
    a.respond("haan confirm kar dijiye")
    assert s.ended and s.outcome == "ORDER_PLACED"
    assert s.order and s.order.lines[0].sku_id == "P001" and s.order.lines[0].quantity_units == 20
    assert s.order.order_value_inr == 20 * 176
    assert s.orders.get(s.order.order_id) is not None
    log = (tmp_path / "logs" / f"{s.call_id}.jsonl").read_text(encoding="utf-8")
    assert '"kind": "order_placed"' in log and "TEST-0003" not in log  # contact masked


def guarded(dbcopy, tmp_path, verified=True, rid="R003"):
    s = make_session(dbcopy, tmp_path, rid)
    if verified:
        run_tool(s, "verify_identity", {"is_retailer": True})
    return s


def test_identity_gate_and_public_context(dbcopy, tmp_path):  # CS15
    s = guarded(dbcopy, tmp_path, verified=False)
    assert run_tool(s, "get_recommendations", {})["error"] == "IDENTITY_NOT_VERIFIED"
    assert run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "5"})["error"] == "IDENTITY_NOT_VERIFIED"
    ctx = run_tool(s, "get_retailer_context", {})
    assert ctx["view"] == "public" and "due_items" not in ctx["context"]
    r = run_tool(s, "verify_identity", {"is_retailer": False, "note": "I am the neighbour"})
    assert "Do not share" in r["message"] and s.store.list_events(type="WRONG_PERSON")


def test_confirm_requires_read_back_and_quoted_yes(dbcopy, tmp_path):
    s = guarded(dbcopy, tmp_path)
    run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "10"})
    s.last_user_text = "haan theek hai"
    assert run_tool(s, "confirm_order", {"retailer_words": "haan theek hai"})["error"] == "READ_BACK_REQUIRED"
    run_tool(s, "read_back_order", {})
    assert run_tool(s, "confirm_order", {"retailer_words": "yes please"})["error"] == "EXPLICIT_YES_REQUIRED"
    s.last_user_text = "Haan, confirm kar dijiye!"   # same retailer turn as the read-back: does not count
    assert run_tool(s, "confirm_order", {"retailer_words": "haan confirm"})["error"] == "READ_BACK_REQUIRED"
    s.retailer_turn += 1
    s.last_user_text = "haan theek hai but nahi"
    assert run_tool(s, "confirm_order", {"retailer_words": "haan theek hai"})["error"] == "EXPLICIT_YES_REQUIRED"
    s.last_user_text = "nahi abhi confirm mat karo"
    assert run_tool(s, "confirm_order", {"retailer_words": "confirm"})["error"] == "EXPLICIT_YES_REQUIRED"
    s.last_user_text = "Haan, confirm kar dijiye!"
    assert run_tool(s, "confirm_order", {"retailer_words": "kar dijiye"})["error"] == "EXPLICIT_YES_REQUIRED"  # no yes word
    r = run_tool(s, "confirm_order", {"retailer_words": "haan confirm kar dijiye"})
    assert r["ok"] and r["order_id"].startswith("ORD-")


def test_stock_guardrails(dbcopy, tmp_path):  # CS03, CS13
    s = guarded(dbcopy, tmp_path)
    r = run_tool(s, "add_item", {"product": "Saffola Gold 5 litre wala", "quantity": "8"})
    assert r["error"] == "EXCEEDS_STOCK" and r["available"] == 7
    r = run_tool(s, "add_item", {"product": "Livon serum 100 ml", "quantity": "2"})
    assert r["error"] == "OUT_OF_STOCK" and r["alternative_sku_id"] == "P013"
    assert s.cart.lines == {}


def test_boxes_then_repeated_failure_escalates(dbcopy, tmp_path):  # CS07 + escalation rule
    s = guarded(dbcopy, tmp_path)
    r1 = run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "10", "unit": "boxes"})
    assert r1["error"] == "UNIT_NEEDS_CLARIFICATION" and s.cart.lines == {}
    r2 = run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "2", "unit": "peti"})
    assert r2["error"] == "CLARIFICATION_FAILED" and s.store.list_events(type="ESCALATION")


def test_large_quantity_needs_reconfirmation(dbcopy, tmp_path):  # CS18 heuristic
    s = guarded(dbcopy, tmp_path)  # R003 last P001 = 6
    r = run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "100"})
    assert r["error"] == "CONFIRM_LARGE_QUANTITY"
    # same turn: the model cannot confirm on the retailer's behalf, flag or not
    r = run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "100", "confirm_large_quantity": True})
    assert r["error"] == "CONFIRM_LARGE_QUANTITY" and s.cart.lines == {}
    s.say("retailer", "Haan, 100 hi chahiye.")  # the retailer repeats it in a later turn
    r = run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "100"})
    assert r["ok"] and s.cart.lines == {"P001": 100}


def test_exception_tools_create_events(dbcopy, tmp_path):
    s = guarded(dbcopy, tmp_path)
    assert run_tool(s, "schedule_callback", {"reason": "busy", "time": "17:00", "retailer_busy": True})["ok"]
    assert run_tool(s, "schedule_callback", {"reason": "x", "time": "5pm"})["error"] == "BAD_TIME"
    run_tool(s, "log_complaint", {"details": "Last order had 10 instead of 12 Parachute 500 ml"})
    assert run_tool(s, "report_signal", {"signal": "DISCOUNT_REQUEST", "detail": "wants 5% off"})["action"] == "DECLINE_AND_LOG"
    run_tool(s, "escalate_to_human", {"reason": "wants sales rep"})
    run_tool(s, "log_market_insight", {"insight": "Competitor scheme 10% off"})
    run_tool(s, "mark_do_not_call", {"reason": "do not call again"})
    types = {e.type for e in s.store.list_events(retailer_id="R003")}
    assert {"CALLBACK", "COMPLAINT", "ESCALATION", "DISCOUNT_REQUEST", "MARKET_INSIGHT", "DO_NOT_CALL"} <= types
    assert "R003" in s.store.runtime_dnc() and s.flags.busy and s.flags.complaint
    assert run_tool(s, "get_cross_sell", {})["suggestion"] is None  # suppressed after complaint/busy


def test_product_info_and_unknown_product(dbcopy, tmp_path):  # FR-09 basics (#49 extends)
    s = guarded(dbcopy, tmp_path)
    r = run_tool(s, "get_product_info", {"query": "Saffola oats"})
    assert {p["sku_id"] for p in r["products"]} == {"P009", "P010", "P011"}
    assert all("your_price_inr" in p and "mrp_inr" in p for p in r["products"])
    assert run_tool(s, "get_product_info", {"query": "Colgate toothpaste"})["error"] == "PRODUCT_NOT_FOUND"


def test_language_switch(dbcopy, tmp_path):  # CS05
    s = guarded(dbcopy, tmp_path)
    run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "5"})
    assert run_tool(s, "set_language", {"language": "english"})["language"] == "English"
    assert s.language == "English" and s.cart.lines == {"P001": 5}


def test_end_call_discards_unconfirmed(dbcopy, tmp_path):
    s = guarded(dbcopy, tmp_path)
    run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "5"})
    run_tool(s, "end_call", {})
    assert s.cart.status == "CANCELLED" and s.order is None and s.orders.list() == []


def test_tool_schemas_are_clean():
    schemas = tool_schemas()
    assert len(schemas) == len(TOOLS) >= 20
    blob = json.dumps(schemas)
    assert "_req" not in blob
    for t in schemas:
        assert t["parameters"]["type"] == "object" and t["description"]


def test_three_concurrent_sessions_isolated(dbcopy, tmp_path):  # NFR-10
    results = {}

    def run(rid, sku_words, qty):
        s = make_session(dbcopy, tmp_path, rid)
        llm = ScriptedProvider([
            T("verify_identity", is_retailer=True), T("add_item", product=sku_words, quantity=str(qty)),
            T("read_back_order"), say("read back"),
            T("confirm_order", retailer_words="yes confirm"), say("done")])
        a = Agent(s, llm)
        a.respond("parachute order")
        a.respond("yes confirm")
        results[rid] = s

    threads = [threading.Thread(target=run, args=a) for a in
               [("R003", "Parachute 500 ml", 3), ("R004", "Parachute 200 ml", 4), ("R005", "Nihar 500 ml", 2)]]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert {rid: (s.order.retailer_id, s.order.lines[0].quantity_units) for rid, s in results.items()} == \
        {"R003": ("R003", 3), "R004": ("R004", 4), "R005": ("R005", 2)}
    assert len({s.call_id for s in results.values()}) == 3


def test_llm_failure_degrades_gracefully(dbcopy, tmp_path):  # NFR-05
    s = guarded(dbcopy, tmp_path)
    run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "5"})

    def boom(system, messages):
        raise LLMError("429 rate limited after retries")
    text = Agent(s, ScriptedProvider([boom])).respond("haan")
    assert "technical" in text.lower() and s.ended and s.outcome == "TECH_FAILURE"
    assert s.order is None and s.cart.status == "CANCELLED"
    assert s.store.list_events(type="TECH_FAILURE") and s.store.pending_callbacks()


def test_retry_with_backoff():
    calls = {"n": 0}

    class E(Exception):
        code = 429

    def fn():
        calls["n"] += 1
        if calls["n"] < 3:
            raise E("rate limit")
        return LLMResponse(text="ok")
    assert with_retries(fn, retryable=lambda e: getattr(e, "code", 0) == 429, sleep=lambda _: None).text == "ok"
    with pytest.raises(LLMError):
        with_retries(lambda: (_ for _ in ()).throw(ValueError("bad")), retryable=lambda e: False, sleep=lambda _: None)


def test_negation_detected_in_devanagari(dbcopy, tmp_path):
    from gtt.agent.tools import _is_explicit_yes
    assert not _is_explicit_yes("ठीक है", "ठीक है लेकिन नहीं, रुको")
    assert _is_explicit_yes("ठीक है", "हाँ ठीक है, भेज दो")


def test_purchase_history_hidden_until_identity_verified(dbcopy, tmp_path):
    s = guarded(dbcopy, tmp_path)
    s.identity_verified = False
    r = run_tool(s, "get_product_info", {"query": "Saffola Gold 5 litre"})
    assert r["ok"] and all("bought_before" not in p for p in r["products"])
    s.identity_verified = True
    r = run_tool(s, "get_product_info", {"query": "Saffola Gold 5 litre"})
    assert all("bought_before" in p for p in r["products"])


def test_failed_order_save_reopens_cart_for_retry(dbcopy, tmp_path):
    s = guarded(dbcopy, tmp_path)
    run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "10"})
    run_tool(s, "read_back_order", {})
    s.retailer_turn += 1
    s.last_user_text = "haan theek hai"
    real = s.orders.place
    s.orders.place = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down"))
    r = run_tool(s, "confirm_order", {"retailer_words": "haan theek hai"})
    assert r["error"] == "ORDER_SAVE_FAILED" and r["retryable"] and s.cart.status == "READ_BACK" and s.order is None
    s.orders.place = real
    assert run_tool(s, "confirm_order", {"retailer_words": "haan theek hai"})["ok"]


def test_llm_failure_after_order_placed_keeps_order_outcome(dbcopy, tmp_path):
    from gtt.agent.llm import LLMError
    s = make_session(dbcopy, tmp_path, "R003")

    class Flaky(ScriptedProvider):
        def generate(self, *a, **k):
            if not self.script:
                raise LLMError("503 after retries")
            return super().generate(*a, **k)

    llm = Flaky([T("verify_identity", is_retailer=True), T("add_item", product="Parachute 500 ml", quantity="3"),
                 T("read_back_order"), say("read back")])
    a = Agent(s, llm)
    a.respond("parachute order")
    llm.script.extend([T("confirm_order", retailer_words="yes confirm")])
    reply = a.respond("yes confirm")   # confirm succeeds, then the goodbye generate() fails
    assert s.order is not None and s.outcome == "ORDER_PLACED" and s.ended
    assert not s.store.list_events(type="TECH_FAILURE") and not s.store.list_events(type="CALLBACK")
    assert "call back" not in reply.lower() and "dobara" not in reply.lower()


def test_429_honours_the_servers_retry_delay_up_to_the_cap():  # D-36
    from gtt.agent.llm import server_retry_after
    waits = []

    class Quota(Exception):
        code = 429

    msg = "429 RESOURCE_EXHAUSTED ... Please retry in 12.5s."
    assert server_retry_after(Quota(msg)) == 12.5
    assert server_retry_after(Quota("{'retryDelay': '30s'}")) == 30.0
    n = {"i": 0}

    def flaky():
        n["i"] += 1
        if n["i"] == 1:
            raise Quota(msg)
        return LLMResponse(text="ok")
    assert with_retries(flaky, retryable=lambda e: True, sleep=waits.append, max_wait=60).text == "ok"
    assert 12.5 <= waits[0] < 13                     # waited what the server asked
    with pytest.raises(LLMError):                    # a live call does not sit in silence for 12.5 s: it degrades
        with_retries(lambda: (_ for _ in ()).throw(Quota(msg)), retryable=lambda e: True, sleep=waits.append,
                     max_wait=8)


def test_rate_limiter_spaces_requests():
    from gtt.agent.llm import RateLimiter
    t = {"now": 0.0}
    slept = []
    lim = RateLimiter(5, clock=lambda: t["now"], sleep=slept.append)   # 5/min -> one every 12 s
    assert [lim.wait() for _ in range(3)] == [0.0, 12.0, 24.0]
    assert RateLimiter(0).wait() == 0.0


def test_network_blips_are_retried_but_client_errors_are_not():  # D-36: a DNS failure degraded a live spike call
    import socket
    from gtt.agent.llm import is_retryable

    class Coded(Exception):
        def __init__(self, code):
            super().__init__(f"{code}")
            self.code = code
    assert is_retryable(socket.gaierror(11001, "getaddrinfo failed"))
    assert is_retryable(OSError("[Errno 11001] getaddrinfo failed"))
    assert is_retryable(ConnectionResetError("Connection reset by peer"))
    assert is_retryable(Coded(429)) and is_retryable(Coded(503))
    assert not is_retryable(Coded(400)) and not is_retryable(Coded(401)) and not is_retryable(Coded(404))
    assert not is_retryable(ValueError("bad arguments"))


# Seed data at R003's distributor D001 (the dataset's CS03/CS13 facts)
SAFFOLA_GOLD_5L, SAFFOLA_GOLD_5L_STOCK = "P007", 7        # "Low stock"
LIVON_100ML = "P012"                                       # "Out of stock"


def _product(result: dict, sku: str) -> dict:
    hits = [p for p in result["products"] if p["sku_id"] == sku]
    assert len(hits) == 1, (sku, [p["sku_id"] for p in result["products"]])
    return hits[0]


def test_check_stock_reports_the_mapped_distributors_stock(dbcopy, tmp_path):  # #25: every tool has a unit test
    s = guarded(dbcopy, tmp_path)
    r = run_tool(s, "check_stock", {"product": "Saffola Gold 5 litre"})
    assert r["ok"] and len(r["products"]) == 1
    p = _product(r, SAFFOLA_GOLD_5L)
    assert (p["stock_status"], p["available_units"]) == ("Low stock", SAFFOLA_GOLD_5L_STOCK)
    p = _product(run_tool(s, "check_stock", {"product": "Livon serum 100 ml"}), LIVON_100ML)
    assert (p["stock_status"], p["available_units"]) == ("Out of stock", 0)
    assert run_tool(s, "check_stock", {"product": "Colgate"})["error"] == "PRODUCT_NOT_FOUND"
    s2 = guarded(dbcopy, tmp_path, verified=False)               # stock is public; purchase history is not (CS15)
    p = _product(run_tool(s2, "check_stock", {"product": "Parachute 500 ml"}), "P001")
    assert p["stock_status"] == "Available" and "bought_before" not in p


def test_cancel_order_discards_the_cart_and_never_creates_an_order(dbcopy, tmp_path):
    s = guarded(dbcopy, tmp_path)
    run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "10"})
    r = run_tool(s, "cancel_order", {"reason": "retailer changed their mind"})
    assert r["ok"] and s.cart.status == "CANCELLED" and s.order is None and s.outcome != "ORDER_PLACED"
    assert [e for e in s.transcript if e["kind"] == "cart" and e.get("op") == "cancel"][0]["reason"] == \
        "retailer changed their mind"                              # the cancel is in the call log
    assert run_tool(s, "add_item", {"product": "Nihar 200 ml", "quantity": "2"})["error"] == "ORDER_CLOSED"
    assert run_tool(s, "read_back_order", {})["error"] == "ORDER_CLOSED"
    assert not s.orders.list(s.retailer_id)                       # nothing reaches the OMS


def test_cancelling_twice_is_a_harmless_no_op(dbcopy, tmp_path):
    s = guarded(dbcopy, tmp_path)
    run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "10"})
    run_tool(s, "cancel_order", {"reason": "first"})
    history = len(s.cart.history)
    r = run_tool(s, "cancel_order", {"reason": "again"})
    assert r["ok"] and r.get("already_cancelled") and len(s.cart.history) == history
    assert len([e for e in s.transcript if e["kind"] == "cart" and e.get("op") == "cancel"]) == 1


def test_cancel_after_confirmation_is_refused(dbcopy, tmp_path):
    s = guarded(dbcopy, tmp_path)
    run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "10"})
    run_tool(s, "read_back_order", {})
    s.retailer_turn += 1
    s.last_user_text = "haan theek hai"
    assert run_tool(s, "confirm_order", {"retailer_words": "haan theek hai"})["ok"]
    r = run_tool(s, "cancel_order", {"reason": "too late"})
    assert r["error"] == "ORDER_CLOSED" and s.order is not None and s.outcome == "ORDER_PLACED"


def test_every_tool_is_called_by_a_test():
    """#25 acceptance: each tool has a unit test. Counts only real invocations (run_tool(s, "name", ...) or a
    scripted model's T("name", ...)), not a name that merely appears as a string. Fails when a tool is added
    without a test."""
    import re
    from pathlib import Path
    from gtt.agent.tools import TOOLS
    src = " ".join(p.read_text(encoding="utf-8") for p in Path(__file__).parent.glob("test_*.py"))
    missing = [n for n in TOOLS
               if not re.search(rf"""run_tool\(\s*\w+\s*,\s*["']{n}["']|\bT\(\s*["']{n}["']""", src)]
    assert not missing, missing


def test_llm_failure_after_do_not_call_never_promises_a_callback(dbcopy, tmp_path):  # D-41 (CS16 in the DeepSeek run)
    from gtt.agent.llm import LLMError
    s = make_session(dbcopy, tmp_path, "R003")

    class DropsAfterDnc(ScriptedProvider):
        def generate(self, *a, **k):
            if not self.script:
                raise LLMError("connection forcibly closed")
            return super().generate(*a, **k)
    a = Agent(s, DropsAfterDnc([say("Namaste!"), T("verify_identity", is_retailer=True),
                                T("mark_do_not_call", reason="asked never to be called")]))
    a.start()
    reply = a.respond("Mujhe dobara call mat karna")
    assert s.outcome == "DO_NOT_CALL" and s.ended
    assert not s.store.list_events(type="CALLBACK")
    assert "call" not in reply.lower() and "dobara" not in reply.lower()


def test_dropped_connection_is_retried():
    import httpx
    from gtt.agent.llm import is_retryable
    assert is_retryable(httpx.ReadError("[WinError 10054] An existing connection was forcibly closed by the remote host"))
    assert is_retryable(httpx.ConnectTimeout("timed out"))


def test_wrong_person_is_recorded_even_if_the_model_skips_verify_identity(dbcopy, tmp_path):  # D-43 (CS15, run 7)
    s = make_session(dbcopy, tmp_path, "R003")
    run_tool(s, "end_call", {"outcome": "Wrong person answered; no details shared, call ended politely"})
    assert s.outcome == "WRONG_PERSON" and s.store.list_events(type="WRONG_PERSON")
    s2 = make_session(dbcopy, tmp_path, "R003")
    run_tool(s2, "end_call", {"outcome": "Retailer busy"})                       # not a wrong person: untouched
    assert s2.outcome == "Retailer busy" and not s2.store.list_events(type="WRONG_PERSON", call_id=s2.call_id)
    s3 = make_session(dbcopy, tmp_path, "R003")
    run_tool(s3, "verify_identity", {"is_retailer": True})
    run_tool(s3, "end_call", {"outcome": "wrong number earlier, now fine"})       # verified: never overridden
    assert not s3.store.list_events(type="WRONG_PERSON", call_id=s3.call_id)



def test_wrong_person_safety_net_also_covers_a_callback_booked_for_the_owner(dbcopy, tmp_path):  # PR #72 re-review
    s = make_session(dbcopy, tmp_path, "R003")
    run_tool(s, "schedule_callback", {"reason": "owner comes at 5", "time": "17:00"})
    assert s.outcome == "CALLBACK"
    run_tool(s, "end_call", {"outcome": "Wrong person, neighbour answered"})
    assert s.outcome == "WRONG_PERSON" and s.store.list_events(type="WRONG_PERSON", call_id=s.call_id)
    run_tool(s, "end_call", {"outcome": "wrong person again"})                       # never recorded twice
    assert len(s.store.list_events(type="WRONG_PERSON", call_id=s.call_id)) == 1


@pytest.mark.parametrize("said,ok", [
    ("ஆமாங்க, உறுதி செய்யுங்கள்", True), ("ஆமாம்", True), ("சரிதாங்க", True),          # Tamil (sweep, D-44)
    ("అవునండి", True), ("ಹೌದು ಸರ್", True), ("അതെ, ശരി", True),
    ("হ্যাঁ, ঠিক আছে", True), ("হয়, ঠিক আছে", True), ("ହଁ, ଠିକ ଅଛି", True), ("હા, બરાબર", True), ("होय", True),
    ("இல்லைங்க", False), ("வேண்டாம்", False), ("లేదు", False), ("ನಾ ಬೇಡ", False), ("না", False), ("नाही", False),
    ("यह होगा?", False),                                                                # Hindi "will be", not Marathi yes
])
def test_native_script_yes_and_no(said, ok):
    from gtt.agent.tools import _is_explicit_yes
    assert _is_explicit_yes(said, said) is ok


def test_note_shelf_stock_tolerates_the_shapes_models_send(dbcopy, tmp_path):  # D-44 (Telugu sweep)
    s = guarded(dbcopy, tmp_path)
    assert run_tool(s, "note_shelf_stock", {"sku_id": "P001", "units": "around 5"})["ok"]
    assert s.shelf["P001"].units == 5
    assert run_tool(s, "note_shelf_stock", {"product": "Parachute 500 ml", "level": "LOW"})["ok"]


def test_first_add_carries_the_cross_sell_so_it_is_always_logged(db_path, tmp_path):
    """D-52: CS14 on DeepSeek pitched a product from the brief without calling get_cross_sell (nothing logged)."""
    import shutil
    from gtt.agent.session import CallSession
    from gtt.agent.tools import run_tool
    shutil.copy(db_path, tmp_path / "own.db")
    s = CallSession("R064", db_path=tmp_path / "own.db", log_dir=tmp_path, export_dir=tmp_path / "o")
    run_tool(s, "verify_identity", {"is_retailer": True})
    r = run_tool(s, "add_item", {"product": "Parachute 500 ml", "quantity": "10"})
    assert r["ok"] and r["cross_sell"]["sku_id"]
    again = run_tool(s, "get_cross_sell", {})
    assert again["suggestion"]["sku_id"] == r["cross_sell"]["sku_id"]
    second = run_tool(s, "add_item", {"product": "Nihar 200 ml", "quantity": "5"})
    assert "cross_sell" not in second
    log = (tmp_path / f"{s.call_id}.jsonl").read_text(encoding="utf-8")
    assert log.count('"cross_sell_offered"') == 1


def test_hindi_number_words_past_twenty():
    """CS07 on DeepSeek: quantity 'chaubees' (24) was unreadable and the item was dropped."""
    from gtt.orders.understand import NUMBER_WORDS
    assert NUMBER_WORDS["chaubees"] == 24 and NUMBER_WORDS["chhattis"] == 36 and NUMBER_WORDS["assi"] == 80
