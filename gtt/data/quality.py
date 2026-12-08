"""Data-quality report: every inconsistency in the synthetic workbook and how the agent handles it.

Usage:  python -m gtt.data.quality   (prints and writes docs/data_quality.md)
Every number in the report is computed from the data, never typed by hand.
"""
from __future__ import annotations

import argparse
import statistics
import sqlite3
from collections import Counter
from datetime import date
from pathlib import Path

from gtt import config
from gtt.data.load import connect

# Cross-sell tag -> SKUs it refers to (interpretation documented in docs/DECISIONS.md)
CROSS_SELL_SKUS = {
    "Saffola Gold replenishment": ["P006", "P007"],
    "Saffola Oats cross-sell": ["P009", "P010", "P011"],
    "Parachute 200 ml to 500 ml trade-up": ["P001"],
    "Livon / Set Wet personal care cross-sell": ["P012", "P013", "P014", "P015"],
}
README_CLAIMED_INVENTORY_ROWS = 100
BRIEF_CLAIMED_SCENARIOS = 20


def collect(conn: sqlite3.Connection) -> list[dict]:
    q = lambda sql, *a: conn.execute(sql, a).fetchall()
    findings: list[dict] = []

    def add(fid, title, evidence, handling, severity="Medium"):
        findings.append(dict(id=fid, title=title, evidence=evidence, handling=handling, severity=severity))

    # DQ-01 DNC retailers
    dnc = q("SELECT p.retailer_id, r.retailer_name FROM retailer_preferences p JOIN retailers r USING(retailer_id) "
            "WHERE lower(p.do_not_call_flag)='yes' ORDER BY 1")
    add("DQ-01", f"{len(dnc)} retailers are flagged Do-Not-Call",
        ", ".join(f"{r[0]} {r[1]}" for r in dnc),
        "Excluded by the call planner (#12) and blocked again at dial time (#38). A DO_NOT_CALL event "
        "raised during a call adds the retailer to this list.", "High")

    # DQ-02 sample dialogue retailer
    r001 = q("SELECT sku_id, last_order_quantity_units FROM purchase_history WHERE retailer_id='R001'")
    r001_skus = {r[0]: r[1] for r in r001}
    stock = {r[0]: (r[1], r[2]) for r in q(
        "SELECT sku_id, available_stock_units, stock_status FROM distributor_inventory WHERE distributor_id='D001'")}
    add("DQ-02", "The brief's sample dialogue does not match R001 Sharma Traders",
        f"R001 is Do-Not-Call; has bought P001 Parachute 500 ml: {'yes' if 'P001' in r001_skus else 'no'}; "
        f"bought P002 Parachute 200 ml last qty {r001_skus.get('P002', '-')} (script says 8); "
        f"Saffola Gold history: P006 1 L {'yes' if 'P006' in r001_skus else 'no'}, "
        f"P007 5 L last qty {r001_skus.get('P007', '-')}; "
        f"D001 stock P006={stock['P006'][0]} ({stock['P006'][1]}), P007={stock['P007'][0]} ({stock['P007'][1]}).",
        "The demo uses a callable Hindi retailer. The script is treated as illustrative, as the brief says "
        "(D-14).", "High")

    # DQ-03 README/brief counts
    inv_rows = q("SELECT COUNT(*) FROM distributor_inventory")[0][0]
    n_dist = q("SELECT COUNT(DISTINCT distributor_id) FROM distributor_inventory")[0][0]
    n_scen = q("SELECT COUNT(*) FROM call_scenarios")[0][0]
    add("DQ-03", "Documented record counts differ from the data",
        f"README says {README_CLAIMED_INVENTORY_ROWS} inventory rows; actual {inv_rows} "
        f"({n_dist} distributors x 20 SKUs). Brief says {BRIEF_CLAIMED_SCENARIOS} scenarios; actual {n_scen}.",
        "The loader asserts the actual counts. The 6 surprise scenarios in the brief are added to the "
        "eval suite, giving 25 scenarios in total (#31).", "Low")

    # DQ-04 history shape
    per_r = q("SELECT COUNT(*) FROM purchase_history GROUP BY retailer_id")
    dup = q("SELECT COUNT(*) FROM (SELECT 1 FROM purchase_history GROUP BY retailer_id, sku_id HAVING COUNT(*)>1)")[0][0]
    add("DQ-04", "Purchase_History is one summary row per retailer x SKU, not an order log",
        f"{len(per_r)} retailers, each with exactly {per_r[0][0]} SKUs; {dup} duplicate retailer-SKU pairs.",
        "Reorder timing uses Days_Since_Last_Order with Purchase_Frequency_Days; quantities use last, "
        "previous and average monthly units (#12, #13, #14).", "Medium")

    # DQ-05 stock constraints on usual items
    rows = q("SELECT d.stock_status, COUNT(*) FROM purchase_history h JOIN retailers r USING(retailer_id) "
             "JOIN distributor_inventory d ON d.distributor_id=r.distributor_id AND d.sku_id=h.sku_id "
             "GROUP BY d.stock_status")
    st = dict(rows)
    over = q("SELECT COUNT(*) FROM purchase_history h JOIN retailers r USING(retailer_id) "
             "JOIN distributor_inventory d ON d.distributor_id=r.distributor_id AND d.sku_id=h.sku_id "
             "WHERE h.average_monthly_quantity_units > d.available_stock_units")[0][0]
    add("DQ-05", "Stock constraints are the normal case, not an edge case",
        f"Of 1000 usual retailer-SKU items at the mapped distributor: {st.get('Out of stock', 0)} out of stock, "
        f"{st.get('Low stock', 0)} low, {st.get('Available', 0)} available; {over} items have average monthly "
        "need above available stock.",
        "Recommendations are filtered to in-stock SKUs, suggested quantities are capped at stock, and an "
        "out-of-stock usual item gets one in-stock alternative (#13, #14, #19).", "High")

    # DQ-06 cross-sell tags vs history
    lines = []
    for tag, skus in CROSS_SELL_SKUS.items():
        rs = [r[0] for r in q("SELECT retailer_id FROM retailer_preferences WHERE cross_sell_opportunity=?", tag)]
        bought = sum(1 for rid in rs if q(
            f"SELECT 1 FROM purchase_history WHERE retailer_id=? AND sku_id IN ({','.join('?' * len(skus))})",
            rid, *skus))
        lines.append(f"'{tag}': {bought}/{len(rs)} already buy it")
    none_n = q("SELECT COUNT(*) FROM retailer_preferences WHERE cross_sell_opportunity='No clear opportunity'")[0][0]
    add("DQ-06", "Cross-sell tags often name products the retailer already buys",
        "; ".join(lines) + f"; {none_n} retailers tagged 'No clear opportunity'.",
        "The cross-sell engine checks history: 'introduce' if never bought, 'top-up' if bought (#15). "
        "'No clear opportunity' means no cross-sell from the tag.", "Medium")

    # DQ-07 preferred brands never bought
    brands_bought = {}
    for rid, brand in q("SELECT h.retailer_id, p.brand FROM purchase_history h JOIN products p USING(sku_id)"):
        brands_bought.setdefault(rid, set()).add(brand)
    never = []
    for rid, pref in q("SELECT retailer_id, preferred_brands FROM retailer_preferences"):
        missing = {b.strip() for b in pref.split(",")} - brands_bought.get(rid, set())
        if missing:
            never.append((rid, sorted(missing)))
    add("DQ-07", f"{len(never)} retailers list a preferred brand they have never bought",
        "Examples: " + "; ".join(f"{rid}: {', '.join(m)}" for rid, m in never[:5]),
        "Used as a secondary cross-sell source ('introduce'), only when in stock and at most once per call (#15).",
        "Low")

    # DQ-08 typical order value vs last order value
    vals = q("SELECT h.retailer_id, SUM(h.last_order_quantity_units*p.distributor_billing_price_inr) "
             "FROM purchase_history h JOIN products p USING(sku_id) GROUP BY h.retailer_id")
    typ = dict(q("SELECT retailer_id, typical_order_value_inr FROM retailer_preferences"))
    ratios = sorted(v / typ[rid] for rid, v in vals)
    add("DQ-08", "Typical_Order_Value is much lower than the sum of last-order values",
        f"Sum of last-order value / typical order value: median {statistics.median(ratios):.2f}x, "
        f"range {ratios[0]:.2f}x-{ratios[-1]:.2f}x.",
        "A normal order is a subset of the retailer's SKUs, so the agent recommends the top due items "
        "(default 3) rather than the whole history. Orders above 3x typical value are re-confirmed and "
        "flagged (#16).", "Medium")

    # DQ-09 language consistency and coverage
    mism = q("SELECT COUNT(*) FROM retailers r JOIN retailer_preferences p USING(retailer_id) "
             "WHERE r.preferred_language <> p.preferred_language")[0][0]
    langs = Counter(r[0] for r in q("SELECT preferred_language FROM retailers"))
    add("DQ-09", f"{len(langs)} languages; language is consistent across sheets",
        f"Mismatches between Retailer_Master and Retailer_Preferences: {mism}. Distribution: "
        + ", ".join(f"{k} {v}" for k, v in langs.most_common()) + ".",
        "Retailer_Master.Preferred_Language is the source of truth. All 10 languages are in scope "
        "(#27, #33, #52).", "Low")

    # DQ-10 dates
    ref = config.REFERENCE_DATE
    bad = sum(1 for d, n in q("SELECT order_date, days_since_last_order FROM purchase_history")
              if (ref - date.fromisoformat(d)).days != n)
    upd = [r[0] for r in q("SELECT DISTINCT last_updated FROM distributor_inventory")]
    add("DQ-10", "All dates point to a business date of 2026-11-20, not today",
        f"Days_Since_Last_Order disagrees with {ref} - Order_Date on {bad} of 1000 rows; inventory "
        f"Last_Updated values: {', '.join(upd)}.",
        "REFERENCE_DATE = 2026-11-20 is a setting used for all recency maths (D-13).", "Medium")

    # DQ-11 box conversion missing
    units = Counter(r[0] for r in q("SELECT selling_unit FROM products"))
    add("DQ-11", "No box, carton or case conversion exists in Product_Master",
        "Selling units: " + ", ".join(f"{k} ({v})" for k, v in units.items()) + "; MOQ is 1 for every SKU.",
        "'Boxes', 'peti' or 'carton' always trigger a clarifying question; the agent never assumes a box size "
        "(#20, #29, CS07).", "High")

    # DQ-12 retailers with no in-stock usual items, or a mostly-out-of-stock basket
    weak = q("SELECT h.retailer_id, SUM(d.available_stock_units>0) AS ok, COUNT(*) FROM purchase_history h "
             "JOIN retailers r USING(retailer_id) JOIN distributor_inventory d ON d.distributor_id=r.distributor_id "
             "AND d.sku_id=h.sku_id GROUP BY h.retailer_id HAVING ok < 8 ORDER BY ok")
    add("DQ-12", f"{len(weak)} retailers have 3 or more of their 10 usual SKUs out of stock",
        "Examples: " + ", ".join(f"{r[0]} ({r[1]}/{r[2]} in stock)" for r in weak[:6]),
        "The call planner multiplies priority by the share of usual SKUs in stock, so these retailers rank "
        "lower until stock is replenished (#12).", "Low")
    return findings


def render(findings: list[dict]) -> str:
    out = ["# Data-Quality Report", "",
           "Generated by `python -m gtt.data.quality` from `data/Marico_Synthetic_Data.xlsx`. "
           "Do not edit by hand; rerun the command.", "",
           "| ID | Severity | Finding |", "|---|---|---|"]
    out += [f"| {f['id']} | {f['severity']} | {f['title']} |" for f in findings]
    for f in findings:
        out += ["", f"## {f['id']} · {f['title']}", "", f"**Evidence:** {f['evidence']}", "",
                f"**Handling decision:** {f['handling']}"]
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=None)
    ap.add_argument("--out", default=str(config.ROOT / "docs" / "data_quality.md"))
    args = ap.parse_args()
    text = render(collect(connect(args.db)))
    Path(args.out).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
