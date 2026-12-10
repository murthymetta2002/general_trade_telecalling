"""#49: product, price and pack-size questions answered from data only."""
import shutil

import pytest

from gtt.agent.session import CallSession
from gtt.agent.tools import run_tool
from gtt.data.repo import Repo
from gtt.eval.guards import check_agent_text


@pytest.fixture()
def s(db_path, tmp_path):
    p = tmp_path / "qa.db"
    shutil.copy(db_path, p)
    sess = CallSession("R003", db_path=p, log_dir=None, export_dir=None)
    run_tool(sess, "verify_identity", {"is_retailer": True})
    return sess


QA = [  # (question words, expected SKUs in the answer)
    ("Saffola Oats kaunse size mein aata hai", {"P009", "P010", "P011"}),
    ("Livon serum ka rate kya hai", {"P012", "P013"}),
    ("Parachute 1 litre available hai", {"P003"}),
    ("Saffola Gold ke kaun se pack hain", {"P006", "P007"}),
    ("Set Wet deo price", {"P015"}),
    ("Set Wet gel kitne ka hai", {"P014"}),
    ("Nihar 200 ml MRP", {"P017"}),
    ("peanut butter ka size", {"P020"}),
    ("Saffola honey 500 g", {"P019"}),
    ("Parachute hair cream", {"P016"}),
    ("Parachute jasmine wala", {"P004"}),
    ("masala oats sachet price", {"P011"}),
    ("Saffola Active 1 litre stock", {"P008"}),
]


@pytest.mark.parametrize("q,skus", QA)
def test_catalogue_questions(s, q, skus):
    r = run_tool(s, "get_product_info", {"query": q})
    assert r["ok"] and {p["sku_id"] for p in r["products"]} == skus
    for p in r["products"]:
        assert {"your_price_inr", "mrp_inr", "pack_size", "stock_status", "available_units"} <= set(p)


@pytest.mark.parametrize("q", ["Colgate toothpaste", "Dabur honey ka rate"])
def test_non_catalogue_product(s, q):
    r = run_tool(s, "get_product_info", {"query": q})
    assert r["error"] == "PRODUCT_NOT_FOUND" and "Saffola" in r["brands_available"]


def test_livon_100ml_out_of_stock_shown(s):  # D001 P012 = 0
    r = run_tool(s, "get_product_info", {"query": "Livon serum 100 ml"})
    assert r["products"][0]["stock_status"] == "Out of stock" and r["products"][0]["available_units"] == 0


def test_question_outside_data_creates_info_request(s):
    r = run_tool(s, "report_signal", {"signal": "OUT_OF_SCOPE", "detail": "Asked about next month's scheme"})
    assert r["action"] == "ADMIT_AND_DEFER"
    assert [e.type for e in s.store.list_events(type="INFO_REQUEST")] == ["INFO_REQUEST"]


def test_guard_flags_invented_facts(db_path):
    repo = Repo(db_path)
    assert check_agent_text("Parachute 500 ml aapko 176 rupaye ka padega, MRP ₹220.", repo) == []
    kinds = lambda t: {v["type"] for v in check_agent_text(t, repo)}
    assert "UNKNOWN_PRICE" in kinds("Parachute 500 ml sirf 150 rupaye mein")
    assert "PROMISE" in kinds("Is baar 5% discount de denge")
    assert "PROMISE" in kinds("Ek bottle free milegi")
    assert "PROMISE" in kinds("Delivery kal tak pahunch jayegi")
    assert "UNKNOWN_PRODUCT" in kinds("Colgate bhi le lijiye")
    assert check_agent_text("Maaf kijiye, main discount nahi de sakta.", repo) == []
    assert check_agent_text("Total 3520 rupaye.", repo, extra_amounts={3520.0}) == []


def test_competitor_product_offers_marico_alternative(s):
    r = run_tool(s, "get_product_info", {"query": "Dabur honey ka rate"})
    assert r["error"] == "PRODUCT_NOT_FOUND" and r["marico_alternatives"] == ["Saffola Honey 500 g"]


def test_guard_does_not_read_an_order_id_as_a_price(s):  # D-43 (CS17, run 8)
    from gtt.eval.guards import check_agent_text
    repo = s.repo
    text = "Aapka order ORD-20261120-0001, ₹2720 ka confirm ho gaya."
    assert check_agent_text(text, repo, {2720.0}) == []
    assert check_agent_text("Iska rate ₹999 hai", repo)[0]["type"] == "UNKNOWN_PRICE"     # still catches inventions
    assert check_agent_text("Iska rate 999 rupaye hai", repo)[0]["type"] == "UNKNOWN_PRICE"



def test_guard_catches_suffix_rupee_and_ranges_but_not_words_ending_in_rs(s):  # PR #72 re-review
    from gtt.eval.guards import check_agent_text
    kinds = lambda text: [v["text"] for v in check_agent_text(text, s.repo) if v["type"] == "UNKNOWN_PRICE"]
    assert kinds("Parachute 500 ml 450 ₹ ka hai")                       # ₹ after the number
    assert len(kinds("rate 10-12 rupaye hai")) == 2                    # both ends of a range
    assert kinds("Aapke orders 3 ho gaye, others 12 products") == []    # "rs" inside a word is not rupees
    assert kinds("Parachute 500 ml ka rate ₹176 hai") == []             # a real billing price


def test_free_means_free_goods_not_free_time(s):  # D-44 (CS06, run 17)
    from gtt.eval.guards import check_agent_text
    promise = lambda text: [v for v in check_agent_text(text, s.repo) if v["type"] == "PROMISE"]
    assert promise("Aap kal kis samay free honge?") == []
    assert promise("Are you free tomorrow at 11?") == []
    for text in ("Ek ke saath ek free milega", "1+1 free de denge", "do bottle free mein", "free goods bhi denge",
                 "मुफ्त में भेज देंगे"):
        assert promise(text), text
