"""Surprise-scenario presets (#40): six presets, pre-checked against live data, each opens a call quickly."""
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from gtt import api, config, console
from gtt.agent.llm import LLMResponse, ScriptedProvider
from gtt.data.load import connect
from gtt.data.repo import Repo
from gtt.eval.scenarios import SCENARIOS
from gtt.presets import PRESETS, check_presets
from gtt.store import Event, Store


@pytest.fixture()
def env(db_path, tmp_path):
    p = tmp_path / "presets.db"
    shutil.copy(db_path, p)
    c = connect(p)
    return p, Repo(conn=c), Store(c)


def test_six_presets_all_ready(env):
    _, repo, store = env
    st = check_presets(repo, store)
    assert [p.id for p in st] == ["SS1", "SS2", "SS3", "SS4", "SS5", "SS6"]
    bad = {p.id: [c["detail"] for c in p.checks if not c["ok"]] for p in st if not p.ready}
    assert not bad, bad


def test_presets_map_to_offline_scenarios():
    for p in PRESETS:
        assert p.scenario in SCENARIOS and SCENARIOS[p.scenario].retailer_id == p.retailer_id


def test_out_of_stock_preset_really_is_out_of_stock(env):
    _, repo, store = env
    ss2 = next(p for p in check_presets(repo, store) if p.id == "SS2")
    assert any("0 available" in c["detail"] and "alternative: Parachute" in c["detail"] for c in ss2.checks)


def test_runtime_dnc_makes_preset_not_ready(env):
    _, repo, store = env
    store.add_event(Event(retailer_id="R059", type="DO_NOT_CALL", summary="asked not to be called"))
    ss2 = next(p for p in check_presets(repo, store) if p.id == "SS2")
    assert not ss2.ready


def test_nihar_stock_explains_ss5_product_choice(env):
    _, repo, _ = env  # the offline SS5 card asks for 60 Nihar 200 ml; D001 can't supply that
    assert repo.get_stock("R003", "P017").available_units < 60 <= repo.get_stock("R003", "P001").available_units


def test_each_preset_opens_a_call_fast(env, monkeypatch):
    path, _, _ = env
    monkeypatch.setattr(config, "DB_PATH", path)
    monkeypatch.setattr(console, "manager", console.CallManager(
        provider_factory=lambda: ScriptedProvider([LLMResponse(text="Namaste!")]), log_dir=path.parent / "logs",
        export_dir=path.parent / "orders"))
    c = TestClient(api.app)
    for p in c.get("/presets").json():
        t0 = time.perf_counter()
        r = c.post("/calls", json={"contact_id": p["contact_id"], "at": p["dial_at"]}).json()
        elapsed = time.perf_counter() - t0
        assert r["dial"]["status"] == "CONNECTED", (p["id"], r["dial"])
        assert elapsed < 5.0, (p["id"], elapsed)  # excludes real LLM latency; scripted model
