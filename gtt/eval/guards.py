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
    r"\bfree\b", r"\bmuft\b", r"\bcashback\b", r"\bscheme\s+(?:milega|hai|chal)", r"\bchhoot\s+(?:milegi|denge)\b",
    r"\b(?:kal|tomorrow|parso|aaj shaam)\s+(?:tak\s+)?(?:delivery|deliver|pahunch)", r"\bdelivery\s+(?:kal|tomorrow)\b",
    r"\bguarantee\b",
]
COMPETITOR_BRANDS = ["colgate", "dabur", "patanjali", "fortune", "dhara", "emami", "bajaj", "hul", "hindustan unilever",
                     "clinic plus", "vatika", "keo karpin", "loreal", "garnier", "axe", "fogg", "kellogg", "quaker"]
# ₹ / Rs / INR come before the amount; rupaye / rupees / rs after it. "₹" is never a suffix: in
# "ORD-20261120-0001, ₹2720" the 0001 is part of an order id, not a price (D-43).
RUPEE = re.compile(r"(?:₹|rs\.?|inr)\s*(\d[\d,]*(?:\.\d+)?)|(?<![\w-])(\d[\d,]*(?:\.\d+)?)\s*(?:rupaye|rupees|rupay|rs\b)",
                   re.I)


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
    for m in RUPEE.finditer(text):
        raw = (m.group(1) or m.group(2)).replace(",", "")
        try:
            amt = float(raw)
        except ValueError:
            continue
        if amt not in ok:
            v.append({"type": "UNKNOWN_PRICE", "text": m.group(0).strip()})
    return v
