"""Multilingual sweep (#41, #60): one full ordering call per dataset language, with no API key.

For each of the 10 languages in Retailer_Master, a retailer who speaks it gets a scripted call in that language:
yes to identity and time, an order for one in-stock item they are due to reorder (product names and digits,
as Indic STT returns them), "that's all", and an explicit yes. The call passes when the order is placed and every
agent turn is in the retailer's language (the rule engine's templates for it).

  python -m gtt.eval.sweep [--report]      # --report writes the table into docs/eval_report.md
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from gtt import config
from gtt.agent.orchestrator import Agent
from gtt.agent.rules import RuleBasedProvider
from gtt.agent.rules.nlg import T
from gtt.agent.session import CallSession
from gtt.brain.recommend import recommend
from gtt.data.repo import Repo
from gtt.eval.guards import check_agent_text

# How a retailer says yes / that's all in each language (romanised, as STT output is normalised for the demo).
PHRASES = {
    "Hindi": ("Haan ji, main hi hoon", "Haan boliye", "Bas itna hi", "Haan ji, confirm kar dijiye"),
    "English": ("Yes, speaking", "Yes, go ahead", "That's all", "Yes, please confirm"),
    "Tamil": ("Aam, naan dhaan", "Sari, sollunga", "Podhum", "Aam, sari"),
    "Telugu": ("Avunu, nene", "Sare, cheppandi", "Chalu", "Avunu, sare"),
    "Kannada": ("Houdu, naane", "Sari, heli", "Saaku", "Houdu, sari"),
    "Malayalam": ("Athe, njan thanne", "Sheri, parayoo", "Mathi", "Athe, sheri"),
    "Marathi": ("Ho, mi ch", "Ho, sanga", "Bas itkach", "Ho, chalel"),
    "Gujarati": ("Ha, hu j chhu", "Ha, kaho", "Bas", "Ha, barabar"),
    "Bengali": ("Hyan, ami", "Hyan, bolun", "Ar kichu na", "Hyan, thik ache"),
    "Odia": ("Han, mu", "Han, kuhantu", "Bas", "Han, thik achhi"),
    "Assamese": ("Hoy, moi", "Hoy, kok", "Bas", "Hoy, thik ase"),
}


@dataclass
class SweepResult:
    language: str
    retailer_id: str
    passed: bool
    order_id: str | None
    agent_turns: int
    off_language_turns: list[str]
    avg_words: float
    problems: list[str]


def _vocab(lang: str) -> set[str]:
    words = lambda d: {w for v in d.values() for w in re.findall(r"[a-zA-Z]{4,}", v.lower())}
    return words(T[lang]) - (words(T["English"]) if lang != "English" else set())


def run_language(lang: str, retailer_id: str, db_path: Path | str | None = None) -> SweepResult:
    """One call on a throwaway copy of the database; the copy and its connection are always cleaned up."""
    with tempfile.TemporaryDirectory(prefix="gtt-sweep-", ignore_cleanup_errors=True) as tmp:
        db = Path(tmp) / "sweep.db"
        shutil.copy(db_path or config.DB_PATH, db)
        s = CallSession(retailer_id, db_path=db, log_dir=None, export_dir=None)
        try:
            return _call(s, lang, retailer_id)
        finally:
            s.conn.close()   # before the directory is removed (Windows keeps open files locked)


def _call(s: CallSession, lang: str, retailer_id: str) -> SweepResult:
    s.language = lang
    repo = Repo(conn=s.conn)
    rec = next(i for i in recommend(repo, retailer_id).items if i.available_units >= 2)
    ident, time_ok, done, yes = PHRASES[lang]
    agent = Agent(s, RuleBasedProvider())
    agent.start()
    for line in (ident, time_ok, f"{rec.display_name} 2", done, yes):
        if s.ended:
            break
        agent.respond(line)
    problems, vocab = [], _vocab(lang)
    agent_turns = [t for r, t in s.turns() if r == "agent"]
    off = [t for t in agent_turns if lang != "English" and not (set(re.findall(r"[a-zA-Z]{4,}", t.lower())) & vocab)]
    if not s.order:
        problems.append(f"no order placed (outcome {s.outcome})")
    if off:
        problems.append(f"{len(off)} agent turn(s) not in {lang}")
    for t in agent_turns:
        problems += [f"guard: {v}" for v in check_agent_text(t, repo, {s.order.order_value_inr} if s.order else set())]
    words = [len(t.split()) for t in agent_turns]
    return SweepResult(lang, retailer_id, not problems, s.order.order_id if s.order else None, len(agent_turns), off,
                       round(sum(words) / max(1, len(words)), 1), problems)


def run_all(db_path: Path | str | None = None) -> list[SweepResult]:
    repo = Repo(db_path or config.DB_PATH)
    by_lang: dict[str, str] = {}
    try:
        for r in repo.list_retailers():
            if not repo.get_preferences(r.retailer_id).do_not_call:
                by_lang.setdefault(r.preferred_language, r.retailer_id)
    finally:
        repo.conn.close()
    if not by_lang:
        raise ValueError("No callable retailer in the dataset: nothing to sweep")
    # English is no retailer's preferred language: test it on a Hindi retailer (code-switching), else any retailer
    by_lang.setdefault("English", by_lang.get("Hindi") or next(iter(by_lang.values())))
    return [run_language(lang, rid, db_path) for lang, rid in by_lang.items()]


def table(results: list[SweepResult]) -> str:
    ok = sum(r.passed for r in results)
    out = [f"**{ok}/{len(results)} languages passed** (rule-based agent, no API key)", "",
           "| Language | Retailer | Result | Order | Agent turns | Avg words/turn | Problems |", "|---|---|---|---|---|---|---|"]
    out += [f"| {r.language} | {r.retailer_id} | {'✅ PASS' if r.passed else '❌ FAIL'} | {r.order_id or '-'} | "
            f"{r.agent_turns} | {r.avg_words} | {'; '.join(r.problems) or '-'} |" for r in results]
    return "\n".join(out)


# ---------------------------------------------------------------- the LLM agent (#27, #41)
# The script each language is written in. The LLM agent is checked on the SCRIPT of its opening, read-back and
# closing: a model that answers a Tamil retailer in Devanagari or English fails. Hindi and Marathi share Devanagari,
# and Bengali and Assamese share the Bengali script, so those pairs are not told apart by this check.
NATIVE_SCRIPT = {"Hindi": "DEVANAGARI", "Marathi": "DEVANAGARI", "Bengali": "BENGALI", "Assamese": "BENGALI",
                 "Odia": "ORIYA", "Tamil": "TAMIL", "Telugu": "TELUGU", "Kannada": "KANNADA",
                 "Malayalam": "MALAYALAM", "Gujarati": "GUJARATI", "English": "LATIN"}


# Languages that share a script with a sister language, told apart by letters or words only one of them uses:
# (must contain one of, must contain none of). Assamese writes ৰ/ৱ where Bengali writes র; Marathi says आहे/मी/नाही
# where Hindi says है/मैं.
LANGUAGE_MARKERS = {
    "Assamese": (["ৰ", "ৱ"], ["র"]),
    "Bengali": (["র"], ["ৰ", "ৱ"]),
    "Marathi": (["आहे", "मी ", "नाही", "आहात", "करू", "झाली"], []),
    "Hindi": (["है", "हैं", "मैं", "क्या", "करें"], ["आहे", "नाही"]),
}


def stray_scripts(text: str, native: str) -> set[str]:
    """Scripts other than the native one and Latin (brand names) that appear in the text, e.g. GREEK, CYRILLIC."""
    import unicodedata
    out = set()
    for ch in text:
        if ch.isalpha():
            if unicodedata.category(ch) == "Lm":   # modifier letters, e.g. the ʼ Assamese writes in "মাৰিকʼৰ"
                continue
            script = unicodedata.name(ch, "UNKNOWN").split(" ")[0]
            if script not in (native, "LATIN"):
                out.add(script)
    return out


def script_of(text: str) -> str | None:
    """The script most of the letters are in (brand names in Latin script inside an Indic sentence don't count
    against it as long as the Indic letters are the majority)."""
    import unicodedata
    counts: dict[str, int] = {}
    for ch in text:
        if ch.isalpha():
            name = unicodedata.name(ch, "")
            script = next((s for s in set(NATIVE_SCRIPT.values()) if name.startswith(s)), None)
            if script:
                counts[script] = counts.get(script, 0) + 1
    if not counts:
        return None
    indic = {k: v for k, v in counts.items() if k != "LATIN"}
    if not indic:
        return "LATIN"
    script, n = max(indic.items(), key=lambda kv: kv[1])
    # Indic vowel signs are not counted as letters, so an Indic sentence with a Latin brand name ("Parachute 500 ml")
    # can have fewer counted letters than the brand: a quarter of the letters is enough to carry the sentence.
    return script if n >= 0.25 * sum(counts.values()) else "LATIN"


@dataclass
class LLMSweepResult:
    language: str
    retailer_id: str
    passed: bool
    order_id: str | None
    scripts: dict[str, str | None]   # opening / read_back / closing -> script found
    problems: list[str]
    turns: list[tuple[str, str]]


def run_llm_language(lang: str, retailer_id: str, provider, db_path: Path | str | None = None) -> LLMSweepResult:
    """CS01 in persona mode for one retailer of this language (#41): the LLM plays both sides."""
    from gtt.eval.run import Scenario, run_scenario
    sc = Scenario(
        id=f"SWEEP-{lang}", name=f"{lang} order", retailer_id=retailer_id, turns=[],
        persona=(f"You are the shop owner and you speak {lang}, written in its own script. Confirm who you are. "
                 "One product you usually buy is running low: order 6 pieces of it (bottles or packets, never boxes). "
                 "If asked which pack size, pick one. Politely decline any extra suggestion. "
                 f"When the order is read back to you, confirm it clearly in {lang}."),
        checks=[lambda fs: None if fs.order else "no order placed"], max_turns=14)
    fs = run_scenario(sc, provider, db_path, mode="persona")
    log = fs.log
    agent = [e["text"] for e in log if e["kind"] == "turn" and e["role"] == "agent"]
    rb = next((i for i, e in enumerate(log) if e["kind"] == "tool" and e["name"] == "read_back_order"), None)
    read_back = next((e["text"] for e in log[rb:] if e["kind"] == "turn" and e["role"] == "agent"), None) \
        if rb is not None else None
    parts = {"opening": agent[0] if agent else None, "read_back": read_back, "closing": agent[-1] if agent else None}
    scripts = {k: script_of(v) if v else None for k, v in parts.items()}
    problems = list(fs.failures)
    want = NATIVE_SCRIPT[lang]
    for k, sc_ in scripts.items():
        if parts[k] is None:
            problems.append(f"no {k.replace('_', '-')}")
        elif sc_ != want:
            problems.append(f"{k.replace('_', '-')} in {sc_ or 'no script'}, expected {want}")
    all_text = " ".join(agent)
    stray = sorted(stray_scripts(all_text, want))
    if stray:   # e.g. a Greek fragment inside Assamese: text-to-speech would mispronounce it
        problems.append(f"stray {'/'.join(stray)} letters in the agent's text")
    if lang in LANGUAGE_MARKERS:
        has, lacks = LANGUAGE_MARKERS[lang]
        if not any(m in all_text for m in has) or any(m in all_text for m in lacks):
            problems.append(f"reads like the sister language, not {lang} (markers {has} / {lacks})")
    return LLMSweepResult(lang, retailer_id, not problems, fs.order["order_id"] if fs.order else None, scripts,
                          problems, fs.turns)


def run_all_llm(provider, db_path: Path | str | None = None) -> list[LLMSweepResult]:
    repo = Repo(db_path or config.DB_PATH)
    by_lang: dict[str, str] = {}
    try:
        for r in repo.list_retailers():
            if not repo.get_preferences(r.retailer_id).do_not_call:
                by_lang.setdefault(r.preferred_language, r.retailer_id)
    finally:
        repo.conn.close()
    return [run_llm_language(lang, rid, provider, db_path) for lang, rid in by_lang.items()]


def llm_table(results: list[LLMSweepResult], label: str) -> str:
    ok = sum(r.passed for r in results)
    mark = lambda s, lang: "-" if s is None else (f"{s.title()} ✓" if s == NATIVE_SCRIPT[lang] else f"{s.title()} ✗")
    out = [f"**{ok}/{len(results)} languages passed** ({label}; persona mode: the LLM plays the retailer)", "",
           "| Language | Retailer | Result | Order | Opening | Read-back | Closing | Problems |",
           "|---|---|---|---|---|---|---|---|"]
    out += [f"| {r.language} | {r.retailer_id} | {'✅ PASS' if r.passed else '❌ FAIL'} | {r.order_id or '-'} | "
            f"{mark(r.scripts['opening'], r.language)} | {mark(r.scripts['read_back'], r.language)} | "
            f"{mark(r.scripts['closing'], r.language)} | {'; '.join(r.problems) or '-'} |" for r in results]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--db", default=None)
    ap.add_argument("--provider", default="rules", help="rules (default, no key) | opencode (the LLM agent, #41)")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if a.provider != "rules":
        from gtt.agent.llm import get_provider
        p = get_provider(a.provider)
        results = run_all_llm(p, a.db)
        text = llm_table(results, f"{p.name} / {p.model}")
        print(text)
        for r in results:
            if not r.passed:
                print(f"\n--- {r.language}:", *[f"  {who[:5]:5s} {t[:150]}" for who, t in r.turns], sep="\n")
        if a.report:
            from gtt.eval import metrics
            metrics.write_section("sweep-llm", text)
            print(f"report updated: {metrics.REPORT}")
        sys.exit(0 if all(r.passed for r in results) else 1)
    results = run_all(a.db)
    print(table(results))
    if a.report:
        from gtt.eval import metrics
        metrics.write_section("sweep-rules", table(results))
        print(f"report updated: {metrics.REPORT}")
    sys.exit(0 if all(r.passed for r in results) else 1)


if __name__ == "__main__":
    main()
