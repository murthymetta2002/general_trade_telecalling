"""Simulated outbound dialler (#38). Every call, text or voice, starts here.

`dial()` is the gate between "who should we call" (the planner) and "start a call session":
  1. Resolve the Synthetic_Contact_ID to a retailer. Unknown IDs are refused (FR-02).
  2. Re-check do-not-call: the dataset flag and the runtime flag set during earlier calls. This cannot be
     overridden (compliance).
  3. Check the calling window (NFR-07). Allowed windows are the retailer's Preferred_Calling_Window plus the
     window the planner assigned today (a requested callback, or the rotated retry window). Outside these,
     dialling needs an explicit override with a reason, and the override is logged.
  4. Stop after `planner.max_attempts` unanswered attempts today (unless overridden).
  5. Simulate the ring: "answer" returns CONNECTED; "no_answer" writes a NO_ANSWER event, which the planner
     turns into a retry in a different window.

Every attempt, including refusals, is written to the `dial_log` table so a supervisor can audit who was dialled,
when, and why an override was used.
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import date as Date
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from gtt import config
from gtt.brain.planner import plan_calls
from gtt.brain.rules import rules
from gtt.data.repo import NotFound, Repo
from gtt.store import Event, Store, now_iso

DIAL_LOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS dial_log (
    dial_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    business_date TEXT NOT NULL,
    at_time TEXT NOT NULL,
    contact_id TEXT NOT NULL,
    retailer_id TEXT,
    status TEXT NOT NULL,
    code TEXT NOT NULL,
    window TEXT,
    override_reason TEXT
);
"""

Status = Literal["CONNECTED", "NO_ANSWER", "REFUSED"]
Code = Literal["OK", "OVERRIDE_OUTSIDE_WINDOW", "OVERRIDE_MAX_ATTEMPTS", "NO_ANSWER", "UNKNOWN_CONTACT",
               "DO_NOT_CALL", "OUTSIDE_WINDOW", "MAX_ATTEMPTS"]


class DialResult(BaseModel):
    dial_id: str
    status: Status
    code: Code
    message: str
    contact_id: str
    retailer_id: str | None = None
    retailer_name: str | None = None
    language: str | None = None
    allowed_windows: list[str] = []
    attempt: int = 0                 # 1-based attempt number today (0 when refused before lookup)
    next_window: str | None = None   # where the planner will retry after NO_ANSWER
    override_reason: str | None = None

    @property
    def connected(self) -> bool:
        return self.status == "CONNECTED"


def in_window(at: str, window: str) -> bool:
    start, end = window.split("-")
    return start <= at < end


def _hhmm(at: str) -> str:
    """Normalise '9:05' / '09:05' / '0905' to 'HH:MM'."""
    at = at.strip().replace(".", ":")
    if ":" not in at and len(at) == 4:
        at = at[:2] + ":" + at[2:]
    t = datetime.strptime(at, "%H:%M")
    return t.strftime("%H:%M")


class Dialler:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.repo = Repo(conn=conn)
        self.store = Store(conn)
        with conn:
            conn.executescript(DIAL_LOG_SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Dialler":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------------ public
    def dial(self, contact_id: str, at: str, date: Date | None = None, override_reason: str | None = None,
             simulate: Literal["answer", "no_answer"] = "answer") -> DialResult:
        date = date or config.REFERENCE_DATE
        at = _hhmm(at)
        override_reason = (override_reason or "").strip() or None
        res = self._check(contact_id, at, date, override_reason)
        if res.status != "REFUSED" and simulate == "no_answer":
            res = self._no_answer(res, date, at)
        elif res.status == "CONNECTED":  # the retailer picked up: their requested callback has been honoured
            self.store.close_callbacks(res.retailer_id, date.isoformat())
        self._log(res, date, at)
        return res

    def log(self, limit: int = 100) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM dial_log ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ steps
    def _check(self, contact_id: str, at: str, date: Date, override_reason: str | None) -> DialResult:
        base = dict(dial_id="DIAL-" + uuid.uuid4().hex[:10].upper(), contact_id=contact_id)
        try:
            r = self.repo.get_retailer_by_contact(contact_id)
        except NotFound:
            return DialResult(**base, status="REFUSED", code="UNKNOWN_CONTACT",
                              message=f"No retailer has contact ID {contact_id!r}; not dialling.")
        prefs = self.repo.get_preferences(r.retailer_id)
        base |= dict(retailer_id=r.retailer_id, retailer_name=r.retailer_name, language=r.preferred_language)

        if prefs.do_not_call or r.retailer_id in self.store.runtime_dnc():
            return DialResult(**base, status="REFUSED", code="DO_NOT_CALL",
                              message=f"{r.retailer_id} is on the do-not-call list. This cannot be overridden.")

        windows = [prefs.preferred_calling_window]
        planned = next((p for p in plan_calls(self.repo, self.store, date) if p.retailer_id == r.retailer_id), None)
        if planned and planned.window not in windows:
            windows.append(planned.window)
        base["allowed_windows"] = windows

        attempts = self.store.no_answer_attempts(r.retailer_id, date.isoformat())
        base["attempt"] = attempts + 1
        code: Code = "OK"
        if attempts >= rules()["planner"]["max_attempts"]:
            if not override_reason:
                return DialResult(**base, status="REFUSED", code="MAX_ATTEMPTS",
                                  message=f"{attempts} unanswered attempts today; stop for today "
                                          "or dial with an override reason.")
            code = "OVERRIDE_MAX_ATTEMPTS"
        if not any(in_window(at, w) for w in windows):
            if not override_reason:
                return DialResult(**base, status="REFUSED", code="OUTSIDE_WINDOW",
                                  message=f"{at} is outside {r.retailer_name}'s calling window "
                                          f"({', '.join(windows)}). Dial inside the window, "
                                          "or give an override reason.")
            code = "OVERRIDE_OUTSIDE_WINDOW" if code == "OK" else code
        return DialResult(**base, status="CONNECTED", code=code, override_reason=override_reason if code != "OK" else None,
                          message=f"Connected to {r.retailer_name} ({r.preferred_language}).")

    def _no_answer(self, res: DialResult, date: Date, at: str) -> DialResult:
        self.store.add_event(Event(
            retailer_id=res.retailer_id, type="NO_ANSWER", priority="LOW",
            summary=f"No answer at {at} (attempt {res.attempt})",
            payload={"date": date.isoformat(), "time": at, "attempt": res.attempt, "dial_id": res.dial_id}))
        max_attempts = rules()["planner"]["max_attempts"]
        nxt = next((p for p in plan_calls(self.repo, self.store, date) if p.retailer_id == res.retailer_id), None)
        if nxt:
            msg = f"No answer. Retry {nxt.attempt} of {max_attempts} scheduled in the {nxt.window} window."
        else:
            msg = "No answer. No retry today (attempt limit reached); the planner will pick it up on a later day."
        return res.model_copy(update=dict(status="NO_ANSWER", code="NO_ANSWER", message=msg,
                                          next_window=nxt.window if nxt else None))

    def _log(self, res: DialResult, date: Date, at: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO dial_log VALUES (?,?,?,?,?,?,?,?,?,?)",
                (res.dial_id, now_iso(), date.isoformat(), at, res.contact_id, res.retailer_id, res.status,
                 res.code, ",".join(res.allowed_windows) or None, res.override_reason))
