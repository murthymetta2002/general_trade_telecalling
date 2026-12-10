"""Ops console backend (#39): live calls held in memory, one WebSocket pushing snapshots.

  uvicorn gtt.api:app  ->  open http://127.0.0.1:8000/console

The console is deliberately minimal (D-08). Calls here are text-mode: the operator types the retailer's side.
The voice pipeline (#32) will create calls through the same CallManager, so the same panels show voice calls.

Endpoints (mounted by gtt.api):
  GET  /console                 the single page
  POST /calls                   dial (through the dialler gate) and start the agent; returns the call state
  POST /calls/{call_id}/say     the retailer's next words -> the agent's reply
  POST /calls/{call_id}/hangup  end the call (retailer hung up)
  GET  /voice/status            whether server speech (Sarvam) is configured; the browser falls back to its own
  POST /calls/{call_id}/voice   one recorded utterance (raw audio body) -> STT -> agent -> TTS (#32)
  POST /calls/{call_id}/speak   TTS for a line the agent already said (the opening line)
  GET  /calls, /calls/{call_id} call summaries / full state
  GET  /presets                 the six surprise-scenario presets with live readiness checks (#40)
  WS   /ws?call_id=...          pushes {calls, call, events, orders} whenever anything changes (checked every 250 ms)
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import sqlite3
import threading
import time
from datetime import date as Date
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from gtt import config, voice
from gtt.agent.llm import LLMError, LLMProvider, get_provider
from gtt.agent.orchestrator import Agent
from gtt.agent.session import CallSession
from gtt.agent.tools import cart_view, end_call
from gtt.brain.brief import build_brief
from gtt.data.load import connect
from gtt.data.repo import Repo
from gtt.dialler import Dialler, DialResult
from gtt.orders.record import EXPORT_DIR, OrderStore
from gtt.presets import PresetStatus, check_presets
from gtt.store import Store
from gtt.transcripts import LOG_DIR

PAGE = Path(__file__).parent / "static" / "console.html"
PUSH_INTERVAL_S = 0.25

router = APIRouter()
log = logging.getLogger(__name__)


class LiveCall:
    def __init__(self, session: CallSession, agent: Agent, dial: DialResult):
        self.session, self.agent, self.dial = session, agent, dial
        self.lock = threading.Lock()   # one turn at a time per call
        self._last_state: dict | None = None
        self.busy = False              # agent is thinking (shown in the UI)

    def summary(self) -> dict:
        s = self.session
        return {"call_id": s.call_id, "retailer_id": s.retailer_id, "retailer_name": s.retailer.retailer_name,
                "language": s.language, "ended": s.ended, "outcome": s.outcome, "busy": self.busy,
                "cart_status": s.cart.status, "cart_version": s.cart.version,
                "agent": getattr(self.agent.llm, "name", "?")}   # "rules" (no key, D-30) or "gemini"

    def state(self) -> dict:
        """Snapshot for the UI. The agent mutates the session while it holds `lock` for a whole turn, so this does
        not wait for it. It copies the live lists, reads the database on its own connection, and retries when a
        mutation or a writer's lock lands mid-read. If the database stays locked, the last good snapshot is served
        rather than failing the feed or GET /calls/{id} (D-35)."""
        for attempt in range(5):
            try:
                self._last_state = self._state()
                return self._last_state
            except RuntimeError:   # "dictionary/list changed size during iteration"
                if attempt == 4:
                    raise
            except sqlite3.OperationalError:   # "database is locked" while the agent commits
                if attempt == 4:
                    if self._last_state is not None:
                        return self._last_state
                    raise
                time.sleep(0.05 * (attempt + 1))
        raise AssertionError("unreachable")

    def _state(self) -> dict:
        s = self.session
        transcript = list(s.transcript)
        view = "full" if s.identity_verified else "public"
        turns = [{"role": e["role"], "text": e["text"], **({"asr_confidence": e["asr_confidence"]}
                                                           if "asr_confidence" in e else {})}
                 for e in transcript if e["kind"] == "turn"]
        tools = [{"name": e["name"], "ok": bool(e["result"].get("ok")), "error": e["result"].get("error")}
                 for e in transcript if e["kind"] == "tool"]
        # Never the call's own connection: the agent uses it in the request thread while this runs in the feed
        # thread, and interleaved queries on one SQLite connection return wrong rows or none (D-35).
        if str(s.db_path) == ":memory:":   # no file to reopen: use the call's connection, one thread at a time
            with self.lock:
                brief = build_brief(s.repo, s.retailer_id, view, s.store).model_dump(exclude_none=True)
                cart = cart_view(s.repo, s.cart)
        else:
            conn = connect(s.db_path)
            try:
                repo = Repo(conn=conn)
                brief = build_brief(repo, s.retailer_id, view, Store(conn)).model_dump(exclude_none=True)
                cart = cart_view(repo, s.cart)
            finally:
                conn.close()
        return {**self.summary(), "identity_verified": s.identity_verified, "dial": self.dial.model_dump(),
                "brief": brief, "cart": cart, "transcript": turns, "tools": tools[-30:],
                "order": s.order.model_dump(mode="json") if s.order else None, "usage": s.usage}


class CallManager:
    def __init__(self, provider_factory: Callable[[], LLMProvider] = get_provider, log_dir: Path | None = LOG_DIR,
                 export_dir: Path | None = EXPORT_DIR):
        self.provider_factory = provider_factory
        self.log_dir, self.export_dir = log_dir, export_dir
        self.calls: dict[str, LiveCall] = {}

    def start(self, contact_id: str, at: str, date: Date | None = None, override_reason: str | None = None,
              simulate: str = "answer") -> tuple[DialResult, LiveCall | None]:
        with Dialler(connect(config.DB_PATH)) as d:
            res = d.dial(contact_id, at, date, override_reason, simulate)
        if not res.connected:
            return res, None
        provider = self.provider_factory()          # raises LLMError when no key is configured
        session = CallSession(res.retailer_id, db_path=config.DB_PATH, log_dir=self.log_dir,
                              export_dir=self.export_dir)
        call = LiveCall(session, Agent(session, provider), res)
        self.calls[session.call_id] = call
        with call.lock:
            call.busy = True
            try:
                call.agent.start()
            finally:
                call.busy = False
        return res, call

    def get(self, call_id: str) -> LiveCall:
        if call_id not in self.calls:
            raise HTTPException(404, "Unknown call")
        return self.calls[call_id]


manager = CallManager()


class StartCall(BaseModel):
    contact_id: str
    at: str
    date: Date | None = None
    override_reason: str | None = None
    simulate: str = "answer"


class Say(BaseModel):
    text: str
    asr_confidence: float | None = None


@router.get("/console", response_class=HTMLResponse, include_in_schema=False)
def console_page():
    return PAGE.read_text(encoding="utf-8")


@router.post("/calls", tags=["console"], summary="Dial through the gate and start the agent")
def start_call(req: StartCall):
    try:
        res, call = manager.start(req.contact_id, req.at, req.date, req.override_reason, req.simulate)
    except LLMError as e:
        raise HTTPException(503, f"LLM not available: {e}") from None
    except ValueError:
        raise HTTPException(422, f"Invalid time {req.at!r}: use HH:MM") from None
    return {"dial": res.model_dump(), "call": call.state() if call else None}


@router.post("/calls/{call_id}/say", tags=["console"], summary="The retailer's words; returns the agent's reply")
def say(call_id: str, req: Say):
    call = manager.get(call_id)
    if call.session.ended:
        raise HTTPException(409, "Call has ended")
    with call.lock:
        call.busy = True
        try:
            reply = call.agent.respond(req.text, asr_confidence=req.asr_confidence)
        finally:
            call.busy = False
    return {"reply": reply, "call": call.state()}


class Speak(BaseModel):
    text: str


@router.get("/voice/status", tags=["voice"])
def voice_status():
    return {"server_speech": voice.available(), "browser_codes": voice.BROWSER_CODES,
            "tts_fallback": voice.TTS_FALLBACK}


@router.post("/calls/{call_id}/voice", tags=["voice"], summary="One recorded retailer utterance -> agent reply + audio")
async def voice_say(call_id: str, request: Request, asr_confidence: float | None = None):
    call = manager.get(call_id)
    if call.session.ended:
        raise HTTPException(409, "Call has ended")
    if not voice.available():
        raise HTTPException(503, "Server speech is not configured (no SARVAM_API_KEY): use the browser's speech")
    audio = await request.body()
    if not audio:
        raise HTTPException(422, "Empty audio")
    mime = request.headers.get("content-type", "audio/webm").split(";")[0]
    ext = {"audio/wav": "wav", "audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a"}.get(mime, "webm")

    def run() -> dict:
        with call.lock:
            call.busy = True
            try:
                return voice.voice_turn(call.agent, audio, f"turn.{ext}", mime, asr_confidence=asr_confidence)
            finally:
                call.busy = False
    out = await asyncio.to_thread(run)
    return {**out, "call": call.state()}


@router.post("/calls/{call_id}/speak", tags=["voice"], summary="TTS for a line the agent said (e.g. the opening)")
def speak(call_id: str, req: Speak):
    call = manager.get(call_id)
    if not voice.available():
        raise HTTPException(503, "Server speech is not configured")
    try:
        audio = voice.client().tts(req.text, call.session.language)
    except voice.SpeechError as e:
        call.session.log("tts_failure", error=str(e)[:200])
        return {"audio_b64": None, "tts_error": str(e)[:200]}
    call.session.speech["tts_chars"] += len(req.text)
    return {"audio_b64": base64.b64encode(audio).decode(), "tts_error": None}


@router.post("/calls/{call_id}/hangup", tags=["console"])
def hangup(call_id: str):
    call = manager.get(call_id)
    with call.lock:
        if not call.session.ended:
            end_call(call.session, "HUNG_UP")
    return call.state()


@router.get("/presets", response_model=list[PresetStatus], tags=["console"],
            summary="Demo presets for the six surprise scenarios, re-checked against live data")
def presets():
    conn = connect(config.DB_PATH)
    try:
        return check_presets(Repo(conn=conn), Store(conn))
    finally:
        conn.close()


@router.get("/calls", tags=["console"])
def list_calls():
    return [c.summary() for c in manager.calls.values()]


@router.get("/calls/{call_id}", tags=["console"])
def get_call(call_id: str):
    return manager.get(call_id).state()


def snapshot(call_id: str | None) -> dict:
    conn = connect(config.DB_PATH)
    try:
        events = [e.model_dump() for e in Store(conn).list_events()][-50:]
        orders = [o.model_dump(mode="json") for o in OrderStore(conn, export_dir=None).list()]
    finally:
        conn.close()
    call = manager.calls.get(call_id) if call_id else None
    return {"calls": [c.summary() for c in manager.calls.values()], "call": call.state() if call else None,
            "events": events, "orders": orders}


ACTIVE_FEEDS = 0   # open WebSocket feeds; a closed tab must not leave a loop behind (D-34)


def signature(call_id: str | None) -> tuple:
    """A cheap fingerprint of everything the page shows. The full snapshot (retailer brief, cart pricing, all
    events and orders) is only built when this changes, so an idle tab costs a few small SQL counts per tick."""
    conn = connect(config.DB_PATH)
    try:
        ev = conn.execute("SELECT COUNT(*), MAX(rowid), SUM(status = 'OPEN') FROM events").fetchone()
        try:
            od = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        except Exception:  # noqa: BLE001 - the orders table appears with the first order store
            od = 0
    finally:
        conn.close()
    calls = tuple((c.session.call_id, c.session.ended, c.busy, c.session.cart.version, c.session.cart.status,
                   len(c.session.transcript), c.session.identity_verified, c.session.language)
                  for c in list(manager.calls.values()))
    return tuple(ev), od, calls, call_id


@router.websocket("/ws")
async def ws(websocket: WebSocket, call_id: str | None = None):
    global ACTIVE_FEEDS
    await websocket.accept()
    closed = asyncio.Event()

    async def watch() -> None:   # the only reader: notices a closed tab at once, not at the next send
        try:
            while (await websocket.receive())["type"] != "websocket.disconnect":
                pass
        except Exception:  # noqa: BLE001 - any receive failure means the client is gone
            pass
        finally:
            closed.set()

    watcher = asyncio.create_task(watch())
    ACTIVE_FEEDS += 1
    last_sig, last = None, None
    try:
        while not closed.is_set():
            try:
                sig = await asyncio.to_thread(signature, call_id)
                if sig != last_sig:
                    snap = await asyncio.to_thread(snapshot, call_id)
                    body = json.dumps(snap, ensure_ascii=False, default=str)
                    digest = hashlib.md5(body.encode()).hexdigest()
                    if digest != last:
                        await websocket.send_text(body)
                        last = digest
                    last_sig = sig
            except (WebSocketDisconnect, RuntimeError):   # send on a closed socket
                break
            except Exception:  # noqa: BLE001 - a bad snapshot must not silently stop the live feed
                log.exception("console snapshot failed; retrying")
            try:
                await asyncio.wait_for(closed.wait(), PUSH_INTERVAL_S)
            except asyncio.TimeoutError:
                pass
    finally:
        ACTIVE_FEEDS -= 1
        watcher.cancel()
