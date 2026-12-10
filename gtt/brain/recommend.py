"""Replenishment recommender: which of the retailer's usual products to bring up (#13).

For each SKU in the retailer's history:
  days_cover = 30 * last_qty / avg_monthly_qty   # how long the last order should last
  due_ratio  = days_since_last_order / days_cover
  score      = due_ratio * avg_monthly_qty * billing_price   # urgency x monthly value

Only SKUs in stock at the retailer's mapped distributor are primary recommendations. A usual SKU that
is out of stock is reported separately with at most one in-stock alternative (same product in another
pack size, else same brand and category at the closest price), so the agent can offer it without
pressure (CS03).
"""
from __future__ import annotations

from pydantic import BaseModel

from gtt.brain.rules import rules
from gtt.data.repo import HistoryItem, Product, Repo, Stock


class Recommendation(BaseModel):
    sku_id: str
    display_name: str
    brand: str
    last_qty: int
    previous_qty: int
    avg_monthly_qty: int
    days_since_last_order: int
    due_ratio: float
    score: float
    available_units: int
    stock_status: str
    reason_codes: list[str]


class Alternative(BaseModel):
    for_sku_id: str
    for_display_name: str
    sku_id: str | None
    display_name: str | None
    available_units: int = 0
    reason_codes: list[str]


class RecommendationSet(BaseModel):
    retailer_id: str
    items: list[Recommendation]                # ranked, all in stock
    out_of_stock_usual: list[Alternative]      # usual items we cannot supply, with an alternative if any


def due_ratio(h: HistoryItem) -> float:
    days_cover = 30.0 * max(h.last_qty, 1) / max(h.avg_monthly_qty, 1)
    return round(h.days_since_last_order / days_cover, 3)


def find_alternative(repo: Repo, retailer_id: str, product: Product, exclude: set[str] = frozenset()) -> tuple[Product, Stock] | None:
    """In-stock substitute: same product in another pack size first, else same brand and category,
    closest billing price breaking ties."""
    options = []
    for p in repo.list_products():
        if p.sku_id == product.sku_id or p.sku_id in exclude:
            continue
        if p.brand != product.brand or p.category != product.category:
            continue
        s = repo.get_stock(retailer_id, p.sku_id)
        if s.in_stock:
            options.append((p.product_name != product.product_name,
                            abs(p.billing_price_inr - product.billing_price_inr), p.sku_id, p, s))
    if not options:
        return None
    *_, p, s = min(options, key=lambda o: o[:3])
    return p, s


def usual_list_nudge(repo: Repo, retailer_id: str, cart_skus: set[str], cart_value_inr: float,
                     shelf_low: set[str] = frozenset()) -> list[Recommendation]:
    """More due items from the retailer's usual list, when the cart is well below their typical order (#53, D-51).
    The top-3 basket alone is ~0.33x Typical_Order_Value; all due items ~0.76x. Empty when the cart is already big
    enough or nothing else is due and in stock."""
    cfg = rules()["recommend"]
    typical = repo.get_preferences(retailer_id).typical_order_value_inr
    if not typical or cart_value_inr >= cfg["usual_nudge_below"] * typical:
        return []
    every = recommend(repo, retailer_id, top_n=10_000, shelf_low=shelf_low).items
    return [r for r in every if r.sku_id not in cart_skus and r.available_units > 0][:cfg["usual_nudge_items"]]


def recommend(repo: Repo, retailer_id: str, top_n: int | None = None,
              shelf_low: set[str] = frozenset()) -> RecommendationSet:
    cfg = rules()["recommend"]
    top_n = cfg["top_n"] if top_n is None else top_n
    boost = rules()["quantity"]["shelf_low_boost"]
    items, oos = [], []
    for h in repo.get_history(retailer_id):
        p = repo.get_product(h.sku_id)
        s = repo.get_stock(retailer_id, h.sku_id)
        r = due_ratio(h)
        if not s.in_stock:
            alt = find_alternative(repo, retailer_id, p)
            oos.append(Alternative(
                for_sku_id=p.sku_id, for_display_name=p.display_name,
                sku_id=alt[0].sku_id if alt else None, display_name=alt[0].display_name if alt else None,
                available_units=alt[1].available_units if alt else 0,
                reason_codes=["USUAL_ITEM_OUT_OF_STOCK"] + (["SAME_BRAND_ALTERNATIVE"] if alt else ["NO_ALTERNATIVE"])))
            continue
        codes = []
        if r >= cfg["due_ratio_due"]:
            codes.append("DUE_BY_CYCLE")
        elif r >= cfg["due_ratio_soon"]:
            codes.append("DUE_SOON")
        score = r * h.avg_monthly_qty * p.billing_price_inr
        if h.sku_id in shelf_low:
            codes.append("RETAILER_SAYS_LOW")
            score *= boost
            r = max(r, cfg["due_ratio_due"])
        if r < cfg["min_due_ratio"]:
            continue
        if s.status == "Low stock":
            codes.append("DISTRIBUTOR_LOW_STOCK")
        items.append(Recommendation(
            sku_id=p.sku_id, display_name=p.display_name, brand=p.brand, last_qty=h.last_qty,
            previous_qty=h.previous_qty, avg_monthly_qty=h.avg_monthly_qty,
            days_since_last_order=h.days_since_last_order, due_ratio=r, score=round(score, 2),
            available_units=s.available_units, stock_status=s.status, reason_codes=codes))
    items.sort(key=lambda x: (-x.score, x.sku_id))
    return RecommendationSet(retailer_id=retailer_id, items=items[:top_n], out_of_stock_usual=oos)
