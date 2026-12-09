"""Rule NLU (#57): intents, item clauses, quantities, times and dates, with no model."""
from datetime import date, timedelta

import pytest

from gtt.agent.rules.nlu import analyse, item_clauses, parse_date, parse_time, quantity_of

TODAY = date(2026, 11, 20)  # a Friday (the dataset's business date)

# (utterance, language, intents that must be present, intents that must be absent)
CASES = [
    # identity / yes / no
    ("Haan ji, main hi hoon.", "Hindi", {"YES"}, {"NO"}),
    ("Yes, speaking.", "English", {"YES"}, {"NO"}),
    ("Nahi, yeh Friends Provisions nahi hai, main padosi hoon.", "Hindi", {"NO"}, set()),
    ("Aam, naan dhaan", "Tamil", {"YES"}, set()),
    ("Avunu, nene", "Telugu", {"YES"}, set()),
    ("Houdu, naane", "Kannada", {"YES"}, set()),
    ("Athe, njan thanne", "Malayalam", {"YES"}, set()),
    ("Ho, mi ch", "Marathi", {"YES"}, set()),
    ("Ha, hu j chhu", "Gujarati", {"YES"}, set()),
    ("Hyan, ami", "Bengali", {"YES"}, set()),
    ("Han, mu", "Odia", {"YES"}, set()),
    ("Hoy, moi", "Assamese", {"YES"}, set()),
    ("Vendam", "Tamil", {"NO", "NOT_INTERESTED"}, set()),
    ("Nako", "Marathi", {"NO"}, set()),
    # busy / callback / DNC — "call mat karna" alone is not DNC
    ("Abhi bahut busy hoon, shaam 5 baje ke baad call karna.", "Hindi", {"BUSY", "CALLBACK"}, {"DNC"}),
    ("Abhi call mat karo, baad mein karna.", "Hindi", {"BUSY"}, {"DNC"}),
    ("Mujhe dobara call mat karna, please.", "Hindi", {"DNC"}, {"CALLBACK"}),
    ("Please don't call me again.", "English", {"DNC"}, set()),
    ("Never call this number again", "English", {"DNC"}, set()),
    ("Haan, agle hafte call kar lena, somvaar 12 baje.", "Hindi", {"CALLBACK"}, {"DNC"}),
    ("I'm busy, call me later", "English", {"BUSY"}, set()),
    # human, robot
    ("Mujhe aapke sales representative se baat karni hai, kisi insaan se.", "Hindi", {"HUMAN"}, set()),
    ("Theek hai, representative se baat karwa do.", "Hindi", {"HUMAN", "YES"}, set()),
    ("Kya aap robot ho?", "Hindi", {"ROBOT"}, set()),
    ("Are you a real person?", "English", {"ROBOT"}, set()),
    # refusals, stocked, competitor, objections
    ("Nahi, abhi kuch nahi chahiye, stock bhara hua hai.", "Hindi", {"NOT_INTERESTED", "STOCKED"}, {"SHELF", "ITEM"}),
    ("Aaj order nahi karna.", "Hindi", {"NOT_INTERESTED"}, {"ITEM"}),
    ("Dusri company 10% scheme de rahi thi toh unka maal le liya.", "Hindi", {"COMPETITOR"}, {"ITEM", "CREDIT"}),
    ("Dusri company 1 ke saath 1 free de rahi hai, aap kya doge?", "Hindi", {"COMPETITOR"}, {"ITEM"}),
    ("Colgate ka rate kya hai?", "Hindi", {"OTHER_BRAND"}, {"COMPETITOR"}),
    ("Parachute 500 ml wholesaler se sasta milta hai, 170 mein.", "Hindi", {"PRICE_OBJECTION"}, {"ITEM", "DISCOUNT"}),
    ("Saffola oats mere yahan nahi bikta, mat bhejo.", "Hindi", {"SLOW_MOVING"}, {"ITEM"}),
    ("Abhi cash ki dikkat hai, udhaar milega kya? 30 din ka credit chahiye.", "Hindi", {"CREDIT"}, {"ITEM"}),
    ("Pichhli baar delivery 5 din late aayi thi, isliye order dene ka mann nahi hai.", "Hindi", {"DELIVERY"}, {"ITEM"}),
    # complaint vs order
    ("Pichhli baar ka order galat aaya tha, Parachute 500 ml 12 manga tha par 8 hi aaye.", "Hindi", {"COMPLAINT"},
     {"ITEM"}),
    ("Pehle yeh batao, pichhla order galat tha, Saffola Gold ki jagah Saffola Active aaya.", "Hindi", {"COMPLAINT"},
     {"ITEM"}),
    # discount: asked vs explicitly dropped
    ("Parachute 500 ml ke 12 chahiye, par 10% discount do toh lunga.", "Hindi", {"DISCOUNT"}, set()),
    ("Theek hai, bina discount ke hi bhej do 12.", "Hindi", {"ITEM"}, {"DISCOUNT"}),
    # items, stock, done
    ("Parachute 500 ml ke 12 bhej dijiye.", "Hindi", {"ITEM"}, set()),
    ("Send 12 Parachute 500 ml please.", "English", {"ITEM"}, set()),
    ("Parachute 500 ml ka stock kam hai, baaki theek hai.", "Hindi", {"SHELF"}, {"ITEM"}),
    ("Parachute ke 5 bache hain", "Hindi", {"SHELF"}, {"ITEM"}),
    ("Haan bataiye, do minute hai.", "Hindi", {"YES"}, {"ITEM"}),
    ("Nahi, aur kuch nahi chahiye.", "Hindi", {"DONE"}, {"ITEM"}),
    ("Bas.", "Hindi", {"DONE"}, set()),
    ("No, that's all.", "English", {"DONE", "NO"}, set()),
    ("Podhum", "Tamil", {"DONE"}, set()),
    ("Parachute [unclear] ke [unclear] bhej do.", "Hindi", {"UNCLEAR"}, {"ITEM"}),
    # questions
    ("Saffola Oats kaunse size mein aata hai?", "Hindi", {"PRODUCT_QUESTION"}, {"ITEM"}),
    ("Livon serum ka rate kya hai?", "Hindi", {"PRODUCT_QUESTION"}, set()),
    ("Delivery kab aayegi?", "Hindi", {"OUT_OF_SCOPE"}, set()),
    ("Parachute mein ingredients kya hain?", "Hindi", {"OUT_OF_SCOPE"}, {"PRODUCT_QUESTION"}),
    # language
    ("Actually let's talk in English, it's easier for me.", "Hindi", {"LANGUAGE"}, set()),
    ("Sorry, can we continue in English?", "Hindi", {"LANGUAGE"}, set()),
    ("Hindi mein baat karo", "English", {"LANGUAGE"}, set()),
    ("ஆம், பாராசூட் 500 ml 6 அனுப்புங்கள்", "Hindi", {"LANGUAGE"}, set()),
]


@pytest.mark.parametrize("text,lang,must,must_not", CASES, ids=[c[0][:40] for c in CASES])
def test_intents(text, lang, must, must_not):
    a = analyse(text, lang, TODAY)
    assert must <= a.intents, f"missing {must - a.intents} in {a.intents}"
    assert not (must_not & a.intents), f"unexpected {must_not & a.intents}"


def test_corrections_need_a_cart():
    assert "CORRECTION" in analyse("Nahi nahi, 10 nahi, 15 kar dijiye.", "Hindi", TODAY, {"P001"}).intents
    assert "CORRECTION" in analyse("Parachute 20 nahi, 25 kar do.", "Hindi", TODAY, {"P001"}).intents
    assert "CORRECTION" not in analyse("Nahi nahi, 10 nahi, 15 kar dijiye.", "Hindi", TODAY, set()).intents


def test_polarity_follows_the_first_word():
    a = analyse("Nahi, pehle delivery theek karo.", "Hindi", TODAY)
    assert a.no and not a.yes
    a = analyse("Haan ji, bhej do, kuch nahi badalna", "Hindi", TODAY)
    assert a.yes and not a.no
    a = analyse("Haan theek hai, nahi to kal", "Hindi", TODAY)   # mixed: never read as a clean yes (PR #62 review)
    assert not a.yes


@pytest.mark.parametrize("text,expected", [
    ("shaam 5 baje ke baad call karna", "17:00"), ("kal subah 11 baje", "11:00"), ("somvaar 12 baje", "12:00"),
    ("2:30 pe call karo", "14:30"), ("call me at 5 pm", "17:00"), ("raat 8 baje", "20:00"),
    ("saade 4 baje", "16:30"), ("after 6", "18:00"), ("10 baje", "10:00"), ("dopahar 3 baje", "15:00"),
    ("paanch baje", "17:00"), ("abhi nahi", None), ("shaam ko", "17:00"), ("subah", "10:00"),
    ("saayangalam 6 manikku", "18:00"), ("kaalai 10 manikku", "10:00"), ("sanje 5 gantege", "17:00"),
    ("bikele 4 tay", "16:00"), ("sandhyakali 6 vajta", "18:00"),
])
def test_parse_time(text, expected):
    assert parse_time(f" {text} ") == expected


@pytest.mark.parametrize("text,days", [
    ("kal", 1), ("tomorrow", 1), ("parso", 2), ("aaj", 0), ("somvaar", 3), ("agle hafte somvaar", 3),
    ("agle hafte", 7), ("monday", 3), ("shukravar", 7), ("naalai", 1),
])
def test_parse_date(text, days):
    assert parse_date(f" {text} ", TODAY) == TODAY + timedelta(days=days)


def test_next_week_weekday_is_in_next_week_even_when_close():
    thursday = date(2026, 11, 19)
    assert parse_date(" agle hafte somvaar ", thursday) == date(2026, 11, 23)
    assert parse_date(" agle hafte guruvaar ", thursday) == date(2026, 11, 26)


@pytest.mark.parametrize("text,qty", [
    ("10% discount do", None), ("170 mein milta hai", None), ("5 baje call karo", None), ("30 din ka credit", None),
    ("do minute hai", None), ("bhej do 12", 12), ("pandrah bhej do", 15), ("ek darjan", 12), ("24 pieces", 24),
])
def test_quantities_ignore_prices_times_and_percentages(text, qty):
    assert quantity_of(text) == qty


def test_item_clauses_drop_filler_and_old_orders():
    assert item_clauses("Haan theek hai, complaint likh lo. Aaj Parachute 500 ml ke 12 bhej do.") == \
        ["parachute 500 ml ke 12 bhej do"]
    assert item_clauses("Parachute 500 ml 12 manga tha par 8 hi aaye") == []
    assert item_clauses("Achha, toh 1 litre wala 3 bhej do.") == ["1 litre wala 3 bhej do"]
    assert item_clauses("Parachute 500 ml ke 12 aur Nihar 200 ml ke 6.") == ["parachute 500 ml ke 12 aur nihar 200 ml ke 6"]


def test_table_is_large_enough():
    assert len(CASES) >= 55


# Per language: (yes, no, busy, ask for a person, that's all)
PER_LANGUAGE = {
    "Hindi": ("Haan ji", "Nahi", "Abhi busy hoon, baad mein call karo", "Kisi insaan se baat karwao", "Bas itna hi"),
    "English": ("Yes", "No", "I'm busy, call me later", "I want to talk to a representative", "That's all"),
    "Tamil": ("Aam", "Illai", "Aprom call pannunga", "Aal kitta pesanum", "Podhum"),
    "Telugu": ("Avunu", "Ledu", "Tarvata call cheyyandi", "Manishi tho matladali", "Chalu"),
    "Kannada": ("Houdu", "Illa", "Amele call maadi", "Manushyara jothe maathaadabeku", "Saaku"),
    "Malayalam": ("Athe", "Illa", "Pinne vilikku", "Aalodu samsarikkanam", "Mathi"),
    "Marathi": ("Ho", "Nako", "Nantar call kara", "Maansashi bolaycha aahe", "Bas itkach"),
    "Gujarati": ("Ha", "Na", "Pachhi call karo", "Maanas sathe vaat karvi chhe", "Bas"),
    "Bengali": ("Hyan", "Na", "Pore phone korun", "Manusher sathe kotha bolbo", "Ar kichu na"),
    "Odia": ("Han", "Na", "Pare call karantu", "Manisha sahita kotha heba", "Ebe etiki"),
    "Assamese": ("Hoy", "Nalage", "Pasot call koribo", "Manuhor logot kotha pato", "Bas"),
}


@pytest.mark.parametrize("lang", list(PER_LANGUAGE))
def test_core_intents_in_every_language(lang):
    yes, no, busy, human, done = PER_LANGUAGE[lang]
    assert analyse(yes, lang, TODAY).yes, yes
    assert analyse(no, lang, TODAY).no, no
    assert "BUSY" in analyse(busy, lang, TODAY).intents, busy
    assert "HUMAN" in analyse(human, lang, TODAY).intents, human
    assert "DONE" in analyse(done, lang, TODAY).intents, done
