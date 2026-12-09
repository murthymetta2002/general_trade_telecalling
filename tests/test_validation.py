import shutil

import pytest

from gtt.data.load import connect
from gtt.data.repo import Repo
from gtt.orders.cart import Cart, CartError
from gtt.orders.validation import make_revalidator, make_validator, validate_line


@pytest.fixture()
def repo(db_path):
    return Repo(db_path)


def err(repo, *a, **k):
    with pytest.raises(CartError) as e:
        validate_line(repo, *a, **k)
    return e.value


def test_out_of_stock_with_alternative(repo):  # CS03: R011 on D002, P009 Oats 500 g = 0
    e = err(repo, "R011", "P009", 2)
    assert e.code == "OUT_OF_STOCK" and e.details["alternative_sku_id"] == "P010"
    assert "out of stock" in e.message


def test_out_of_stock_without_alternative(repo):
    # find a retailer/sku where nothing in brand+category is in stock
    for r in repo.list_retailers():
        for p in repo.list_products():
            if repo.get_stock(r.retailer_id, p.sku_id).available_units == 0:
                e = err(repo, r.retailer_id, p.sku_id, 1)
                assert e.code == "OUT_OF_STOCK"
                if "alternative_sku_id" not in e.details:
                    return
    pytest.skip("every out-of-stock SKU has an alternative in this data")


def test_exceeds_stock_reports_available(repo):  # CS13: D001 P007 = 7
    e = err(repo, "R003", "P007", 8)
    assert e.code == "EXCEEDS_STOCK" and e.details["available"] == 7
    validate_line(repo, "R003", "P007", 7)


@pytest.mark.parametrize("unit", ["box", "boxes", "peti", "carton", "case", "dabba"])
def test_container_units_need_clarification(repo, unit):  # CS07
    assert err(repo, "R003", "P001", 10, unit=unit).code == "UNIT_NEEDS_CLARIFICATION"


def test_units_accepted_and_rejected(repo):
    validate_line(repo, "R003", "P001", 5, unit="pieces")
    validate_line(repo, "R003", "P006", 5, unit="litres")      # Saffola Gold 1 L: litres = packs
    validate_line(repo, "R003", "P011", 5, unit="sachets")
    assert err(repo, "R003", "P007", 2, unit="litres").code == "UNKNOWN_UNIT"  # 5 L pack: litres need conversion
    assert err(repo, "R003", "P001", 5, unit="kg").code == "UNKNOWN_UNIT"


def test_unknown_sku_and_bad_qty(repo):
    assert err(repo, "R003", "P999", 1).code == "UNKNOWN_SKU"
    assert err(repo, "R003", "P001", 0).code == "INVALID_QUANTITY"


def test_cart_never_holds_invalid_line(repo):
    c = Cart(retailer_id="R003", call_id="C")
    v = make_validator(repo, "R003")
    for sku, qty in [("P012", 1), ("P007", 50), ("P999", 1)]:
        with pytest.raises(CartError):
            c.add(sku, qty, validate=v)
    c.add("P001", 10, validate=v)
    assert c.lines == {"P001": 10}


def test_revalidation_detects_stock_drop(db_path, tmp_path):
    p = tmp_path / "v.db"
    shutil.copy(db_path, p)
    conn = connect(p)
    repo = Repo(conn=conn)
    c = Cart(retailer_id="R003", call_id="C")
    c.add("P001", 100, validate=make_validator(repo, "R003"))
    c.read_back()
    conn.execute("UPDATE distributor_inventory SET available_stock_units=60 WHERE distributor_id='D001' AND sku_id='P001'")
    with pytest.raises(CartError) as e:
        c.confirm("haan", revalidate=make_revalidator(repo, "R003", c))
    assert e.value.details["problems"][0]["available"] == 60 and c.status == "DRAFT"
