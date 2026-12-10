"""Data-derived evidence for docs/impact.md (#46). Every number there that is "from the dataset" comes from here.

  python scripts/impact_evidence.py

These are properties of the synthetic dataset and of the agent's decision rules on the business date
2026-11-20, not measurements of live calls (those come from gtt.eval.metrics).
"""
from __future__ import annotations

import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtt.brain.cross_sell import cross_sell  # noqa: E402
from gtt.brain.planner import plan_calls  # noqa: E402
from gtt.brain.recommend import recommend  # noqa: E402
from gtt.data.load import connect  # noqa: E402
from gtt.data.repo import Repo  # noqa: E402
from gtt.orders.pricing import price_order  # noqa: E402


def evidence(db_path: str | Path | None = None) -> dict:
    repo = Repo(conn=connect(db_path))
    retailers = repo.list_retailers()
    products = repo.list_products()
    callable_ = [r for r in retailers if not repo.get_preferences(r.retailer_id).do_not_call]
    plan = plan_calls(repo)

    # assortment: SKUs bought per retailer out of the 20-SKU catalogue; preferred brands never bought
    bought = {r.retailer_id: {h.sku_id for h in repo.get_history(r.retailer_id)} for r in retailers}
    brands_of = {p.sku_id: p.brand for p in products}
    never_bought_pref = 0
    for r in retailers:
        prefs = repo.get_preferences(r.retailer_id)
        have = {brands_of[s] for s in bought[r.retailer_id]}
        never_bought_pref += any(b not in have for b in prefs.preferred_brands)

    # cross-sell: retailers with an eligible, in-stock cross-sell after their due items
    from gtt.brain.quantity import suggest_quantity

    def basket(rid: str, top_n: int) -> dict[str, int]:
        """The agent's suggested basket: top_n due items at the cycle-based suggested quantity."""
        qty = {}
        for i in recommend(repo, rid, top_n=top_n).items:
            s = suggest_quantity(repo, rid, i.sku_id)
            if s.suggested_qty > 0:
                qty[i.sku_id] = s.suggested_qty
        return qty

    def ratio(rid: str, qty: dict[str, int]) -> float:
        value = price_order(repo, qty).order_value_inr if qty else 0
        return value / repo.get_preferences(rid).typical_order_value_inr

    cs_eligible, cs_value = 0, []
    basket_ratio, basket_all_ratio, basket_nudge_ratio, oos_with_alt = [], [], [], 0
    for p in plan:
        qty = basket(p.retailer_id, 3)
        basket_ratio.append(ratio(p.retailer_id, qty))
        basket_all_ratio.append(ratio(p.retailer_id, basket(p.retailer_id, 10)))
        # #53 (D-51): below 0.7x typical the agent names 2 more due items once; this is the basket if they're taken
        basket_nudge_ratio.append(basket_ratio[-1] if basket_ratio[-1] >= 0.7
                                  else ratio(p.retailer_id, basket(p.retailer_id, 5)))
        cs = cross_sell(repo, p.retailer_id, set(qty))
        if cs:
            cs_eligible += 1
            cs_value.append(cs.suggested_qty * repo.get_product(cs.sku_id).billing_price_inr)
    # out-of-stock usual SKUs across all callable retailers, and how many have an in-stock alternative
    from gtt.brain.recommend import find_alternative
    for r in callable_:
        for h in repo.get_history(r.retailer_id):
            if not repo.get_stock(r.retailer_id, h.sku_id).in_stock:
                oos_with_alt += find_alternative(repo, r.retailer_id, repo.get_product(h.sku_id)) is not None
    oos_pairs = sum(not repo.get_stock(r.retailer_id, h.sku_id).in_stock
                    for r in callable_ for h in repo.get_history(r.retailer_id))
    pairs = sum(len(repo.get_history(r.retailer_id)) for r in callable_)

    return dict(
        retailers=len(retailers), callable=len(callable_), dnc=len(retailers) - len(callable_),
        planned_today=len(plan),
        languages=len({r.preferred_language for r in retailers}),
        catalogue=len(products),
        skus_per_retailer_median=statistics.median(len(v) for v in bought.values()),
        retailers_missing_a_preferred_brand=never_bought_pref,
        planned_with_cross_sell=cs_eligible,
        cross_sell_value_median=statistics.median(cs_value) if cs_value else 0,
        basket_vs_typical_median=statistics.median(basket_ratio),
        basket_all_due_vs_typical_median=statistics.median(basket_all_ratio),
        basket_with_usual_nudge_vs_typical_median=statistics.median(basket_nudge_ratio),
        oos_pairs=oos_pairs, pairs=pairs, oos_with_alternative=oos_with_alt,
        typical_value_median=statistics.median(repo.get_preferences(r.retailer_id).typical_order_value_inr
                                               for r in retailers),
    )


if __name__ == "__main__":
    for k, v in evidence().items():
        print(f"{k}: {v:.2f}" if isinstance(v, float) else f"{k}: {v}")
