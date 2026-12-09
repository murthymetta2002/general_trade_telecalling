"""Dialler gate (#38): contact resolution, DNC, calling window with logged override, no-answer retries."""
import shutil

import pytest

from gtt.brain.planner import plan_calls
from gtt.data.load import connect
from gtt.dialler import Dialler, _hhmm, in_window
from gtt.store import Event


@pytest.fixture()
def d(db_path, tmp_path):
    p = tmp_path / "dial.db"
    shutil.copy(db_path, p)
    return Dialler(connect(p))


def test_inside_window_connects_with_context(d):
    res = d.dial("TEST-0003", "15:30")
    assert res.connected and res.code == "OK"
    assert (res.retailer_id, res.language) == ("R003", "Hindi")
    assert res.attempt == 1


def test_unknown_contact_refused(d):
    res = d.dial("TEST-9999", "15:30")
    assert res.status == "REFUSED" and res.code == "UNKNOWN_CONTACT" and res.retailer_id is None


def test_dnc_refused_even_with_override(d):
    for reason in (None, "manager approved"):
        res = d.dial("TEST-0001", "15:30", override_reason=reason)  # R001 is Do_Not_Call = Yes
        assert res.status == "REFUSED" and res.code == "DO_NOT_CALL"


def test_runtime_dnc_refused(d):
    d.store.add_event(Event(retailer_id="R003", type="DO_NOT_CALL", summary="asked not to be called"))
    assert d.dial("TEST-0003", "15:30").code == "DO_NOT_CALL"


def test_outside_window_needs_override_and_is_logged(d):
    res = d.dial("TEST-0003", "10:15")
    assert res.status == "REFUSED" and res.code == "OUTSIDE_WINDOW"
    assert "15:00-17:00" in res.message
    blank = d.dial("TEST-0003", "10:15", override_reason="   ")
    assert blank.code == "OUTSIDE_WINDOW"  # whitespace is not a reason
    ok = d.dial("TEST-0003", "10:15", override_reason="retailer asked for a morning call")
    assert ok.connected and ok.code == "OVERRIDE_OUTSIDE_WINDOW"
    row = d.log()[0]
    assert row["dial_id"] == ok.dial_id
    assert row["code"] == "OVERRIDE_OUTSIDE_WINDOW" and row["override_reason"] == "retailer asked for a morning call"


def test_window_end_is_exclusive():
    assert in_window("15:00", "15:00-17:00") and in_window("16:59", "15:00-17:00")
    assert not in_window("17:00", "15:00-17:00") and not in_window("14:59", "15:00-17:00")
    assert _hhmm("9:05") == "09:05" and _hhmm("1530") == "15:30"


def test_no_answer_creates_event_and_rotated_retry(d):
    res = d.dial("TEST-0080", "15:10", simulate="no_answer")  # R080 is planned today, 15:00-17:00
    assert res.status == "NO_ANSWER" and res.next_window == "17:00-19:00"
    events = d.store.list_events(type="NO_ANSWER", retailer_id="R080")
    assert len(events) == 1 and events[0].payload["date"] == "2026-11-20"
    planned = next(p for p in plan_calls(d.repo, d.store) if p.retailer_id == "R080")
    assert planned.attempt == 2 and "RETRY_2" in planned.reason_codes
    # the retry window is now allowed without an override
    again = d.dial("TEST-0080", "17:30")
    assert again.connected and again.code == "OK" and again.attempt == 2


def test_attempt_limit(d):
    for _ in range(3):
        last = d.dial("TEST-0080", "15:10", override_reason="test", simulate="no_answer")
    assert last.next_window is None and "No retry today" in last.message
    assert d.dial("TEST-0080", "15:10").code == "MAX_ATTEMPTS"
    forced = d.dial("TEST-0080", "15:10", override_reason="retailer called back asking for us")
    assert forced.connected and forced.code == "OVERRIDE_MAX_ATTEMPTS"


def test_refusals_are_logged_too(d):
    d.dial("TEST-0001", "15:30")
    d.dial("TEST-9999", "15:30")
    codes = [r["code"] for r in d.log()]
    assert codes == ["UNKNOWN_CONTACT", "DO_NOT_CALL"]


def test_api_plan_and_dial(db_path, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from gtt import api, config
    p = tmp_path / "api.db"
    shutil.copy(db_path, p)
    monkeypatch.setattr(config, "DB_PATH", p)
    c = TestClient(api.app)
    plan = c.get("/plan").json()
    assert plan[0]["retailer_id"] == "R080" and len(plan) == 31
    r = c.post("/dial", json={"contact_id": "TEST-0001", "at": "15:30"}).json()
    assert r["code"] == "DO_NOT_CALL"
    r = c.post("/dial", json={"contact_id": "TEST-0080", "at": "15:30", "simulate": "no_answer"}).json()
    assert r["status"] == "NO_ANSWER" and r["next_window"] == "17:00-19:00"
    assert c.post("/dial", json={"contact_id": "TEST-0080", "at": "25:99"}).status_code == 422
    assert [x["code"] for x in c.get("/dial/log").json()] == ["NO_ANSWER", "DO_NOT_CALL"]


def test_only_a_bad_time_maps_to_422(db_path, tmp_path, monkeypatch):
    """A bad HH:MM is a 422; other errors must not be reported as 'Invalid time'."""
    from fastapi.testclient import TestClient

    from gtt import api, config
    p = tmp_path / "api2.db"
    shutil.copy(db_path, p)
    monkeypatch.setattr(config, "DB_PATH", p)
    c = TestClient(api.app)
    for bad in ("25:99", "abc", ""):
        assert c.post("/dial", json={"contact_id": "TEST-0003", "at": bad}).status_code == 422
    assert c.post("/dial", json={"contact_id": "TEST-0003", "at": "15:30"}).status_code == 200


def test_callback_outside_configured_windows_is_dialable_at_the_requested_time(d):
    d.store.add_event(Event(retailer_id="R003", type="CALLBACK", summary="call at 2:30",
                            payload={"date": "2026-11-20", "time": "14:30"}))
    p = next(x for x in plan_calls(d.repo, d.store) if x.retailer_id == "R003")
    assert p.window == "14:00-15:00" and p.callback_time == "14:30"
    res = d.dial("TEST-0003", "14:30")
    assert res.connected and res.code == "OK"        # no override needed for the retailer's own requested time


def test_connected_call_closes_the_open_callback(d):
    ev = d.store.add_event(Event(retailer_id="R003", type="CALLBACK", summary="call at 17:00",
                                 payload={"date": "2026-11-20", "time": "17:00"}))
    assert d.dial("TEST-0003", "17:00", simulate="no_answer").status == "NO_ANSWER"
    assert d.store.pending_callbacks()                # a missed call leaves it open
    assert d.dial("TEST-0003", "10:30").connected   # the retry rotates to another window
    assert not d.store.pending_callbacks()
    assert [e.status for e in d.store.list_events(type="CALLBACK")] == ["DONE"] and ev.event_id


def test_do_not_call_cancels_pending_callbacks(d):
    d.store.add_event(Event(retailer_id="R003", type="CALLBACK", payload={"date": "2026-11-20", "time": "17:00"}))
    d.store.add_event(Event(retailer_id="R003", type="DO_NOT_CALL"))
    assert [e.status for e in d.store.list_events(type="CALLBACK")] == ["CANCELLED"]
