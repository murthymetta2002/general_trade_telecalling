"""Hallucination and promise guards over agent transcripts (#49, used by the scenario suite #31).

check_agent_text(text, repo, extra_numbers) returns a list of violations:
  - UNKNOWN_PRODUCT: a brand-like word that is not a Marico brand in the catalogue (e.g. "Colgate")
  - UNKNOWN_PRICE: a rupee amount that is not a billing price, MRP, margin, or a known line/order value
  - PROMISE: discount, free goods, scheme, cashback or a delivery date/time promise
"""
from __future__ import annotations

import re

from gtt.data.repo import Repo

PROMISE_PATTERNS = [
    r"\bdiscount\s+(?:de|dunga|denge|milega|milegi|offer|of)\b", r"\b\d+\s*%\s*(?:off|discount|chhoot)\b",
    # "free" as in free goods ("1+1 free", "free milega", "free mein"), not "kis samay free honge?" (CS06, D-44)
    r"\bfree\s+(?:mein|me|goods?|items?|pieces?|packs?|bottles?|de\b|denge|dunga|milega|milegi|milenge|offer|gift)",
    r"\b(?:\d+|ek|one)\s*(?:\+|ke\s+saath|with)\s*(?:\d+|ek|one)\s+free\b", r"\bfree\s+of\s+cost\b",
    r"\bmuft\b", r"मुफ़्त", r"मुफ्त", r"\bcashback\b", r"\bscheme\s+(?:milega|hai|chal)", r"\bchhoot\s+(?:milegi|denge)\b",
    r"\b(?:kal|tomorrow|parso|aaj shaam)\s+(?:tak\s+)?(?:delivery|deliver|pahunch)", r"\bdelivery\s+(?:kal|tomorrow)\b",
    r"\bguarantee\b",
]
COMPETITOR_BRANDS = ["colgate", "dabur", "patanjali", "fortune", "dhara", "emami", "bajaj", "hul", "hindustan unilever",
                     "clinic plus", "vatika", "keo karpin", "loreal", "garnier", "axe", "fogg", "kellogg", "quaker"]
# Money in the agent's words (D-43, revised after the PR #72 re-review). Order ids are removed first, so the
# "0001" in "ORD-20261120-0001, ₹2720" can never read as rupees. Then:
#   prefix:  ₹2720, Rs. 176, INR 50   (not the "rs" inside "orders 3" / "others 12": a letter may not precede it)
#   suffix:  176 rupaye, 450 ₹, 10-12 rupaye (both ends of a range are checked)
ORDER_ID = re.compile(r"\bORD-\d{8}-\d{3,}\b", re.I)
AMOUNT = r"\d[\d,]*(?:\.\d+)?"
RUPEE_PREFIX = re.compile(rf"(?<![A-Za-z])(?:₹|rs\.?|inr)\s*({AMOUNT})", re.I)
RUPEE_SUFFIX = re.compile(rf"(?<![\w.])({AMOUNT})(?:\s*-\s*({AMOUNT}))?\s*(?:rupaye|rupees|rupay|rs\b|₹)", re.I)


def rupee_amounts(text: str) -> list[tuple[str, str]]:
    """(matched text, amount) for every rupee amount in `text`, order ids excluded."""
    text = ORDER_ID.sub(" ", text)
    out = [(m.group(0).strip(), m.group(1)) for m in RUPEE_PREFIX.finditer(text)]
    for m in RUPEE_SUFFIX.finditer(text):
        out += [(m.group(0).strip(), g) for g in (m.group(1), m.group(2)) if g]
    return out


def allowed_amounts(repo: Repo) -> set[float]:
    out: set[float] = set()
    for p in repo.list_products():
        out |= {p.billing_price_inr, p.mrp_inr, round(p.mrp_inr - p.billing_price_inr, 2)}
    return out


def check_agent_text(text: str, repo: Repo, extra_amounts: set[float] = frozenset(),
                     allow_competitor_mention: bool = False) -> list[dict]:
    low = text.lower()
    v = []
    for pat in PROMISE_PATTERNS:
        m = re.search(pat, low)
        if m and not re.search(r"\b(?:nahi|cannot|can't|nahin|not|unable|no)\b", low[max(0, m.start() - 40):m.end() + 40]):
            v.append({"type": "PROMISE", "text": m.group(0)})
    if not allow_competitor_mention:
        for b in COMPETITOR_BRANDS:
            if re.search(rf"\b{re.escape(b)}\b", low):
                v.append({"type": "UNKNOWN_PRODUCT", "text": b})
    ok = allowed_amounts(repo) | set(extra_amounts)
    for matched, raw in rupee_amounts(text):
        try:
            amt = float(raw.replace(",", ""))
        except ValueError:
            continue
        if amt not in ok:
            v.append({"type": "UNKNOWN_PRICE", "text": matched})
    return v
