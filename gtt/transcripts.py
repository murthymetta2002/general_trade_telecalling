"""Call transcripts (#36): every call's JSONL log, retrievable by call_id and rendered for people.

  python -m gtt.transcripts --list                  # recent calls
  python -m gtt.transcripts CALL-20261120...-ABC123  # timestamped transcript (markdown)
  GET /calls/{call_id}/transcript[?format=json]     # same over the API

Logs live in logs/calls/<call_id>.jsonl (git-ignored). Each line is one entry: turn (speaker, language, text,
asr_confidence), tool (name, args, result), event, cart, identity, language_switch, read_back, order_placed,
call_end, latency... Orders and events carry the same call_id, so a transcript links to both.

Privacy (NFR-06): contact IDs are masked when logged (session.mask), and every line passes through `redact()`
before it is written, so API keys, bearer tokens and phone numbers never reach a log file.
Recordings (voice, #32) go to recordings/<call_id>.wav, which is git-ignored.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from gtt import config

LOG_DIR = config.ROOT / "logs" / "calls"
RECORDINGS_DIR = config.ROOT / "recordings"
CALL_ID_RE = re.compile(r"^CALL-\d{14}-[0-9A-F]{6}$")

SECRET_PATTERNS = [
    (re.compile(r"AIza[0-9A-Za-z_\-]{30,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bsk[-_][0-9A-Za-z_\-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"(?i)\b(bearer|api[-_ ]?key|api-subscription-key|authorization)([\"']?\s*[:=]\s*[\"']?)[^\s\"',}]{8,}"),
     r"\1\2[REDACTED]"),
    # Indian mobile numbers (98765 43210, +91-9876543210); word boundaries keep hex IDs like EVT-...9876543210 intact
    (re.compile(r"(?<![\w-])(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\w)"), "[REDACTED_PHONE]"),
]


def redact(text: str) -> str:
    for pat, repl in SECRET_PATTERNS:
        text = pat.sub(repl, text)
    return text


class TranscriptNotFound(LookupError):
    pass


def _path(call_id: str, log_dir: Path | None = None) -> Path:
    if not CALL_ID_RE.match(call_id):             # also blocks path traversal (../, slashes)
        raise TranscriptNotFound(f"Invalid call id {call_id!r}")
    p = (log_dir or LOG_DIR) / f"{call_id}.jsonl"
    if not p.exists():
        raise TranscriptNotFound(f"No transcript for {call_id}")
    return p


def load(call_id: str, log_dir: Path | None = None) -> list[dict]:
    with open(_path(call_id, log_dir), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def list_calls(log_dir: Path | None = None, limit: int = 20) -> list[dict]:
    out = []
    files = sorted((log_dir or LOG_DIR).glob("CALL-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in files[:limit]:
        entries = load(p.stem, log_dir)
        start = next((e for e in entries if e["kind"] == "call_start"), {})
        end = next((e for e in reversed(entries) if e["kind"] == "call_end"), {})
        out.append({"call_id": p.stem, "started": entries[0]["t"] if entries else None,
                    "retailer_id": start.get("retailer_id"), "language": start.get("language"),
                    "turns": sum(e["kind"] == "turn" for e in entries), "outcome": end.get("outcome"),
                    "order_id": end.get("order_id")})
    return out


def _short(v, n: int = 80) -> str:
    s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
    return s if len(s) <= n else s[: n - 1] + "…"


def render_markdown(entries: list[dict]) -> str:
    if not entries:
        return "(empty transcript)"
    start = next((e for e in entries if e["kind"] == "call_start"), {})
    cfg = next((e for e in entries if e["kind"] == "agent_config"), {})
    end = next((e for e in reversed(entries) if e["kind"] == "call_end"), {})
    lines = [f"# Call {entries[0]['call_id']}", "",
             f"- Retailer: {start.get('retailer_id')} (contact {start.get('contact')}), language {start.get('language')}",
             f"- Agent: {cfg.get('provider')} / {cfg.get('model')}, prompt {cfg.get('prompt_version')}",
             f"- Started: {entries[0]['t']}",
             f"- Outcome: {end.get('outcome') or '(in progress)'}" + (f", order {end['order_id']}" if end.get("order_id") else ""),
             "", "| Time (UTC) | Who | Language | What |", "|---|---|---|---|"]
    for e in entries:
        t, k = e["t"][11:19], e["kind"]
        if k == "turn":
            who = "**AGENT**" if e["role"] == "agent" else "**RETAILER**"
            conf = f" _(ASR {e['asr_confidence']})_" if "asr_confidence" in e else ""
            lines.append(f"| {t} | {who} | {e.get('language', '')} | {e['text'].replace('|', '/')}{conf} |")
        elif k == "tool":
            res = e["result"]
            mark = "ok" if res.get("ok") else f"**{res.get('error')}**"
            lines.append(f"| {t} | tool | | `{e['name']}({_short(e['args'], 60)})` → {mark} |")
        elif k == "event":
            lines.append(f"| {t} | event | | {e['type']}: {e['summary']} ({e.get('event_id')}) |")
        elif k == "language_switch":
            lines.append(f"| {t} | system | | language {e['frm']} → {e['to']} |")
        elif k == "read_back":
            lines.append(f"| {t} | system | | read-back of cart v{e['version']}, ₹{e['order_value_inr']} |")
        elif k == "order_placed":
            lines.append(f"| {t} | system | | **order {e['order_id']} placed**, ₹{e['order_value_inr']} |")
        elif k in ("llm_failure", "tool_exception"):
            lines.append(f"| {t} | system | | {k}: {_short(e.get('error', ''))} |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("call_id", nargs="?")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if a.list or not a.call_id:
        for c in list_calls():
            print(f"{c['call_id']}  {c['retailer_id']}  {c['language']:9s} turns={c['turns']:2d}  "
                  f"{c['outcome'] or '-':16s} {c['order_id'] or ''}")
        return
    try:
        entries = load(a.call_id)
    except TranscriptNotFound as e:
        sys.exit(str(e))
    print(json.dumps(entries, ensure_ascii=False, indent=2) if a.json else render_markdown(entries))


if __name__ == "__main__":
    main()
