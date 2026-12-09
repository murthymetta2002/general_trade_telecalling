"""Typed read access to the reference data.

Stock is always looked up through the retailer: `get_stock(retailer_id, sku_id)` resolves the
distributor from Retailer_Master. Callers cannot pass a distributor ID, so the agent can never
check stock at the wrong distributor (brief, Part C data-use rule).
"""
from __future__ import annotations

import sqlite3
from functools import cached_property
from pathlib import Path

from pydantic import BaseModel

from gtt.data.load import connect


class NotFound(LookupError):
    """Raised for unknown IDs. `speakable` is safe to read out to a retailer."""

    def __init__(self, kind: str, key: str):
        super().__init__(f"{kind} {key!r} not found")
        self.kind, self.key = kind, key
        self.speakable = f"I could not find that {kind.lower()}."


class Retailer(BaseModel):
    retailer_id: str
    retailer_name: str
    city: str
    state: str
    preferred_language: str
    outlet_type: str
    retailer_segment: str
    distributor_id: str
    synthetic_contact_id: str
    estimated_monthly_sales_inr: int


class Preferences(BaseModel):
    retailer_id: str
    preferred_calling_window: str
    preferred_language: str
    preferred_brands: list[str]
    purchase_frequency_days: int
    typical_order_value_inr: int
    cross_sell_opportunity: str
    do_not_call: bool


class Product(BaseModel):
    sku_id: str
    brand: str
    product_name: str
    pack_size: str
    category: str
    mrp_inr: float
    billing_price_inr: float
    selling_unit: str
    moq_units: int

    @property
    def display_name(self) -> str:
        return f"{self.product_name} {self.pack_size}"


class HistoryItem(BaseModel):
    transaction_id: str
    retailer_id: str
    sku_id: str
    order_date: str
    last_qty: int
    previous_qty: int
    avg_monthly_qty: int
    days_since_last_order: int


class Stock(BaseModel):
    distributor_id: str
    sku_id: str
    available_units: int
    status: str  # Available | Low stock | Out of stock
    last_updated: str

    @property
    def in_stock(self) -> bool:
        return self.available_units > 0


class Repo:
    """One instance per call/session is fine; reads are cheap and the data is small."""

    def __init__(self, db_path: Path | str | None = None, conn: sqlite3.Connection | None = None):
        self.conn = conn or connect(db_path)

    # ---------- retailers
    def get_retailer(self, retailer_id: str) -> Retailer:
        row = self.conn.execute("SELECT * FROM retailers WHERE retailer_id = ?", (retailer_id,)).fetchone()
        if row is None:
            raise NotFound("Retailer", retailer_id)
        return Retailer(**dict(row))

    def get_retailer_by_contact(self, contact_id: str) -> Retailer:
        row = self.conn.execute("SELECT * FROM retailers WHERE synthetic_contact_id = ?", (contact_id,)).fetchone()
        if row is None:
            raise NotFound("Contact", contact_id)
        return Retailer(**dict(row))

    def list_retailers(self) -> list[Retailer]:
        return [Retailer(**dict(r)) for r in self.conn.execute("SELECT * FROM retailers ORDER BY retailer_id")]

    def get_preferences(self, retailer_id: str) -> Preferences:
        row = self.conn.execute("SELECT * FROM retailer_preferences WHERE retailer_id = ?", (retailer_id,)).fetchone()
        if row is None:
            raise NotFound("Retailer", retailer_id)
        d = dict(row)
        return Preferences(
            retailer_id=d["retailer_id"], preferred_calling_window=d["preferred_calling_window"],
            preferred_language=d["preferred_language"],
            preferred_brands=[b.strip() for b in d["preferred_brands"].split(",") if b.strip()],
            purchase_frequency_days=d["purchase_frequency_days"],
            typical_order_value_inr=d["typical_order_value_inr"],
            cross_sell_opportunity=d["cross_sell_opportunity"],
            do_not_call=d["do_not_call_flag"].strip().lower() == "yes")

    # ---------- history
    def get_history(self, retailer_id: str) -> list[HistoryItem]:
        self.get_retailer(retailer_id)  # raises NotFound
        rows = self.conn.execute(
            "SELECT * FROM purchase_history WHERE retailer_id = ? ORDER BY sku_id", (retailer_id,))
        return [HistoryItem(transaction_id=r["transaction_id"], retailer_id=r["retailer_id"], sku_id=r["sku_id"],
                            order_date=r["order_date"], last_qty=r["last_order_quantity_units"],
                            previous_qty=r["previous_order_quantity_units"],
                            avg_monthly_qty=r["average_monthly_quantity_units"],
                            days_since_last_order=r["days_since_last_order"]) for r in rows]

    # ---------- products
    @cached_property
    def _products(self) -> dict[str, Product]:
        out = {}
        for r in self.conn.execute("SELECT * FROM products ORDER BY sku_id"):
            d = dict(r)
            d["billing_price_inr"] = d.pop("distributor_billing_price_inr")
            out[d["sku_id"]] = Product(**d)
        return out

    def get_product(self, sku_id: str) -> Product:
        try:
            return self._products[sku_id]
        except KeyError:
            raise NotFound("Product", sku_id) from None

    def list_products(self) -> list[Product]:
        return list(self._products.values())

    # ---------- stock (always via the retailer's mapped distributor)
    def get_stock(self, retailer_id: str, sku_id: str) -> Stock:
        distributor = self.get_retailer(retailer_id).distributor_id
        self.get_product(sku_id)
        row = self.conn.execute(
            "SELECT * FROM distributor_inventory WHERE distributor_id = ? AND sku_id = ?",
            (distributor, sku_id)).fetchone()
        if row is None:  # no inventory row means nothing to sell
            return Stock(distributor_id=distributor, sku_id=sku_id, available_units=0,
                         status="Out of stock", last_updated="")
        return Stock(distributor_id=row["distributor_id"], sku_id=row["sku_id"],
                     available_units=row["available_stock_units"], status=row["stock_status"],
                     last_updated=row["last_updated"])

    def get_stock_map(self, retailer_id: str) -> dict[str, Stock]:
        return {p.sku_id: self.get_stock(retailer_id, p.sku_id) for p in self.list_products()}
