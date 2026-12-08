import pytest

from gtt.orders.cart import Cart, CartError


def cart():
    return Cart(retailer_id="R003", call_id="CALL-1")


def test_quantity_change_latest_wins():  # CS04
    c = cart()
    c.add("P001", 10)
    c.update("P001", 15)
    assert c.lines == {"P001": 15} and c.version == 2
    c.add("P001", 12)  # re-adding the same SKU replaces, never duplicates
    assert c.lines == {"P001": 12}


def test_correction_after_read_back_needs_new_read_back():  # CS17
    c = cart()
    c.add("P001", 10)
    c.read_back()
    c.update("P001", 8)
    assert c.status == "DRAFT"
    with pytest.raises(CartError) as e:
        c.confirm("haan")
    assert e.value.code == "READ_BACK_REQUIRED"
    c.read_back()
    c.confirm("haan, confirm kar dijiye")
    assert c.status == "CONFIRMED" and c.lines == {"P001": 8} and c.read_back_version == c.version


def test_confirm_requires_read_back_and_explicit_yes():
    c = cart()
    c.add("P001", 1)
    with pytest.raises(CartError, match="Read back"):
        c.confirm("yes")
    c.read_back()
    with pytest.raises(CartError) as e:
        c.confirm("  ")
    assert e.value.code == "EXPLICIT_YES_REQUIRED"


def test_cancel_and_closed_order():
    c = cart()
    c.add("P001", 2)
    c.cancel("retailer declined")
    assert c.status == "CANCELLED"
    with pytest.raises(CartError):
        c.add("P002", 1)
    c2 = cart(); c2.add("P001", 1); c2.read_back(); c2.confirm("yes")
    with pytest.raises(CartError):
        c2.cancel()
    with pytest.raises(CartError):
        c2.update("P001", 3)


def test_remove_replace_and_zero():
    c = cart()
    c.add("P001", 5); c.add("P002", 3)
    c.replace("P001", "P003", 2)
    assert c.lines == {"P002": 3, "P003": 2}
    c.update("P002", 0)
    assert c.lines == {"P003": 2}
    with pytest.raises(CartError):
        c.remove("P999")
    assert [h.op for h in c.history] == ["add", "add", "replace", "remove"]


@pytest.mark.parametrize("q", [0, -1, 2.5, True])
def test_invalid_quantities(q):
    with pytest.raises(CartError) as e:
        cart().add("P001", q)
    assert e.value.code == "INVALID_QUANTITY"


def test_empty_read_back():
    with pytest.raises(CartError) as e:
        cart().read_back()
    assert e.value.code == "EMPTY_ORDER"


def test_revalidation_at_confirm_returns_to_draft():
    c = cart(); c.add("P001", 10); c.read_back()
    err = CartError("EXCEEDS_STOCK", "Only 6 available now.", sku_id="P001", available=6)
    with pytest.raises(CartError) as e:
        c.confirm("yes", revalidate=lambda: [err])
    assert e.value.code == "REVALIDATION_FAILED" and c.status == "DRAFT"
    assert e.value.details["problems"][0]["available"] == 6


def test_validator_blocks_bad_line():
    c = cart()
    def v(sku, qty):
        raise CartError("EXCEEDS_STOCK", "too many", available=3)
    with pytest.raises(CartError):
        c.add("P001", 5, validate=v)
    assert c.lines == {} and c.version == 0
