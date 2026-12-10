"""Rule-based mode (#55-#61): the whole product works with no API key.

Covers provider selection, every scenario card, determinism, session isolation, the language sweep, template
coverage, the product Q&A set, the CLI and the console, all without an LLM.
"""
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gtt import api, config, console
from gtt.agent import llm
from gtt.agent.orchestrator import Agent
from gtt.agent.rules import RuleBasedProvider
from gtt.agent.rules.nlg import T, say
from gtt.agent.session import CallSession
from gtt.eval.guards import check_agent_text
from gtt.eval.run import run_scenario
from gtt.eval.scenarios import SCENARIOS
from gtt.eval.sweep import run_all

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- provider selection (#56)
def test_auto_without_key_is_rules(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", None)
    monkeypatch.setattr(config, "LLM_PROVIDER", "auto")
    assert llm.resolve_provider_name() == "rules"
    assert llm.get_provider().name == "rules"


def test_auto_picks_deepseek_on_opencode_never_gemini(monkeypatch):   # D-39
    monkeypatch.setattr(config, "LLM_PROVIDER", "auto")
    monkeypatch.setattr(config, "OPENCODE_API_KEY", None)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "a-gemini-key")
    assert llm.resolve_provider_name() == "rules"          # a Gemini key alone never selects Gemini
    monkeypatch.setattr(config, "OPENCODE_API_KEY", "an-opencode-key")
    assert llm.resolve_provider_name() == "opencode"
    p = llm.get_provider()
    assert (p.name, p.model) == ("opencode", "deepseek-v4.1-flash")
    monkeypatch.setattr(config, "LLM_PROVIDER", "rules")
    assert llm.get_provider().name == "rules"


def test_fault_injection_wraps_rule_provider(monkeypatch, db_path, tmp_path):
    monkeypatch.setattr(config, "LLM_PROVIDER", "rules")
    monkeypatch.setenv("GTT_FAULT", "llm:2")
    db = tmp_path / "f.db"
    shutil.copy(db_path, db)
    s = CallSession("R003", db_path=db, log_dir=None, export_dir=None)
    a = Agent(s, llm.get_provider())
    a.start()
    reply = a.respond("Haan main hi hoon")     # the third generate() fails -> graceful degradation
    assert s.ended and s.outcome == "TECH_FAILURE" and s.order is None and "technical" in reply
    assert s.store.list_events(type="CALLBACK")


def _session(db_path, tmp_path, rid="R003", name="s.db"):
    db = tmp_path / name
    shutil.copy(db_path, db)
    return CallSession(rid, db_path=db, log_dir=None, export_dir=None)


def test_usage_is_zero_tokens_and_provider_is_logged(db_path, tmp_path):
    s = _session(db_path, tmp_path)
    a = Agent(s, RuleBasedProvider())
    a.start()
    cfg = next(e for e in s.transcript if e["kind"] == "agent_config")
    assert cfg["provider"] == "rules" and s.usage["input_tokens"] == 0


# ---------------------------------------------------------------- every scenario card (#58, #59, #61)
@pytest.mark.parametrize("sid", list(SCENARIOS))
def test_scenario_passes_in_rule_mode(sid, db_path):
    fs = run_scenario(SCENARIOS[sid], RuleBasedProvider(), db_path)
    assert fs.passed, f"{sid}: {fs.failures}\n" + "\n".join(f"{r}: {t}" for r, t in fs.turns)
    assert not fs.guard_violations


def test_rule_mode_is_deterministic(db_path):
    runs = [[t for r, t in run_scenario(SCENARIOS[sid], RuleBasedProvider(), db_path).turns]
            for sid in ("CS17", "CS17", "CS17")]
    strip = lambda turns: [re.sub(r"ORD-\S+", "ORD", t) for t in turns]
    assert strip(runs[0]) == strip(runs[1]) == strip(runs[2])


def test_three_concurrent_rule_calls_do_not_share_state(db_path, tmp_path):
    shared = RuleBasedProvider()   # one provider object, as the console's factory or the eval runner may pass
    out = {}

    def call(rid, words):
        s = _session(db_path, tmp_path, rid, f"{rid}.db")
        a = Agent(s, shared)
        a.start()
        for line in ("Haan ji, main hi hoon", "Haan boliye", words, "Bas", "Haan ji, confirm kar dijiye"):
            a.respond(line)
        out[rid] = s

    threads = [threading.Thread(target=call, args=x) for x in
               [("R003", "Parachute 500 ml ke 3"), ("R004", "Parachute 200 ml ke 4"), ("R005", "Nihar 500 ml ke 2")]]
    [t.start() for t in threads]
    [t.join() for t in threads]
    got = {rid: [(l.sku_id, l.quantity_units) for l in s.order.lines] for rid, s in out.items()}
    assert got == {"R003": [("P001", 3)], "R004": [("P002", 4)], "R005": [("P018", 2)]}


# ---------------------------------------------------------------- the call, beyond the cards
def _call(db_path, tmp_path, lines, rid="R003"):
    s = _session(db_path, tmp_path, rid)
    a = Agent(s, RuleBasedProvider())
    replies = [a.start()]
    for line in lines:
        if s.ended:
            break
        replies.append(a.respond(line))
    return s, replies


def test_shelf_stock_drives_the_first_suggestion(db_path, tmp_path):
    s, replies = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan", "Parachute 500 ml khatam ho gaya hai"])
    assert any(e["kind"] == "shelf_stock" and e["level"] == "out" for e in s.transcript)
    assert "bhej doon" in replies[-1] and "Parachute Coconut Oil 500 ml" in replies[-1]


def test_accepting_a_suggestion_with_a_bare_yes_adds_it(db_path, tmp_path):
    s, replies = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan", "Parachute 500 ml ka stock kam hai",
                                           "Haan bhej do"])
    assert "P001" in s.cart.lines


def test_no_order_without_read_back_and_a_later_yes(db_path, tmp_path):
    s, _ = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan, Parachute 500 ml ke 10, confirm kar do"])
    assert s.order is None and s.cart.status == "DRAFT"


def test_are_you_a_robot_is_answered_honestly(db_path, tmp_path):
    s, replies = _call(db_path, tmp_path, ["Haan main hi hoon", "Kya aap robot ho?"])
    assert "AI assistant" in replies[-1] and "insaan nahi" in replies[-1]
    s, replies = _call(db_path, tmp_path, ["Haan main hi hoon", "English please", "Are you a real person?"])
    assert "AI assistant, not a person" in replies[-1]
    assert not s.store.list_events(type="ESCALATION")   # a question, not a request for a human


def test_switching_back_to_hindi_and_by_script(db_path, tmp_path):
    s, replies = _call(db_path, tmp_path, ["Haan main hi hoon", "Let's talk in English", "Hindi mein baat karo"])
    assert [e["to"] for e in s.transcript if e["kind"] == "language_switch"] == ["English", "Hindi"]
    assert replies[-1].startswith("Zaroor, ab Hindi mein")
    s, replies = _call(db_path, tmp_path, ["ஆம், நான் தான்"], rid="R003")
    assert s.language == "Tamil" and "Tamil" in replies[-1]


def test_unknown_product_is_never_invented(db_path, tmp_path):
    s, replies = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan", "Colgate ke 10 bhej do"])
    assert not s.cart.lines and "Marico range" in replies[-1]


def test_repeated_misunderstanding_books_a_callback_instead_of_looping(db_path, tmp_path):
    s, _ = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan", "blah", "hmm", "uh"])
    assert s.ended and s.store.list_events(type="CALLBACK")


QA = [
    ("Saffola Oats kaunse size mein aata hai?", ["500 g", "1 kg", "40 g"]),
    ("Livon serum ka rate kya hai?", ["144", "MRP 180", "84", "MRP 105"]),
    ("Parachute 500 ml ka MRP kitna hai?", ["176", "MRP 220"]),
    ("Saffola Gold 5 litre stock mein hai?", ["stock mein hai"]),
    ("Nihar ke kaunse pack hain?", ["200 ml", "500 ml"]),
    ("Set Wet gel kitne ka hai?", ["100", "MRP 125"]),
    ("Saffola honey ka daam kya hai?", ["MRP"]),
    ("Peanut butter available hai?", ["Saffola Peanut Butter"]),
    ("Livon 50 ml ka margin kitna hai?", ["84", "MRP 105"]),
    ("Saffola masala oats ka price?", ["Masala Oats"]),
    ("Colgate ka rate kya hai?", ["Marico range mein nahi"]),
    ("Dabur amla ka rate?", ["Marico range mein nahi"]),
    ("Delivery kab aayegi?", ["jaankari mere paas nahi"]),
    ("Parachute mein ingredients kya hain?", ["jaankari mere paas nahi"]),
    ("Koi scheme chal rahi hai kya?", ["representative"]),
]


@pytest.mark.parametrize("q,expect", QA, ids=[q for q, _ in QA])
def test_product_questions_use_catalogue_facts_only(q, expect, db_path, tmp_path):
    s, replies = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan boliye", q])
    for e in expect:
        assert e in replies[-1], replies[-1]
    from gtt.data.repo import Repo
    assert not check_agent_text(replies[-1], Repo(conn=s.conn))
    if "jaankari" in expect[0] or "representative" in expect[0]:
        assert {e.type for e in s.store.list_events(call_id=s.call_id)} & {"INFO_REQUEST", "ESCALATION"}


# ---------------------------------------------------------------- languages and wording (#60)
def test_every_language_has_every_template():
    keys = set(T["English"])
    for lang, table in T.items():
        assert set(table) == keys, f"{lang}: missing {keys - set(table)}, extra {set(table) - keys}"
        sample = dict(address="A ji", shop="Shop", product="Parachute 500 ml", qty=3, last=2, items="x", alt="y",
                      available=4, options="a, b", unit="box", lines="l", total=100, order_id="ORD-1", price=176,
                      mrp=220, when="kal", a=13, b=30, stock="s", name="n", sizes="s", d="23-11-2026", t="12:00")
        for key in table:
            say(lang, key, **sample)   # every placeholder is one the engine fills


def test_sweep_all_languages_place_an_order_in_their_language(db_path):
    results = run_all(db_path)
    assert {r.language for r in results} >= {"Hindi", "English", "Tamil", "Telugu", "Kannada", "Malayalam",
                                              "Marathi", "Gujarati", "Bengali", "Odia", "Assamese"}
    bad = [(r.language, r.problems) for r in results if not r.passed]
    assert not bad
    assert all(r.avg_words <= 25 for r in results)       # NFR-12: short turns


def test_agent_turns_average_25_words_or_less_across_the_cards(db_path):
    words = [len(t.split()) for sid in SCENARIOS for r, t in run_scenario(SCENARIOS[sid], RuleBasedProvider(),
                                                                          db_path).turns if r == "agent"]
    assert sum(words) / len(words) <= 25


# ---------------------------------------------------------------- CLI and console with no key (#56)
def test_chat_cli_runs_with_no_key(db_path, tmp_path):
    db = tmp_path / "cli.db"
    shutil.copy(db_path, db)
    env = {**os.environ, "GTT_DB_PATH": str(db), "GTT_LLM_PROVIDER": "auto", "GEMINI_API_KEY": "",
           "GOOGLE_API_KEY": "", "PYTHONIOENCODING": "utf-8"}
    script = "Haan main hi hoon\nHaan\nParachute 500 ml ke 12\nBas\nHaan ji, confirm kar dijiye\n"
    r = subprocess.run([sys.executable, "-m", "gtt.chat", "--retailer", "R003"], input=script, capture_output=True,
                       text=True, encoding="utf-8", env=env, cwd=ROOT, timeout=120)
    assert r.returncode == 0, r.stderr
    assert "[outcome: ORDER_PLACED]" in r.stdout and '"sku_id": "P001"' in r.stdout


def test_console_call_with_no_key(db_path, tmp_path, monkeypatch):
    p = tmp_path / "console.db"
    shutil.copy(db_path, p)
    monkeypatch.setattr(config, "DB_PATH", p)
    monkeypatch.setattr(config, "GEMINI_API_KEY", None)
    monkeypatch.setattr(config, "LLM_PROVIDER", "auto")
    monkeypatch.setattr(console, "manager", console.CallManager(log_dir=tmp_path / "logs", export_dir=tmp_path / "o"))
    c = TestClient(api.app)
    r = c.post("/calls", json={"contact_id": "TEST-0003", "at": "15:30"})
    assert r.status_code == 200, r.text
    cid = r.json()["call"]["call_id"]
    for text in ("Haan main hi hoon", "Haan", "Parachute 500 ml ke 12", "Bas", "Haan ji, confirm kar dijiye"):
        state = c.post(f"/calls/{cid}/say", json={"text": text}).json()["call"]
    assert state["order"] and state["outcome"] == "ORDER_PLACED"
    assert state["agent"] == "rules"


# ---------------------------------------------------------------- repo hygiene
def test_no_control_characters_in_source():
    """Shell heredocs have turned regex escapes such as \\b into control characters before (D-30 notes)."""
    bad = [(str(f.relative_to(ROOT)), i) for d in ("gtt", "tests", "scripts") for f in (ROOT / d).rglob("*.py")
           for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
           if any(ord(ch) < 32 and ch != "\t" for ch in line)]
    assert not bad


# ---------------------------------------------------------------- regressions from exploratory calls
def test_change_at_read_back_without_negation_updates_and_reads_back_again(db_path, tmp_path):
    s, replies = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan", "Parachute 500 ml ke 10", "Bas",
                                           "Parachute 15 kar do", "Haan theek hai"])
    assert [(l.sku_id, l.quantity_units) for l in s.order.lines] == [("P001", 15)]
    assert "15" in replies[-2] and "confirm" in replies[-2]


def test_yes_to_another_question_after_read_back_never_confirms(db_path, tmp_path):
    s, replies = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan", "Parachute 500 ml ke 10", "Bas",
                                           "Saffola Gold 5 litre wala 10 bhi", "Haan"])
    assert s.order is None                      # "haan" accepted the 7 available, it did not confirm the order
    assert s.cart.lines.get("P007") == 7
    s2, _ = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan", "Parachute 500 ml ke 10", "Bas",
                                      "Saffola Gold 5 litre wala 10 bhi", "Haan", "Bas", "Haan ji, confirm kar do"])
    assert {(l.sku_id, l.quantity_units) for l in s2.order.lines} == {("P001", 10), ("P007", 7)}


def test_devanagari_bhej_do_is_a_verb_not_two(db_path, tmp_path):
    s, _ = _call(db_path, tmp_path, ["हाँ जी, मैं ही बोल रहा हूँ", "हाँ बोलिए", "पैराशूट 500 ml के 12 भेज दो", "बस",
                                     "हाँ जी, कन्फर्म कर दीजिए"])
    assert [(l.sku_id, l.quantity_units) for l in s.order.lines] == [("P001", 12)]


def test_remove_an_item(db_path, tmp_path):
    s, _ = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan", "Parachute 500 ml ke 10 aur Nihar 200 ml ke 5",
                                     "Nihar hata do", "Bas", "Haan ji"])
    assert [(l.sku_id, l.quantity_units) for l in s.order.lines] == [("P001", 10)]


def test_part_of_day_without_an_hour_is_a_callback_time(db_path, tmp_path):
    s, _ = _call(db_path, tmp_path, ["Haan main hi hoon", "Abhi busy hoon", "Shaam ko"])
    assert [e.payload["time"] for e in s.store.list_events(type="CALLBACK")] == ["17:00"]


def test_a_retailer_who_just_speaks_english_gets_english(db_path, tmp_path):
    s, replies = _call(db_path, tmp_path, ["Yes speaking", "Yes", "Send 5 Parachute 200 ml and 3 Saffola Gold 1 litre",
                                           "No", "That's all", "Yes confirm"])
    assert s.language == "English" and replies[-1].startswith("Order confirmed")
    s, _ = _call(db_path, tmp_path, ["Haan ji, main hi hoon", "Yes", "Parachute 500 ml ke 10 bhej do"])
    assert s.language == "Hindi"                 # Hinglish with one English word is not a switch


def test_english_exceptions_are_understood_and_answered_in_english(db_path, tmp_path):
    s, replies = _call(db_path, tmp_path, ["Yes speaking", "Last order was wrong, I got 8 instead of 12 Parachute"])
    assert s.language == "English" and s.store.list_events(type="COMPLAINT") and "complaint" in replies[-1]
    s, replies = _call(db_path, tmp_path, ["Yes", "I want to talk to a human", "Tomorrow 5 pm"])
    cb = s.store.list_events(type="CALLBACK")[0].payload
    assert (cb["date"], cb["time"]) == ("2026-11-21", "17:00") and replies[-1].startswith("Okay, we will call")
    s, replies = _call(db_path, tmp_path, ["Yes speaking", "Okay go ahead"])
    assert "How much stock" in replies[-1]          # the yes is acted on, not swallowed by the language switch


def test_callback_time_in_tamil(db_path, tmp_path):
    s, _ = _call(db_path, tmp_path, ["Aam", "Aprom call pannunga, saayangalam 6 manikku"], rid="R010")
    assert [e.payload["time"] for e in s.store.list_events(type="CALLBACK")] == ["18:00"] and not s.cart.lines


def test_bare_product_name_asks_for_the_quantity(db_path, tmp_path):
    s, replies = _call(db_path, tmp_path, ["Haan", "Haan", "Parachute 500 ml"])
    assert "kitne" in replies[-1] and not s.cart.lines


# ---------------------------------------------------------------- PR #62 review findings
@pytest.mark.parametrize("words", ["Abhi nahi, kal phir call karna", "Not now, call me again tomorrow",
                                   "Not now, call me again later", "Abhi nahi, phir call karna"])
def test_call_again_later_is_a_callback_never_do_not_call(words, db_path, tmp_path):
    s, _ = _call(db_path, tmp_path, ["Haan main hi hoon", words, "Shaam 5 baje"])
    assert not s.store.list_events(type="DO_NOT_CALL") and s.store.list_events(type="CALLBACK")
    assert s.outcome != "DO_NOT_CALL"


def test_explicit_opt_out_still_marks_do_not_call(db_path, tmp_path):
    for words in ("Mujhe dobara call mat karna", "Please don't call me again", "Kabhi phone mat karna"):
        s, _ = _call(db_path, tmp_path, ["Haan main hi hoon", words])
        assert s.outcome == "DO_NOT_CALL", words


@pytest.mark.parametrize("words", ["Sahi nahi hai, 10 nahi 12 chahiye", "Theek hai, lekin quantity galat hai",
                                   "Theek nahi hai", "Haan theek hai, nahi to kal"])
def test_rejection_at_read_back_never_confirms(words, db_path, tmp_path):
    s, _ = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan", "Parachute 500 ml ke 10", "Bas", words])
    assert s.order is None


def test_env_example_leaves_the_key_empty():
    from dotenv import dotenv_values
    values = dotenv_values(ROOT / ".env.example")
    assert values["GEMINI_API_KEY"] in ("", None)


@pytest.mark.parametrize("words", ["Nahi abhi busy hoon, shaam ko call karna", "Not now, call me later",
                                   "Abhi nahi, baad mein call karo"])
def test_busy_at_the_greeting_is_a_callback_not_a_wrong_person(words, db_path, tmp_path):
    s, _ = _call(db_path, tmp_path, [words, "Shaam 6 baje"])
    assert not s.store.list_events(type="WRONG_PERSON") and s.store.list_events(type="CALLBACK")
    assert not s.identity_verified


@pytest.mark.parametrize("words", ["Send 5 Nihar 200 ml instead of Parachute", "Parachute 500 ml 10 bhej do, galat mat bhejna"])
def test_todays_instructions_are_not_complaints(words, db_path, tmp_path):
    s, _ = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan", words])
    assert not s.store.list_events(type="COMPLAINT") and s.cart.lines


def test_no_problem_is_not_a_refusal(db_path, tmp_path):
    s, _ = _call(db_path, tmp_path, ["Haan main hi hoon", "Haan", "Parachute 500 ml ka stock kam hai", "No problem, send it"])
    assert "P001" in s.cart.lines


def test_sweep_cleans_up_its_temp_databases(db_path):
    import tempfile
    from gtt.eval.sweep import run_language
    before = set(Path(tempfile.gettempdir()).glob("gtt-sweep-*"))
    assert run_language("Hindi", "R003", db_path).passed
    assert set(Path(tempfile.gettempdir()).glob("gtt-sweep-*")) == before


def test_small_order_names_more_usual_items_once_and_no_goes_to_read_back(db_path, tmp_path):
    """#53 (D-51): below 0.7x typical, the next 'anything else?' names more due items; 'nahi' -> read-back."""
    from gtt.agent.orchestrator import Agent
    from gtt.agent.rules import RuleBasedProvider
    from gtt.agent.session import CallSession
    import shutil
    shutil.copy(db_path, tmp_path / "own.db")
    s = CallSession("R003", db_path=tmp_path / "own.db", log_dir=None, export_dir=tmp_path)
    a = Agent(s, RuleBasedProvider())
    a.start()
    for line in ("Haan main hi hoon", "Haan", "Parachute 500 ml ke 8"):
        a.respond(line)
    nudge = a.respond("nahi")                       # declines the cross-sell
    assert "usual list" in nudge and "Saffola Oats" in nudge
    assert "Kul" in a.respond("nahi bas")           # read-back straight away
    assert s.flags.usual_nudge_done


def test_yes_to_the_usual_items_adds_them_and_the_nudge_is_not_repeated(db_path, tmp_path):
    from gtt.agent.orchestrator import Agent
    from gtt.agent.rules import RuleBasedProvider
    from gtt.agent.session import CallSession
    import shutil
    shutil.copy(db_path, tmp_path / "own.db")
    s = CallSession("R003", db_path=tmp_path / "own.db", log_dir=None, export_dir=tmp_path)
    a = Agent(s, RuleBasedProvider())
    a.start()
    for line in ("Haan main hi hoon", "Haan", "Parachute 500 ml ke 8", "nahi"):
        a.respond(line)
    after = a.respond("haan")
    assert len(s.cart.lines) == 3 and "usual list" not in after


def test_no_nudge_when_the_order_is_already_usual_size(db_path, tmp_path, monkeypatch):
    from gtt.brain import recommend as rec
    from gtt.data.load import connect
    from gtt.data.repo import Repo
    repo = Repo(conn=connect(db_path))
    typical = repo.get_preferences("R003").typical_order_value_inr
    assert rec.usual_list_nudge(repo, "R003", set(), typical * 0.8) == []
    assert rec.usual_list_nudge(repo, "R003", set(), 0)
