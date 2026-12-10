"""Quality and business metrics from simulated calls (#42).

  python -m gtt.eval.metrics                       # all calls in logs/calls, orders from gtt.db
  python -m gtt.eval.metrics --logs DIR --db PATH  # a specific run (e.g. an eval run's temp dirs)
  python -m gtt.eval.metrics --no-write            # print only

Writes the section between <!-- metrics:start --> and <!-- metrics:end --> in docs/eval_report.md.

Everything is computed from the per-call JSONL logs (gtt/transcripts.py) plus the orders table, so the same code
measures scripted runs, persona runs, console calls and, later, voice calls.

Measured vs estimated:
- Measured: outcome, order value and lines, cross-sell offered/accepted, turns, tool calls and errors,
  escalations, LLM latency per turn, LLM tokens.
- Estimated in text mode (no audio): call duration = words spoken / speech rate + LLM latency;
  STT seconds = estimated duration; TTS characters = characters the agent said. Voice calls log the real
  values (session.speech) and those are used instead.
Cost per call uses the price assumptions in scripts/cost_model.py, so docs/scale.md and this report agree.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import statistics
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from gtt import config
from gtt.data.load import connect
from gtt.data.repo import Repo
from gtt.orders.record import OrderStore
from gtt.store import Store
from gtt.transcripts import LOG_DIR, load

REPORT = config.ROOT / "docs" / "eval_report.md"
START, END = "<!-- metrics:start -->", "<!-- metrics:end -->"
WORDS_PER_S = 2.5           # conversational speech, both sides
TURN_GAP_S = 0.6            # pause between turns
# Failures = our bug or the model misusing a tool. Every other error code is a guardrail doing its job
# (clarify, stock cap, read-back required, ...) and is reported separately as a refusal.
FAILURE_CODES = {"INTERNAL_ERROR", "BAD_ARGUMENTS", "UNKNOWN_TOOL", "UNKNOWN_SIGNAL", "UNKNOWN_LANGUAGE"}


def _cost_model():
    spec = importlib.util.spec_from_file_location("cost_model", config.ROOT / "scripts" / "cost_model.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.A


@dataclass
class CallMetrics:
    call_id: str
    retailer_id: str
    outcome: str | None
    ended: bool
    order_id: str | None = None
    order_value_inr: int = 0
    typical_order_value_inr: int = 0
    lines: int = 0
    cross_sell_offered: str | None = None
    cross_sell_accepted: bool = False
    retailer_turns: int = 0
    agent_turns: int = 0
    words: int = 0
    agent_chars: int = 0
    llm_latency_ms: list[int] = field(default_factory=list)
    voice_latency_ms: list[int] = field(default_factory=list)   # end of speech -> reply audio ready (#34)
    tech_failures: int = 0                                     # LLM / STT / TTS failures (#51)
    tool_calls: int = 0
    tool_refusals: int = 0
    tool_failures: int = 0
    escalated: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    llm_calls: int = 0
    stt_audio_s: float = 0.0
    tts_chars: int = 0

    @property
    def duration_s(self) -> float:
        if self.stt_audio_s:                       # voice: real audio length
            return self.stt_audio_s
        return self.words / WORDS_PER_S + (self.retailer_turns + self.agent_turns) * TURN_GAP_S \
            + sum(self.llm_latency_ms) / 1000


def call_metrics(entries: list[dict], repo: Repo, orders: OrderStore, store: Store) -> CallMetrics:
    start = next(e for e in entries if e["kind"] == "call_start")
    end = next((e for e in reversed(entries) if e["kind"] == "call_end"), None)
    m = CallMetrics(call_id=start["call_id"], retailer_id=start["retailer_id"],
                    outcome=end.get("outcome") if end else None, ended=end is not None,
                    typical_order_value_inr=repo.get_preferences(start["retailer_id"]).typical_order_value_inr)
    for e in entries:
        k = e["kind"]
        if k == "turn":
            m.words += len(e["text"].split())
            if e["role"] == "agent":
                m.agent_turns += 1
                m.agent_chars += len(e["text"])
            else:
                m.retailer_turns += 1
        elif k == "tool":
            m.tool_calls += 1
            err = e["result"].get("error")
            if err in FAILURE_CODES:
                m.tool_failures += 1
            elif err:
                m.tool_refusals += 1
        elif k == "tool_exception":
            m.tool_failures += 1
        elif k == "latency" and e.get("stage") == "llm_turn_total_ms":
            m.llm_latency_ms.append(e["ms"])
        elif k == "voice_latency":
            m.voice_latency_ms.append(e["total_ms"])
        elif k in ("llm_failure", "stt_failure", "tts_failure"):
            m.tech_failures += 1
        elif k == "cross_sell_offered":
            m.cross_sell_offered = e["sku_id"]
    final = next((e for e in reversed(entries) if e["kind"] == "usage"), None)   # includes the goodbye turn
    usage = final or (end or {}).get("usage") or {}
    m.input_tokens, m.output_tokens, m.llm_calls = (usage.get("input_tokens", 0), usage.get("output_tokens", 0),
                                                     usage.get("llm_calls", 0))
    m.stt_audio_s, m.tts_chars = usage.get("stt_audio_s", 0.0), usage.get("tts_chars", 0) or m.agent_chars
    # the log is the source of truth (eval runs use throwaway DBs); fall back to the DB for older logs
    placed = next((e for e in reversed(entries) if e["kind"] == "order_placed"), None)
    if placed and "lines" in placed:
        skus = [l["sku_id"] for l in placed["lines"]]
        m.order_id, m.order_value_inr, m.lines = placed["order_id"], placed["order_value_inr"], len(skus)
    elif (rec := orders.get_by_call(m.call_id)) is not None:
        skus = [l.sku_id for l in rec.lines]
        m.order_id, m.order_value_inr, m.lines = rec.order_id, rec.order_value_inr, len(skus)
    else:
        skus = []
    m.cross_sell_accepted = bool(m.cross_sell_offered) and m.cross_sell_offered in skus
    types = {e["type"] for e in entries if e["kind"] == "event"} or {ev.type for ev in store.list_events(call_id=m.call_id)}
    m.escalated = bool(types & {"ESCALATION", "COMPLAINT"})
    return m


def collect(log_dir: Path | None = None, db_path: Path | str | None = None) -> list[CallMetrics]:
    conn = connect(db_path)
    repo, orders, store = Repo(conn=conn), OrderStore(conn, export_dir=None), Store(conn)
    out = []
    for p in sorted((log_dir or LOG_DIR).glob("CALL-*.jsonl")):
        entries = load(p.stem, log_dir)
        if any(e["kind"] == "call_start" for e in entries):
            out.append(call_metrics(entries, repo, orders, store))
    return out


def _pct(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    i = min(len(xs) - 1, max(0, round(q * (len(xs) - 1))))
    return xs[i]


def cost_per_call(m: CallMetrics, a: dict) -> dict[str, float]:
    minutes = m.duration_s / 60
    return {
        "LLM": (m.input_tokens / 1e6 * a["usd_per_m_input"] + m.output_tokens / 1e6 * a["usd_per_m_output"]) * a["usd_inr"],
        "Speech-to-text": a["stt_inr_per_hour"] / 3600 * (m.stt_audio_s or m.duration_s),
        "Text-to-speech": m.tts_chars / 10_000 * a["tts_inr_per_10k_chars"],
        "Telephony": a["telephony_inr_per_min"] * minutes,
    }


def aggregate(calls: list[CallMetrics]) -> dict:
    a = _cost_model()
    n = len(calls)
    if n == 0:
        return {"calls": 0}
    orders = [c for c in calls if c.order_id]
    offered = [c for c in calls if c.cross_sell_offered]
    lat = [x for c in calls for x in c.llm_latency_ms]
    vlat = [x for c in calls for x in c.voice_latency_ms]
    durations_order = [c.duration_s for c in orders]
    costs = [cost_per_call(c, a) for c in calls]
    total_cost = sum(sum(x.values()) for x in costs)
    tool_calls = sum(c.tool_calls for c in calls)
    return {
        "calls": n,
        "ended_cleanly": sum(c.ended for c in calls),
        "order_conversion": len(orders) / n,
        "avg_order_value_inr": statistics.mean(c.order_value_inr for c in orders) if orders else 0,
        "aov_vs_typical": statistics.mean(c.order_value_inr / c.typical_order_value_inr for c in orders) if orders else 0,
        "lines_per_order": statistics.mean(c.lines for c in orders) if orders else 0,
        "cross_sell_offer_rate": len(offered) / n,
        "cross_sell_acceptance": (sum(c.cross_sell_accepted for c in offered) / len(offered)) if offered else 0,
        "turns_per_call": statistics.mean(c.retailer_turns + c.agent_turns for c in calls),
        "median_duration_order_s": statistics.median(durations_order) if durations_order else 0,
        "p90_duration_order_s": _pct(durations_order, 0.9),
        "latency_p50_ms": _pct(lat, 0.5),
        "latency_p95_ms": _pct(lat, 0.95),
        "tool_calls": tool_calls,
        "tool_failure_rate": sum(c.tool_failures for c in calls) / tool_calls if tool_calls else 0,
        "guardrail_refusal_rate": sum(c.tool_refusals for c in calls) / tool_calls if tool_calls else 0,
        "escalation_rate": sum(c.escalated for c in calls) / n,
        "tokens_per_call": statistics.mean(c.input_tokens + c.output_tokens for c in calls),
        "cost_per_call_inr": total_cost / n,
        "cost_per_order_inr": total_cost / len(orders) if orders else 0,
        "cost_breakdown_inr": {k: sum(x[k] for x in costs) / n for k in costs[0]},
        "voice_calls": sum(1 for c in calls if c.stt_audio_s),
        "voice_latency_p50_ms": _pct(vlat, 0.5),
        "voice_latency_p95_ms": _pct(vlat, 0.95),
        "voice_turns": len(vlat),
        "tech_failures": sum(c.tech_failures for c in calls),
        "stt_audio_s_per_call": statistics.mean(c.stt_audio_s or c.duration_s for c in calls),
        "tts_chars_per_call": statistics.mean(c.tts_chars for c in calls),
    }


def render(agg: dict, label: str) -> str:
    if not agg.get("calls"):
        return (f"_No calls found for {label}. Run calls (`python -m gtt.eval.run`, the console, or "
                f"`pytest -m live`) and re-run `python -m gtt.eval.metrics`._")
    f = lambda x: f"{x:.0%}"
    dur_ok = agg["median_duration_order_s"] <= 180
    rows = [
        ("Calls analysed", f"{agg['calls']} ({agg['ended_cleanly']} ended cleanly; {agg['voice_calls']} voice)", "measured"),
        ("Order conversion", f(agg["order_conversion"]), "measured"),
        ("Average order value", f"₹{agg['avg_order_value_inr']:,.0f} ({agg['aov_vs_typical']:.2f}× typical)"
         if agg["order_conversion"] else "n/a (no orders)", "measured"),
        ("Lines per order", f"{agg['lines_per_order']:.1f}" if agg["order_conversion"] else "n/a", "measured"),
        ("Cross-sell offered / accepted", f"{f(agg['cross_sell_offer_rate'])} / {f(agg['cross_sell_acceptance'])}", "measured"),
        ("Turns per call", f"{agg['turns_per_call']:.1f}", "measured"),
        ("Median duration, order calls (NFR-12 ≤ 3 min)",
         (f"{agg['median_duration_order_s'] / 60:.1f} min {'✅' if dur_ok else '❌'} "
          f"(p90 {agg['p90_duration_order_s'] / 60:.1f} min)") if agg["order_conversion"] else "n/a (no orders)",
         "estimated in text mode" if agg["voice_calls"] < agg["calls"] else "measured"),
        ("LLM latency per turn p50 / p95", f"{agg['latency_p50_ms']:,.0f} / {agg['latency_p95_ms']:,.0f} ms", "measured"),
        ("Voice turn latency p50 / p95 (STT + agent + TTS)",
         f"{agg['voice_latency_p50_ms']:,.0f} / {agg['voice_latency_p95_ms']:,.0f} ms over {agg['voice_turns']} turns"
         if agg["voice_turns"] else "n/a (no voice calls in this run; see docs/latency.md)", "measured"),
        ("STT audio / TTS characters per call", f"{agg['stt_audio_s_per_call']:.0f} s / {agg['tts_chars_per_call']:,.0f} chars",
         "measured" if agg["voice_calls"] == agg["calls"] else "estimated in text mode"),
        ("Technical failures (LLM / STT / TTS)", f"{agg['tech_failures']}", "measured"),
        ("Tool failures (bugs)", f"{f(agg['tool_failure_rate'])} of {agg['tool_calls']} tool calls", "measured"),
        ("Guardrail refusals (clarify, stock, read-back)", f(agg["guardrail_refusal_rate"]), "measured"),
        ("Escalation rate", f(agg["escalation_rate"]), "measured"),
        ("LLM tokens per call", f"{agg['tokens_per_call']:,.0f}", "measured"),
        ("Cost per call / per order",
         f"₹{agg['cost_per_call_inr']:.2f} / ₹{agg['cost_per_order_inr']:.2f} "
         f"(" + ", ".join(f"{k} ₹{v:.2f}" for k, v in agg["cost_breakdown_inr"].items()) + ")",
         "list prices from scripts/cost_model.py"),
    ]
    out = [f"Source: {label}", "", "| Metric | Value | Basis |", "|---|---|---|"]
    out += [f"| {a} | {b} | {c} |" for a, b, c in rows]
    return "\n".join(out)


def write_section(name: str, section: str, path: Path | None = None) -> None:
    """Replace the text between <!-- name:start --> and <!-- name:end --> (appended if missing)."""
    path = path or REPORT   # resolved at call time, so tests can redirect REPORT
    start, end = f"<!-- {name}:start -->", f"<!-- {name}:end -->"
    body = f"{start}\n{section}\n{end}"
    text = path.read_text(encoding="utf-8") if path.exists() else "# Evaluation Report\n"
    if start in text and end in text:
        text = text[: text.index(start)] + body + text[text.index(end) + len(end):]
    else:
        text += f"\n\n## {name.capitalize()}\n\n{body}\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def write_report(section: str, path: Path | None = None) -> None:
    write_section("metrics", section, path)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--logs", type=Path, default=None)
    ap.add_argument("--db", default=None)
    ap.add_argument("--label", default=None)
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    calls = collect(a.logs, a.db)
    agg = aggregate(calls)
    if a.json:
        print(json.dumps({"aggregate": agg, "calls": [asdict(c) for c in calls]}, indent=2, ensure_ascii=False))
        return
    section = render(agg, a.label or f"{len(calls)} calls in {a.logs or 'logs/calls'}")
    print(section)
    if not a.no_write:
        write_report(section)
        print(f"\nwritten to {REPORT.relative_to(config.ROOT)}")


if __name__ == "__main__":
    main()
