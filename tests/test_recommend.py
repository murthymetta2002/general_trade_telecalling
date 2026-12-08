import pytest

from gtt.brain.recommend import due_ratio, find_alternative, recommend
from gtt.data.repo import Repo


@pytest.fixture()
def repo(db_path):
    return Repo(db_path)


def callable_ids(repo):
    return [r.retailer_id for r in repo.list_retailers() if not repo.get_preferences(r.retailer_id).do_not_call]


def test_never_recommends_out_of_stock(repo):
    ids = callable_ids(repo)
    assert len(ids) == 97
    for rid in ids:
        rs = recommend(repo, rid)
        assert rs.items, rid
        for it in rs.items:
            assert repo.get_stock(rid, it.sku_id).available_units > 0
        for alt in rs.out_of_stock_usual:
            assert repo.get_stock(rid, alt.for_sku_id).available_units == 0
            if alt.sku_id:
                assert repo.get_stock(rid, alt.sku_id).available_units > 0


def test_r003_hand_checked(repo):
    # R003 (D001): P010 last 7, avg 10, 33 days -> cover 21 d, ratio 1.571, score 1.571*10*280
    rs = recommend(repo, "R003")
    assert [i.sku_id for i in rs.items] == ["P010", "P009", "P001"]
    top = rs.items[0]
    assert top.due_ratio == pytest.approx(33 / 21, abs=1e-3)
    assert top.score == pytest.approx(33 / 21 * 10 * 280, abs=2)  # ratio rounded to 3 dp
    assert "DUE_BY_CYCLE" in top.reason_codes
    assert "DISTRIBUTOR_LOW_STOCK" in rs.items[1].reason_codes  # D001/P009 = 13 units, Low stock


def test_r011_out_of_stock_alternatives_prefer_same_product(repo):
    rs = recommend(repo, "R011")  # D002: P009 Oats 500 g and P017 Nihar 200 ml are out of stock
    alts = {a.for_sku_id: a.sku_id for a in rs.out_of_stock_usual}
    assert alts == {"P009": "P010", "P017": "P018"}


def test_alternative_none_when_nothing_in_stock(repo):
    # D001 has P012 Livon 100 ml out of stock; P013 Livon 50 ml in stock -> alternative exists
    p012 = repo.get_product("P012")
    assert find_alternative(repo, "R003", p012)[0].sku_id == "P013"
    assert find_alternative(repo, "R003", p012, exclude={"P013"}) is None


def test_shelf_low_boost_promotes_item(repo):
    base = recommend(repo, "R003", top_n=10)
    last = base.items[-1].sku_id
    boosted = recommend(repo, "R003", top_n=10, shelf_low={last})
    item = next(i for i in boosted.items if i.sku_id == last)
    assert "RETAILER_SAYS_LOW" in item.reason_codes
    assert boosted.items.index(item) <= base.items.index(next(i for i in base.items if i.sku_id == last))


def test_due_ratio_formula(repo):
    h = next(x for x in repo.get_history("R001") if x.sku_id == "P007")  # last 6, avg 6, 9 days
    assert due_ratio(h) == pytest.approx(9 / 30, abs=1e-3)
