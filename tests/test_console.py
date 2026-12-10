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


def test_cart_and_events_reach_the_page_within_a_second(db_path, tmp_path, monkeypatch):
    """#39 acceptance: the WebSocket pushes add, update and remove, and new events, in under 1 s each."""
    import time
    p = tmp_path / "ws.db"
    shutil.copy(db_path, p)
    monkeypatch.setattr(config, "DB_PATH", p)
    script = [say("Namaste!"), T("verify_identity", is_retailer=True), say("Ji."),
              T("add_item", product="Parachute 500 ml", quantity="8"), say("8 likh liya."),
              T("update_item", sku_id="P001", quantity=10), say("10 kar diya."),
              T("remove_item", sku_id="P001"), say("Hata diya."),
              T("log_market_insight", insight="Competitor scheme in the area"), say("Noted.")]
    monkeypatch.setattr(console, "manager", console.CallManager(provider_factory=lambda: ScriptedProvider(list(script)),
                                                                log_dir=tmp_path / "logs", export_dir=tmp_path / "o"))
    client = TestClient(api.app)
    cid = client.post("/calls", json={"contact_id": "TEST-0003", "at": "15:30"}).json()["call"]["call_id"]
    cart = lambda snap: [(l["sku_id"], l["qty"]) for l in snap["call"]["cart"]["lines"]]

    with client.websocket_connect(f"/ws?call_id={cid}") as ws:
        ws.receive_json()
        client.post(f"/calls/{cid}/say", json={"text": "Haan main hi hoon"})

        def pushed(text, ok):
            client.post(f"/calls/{cid}/say", json={"text": text})
            t0 = time.perf_counter()
            while True:
                snap = ws.receive_json()
                if ok(snap):
                    return time.perf_counter() - t0

        assert pushed("Parachute 500 ml ke 8", lambda s: cart(s) == [("P001", 8)]) < 1.0
        assert pushed("10 kar do", lambda s: cart(s) == [("P001", 10)]) < 1.0
        assert pushed("Hata do", lambda s: cart(s) == []) < 1.0
        assert pushed("Dusri company scheme de rahi hai",
                      lambda s: any(e["type"] == "MARKET_INSIGHT" for e in s["events"])) < 1.0


def test_root_redirects_to_console_and_health_reports_mode(client, monkeypatch):
    """Hosting (D-33): the bare URL opens the console; /health is the host's liveness check."""
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (307, 302) and r.headers["location"] == "/console"
    monkeypatch.setattr(config, "LLM_PROVIDER", "rules")
    h = client.get("/health").json()
    assert h == {"status": "ok", "agent": "rules", "retailers": 100, "business_date": "2026-11-20"}


def test_render_blueprint_forces_rules_and_rebuilds_the_db():
    import yaml
    from pathlib import Path
    svc = yaml.safe_load((Path(__file__).resolve().parent.parent / "render.yaml").read_text())["services"][0]
    env = {e["key"]: e["value"] for e in svc["envVars"]}
    assert env["GTT_LLM_PROVIDER"] == "rules"
    assert not any("KEY" in k for k in env)            # no API keys on the public host
    assert svc["startCommand"].startswith("python -m gtt.data.load") and svc["healthCheckPath"] == "/health"


def test_closed_tab_stops_its_feed_and_idle_feed_builds_no_snapshots(client, monkeypatch):
    """D-34: on a small host, a closed tab used to leave a loop building full snapshots 4x a second forever."""
    import time
    cid = client.post("/calls", json={"contact_id": "TEST-0003", "at": "15:30"}).json()["call"]["call_id"]
    built = []
    real = console.snapshot
    monkeypatch.setattr(console, "snapshot", lambda c: built.append(1) or real(c))
    with client.websocket_connect(f"/ws?call_id={cid}") as ws:
        ws.receive_json()
        time.sleep(1.2)                        # ~5 ticks with nothing changing
        assert len(built) == 1                 # only the first snapshot was built
        assert console.ACTIVE_FEEDS == 1
    for _ in range(50):                        # the client closed: the server loop must end promptly
        if console.ACTIVE_FEEDS == 0:
            break
        time.sleep(0.05)
    assert console.ACTIVE_FEEDS == 0


def test_console_has_no_favicon_request():
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "gtt" / "static" / "console.html").read_text(encoding="utf-8")
    assert '<link rel="icon" href="data:,">' in html


@pytest.fixture()
def rule_call(db_path, tmp_path, monkeypatch):
    """A live console call driven by the rule-based agent, closed afterwards (Windows keeps open files locked)."""
    from gtt.agent.rules import RuleBasedProvider
    p = tmp_path / "race.db"
    shutil.copy(db_path, p)
    monkeypatch.setattr(config, "DB_PATH", p)
    mgr = console.CallManager(provider_factory=RuleBasedProvider, log_dir=None, export_dir=None)
    _, call = mgr.start("TEST-0003", "15:30", None, None, "answer")
    for line in ("Haan main hi hoon", "Haan", "Parachute 500 ml ke 10"):
        call.agent.respond(line)
    yield call
    call.session.conn.close()


class _Forbidden:
    """Stands in for the session's connection, repo and store: any use from the live view is the D-35 race."""
    def __init__(self, name):
        self.name = name

    def __getattr__(self, attr):
        raise AssertionError(f"LiveCall.state() used session.{self.name}.{attr}: the agent owns that connection")


def test_live_view_never_touches_the_calls_db_connection(rule_call, monkeypatch):
    """D-35: the feed rendered the call on the agent's SQLite connection from another thread; on the hosted demo
    watched calls crashed mid-turn ("Retailer 'R003' not found"). Checked directly, not by provoking the race."""
    s = rule_call.session
    real = s.conn, s.repo, s.store
    s.conn, s.repo, s.store = _Forbidden("conn"), _Forbidden("repo"), _Forbidden("store")
    try:
        state = rule_call.state()
    finally:
        s.conn, s.repo, s.store = real
    assert state["brief"]["view"] == "full" and [l["sku_id"] for l in state["cart"]["lines"]] == ["P001"]


def test_locked_database_serves_the_last_snapshot(rule_call, monkeypatch):
    """A writer's lock on the database must not drop the live view or fail GET /calls/{id} (D-35)."""
    import sqlite3
    good = rule_call.state()

    def locked(_path=None):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(console, "connect", locked)
    monkeypatch.setattr(console.time, "sleep", lambda _s: None)
    assert rule_call.state() == good
    rule_call._last_state = None                  # nothing to fall back on: the error is not hidden
    with pytest.raises(sqlite3.OperationalError):
        rule_call.state()


def test_session_pins_its_database_path(db_path, tmp_path, monkeypatch):
    """The view reopens the session's own file even if config.DB_PATH changes later (D-35)."""
    from gtt.agent.session import CallSession
    p = tmp_path / "pinned.db"
    shutil.copy(db_path, p)
    monkeypatch.setattr(config, "DB_PATH", p)
    s = CallSession("R003", log_dir=None)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "elsewhere.db")
    assert s.db_path == str(p)
    s.conn.close()


def test_cart_snapshot_is_one_consistent_moment():
    from gtt.orders.cart import Cart
    c = Cart(retailer_id="R003", call_id="C1")
    c.add("P001", 10)
    status, version, lines = c.snapshot()
    lines["P001"] = 99                            # a copy: the reader cannot change the cart
    assert (status, version) == ("DRAFT", 1) and c.lines == {"P001": 10}
