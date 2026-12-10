import pytest

from gtt.data.repo import Repo
from gtt.orders.understand import interpret


@pytest.fixture(scope="module")
def repo(db_path):
    return Repo(db_path)


# (utterance, expected status, expected sku or None, expected qty or None)
CASES = [
    # plain English
    ("15 Parachute 500 ml", "OK", "P001", 15),
    ("Parachute coconut oil 200 ml 10 pieces", "OK", "P002", 10),
    ("send 20 bottles of Parachute 1 litre", "OK", "P003", 20),
    ("Livon serum 100 ml, 6 pieces", "OK", "P012", 6),
    ("Set Wet gel 4", "OK", "P014", 4),
    ("two Set Wet deodorant", "OK", "P015", 2),
    ("Saffola honey twelve", "OK", "P019", 12),
    ("peanut butter 3", "OK", "P020", 3),
    ("one dozen Saffola masala oats", "OK", "P011", 12),
    ("half dozen Livon 50 ml", "OK", "P013", 6),
    ("Parachute hair cream five pieces", "OK", "P016", 5),
    ("Saffola Active 1 litre 8", "OK", "P008", 8),
    ("Nihar 500 ml 7", "OK", "P018", 7),
    # Hinglish / Hindi romanised
    ("Parachute 500 ml ke pandrah de dijiye", "OK", "P001", 15),
    ("200 ml wali Parachute ke das", "OK", "P002", 10),
    ("ek darjan Parachute 200 ml", "OK", "P002", 12),
    ("do darjan Nihar 200 ml", "OK", "P017", 24),
    ("aadha darjan Saffola honey", "OK", "P019", 6),
    ("dedh darjan Set Wet gel", "OK", "P014", 18),
    ("Saffola Gold ke 10 litre bhej dena", "OK", "P006", 10),
    ("10 litre Saffola Gold", "OK", "P006", 10),
    ("Saffola 5 litre wala 2", "OK", "P007", 2),
    ("Saffola oats aadha kilo wala teen", "OK", "P009", 3),
    ("Saffola oats 1 kg char packet", "OK", "P010", 4),
    ("nariyal tel Parachute 500 ml baarah", "OK", "P001", 12),
    ("Parachute jasmine 200 ml saat", "OK", "P004", 7),
    ("aloe vera wala Parachute chhe", "OK", "P005", 6),
    ("Parachute 500 ml pichhli baar jitna", "OK", "P001", None),  # same as last -> history qty (checked below)
    # Devanagari
    ("पैराशूट 500 ml पंद्रह", "OK", "P001", 15),
    ("सफोला गोल्ड gold १० litre", "OK", "P006", 10),
    # clarification: containers (CS07)
    ("Parachute 500 ml 10 boxes", "UNIT_NEEDS_CLARIFICATION", "P001", 10),
    ("Saffola honey ek peti", "UNIT_NEEDS_CLARIFICATION", "P019", 1),
    ("2 cartons of Livon serum 100 ml", "UNIT_NEEDS_CLARIFICATION", "P012", 2),
    ("Set Wet deo 3 dabba", "UNIT_NEEDS_CLARIFICATION", "P015", 3),
    # clarification: vague quantity (CS11)
    ("send a few more than last time of Parachute 500 ml", "QUANTITY_NEEDS_CLARIFICATION", "P001", None),
    ("Parachute 200 ml thoda zyada bhej do", "QUANTITY_NEEDS_CLARIFICATION", "P002", None),
    ("kuch Saffola honey", "QUANTITY_NEEDS_CLARIFICATION", "P019", None),
    # clarification: ambiguous SKU (CS12)
    ("Parachute small bottle 10", "AMBIGUOUS_SKU", None, 10),
    ("Parachute chhoti bottle", "AMBIGUOUS_SKU", None, None),
    ("Saffola Gold 6", "AMBIGUOUS_SKU", None, 6),
    ("Livon serum 5", "AMBIGUOUS_SKU", None, 5),
    ("Saffola oats 4", "AMBIGUOUS_SKU", None, 4),
    ("coconut oil 200 ml 5", "AMBIGUOUS_SKU", None, 5),
    # missing / unknown
    ("Parachute 500 ml", "QUANTITY_MISSING", "P001", None),
    ("Colgate 10", "PRODUCT_NOT_FOUND", None, 10),
]


@pytest.mark.parametrize("text,status,sku,qty", CASES)
def test_interpret_table(repo, text, status, sku, qty):
    line = interpret(text, repo, "R003")[0]
    assert line.status == status, (text, line)
    if sku:
        assert line.sku_id == sku, (text, line)
    if qty is not None:
        assert line.qty == qty, (text, line)
    if status != "OK":
        assert line.question


def test_case_count():
    assert len(CASES) >= 40


def test_same_as_last_uses_history(repo):
    line = interpret("Parachute 500 ml pichhli baar jitna", repo, "R003")[0]
    last = next(h.last_qty for h in repo.get_history("R003") if h.sku_id == "P001")
    assert line.qty == last


def test_multi_item_sentence_inherits_product(repo):  # brief's sample dialogue
    lines = interpret("500 ml ke 15 aur 200 ml ke 10", repo, "R003", context="Parachute")
    assert [(l.sku_id, l.qty) for l in lines] == [("P001", 15), ("P002", 10)]


def test_ambiguous_candidates_list_history_first(repo):
    line = interpret("Saffola Gold 6", repo, "R001")[0]  # R001 buys the 5 L pack
    assert {c.sku_id for c in line.candidates} == {"P006", "P007"}
    assert line.candidates[0].sku_id == "P007" and line.candidates[0].bought_before


def test_boxes_never_produce_order_quantity(repo):
    for t in ["10 boxes Parachute 500 ml", "Parachute 500 ml 2 box", "ek carton Saffola honey"]:
        assert interpret(t, repo, "R003")[0].status == "UNIT_NEEDS_CLARIFICATION"


def test_unknown_product_does_not_inherit_earlier_product(repo):
    line = interpret("Colgate 2", repo, "R003", context="Parachute 500 ml 12")[0]
    assert line.status == "PRODUCT_NOT_FOUND" and line.sku_id is None


@pytest.mark.parametrize("text", ["20", "200 ml ke 10", "do aur"])
def test_bare_quantity_still_inherits_context(repo, text):
    assert interpret(text, repo, "R003", context="Parachute")[0].status != "PRODUCT_NOT_FOUND"


def test_devanagari_do_is_two_unless_it_follows_a_verb(repo):
    assert interpret("पैराशूट 500 ml के दो", repo, "R003")[0].qty == 2
    assert interpret("पैराशूट 500 ml के 12 भेज दो", repo, "R003")[0].qty == 12


def test_pack_size_wala_count_is_a_count_of_packs(repo):  # CS13: the LLM misread this, the parser must not
    line = interpret("Saffola Gold 5 litre wala 10 bhej do", repo, "R003")[0]
    assert (line.sku_id, line.qty) == ("P007", 10)
    line = interpret("10 litre Saffola Gold", repo, "R003")[0]   # README rule: litres of Saffola Gold = 1 L packs
    assert (line.sku_id, line.qty) == ("P006", 10)
