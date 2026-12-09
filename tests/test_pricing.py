import inspect

import pytest

from gtt.data.repo import Repo
from gtt.orders import pricing
from gtt.orders.pricing import price_info, price_order


@pytest.fixture()
def repo(db_path):
    return Repo(db_path)


def test_brief_sample_order_value(repo):
    # Parachute 500 ml x15 @176 = 2640; 200 ml x10 @84 = 840; Saffola Gold 1 L x10 @168 = 1680
    o = price_order(repo, {"P001": 15, "P002": 10, "P006": 10})
    assert [l.line_value_inr for l in o.lines] == [2640, 840, 1680]
    assert o.order_value_inr == 5160 and o.pricing_basis == "Distributor_Billing_Price_INR"


def test_mrp_never_used_for_value(repo):
    o = price_order(repo, {"P012": 2})
    assert o.order_value_inr == 2 * 144 != 2 * 180


def test_no_discount_parameter_anywhere():
    for fn in (price_order, price_info):
        assert not any("discount" in p for p in inspect.signature(fn).parameters)
    assert "discount" not in " ".join(pricing.PricedLine.model_fields)


def test_price_info_labels_both(repo):
    info = price_info(repo, "P012")
    assert info["your_price_inr"] == 144 and info["mrp_inr"] == 180 and info["margin_per_unit_inr"] == 36
