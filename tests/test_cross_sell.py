import pytest

from gtt.brain.cross_sell import CallFlags, cross_sell
from gtt.data.repo import Repo


@pytest.fixture()
def repo(db_path):
    return Repo(db_path)


def test_cs14_relevant_saffola_suggestion(repo):
    # R005: tag "Saffola Gold replenishment", buys Saffola Gold, orders Parachute 500 ml
    cs = cross_sell(repo, "R005", {"P001"})
    assert cs is not None and cs.sku_id in {"P006", "P007"} and cs.pitch == "top-up"
    assert 0 < cs.suggested_qty <= repo.get_stock("R005", cs.sku_id).available_units


@pytest.mark.parametrize("flags,cart", [
    (CallFlags(), set()),
    (CallFlags(cross_sell_done=True), {"P001"}),
    (CallFlags(complaint=True), {"P001"}),
    (CallFlags(busy=True), {"P001"}),
    (CallFlags(refused=True), {"P001"}),
])
def test_suppressed(repo, flags, cart):
    assert cross_sell(repo, "R005", cart, flags) is None


def test_never_out_of_stock_or_in_cart(repo):
    for r in repo.list_retailers():
        hist = sorted(h.sku_id for h in repo.get_history(r.retailer_id))
        cart = set(hist[:2])
        cs = cross_sell(repo, r.retailer_id, cart)
        if cs:
            assert cs.sku_id not in cart
            assert repo.get_stock(r.retailer_id, cs.sku_id).available_units >= cs.suggested_qty > 0


def test_no_clear_opportunity_means_none(repo):
    rid = next(r.retailer_id for r in repo.list_retailers()
               if repo.get_preferences(r.retailer_id).cross_sell_opportunity == "No clear opportunity")
    assert cross_sell(repo, rid, {"P001"}) is None


def test_trade_up_200_to_500(repo):
    tag = "Parachute 200 ml to 500 ml trade-up"
    for r in repo.list_retailers():
        p = repo.get_preferences(r.retailer_id)
        hist = {h.sku_id for h in repo.get_history(r.retailer_id)}
        if p.cross_sell_opportunity == tag and "P001" not in hist and repo.get_stock(r.retailer_id, "P001").available_units:
            cs = cross_sell(repo, r.retailer_id, {"P002"})
            assert cs and cs.sku_id == "P001" and cs.pitch == "trade-up"
            return
    pytest.skip("no trade-up candidate in data")


def test_introduce_uses_trial_quantity(repo):
    for r in repo.list_retailers():
        cs = cross_sell(repo, r.retailer_id, {"ZZZ"})
        if cs and cs.pitch == "introduce":
            assert cs.suggested_qty <= 2
            return
    pytest.fail("expected at least one introduce pitch in the data")
