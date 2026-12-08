"""Transcripts (#36): retrievable by call_id, linked to orders and events, masked and secret-free."""
import json
import shutil

import pytest
from fastapi.testclient import TestClient

from gtt import api, transcripts
from gtt.agent.llm import LLMResponse, ScriptedProvider, ToolCall
from gtt.agent.orchestrator import Agent
from gtt.agent.session import CallSession
from gtt.transcripts import TranscriptNotFound, redact


def T(name, **args):
    return LLMResponse(tool_calls=[ToolCall(name=name, args=args, id=name)])


@pytest.fixture()
def call(db_path, tmp_path):
    p = tmp_path / "t.db"
    shutil.copy(db_path, p)
    s = CallSession("R003", db_path=p, log_dir=tmp_path / "logs", export_dir=tmp_path / "orders")
    llm = ScriptedProvider([
        LLMResponse(text="Namaste! Kya aap Friends Provisions se hain?"),
        T("verify_identity", is_retailer=True), LLMResponse(text="Kya chahiye?"),
        T("add_item", product="Parachute 500 ml", quantity="8"), LLMResponse(text="8 add kar diye."),
        T("read_back_order"), LLMResponse(text="Parachute 500 ml ke 8. Confirm?"),
        T("confirm_order", retailer_words="Haan, confirm"), T("end_call", outcome="ORDER_PLACED"),
        LLMResponse(text="Dhanyavaad!")])
    a = Agent(s, llm)
    a.start()
    a.respond("Haan main hi hoon. Mera number 9876543210 hai.")
    a.respond("Parachute 500 ml ke 8")
    a.respond("Bas")
    a.respond("Haan, confirm")
    return s, tmp_path / "logs"


def test_transcript_by_call_id_links_order_and_events(call):
    s, logs = call
    entries = transcripts.load(s.call_id, logs)
    assert all(e["call_id"] == s.call_id for e in entries)
    assert s.order and s.order.call_id == s.call_id
    md = transcripts.render_markdown(entries)
    assert "**RETAILER**" in md and "**AGENT**" in md and "`add_item(" in md
    assert f"order {s.order.order_id} placed" in md
    listed = transcripts.list_calls(logs)
    assert listed[0]["call_id"] == s.call_id and listed[0]["order_id"] == s.order.order_id


def test_logs_mask_contact_and_redact_phone(call):
    s, logs = call
    raw = (logs / f"{s.call_id}.jsonl").read_text(encoding="utf-8")
    assert "TEST-0003" not in raw and "TEST-**03" in raw
    assert "9876543210" not in raw and "[REDACTED_PHONE]" in raw


def test_redact_patterns():
    assert "AIza" not in redact('key="AIzaSyA1234567890abcdefghijklmnopqrstuv"')
    assert redact("api-subscription-key: sk_live_abcdefgh12345678") .count("[REDACTED") >= 1
    assert redact("call +91 98765 43210 now") == "call [REDACTED_PHONE] now"
    # IDs and ordinary numbers survive
    for keep in ("EVT-AB9876543210", "ORD-20261120-0001", "CALL-20261208200713-54A379", "qty 9876", "₹2,880"):
        assert redact(keep) == keep


def test_invalid_or_missing_call_id(tmp_path):
    for bad in ("../../.env", "CALL-1", "call-20261208200713-54a379"):
        with pytest.raises(TranscriptNotFound):
            transcripts.load(bad, tmp_path)
    with pytest.raises(TranscriptNotFound):
        transcripts.load("CALL-20261208200713-000000", tmp_path)


def test_api_transcript(call, monkeypatch):
    s, logs = call
    monkeypatch.setattr(transcripts, "LOG_DIR", logs)
    c = TestClient(api.app)
    r = c.get(f"/calls/{s.call_id}/transcript")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    assert c.get(f"/calls/{s.call_id}/transcript?format=json").json()[0]["kind"] == "call_start"
    assert c.get("/calls/CALL-20261208200713-000000/transcript").status_code == 404


def test_recordings_dir_is_gitignored():
    from pathlib import Path
    gi = (Path(transcripts.__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8").split()
    assert "/recordings/" in gi and "/logs/" in gi
    # anchored to the repo root: an unanchored "orders/" once hid the gtt/orders/ package from git
    assert "orders/" not in gi and "/orders/" in gi


def test_every_source_file_is_tracked_by_git():
    """Guards against .gitignore hiding source code (it hid gtt/orders/record.py until CI caught it)."""
    import shutil
    import subprocess
    from pathlib import Path
    if not shutil.which("git"):
        pytest.skip("git not available")
    root = Path(transcripts.__file__).resolve().parents[1]
    r = subprocess.run(["git", "ls-files", "--others", "--ignored", "--exclude-standard", "gtt", "scripts", "tests",
                        "schemas", "config"], cwd=root, capture_output=True, text=True)
    if r.returncode:
        pytest.skip("not a git checkout")
    hidden = [f for f in r.stdout.splitlines() if "__pycache__" not in f and not f.endswith(".pyc")]
    assert not hidden, f"source files ignored by .gitignore: {hidden}"
