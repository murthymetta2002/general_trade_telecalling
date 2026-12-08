"""Ops console backend (#39): start a call through the dialler, drive turns, live snapshot over WebSocket."""
import shutil

import pytest
from fastapi.testclient import TestClient

from gtt import api, config, console
from gtt.agent.llm import LLMError, LLMResponse, ScriptedProvider, ToolCall


def T(name, **args):
    return LLMResponse(tool_calls=[ToolCall(name=name, args=args, id=name)])


def say(text):
    return LLMResponse(text=text)


SCRIPT = [
    say("Namaste! Main Marico se bol raha hoon. Kya aap Friends Provisions se hain?"),
    T("verify_identity", is_retailer=True), say("Dhanyavaad! Kya chahiye?"),
    T("add_item", product="Parachute 500 ml", quantity="8"), say("Parachute 500 ml ke 8, theek hai."),
    T("read_back_order"), say("Parachute 500 ml ke 8. Confirm karein?"),
    T("confirm_order", retailer_words="Haan, confirm"), say("Order confirm ho gaya. Dhanyavaad!"),
]


@pytest.fixture()
def client(db_path, tmp_path, monkeypatch):
    p = tmp_path / "console.db"
    shutil.copy(db_path, p)
    monkeypatch.setattr(config, "DB_PATH", p)
    mgr = console.CallManager(provider_factory=lambda: ScriptedProvider(list(SCRIPT)), log_dir=tmp_path / "logs",
                              export_dir=tmp_path / "orders")
    monkeypatch.setattr(console, "manager", mgr)
    return TestClient(api.app)


def test_page_served(client):
    r = client.get("/console")
    assert r.status_code == 200 and "Telecalling Console" in r.text


def test_plan_has_contact_ids(client):
    plan = client.get("/plan").json()
    assert plan[0]["contact_id"] == "TEST-0080"


def test_full_call_through_console(client):
    r = client.post("/calls", json={"contact_id": "TEST-0003", "at": "15:30"}).json()
    assert r["dial"]["status"] == "CONNECTED"
    call = r["call"]
    cid = call["call_id"]
    assert call["transcript"][0]["role"] == "agent" and call["brief"]["view"] == "public"

    with client.websocket_connect(f"/ws?call_id={cid}") as ws:
        first = ws.receive_json()
        assert first["call"]["call_id"] == cid and first["call"]["cart"]["lines"] == []
        client.post(f"/calls/{cid}/say", json={"text": "Haan main hi hoon"})
        client.post(f"/calls/{cid}/say", json={"text": "Parachute 500 ml ke 8"})
        snap = ws.receive_json()  # pushed after the change
        assert snap["call"]["brief"]["view"] == "full"
        assert [(l["sku_id"], l["qty"]) for l in snap["call"]["cart"]["lines"]] == [("P001", 8)]

    client.post(f"/calls/{cid}/say", json={"text": "Bas itna hi"})
    r = client.post(f"/calls/{cid}/say", json={"text": "Haan, confirm"}).json()
    assert r["call"]["order"]["lines"][0]["quantity_units"] == 8
    orders = client.get("/orders").json()
    assert orders and orders[0]["order_id"] == r["call"]["order"]["order_id"]
    assert client.get("/calls").json()[0]["cart_status"] == "CONFIRMED"


def test_unclear_audio_flag_reaches_agent(client):
    cid = client.post("/calls", json={"contact_id": "TEST-0003", "at": "15:30"}).json()["call"]["call_id"]
    client.post(f"/calls/{cid}/say", json={"text": "Haan main hi hoon"})
    r = client.post(f"/calls/{cid}/say", json={"text": "Parachute ... aath", "asr_confidence": 0.3}).json()
    assert r["call"]["cart"]["lines"] == []  # held back by the heard-quantity gate (#35)
    assert r["call"]["transcript"][-2]["asr_confidence"] == 0.3


def test_dnc_and_hangup(client):
    r = client.post("/calls", json={"contact_id": "TEST-0001", "at": "15:30"}).json()
    assert r["call"] is None and r["dial"]["code"] == "DO_NOT_CALL"
    cid = client.post("/calls", json={"contact_id": "TEST-0003", "at": "15:30"}).json()["call"]["call_id"]
    st = client.post(f"/calls/{cid}/hangup").json()
    assert st["ended"] and st["outcome"] == "HUNG_UP"
    assert client.post(f"/calls/{cid}/say", json={"text": "hello"}).status_code == 409


def test_no_llm_key_is_a_clear_503(client, monkeypatch):
    def no_key():
        raise LLMError("GEMINI_API_KEY is not set")
    monkeypatch.setattr(console.manager, "provider_factory", no_key)
    r = client.post("/calls", json={"contact_id": "TEST-0003", "at": "15:30"})
    assert r.status_code == 503 and "GEMINI_API_KEY" in r.json()["detail"]


def test_console_js_parses():
    import shutil as sh
    import subprocess
    from pathlib import Path
    node = sh.which("node")
    if not node:
        pytest.skip("node not installed")
    html = (Path(console.__file__).parent / "static" / "console.html").read_text(encoding="utf-8")
    js = html.split("<script>")[1].split("</script>")[0]
    r = subprocess.run([node, "-e", "new Function(require('fs').readFileSync(0,'utf8'))"], input=js,
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
