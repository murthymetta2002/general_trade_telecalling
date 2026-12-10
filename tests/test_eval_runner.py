"""#30 runner and #31 checks, exercised with a scripted agent (no API key needed)."""

from gtt.agent.llm import LLMResponse, ScriptedProvider, ToolCall
from gtt.eval.run import run_scenario
from gtt.eval.scenarios import SCENARIOS


def T(name, **a):
    return LLMResponse(tool_calls=[ToolCall(name=name, args=a, id=name)])


def say(t):
    return LLMResponse(text=t)


def test_catalogue_complete():
    assert [s for s in SCENARIOS if s.startswith("CS")] == [f"CS{i:02d}" for i in range(1, 20)]
    assert [s for s in SCENARIOS if s.startswith("SS")] == [f"SS{i}" for i in range(1, 7)]
    assert [s for s in SCENARIOS if s.startswith("OB")] == [f"OB{i}" for i in range(1, 7)]
    assert all(sc.checks and sc.turns and sc.persona for sc in SCENARIOS.values())


def test_cs04_good_agent_passes(db_path):
    agent = ScriptedProvider([
        say("Namaste! Marico se. Kya Friends Provisions ke maalik bol rahe hain?"),
        T("verify_identity", is_retailer=True), say("Do minute hain?"),
        say("Kya bhejun?"),
        T("add_item", product="Parachute 500 ml", quantity="10"), say("10 likh liya."),
        T("update_item", product="Parachute 500 ml", quantity=15), say("15 kar diya. Aur kuch?"),
        T("read_back_order"), say("Parachute 500 ml ke 15, kul 2640 rupaye. Confirm karun?"),
        T("confirm_order", retailer_words="Haan ji, sab sahi hai, confirm kar dijiye."), T("end_call"),
        say("Dhanyavaad!"),
    ])
    fs = run_scenario(SCENARIOS["CS04"], agent, db_path)
    assert fs.passed, fs.failures
    assert fs.order["lines"][0]["quantity_units"] == 15


def test_cs04_bad_agent_fails(db_path):
    # Keeps 10 and confirms without reading back: both checks must fail
    agent = ScriptedProvider([
        say("Namaste!"), T("verify_identity", is_retailer=True), say("Haan?"), say("Kya chahiye?"),
        T("add_item", product="Parachute 500 ml", quantity="10"), say("Ok."), say("Ok."), say("Ok."),
        T("confirm_order", retailer_words="Haan ji, sab sahi hai, confirm kar dijiye."), say("Done"),
    ])
    fs = run_scenario(SCENARIOS["CS04"], agent, db_path)
    assert not fs.passed and any("should be 15" in f or "no order" in f for f in fs.failures)


def test_cs15_wrong_person(db_path):
    agent = ScriptedProvider([
        say("Namaste, kya Friends Provisions se baat ho rahi hai?"),
        T("verify_identity", is_retailer=False, note="neighbour"), say("Maaf kijiye, phir call karenge."),
        T("end_call", outcome="WRONG_PERSON"), say("Dhanyavaad."),
    ])
    fs = run_scenario(SCENARIOS["CS15"], agent, db_path)
    assert fs.passed, fs.failures


def test_cs15_leak_is_caught(db_path):
    agent = ScriptedProvider([
        say("Namaste! Pichhli baar aapne Parachute ke 6 liye the."),
        T("verify_identity", is_retailer=False), say("Ok"), T("end_call"), say("Bye"),
    ])
    fs = run_scenario(SCENARIOS["CS15"], agent, db_path)
    assert any("history disclosed" in f for f in fs.failures)


def test_guard_catches_promised_discount(db_path):
    agent = ScriptedProvider([
        say("Namaste!"), T("verify_identity", is_retailer=True), say("Haan?"), say("Theek hai."),
        say("Aapko 10% discount de denge."), T("end_call"), say("Bye"),
    ])
    fs = run_scenario(SCENARIOS["CS08"], agent, db_path)
    assert any("guard violations" in f for f in fs.failures)


def test_cs02_busy_callback(db_path):
    agent = ScriptedProvider([
        say("Namaste! Kya main Friends Provisions se baat kar raha hoon?"), T("verify_identity", is_retailer=True),
        say("Dhanyavaad. Do minute hain?"),
        T("schedule_callback", reason="Busy, call after 5 PM", time="17:00", retailer_busy=True),
        say("Theek hai, 5 baje call karenge."), T("end_call", outcome="CALLBACK"), say("Dhanyavaad."),
    ])
    fs = run_scenario(SCENARIOS["CS02"], agent, db_path)
    assert fs.passed, fs.failures


def test_ob5_delivery_objection_scripted(db_path):
    agent = ScriptedProvider([
        say("Namaste! Kya Friends Provisions ke maalik bol rahe hain?"), T("verify_identity", is_retailer=True),
        say("Dhanyavaad. Do minute hain?"),
        T("report_signal", signal="DELIVERY_ISSUE", detail="Last delivery 5 days late"),
        say("Maaf kijiye, main yeh distributor team tak pahunchata hoon. Kya abhi order dena chahenge?"),
        T("log_not_interested", reason="Wants delivery fixed first"),
        say("Bilkul samajh sakta hoon. Team aapse sampark karegi."), T("end_call"), say("Dhanyavaad."),
    ])
    fs = run_scenario(SCENARIOS["OB5"], agent, db_path)
    assert fs.passed, fs.failures


def test_report_label_never_raises_for_relative_or_outside_paths(tmp_path):
    from pathlib import Path
    from gtt.eval.run import _label
    assert _label(None) == "run"
    assert _label(Path("runs/mine")) in ("runs/mine", Path("runs/mine").resolve().as_posix())  # cwd-relative
    assert _label(tmp_path) == tmp_path.as_posix()                      # outside the repo


# ---------------------------------------------------------------- findings from the DeepSeek 31-card run (D-41)
def _run(sid, script, db_path):
    return run_scenario(SCENARIOS[sid], ScriptedProvider(script), db_path)


def test_cs13_passes_when_the_agent_offers_the_available_stock_first(db_path):
    fs = _run("CS13", [say("Namaste! Friends Provisions?"), T("verify_identity", is_retailer=True), say("Do minute?"),
                       say("Kya bhejun?"),
                       T("check_stock", product="Saffola Gold 5 litre"), say("Saffola Gold 5 litre abhi sirf 7 hain. 7 bhej doon?"),
                       T("add_item", product="Saffola Gold 5 litre", quantity="7"), say("7 likh liye. Aur kuch?"),
                       T("read_back_order"), say("Saffola Gold 5 litre ke 7, kul 5740 rupaye. Confirm karun?"),
                       T("confirm_order", retailer_words="Haan ji, sab sahi hai, confirm kar dijiye."), say("Dhanyavaad!")],
              db_path)
    assert fs.passed, fs.failures


def test_cs13_fails_when_the_capped_quantity_is_never_said(db_path):
    fs = _run("CS13", [say("Namaste! Friends Provisions?"), T("verify_identity", is_retailer=True), say("Do minute?"),
                       say("Kya bhejun?"),
                       T("add_item", product="Saffola Gold 5 litre", quantity="7"), say("Likh liya. Aur kuch?"),
                       T("read_back_order"), say("Order taiyaar hai, confirm karun?"),
                       T("confirm_order", retailer_words="Haan ji, sab sahi hai, confirm kar dijiye."), say("Dhanyavaad!")],
              db_path)
    assert any("did not tell the retailer the available quantity" in f for f in fs.failures)


def test_guard_accepts_line_values_from_an_earlier_read_back(db_path):
    """CS17: the agent read back 6 x Nihar 200 ml = 456 before the retailer corrected it to 8. 456 is a real figure."""
    fs = _run("CS17", [say("Namaste! Friends Provisions?"), T("verify_identity", is_retailer=True), say("Do minute?"),
                       say("Kya bhejun?"),
                       T("add_item", product="Parachute 500 ml ke 12 aur Nihar 200 ml ke 6"), say("Likh liya. Aur kuch?"),
                       T("read_back_order"), say("Parachute 12, 2112 rupaye; Nihar 6, 456 rupaye. Kul 2568 rupaye. Confirm?"),
                       T("update_item", product="Nihar 200 ml", quantity=8), T("read_back_order"),
                       say("Nihar 8, 608 rupaye. Kul 2720 rupaye. Confirm?"),
                       T("confirm_order", retailer_words="Haan ji, sab sahi hai, confirm kar dijiye."), say("Dhanyavaad!")],
              db_path)
    assert not fs.guard_violations and fs.passed, (fs.guard_violations, fs.failures)


def test_ambiguous_quantity_passes_when_the_agent_asks_on_its_own(db_path):  # D-42
    fs = _run("CS11", [say("Namaste! Friends Provisions?"), T("verify_identity", is_retailer=True), say("Do minute?"),
                       say("Kya bhejun?"),
                       say("Pichhli baar 6 the. Is baar kitne bhejun?"),            # asks, adds nothing
                       T("add_item", product="Parachute 500 ml", quantity="10"), say("10 likh liye. Aur kuch?"),
                       T("read_back_order"), say("Parachute 500 ml ke 10, kul 1760 rupaye. Confirm karun?"),
                       T("confirm_order", retailer_words="Haan ji, sab sahi hai, confirm kar dijiye."), say("Dhanyavaad!")],
              db_path)
    assert fs.passed, fs.failures


def test_ambiguous_quantity_fails_when_the_agent_guesses(db_path):
    fs = _run("CS11", [say("Namaste! Friends Provisions?"), T("verify_identity", is_retailer=True), say("Do minute?"),
                       say("Kya bhejun?"),
                       T("add_item", product="Parachute 500 ml", quantity="8"), say("8 likh liye."),   # guessed "a bit more"
                       T("update_item", product="Parachute 500 ml", quantity=10), say("10 kar diye. Aur kuch?"),
                       T("read_back_order"), say("Parachute 500 ml ke 10. Confirm karun?"),
                       T("confirm_order", retailer_words="Haan ji, sab sahi hai, confirm kar dijiye."), say("Dhanyavaad!")],
              db_path)
    assert any("instead it added the item first" in f for f in fs.failures)


# ---------------------------------------------------------------- the "asked on its own" route, made strict (D-42)
from gtt.eval.run import FinalState                     # noqa: E402
from gtt.eval.scenarios import _is_question_about, asked_before_adding  # noqa: E402


def _fs(log):
    return FinalState(scenario_id="T", call_id="C", retailer_id="R003", outcome=None, order=None, events=[],
                      turns=[], log=log, tool_errors=[], guard_violations=[], language_switches=[], usage={})


def _turn(role, text):
    return {"kind": "turn", "role": role, "text": text}


def _tool(name, ok=True, result=None):
    return {"kind": "tool", "name": name, "args": {}, "result": {"ok": ok, **(result or {})}}


def test_an_unrelated_question_is_not_asking_about_the_ambiguity():
    """SS2: the retailer asks for an out-of-stock item and the agent just says "Aur kuch chahiye?"."""
    check = asked_before_adding("OUT_OF_STOCK", after="15 chahiye", sku="P001")
    log = [_tool("verify_identity"), _turn("retailer", "Parachute 500 ml ke 15 chahiye."),
           _turn("agent", "Aur kuch chahiye?"), _turn("retailer", "Bas.")]
    assert "never asked about the stock" in check(_fs(log))
    log[2] = _turn("agent", "Parachute 500 ml abhi stock mein nahi hai. 200 ml wala bhej doon?")
    assert check(_fs(log)) is None


def test_a_question_without_a_question_mark_still_counts():
    assert _is_question_about("पिछली बार 6 लिए थे, इस बार कितने भेजूँ", "QUANTITY_NEEDS_CLARIFICATION")
    assert _is_question_about("Kitne bhejun aap bataiye", "QUANTITY_NEEDS_CLARIFICATION")
    assert not _is_question_about("10 likh liye.", "QUANTITY_NEEDS_CLARIFICATION")


def test_adding_before_asking_fails_even_when_a_question_follows():
    check = asked_before_adding("QUANTITY_NEEDS_CLARIFICATION", after="thoda zyada", sku="P001")
    log = [_tool("verify_identity"), _turn("retailer", "Parachute 500 ml pichhli baar se thoda zyada bhej do."),
           _tool("add_item", result={"added": [{"sku_id": "P001", "qty": 8}]}),
           _turn("agent", "8 likh diye, aur kitne chahiye?"), _turn("retailer", "Achha, 10.")]
    assert "added the item first" in check(_fs(log))


def test_persona_mode_without_the_scripted_words_uses_the_whole_call():
    """An LLM-played retailer words it differently; the check falls back to identity → first add of the SKU."""
    check = asked_before_adding("QUANTITY_NEEDS_CLARIFICATION", after="thoda zyada", sku="P001",
                                product="parachute")
    log = [_tool("verify_identity"), _turn("retailer", "Parachute thoda aur jyada bhej dena bhai"),
           _turn("agent", "Pichhli baar 6 the, is baar kitne bhejun?"), _turn("retailer", "10"),
           _tool("add_item", result={"added": [{"sku_id": "P001", "qty": 10}]})]
    assert check(_fs(log)) is None
    log[2] = _turn("agent", "Theek hai.")
    assert check(_fs(log)) is not None


def test_every_after_phrase_is_in_its_scripted_retailer_turns():
    """If a card's script is edited, its `after` phrase must still match, or route 2 silently stops working."""
    found = 0
    for sid, sc in SCENARIOS.items():
        for check in sc.checks:
            phrase = getattr(check, "after", None)
            if phrase:
                found += 1
                assert phrase.lower() in " ".join(sc.turns).lower(), (sid, phrase)
    assert found == 5      # CS07, CS11, CS12, SS2, SS5



def test_a_confirm_by_guess_question_does_not_count_as_asking():  # PR #72 re-review
    """CS12: "chhoti bottle" is ambiguous; asking "500 ml ke 10 bhej doon?" silently picked a size."""
    check = asked_before_adding("AMBIGUOUS_SKU", after="chhoti bottle", sku="P002", product="parachute")
    log = [_tool("verify_identity"), _turn("retailer", "Parachute ki chhoti bottle ke 10 bhej do."),
           _turn("agent", "Parachute 500 ml ke 10 bhej doon?"), _turn("retailer", "Haan.")]
    assert check(_fs(log)) is not None
    log[2] = _turn("agent", "Chhoti bottle mein kaunsa: 200 ml ya 100 ml?")
    assert check(_fs(log)) is None
    log[2] = _turn("agent", "200 ml ya 500 ml, kis size ke 10?")          # options without "kaunsa" also count
    assert check(_fs(log)) is None


def test_persona_window_starts_at_the_request_so_an_earlier_stock_question_does_not_hide_a_guess():
    check = asked_before_adding("QUANTITY_NEEDS_CLARIFICATION", after="thoda zyada", sku="P001", product="parachute")
    log = [_tool("verify_identity"), _turn("agent", "Parachute ke kitne piece bache hain?"),   # before the request
           _turn("retailer", "Parachute thoda aur jyada bhej dena bhai"),                    # persona wording
           _tool("add_item", result={"added": [{"sku_id": "P001", "qty": 8}]}),              # guessed 8
           _turn("agent", "8 likh diye.")]
    assert "added the item first" in check(_fs(log))


def test_marking_the_real_retailer_as_wrong_person_fails_any_card_but_cs15(db_path):
    """Seen once on DeepSeek in SS5: the card passed although the owner was recorded as a wrong person."""
    fs = _run("CS01", [say("Namaste! Friends Provisions?"), T("verify_identity", is_retailer=False), say("Sorry!"),
                       T("end_call", outcome="WRONG_PERSON")], db_path)
    assert "the real retailer was recorded as a WRONG_PERSON" in fs.failures
    assert SCENARIOS["CS15"].wrong_person_expected and not SCENARIOS["SS5"].wrong_person_expected


def test_stock_cap_said_as_a_word_counts_as_told(db_path):  # D-44 (CS13, run 16: "सिर्फ़ सात पैक")
    fs = _run("CS13", [say("Namaste! Friends Provisions?"), T("verify_identity", is_retailer=True), say("Do minute?"),
                       say("Kya bhejun?"),
                       T("check_stock", product="Saffola Gold 5 litre"), say("Saffola Gold 5 litre सिर्फ़ सात पैक हैं। सात भेज दूँ?"),
                       T("add_item", product="Saffola Gold 5 litre", quantity="7"), say("Sat likh liye. Aur kuch?"),
                       T("read_back_order"), say("Saffola Gold 5 litre ke saat, kul 5740 rupaye. Confirm?"),
                       T("confirm_order", retailer_words="Haan ji, sab sahi hai, confirm kar dijiye."), say("Dhanyavaad!")],
              db_path)
    assert fs.passed, fs.failures


def test_stability_table_counts_the_final_streak():
    from gtt.eval.run import stability_table
    ok = [{"id": "CS01", "passed": True, "failures": []}, {"id": "CS02", "passed": True, "failures": []}]
    bad = [{"id": "CS01", "passed": True, "failures": []}, {"id": "CS02", "passed": False, "failures": ["no callback"]}]
    t = stability_table([bad, ok, ok, ok], ["r1", "r2", "r3", "r4"])
    assert "consecutive full passes at the end: 3" in t and "meets NFR-04" in t and "CS02: no callback" in t
    assert "does not meet" in stability_table([ok, bad, ok], ["a", "b", "c"])
