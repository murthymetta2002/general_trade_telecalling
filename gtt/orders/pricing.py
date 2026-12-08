"""Pricing and order value (#21).

unit_price = Distributor_Billing_Price_INR, line_value = qty * unit_price, order_value = sum(lines).
MRP is reference information only (brief Part C). There is deliberately no discount parameter anywhere:
the agent cannot change a price (CS08).
"""
from __future__ import annotations

from pydantic import BaseModel

from gtt.data.repo import Repo

PRICING_BASIS = "Distributor_Billing_Price_INR"


class PricedLine(BaseModel):
    sku_id: str
    product_name: str
    pack_size: str
    selling_unit: str
    quantity_units: int
    unit_price_inr: float
    line_value_inr: float
    mrp_inr: float


class PricedOrder(BaseModel):
    lines: list[PricedLine]
    order_value_inr: float
    pricing_basis: str = PRICING_BASIS


def price_order(repo: Repo, lines: dict[str, int]) -> PricedOrder:
    out = []
    for sku, qty in lines.items():
        p = repo.get_product(sku)
        out.append(PricedLine(sku_id=sku, product_name=p.product_name, pack_size=p.pack_size,
                              selling_unit=p.selling_unit, quantity_units=qty,
                              unit_price_inr=p.billing_price_inr,
                              line_value_inr=round(qty * p.billing_price_inr, 2), mrp_inr=p.mrp_inr))
    return PricedOrder(lines=out, order_value_inr=round(sum(l.line_value_inr for l in out), 2))


def price_info(repo: Repo, sku_id: str) -> dict:
    """What the agent may say when asked about price: both numbers, clearly labelled."""
    p = repo.get_product(sku_id)
    return {"sku_id": sku_id, "product": p.display_name, "selling_unit": p.selling_unit,
            "your_price_inr": p.billing_price_inr, "mrp_inr": p.mrp_inr,
            "margin_per_unit_inr": round(p.mrp_inr - p.billing_price_inr, 2),
            "note": "Your price is the distributor billing price; MRP is the printed retail price."}
