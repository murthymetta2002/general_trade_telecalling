import shutil
from datetime import date

import pytest

from gtt.brain import planner as planner_mod
from gtt.brain.planner import plan_calls
from gtt.brain.rules import rules
from gtt.data.load import connect
from gtt.data.repo import Repo
from gtt.store import Event, Store


@pytest.fixture()
def env(db_path, tmp_path):
    p = tmp_path / "plan.db"
    shutil.copy(db_path, p)
    c = connect(p)
    return Repo(conn=c), Store(c)


def ids(plan):
    return [p.retailer_id for p in plan]


def test_dnc_never_planned(env):
    repo, store = env
    for d in (date(2026, 11, 20), date(2026, 12, 20)):  # far date: everyone is due
        plan = plan_calls(repo, store, d)
        assert not {"R001", "R025", "R082"} & set(ids(plan))
    assert len(plan_calls(repo, store, date(2026, 12, 20))) == 97


def test_runtime_dnc_excluded(env):
    repo, store = env
    first = plan_calls(repo, store)[0].retailer_id
    store.add_event(Event(retailer_id=first, type="DO_NOT_CALL"))
    assert first not in ids(plan_calls(repo, store))


def test_callback_first_at_requested_slot(env):
    repo, store = env
    plan = plan_calls(repo, store)
    not_due = next(r.retailer_id for r in repo.list_retailers()
                   if r.retailer_id not in ids(plan) and not repo.get_preferences(r.retailer_id).do_not_call)
    store.add_event(Event(retailer_id=not_due, type="CALLBACK", summary="call after 5 PM",
                          payload={"date": "2026-11-20", "time": "17:30"}))
    plan = plan_calls(repo, store)
    assert plan[0].retailer_id == not_due and plan[0].window == "17:00-19:00"
    assert "CALLBACK_REQUESTED" in plan[0].reason_codes


def test_retry_moves_window_and_stops(env):
    repo, store = env
    p0 = plan_calls(repo, store)[0]
    store.add_event(Event(retailer_id=p0.retailer_id, type="NO_ANSWER", payload={"date": "2026-11-20"}))
    p1 = next(p for p in plan_calls(repo, store) if p.retailer_id == p0.retailer_id)
    assert p1.window != p0.window and p1.attempt == 2 and "RETRY_2" in p1.reason_codes
    for _ in range(2):
        store.add_event(Event(retailer_id=p0.retailer_id, type="NO_ANSWER", payload={"date": "2026-11-20"}))
    assert p0.retailer_id not in ids(plan_calls(repo, store))


def test_deterministic_and_hand_checked(env):
    repo, store = env
    a, b = plan_calls(repo, store), plan_calls(repo, store)
    assert ids(a) == ids(b)
    top = a[0]  # R080: min days since 16, frequency 5 -> 3.2; typical value x stock share
    prefs = repo.get_preferences(top.retailer_id)
    hist = repo.get_history(top.retailer_id)
    due = min(h.days_since_last_order for h in hist) / prefs.purchase_frequency_days
    share = sum(repo.get_stock(top.retailer_id, h.sku_id).in_stock for h in hist) / 10
    assert top.due_ratio == pytest.approx(due, abs=1e-3)
    assert top.priority == pytest.approx(due * prefs.typical_order_value_inr * share, rel=1e-3)
    assert all(a[i].priority >= a[i + 1].priority for i in range(len(a) - 1))
    assert all(p.reason_codes for p in a)


def test_threshold_comes_from_config(env, monkeypatch):
    repo, store = env
    n = len(plan_calls(repo, store))
    cfg = {**rules(), "planner": {**rules()["planner"], "min_due_ratio": 0.0}}
    monkeypatch.setattr(planner_mod, "rules", lambda: cfg)
    assert len(plan_calls(repo, store)) == 97 > n
