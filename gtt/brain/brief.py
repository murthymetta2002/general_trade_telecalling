"""Pre-call brief for the LLM (#17).

Two views:
  public: only what is needed to greet and verify identity (name, form of address, language).
          Used until identity is confirmed, so a wrong person never hears purchase history (CS15).
  full:   adds due items with last and suggested quantities, stock constraints, out-of-stock usual
          items with alternatives, one cross-sell candidate and open issues for this retailer.
Only the requested retailer's data is ever included.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from gtt.brain.cross_sell import CrossSell, cross_sell
from gtt.brain.quantity import suggest_quantity
from gtt.brain.recommend import recommend
from gtt.data.repo import Repo
from gtt.store import Store

# First words of shop names that are not a family name, so "<word> ji" would sound wrong.
GENERIC_FIRST_WORDS = {
    "modern", "friends", "new", "city", "super", "daily", "fresh", "royal", "star", "national", "janata",
    "jai", "shree", "shri", "sri", "om", "sai", "krishna", "ganesh", "mahalaxmi", "lakshmi", "laxmi",
    "balaji", "durga", "maa", "bharat", "hindustan", "india", "global", "family", "best", "apna", "metro",
    "kirana", "general", "village", "the", "annapurna", "murugan", "vinayaka", "saraswati", "venkateswara",
}


class DueItem(BaseModel):
    sku_id: str
    product: str
    last_qty: int
    suggested_qty: int
    available_units: int
    stock_status: str
    capped_by_stock: bool
    reasons: list[str]


class Brief(BaseModel):
    view: Literal["public", "full"]
    retailer_id: str
    retailer_name: str
    address_as: str
    language: str
    # full view only
    city: str | None = None
    outlet_type: str | None = None
    typical_order_value_inr: int | None = None
    purchase_frequency_days: int | None = None
    due_items: list[DueItem] | None = None
    unavailable_usual_items: list[dict] | None = None
    cross_sell_after_core_order: CrossSell | None = None
    open_issues: list[dict] | None = None


def address_as(retailer_name: str) -> str:
    first = retailer_name.split()[0]
    if first.lower() in GENERIC_FIRST_WORDS:
        return f"{retailer_name} ji"
    return f"{first} ji"


def build_brief(repo: Repo, retailer_id: str, view: Literal["public", "full"] = "public",
                store: Store | None = None) -> Brief:
    r = repo.get_retailer(retailer_id)
    base = dict(view=view, retailer_id=r.retailer_id, retailer_name=r.retailer_name,
                address_as=address_as(r.retailer_name), language=r.preferred_language)
    if view == "public":
        return Brief(**base)
    prefs = repo.get_preferences(retailer_id)
    recs = recommend(repo, retailer_id)
    due = []
    for it in recs.items:
        q = suggest_quantity(repo, retailer_id, it.sku_id)
        due.append(DueItem(sku_id=it.sku_id, product=it.display_name, last_qty=it.last_qty,
                           suggested_qty=q.suggested_qty, available_units=it.available_units,
                           stock_status=it.stock_status, capped_by_stock=q.capped_by_stock,
                           reasons=it.reason_codes))
    unavailable = [{"sku_id": a.for_sku_id, "product": a.for_display_name,
                    "alternative_sku_id": a.sku_id, "alternative": a.display_name}
                   for a in recs.out_of_stock_usual]
    cs = cross_sell(repo, retailer_id, {d.sku_id for d in due}) if due else None
    issues = []
    if store:
        issues = [{"type": e.type, "summary": e.summary, "created_at": e.created_at}
                  for e in store.list_events(retailer_id=retailer_id, status="OPEN")
                  if e.type in ("COMPLAINT", "CALLBACK", "ESCALATION", "INFO_REQUEST")]
    return Brief(**base, city=r.city, outlet_type=r.outlet_type,
                 typical_order_value_inr=prefs.typical_order_value_inr,
                 purchase_frequency_days=prefs.purchase_frequency_days,
                 due_items=due, unavailable_usual_items=unavailable,
                 cross_sell_after_core_order=cs, open_issues=issues)


def brief_json(brief: Brief) -> str:
    return brief.model_dump_json(exclude_none=True)
