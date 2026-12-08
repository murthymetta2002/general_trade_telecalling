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
