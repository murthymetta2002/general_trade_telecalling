import inspect

import pytest

from gtt.data.repo import NotFound, Repo


@pytest.fixture()
def repo(db_path):
    return Repo(db_path)


def test_get_retailer_and_preferences(repo):
    r = repo.get_retailer("R001")
    assert r.retailer_name == "Sharma Traders" and r.distributor_id == "D001"
    p = repo.get_preferences("R001")
    assert p.do_not_call is True
    assert p.preferred_brands == ["Set Wet", "Nihar", "Saffola"]


def test_contact_lookup(repo):
    assert repo.get_retailer_by_contact("TEST-0003").retailer_id == "R003"
    with pytest.raises(NotFound):
        repo.get_retailer_by_contact("TEST-9999")


def test_history_has_ten_skus(repo):
    h = repo.get_history("R001")
    assert len(h) == 10
    p007 = next(x for x in h if x.sku_id == "P007")
    assert (p007.last_qty, p007.previous_qty, p007.avg_monthly_qty, p007.days_since_last_order) == (6, 3, 6, 9)


def test_stock_resolves_mapped_distributor(repo):
    s = repo.get_stock("R003", "P001")
    assert s.distributor_id == "D001" and s.available_units == 134 and s.status == "Available"
    # get_stock never accepts a distributor id from the caller
    assert list(inspect.signature(repo.get_stock).parameters) == ["retailer_id", "sku_id"]


def test_out_of_and_low_stock_statuses(repo):
    oos = repo.get_stock("R003", "P012")  # D001 / P012 = 0, Out of stock
    assert oos.available_units == 0 and oos.status == "Out of stock" and not oos.in_stock
    low = repo.get_stock("R003", "P007")  # D001 / P007 = 7, Low stock
    assert low.available_units == 7 and low.status == "Low stock"


def test_not_found_is_speakable(repo):
    for call in (lambda: repo.get_retailer("R999"), lambda: repo.get_product("P999"),
                 lambda: repo.get_stock("R999", "P001"), lambda: repo.get_history("R999")):
        with pytest.raises(NotFound) as e:
            call()
        assert e.value.speakable.startswith("I could not find")


def test_products_and_prices(repo):
    p = repo.get_product("P006")
    assert p.display_name == "Saffola Gold 1 litre" and p.billing_price_inr == 168 and p.mrp_inr == 210
    assert len(repo.list_products()) == 20
