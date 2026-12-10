"""Browser end-to-end tests of the ops console (#63, D-32): what the operator actually sees and clicks.

A real uvicorn server runs in-process with the rule-based agent (D-30), so every flow is deterministic and needs no
key, and headless Chromium drives /console through Playwright. Every test gets a FRESH copy of the database and a
fresh call manager, so no test passes on data another test left behind.

Not run by a plain `pytest` (the `browser` marker is deselected by default). Run them with:

    pip install -e ".[browser]" && python -m playwright install chromium
    pytest -m browser

Without Playwright or its Chromium they skip, except when GTT_REQUIRE_BROWSER=1 (set in CI): then a missing browser
FAILS the run, so the CI job can never go green having tested nothing.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest

REQUIRE = os.getenv("GTT_REQUIRE_BROWSER") == "1"
try:
    from playwright.sync_api import Error as PlaywrightError, expect, sync_playwright
except ImportError:  # pragma: no cover - depends on the environment
    if REQUIRE:
        raise
    pytest.skip("Playwright not installed (pip install -e .[browser])", allow_module_level=True)

pytestmark = [pytest.mark.browser,
              # uvicorn's websockets backend is deprecated upstream; the same warning appears in production logs
              pytest.mark.filterwarnings("ignore::DeprecationWarning")]
ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "schemas" / "order.schema.json").read_text(encoding="utf-8"))
CART_BUDGET_MS = 1000     # #39 / #63: the cart panel reflects a change within 1 s of the server's reply


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server():
    """The real app, in-process. Which database and call manager it uses is set per test by `fresh`."""
    import uvicorn
    from gtt import api, config
    saved = config.LLM_PROVIDER
    config.LLM_PROVIDER = "rules"
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=port, log_level="warning", ws="websockets"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while not srv.started and time.time() < deadline:
        time.sleep(0.05)
    assert srv.started, "uvicorn did not start"
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=10)
    config.LLM_PROVIDER = saved


@pytest.fixture()
def fresh(server, db_path, tmp_path, monkeypatch):
    """A clean database copy and an empty call manager for this test only. The server reads both per request."""
    from gtt import config, console
    from gtt.agent.rules import RuleBasedProvider
    db = tmp_path / "console.db"
    shutil.copy(db_path, db)
    monkeypatch.setattr(config, "DB_PATH", db)
    manager = console.CallManager(provider_factory=RuleBasedProvider, log_dir=tmp_path / "logs",
                                  export_dir=tmp_path / "orders")
    monkeypatch.setattr(console, "manager", manager)
    return manager


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch(headless=True)
        except PlaywrightError as e:  # Playwright installed but its Chromium is not
            if REQUIRE:
                pytest.fail(f"Chromium for Playwright is required here but did not launch: {e}")
            pytest.skip(f"Chromium for Playwright not installed (python -m playwright install chromium): {e}")
        yield b
        b.close()


@pytest.fixture()
def page(browser, server, fresh, request):
    """A fresh 1366x768 page on the console. Fails the test on any JavaScript error or console error (#63), and
    saves a screenshot when the test fails or an error was seen (the CI job uploads browser-artifacts/)."""
    ctx = browser.new_context(viewport={"width": 1366, "height": 768}, accept_downloads=True)
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    pg.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    pg.goto(server + "/")
    expect(pg.locator("#queue tbody tr").first).to_be_visible(timeout=15000)
    yield pg
    rep = getattr(request.node, "rep_call", None)          # set by the hook in conftest.py
    if (rep is not None and rep.failed) or errors:
        out = ROOT / "browser-artifacts"
        out.mkdir(exist_ok=True)
        pg.screenshot(path=str(out / f"{request.node.name}.png"), full_page=True)
    ctx.close()
    assert not errors, errors


# ---------------------------------------------------------------- helpers
def dial(page, contact: str):
    page.fill("#contact", contact)
    page.locator("#queue button", has_text="Dial").first.click()


def say(page, text: str) -> None:
    """Type the retailer's words like an operator and wait for the agent's reply (what the operator waits for; the
    reply box can stay disabled for good when the turn ends the call)."""
    expect(page.locator("#saytext")).to_be_enabled(timeout=10000)
    agent_msgs = page.locator("#transcript .msg.agent").count()
    page.fill("#saytext", text)
    page.click("#saybtn")
    page.wait_for_function(f"document.querySelectorAll('#transcript .msg.agent').length > {agent_msgs}",
                           timeout=10000)


def say_and_time_cart(page, text: str, cart_check) -> float:
    """Send a reply and return the ms from the server's reply (POST /say done) to the cart panel showing the change.
    `cart_check(cart_text) -> bool` says when the panel shows it."""
    expect(page.locator("#saytext")).to_be_enabled(timeout=10000)
    page.fill("#saytext", text)
    with page.expect_response(lambda r: r.url.endswith("/say") and r.request.method == "POST", timeout=10000) as resp:
        page.click("#saybtn")
    assert resp.value.ok
    t0 = time.perf_counter()
    deadline = t0 + 5
    while time.perf_counter() < deadline:
        if cart_check(page.locator("#cart").inner_text()):
            return (time.perf_counter() - t0) * 1000
        page.wait_for_timeout(20)
    raise AssertionError(f"cart never showed the change; it shows: {page.locator('#cart').inner_text()!r}")


def open_order(page):
    dial(page, "TEST-0003")
    expect(page.locator("#callhead")).to_contain_text("Friends Provisions", timeout=5000)
    say(page, "Haan main hi hoon")
    say(page, "Haan")


# ---------------------------------------------------------------- acceptance criteria of #63
def test_dial_from_the_queue_opens_the_call_with_greeting_and_agent_badge(page):
    first_row = page.locator("#queue tbody tr").first
    shop = first_row.locator("b").first.inner_text()
    first_row.locator("button", has_text="Dial").click()
    expect(page.locator("#callhead")).to_contain_text(shop, timeout=5000)
    expect(page.locator("#callhead")).to_contain_text("agent: rules")
    expect(page.locator("#transcript .msg.agent").first).to_be_visible()


def test_cart_shows_add_update_and_remove_within_one_second_of_the_reply(page):
    open_order(page)
    ms_add = say_and_time_cart(page, "Parachute 500 ml ke 10 aur Nihar 200 ml ke 5", lambda c: "Nihar" in c)
    ms_update = say_and_time_cart(page, "Parachute 15 kar do", lambda c: "15 piece" in c)
    ms_remove = say_and_time_cart(page, "Nihar hata do", lambda c: "Nihar" not in c and "Parachute" in c)
    assert max(ms_add, ms_update, ms_remove) < CART_BUDGET_MS, (ms_add, ms_update, ms_remove)


def test_full_order_lands_in_the_orders_tab_and_downloads_as_schema_valid_json(page, fresh, tmp_path):
    import jsonschema
    open_order(page)
    say(page, "Parachute 500 ml ke 10")
    say(page, "Bas")
    say(page, "Haan ji, confirm kar dijiye")
    expect(page.locator("#callhead")).to_contain_text("ORDER_PLACED", timeout=5000)
    call_id = next(iter(fresh.calls))
    page.click("#tab-orders")
    expect(page.locator("#pane")).to_contain_text("ORD-", timeout=5000)
    with page.expect_download(timeout=5000) as dl:
        page.locator("button", has_text="Download JSON").first.click()
    path = tmp_path / dl.value.suggested_filename
    dl.value.save_as(path)
    order = json.loads(path.read_text(encoding="utf-8"))
    jsonschema.validate(order, SCHEMA)
    assert path.name == order["order_id"] + ".json"
    assert order["call_id"] == call_id and [l["sku_id"] for l in order["lines"]] == ["P001"]   # THIS test's order


def test_events_tab_shows_a_callback_live_without_reloading(page):
    page.click("#tab-events")
    expect(page.locator("#pane")).not_to_contain_text("CALLBACK")       # fresh database: none before this call
    dial(page, "TEST-0003")
    expect(page.locator("#callhead")).to_contain_text("Friends Provisions", timeout=5000)
    say(page, "Haan main hi hoon")
    say(page, "Abhi busy hoon, shaam 5 baje call karna")
    page.click("#tab-events")
    expect(page.locator("#pane")).to_contain_text("CALLBACK", timeout=3000)
    expect(page.locator("#pane")).to_contain_text("R003")


def test_do_not_call_retailer_is_refused_and_no_call_opens(page, fresh):
    dial(page, "TEST-0001")
    expect(page.locator("#toast")).to_contain_text("DO_NOT_CALL", timeout=5000)
    page.wait_for_timeout(500)
    assert fresh.calls == {}                                   # nothing was started on the server
    assert page.locator("#callhead").inner_text().strip() == "none"
    expect(page.locator("#saytext")).to_be_disabled()


@pytest.mark.parametrize("preset", ["SS1", "SS2", "SS3", "SS4", "SS5", "SS6"])
def test_each_surprise_preset_opens_its_call_and_script_card(page, fresh, preset):
    page.locator("#presets button", has_text=preset).click()
    expect(page.locator("#card")).to_contain_text(preset, timeout=5000)
    expect(page.locator("#card li").first).to_be_visible()
    expect(page.locator("#callhead")).to_contain_text("live", timeout=5000)
    expect(page.locator("#toast")).to_contain_text(f"{preset} call opened", timeout=5000)
    assert len(fresh.calls) == 1


@pytest.mark.parametrize("width,height", [(1366, 768), (1920, 1080)])
def test_layout_has_no_horizontal_scroll(page, width, height):
    page.set_viewport_size({"width": width, "height": height})
    page.wait_for_timeout(200)
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    for panel in ("#queue", "#transcript", "#cart", "#presets"):
        box = page.locator(panel).bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= width + 1, (panel, box)
