"""Structured order record for a distributor OMS (#22).

Only a CONFIRMED cart becomes an order record. Every record validates against schemas/order.schema.json,
carries the audit trail (read-back version, confirmation utterance, cart change history) and is stored
idempotently by call_id: posting the same call twice never creates a duplicate order.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jsonschema
from pydantic import BaseModel

from gtt import config
from gtt.brain.escalation import evaluate
from gtt.data.repo import Repo
from gtt.orders.cart import Cart, CartError
from gtt.orders.pricing import PRICING_BASIS, price_order

SCHEMA_PATH = config.ROOT / "schemas" / "order.schema.json"
EXPORT_DIR = config.ROOT / "orders"
IST = timezone(timedelta(hours=5, minutes=30))

ORDERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    call_id TEXT NOT NULL UNIQUE,
    retailer_id TEXT NOT NULL,
    distributor_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    order_value_inr REAL NOT NULL,
    confirmation_status TEXT NOT NULL,
    record TEXT NOT NULL
);
"""


class OrderLine(BaseModel):
    sku_id: str
    product_name: str
    pack_size: str
    selling_unit: str
    quantity_units: int
    unit_price_inr: float
    line_value_inr: float
    stock_at_capture: int


class OrderRecord(BaseModel):
    order_id: str
    call_id: str
    retailer_id: str
    retailer_name: str
    distributor_id: str
    created_at: str
    business_date: str
    language: str
    lines: list[OrderLine]
    order_value_inr: float
    pricing_basis: str = PRICING_BASIS
    confirmation_status: str
    confirmation_evidence: str
    read_back_version: int
    source: str = "ai_telecall"
    flags: list[str] = []
    audit: dict = {}


def schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def validate_record(record: dict) -> None:
    jsonschema.validate(record, schema())


def build_record(repo: Repo, cart: Cart, order_id: str, language: str) -> OrderRecord:
    if cart.status != "CONFIRMED":
        raise CartError("NOT_CONFIRMED", "Only a confirmed order can be sent to the distributor.")
    r = repo.get_retailer(cart.retailer_id)
    priced = price_order(repo, cart.lines)
    lines = [OrderLine(**pl.model_dump(exclude={"mrp_inr"}),
                       stock_at_capture=repo.get_stock(cart.retailer_id, pl.sku_id).available_units)
             for pl in priced.lines]
    flags = []
    typical = repo.get_preferences(cart.retailer_id).typical_order_value_inr
    if evaluate("ORDER_VALUE_HIGH", value=priced.order_value_inr, typical=typical):
        flags.append("HIGH_VALUE_REVIEW")
    rec = OrderRecord(
        order_id=order_id, call_id=cart.call_id, retailer_id=r.retailer_id, retailer_name=r.retailer_name,
        distributor_id=r.distributor_id, created_at=datetime.now(IST).isoformat(timespec="seconds"),
        business_date=config.REFERENCE_DATE.isoformat(), language=language, lines=lines,
        order_value_inr=priced.order_value_inr, confirmation_status=cart.status,
        confirmation_evidence=cart.confirmation_evidence or "", read_back_version=cart.read_back_version or 0,
        flags=flags, audit={"cart_version": cart.version,
                            "changes": [c.model_dump() for c in cart.history]})
    validate_record(rec.model_dump())
    return rec


class OrderStore:
    def __init__(self, conn, export_dir: Path | None = EXPORT_DIR):
        self.conn, self.export_dir = conn, export_dir
        with conn:
            conn.executescript(ORDERS_SCHEMA)

    def next_order_id(self) -> str:
        n = self.conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] + 1
        return f"ORD-{config.REFERENCE_DATE:%Y%m%d}-{n:04d}"

    def get_by_call(self, call_id: str) -> OrderRecord | None:
        row = self.conn.execute("SELECT record FROM orders WHERE call_id=?", (call_id,)).fetchone()
        return OrderRecord(**json.loads(row[0])) if row else None

    def save(self, rec: OrderRecord) -> tuple[OrderRecord, bool]:
        """Idempotent on call_id. Returns (record, created)."""
        existing = self.get_by_call(rec.call_id)
        if existing:
            return existing, False
        validate_record(rec.model_dump())
        if rec.confirmation_status != "CONFIRMED":
            raise CartError("NOT_CONFIRMED", "Only confirmed orders go to the OMS feed.")
        with self.conn:
            self.conn.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?)",
                              (rec.order_id, rec.call_id, rec.retailer_id, rec.distributor_id, rec.created_at,
                               rec.order_value_inr, rec.confirmation_status, rec.model_dump_json()))
        if self.export_dir:
            self.export_dir.mkdir(parents=True, exist_ok=True)
            (self.export_dir / f"{rec.order_id}.json").write_text(rec.model_dump_json(indent=2), encoding="utf-8")
        return rec, True

    def place(self, repo: Repo, cart: Cart, language: str) -> tuple[OrderRecord, bool]:
        existing = self.get_by_call(cart.call_id)
        if existing:
            return existing, False
        # Concurrent calls can compute the same next id; the UNIQUE key makes that safe, so retry.
        for _ in range(20):
            try:
                return self.save(build_record(repo, cart, self.next_order_id(), language))
            except sqlite3.IntegrityError:
                existing = self.get_by_call(cart.call_id)
                if existing:
                    return existing, False
        raise RuntimeError("Could not allocate an order id")

    def list(self, retailer_id: str | None = None) -> list[OrderRecord]:
        sql, args = "SELECT record FROM orders", []
        if retailer_id:
            sql, args = sql + " WHERE retailer_id=?", [retailer_id]
        return [OrderRecord(**json.loads(r[0])) for r in self.conn.execute(sql + " ORDER BY order_id", args)]

    def get(self, order_id: str) -> OrderRecord | None:
        row = self.conn.execute("SELECT record FROM orders WHERE order_id=?", (order_id,)).fetchone()
        return OrderRecord(**json.loads(row[0])) if row else None
