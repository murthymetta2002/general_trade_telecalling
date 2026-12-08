import shutil

import pytest
from fastapi.testclient import TestClient

from gtt import api, config
from gtt.data.load import connect
from gtt.store import EVENT_TYPES, Event, Store


@pytest.fixture()
def store(db_path, tmp_path):
    p = tmp_path / "rt.db"
    shutil.copy(db_path, p)
    return Store(connect(p))


@pytest.mark.parametrize("etype", EVENT_TYPES)
def test_each_event_type_round_trips(store, etype):
    e = store.add_event(Event(retailer_id="R003", call_id="CALL-1", type=etype, summary="s", payload={"k": "v"}))
    got = store.list_events(type=etype)
    assert [x.event_id for x in got] == [e.event_id] and got[0].payload == {"k": "v"}


def test_do_not_call_sets_runtime_flag(store):  # CS16
    assert "R004" not in store.runtime_dnc()
    store.add_event(Event(retailer_id="R004", type="DO_NOT_CALL", summary="Asked not to be called again"))
    assert "R004" in store.runtime_dnc()


def test_callback_is_pending_until_done(store):  # CS02
    e = store.add_event(Event(retailer_id="R003", type="CALLBACK", summary="Busy, call after 5 PM",
                              payload={"date": "2026-11-20", "time": "17:00"}))
    cbs = store.pending_callbacks()
    assert len(cbs) == 1 and cbs[0].time == "17:00" and cbs[0].date == "2026-11-20"
    store.set_status(e.event_id, "DONE")
    assert store.pending_callbacks() == []


def test_market_insight_creates_no_order(store):  # CS19
    store.add_event(Event(retailer_id="R003", type="MARKET_INSIGHT", summary="Competitor running 10% scheme"))
    assert len(store.list_events(type="MARKET_INSIGHT")) == 1
    assert store.conn.execute("SELECT name FROM sqlite_master WHERE name='orders'").fetchone() is None


def test_events_api_filters(store, monkeypatch):
    monkeypatch.setattr(api, "get_store", lambda: store)
    store.add_event(Event(retailer_id="R003", type="COMPLAINT", priority="HIGH", summary="Wrong qty"))
    store.add_event(Event(retailer_id="R005", type="ESCALATION", summary="Human request"))
    c = TestClient(api.app)
    assert [e["type"] for e in c.get("/events", params={"type": "COMPLAINT"}).json()] == ["COMPLAINT"]
    assert len(c.get("/events").json()) == 2
    assert c.get("/events", params={"type": "NOPE"}).status_code == 400
