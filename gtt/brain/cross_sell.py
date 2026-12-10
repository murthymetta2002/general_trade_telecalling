"""When and what to cross-sell or upsell (#15).

Eligibility (all must hold): at least one item in the cart; no cross-sell made yet this call;
no complaint, "busy" signal or earlier refusal in this call; tag is not "No clear opportunity".

Candidate order:
  1. Trade-up from the tag (Parachute 200 ml -> 500 ml) when the smaller pack is in the cart or history.
  2. The tag's SKUs: "top-up" if the retailer already buys one (most due first), else "introduce"
     (lowest-priced SKU, trial quantity).
  3. A preferred brand the retailer has never bought: "introduce" its lowest-priced in-stock SKU.
Every candidate must be in stock at the mapped distributor and not already in the cart.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from gtt.brain.quantity import suggest_quantity
from gtt.brain.recommend import due_ratio
from gtt.brain.rules import rules
from gtt.data.repo import Repo

NO_OPPORTUNITY = "No clear opportunity"


class CallFlags(BaseModel):
    cross_sell_done: bool = False
    usual_nudge_done: bool = False   # "your usual list also has ..." said once per call (#53)
    complaint: bool = False
    busy: bool = False
    refused: bool = False


class CrossSell(BaseModel):
    sku_id: str
    display_name: str
    pitch: Literal["trade-up", "top-up", "introduce"]
    suggested_qty: int
    available_units: int
    reason: str
    source: Literal["tag", "trade_up", "preferred_brand"]


def suppression_reason(cart_skus: set[str], flags: CallFlags) -> str | None:
    if not cart_skus:
        return "CART_EMPTY"
    if flags.cross_sell_done:
        return "ALREADY_MADE"
    if flags.complaint:
        return "COMPLAINT_IN_CALL"
    if flags.busy:
        return "RETAILER_BUSY"
    if flags.refused:
        return "RETAILER_REFUSED"
    return None


def cross_sell(repo: Repo, retailer_id: str, cart_skus: set[str], flags: CallFlags | None = None) -> CrossSell | None:
    flags = flags or CallFlags()
    if suppression_reason(cart_skus, flags):
        return None
    cfg = rules()["cross_sell"]
    prefs = repo.get_preferences(retailer_id)
    tag = prefs.cross_sell_opportunity
    if tag == NO_OPPORTUNITY:
        return None
    history = {h.sku_id: h for h in repo.get_history(retailer_id)}

    def available(sku: str) -> int:
        return repo.get_stock(retailer_id, sku).available_units if sku not in cart_skus else 0

    def make(sku, pitch, source, reason):
        p = repo.get_product(sku)
        avail = repo.get_stock(retailer_id, sku).available_units
        if pitch == "introduce":
            qty = min(cfg["trial_qty_units"], avail)
        else:
            qty = suggest_quantity(repo, retailer_id, sku).suggested_qty
        if qty <= 0:
            return None
        return CrossSell(sku_id=sku, display_name=p.display_name, pitch=pitch, suggested_qty=qty,
                         available_units=avail, reason=reason, source=source)

    # 1. trade-up
    for small, big in cfg["trade_up"].items():
        tag_skus = cfg["tag_skus"].get(tag, [])
        if big in tag_skus and (small in cart_skus or small in history) and available(big) > 0:
            c = make(big, "trade-up", "trade_up",
                     f"Buys {repo.get_product(small).display_name}; bigger pack has better value per ml")
            if c:
                return c
    # 2. tag SKUs
    tag_skus = cfg["tag_skus"].get(tag, [])  # includes trade-up targets: top-up if already bought
    in_stock = [s for s in tag_skus if available(s) > 0]
    bought = sorted((s for s in in_stock if s in history), key=lambda s: -due_ratio(history[s]))
    for s in bought:
        c = make(s, "top-up", "tag", f"Regularly buys {repo.get_product(s).display_name} ({tag})")
        if c:
            return c
    for s in sorted(in_stock, key=lambda s: repo.get_product(s).billing_price_inr):
        c = make(s, "introduce", "tag", f"Opportunity: {tag}")
        if c:
            return c
    # 3. preferred brand never bought
    bought_brands = {repo.get_product(s).brand for s in history}
    for brand in prefs.preferred_brands:
        if brand in bought_brands:
            continue
        options = sorted((p for p in repo.list_products() if p.brand == brand and available(p.sku_id) > 0),
                         key=lambda p: p.billing_price_inr)
        for p in options:
            c = make(p.sku_id, "introduce", "preferred_brand", f"Lists {brand} as a preferred brand but has never ordered it")
            if c:
                return c
    return None
