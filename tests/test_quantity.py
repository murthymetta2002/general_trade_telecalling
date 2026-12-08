import pytest

from gtt.brain.quantity import ShelfReport, suggest_quantity
from gtt.data.repo import Repo


@pytest.fixture()
def repo(db_path):
    return Repo(db_path)


def test_never_above_stock_never_below_moq(repo):
    for r in repo.list_retailers():
        for h in repo.get_history(r.retailer_id):
            q = suggest_quantity(repo, r.retailer_id, h.sku_id)
            avail = repo.get_stock(r.retailer_id, h.sku_id).available_units
            moq = repo.get_product(h.sku_id).moq_units
            assert q.suggested_qty <= avail
            if avail >= moq:
                assert q.suggested_qty >= moq


def test_formula_hand_checked(repo):
    # R003 P010: avg 10/month, purchase frequency 12 days -> round(10*12/30) = 4; stock 43
    q = suggest_quantity(repo, "R003", "P010")
    assert q.suggested_qty == 4 and not q.capped_by_stock and q.last_qty == 7


def test_capped_by_stock_reports_available(repo):
    capped = [(r.retailer_id, h.sku_id) for r in repo.list_retailers() for h in repo.get_history(r.retailer_id)
              if suggest_quantity(repo, r.retailer_id, h.sku_id).capped_by_stock
              and repo.get_stock(r.retailer_id, h.sku_id).available_units > 0]
    assert capped, "data should contain stock-capped suggestions"
    rid, sku = capped[0]
    q = suggest_quantity(repo, rid, sku)
    assert q.suggested_qty == q.available_units < q.need_qty
    assert "CAPPED_BY_STOCK" in q.reason_codes


def test_shelf_units_reduce_suggestion(repo):
    base = suggest_quantity(repo, "R003", "P010").need_qty  # 4
    q = suggest_quantity(repo, "R003", "P010", ShelfReport(units=1))
    assert q.suggested_qty == base - 1 and "ADJUSTED_FOR_SHELF_STOCK" in q.reason_codes
    q0 = suggest_quantity(repo, "R003", "P010", ShelfReport(units=50))
    assert q0.suggested_qty == 0 and "SHELF_SUFFICIENT" in q0.reason_codes


def test_shelf_levels(repo):
    assert suggest_quantity(repo, "R003", "P010", ShelfReport(level="enough")).suggested_qty == 0
    assert suggest_quantity(repo, "R003", "P010", ShelfReport(level="low")).suggested_qty == 4


def test_no_history_uses_moq(repo):
    hist = {h.sku_id for h in repo.get_history("R003")}
    sku = next(p.sku_id for p in repo.list_products()
               if p.sku_id not in hist and repo.get_stock("R003", p.sku_id).available_units > 0)
    q = suggest_quantity(repo, "R003", sku)
    assert q.suggested_qty == 1 and q.last_qty is None
