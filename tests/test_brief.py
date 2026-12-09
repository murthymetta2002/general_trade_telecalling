import shutil

import pytest

from gtt.brain.brief import address_as, brief_json, build_brief
from gtt.data.load import connect
from gtt.data.repo import Repo
from gtt.store import Event, Store


@pytest.fixture()
def repo(db_path):
    return Repo(db_path)


def test_public_view_has_no_history(repo):  # CS15
    b = build_brief(repo, "R003", "public")
    text = brief_json(b)
    assert b.due_items is None and b.unavailable_usual_items is None and b.cross_sell_after_core_order is None
    for sku in [h.sku_id for h in repo.get_history("R003")]:
        assert sku not in text
    assert set(b.model_dump(exclude_none=True)) == {"view", "retailer_id", "retailer_name", "address_as", "language"}


def test_full_view_snapshot_r003(repo):
    b = build_brief(repo, "R003", "full")
    assert [d.sku_id for d in b.due_items] == ["P010", "P009", "P001"]
    p010 = b.due_items[0]
    assert (p010.last_qty, p010.suggested_qty) == (7, 4)
    assert b.language == "Hindi" and b.address_as == "Friends Provisions ji"


def test_full_view_r011_has_unavailable_items(repo):
    b = build_brief(repo, "R011", "full")
    assert {u["sku_id"]: u["alternative_sku_id"] for u in b.unavailable_usual_items} == {"P009": "P010", "P017": "P018"}


def test_size_budget_all_retailers(repo):
    for r in repo.list_retailers():
        assert len(brief_json(build_brief(repo, r.retailer_id, "full"))) < 6000  # ~1,500 tokens


def test_only_requested_retailer(repo, db_path, tmp_path):
    p = tmp_path / "b.db"
    shutil.copy(db_path, p)
    c = connect(p)
    store = Store(c)
    store.add_event(Event(retailer_id="R005", type="COMPLAINT", summary="R005 issue"))
    store.add_event(Event(retailer_id="R003", type="COMPLAINT", summary="R003 issue"))
    text = brief_json(build_brief(Repo(conn=c), "R003", "full", store))
    assert "R003 issue" in text and "R005" not in text
    others = {r.retailer_name for r in repo.list_retailers() if r.retailer_id != "R003"}
    assert not any(name in text for name in others if name != "Friends Provisions")


@pytest.mark.parametrize("name,expected", [("Sharma Traders", "Sharma ji"),
                                           ("Modern Kirana Store", "Modern Kirana Store ji"),
                                           ("Anand Traders", "Anand ji")])
def test_address_as(name, expected):
    assert address_as(name) == expected
