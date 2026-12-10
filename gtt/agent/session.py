"""Per-call session state (#24). One object per call; no module-level mutable state (NFR-10)."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from gtt import config
from gtt.brain.cross_sell import CallFlags
from gtt.brain.quantity import ShelfReport
from gtt.data.load import connect
from gtt.data.repo import Repo
from gtt.orders.cart import Cart
from gtt.orders.record import OrderRecord, OrderStore
from gtt.store import Store
from gtt.transcripts import redact

from gtt.transcripts import LOG_DIR  # noqa: E402  (single definition, logs/calls)


def new_call_id() -> str:
    return "CALL-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6].upper()


def mask(contact_id: str) -> str:
    """Mask contact identifiers in logs (NFR-06): TEST-0003 -> TEST-**03."""
    return contact_id[:5] + "*" * max(0, len(contact_id) - 7) + contact_id[-2:] if len(contact_id) > 7 else "***"


@dataclass
class CallSession:
    retailer_id: str
    db_path: Path | str | None = None
    call_id: str = field(default_factory=new_call_id)
    log_dir: Path | None = LOG_DIR
    export_dir: Path | None = None

    def __post_init__(self):
        # Pin the database this call uses: other threads (the console feed) open their own connection to the
        # same file, and must not follow a later change of config.DB_PATH (D-35).
        self.db_path = str(self.db_path or config.DB_PATH)
        self.conn = connect(self.db_path)
        self.repo = Repo(conn=self.conn)
        self.store = Store(self.conn)
        self.orders = OrderStore(self.conn, export_dir=self.export_dir)
        self.retailer = self.repo.get_retailer(self.retailer_id)
        self.language: str = self.retailer.preferred_language
        self.identity_verified = False
        self.cart = Cart(retailer_id=self.retailer_id, call_id=self.call_id)
        self.flags = CallFlags()
        self.shelf: dict[str, ShelfReport] = {}
        self.clarifications: dict[str, int] = {}
        self.pending_qty: dict[str, tuple[int, int]] = {}  # sku -> (qty, retailer turn it was questioned in)
        self.read_back_turn: int | None = None  # retailer_turn when the cart was last read back
        self.retailer_turn = 0                # number of retailer turns so far
        self.asr_confidence: float | None = None  # STT confidence of the current retailer turn (None = unknown)
        self.order: OrderRecord | None = None
        self.outcome: str | None = None
        self.ended = False
        self.last_user_text = ""
        self.transcript: list[dict] = []
        self.usage = {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0}
        self.speech = {"stt_audio_s": 0.0, "tts_chars": 0}  # filled by the voice pipeline (#32); 0 in text mode
        self.log("call_start", retailer_id=self.retailer_id, contact=mask(self.retailer.synthetic_contact_id),
                 language=self.language)

    # ---------- logging (JSONL per call, NFR-15)
    def log(self, kind: str, **data) -> None:
        entry = {"t": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "call_id": self.call_id,
                 "kind": kind, **data}
        self.transcript.append(entry)
        if self.log_dir:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            with open(self.log_dir / f"{self.call_id}.jsonl", "a", encoding="utf-8") as f:
                f.write(redact(json.dumps(entry, ensure_ascii=False, default=str)) + "\n")  # NFR-06

    def say(self, role: str, text: str, **extra) -> None:
        if role == "retailer":
            self.retailer_turn += 1
        self.log("turn", role=role, text=text, language=self.language, **extra)

    def turns(self) -> list[tuple[str, str]]:
        return [(e["role"], e["text"]) for e in self.transcript if e["kind"] == "turn"]
