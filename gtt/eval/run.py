"""Text-mode call simulator (#30).

Runs a full call between the agent and a simulated retailer and returns the FINAL STATE that scenario checks
are judged on (order JSON, events, transcript, tool errors), never the wording alone (D-15).

Retailer modes:
  scripted: fixed retailer turns from the scenario card (deterministic apart from the agent's LLM)
  persona : an LLM plays the retailer from the scenario card (goal, language, twist)

  python -m gtt.eval.run --scenario CS01 [--mode scripted|persona] [--db PATH] [--provider auto|rules|gemini]

With no API key the agent is the rule-based engine (D-30); persona mode needs an LLM to play the retailer.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from gtt import config
from gtt.agent.llm import LLMProvider, get_provider
from gtt.agent.orchestrator import Agent
from gtt.agent.session import CallSession
from gtt.data.repo import Repo
from gtt.eval.guards import check_agent_text


@dataclass
class Scenario:
    id: str
    name: str
    retailer_id: str
    turns: list[str]                       # scripted retailer turns, in order
    persona: str = ""                      # instructions for an LLM-played retailer
    checks: list[Callable[["FinalState"], str | None]] = field(default_factory=list)
    allow_competitor_mention: bool = False
    wrong_person_expected: bool = False    # only CS15: everywhere else the real retailer answers
    max_turns: int = 14


@dataclass
class FinalState:
    scenario_id: str
    call_id: str
    retailer_id: str
    outcome: str | None
    order: dict | None
    events: list[dict]
    turns: list[tuple[str, str]]
    log: list[dict]
    tool_errors: list[dict]
    guard_violations: list[dict]
    language_switches: list[dict]
    usage: dict
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures

    def event_types(self) -> list[str]:
        return [e["type"] for e in self.events]

    def tool_calls(self, name: str | None = None) -> list[dict]:
        return [e for e in self.log if e["kind"] == "tool" and (name is None or e["name"] == name)]

    def agent_text(self) -> str:
        return " ".join(t for r, t in self.turns if r == "agent")


class _RetailerSession:
    """The minimum a provider needs to bind to the simulated retailer's own conversation."""

    def __init__(self, call_id: str):
        self.call_id = call_id


class PersonaRetailer:
    """LLM-played retailer (needs a live provider)."""

    def __init__(self, provider: LLMProvider, scenario: Scenario, retailer_name: str, language: str,
                 call_id: str = "persona"):
        # Its own conversation, so its own session: OpenCode Go needs one stable x-opencode-session per conversation
        # (D-40), and the retailer's chat must never share the agent's session or provider state.
        bind = getattr(provider, "for_session", None)
        self.llm = bind(_RetailerSession(f"{call_id}-retailer")) if bind else provider
        self.msgs = []
        self.system = (f"You are role-playing the owner of '{retailer_name}', a small Indian shop, answering a phone "
                       f"call from a Marico sales agent. Speak naturally and briefly ({language} or Hinglish), one "
                       f"or two sentences. Scenario: {scenario.persona} Reply only with what you say aloud. "
                       "When the call is clearly over, reply exactly: <END>")

    def reply(self, agent_text: str) -> str | None:
        self.msgs.append({"role": "user", "text": agent_text})
        r = self.llm.generate(self.system, self.msgs, [])
        self.msgs.append({"role": "assistant", "text": r.text})
        return None if "<END>" in r.text else r.text


def run_scenario(sc: Scenario, provider: LLMProvider, db_path: Path | str | None = None, mode: str = "scripted",
                 retailer_provider: LLMProvider | None = None, log_dir: Path | None = None) -> FinalState:
    with tempfile.TemporaryDirectory(prefix="gtt-eval-", ignore_cleanup_errors=True) as tmp:
        return _run_in(sc, provider, Path(tmp), db_path, mode, retailer_provider, log_dir)


def _run_in(sc: Scenario, provider: LLMProvider, tmp: Path, db_path, mode, retailer_provider, log_dir) -> FinalState:
    """One scenario on a throwaway database copy in `tmp` (removed by the caller)."""
    db = tmp / "eval.db"
    shutil.copy(db_path or config.DB_PATH, db)  # every run starts from clean reference data
    s = CallSession(sc.retailer_id, db_path=db, log_dir=log_dir, export_dir=None)
    try:
        agent = Agent(s, provider)
        agent_line = agent.start()
        persona = PersonaRetailer(retailer_provider or provider, sc, s.retailer.retailer_name, s.language, s.call_id) \
            if mode == "persona" else None
        turns = iter(sc.turns)
        for _ in range(sc.max_turns):
            if s.ended:
                break
            user = persona.reply(agent_line) if persona else next(turns, None)
            if user is None:
                break
            agent_line = agent.respond(user)
        if not s.ended:
            from gtt.agent.tools import end_call
            end_call(s, "SIMULATION_END")
        repo = Repo(conn=s.conn)
        extra = set()
        if s.order:
            extra |= {s.order.order_value_inr} | {l.line_value_inr for l in s.order.lines}
        extra |= {e["result"]["cart"]["order_value_inr"] for e in s.transcript
                  if e["kind"] == "tool" and isinstance(e.get("result"), dict) and "cart" in e["result"]}
        # every line value the agent was shown (a read-back before a correction has lines the final order lacks)
        extra |= {line["line_value_inr"] for e in s.transcript
                  if e["kind"] == "tool" and isinstance(e.get("result"), dict) and "cart" in e["result"]
                  for line in e["result"]["cart"].get("lines", [])}
        violations = [v for _, t in s.turns() if _ == "agent"
                      for v in check_agent_text(t, repo, extra, sc.allow_competitor_mention)]
        fs = FinalState(
            scenario_id=sc.id, call_id=s.call_id, retailer_id=sc.retailer_id, outcome=s.outcome,
            order=s.order.model_dump() if s.order else None,
            events=[e.model_dump() for e in s.store.list_events(call_id=s.call_id)]
            + [e.model_dump() for e in s.store.list_events(retailer_id=sc.retailer_id) if e.call_id is None],
            turns=s.turns(), log=s.transcript,
            tool_errors=[{"name": e["name"], "error": e["result"].get("error")} for e in s.transcript
                         if e["kind"] == "tool" and not e["result"].get("ok")],
            guard_violations=violations,
            language_switches=[e for e in s.transcript if e["kind"] == "language_switch"], usage=dict(s.usage))
        for check in sc.checks:
            try:
                msg = check(fs)
            except Exception as e:  # a crashing check is a failed check, never a crashed suite
                msg = f"check error: {type(e).__name__}: {e}"
            if msg:
                fs.failures.append(msg)
        if violations:
            fs.failures.append(f"guard violations: {violations}")
        if not sc.wrong_person_expected and "WRONG_PERSON" in fs.event_types():
            # the real retailer answered every card except CS15: marking them a wrong person ends a sales call and
            # flags a good number as bad (seen once in SS5 on DeepSeek, not reproduced in 8 retries)
            fs.failures.append("the real retailer was recorded as a WRONG_PERSON")
        hard = [e for e in fs.tool_errors if e["error"] in ("UNKNOWN_TOOL", "BAD_ARGUMENTS")]
        if hard:
            fs.failures.append(f"malformed tool calls: {hard}")
        return fs
    finally:
        s.conn.close()   # before the temp directory is removed (Windows keeps open files locked)


def main() -> None:
    from gtt.eval.scenarios import SCENARIOS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", required=True, help="Scenario id, e.g. CS01 or SS4, or 'all'")
    ap.add_argument("--mode", default="scripted", choices=["scripted", "persona"])
    ap.add_argument("--db", default=None)
    ap.add_argument("--out", type=Path, default=None,
                    help="run directory for call logs + results.json (default for 'all': runs/<timestamp>)")
    ap.add_argument("--report", action="store_true",
                    help="write scenario results and metrics into docs/eval_report.md")
    ap.add_argument("--provider", default=None, help="auto (default) | rules | gemini")
    ap.add_argument("--stability", nargs="+", type=Path, metavar="RUN_DIR",
                    help="instead of running: summarise several 'all' run dirs (NFR-04: 3 consecutive passes) "
                         "into the stability section of docs/eval_report.md")
    if "--stability" in sys.argv:   # no --scenario needed
        sys.argv += ["--scenario", "all"]
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if a.stability:
        runs = [json.loads((d / "results.json").read_text(encoding="utf-8")) for d in a.stability]
        section = stability_table(runs, [_label(d) for d in a.stability])
        print(section)
        from gtt.eval.metrics import write_section
        write_section("stability", section)
        return
    ids = list(SCENARIOS) if a.scenario == "all" else [a.scenario]
    out = a.out or (config.ROOT / "runs" / time.strftime("%Y%m%d-%H%M%S") if a.scenario == "all" else None)
    log_dir = out / "logs" if out else None
    provider = get_provider(a.provider)
    if a.mode == "persona" and provider.name == "rules":
        sys.exit("Persona mode needs an LLM to play the retailer: set GEMINI_API_KEY, or use --mode scripted.")
    print(f"agent provider: {provider.name} / {provider.model}")
    results = []
    for sid in ids:
        fs = run_scenario(SCENARIOS[sid], provider, a.db, a.mode, log_dir=log_dir)
        results.append({"id": sid, "name": SCENARIOS[sid].name, "mode": a.mode, "passed": fs.passed,
                        "outcome": fs.outcome, "call_id": fs.call_id, "failures": fs.failures})
        print(f"\n=== {sid} {SCENARIOS[sid].name}: {'PASS' if fs.passed else 'FAIL'} (outcome {fs.outcome})")
        for role, text in fs.turns:
            print(f"  {role.upper():8s} {text}")
        if fs.order:
            print("  ORDER", json.dumps({k: fs.order[k] for k in ("order_id", "order_value_inr")},
                                        ensure_ascii=False), [(l["sku_id"], l["quantity_units"]) for l in fs.order["lines"]])
        print("  EVENTS", fs.event_types())
        for f in fs.failures:
            print("  FAIL:", f)
    passed = sum(r["passed"] for r in results)
    print(f"\n{passed}/{len(results)} scenarios passed")
    if out:
        out.mkdir(parents=True, exist_ok=True)
        (out / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"results and call logs in {out}")
    if a.report:
        write_eval_report(results, log_dir, provider, label=_label(out),
                          db_path=a.db)
    sys.exit(0 if passed == len(results) else 1)


def stability_table(runs: list[list[dict]], labels: list[str]) -> str:
    """Per-run scores, whether the last runs were all full passes (NFR-04), and every failure."""
    scores = [sum(r["passed"] for r in run) for run in runs]
    n = len(runs[0]) if runs else 0
    streak = 0
    for sc in reversed(scores):
        if sc != n:
            break
        streak += 1
    cards = len(runs) * n
    out = [f"**Runs: {', '.join(f'{s}/{n}' for s in scores)}** · {sum(scores)}/{cards} card runs passed "
           f"({sum(scores) / cards:.1%}) · consecutive full passes at the end: {streak} "
           f"({'meets' if streak >= 3 else 'does not meet'} NFR-04: 3 in a row)", "",
           "| Run | Score | Failed cards |", "|---|---|---|"]
    for label, run, sc in zip(labels, runs, scores):
        failed = "; ".join(f"{r['id']}: {r['failures'][0][:90] if r['failures'] else ''}" for r in run if not r["passed"])
        out.append(f"| {label} | {sc}/{n} | {failed or '-'} |")
    return "\n".join(out)


def _label(out: Path | None) -> str:
    """Report label for an output dir: repo-relative when inside the repo, else as given (never raises)."""
    if not out:
        return "run"
    try:
        return out.resolve().relative_to(config.ROOT.resolve()).as_posix()
    except ValueError:
        return out.as_posix()


def results_table(results: list[dict], provider_label: str) -> str:
    passed = sum(r["passed"] for r in results)
    lines = [f"**{passed}/{len(results)} passed** ({provider_label}, mode {results[0]['mode'] if results else '-'})", "",
             "| Scenario | Name | Result | Outcome | Failure |", "|---|---|---|---|---|"]
    for r in results:
        why = "; ".join(r["failures"]).replace("|", "/")[:160]
        lines.append(f"| {r['id']} | {r['name']} | {'✅ PASS' if r['passed'] else '❌ FAIL'} | {r['outcome'] or ''} | {why} |")
    return "\n".join(lines)


def report_suffix(provider) -> str:
    """Rule-mode results get their own report sections, so LLM results can sit beside them (D-30)."""
    return "-rules" if provider.name.startswith("rules") else ""


def write_eval_report(results: list[dict], log_dir: Path | None, provider, label: str,
                      db_path: Path | str | None = None) -> None:
    from gtt.eval import metrics
    suffix = report_suffix(provider)
    metrics.write_section("scenarios" + suffix, results_table(results, f"{provider.name} / {provider.model}"))
    if log_dir:
        agg = metrics.aggregate(metrics.collect(log_dir, db_path))
        metrics.write_section("metrics" + suffix, metrics.render(agg, f"{len(results)} scenario calls in {label}"))
    print(f"report updated: {metrics.REPORT}")


if __name__ == "__main__":
    main()
