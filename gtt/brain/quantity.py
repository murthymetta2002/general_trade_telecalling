"""How much to recommend (#14).

  need = round(avg_monthly_qty * purchase_frequency_days / 30)   # enough until the next usual order
  need -= shelf units the retailer reports (if a number was given)   # FR-04
  suggestion = clamp(need, MOQ, available stock)                     # never above stock (C3)

If the retailer reports enough stock, the suggestion is 0. If stock caps the suggestion, the result
says so and carries the available units so the agent can explain (CS13).
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from gtt.data.repo import Repo

ShelfLevel = Literal["out", "low", "ok", "enough"]


class ShelfReport(BaseModel):
    """What the retailer said about an item on their shelf."""
    units: int | None = None          # "5 bache hain" -> 5
    level: ShelfLevel | None = None   # "khatam" -> out, "kam hai" -> low, "theek hai" -> ok, "kaafi hai" -> enough


class QuantitySuggestion(BaseModel):
    sku_id: str
    suggested_qty: int
    need_qty: int
    last_qty: int | None
    available_units: int
    capped_by_stock: bool
    reason_codes: list[str]


def suggest_quantity(repo: Repo, retailer_id: str, sku_id: str, shelf: ShelfReport | None = None) -> QuantitySuggestion:
    product = repo.get_product(sku_id)
    prefs = repo.get_preferences(retailer_id)
    stock = repo.get_stock(retailer_id, sku_id)
    hist = next((h for h in repo.get_history(retailer_id) if h.sku_id == sku_id), None)
    codes: list[str] = []
    if hist:
        need = round(hist.avg_monthly_qty * prefs.purchase_frequency_days / 30)
        codes.append("MONTHLY_RATE_X_CYCLE")
    else:
        need = product.moq_units
        codes.append("NO_HISTORY_MOQ")
    if shelf and shelf.units is not None:
        need = max(0, need - shelf.units)
        codes.append("ADJUSTED_FOR_SHELF_STOCK")
    elif shelf and shelf.level == "enough":
        need = 0
    if need == 0 and shelf is not None:
        codes.append("SHELF_SUFFICIENT")
        suggested = 0
    else:
        suggested = max(need, product.moq_units)
    capped = suggested > stock.available_units
    if capped:
        suggested = stock.available_units
        codes.append("CAPPED_BY_STOCK" if stock.available_units else "OUT_OF_STOCK")
    return QuantitySuggestion(sku_id=sku_id, suggested_qty=suggested, need_qty=need,
                              last_qty=hist.last_qty if hist else None,
                              available_units=stock.available_units, capped_by_stock=capped,
                              reason_codes=codes)
