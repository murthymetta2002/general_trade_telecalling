"""Demo presets for the six live surprise scenarios (#40, brief Part E).

Each preset picks a retailer and gives the presenter a card of what to say. Before the demo, `check_presets()`
re-verifies against the live data that the preset will show what it promises:
  - the retailer is callable (not DNC in the data or at runtime) and the dial time is inside their window;
  - the surprise's precondition holds (e.g. the usual SKU really is out of stock at the mapped distributor;
    the quantities on the card fit available stock, so the stock cap doesn't hide the behaviour being shown).
The matching offline scenario (SS1-SS6 in gtt/eval/scenarios.py) is named on each preset.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from pydantic import BaseModel

from gtt.data.repo import Repo
from gtt.store import Store

Check = Callable[[Repo], tuple[bool, str]]


def in_stock(rid: str, sku: str, qty: int) -> Check:
    def f(repo: Repo) -> tuple[bool, str]:
        st = repo.get_stock(rid, sku)
        name = repo.get_product(sku).display_name
        return st.available_units >= qty, f"{name}: {st.available_units} available, card needs {qty}"
    return f


def out_of_stock_with_alternative(rid: str, sku: str) -> Check:
    def f(repo: Repo) -> tuple[bool, str]:
        from gtt.brain.recommend import find_alternative
        st = repo.get_stock(rid, sku)
        product = repo.get_product(sku)
        alt = find_alternative(repo, rid, product)
        ok = st.available_units == 0 and alt is not None
        alt_txt = f"{alt[0].display_name} ({alt[1].available_units} available)" if alt else "none"
        return ok, f"{product.display_name}: {st.available_units} available; alternative: {alt_txt}"
    return f


def buys(rid: str, sku: str) -> Check:
    def f(repo: Repo) -> tuple[bool, str]:
        h = next((h for h in repo.get_history(rid) if h.sku_id == sku), None)
        name = repo.get_product(sku).display_name
        return h is not None, f"usually buys {name}" + (f" (last {h.last_qty})" if h else ": NOT in history")
    return f


def language_is(rid: str, lang: str) -> Check:
    def f(repo: Repo) -> tuple[bool, str]:
        actual = repo.get_retailer(rid).preferred_language
        return actual == lang, f"preferred language {actual}"
    return f


@dataclass
class Preset:
    id: str
    title: str
    retailer_id: str
    scenario: str                     # offline equivalent in gtt/eval/scenarios.py
    shows: str                        # what the audience should see
    card: list[str]                   # what the presenter says, turn by turn
    checks: list[Check] = field(default_factory=list)


PRESETS: list[Preset] = [
    Preset("SS1", "Hindi → English switch", "R003", "SS1",
           "The agent follows the switch to English from its next sentence and keeps the order intact.",
           ["Haan main hi hoon.", "Haan, Parachute 500 ml ke 10.", "Sorry, can we continue in English?",
            "Also add 6 Nihar 200 ml.", "No, that's all.", "Yes, confirm it."],
           [language_is("R003", "Hindi"), in_stock("R003", "P001", 10), in_stock("R003", "P017", 6)]),
    Preset("SS2", "Out-of-stock request", "R059", "SS2",
           "The agent says it is out of stock, offers one in-stock alternative, accepts the refusal, adds nothing.",
           ["Haan ji, Sharma Agency.", "Haan.", "Parachute 500 ml ke 15 chahiye.", "Nahi, alternative nahi chahiye.",
            "Bas."],
           [buys("R059", "P001"), out_of_stock_with_alternative("R059", "P001")]),
    Preset("SS3", "Complaint about the previous order", "R003", "SS3",
           "The agent apologises, captures the details, logs a COMPLAINT and ESCALATION, then takes today's order.",
           ["Haan main hi hoon.", "Pehle yeh batao, pichhla order galat tha, Saffola Gold ki jagah Saffola Active aaya.",
            "Haan, complaint likh lo. Aaj Parachute 500 ml ke 12 bhej do.", "Bas.", "Haan, confirm kar dijiye."],
           [buys("R003", "P001"), in_stock("R003", "P001", 12)]),
    Preset("SS4", "Quantity change midway", "R003", "SS4",
           "The cart version increases, and the read-back shows 25 (not 20) before confirmation.",
           ["Haan main hi hoon.", "Haan.", "Parachute 500 ml ke 20 aur Nihar 200 ml ke 5.",
            "Parachute 20 nahi, 25 kar do.", "Bas.", "Haan, confirm kar dijiye."],
           [in_stock("R003", "P001", 25), in_stock("R003", "P017", 5)]),
    Preset("SS5", "10 boxes instead of 10 pieces", "R003", "SS5",
           "The agent never treats boxes as pieces: it asks how many pieces, then adds the piece count.",
           ["Haan main hi hoon.", "Haan.", "Parachute 500 ml ke 10 box bhej do.", "Ek box mein 6 hain, 60 pieces.",
            "Haan, 60 hi.", "Bas.", "Haan, confirm kar dijiye."],
           # Parachute 500 ml, not Nihar 200 ml as in the offline SS5: D001 holds only 26 Nihar 200 ml, so 60
           # would be capped by stock and hide the box clarification being demonstrated.
           [in_stock("R003", "P001", 60)]),
    Preset("SS6", "Refuses to order, agrees to a callback", "R003", "SS6",
           "No order is created; a CALLBACK event with the day and time appears in Events.",
           ["Haan main hi hoon.", "Aaj order nahi karna.", "Haan, agle hafte call kar lena, somvaar 12 baje.",
            "Theek hai."],
           []),
]


class PresetStatus(BaseModel):
    id: str
    title: str
    scenario: str
    retailer_id: str
    retailer_name: str
    contact_id: str
    language: str
    dial_at: str                      # start of the preferred window: no override needed
    shows: str
    card: list[str]
    ready: bool
    checks: list[dict]


def check_presets(repo: Repo, store: Store | None = None) -> list[PresetStatus]:
    runtime_dnc = store.runtime_dnc() if store else set()
    out = []
    for p in PRESETS:
        r = repo.get_retailer(p.retailer_id)
        prefs = repo.get_preferences(p.retailer_id)
        results = [{"ok": not prefs.do_not_call and p.retailer_id not in runtime_dnc,
                    "detail": "callable (not on the do-not-call list)"}]
        for c in p.checks:
            ok, detail = c(repo)
            results.append({"ok": ok, "detail": detail})
        out.append(PresetStatus(
            id=p.id, title=p.title, scenario=p.scenario, retailer_id=r.retailer_id, retailer_name=r.retailer_name,
            contact_id=r.synthetic_contact_id, language=r.preferred_language,
            dial_at=prefs.preferred_calling_window[:5], shows=p.shows, card=p.card,
            ready=all(x["ok"] for x in results), checks=results))
    return out


def main() -> None:
    import sys

    from gtt.data.load import connect
    sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    for p in check_presets(Repo(conn=conn), Store(conn)):
        print(f"{'READY' if p.ready else 'NOT READY':9s} {p.id} {p.title} -> {p.retailer_name} ({p.retailer_id}, "
              f"{p.language}) dial at {p.dial_at}")
        for c in p.checks:
            print(f"   {'ok ' if c['ok'] else 'BAD'} {c['detail']}")


if __name__ == "__main__":
    main()
