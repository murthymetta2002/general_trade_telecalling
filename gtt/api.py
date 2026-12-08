"""HTTP API (FastAPI). Run: uvicorn gtt.api:app --reload

Endpoints are added per story: events (#23), orders (#22), console (#39).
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
