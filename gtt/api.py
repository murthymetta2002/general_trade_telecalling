"""HTTP API (FastAPI). Run: uvicorn gtt.api:app --reload

Endpoints are added per story: events (#23), orders (#22), plan and dial (#38), console (#39).
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Query

from gtt import config
from gtt.data.load import connect
from gtt.store import EVENT_TYPES, Event, Store

app = FastAPI(title="General Trade Telecalling API",
              description="Orders and call outcome events from the AI telecalling agent (synthetic data).")


def get_store() -> Store:
    return Store(connect(config.DB_PATH))


@app.get("/events", response_model=list[Event], tags=["events"])
def list_events(type: str | None = Query(None, description=f"One of {', '.join(EVENT_TYPES)}"),
                retailer_id: str | None = None, call_id: str | None = None, status: str | None = None):
    if type is not None and type not in EVENT_TYPES:
        raise HTTPException(400, f"Unknown event type {type!r}")
    return get_store().list_events(type=type, retailer_id=retailer_id, call_id=call_id, status=status)


# ---------------------------------------------------------------- orders (#22)
from fastapi import Response  # noqa: E402

from gtt.orders.record import OrderRecord, OrderStore  # noqa: E402


def get_order_store() -> OrderStore:
    return OrderStore(connect(config.DB_PATH))


@app.post("/orders", response_model=OrderRecord, status_code=201, tags=["orders"],
          summary="Submit a confirmed order (idempotent on call_id)")
def post_order(order: OrderRecord, response: Response):
    from gtt.orders.cart import CartError
    try:
        rec, created = get_order_store().save(order)
    except CartError as e:
        raise HTTPException(422, e.message) from None
    except Exception as e:  # jsonschema.ValidationError
        raise HTTPException(422, f"Order does not match schema: {getattr(e, 'message', e)}") from None
    if not created:
        response.status_code = 200
    return rec


@app.get("/orders", response_model=list[OrderRecord], tags=["orders"])
def list_orders(retailer_id: str | None = None):
    return get_order_store().list(retailer_id)


@app.get("/orders/{order_id}", response_model=OrderRecord, tags=["orders"])
def get_order(order_id: str):
    rec = get_order_store().get(order_id)
    if rec is None:
        raise HTTPException(404, "Order not found")
    return rec


# ---------------------------------------------------------------- plan and dial (#38)
from datetime import date as Date  # noqa: E402
from typing import Literal  # noqa: E402

from pydantic import BaseModel  # noqa: E402

from gtt.brain.planner import PlannedCall, plan_calls  # noqa: E402
from gtt.data.repo import Repo  # noqa: E402
from gtt.dialler import Dialler, DialResult, _hhmm  # noqa: E402


class DialRequest(BaseModel):
    contact_id: str
    at: str                                   # simulated clock time, HH:MM
    date: Date | None = None                  # business date; default 2026-11-20
    override_reason: str | None = None        # required outside the calling window; logged
    simulate: Literal["answer", "no_answer"] = "answer"


@app.get("/plan", response_model=list[PlannedCall], tags=["dialler"], summary="Today's prioritised call list")
def get_plan(date: Date | None = None):
    conn = connect(config.DB_PATH)
    try:
        return plan_calls(Repo(conn=conn), Store(conn), date)
    finally:
        conn.close()


@app.post("/dial", response_model=DialResult, tags=["dialler"],
          summary="Dial a contact: DNC, calling-window and attempt checks, simulated ring")
def post_dial(req: DialRequest):
    """Always 200: refusals come back with status REFUSED and a code (UNKNOWN_CONTACT, DO_NOT_CALL,
    OUTSIDE_WINDOW, MAX_ATTEMPTS) so the console can show the message."""
    try:
        _hhmm(req.at)                      # validate first, so only a bad time maps to 422
    except ValueError:
        raise HTTPException(422, f"Invalid time {req.at!r}: use HH:MM") from None
    with Dialler(connect(config.DB_PATH)) as d:
        return d.dial(req.contact_id, req.at, req.date, req.override_reason, req.simulate)


@app.get("/dial/log", tags=["dialler"], summary="Audit log of dial attempts, newest first")
def dial_log(limit: int = 100):
    with Dialler(connect(config.DB_PATH)) as d:
        return d.log(limit)


# ---------------------------------------------------------------- ops console (#39)
from gtt.console import router as console_router  # noqa: E402

app.include_router(console_router)


# ---------------------------------------------------------------- transcripts (#36)
from fastapi.responses import PlainTextResponse  # noqa: E402

from gtt import transcripts  # noqa: E402


@app.get("/calls/{call_id}/transcript", tags=["transcripts"],
         summary="Timestamped transcript of a call (markdown, or JSON entries with ?format=json)")
def get_transcript(call_id: str, format: str = Query("md", pattern="^(md|json)$")):
    try:
        entries = transcripts.load(call_id)
    except transcripts.TranscriptNotFound as e:
        raise HTTPException(404, str(e)) from None
    if format == "json":
        return entries
    return PlainTextResponse(transcripts.render_markdown(entries), media_type="text/markdown; charset=utf-8")


# ---------------------------------------------------------------- hosting (D-33)
from fastapi.responses import RedirectResponse  # noqa: E402


@app.get("/", include_in_schema=False)
def root():
    """A hosted URL opens the ops console."""
    return RedirectResponse("/console")


@app.get("/health", tags=["hosting"], summary="Liveness check for the host; reports which agent mode is active")
def health():
    from gtt.agent.llm import resolve_provider_name
    from gtt.data.repo import Repo
    repo = Repo(config.DB_PATH)
    try:
        retailers = len(repo.list_retailers())
    finally:
        repo.conn.close()
    return {"status": "ok", "agent": resolve_provider_name(), "retailers": retailers,
            "business_date": config.REFERENCE_DATE.isoformat()}
