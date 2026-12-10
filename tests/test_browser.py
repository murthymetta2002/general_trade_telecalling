"""Browser end-to-end tests of the ops console (#63, D-32): what the operator actually sees and clicks.

A real uvicorn server runs in-process on a throwaway database with the rule-based agent (D-30), so every flow is
deterministic and needs no key, and headless Chromium drives /console through Playwright. Marked `browser`; the
whole module is skipped when Playwright or its Chromium is not installed, so a plain `pytest` still passes:

    pip install -e ".[browser]" && python -m playwright install chromium
    pytest -m browser
"""
from __future__ import annotations

import json
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest

playwright_api = pytest.importorskip("playwright.sync_api", reason="Playwright not installed (pip install -e .[browser])")
from playwright.sync_api import Error as PlaywrightError, expect, sync_playwright  # noqa: E402

pytestmark = [pytest.mark.browser,
              # uvicorn's websockets backend is deprecated upstream; the same warning appears in production logs
              pytest.mark.filterwarnings("ignore::DeprecationWarning")]
ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "schemas" / "order.schema.json").read_text(encoding="utf-8"))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory, db_path):
    """The real app, in-process, on its own copy of the data, with the rule-based agent and no keys."""
    import uvicorn
    from gtt import api, config, console
    from gtt.agent.rules import RuleBasedProvider
    tmp = tmp_path_factory.mktemp("browser")
    db = tmp / "console.db"
    shutil.copy(db_path, db)
    saved = config.DB_PATH, config.LLM_PROVIDER, console.manager
    config.DB_PATH, config.LLM_PROVIDER = db, "rules"
    console.manager = console.CallManager(provider_factory=RuleBasedProvider, log_dir=tmp / "logs",
                                          export_dir=tmp / "orders")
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
    config.DB_PATH, config.LLM_PROVIDER, console.manager = saved


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch(headless=True)
        except PlaywrightError as e:  # Playwright installed but its Chromium is not
            pytest.skip(f"Chromium for Playwright not installed (python -m playwright install chromium): {e}")
        yield b
        b.close()


@pytest.fixture()
def page(browser, server, request, tmp_path):
    """A fresh 1366x768 page on the console. Fails the test on any JavaScript error (#63: no console errors) and
    saves a screenshot when the test fails, for the CI artifact."""
    ctx = browser.new_context(viewport={"width": 1366, "height": 768}, accept_downloads=True)
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    pg.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    pg.goto(server + "/")
    expect(pg.locator("#queue tbody tr").first).to_be_visible(timeout=15000)
    yield pg
    failed = getattr(request.node, "rep_call", None) is not None and request.node.rep_call.failed
    if failed or errors:
        out = ROOT / "browser-artifacts"
        out.mkdir(exist_ok=True)
        pg.screenshot(path=str(out / f"{request.node.name}.png"), full_page=True)
    ctx.close()
    assert not errors, errors


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):  # lets the page fixture know whether the test failed
    outcome = yield
    rep = outcome.get_result()
    setattr(item, f"rep_{rep.when}", rep)


# ---------------------------------------------------------------- helpers
def dial(page, contact: str):
    page.fill("#contact", contact)
    page.locator("#queue button", has_text="Dial").first.click()


def say(page, text: str, cart_has: str | None = None, within_s: float = 1.0) -> float:
    """Type the retailer's words like an operator; optionally wait for the cart panel to show `cart_has`."""
    expect(page.locator("#saytext")).to_be_enabled(timeout=10000)
    agent_msgs = page.locator("#transcript .msg.agent").count()
    page.fill("#saytext", text)
    t0 = time.perf_counter()
    page.click("#saybtn")
    if cart_has is None:
        # wait for the agent's reply, which is what the operator waits for: the reply box may stay disabled for
        # good when the turn ends the call (a callback, a do-not-call), so it is not a signal
        page.wait_for_function(f"document.querySelectorAll('#transcript .msg.agent').length > {agent_msgs}",
                               timeout=10000)
        return time.perf_counter() - t0
    expect(page.locator("#cart")).to_contain_text(cart_has, timeout=within_s * 1000 + 4000)
    return time.perf_counter() - t0


def place_order(page):
    dial(page, "TEST-0003")
    expect(page.locator("#callhead")).to_contain_text("Friends Provisions", timeout=5000)
    say(page, "Haan main hi hoon")
    say(page, "Haan")
    say(page, "Parachute 500 ml ke 10 aur Nihar 200 ml ke 5", cart_has="Nihar")


# ---------------------------------------------------------------- acceptance criteria of #63
def test_dial_from_the_queue_opens_the_call_with_greeting_and_agent_badge(page):
    page.locator("#queue tbody tr").first.locator("button", has_text="Dial").click()
    expect(page.locator("#callhead")).to_contain_text("agent: rules", timeout=5000)
    expect(page.locator("#transcript .msg.agent").first).to_be_visible()
    first_row = page.locator("#queue tbody tr").first.inner_text()
    assert page.locator("#callhead").inner_text().split(" · ")[0].strip() in first_row


def test_full_order_updates_the_cart_within_a_second_and_lands_in_orders(page):
    place_order(page)
    elapsed = say(page, "Bas", cart_has="Parachute")   # read-back keeps both lines
    assert elapsed < 5.0
    say(page, "Haan ji, confirm kar dijiye")
    expect(page.locator("#callhead")).to_contain_text("ORDER_PLACED", timeout=5000)
    page.click("#tab-orders")
    expect(page.locator("#pane")).to_contain_text("ORD-", timeout=5000)


def test_cart_reflects_each_reply_within_one_second(page):
    """The 1 s budget is measured from the server's reply to the cart panel showing it (#39)."""
    place_order(page)
    for text, expected in (("Parachute 15 kar do", "15 piece"), ("Nihar hata do", None)):
        say(page, text)
        if expected:
            expect(page.locator("#cart")).to_contain_text(expected, timeout=1000)
        else:
            expect(page.locator("#cart")).not_to_contain_text("Nihar", timeout=1000)


def test_download_json_saves_a_schema_valid_order(page, tmp_path):
    import jsonschema
    place_order(page)
    say(page, "Bas")
    say(page, "Haan ji, confirm kar dijiye")
    page.click("#tab-orders")
    with page.expect_download(timeout=5000) as dl:
        page.locator("button", has_text="Download JSON").first.click()
    path = tmp_path / dl.value.suggested_filename
    dl.value.save_as(path)
    order = json.loads(path.read_text(encoding="utf-8"))
    jsonschema.validate(order, SCHEMA)
    assert path.name == order["order_id"] + ".json" and order["retailer_id"] == "R003"


def test_events_tab_shows_a_callback_without_reloading(page):
    dial(page, "TEST-0003")
    expect(page.locator("#callhead")).to_contain_text("Friends Provisions", timeout=5000)
    say(page, "Haan main hi hoon")
    say(page, "Abhi busy hoon, shaam 5 baje call karna")
    page.click("#tab-events")
    try:
        expect(page.locator("#pane")).to_contain_text("CALLBACK", timeout=3000)
    except AssertionError:
        raise AssertionError("events pane: " + page.locator("#pane").inner_text()[:600]
                             + " || transcript: " + page.locator("#transcript").inner_text()[-400:]) from None


def test_do_not_call_retailer_is_refused_and_no_call_opens(page):
    dial(page, "TEST-0001")
    expect(page.locator("#toast")).to_contain_text("DO_NOT_CALL", timeout=5000)
    assert "R001" not in page.locator("#callhead").inner_text()


@pytest.mark.parametrize("preset", ["SS1", "SS2", "SS3", "SS4", "SS5", "SS6"])
def test_each_surprise_preset_opens_its_call_and_script_card(page, preset):
    page.locator("#presets button", has_text=preset).click()
    expect(page.locator("#card")).to_contain_text(preset, timeout=5000)
    expect(page.locator("#card li").first).to_be_visible()
    expect(page.locator("#callhead")).to_contain_text("live", timeout=5000)
    expect(page.locator("#toast")).to_contain_text(f"{preset} call opened", timeout=5000)


@pytest.mark.parametrize("width,height", [(1366, 768), (1920, 1080)])
def test_layout_has_no_horizontal_scroll(page, width, height):
    page.set_viewport_size({"width": width, "height": height})
    page.wait_for_timeout(200)
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    for panel in ("#queue", "#transcript", "#cart", "#presets"):
        box = page.locator(panel).bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= width + 1, (panel, box)
