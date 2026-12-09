"""When to call a retailer (#12).

For a business date D (default: the data's reference date):
  days_since(D)  = min(Days_Since_Last_Order over the retailer's SKUs) + (D - reference date)
  due_ratio      = days_since(D) / Purchase_Frequency_Days
  in_stock_share = share of the retailer's usual SKUs in stock at the mapped distributor
  priority       = due_ratio * Typical_Order_Value * in_stock_share

Rules: never call a Do-Not-Call retailer (data flag or runtime DNC event); include a retailer when
due_ratio >= planner.min_due_ratio or a callback is pending for D; callbacks rank first at their
requested time; after a no-answer the next attempt moves to a different window; stop after
planner.max_attempts. Usage:  python -m gtt.brain.planner [--date YYYY-MM-DD] [--limit N]
"""
from __future__ import annotations

import argparse
from datetime import date as Date

from pydantic import BaseModel

from gtt import config
from gtt.brain.rules import rules
from gtt.data.load import connect
from gtt.data.repo import Repo
from gtt.store import Store


class PlannedCall(BaseModel):
    rank: int = 0
    retailer_id: str
    retailer_name: str
    contact_id: str = ""
    language: str
    window: str
    callback_time: str | None = None
    due_ratio: float
    in_stock_share: float
    typical_order_value_inr: int
    priority: float
    attempt: int
    reason_codes: list[str]


def _window_for_time(t: str, windows: list[str]) -> str | None:
    for w in windows:
        start, end = w.split("-")
        if start <= t < end:
            return w
    return None


def _callback_window(t: str, tolerance_min: int) -> str:
    """The exact callback time +/- tolerance, for times none of the configured windows cover (14:30, 20:00)."""
    m = int(t[:2]) * 60 + int(t[3:5])
    lo, hi = max(0, m - tolerance_min), min(24 * 60, m + tolerance_min)
    return f"{lo // 60:02d}:{lo % 60:02d}-{hi // 60:02d}:{hi % 60:02d}"


def plan_calls(repo: Repo, store: Store | None = None, date: Date | None = None) -> list[PlannedCall]:
    cfg = rules()["planner"]
    date = date or config.REFERENCE_DATE
    shift = (date - config.REFERENCE_DATE).days
    runtime_dnc = store.runtime_dnc() if store else set()
    callbacks = {c.retailer_id: c for c in (store.pending_callbacks() if store else []) if c.date == date.isoformat()}
    values = sorted(repo.get_preferences(r.retailer_id).typical_order_value_inr for r in repo.list_retailers())
    high_value_cut = values[int(len(values) * 0.75)]

    planned = []
    for r in repo.list_retailers():
        prefs = repo.get_preferences(r.retailer_id)
        if prefs.do_not_call or r.retailer_id in runtime_dnc:
            continue
        hist = repo.get_history(r.retailer_id)
        days_since = min(h.days_since_last_order for h in hist) + shift
        due = round(days_since / prefs.purchase_frequency_days, 3)
        share = round(sum(repo.get_stock(r.retailer_id, h.sku_id).in_stock for h in hist) / len(hist), 2)
        cb = callbacks.get(r.retailer_id)
        if due < cfg["min_due_ratio"] and not cb:
            continue
        attempts = store.no_answer_attempts(r.retailer_id, date.isoformat()) if store else 0
        if attempts >= cfg["max_attempts"]:
            continue
        codes = []
        window = prefs.preferred_calling_window
        if cb:
            codes.append("CALLBACK_REQUESTED")
            if cb.time:  # honour the retailer's own time, even where no configured window covers it
                window = (_window_for_time(cb.time, cfg["windows"])
                          or _callback_window(cb.time, cfg.get("callback_tolerance_min", 30)))
        if attempts:
            ws = cfg["windows"]
            base = ws.index(window) if window in ws else 0
            window = ws[(base + attempts) % len(ws)]
            codes.append(f"RETRY_{attempts + 1}")
        if due >= 1.0:
            codes.append("DUE_BY_CYCLE")
        elif due >= cfg["min_due_ratio"]:
            codes.append("DUE_SOON")
        if prefs.typical_order_value_inr >= high_value_cut:
            codes.append("HIGH_VALUE")
        if share < 0.8:
            codes.append("LOW_STOCK_SHARE")
        planned.append(PlannedCall(
            retailer_id=r.retailer_id, retailer_name=r.retailer_name, contact_id=r.synthetic_contact_id,
            language=r.preferred_language,
            window=window, callback_time=cb.time if cb else None, due_ratio=due, in_stock_share=share,
            typical_order_value_inr=prefs.typical_order_value_inr,
            priority=round(due * prefs.typical_order_value_inr * share, 1), attempt=attempts + 1,
            reason_codes=codes))
    planned.sort(key=lambda p: (p.callback_time is None, -p.priority, p.retailer_id))
    for i, p in enumerate(planned, 1):
        p.rank = i
    return planned


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", default=None)
    ap.add_argument("--limit", type=int, default=20)
    a = ap.parse_args()
    conn = connect()
    plan = plan_calls(Repo(conn=conn), Store(conn), Date.fromisoformat(a.date) if a.date else None)
    print(f"{len(plan)} calls planned")
    for p in plan[: a.limit]:
        print(f"{p.rank:3d} {p.retailer_id} {p.retailer_name[:22]:22s} {p.language:9s} {p.window} "
              f"due={p.due_ratio:.2f} stock={p.in_stock_share:.0%} prio={p.priority:8.0f} {','.join(p.reason_codes)}")


if __name__ == "__main__":
    main()
