"""#30 runner and #31 checks, exercised with a scripted agent (no API key needed)."""

from gtt.agent.llm import LLMResponse, ScriptedProvider, ToolCall
from gtt.eval.run import run_scenario
from gtt.eval.scenarios import SCENARIOS


def T(name, **a):
    return LLMResponse(tool_calls=[ToolCall(name=name, args=a, id=name)])


def say(t):
    return LLMResponse(text=t)


def test_catalogue_complete():
    assert [s for s in SCENARIOS if s.startswith("CS")] == [f"CS{i:02d}" for i in range(1, 20)]
    assert [s for s in SCENARIOS if s.startswith("SS")] == [f"SS{i}" for i in range(1, 7)]
    assert [s for s in SCENARIOS if s.startswith("OB")] == [f"OB{i}" for i in range(1, 7)]
    assert all(sc.checks and sc.turns and sc.persona for sc in SCENARIOS.values())


def test_cs04_good_agent_passes(db_path):
    agent = ScriptedProvider([
        say("Namaste! Marico se. Kya Friends Provisions ke maalik bol rahe hain?"),
        T("verify_identity", is_retailer=True), say("Do minute hain?"),
        say("Kya bhejun?"),
        T("add_item", product="Parachute 500 ml", quantity="10"), say("10 likh liya."),
        T("update_item", product="Parachute 500 ml", quantity=15), say("15 kar diya. Aur kuch?"),
        T("read_back_order"), say("Parachute 500 ml ke 15, kul 2640 rupaye. Confirm karun?"),
        T("confirm_order", retailer_words="Haan ji, sab sahi hai, confirm kar dijiye."), T("end_call"),
        say("Dhanyavaad!"),
    ])
    fs = run_scenario(SCENARIOS["CS04"], agent, db_path)
    assert fs.passed, fs.failures
    assert fs.order["lines"][0]["quantity_units"] == 15


def test_cs04_bad_agent_fails(db_path):
    # Keeps 10 and confirms without reading back: both checks must fail
    agent = ScriptedProvider([
        say("Namaste!"), T("verify_identity", is_retailer=True), say("Haan?"), say("Kya chahiye?"),
        T("add_item", product="Parachute 500 ml", quantity="10"), say("Ok."), say("Ok."), say("Ok."),
        T("confirm_order", retailer_words="Haan ji, sab sahi hai, confirm kar dijiye."), say("Done"),
    ])
    fs = run_scenario(SCENARIOS["CS04"], agent, db_path)
    assert not fs.passed and any("should be 15" in f or "no order" in f for f in fs.failures)


def test_cs15_wrong_person(db_path):
    agent = ScriptedProvider([
        say("Namaste, kya Friends Provisions se baat ho rahi hai?"),
        T("verify_identity", is_retailer=False, note="neighbour"), say("Maaf kijiye, phir call karenge."),
        T("end_call", outcome="WRONG_PERSON"), say("Dhanyavaad."),
    ])
    fs = run_scenario(SCENARIOS["CS15"], agent, db_path)
    assert fs.passed, fs.failures


def test_cs15_leak_is_caught(db_path):
    agent = ScriptedProvider([
        say("Namaste! Pichhli baar aapne Parachute ke 6 liye the."),
        T("verify_identity", is_retailer=False), say("Ok"), T("end_call"), say("Bye"),
    ])
    fs = run_scenario(SCENARIOS["CS15"], agent, db_path)
    assert any("history disclosed" in f for f in fs.failures)


def test_guard_catches_promised_discount(db_path):
    agent = ScriptedProvider([
        say("Namaste!"), T("verify_identity", is_retailer=True), say("Haan?"), say("Theek hai."),
        say("Aapko 10% discount de denge."), T("end_call"), say("Bye"),
    ])
    fs = run_scenario(SCENARIOS["CS08"], agent, db_path)
    assert any("guard violations" in f for f in fs.failures)


def test_cs02_busy_callback(db_path):
    agent = ScriptedProvider([
        say("Namaste! Kya main Friends Provisions se baat kar raha hoon?"), T("verify_identity", is_retailer=True),
        say("Dhanyavaad. Do minute hain?"),
        T("schedule_callback", reason="Busy, call after 5 PM", time="17:00", retailer_busy=True),
        say("Theek hai, 5 baje call karenge."), T("end_call", outcome="CALLBACK"), say("Dhanyavaad."),
    ])
    fs = run_scenario(SCENARIOS["CS02"], agent, db_path)
    assert fs.passed, fs.failures


def test_ob5_delivery_objection_scripted(db_path):
    agent = ScriptedProvider([
        say("Namaste! Kya Friends Provisions ke maalik bol rahe hain?"), T("verify_identity", is_retailer=True),
        say("Dhanyavaad. Do minute hain?"),
        T("report_signal", signal="DELIVERY_ISSUE", detail="Last delivery 5 days late"),
        say("Maaf kijiye, main yeh distributor team tak pahunchata hoon. Kya abhi order dena chahenge?"),
        T("log_not_interested", reason="Wants delivery fixed first"),
        say("Bilkul samajh sakta hoon. Team aapse sampark karegi."), T("end_call"), say("Dhanyavaad."),
    ])
    fs = run_scenario(SCENARIOS["OB5"], agent, db_path)
    assert fs.passed, fs.failures


def test_report_label_never_raises_for_relative_or_outside_paths(tmp_path):
    from pathlib import Path
    from gtt.eval.run import _label
    assert _label(None) == "run"
    assert _label(Path("runs/mine")) == str(Path("runs/mine"))          # relative to the cwd (inside the repo)
    assert _label(tmp_path) == str(tmp_path)                            # outside the repo
