"""Metrics report (#42): computed from call logs + orders, with per-call usage and cost."""
import shutil

import pytest

from gtt.agent.llm import LLMResponse, ScriptedProvider, ToolCall
from gtt.agent.orchestrator import Agent
from gtt.agent.session import CallSession
from gtt.eval import metrics


def T(name, **args):
    return LLMResponse(tool_calls=[ToolCall(name=name, args=args, id=name)], usage={"input_tokens": 1000, "output_tokens": 50})


def S(text):
    return LLMResponse(text=text, usage={"input_tokens": 1000, "output_tokens": 20})


def run(db, logs, script, turns, rid="R003"):
    s = CallSession(rid, db_path=db, log_dir=logs, export_dir=None)
    a = Agent(s, ScriptedProvider(script))
    a.start()
    for t in turns:
        a.respond(t)
    return s


@pytest.fixture()
def runs(db_path, tmp_path):
    db = tmp_path / "m.db"
    shutil.copy(db_path, db)
    logs = tmp_path / "logs"
    # 1) order with an accepted cross-sell (R003's cross-sell is computed by the tool; we accept whatever it offers)
    s1 = CallSession("R003", db_path=db, log_dir=logs, export_dir=None)
    from gtt.agent.tools import run_tool
    a = Agent(s1, ScriptedProvider([S("Namaste!")]))
    a.start()
    s1.say("retailer", "Haan main hi hoon")
    run_tool(s1, "verify_identity", {"is_retailer": True})
    run_tool(s1, "add_item", {"product": "Parachute 500 ml", "quantity": "8"})
    cs = run_tool(s1, "get_cross_sell", {})["suggestion"]
    run_tool(s1, "add_item", {"sku_id": cs["sku_id"], "quantity": 2, "product": cs["display_name"]})
    run_tool(s1, "read_back_order", {})
    s1.say("retailer", "Haan, confirm")
    s1.last_user_text = "Haan, confirm"
    assert run_tool(s1, "confirm_order", {"retailer_words": "Haan, confirm"})["ok"]
    run_tool(s1, "end_call", {"outcome": "ORDER_PLACED"})
    # 2) complaint, no order
    run(db, logs, [S("Namaste!"), T("verify_identity", is_retailer=True), S("Boliye"),
                   T("log_complaint", details="wrong product delivered: Gold vs Active"), S("Sorry, likh liya."),
                   T("end_call", outcome="COMPLAINT"), S("Dhanyavaad")],
        ["Haan main hi hoon", "Pichhla order galat tha", "Theek hai"])
    # 3) not ended (hung up mid-call, no call_end)
    run(db, logs, [S("Namaste!")], [])
    return db, logs, s1


def test_collect_and_aggregate(runs):
    db, logs, s1 = runs
    calls = metrics.collect(logs, db)
    assert len(calls) == 3
    by_id = {c.call_id: c for c in calls}
    c1 = by_id[s1.call_id]
    assert c1.order_id == s1.order.order_id and c1.lines == 2 and c1.cross_sell_accepted
    agg = metrics.aggregate(calls)
    assert agg["order_conversion"] == pytest.approx(1 / 3)
    assert agg["escalation_rate"] == pytest.approx(1 / 3)       # the complaint call
    assert agg["cross_sell_acceptance"] == 1.0
    assert agg["ended_cleanly"] == 2
    assert agg["tool_failure_rate"] == 0
    assert agg["cost_per_call_inr"] > 0 and agg["cost_per_order_inr"] == pytest.approx(agg["cost_per_call_inr"] * 3)


def test_usage_logged_at_call_end(runs):
    db, logs, _ = runs
    calls = metrics.collect(logs, db)
    complaint = next(c for c in calls if c.outcome == "COMPLAINT")
    assert complaint.llm_calls == 7 and complaint.input_tokens == 7000
    assert complaint.tts_chars > 0          # estimated from what the agent said (text mode)
    assert 0 < complaint.duration_s < 180


def test_report_section_replaced_in_place(runs, tmp_path):
    db, logs, _ = runs
    report = tmp_path / "eval_report.md"
    report.write_text(f"# Evaluation Report\n\nintro\n\n{metrics.START}\nold\n{metrics.END}\n\nfooter\n", encoding="utf-8")
    section = metrics.render(metrics.aggregate(metrics.collect(logs, db)), "test run")
    metrics.write_report(section, report)
    text = report.read_text(encoding="utf-8")
    assert "old" not in text and "intro" in text and "footer" in text and "Order conversion" in text
    assert "| Median duration, order calls (NFR-12 ≤ 3 min) |" in text


def test_empty_run_message(tmp_path, db_path):
    db = tmp_path / "copy.db"           # never open the shared session DB directly: OrderStore adds tables
    shutil.copy(db_path, db)
    agg = metrics.aggregate(metrics.collect(tmp_path, db))
    assert agg == {"calls": 0} and "No calls found" in metrics.render(agg, "x")


def test_suite_report_from_run_logs(runs, tmp_path, monkeypatch):
    """`gtt.eval.run --scenario all --report` writes the scenario table and metrics from one run directory."""
    from gtt.agent.llm import ScriptedProvider
    from gtt.eval import run as run_mod
    db, logs, s1 = runs
    report = tmp_path / "report.md"
    report.write_text("# R\n<!-- scenarios:start -->\nx\n<!-- scenarios:end -->\n<!-- metrics:start -->\ny\n"
                      "<!-- metrics:end -->\n", encoding="utf-8")
    monkeypatch.setattr(metrics, "REPORT", report)
    results = [{"id": "CS01", "name": "Normal order", "mode": "scripted", "passed": True, "outcome": "ORDER_PLACED",
                "call_id": s1.call_id, "failures": []},
               {"id": "CS07", "name": "Boxes", "mode": "scripted", "passed": False, "outcome": "ENDED",
                "call_id": "x", "failures": ["took 10 boxes as 10 pieces | bad"]}]
    run_mod.write_eval_report(results, logs, ScriptedProvider([]), label="runs/test", db_path=db)
    text = report.read_text(encoding="utf-8")
    assert "**1/2 passed**" in text and "✅ PASS" in text and "❌ FAIL" in text
    assert "took 10 boxes as 10 pieces / bad" in text          # pipes escaped for the table
    assert "Order conversion" in text and "x\n" not in text and "y\n" not in text


def test_order_lines_come_from_the_log(runs):
    """Eval runs use throwaway DBs: metrics must not need the orders table."""
    db, logs, s1 = runs
    from gtt.data.load import connect
    conn = connect(db)
    conn.execute("DELETE FROM orders")
    conn.commit()
    c1 = next(c for c in metrics.collect(logs, db) if c.call_id == s1.call_id)
    assert c1.order_id == s1.order.order_id and c1.lines == 2 and c1.cross_sell_accepted
