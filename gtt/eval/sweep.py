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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--db", default=None)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    results = run_all(a.db)
    print(table(results))
    if a.report:
        from gtt.eval import metrics
        metrics.write_section("sweep-rules", table(results))
        print(f"report updated: {metrics.REPORT}")
    sys.exit(0 if all(r.passed for r in results) else 1)


if __name__ == "__main__":
    main()
