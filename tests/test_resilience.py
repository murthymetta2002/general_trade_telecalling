"""#51: failures never crash a call, never lose or half-place an order."""
import shutil

import pytest

from gtt.agent import tools as tools_mod
from gtt.agent.llm import FaultInjectingProvider, LLMResponse, ScriptedProvider, ToolCall
from gtt.agent.orchestrator import Agent
from gtt.agent.session import CallSession
from gtt.agent.tools import run_tool


@pytest.fixture()
def s(db_path, tmp_path):
    p = tmp_path / "r.db"
    shutil.copy(db_path, p)
    sess = CallSession("R003", db_path=p, log_dir=tmp_path / "logs", export_dir=None)
    run_tool(sess, "verify_identity", {"is_retailer": True})
    run_tool(sess, "add_item", {"product": "Parachute 500 ml", "quantity": "6"})
    return sess


def assert_degraded(s, text):
    assert "technical" in text.lower() or "takleef" in text.lower() or "dikkat" in text.lower()
    assert s.ended and s.order is None and s.cart.status == "CANCELLED"
    assert s.store.list_events(type="TECH_FAILURE") and s.store.pending_callbacks()


def test_injected_llm_fault_mid_call(s):
    ok = ScriptedProvider([LLMResponse(text="Ji, aur kuch?")])
    agent = Agent(s, FaultInjectingProvider(ok, after_calls=1))
    assert agent.respond("haan") == "Ji, aur kuch?"
    assert_degraded(s, agent.respond("Nihar bhi chahiye"))


def test_unexpected_sdk_exception_degrades(s):
    def boom(system, messages):
        raise ValueError("malformed response from SDK")
    assert_degraded(s, Agent(s, ScriptedProvider([boom])).respond("haan"))


def test_broken_tool_returns_internal_error(s, monkeypatch):
    def broken(sess, **kw):
        raise RuntimeError("database is locked")
    monkeypatch.setitem(tools_mod.TOOLS["get_recommendations"], "fn", broken)
    r = run_tool(s, "get_recommendations", {})
    assert r["error"] == "INTERNAL_ERROR" and not s.ended
    assert any(e["kind"] == "tool_exception" for e in s.transcript)


def test_agent_continues_after_tool_exception(s, monkeypatch):
    monkeypatch.setitem(tools_mod.TOOLS["get_cross_sell"], "fn", lambda sess: 1 / 0)
    llm = ScriptedProvider([LLMResponse(tool_calls=[ToolCall(name="get_cross_sell", args={})]),
                            LLMResponse(text="Maaf kijiye. Order read back karun?")])
    assert Agent(s, llm).respond("bas itna") == "Maaf kijiye. Order read back karun?"
    assert s.cart.lines == {"P001": 6} and not s.ended


def test_env_fault_flag_wraps_provider(monkeypatch):
    from gtt.agent import llm
    monkeypatch.setenv("GTT_FAULT", "llm:2")
    monkeypatch.setattr(llm, "GeminiProvider", lambda: ScriptedProvider([]))
    p = llm.get_provider("gemini")
    assert isinstance(p, FaultInjectingProvider) and p.after == 2
