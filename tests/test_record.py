import shutil

import jsonschema
import pytest
from fastapi.testclient import TestClient

from gtt import api
from gtt.data.load import connect
from gtt.data.repo import Repo
from gtt.orders.cart import Cart, CartError
from gtt.orders.record import OrderStore, build_record, validate_record
from gtt.orders.validation import make_validator


@pytest.fixture()
def env(db_path, tmp_path):
    p = tmp_path / "o.db"
    shutil.copy(db_path, p)
    c = connect(p)
    return Repo(conn=c), OrderStore(c, export_dir=tmp_path / "orders"), tmp_path


def confirmed_cart(repo, call_id="CALL-1", lines=None):
    cart = Cart(retailer_id="R003", call_id=call_id)
    for sku, q in (lines or {"P001": 15, "P002": 10}).items():
        cart.add(sku, q, validate=make_validator(repo, "R003"))
    cart.read_back()
    cart.confirm("Haan, confirm kar dijiye")
    return cart


def test_record_validates_and_has_required_fields(env):
    repo, store, tmp = env
    rec, created = store.place(repo, confirmed_cart(repo), "Hindi")
    assert created and rec.order_id == "ORD-20261120-0001"
    d = rec.model_dump()
    validate_record(d)
    for f in ("retailer_id", "distributor_id", "order_value_inr", "confirmation_status"):
        assert d[f]
    assert d["distributor_id"] == "D001" and d["order_value_inr"] == 15 * 176 + 10 * 84
    assert d["lines"][0]["stock_at_capture"] == 134
    assert d["audit"]["changes"][-1]["op"] == "confirm"
    assert (tmp / "orders" / "ORD-20261120-0001.json").exists()


def test_only_confirmed_orders(env):
    repo, store, _ = env
    cart = Cart(retailer_id="R003", call_id="CALL-2")
    cart.add("P001", 1)
    with pytest.raises(CartError):
        store.place(repo, cart, "Hindi")
    bad = build_record(repo, confirmed_cart(repo, "CALL-3"), "ORD-20261120-0009", "Hindi").model_dump()
    bad["confirmation_status"] = "DRAFT"
    with pytest.raises(jsonschema.ValidationError):
        validate_record(bad)


def test_idempotent_on_call_id(env):
    repo, store, _ = env
    a, c1 = store.place(repo, confirmed_cart(repo, "CALL-9"), "Hindi")
    b, c2 = store.place(repo, confirmed_cart(repo, "CALL-9"), "Hindi")
    assert c1 and not c2 and a.order_id == b.order_id and len(store.list()) == 1


def test_high_value_flag(env):
    repo, store, _ = env
    rec, _ = store.place(repo, confirmed_cart(repo, "CALL-HV", {"P003": 100}), "Hindi")  # 100 x 328 vs typical 4813
    assert "HIGH_VALUE_REVIEW" in rec.flags


def test_api_post_get_and_duplicate(env, monkeypatch):
    repo, store, _ = env
    monkeypatch.setattr(api, "get_order_store", lambda: store)
    rec = build_record(repo, confirmed_cart(repo, "CALL-API"), "ORD-20261120-0001", "Hindi")
    c = TestClient(api.app)
    r1 = c.post("/orders", content=rec.model_dump_json(), headers={"content-type": "application/json"})
    r2 = c.post("/orders", content=rec.model_dump_json(), headers={"content-type": "application/json"})
    assert r1.status_code == 201 and r2.status_code == 200
    assert len(c.get("/orders").json()) == 1
    assert c.get(f"/orders/{rec.order_id}").json()["call_id"] == "CALL-API"
    assert c.get("/orders/ORD-X").status_code == 404
    bad = rec.model_dump(); bad["call_id"] = "CALL-BAD"; bad["lines"] = []
    assert c.post("/orders", json=bad).status_code == 422
    assert c.get("/openapi.json").status_code == 200
