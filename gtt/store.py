"""Runtime store: call outcome events (#23), and later orders (#22).

Runtime tables live in the same SQLite file as the reference data but are never dropped by the loader.
Event types (one per non-order outcome):
  CALLBACK, COMPLAINT, ESCALATION, DO_NOT_CALL, NOT_INTERESTED, MARKET_INSIGHT, WRONG_PERSON, NO_ANSWER,
  DISCOUNT_REQUEST, INFO_REQUEST, ORDER_FLAG, TECH_FAILURE
A DO_NOT_CALL event also sets a runtime DNC flag that the planner and dialler honour.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

EventType = Literal[
    "CALLBACK", "COMPLAINT", "ESCALATION", "DO_NOT_CALL", "NOT_INTERESTED", "MARKET_INSIGHT",
    "WRONG_PERSON", "NO_ANSWER", "DISCOUNT_REQUEST", "INFO_REQUEST", "ORDER_FLAG", "TECH_FAILURE",
]
EVENT_TYPES: tuple[str, ...] = EventType.__args__  # type: ignore[attr-defined]

RUNTIME_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    call_id TEXT,
    retailer_id TEXT NOT NULL,
    type TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'LOW',
    status TEXT NOT NULL DEFAULT 'OPEN',
    summary TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(type);
CREATE INDEX IF NOT EXISTS idx_events_retailer ON events(retailer_id);
CREATE TABLE IF NOT EXISTS retailer_runtime_flags (
    retailer_id TEXT PRIMARY KEY,
    do_not_call INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Event(BaseModel):
    event_id: str = Field(default_factory=lambda: "EVT-" + uuid.uuid4().hex[:12].upper())
    created_at: str = Field(default_factory=now_iso)
    call_id: str | None = None
    retailer_id: str
    type: EventType
    priority: Literal["HIGH", "MEDIUM", "LOW"] = "LOW"
    status: Literal["OPEN", "DONE", "CANCELLED"] = "OPEN"
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class Callback(BaseModel):
    retailer_id: str
    date: str            # ISO business date of the callback
    time: str | None     # "17:00"; None = any time in the preferred window
    reason: str
    event_id: str


class Store:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        with conn:
            conn.executescript(RUNTIME_SCHEMA)

    # ---------- events
    def add_event(self, event: Event) -> Event:
        with self.conn:
            self.conn.execute(
                "INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)",
                (event.event_id, event.created_at, event.call_id, event.retailer_id, event.type,
                 event.priority, event.status, event.summary, json.dumps(event.payload, ensure_ascii=False)))
            if event.type == "DO_NOT_CALL":
                self.conn.execute(
                    "INSERT INTO retailer_runtime_flags VALUES (?,1,?) ON CONFLICT(retailer_id) "
                    "DO UPDATE SET do_not_call=1, updated_at=excluded.updated_at", (event.retailer_id, now_iso()))
                self.conn.execute("UPDATE events SET status='CANCELLED' WHERE retailer_id=? AND type='CALLBACK' "
                                  "AND status='OPEN'", (event.retailer_id,))  # never call a DNC retailer back
        return event

    def list_events(self, type: str | None = None, retailer_id: str | None = None,
                    call_id: str | None = None, status: str | None = None) -> list[Event]:
        sql, args = "SELECT * FROM events WHERE 1=1", []
        for col, val in (("type", type), ("retailer_id", retailer_id), ("call_id", call_id), ("status", status)):
            if val is not None:
                sql += f" AND {col} = ?"
                args.append(val)
        rows = self.conn.execute(sql + " ORDER BY created_at, event_id", args).fetchall()
        return [Event(**{**dict(r), "payload": json.loads(r["payload"])}) for r in rows]

    def set_status(self, event_id: str, status: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE events SET status=? WHERE event_id=?", (status, event_id))

    def close_callbacks(self, retailer_id: str, up_to_date: str) -> int:
        """Mark the retailer's open callbacks due on or before `up_to_date` as DONE (the call connected)."""
        due = [c.event_id for c in self.pending_callbacks() if c.retailer_id == retailer_id and c.date <= up_to_date]
        for event_id in due:
            self.set_status(event_id, "DONE")
        return len(due)

    # ---------- derived views used by the planner / dialler
    def runtime_dnc(self) -> set[str]:
        return {r[0] for r in self.conn.execute("SELECT retailer_id FROM retailer_runtime_flags WHERE do_not_call=1")}

    def pending_callbacks(self) -> list[Callback]:
        return [Callback(retailer_id=e.retailer_id, date=e.payload.get("date", ""), time=e.payload.get("time"),
                         reason=e.summary, event_id=e.event_id)
                for e in self.list_events(type="CALLBACK", status="OPEN")]

    def no_answer_attempts(self, retailer_id: str, date: str) -> int:
        return sum(1 for e in self.list_events(type="NO_ANSWER", retailer_id=retailer_id)
                   if e.payload.get("date") == date)
