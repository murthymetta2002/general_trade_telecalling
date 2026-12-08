"""Heard-quantity gate (#35, CS18): spikes, low STT confidence and confusable numbers need a later repeat."""
import shutil

import pytest

from gtt.agent.llm import LLMResponse, ScriptedProvider, ToolCall
from gtt.agent.orchestrator import Agent
from gtt.agent.prompt import system_prompt
from gtt.agent.session import CallSession
from gtt.agent.tools import CONFUSABLE, run_tool


@pytest.fixture()
def s(db_path, tmp_path):
    p = tmp_path / "asr.db"
    shutil.copy(db_path, p)
    sess = CallSession("R003", db_path=p, log_dir=tmp_path / "logs", export_dir=tmp_path / "orders")
    run_tool(sess, "verify_identity", {"is_retailer": True})
    return sess


def add(s, qty, product="Parachute 500 ml"):  # R003 last P001 = 6
    return run_tool(s, "add_item", {"product": product, "quantity": str(qty)})


def test_clear_normal_quantity_passes(s):
    s.say("retailer", "Parachute 500 ml ke 8")
    assert add(s, 8)["ok"] and s.cart.lines == {"P001": 8}


def test_low_confidence_quantity_repeated_before_adding(s):
    s.asr_confidence = 0.4
    s.say("retailer", "Parachute ke ... aath")
    r = add(s, 8)
    assert r["error"] == "CONFIRM_HEARD_QUANTITY" and s.cart.lines == {}
    # retailer repeats, but the audio is unclear again -> still not accepted
    s.say("retailer", "aath")
    assert add(s, 8)["error"] == "CONFIRM_HEARD_QUANTITY"
    # clear repeat in a later turn -> accepted
    s.asr_confidence = 0.95
    s.say("retailer", "Haan, aath.")
    assert add(s, 8)["ok"] and s.cart.lines == {"P001": 8}


def test_retailer_corrects_the_number(s):
    s.asr_confidence = 0.4
    s.say("retailer", "... bhej do")
    assert add(s, 8)["error"] == "CONFIRM_HEARD_QUANTITY"
    s.asr_confidence = 0.9
    s.say("retailer", "Nahi, chhe.")
    assert add(s, 6)["ok"] and s.cart.lines == {"P001": 6}


def test_spike_takes_precedence(s):
    s.say("retailer", "Parachute 500 ml fifty")
    r = add(s, 50)  # last order 6: 15 doesn't fit either, but 50 > 5x6 is a spike
    assert r["error"] == "CONFIRM_LARGE_QUANTITY"


def test_confusable_pair_when_partner_fits_history(s, monkeypatch):
    import gtt.agent.tools as tools
    monkeypatch.setattr(tools, "_last_qty", lambda sess, sku: 14)  # usually 14 -> "50" vs "15"
    s.say("retailer", "Parachute 500 ml fifty")
    r = add(s, 50)
    assert r["error"] == "CONFIRM_HEARD_QUANTITY" and "15 or 50" in r["message"]
    s.say("retailer", "Fifteen, one five.")
    assert add(s, 15)["ok"] and s.cart.lines == {"P001": 15}


def test_confusable_map():
    assert CONFUSABLE[15] == 50 and CONFUSABLE[50] == 15 and CONFUSABLE[19] == 90 and 12 not in CONFUSABLE


def test_update_item_is_gated_too(s):
    s.say("retailer", "Parachute 500 ml ke 6")
    assert add(s, 6)["ok"]
    s.say("retailer", "Nahi, 60 kar do")
    r = run_tool(s, "update_item", {"product": "Parachute 500 ml", "quantity": 60})
    assert r["error"] == "CONFIRM_LARGE_QUANTITY" and s.cart.lines == {"P001": 6}
    s.say("retailer", "Haan, saath. 60.")
    assert run_tool(s, "update_item", {"product": "Parachute 500 ml", "quantity": 60})["ok"]
    assert s.cart.lines == {"P001": 60}


def T(name, **args):
    return LLMResponse(tool_calls=[ToolCall(name=name, args=args, id=name)])


def test_orchestrator_unclear_marker_sets_low_confidence(s):
    llm = ScriptedProvider([T("add_item", product="Parachute 500 ml", quantity="8"),
                            LLMResponse(text="Maaf kijiye, Parachute 500 ml ke 8? Kripya confirm karein.")])
    agent = Agent(s, llm)
    agent.respond("Parachute [unclear] ke aath")
    assert s.cart.lines == {}
    assert '"last_turn_unclear": true' in system_prompt(s)
    turn = [e for e in s.transcript if e["kind"] == "turn" and e["role"] == "retailer"][-1]
    assert turn["asr_confidence"] == 0.3


def test_orchestrator_passes_stt_confidence(s):
    llm = ScriptedProvider([T("add_item", product="Parachute 500 ml", quantity="8"), LLMResponse(text="Theek hai.")])
    Agent(s, llm).respond("Parachute 500 ml ke aath", asr_confidence=0.92)
    assert s.cart.lines == {"P001": 8}
