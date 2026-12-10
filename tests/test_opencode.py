"""OpenCode provider (D-39): DeepSeek V4.1 Flash only, OpenAI-compatible tool calling. Offline: a fake transport
plays the API, so no key or network is needed."""
import json
import shutil

import httpx
import pytest

from gtt.agent.llm import LLMError, OpenCodeProvider, with_retries
from gtt.agent.orchestrator import Agent
from gtt.agent.session import CallSession
from gtt.agent.tools import tool_schemas


def _reply(content=None, tool_calls=None, reasoning=None):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = [{"id": f"call_{i}", "type": "function",
                              "function": {"name": n, "arguments": json.dumps(a)}} for i, (n, a) in enumerate(tool_calls)]
    if reasoning:
        msg["reasoning_content"] = reasoning
    return {"choices": [{"message": msg}], "usage": {"prompt_tokens": 100, "completion_tokens": 10}}


class FakeAPI:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        r = self.replies.pop(0)
        return r if isinstance(r, httpx.Response) else httpx.Response(200, json=r)


def provider(api: FakeAPI, **kw):
    return OpenCodeProvider(api_key="test", base_url="https://opencode.test/v1", transport=httpx.MockTransport(api), **kw)


def test_only_deepseek_v41_flash_is_allowed(monkeypatch):
    from gtt import config
    monkeypatch.setattr(config, "OPENCODE_API_KEY", None)     # independent of a developer's own .env
    api = FakeAPI([])
    assert provider(api).model == "deepseek-v4.1-flash"
    with pytest.raises(LLMError, match="only 'deepseek-v4.1-flash'"):
        provider(api, model="gemini-3.1-flash-lite")
    with pytest.raises(LLMError, match="OPENCODE_API_KEY"):
        OpenCodeProvider(api_key="", base_url="https://x")


def test_request_shape_and_tool_call_parsing():
    api = FakeAPI([_reply(tool_calls=[("add_item", {"product": "Parachute 500 ml", "quantity": "12"})],
                          reasoning="the retailer wants 12")])
    r = provider(api).generate("SYSTEM", [{"role": "user", "text": "12 bhej do"}], tool_schemas())
    sent = api.requests[0]
    assert sent["model"] == "deepseek-v4.1-flash" and sent["messages"][0] == {"role": "system", "content": "SYSTEM"}
    assert {t["function"]["name"] for t in sent["tools"]} >= {"add_item", "confirm_order"}
    assert [(c.name, c.args) for c in r.tool_calls] == [("add_item", {"product": "Parachute 500 ml", "quantity": "12"})]
    assert r.raw["reasoning_content"] == "the retailer wants 12" and r.usage == {"input_tokens": 100, "output_tokens": 10}


def test_full_turn_through_the_agent_replays_the_assistant_message(db_path, tmp_path):
    db = tmp_path / "oc.db"
    shutil.copy(db_path, db)
    api = FakeAPI([_reply("Namaste! Kya main Friends Provisions se baat kar raha hoon?"),
                   _reply(tool_calls=[("verify_identity", {"is_retailer": True})], reasoning="confirmed"),
                   _reply("Dhanyavaad! Do minute hain?")])
    s = CallSession("R003", db_path=db, log_dir=None, export_dir=None)
    a = Agent(s, provider(api))
    a.start()
    reply = a.respond("Haan main hi hoon")
    assert reply == "Dhanyavaad! Do minute hain?" and s.identity_verified
    third = api.requests[2]["messages"]
    assistant = next(m for m in third if m["role"] == "assistant" and m.get("tool_calls"))
    assert assistant["reasoning_content"] == "confirmed"          # thinking context kept across tool rounds
    tool_msg = next(m for m in third if m["role"] == "tool")
    assert tool_msg["tool_call_id"] == assistant["tool_calls"][0]["id"] and json.loads(tool_msg["content"])["ok"]
    assert s.usage["input_tokens"] == 300
    s.conn.close()


def test_rate_limit_is_retried_and_auth_errors_are_not():
    api = FakeAPI([httpx.Response(429, text="slow down", headers={"retry-after": "1"}), _reply("ok")])
    p = provider(api)
    waits = []
    import gtt.agent.llm as llm
    real = llm.with_retries
    llm.with_retries = lambda fn, **kw: real(fn, **{**kw, "sleep": waits.append})
    try:
        assert p.generate("s", [{"role": "user", "text": "hi"}], []).text == "ok"
        assert waits and waits[0] >= 1.0                           # honoured the server's Retry-After
        api2 = FakeAPI([httpx.Response(401, text="invalid key")])
        with pytest.raises(LLMError, match="401"):
            provider(api2).generate("s", [{"role": "user", "text": "hi"}], [])
        assert len(api2.requests) == 1                            # a bad key is not retried
    finally:
        llm.with_retries = real


def test_unparseable_tool_arguments_reach_the_tool_layer_as_bad_arguments():
    bad = {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "add_item", "arguments": "{not json"}}]}}]}
    r = provider(FakeAPI([bad])).generate("s", [{"role": "user", "text": "x"}], [])
    assert r.tool_calls[0].args == {"__unparsed_arguments__": "{not json"}
    assert with_retries  # imported for the monkeypatch above


def test_each_call_sends_its_own_stable_session_id_and_identifies_the_app(db_path, tmp_path):  # D-40
    db = tmp_path / "sid.db"
    shutil.copy(db_path, db)
    seen = []

    def api(request: httpx.Request) -> httpx.Response:
        seen.append((request.headers.get("x-opencode-session"), request.headers.get("user-agent")))
        return httpx.Response(200, json=_reply("Namaste!"))
    shared = OpenCodeProvider(api_key="test", base_url="https://opencode.test/v1", transport=httpx.MockTransport(api))
    sessions = []
    for _ in range(2):
        s = CallSession("R003", db_path=db, log_dir=None, export_dir=None)
        a = Agent(s, shared)
        a.start()
        a.respond("Haan")
        sessions.append(s.call_id)
        s.conn.close()
    ids = [sid for sid, _ in seen]
    assert ids[:2] == [sessions[0]] * 2 and ids[2:] == [sessions[1]] * 2   # stable within a call, new per call
    assert all(ua.startswith("gt-telecalling-agent/") for _, ua in seen)


def test_persona_retailer_gets_its_own_session_never_the_agents(db_path, tmp_path):  # #30 with the Go endpoint (D-40)
    from gtt.eval.run import run_scenario
    from gtt.eval.scenarios import SCENARIOS
    seen = []

    def api(request: httpx.Request) -> httpx.Response:
        sid = request.headers.get("x-opencode-session")
        seen.append(sid)
        body = json.loads(request.content)
        if "role-playing the owner" in body["messages"][0]["content"]:
            return httpx.Response(200, json=_reply("<END>"))              # the simulated retailer hangs up
        return httpx.Response(200, json=_reply("Namaste! Friends Provisions?"))
    p = OpenCodeProvider(api_key="test", base_url="https://opencode.test/v1", transport=httpx.MockTransport(api))
    fs = run_scenario(SCENARIOS["CS01"], p, db_path, mode="persona")
    agent_sid, retailer_sid = seen[0], seen[1]
    assert agent_sid == fs.call_id and retailer_sid == f"{fs.call_id}-retailer"
