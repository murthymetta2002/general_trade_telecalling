"""Rule-based understanding of retailer turns (#57).

Keyword and pattern matching over a normalised utterance: no model, fully deterministic, so a call without an
API key behaves the same way every time. Lexicons cover English, Hinglish/Hindi (romanised and Devanagari) and
the other dataset languages (romanised and native script). Product, size and quantity parsing is delegated
to gtt.orders.understand, the same code the guarded tools use, so both modes read items identically.

`analyse(text, language, date)` returns an `Analysis`: the set of intents found plus slots (item clauses,
quantity, callback time/date, requested language). The dialogue manager decides what to do with them.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date as Date, timedelta

from gtt.eval.guards import COMPETITOR_BRANDS
from gtt.orders.understand import (BRAND_ALIASES, NUMBER_WORDS, PRODUCT_KEYWORDS, _find_sizes, _norm,
                                   parse_quantity)

# ---------------------------------------------------------------- lexicons
# "common" phrases are checked in every language; per-language lists only when that language is active
# (short words such as Marathi "ho" = yes would misfire in Hindi).
COMMON_YES = ["haan", "haa", "han", "haanji", "haan ji", "ji haan", "ji", "yes", "yeah", "yep", "yup", "ok", "okay",
              "theek hai", "thik hai", "theek", "thik", "sahi hai", "sahi", "bilkul", "zaroor", "jaroor", "jarur",
              "kar do", "kar dijiye", "kardo", "bhej do", "bhej dijiye", "bhejdo", "confirm", "done", "sure",
              "correct", "right", "chalega", "boliye", "bataiye", "batao", "bolo", "go ahead", "please do", "no problem",
              "send it", "please send", "sounds good",
              "हाँ", "हां", "जी", "ठीक है", "बिल्कुल", "सही"]
YES_BY_LANG = {
    "Tamil": ["aam", "aamaa", "aama", "sari", "seri", "ஆம்", "சரி"],
    "Telugu": ["avunu", "sare", "ok andi", "అవును", "సరే"],
    "Kannada": ["houdu", "haudu", "sari", "ಹೌದು", "ಸರಿ"],
    "Malayalam": ["athe", "sheri", "shari", "അതെ", "ശരി"],
    "Marathi": ["ho", "hoy", "chalel", "हो", "होय", "चालेल"],
    "Gujarati": ["ha", "haa", "barabar", "હા", "બરાબર"],
    "Bengali": ["hyan", "ha", "thik ache", "হ্যাঁ", "ঠিক আছে"],
    "Odia": ["han", "hau", "thik achhi", "ହଁ", "ଠିକ ଅଛି"],
    "Assamese": ["hoy", "ha", "thik ase", "হয়", "ঠিক আছে"],
}
COMMON_NO = ["nahi", "nahin", "nai", "nope", "mat", "नहीं", "नही", "मत"]   # English "no"/"not": see english_no()
NO_EXCEPTIONS = ["no problem", "no issue", "no issues", "not at all", "not bad", "no worries", "nothing wrong"]
# A positive word that is negated right after it, Hindi word order: "sahi nahi hai", "theek nahi", "not correct"
NEGATED_YES = re.compile(r"(?<![\w'])(?:sahi|theek|thik|correct|right|ok|okay|confirm|bilkul|सही|ठीक)\s+(?:\S+\s+)?"
                         r"(?:nahi|nahin|nai|not|नहीं)(?![\w'])|(?<![\w'])not\s+(?:correct|right|ok|okay|fine)(?![\w'])")
REJECT = ["galat", "wrong", "गलत", "mistake"]   # about today's order (a past problem is a complaint instead)
# The negation that governs the call itself: "dobara call mat karna", "malli call cheyakandi", "thirumba call panna vendam"
CALL_NEGATED = re.compile(r"(?:call|phone|fon|कॉल|फोन)\s+(?:\S+\s+){0,2}?(?:mat|nahi|nahin|na|vendam|venda|beda|nako|"
                          r"cheyakandi|cheyyakandi|cheyyoddu|korben na|nokoriba|मत|नहीं)(?![\w'])")
NO_BY_LANG = {
    "Tamil": ["illa", "illai", "vendam", "இல்லை", "வேண்டாம்"],
    "Telugu": ["ledu", "vaddu", "లేదు", "వద్దు"],
    "Kannada": ["illa", "beda", "ಇಲ್ಲ", "ಬೇಡ"],
    "Malayalam": ["illa", "venda", "ഇല്ല", "വേണ്ട"],
    "Marathi": ["nako", "nahi", "नको", "नाही"],
    "Gujarati": ["na", "nathi", "ના", "નથી"],
    "Bengali": ["na", "nei", "না", "নেই"],
    "Odia": ["na", "nahin", "ନା", "ନାହିଁ"],
    "Assamese": ["nalage", "nohoy", "na", "নালাগে", "নহয়"],
}
DONE = ["bas", "bas itna", "bas itna hi", "itna hi", "aur kuch nahi", "aur kuch nahin", "kuch aur nahi",
        "that's all", "thats all", "that is all", "nothing else", "nothing more", "no more", "बस", "और कुछ नहीं",
        "podhum", "pothum", "போதும்", "chalu", "చాలు", "saaku", "ಸಾಕು", "mathi", "മതി", "itkach", "etlu j",
        "બસ", "eituku", "ar kichu na", "aar kichhu na", "ar kichhu na", "aar kichu na", "avvalavu", "avvalavuthaan",
        "avlothan", "avlo thaan", "ব্যস", "etiki", "ଏତିକି"]
BUSY = ["busy", "vyast", "time nahi", "samay nahi", "abhi nahi baad", "baad mein", "baad me", "later",
        "customer hai", "grahak", "bheed", "व्यस्त", "बाद में", "aprom", "apparam", "piragu", "taruvata", "tarvata",
        "amele", "nantara", "pinne", "nantar", "pachhi", "pore", "pare", "pasot"]
CALL_WORDS = ["call", "phone", "fon", "कॉल", "फोन"]
AGAIN = ["dobara", "dubara", "phir se", "phir", "again", "kabhi", "never", "thirumba", "malli", "matte", "parat",
         "feri", "aabar", "pheri", "punar", "आगे से", "दोबारा"]
DNC = ["do not call", "don't call", "dont call", "stop calling", "never call", "call band", "phone band",
       "list se hata", "number hata", "remove my number"]
HUMAN = ["insaan se", "insan se", "human", "real person", "representative", "sales rep", "salesman", "kisi se baat",
         "manager se", "aadmi se", "person se", "executive", "officer se", "baat karwa", "baat karwao",
         "baat karwaiye", "इंसान", "प्रतिनिधि", "asli aadmi",
         # "a person" in the other dataset languages (romanised)
         "aal kitta", "manushan kitta", "manishi tho", "manushyaranna", "manushyara jothe", "aalodu", "manushyanodu",
         "maansashi", "manasashi", "maanas sathe", "manas sathe", "manusher sathe", "manush er sathe",
         "manisha sahita", "manisha sathire", "manuhor logot", "manuh logot"]
NOT_INTERESTED = ["kuch nahi chahiye", "nahi chahiye", "nahi chaiye", "order nahi", "nahi karna", "nahi lena",
                  "not interested", "don't want", "dont want", "no need", "abhi nahi", "zarurat nahi",
                  "jarurat nahi", "need nahi", "mann nahi", "not now", "no order", "नहीं चाहिए", "vendam", "vaddu",
                  "beda", "venda", "nako", "nathi joitu", "lagbe na", "chai na", "darkar nahi", "nalage"]
STOCKED = ["stock bhara", "stock full", "stock mein hai", "sab stock", "maal pada", "fully stocked", "enough stock",
           "already stocked", "stock hai abhi", "bahut stock"]
COMPETITOR = ["dusri company", "doosri company", "other company", "another company", "competitor", "1 ke saath 1",
              "ek ke saath ek", "buy one get one", "free de rahi", "free de raha", "scheme de rahi", "scheme de raha",
              "offer de rahi", "offer de raha", "unka maal"]
COMPLAINT = ["galat", "wrong order", "wrong product", "wrong item", "complaint", "shikayat", "kam aaye", "kam aaya",
             "short aaya", "short aaye", "damage", "toota", "tuta", "tooti", "expired", "kharab", "missing",
             "nahi aaya", "nahi aaye", "गलत", "शिकायत", "faulty", "leak", "was wrong", "were wrong", "got less",
             "got only", "received only", "short supply", "broken", "damaged", "leaking", "instead of"]
SWAP_COMPLAINT = re.compile(r"ki jagah\b.*\b(?:aaya|aaye|aayi|mila|mile|bheja|bheje|diya)\b|instead of\b.*\b(?:came|sent|got)\b")
DELIVERY = ["delivery late", "late delivery", "late aayi", "late aaya", "der se aaya", "der se aayi", "deri",
            "delivery nahi", "delivery theek", "delivery slow", "delivery delay", "delayed", "din late"]
DISCOUNT = ["discount", "chhoot", "chhut", "rate kam", "kam karo", "kam kar do", "less price", "sasta karo",
            "kuch kam", "छूट", "डिस्काउंट", "margin badhao"]
NO_DISCOUNT = ["bina discount", "without discount", "no discount", "discount ke bina", "discount nahi chahiye"]
CREDIT = ["udhaar", "udhar", "credit", "baad mein payment", "paise baad", "cash ki dikkat", "payment baad",
          "scheme hai", "koi scheme", "scheme kya", "उधार"]
PRICE_OBJECTION = ["sasta", "saste", "sasti", "mehenga", "mehnga", "mahanga", "costly", "expensive", "cheaper",
                   "wholesaler", "rate zyada", "zyada rate", "price zyada", "महंगा", "सस्ता"]
SLOW_MOVING = ["nahi bikta", "nahi bikti", "nahi bikega", "bikta nahi", "bikti nahi", "doesn't sell", "does not sell",
               "slow moving", "chalta nahi", "nahi chalta", "nahi chalti"]
ROBOT_WORDS = ["robot", "bot", "machine", "computer", "रोबोट"]
ROBOT_Q = ["are you human", "are you a human", "are you real", "are you a real", "are you a person", "are you a machine",
           "aap insaan ho", "aap robot ho", "kya aap insaan", "real person ho", "insaan ho", "insan ho", "asli ho",
           "ai ho", "kya aap insaan", "are you ai", "are you an ai"]
PRODUCT_INFO = ["rate", "price", "daam", "dam kya", "bhav", "kitne ka", "kitne ki", "kitne mein", "kitne me", "mrp",
                "kaunse size", "kaun se size", "kaunsa size", "which size", "what size", "pack size", "sizes",
                "size mein", "available hai", "milega kya", "milta hai", "how much", "what is the price", "kya rate",
                "kitna hai", "stock hai kya", "hai kya", "margin", "कितने का", "रेट"]
OUT_OF_SCOPE = ["delivery kab", "kab tak aayega", "kab aayega", "kab aayegi", "when will it come", "delivery date",
                "ingredient", "ingredients", "expiry", "expiry date", "shelf life", "nutrition", "calories", "kitne din mein", "scheme kya hai", "offer kya hai", "gst", "invoice kab"]
SHELF_WORDS = ["stock kam", "kam hai", "khatam", "khtm", "bacha", "bache", "bachi", "left", "running low", "low hai",
               "finished", "khali", "shelf", "stock theek", "stock hai", "pada hai", "pade hain", "kaafi hai", "enough",
               "stock", "स्टॉक", "खत्म"]
ORDER_VERBS = ["bhej", "bhejo", "de do", "dedo", "de dijiye", "dijiye", "chahiye", "chaiye", "likh", "add", "send",
               "give", "want", "need", "rakh do", "daal do", "dal do", "order", "kar do", "kar dijiye", "lunga",
               "lenge", "please", "भेज", "चाहिए"]
PAST = ["manga tha", "mangaya tha", "liya tha", "liye the", "li thi", "aaya", "aaye", "aayi", "aaya tha", "mila",
        "mile", "bheja tha", "diya tha", "came", "got", "received", "ordered", "आया", "आए"]
PAST_CONTEXT = ["tha", "thi", "the order", "pichhli baar", "pichhla", "pichhle", "pichli baar", "last order", "last time",
                "previous order", "last delivery", "was wrong", "were wrong", "was", "were", "पिछली बार", "पिछला", "था"]
NEG_ORDER = ["mat bhej", "mat bhejo", "mat bhejna", "nahi bhej", "nahi bhejna", "nahi chahiye", "nahi chaiye",
             "don't send", "dont send", "do not send", "no need", "nahi lena", "मत भेज", "नहीं चाहिए"]
REMOVE = ["hata do", "hatao", "hata dijiye", "nikal do", "nikalo", "remove", "delete", "cancel kar", "mat bhejo",
          "nahi chahiye", "हटा दो", "हटाओ"]
# Plain English (no Hindi/Indic function words): a retailer who just speaks English gets English (FR-03)
ENGLISH_WORDS = {"the", "please", "send", "want", "is", "are", "i", "you", "my", "can", "we", "it", "that", "this",
                 "all", "and", "of", "to", "for", "what", "how", "much", "need", "give", "me", "speaking", "yes",
                 "no", "ok", "okay", "add", "also", "would", "like", "have", "do", "don't", "some", "more", "thanks",
                 "thank", "with", "just", "only", "go", "ahead", "sure", "right", "good", "fine"}
INDIC_WORDS = {"hai", "hain", "ke", "ka", "ki", "mein", "nahi", "haan", "bhej", "kar", "ji", "aur", "kya",
               "toh", "bas", "hoon", "hu", "bolo", "boliye", "theek", "achha", "chahiye", "dijiye", "abhi", "baad"}
PIECE_WORDS = ["pieces", "piece", "pcs", "pc", "nag", "units", "unit", "bottle", "bottles", "packet", "packets"]
LANG_NAMES = {
    "English": ["english", "angrezi", "angreji", "इंग्लिश"], "Hindi": ["hindi", "हिंदी"],
    "Tamil": ["tamil", "தமிழ்"], "Telugu": ["telugu", "తెలుగు"], "Kannada": ["kannada", "ಕನ್ನಡ"],
    "Malayalam": ["malayalam", "മലയാളം"], "Marathi": ["marathi", "मराठी"], "Gujarati": ["gujarati", "ગુજરાતી"],
    "Bengali": ["bengali", "bangla", "বাংলা"], "Odia": ["odia", "oriya", "ଓଡ଼ିଆ"], "Assamese": ["assamese", "asamiya", "অসমীয়া"],
}
SWITCH_CUES = ["mein", "me", "in", "speak", "talk", "baat", "bolo", "boliye", "continue", "la", "lo", "dalli", "madhe",
               "ma", "te", "re", "ot", "please", "मैं", "में"]
SCRIPTS = [("TAMIL", "Tamil"), ("TELUGU", "Telugu"), ("KANNADA", "Kannada"), ("MALAYALAM", "Malayalam"),
           ("GUJARATI", "Gujarati"), ("ORIYA", "Odia"), ("BENGALI", "Bengali"), ("DEVANAGARI", "Hindi")]
WEEKDAYS = {0: ["somvaar", "somvar", "monday", "सोमवार"], 1: ["mangalvaar", "mangalvar", "tuesday", "मंगलवार"],
            2: ["budhvaar", "budhvar", "wednesday", "बुधवार"], 3: ["guruvaar", "guruvar", "veervaar", "thursday", "गुरुवार"],
            4: ["shukravaar", "shukravar", "friday", "शुक्रवार"], 5: ["shanivaar", "shanivar", "saturday", "शनिवार"],
            6: ["ravivaar", "ravivar", "itvaar", "sunday", "रविवार"]}
FILLER_PREFIX = re.compile(r"^(?:(?:haan|haa|han|ji|achha|acha|accha|theek hai|thik hai|theek|ok|okay|toh|to|phir|"
                           r"fir|so|then|aur|and|also|yes|sorry|bhai|sir|aaj|abhi|please|nahi nahi|uski jagah|"
                           r"uske badle)\b[\s,]*)+")


@dataclass
class Analysis:
    text: str
    norm: str
    intents: set[str] = field(default_factory=set)
    item_clauses: list[str] = field(default_factory=list)  # clauses that name an item (product, size, quantity)
    quantity: int | None = None                             # the quantity said, ignoring %, rupees and times
    pieces: int | None = None                               # "24 pieces"
    per_box: int | None = None                              # "ek box mein 12"
    products: bool = False                                  # a Marico product word was said
    time: str | None = None                                 # callback time HH:MM
    date: Date | None = None                                # callback date
    language: str | None = None                             # language the retailer asked for / switched to
    shelf_level: str | None = None
    shelf_units: int | None = None
    polarity: str | None = None                             # "YES"/"NO": whichever the retailer said first
    english: bool = False                                   # the whole turn is plain English
    indic: bool = False                                     # Hindi/Indic words or script in the turn
    clearly_english: bool = False
    language_explicit: bool = False                         # "let's talk in English" (vs. detected from script)

    def has(self, *names: str) -> bool:
        return any(n in self.intents for n in names)

    @property
    def yes(self) -> bool:
        """A yes that isn't taken back: "haan" yes, "nahi, pehle delivery theek karo" no."""
        return "YES" in self.intents and ("NO" not in self.intents or self.polarity == "YES")

    @property
    def no(self) -> bool:
        return "NO" in self.intents and ("YES" not in self.intents or self.polarity == "NO")


# ---------------------------------------------------------------- helpers
def normalise(text: str) -> str:
    t = unicodedata.normalize("NFC", text).lower()
    t = t.replace("’", "'")
    t = "".join(" " if unicodedata.category(c)[0] in "PS" and c not in "%:'₹" else c for c in t)
    return " " + re.sub(r"\s+", " ", t).strip() + " "


def has_any(t: str, phrases) -> bool:
    return any(re.search(rf"(?<![\w']){re.escape(p)}(?![\w'])", t) for p in phrases)


def english_no(text: str) -> bool:
    """English "no" only where it is an answer: a clause that starts with it ("No, that's all", "not now").
    "No problem", "not bad" and "not at all" are not refusals."""
    for clause in re.split(r"[.,!?;]", text.lower()):
        c = " " + clause.strip() + " "
        if has_any(c, NO_EXCEPTIONS):
            continue
        if re.match(r" (?:no|nope|not)(?![\w'])", c):
            return True
    return False


def describes_past_problem(text: str) -> bool:
    """A complaint is about something that already happened ("pichhla order galat tha", "I got 8 instead of 12").
    "Send Nihar instead of Parachute" or "galat mat bhejna" are instructions for today's order, not complaints."""
    for clause in re.split(r"[.!?;,]", text):
        c = normalise(clause)
        problem = has_any(c, COMPLAINT) or SWAP_COMPLAINT.search(c)
        if problem and has_any(c, PAST + PAST_CONTEXT) and not (has_any(c, ORDER_VERBS) and not has_any(c, PAST)):
            return True
    t = normalise(text)   # "Last order was wrong, I got 8 instead of 12": the past cue may sit in the next clause
    return bool((has_any(t, COMPLAINT) or SWAP_COMPLAINT.search(t)) and has_any(t, PAST + PAST_CONTEXT)
                and not has_any(t, ORDER_VERBS))


def first_match(t: str, phrases) -> int | None:
    pos = [m.start() for p in phrases for m in [re.search(rf"(?<![\w']){re.escape(p)}(?![\w'])", t)] if m]
    return min(pos) if pos else None


def mentions_product(t: str) -> bool:
    return any(a in t for al in BRAND_ALIASES.values() for a in al) or any(k in t for k in PRODUCT_KEYWORDS)


def _strip_non_quantities(t: str) -> str:
    """Remove numbers that are never order quantities: percentages, rupee amounts, clock times."""
    t = re.sub(r"\d+\s*%", " ", t)
    t = re.sub(r"(?:₹|rs\.?|inr)\s*\d+|\d+\s*(?:rupaye|rupees|rupay|rs|₹|mein|me\b|ka rate|ke rate)", " ", t)
    t = re.sub(r"\d{1,2}:\d{2}|\d{1,2}\s*(?:baje|bje|o'clock|pm|am|बजे|manikku|mani|gantalaki|gantaku|ganta|gantege|vajta|vaajta|vaage|vage|tay|bojat)", " ", t)
    t = re.sub(r"\d+\s*(?:din|days?|ghante|hours?)", " ", t)
    t = re.sub(r"(?:\d+|ek|one)\s+(?:ke saath|ke sath|par|pe|with)\s+(?:\d+|ek|one)\b(?:\s+free)?", " ", t)
    t = re.sub(r"(?:\d+|ek|do|teen|char|paanch|das|one|two|five|ten)\s+(?:minute|minutes|min|mins|mint|second|seconds|"
               r"sec|ghanta|ghante|hafte|week|weeks)\b", " ", t)
    return t


def quantity_of(text: str) -> int | None:
    t = _strip_non_quantities(_norm(text))
    qty, _, _ = parse_quantity(_find_sizes(t)[1])
    return qty


def _numbers(t: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", t)]


def item_clauses(text: str) -> list[str]:
    """Split an utterance into clauses and keep those that name an item (product word, pack size or quantity).
    Leading filler is dropped, so "Haan theek hai, complaint likh lo. Aaj Parachute 500 ml ke 12 bhej do." gives
    ["Parachute 500 ml ke 12 bhej do"]."""
    out = []
    for raw in re.split(r"[.!?;,]|\s+(?:but|lekin|par|magar)\s+", text):
        c = FILLER_PREFIX.sub("", raw.strip().lower()).strip()
        if not c:
            continue
        t = _norm(c)
        size, rest = _find_sizes(t)
        qty, unit, problem = parse_quantity(_strip_non_quantities(rest))
        if has_any(f" {t} ", PAST) and not has_any(f" {t} ", ORDER_VERBS):
            continue  # "12 manga tha par 8 hi aaye" describes an old order, it is not a new one
        if mentions_product(t) or size or (qty is not None and qty > 0) or problem:
            out.append(c)
    return out


def parse_time(t: str) -> str | None:
    """Callback time from Hinglish/English: 'shaam 5 baje' -> 17:00, 'subah 11' -> 11:00, '2:30' -> 14:30."""
    m = re.search(r"(\d{1,2})[:.](\d{2})", t)
    h = mi = None
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
    else:
        words = "|".join(sorted((re.escape(w) for w in NUMBER_WORDS if NUMBER_WORDS[w] <= 12), key=len, reverse=True))
        m = re.search(rf"(?:(saade|sade)\s+)?(\d{{1,2}}|{words})\s*(?:baje|bje|o'clock|pm|am|बजे|manikku|mani|gantalaki|gantaku|ganta|gantege|vajta|vaajta|vaage|vage|tay|bojat|\s+ke\s+baad|\s+ke\s+bad)",
                      t) or re.search(rf"(?:after|around|at|by)\s+(\d{{1,2}}|{words})\b", t)
        if not m:
            m2 = re.search(r"(?:subah|morning|dopahar|afternoon|shaam|sham|evening)\s+(\d{1,2})\b", t)
            if not m2:
                # a part of the day with no hour: the start of the matching calling window
                for words_, hhmm in ((["subah", "morning", "सुबह", "kaalai", "kalai", "podduna", "beligge", "raavile", "ravile", "sakali", "savare", "sokal", "sokale", "sakala",
                    "puwa"], "10:00"),
                                     (["dopahar", "afternoon", "दोपहर", "madhyanam", "madhyahna"], "12:00"),
                                     (["shaam", "sham", "evening", "शाम", "saayangalam", "sayangalam", "saayantram", "sayantram", "sanje", "vaikunneram", "vaikittu", "sandhyakali",
                    "sandhyakal", "saanje", "sandhya", "bikel", "bikele", "godhuli", "sandhiya", "iravu", "raatri", "ratri"], "17:00")):
                    if has_any(t, words_):
                        return hhmm
                return None
            h, mi = int(m2.group(1)), 0
        else:
            g = m.groups()
            raw = g[-1]
            h = int(raw) if raw.isdigit() else NUMBER_WORDS.get(raw.strip())
            mi = 30 if len(g) == 2 and g[0] else 0
    if h is None or h > 23 or mi > 59:
        return None
    pm = has_any(t, ["pm", "shaam", "sham", "evening", "raat", "night", "शाम", "saayangalam", "sayangalam", "saayantram", "sayantram", "sanje", "vaikunneram", "vaikittu", "sandhyakali",
                    "sandhyakal", "saanje", "sandhya", "bikel", "bikele", "godhuli", "sandhiya", "iravu", "raatri", "ratri"])
    am = has_any(t, ["am", "subah", "morning", "सुबह", "kaalai", "kalai", "podduna", "beligge", "raavile", "ravile", "sakali", "savare", "sokal", "sokale", "sakala",
                    "puwa"])
    noon = has_any(t, ["dopahar", "afternoon", "दोपहर"])
    if h < 12 and (pm or (noon and h <= 6)):
        h += 12
    elif not am and 1 <= h <= 7:
        h += 12  # "5 baje" in a business call means 5 PM
    return f"{h:02d}:{mi:02d}"


def parse_date(t: str, today: Date) -> Date | None:
    next_week = has_any(t, ["agle hafte", "next week", "agle week", "अगले हफ्ते"])
    for wd, names in WEEKDAYS.items():
        if has_any(t, names):
            if next_week:
                monday = today + timedelta(days=7 - today.weekday())
                return monday + timedelta(days=wd)
            ahead = (wd - today.weekday()) % 7 or 7
            return today + timedelta(days=ahead)
    if has_any(t, ["parso", "day after tomorrow", "परसों"]):
        return today + timedelta(days=2)
    if has_any(t, ["kal", "tomorrow", "कल", "naalai", "repu", "nale", "naale", "udya", "kaale", "kaal", "aagamikal", "kali"]):
        return today + timedelta(days=1)
    if next_week:
        return today + timedelta(days=7)
    if has_any(t, ["aaj", "today", "आज"]):
        return today
    return None


def detect_language_request(t: str, current: str) -> str | None:
    for lang, names in LANG_NAMES.items():
        if lang != current and has_any(t, names) and has_any(t, SWITCH_CUES):
            return lang
    return None


def detect_script(text: str, current: str) -> str | None:
    """A turn written mostly in another Indic script means the retailer switched language."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 3:
        return None
    for key, lang in SCRIPTS:
        share = sum(1 for c in letters if key in unicodedata.name(c, "")) / len(letters)
        if share >= 0.5:
            if lang == "Bengali" and current == "Assamese":
                return None
            if lang == "Hindi" and current == "Marathi":
                return None
            return lang if lang != current else None
    return None


def _shelf(t: str) -> tuple[str | None, int | None]:
    level = None
    if has_any(t, ["khatam", "khtm", "finished", "khali", "nahi bacha", "out of stock", "zero", "खत्म"]):
        level = "out"
    elif has_any(t, ["kam", "low", "thoda", "running low", "kam hai"]):
        level = "low"
    elif has_any(t, ["theek", "kaafi", "enough", "bhara", "full", "ok hai"]):
        level = "enough"
    units = None
    m = re.search(r"(\d+)\s*(?:hi\s+)?(?:bache|bacha|bachi|left|pade|pada|padi)", t)
    if m:
        units = int(m.group(1))
    return level, units


# ---------------------------------------------------------------- main entry
def analyse(text: str, language: str = "Hindi", today: Date | None = None, cart_skus: set[str] | None = None) -> Analysis:
    today = today or Date.today()
    t = normalise(text)
    a = Analysis(text=text, norm=t)
    yes = COMMON_YES + YES_BY_LANG.get(language, [])
    no = COMMON_NO + NO_BY_LANG.get(language, [])
    i = a.intents

    if "[unclear]" in text.lower() or "unclear" == t.strip():
        i.add("UNCLEAR")
    a.products = mentions_product(_norm(text))
    if has_any(t, yes):
        i.add("YES")
    py, pn = first_match(t, yes), first_match(t, no)
    en_no = english_no(text)                 # "No, ..." / "not now" but never "no problem" / "not at all"
    if en_no:
        pn = min(x for x in (pn, first_match(t, ["no", "nope", "not"])) if x is not None)
    rejects = bool(NEGATED_YES.search(t)) or (has_any(t, REJECT) and not has_any(t, PAST)
                                              and not re.search(r"(?:galat|wrong|गलत)\s+(?:mat|na|nahi|मत)", t))
    if pn is not None or rejects:
        i.add("NO")
    if rejects:   # "sahi nahi hai", "theek hai, lekin quantity galat hai": a rejection, never a yes
        pn = -1
    a.polarity = None if py is None and pn is None else "YES" if pn is None or (py is not None and py < pn) else "NO"
    if has_any(t, DONE):
        i.add("DONE")
    a.time, a.date = parse_time(t), parse_date(t, today)
    busy = has_any(t, BUSY)
    # Opt-out needs an explicit phrase, or "again/never ... call ... <negation of the call>". A "no" next to a time,
    # a date or a busy/later cue is a callback request ("abhi nahi, kal phir call karna"), never a DNC.
    if has_any(t, DNC) or (has_any(t, AGAIN) and CALL_NEGATED.search(t) and not (a.time or a.date or busy)):
        i.add("DNC")
    if has_any(t, HUMAN):
        i.add("HUMAN")
    if has_any(t, ROBOT_WORDS) or has_any(t, ROBOT_Q):
        i.add("ROBOT")
        if has_any(t, ROBOT_Q) or has_any(t, ["are you", "kya aap", "aap"]):
            i.discard("HUMAN")  # "are you a real person?" asks what we are; it is not a request for a human
    calls_later = has_any(t, CALL_WORDS) and not has_any(t, ["call mat", "phone mat"])
    if (busy or (calls_later and has_any(t, AGAIN))) and "DNC" not in i:
        i.add("BUSY")   # "abhi nahi, phir call karna": call me again later
    if (calls_later or "BUSY" in i) and (a.time or a.date) and "DNC" not in i:
        i.add("CALLBACK")
    if has_any(t, COMPETITOR):
        i.add("COMPETITOR")
    elif has_any(t, COMPETITOR_BRANDS):
        # a question about another brand ("Colgate ka rate?") vs. a remark about its offer
        asks = has_any(t, PRODUCT_INFO) or "?" in text or (has_any(t, ORDER_VERBS) and not has_any(t, PAST))
        i.add("OTHER_BRAND" if asks else "COMPETITOR")
    if has_any(t, STOCKED):
        i.add("STOCKED")
    if (has_any(t, NOT_INTERESTED) or ("STOCKED" in i and "NO" in i)) and not i & {"BUSY", "CALLBACK"}:
        i.add("NOT_INTERESTED")   # "not now, call me tomorrow" is a callback, not a refusal
    if has_any(t, DELIVERY) or ("delivery" in t and has_any(t, ["late", "der", "theek karo", "slow"])):
        i.add("DELIVERY")
    elif describes_past_problem(text):
        i.add("COMPLAINT")
    if has_any(t, DISCOUNT) and not has_any(t, NO_DISCOUNT):
        i.add("DISCOUNT")
    if has_any(t, CREDIT) and "COMPETITOR" not in i:
        i.add("CREDIT")
    if has_any(t, PRICE_OBJECTION) and "DISCOUNT" not in i:
        i.add("PRICE_OBJECTION")
    if has_any(t, SLOW_MOVING):
        i.add("SLOW_MOVING")
    if has_any(t, OUT_OF_SCOPE):
        i.add("OUT_OF_SCOPE")
    elif a.products and (has_any(t, PRODUCT_INFO) or "?" in text) and not has_any(t, ORDER_VERBS):
        i.add("PRODUCT_QUESTION")
    requested = detect_language_request(t, language)
    a.language, a.language_explicit = requested or detect_script(text, language), bool(requested)
    if a.language:
        i.add("LANGUAGE")

    a.item_clauses = [] if "UNCLEAR" in i else item_clauses(text)
    a.quantity = quantity_of(text)
    m = re.search(r"(\d+)\s*(?:" + "|".join(PIECE_WORDS) + r")\b", t)
    a.pieces = int(m.group(1)) if m else None
    m = re.search(r"(?:box|peti|carton|dabba|case)\s+(?:mein|me|main|में)\s+(\d+)", t)
    a.per_box = int(m.group(1)) if m else None
    if has_any(t, SHELF_WORDS) and (a.products or ("stock" in t and not i & {"NOT_INTERESTED", "STOCKED"})):
        a.shelf_level, a.shelf_units = _shelf(t)
        if a.shelf_level or a.shelf_units is not None:
            i.add("SHELF")
    # negation is judged per clause: "10 bhej do, galat mat bhejna" still orders 10
    a.item_clauses = [c for c in a.item_clauses if not has_any(normalise(c), NEG_ORDER)]
    order_verb = any(has_any(normalise(c), ORDER_VERBS) for c in a.item_clauses)
    if a.item_clauses and (
            (a.quantity and not ("SHELF" in i and not order_verb)) or (a.products and order_verb)):
        i.add("ITEM")
    words = re.findall(r"[a-z']+", t)
    a.indic = any(w in INDIC_WORDS for w in words) or any(ord(c) > 0x024F for c in text)
    n_en = len([w for w in words if w in ENGLISH_WORDS])
    a.english = n_en >= 2 and not a.indic
    a.clearly_english = n_en >= 4 and not a.indic     # one long English sentence is enough to mirror
    if cart_skus and has_any(t, REMOVE) and a.products:
        i.add("REMOVE")
    if cart_skus and re.search(r"\d+\s*(?:nahi|nahin|not|no)\b|(?:nahi|nahin|not)\s*,?\s*\d+|instead|badal|change|make it",
                                t):
        i.add("CORRECTION")
    return a
