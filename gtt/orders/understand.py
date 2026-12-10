"""Understand products, quantities and units the way retailers say them (#20).

`interpret(text, repo, retailer_id, context=...)` turns a phrase such as
  "500 ml ke 15 aur 200 ml ke 10", "ek darjan Parachute chhoti bottle", "10 litre Saffola Gold"
into order lines, or into a clarification request. It never guesses:
  - container units (box, peti, carton...) -> UNIT_NEEDS_CLARIFICATION (no conversion in the data, CS07)
  - vague amounts ("a few more", "thoda zyada")  -> QUANTITY_NEEDS_CLARIFICATION (CS11)
  - several SKUs match ("Parachute small bottle") -> AMBIGUOUS_SKU with candidates (CS12)
Rules from the README: Saffola Gold is sold as 1-litre packs, so "10 litre Saffola Gold" = 10 x P006.
The LLM passes the retailer's words to tools; this module does the resolution deterministically.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel

from gtt.data.repo import Product, Repo
from gtt.orders.validation import CONTAINER_WORDS

# ---------------------------------------------------------------- numbers
NUMBER_WORDS = {
    # English
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "twenty five": 25, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "hundred": 100, "a hundred": 100,
    # Hindi / Hinglish (romanised)
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "chhah": 6,
    "che": 6, "chah": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "dosh": 10, "doshta": 10, "doshota": 10, "pathu": 10, "patthu": 10, "gyarah": 11, "barah": 12, "baarah": 12,
    "terah": 13, "chaudah": 14, "pandrah": 15, "pandhrah": 15, "solah": 16, "satrah": 17, "atharah": 18,
    "unnis": 19, "unees": 19, "bees": 20, "pachchis": 25, "pachees": 25, "tees": 30, "chalis": 40,
    "chaalis": 40, "pachas": 50, "pachaas": 50, "sau": 100,
    # 21-48 and round tens, as LLMs and STT write them ("chaubees" = 24, found in the DeepSeek run, CS07)
    "ikkis": 21, "ikkees": 21, "bais": 22, "baais": 22, "teis": 23, "chaubees": 24, "chaubis": 24,
    "chaubbis": 24, "chhabbis": 26, "chhabbees": 26, "sattais": 27, "sattaees": 27, "atthais": 28, "atthaees": 28,
    "untis": 29, "untees": 29, "battis": 32, "battees": 32, "chhattis": 36, "chhattees": 36, "chalees": 40,
    "adtalis": 48, "adtaalees": 48, "saath": 60, "sattar": 70, "assi": 80, "nabbe": 90,
    # Hindi (Devanagari), as returned by Indic STT
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6, "सात": 7, "आठ": 8,
    "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "पंद्रह": 15, "पन्द्रह": 15, "बीस": 20, "पच्चीस": 25,
    "तीस": 30, "पचास": 50, "सौ": 100,
}
DOZEN = {"dozen", "darjan", "darzan", "दर्जन"}
HALF = {"half", "aadha", "adha", "आधा"}
ONE_AND_HALF = {"dedh", "डेढ़"}
VAGUE = ["few", "some", "a bit", "thoda", "thodi", "thode", "kuch", "zyada", "jyada", "more than last",
         "a little", "kam", "bahut", "lots", "bit more", "थोड़ा", "कुछ", "ज़्यादा", "ज्यादा"]
SAME_AS_LAST = ["same as last", "pichhli baar jitna", "pichli baar jitna", "utna hi", "same quantity",
                "wahi quantity", "last time jitna", "पिछली बार जितना"]
DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# ---------------------------------------------------------------- products
BRAND_ALIASES = {
    "Parachute": ["parachute", "parashoot", "parasuit", "parasut", "parashut", "parachoot", "पैराशूट"],
    "Saffola": ["saffola", "safola", "सफोला"],
    "Livon": ["livon", "लिवॉन"],
    "Set Wet": ["set wet", "setwet", "सेट वेट"],
    "Nihar": ["nihar", "निहार"],
}
# keyword -> product names it points to
PRODUCT_KEYWORDS = {
    "coconut oil": ["Parachute Coconut Oil", "Nihar Naturals Coconut Oil"],
    "nariyal": ["Parachute Coconut Oil", "Nihar Naturals Coconut Oil"],
    "नारियल": ["Parachute Coconut Oil", "Nihar Naturals Coconut Oil"],
    "jasmine": ["Parachute Advansed Jasmine"], "aloe": ["Parachute Advansed Aloe Vera"],
    "advansed": ["Parachute Advansed Jasmine", "Parachute Advansed Aloe Vera"],
    "advanced": ["Parachute Advansed Jasmine", "Parachute Advansed Aloe Vera"],
    "hair cream": ["Parachute Hair Cream"], "cream": ["Parachute Hair Cream"],
    "gold": ["Saffola Gold"], "active": ["Saffola Active"],
    "masala oats": ["Saffola Masala Oats"], "masala": ["Saffola Masala Oats"],
    "oats": ["Saffola Oats", "Saffola Masala Oats"],
    "honey": ["Saffola Honey"], "shahad": ["Saffola Honey"], "शहद": ["Saffola Honey"],
    "peanut": ["Saffola Peanut Butter"], "butter": ["Saffola Peanut Butter"],
    "serum": ["Livon Serum"], "gel": ["Set Wet Hair Gel"],
    "deo": ["Set Wet Deodorant"], "deodorant": ["Set Wet Deodorant"],
    "naturals": ["Nihar Naturals Coconut Oil"],
}
SIZE_PATTERNS = [  # (regex, canonical pack size)
    (r"\b(?:5|paanch|panch|five)\s*(?:l|ltr|litre|liter)s?\s*(?:wala|wali|wale|pack|can|tin|jar)\b", "5 litre"),
    (r"\b(?:1|ek|one)\s*(?:l|ltr|litre|liter)\s*(?:wala|wali|wale|pack|bottle)\b", "1 litre"),
    (r"\b(?:aadha|adha|half)\s*(?:litre|liter|ltr|l)\b", "500 ml"),
    (r"\b500\s*ml\b", "500 ml"), (r"\b200\s*ml\b", "200 ml"), (r"\b100\s*ml\b", "100 ml"),
    (r"\b150\s*ml\b", "150 ml"), (r"\b50\s*ml\b", "50 ml"), (r"\b250\s*(?:g|gm|gram|grams)\b", "250 g"),
    (r"\b500\s*(?:g|gm|gram|grams)\b", "500 g"), (r"\b100\s*(?:g|gm|gram|grams)\b", "100 g"),
    (r"\b340\s*(?:g|gm|gram|grams)\b", "340 g"), (r"\b40\s*(?:g|gm|gram|grams)\b", "40 g"),
    (r"\b(?:1|ek|one)\s*(?:kg|kilo)\b", "1 kg"), (r"\b(?:aadha|adha|half)\s*(?:kg|kilo)\b", "500 g"),
    (r"(?<!\d)(?:1|ek|one)\s*(?:l|ltr|litre|liter)\b", "1 litre"),  # a catalogue pack size, never a quantity
    (r"(?<!\d)5\s*(?:l|ltr|litre|liter)\b", "5 litre"),             # "5 litre" = the 5 L pack; quantity is asked
]
# A bare brand ("Parachute 200 ml") means the brand's core product, not its variants.
BRAND_DEFAULT_PRODUCT = {"Parachute": "Parachute Coconut Oil", "Nihar": "Nihar Naturals Coconut Oil",
                         "Livon": "Livon Serum"}
SIZE_DESCRIPTORS = ["chhoti", "chhota", "choti", "chota", "small", "badi", "bada", "big", "large", "medium",
                    "छोटी", "बड़ी"]
UNIT_WORDS = {"piece", "pieces", "pc", "pcs", "nag", "bottle", "bottles", "packet", "packets", "pack", "packs",
              "unit", "units", "jar", "jars", "tube", "tubes", "can", "cans", "tin", "tins", "sachet", "sachets",
              "pouch", "pouches", "litre", "litres", "liter", "liters", "ltr", "l"} | CONTAINER_WORDS

Status = Literal["OK", "AMBIGUOUS_SKU", "PRODUCT_NOT_FOUND", "QUANTITY_MISSING",
                 "QUANTITY_NEEDS_CLARIFICATION", "UNIT_NEEDS_CLARIFICATION"]


class Candidate(BaseModel):
    sku_id: str
    display_name: str
    bought_before: bool = False


class Line(BaseModel):
    status: Status
    text: str
    sku_id: str | None = None
    display_name: str | None = None
    qty: int | None = None
    unit: str | None = None
    candidates: list[Candidate] = []
    question: str | None = None
    notes: list[str] = []


# ---------------------------------------------------------------- helpers
# Pack sizes as people say them and as STT writes them in translit mode (voice, D-50): "five hundred ml",
# "paanch sau ml", Bengali "paanchsho ml", Tamil "ainooru ml" -> "500 ml". Only before a unit, so "sau" alone stays
# a quantity (100).
SPOKEN_UNITS = [(r"\b(?:millilitres?|milliliters?|mili ?litre|ml\.)", "ml"), (r"\bgrams?\b", "g"), (r"एमएल", "ml")]
SPOKEN_SIZES = [
    (r"(?:five hundred|paanch ?sau|panch ?sau|paanch ?sho|panch ?sho|paanchsho|ainn?ooru|ainn?uru)", "500"),
    (r"(?:two hundred fifty|dhai ?sau|adhai ?sau|arhai ?sau)", "250"),
    (r"(?:two hundred|do ?sau|du ?sho|dui ?sho|irun?ooru)", "200"),
    (r"(?:one hundred fifty|dedh ?sau|der ?sho)", "150"),
    (r"(?:one hundred|a hundred|ek ?sau|eksho|ek sho|nooru)", "100"),
]


def _spoken_sizes(t: str) -> str:
    for pat, unit in SPOKEN_UNITS:
        t = re.sub(pat, unit, t)
    for pat, digits in SPOKEN_SIZES:
        t = re.sub(rf"\b{pat}\s*(?=(?:ml|m|g|gm)\b)", digits + " ", t)
    t = re.sub(r"\b(50|100|150|200|500)\s*m\b", r"\1 ml", t)      # STT writes "500 M" for "500 ml"
    return PARACHUTE_SPELLINGS.sub("parachute", t)


# Translit STT spells the brand many ways: parasuit, parasoot, parashut, parachoot ... (voice, D-50)
PARACHUTE_SPELLINGS = re.compile(r"\bpar[ae](?:ch|sh|s|c)(?:oo|ou|ui|u)te?s?\b")


def _norm(text: str) -> str:
    t = _spoken_sizes(text.translate(DEVANAGARI_DIGITS).lower())
    t = re.sub(r"(\d)\s*(ml|g|gm|kg|l|ltr)\b", r"\1 \2", t)
    return re.sub(r"[,.!?;:]", " ", t)


def _find_sizes(t: str) -> tuple[str | None, str]:
    for pat, size in SIZE_PATTERNS:
        m = re.search(pat, t)
        if m:
            return size, t[:m.start()] + " " + t[m.end():]
    return None, t


def parse_quantity(t: str) -> tuple[int | None, str | None, str | None]:
    """Returns (qty, unit, problem) from text with pack sizes already removed."""
    if any(p in t for p in SAME_AS_LAST):
        return None, None, "SAME_AS_LAST"
    words = t.split()
    unit = next((w for w in words if w in UNIT_WORDS), None)
    # dozen expressions
    for i, w in enumerate(words):
        if w in DOZEN:
            prev = words[i - 1] if i else ""
            if prev in HALF:
                return 6, unit, None
            if prev in ONE_AND_HALF:
                return 18, unit, None
            mult = int(prev) if prev.isdigit() else NUMBER_WORDS.get(prev, 1)
            return 12 * mult, unit, None
    nums = []
    i = 0
    while i < len(words):
        w = words[i]
        two = f"{w} {words[i + 1]}" if i + 1 < len(words) else None
        if two and two in NUMBER_WORDS:
            nums.append(NUMBER_WORDS[two]); i += 2; continue
        if re.fullmatch(r"\d+", w):
            nums.append(int(w))
        elif w in NUMBER_WORDS and not (w in ("do", "दो") and _do_is_verb(words, i)):
            nums.append(NUMBER_WORDS[w])
        i += 1
    if any(v in t for v in VAGUE) and not nums:
        return None, unit, "VAGUE"
    if any(v in t for v in ("more than last", "zyada", "jyada", "ज़्यादा", "ज्यादा")) and nums == []:
        return None, unit, "VAGUE"
    if not nums:
        return None, unit, None
    return nums[-1], unit, None


def _do_is_verb(words: list[str], i: int) -> bool:
    """'de do', 'bhej do', 'kar do' (also Devanagari 'भेज दो') -> verb, not the number two."""
    prev = words[i - 1] if i else ""
    nxt = words[i + 1] if i + 1 < len(words) else ""
    if words[i] == "दो":   # Devanagari: a verb only after a verb stem or before ना/जी ("पैराशूट के दो" = two)
        return prev in {"दे", "भेज", "कर", "रख", "लिख", "डाल"} or nxt in {"ना", "जी"}
    return prev in {"de", "bhej", "kar", "rakh", "likh", "add", "daal", "dal"} or nxt in {"na", "ji", "dijiye"} \
        or i == len(words) - 1 and prev not in NUMBER_WORDS


FILLER_WORDS = {"ke", "ka", "ki", "ko", "wala", "wali", "wale", "bhi", "aur", "and", "bhej", "kar", "karo", "dena",
                "de", "dijiye", "chahiye", "chaiye", "chahie", "please", "same", "as", "last", "time", "also", "add",
                "more", "order", "ji", "haan", "hai", "hain", "bas", "the", "of", "for", "wo", "woh", "wahi", "ye",
                "yeh", "isme", "usme", "rakh", "daal", "dal", "bhai", "sir", "bhejo", "mein", "me", "se", "to",
                "तो", "का", "के", "की", "भी", "और", "चाहिए", "दीजिए", "वाला", "वाली"}


def _names_a_product(t: str) -> bool:
    """True when the segment has words that look like a (possibly unknown) product name, e.g. "colgate 2".
    A bare quantity or size ("20", "200 ml ke 10", "do aur") names none, so it may inherit earlier context."""
    rest = _find_sizes(t)[1]
    known = set(NUMBER_WORDS) | UNIT_WORDS | DOZEN | HALF | ONE_AND_HALF | set(SIZE_DESCRIPTORS) | FILLER_WORDS
    return any(w not in known and not w.isdigit() and len(w) > 1 for w in re.findall(r"\w+", rest))


def match_products(t: str, products: list[Product], context: str = "") -> tuple[list[Product], str | None]:
    brand = next((b for b, al in BRAND_ALIASES.items() if any(a in t for a in al)), None)
    keywords = [k for k in sorted(PRODUCT_KEYWORDS, key=len, reverse=True) if k in t]
    names: set[str] | None = None
    for k in keywords:
        names = set(PRODUCT_KEYWORDS[k]) if names is None else names & set(PRODUCT_KEYWORDS[k]) or names
    if brand is None and names is None and context and not _names_a_product(t):  # inherit product from earlier in the sentence/call
        ctx = _norm(context)
        while True:  # drop the earlier segment's pack size so this segment's own size wins
            s, ctx2 = _find_sizes(ctx)
            if s is None:
                break
            ctx = ctx2
        return match_products(t + " " + ctx, products)
    size, _ = _find_sizes(t)
    pool = products
    if brand:
        pool = [p for p in pool if p.brand == brand]
    if names:
        pool = [p for p in pool if p.product_name in names]
    elif brand and not keywords and brand in BRAND_DEFAULT_PRODUCT:
        pool = [p for p in pool if p.product_name == BRAND_DEFAULT_PRODUCT[brand]]
    if brand is None and names is None:
        return [], size
    if size:
        sized = [p for p in pool if p.pack_size == size]
        pool = sized or pool
    return pool, size


def interpret(text: str, repo: Repo, retailer_id: str | None = None, context: str = "") -> list[Line]:
    """Interpret one utterance that may contain several items joined by 'aur' / 'and' / commas."""
    products = repo.list_products()
    history = {h.sku_id: h for h in repo.get_history(retailer_id)} if retailer_id else {}
    raw = [s for s in re.split(r"\s+(?:aur|and|और|plus|with)\s+|,|;", text) if s.strip()]
    segments: list[str] = []
    for s in raw:  # "Livon serum 100 ml, 6 pieces": merge when the previous piece has no quantity yet
        prev_q = parse_quantity(_find_sizes(_norm(segments[-1]))[1]) if segments else None
        if prev_q and prev_q[0] is None and prev_q[2] is None:
            segments[-1] += " " + s
        else:
            segments.append(s)
    lines, carry = [], context
    for seg in segments:
        lines.append(_interpret_segment(seg, products, history, carry))
        t = _norm(seg)
        if any(a in t for al in BRAND_ALIASES.values() for a in al) or any(k in t for k in PRODUCT_KEYWORDS):
            carry = seg  # later segments without a product inherit this one
    return lines


def _interpret_segment(seg: str, products: list[Product], history: dict, context: str) -> Line:
    t = _norm(seg)
    size, rest = _find_sizes(t)
    qty, unit, problem = parse_quantity(rest)
    pool, _ = match_products(t, products, context)
    notes: list[str] = []
    if size is None and any(d in t for d in SIZE_DESCRIPTORS):
        notes.append("size descriptor without a pack size")

    # Saffola Gold litres rule: N litres of Saffola Gold = N x 1-litre packs (README)
    if unit in {"litre", "litres", "liter", "liters", "ltr", "l"} and pool:
        one_l = [p for p in pool if p.selling_unit == "1-litre pack"]
        five_l = [p for p in pool if p.selling_unit == "5-litre pack"]
        if size is None and one_l and len({p.product_name for p in pool}) == 1:
            pool = one_l
            notes.append(f"{qty} litres = {qty} x 1-litre packs")
            unit = "1-litre pack"
        elif size == "5 litre" and five_l and qty and qty % 5 == 0 and qty >= 5:
            pool, notes = five_l, notes + [f"{qty} litres = {qty // 5} x 5-litre packs"]
            qty, unit = qty // 5, "5-litre pack"

    cands = [Candidate(sku_id=p.sku_id, display_name=p.display_name, bought_before=p.sku_id in history)
             for p in sorted(pool, key=lambda p: (p.sku_id not in history, p.sku_id))]
    base = dict(text=seg.strip(), notes=notes)
    if not pool:
        return Line(status="PRODUCT_NOT_FOUND", qty=qty, question="Which product do you mean?", **base)
    if len(pool) > 1:
        sizes = " or ".join(c.display_name for c in cands)
        return Line(status="AMBIGUOUS_SKU", qty=qty, unit=unit, candidates=cands,
                    question=f"Which one: {sizes}?", **base)
    p = pool[0]
    one = dict(sku_id=p.sku_id, display_name=p.display_name, candidates=cands, **base)
    if unit in CONTAINER_WORDS:
        return Line(status="UNIT_NEEDS_CLARIFICATION", qty=qty, unit=unit,
                    question=f"How many pieces are in one {unit}? Or tell me the number of pieces.", **one)
    if problem == "SAME_AS_LAST":
        h = history.get(p.sku_id)
        if h:
            return Line(status="OK", qty=h.last_qty, unit=p.selling_unit,
                        **{**one, "notes": notes + [f"same as last order ({h.last_qty})"]})
        return Line(status="QUANTITY_NEEDS_CLARIFICATION", question="How many would you like?", **one)
    if problem == "VAGUE":
        last = history.get(p.sku_id)
        hint = f" Last time you took {last.last_qty}." if last else ""
        return Line(status="QUANTITY_NEEDS_CLARIFICATION", question=f"How many exactly?{hint}", **one)
    if qty is None:
        return Line(status="QUANTITY_MISSING", question=f"How many {p.display_name}?", **one)
    return Line(status="OK", qty=qty, unit=unit if unit and unit not in UNIT_WORDS - CONTAINER_WORDS else p.selling_unit,
                **one)
