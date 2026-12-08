"""Load the synthetic workbook into SQLite.

Usage:  python -m gtt.data.load [--workbook PATH] [--db PATH]

Only the reference tables (the six data sheets) are dropped and rebuilt, so runtime tables
(orders, events, ...) created by other modules survive a reload.
"""
from __future__ import annotations

import argparse
import sqlite3
import time
from pathlib import Path

import pandas as pd

from gtt import config

SCHEMA = """
CREATE TABLE retailers (
    retailer_id TEXT PRIMARY KEY,
    retailer_name TEXT NOT NULL,
    city TEXT NOT NULL,
    state TEXT NOT NULL,
    preferred_language TEXT NOT NULL,
    outlet_type TEXT NOT NULL,
    retailer_segment TEXT NOT NULL,
    distributor_id TEXT NOT NULL,
    synthetic_contact_id TEXT NOT NULL UNIQUE,
    estimated_monthly_sales_inr INTEGER NOT NULL
);
CREATE TABLE products (
    sku_id TEXT PRIMARY KEY,
    brand TEXT NOT NULL,
    product_name TEXT NOT NULL,
    pack_size TEXT NOT NULL,
    category TEXT NOT NULL,
    mrp_inr REAL NOT NULL,
    distributor_billing_price_inr REAL NOT NULL,
    selling_unit TEXT NOT NULL,
    moq_units INTEGER NOT NULL
);
CREATE TABLE purchase_history (
    transaction_id TEXT PRIMARY KEY,
    retailer_id TEXT NOT NULL REFERENCES retailers(retailer_id),
    sku_id TEXT NOT NULL REFERENCES products(sku_id),
    order_date TEXT NOT NULL,
    last_order_quantity_units INTEGER NOT NULL,
    previous_order_quantity_units INTEGER NOT NULL,
    average_monthly_quantity_units INTEGER NOT NULL,
    days_since_last_order INTEGER NOT NULL,
    UNIQUE (retailer_id, sku_id)
);
CREATE TABLE distributor_inventory (
    distributor_id TEXT NOT NULL,
    sku_id TEXT NOT NULL REFERENCES products(sku_id),
    available_stock_units INTEGER NOT NULL,
    stock_status TEXT NOT NULL,
    last_updated TEXT NOT NULL,
    PRIMARY KEY (distributor_id, sku_id)
);
CREATE TABLE retailer_preferences (
    retailer_id TEXT PRIMARY KEY REFERENCES retailers(retailer_id),
    preferred_calling_window TEXT NOT NULL,
    preferred_language TEXT NOT NULL,
    preferred_brands TEXT NOT NULL,
    purchase_frequency_days INTEGER NOT NULL,
    typical_order_value_inr INTEGER NOT NULL,
    cross_sell_opportunity TEXT NOT NULL,
    do_not_call_flag TEXT NOT NULL
);
CREATE TABLE call_scenarios (
    scenario_id TEXT PRIMARY KEY,
    scenario_name TEXT NOT NULL,
    retailer_statement_or_setup TEXT NOT NULL,
    expected_agent_behaviour TEXT NOT NULL,
    pass_criteria TEXT NOT NULL
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

REFERENCE_TABLES = [
    "purchase_history", "distributor_inventory", "retailer_preferences",
    "call_scenarios", "retailers", "products", "meta",
]

# sheet name -> (table, {sheet column: table column})
SHEETS = {
    "Retailer_Master": ("retailers", {
        "Retailer_ID": "retailer_id", "Retailer_Name": "retailer_name", "City": "city",
        "State": "state", "Preferred_Language": "preferred_language", "Outlet_Type": "outlet_type",
        "Retailer_Segment": "retailer_segment", "Distributor_ID": "distributor_id",
        "Synthetic_Contact_ID": "synthetic_contact_id",
        "Estimated_Monthly_Sales_INR": "estimated_monthly_sales_inr"}),
    "Product_Master": ("products", {
        "SKU_ID": "sku_id", "Brand": "brand", "Product_Name": "product_name",
        "Pack_Size": "pack_size", "Category": "category", "MRP_INR": "mrp_inr",
        "Distributor_Billing_Price_INR": "distributor_billing_price_inr",
        "Selling_Unit": "selling_unit", "MOQ_Units": "moq_units"}),
    "Purchase_History": ("purchase_history", {
        "Transaction_ID": "transaction_id", "Retailer_ID": "retailer_id", "SKU_ID": "sku_id",
        "Order_Date": "order_date", "Last_Order_Quantity_Units": "last_order_quantity_units",
        "Previous_Order_Quantity_Units": "previous_order_quantity_units",
        "Average_Monthly_Quantity_Units": "average_monthly_quantity_units",
        "Days_Since_Last_Order": "days_since_last_order"}),
    "Distributor_Inventory": ("distributor_inventory", {
        "Distributor_ID": "distributor_id", "SKU_ID": "sku_id",
        "Available_Stock_Units": "available_stock_units", "Stock_Status": "stock_status",
        "Last_Updated": "last_updated"}),
    "Retailer_Preferences": ("retailer_preferences", {
        "Retailer_ID": "retailer_id", "Preferred_Calling_Window": "preferred_calling_window",
        "Preferred_Language": "preferred_language", "Preferred_Brands": "preferred_brands",
        "Purchase_Frequency_Days": "purchase_frequency_days",
        "Typical_Order_Value_INR": "typical_order_value_inr",
        "Cross_Sell_Opportunity": "cross_sell_opportunity", "Do_Not_Call_Flag": "do_not_call_flag"}),
    "Call_Scenarios": ("call_scenarios", {
        "Scenario_ID": "scenario_id", "Scenario_Name": "scenario_name",
        "Retailer_Statement_or_Setup": "retailer_statement_or_setup",
        "Expected_Agent_Behaviour": "expected_agent_behaviour", "Pass_Criteria": "pass_criteria"}),
}

# Load order respects foreign keys.
LOAD_ORDER = ["Retailer_Master", "Product_Master", "Purchase_History", "Distributor_Inventory",
              "Retailer_Preferences", "Call_Scenarios"]


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.dropna(how="all").copy()
    for col in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[col]):
            df[col] = df[col].dt.strftime("%Y-%m-%d")
        elif df[col].dtype == object:
            df[col] = df[col].map(lambda v: v.strip() if isinstance(v, str) else v)
            # dates stored as datetime objects inside object columns
            df[col] = df[col].map(lambda v: v.strftime("%Y-%m-%d") if hasattr(v, "strftime") else v)
    return df


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path or config.DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def load(workbook: Path | str | None = None, db_path: Path | str | None = None) -> dict[str, int]:
    """Rebuild the reference tables from the workbook. Returns row counts per table."""
    workbook = Path(workbook or config.WORKBOOK_PATH)
    xls = pd.ExcelFile(workbook)
    conn = connect(db_path)
    counts: dict[str, int] = {}
    with conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        for table in REFERENCE_TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.executescript(SCHEMA)
        conn.execute("PRAGMA foreign_keys = ON")
        for sheet in LOAD_ORDER:
            table, cols = SHEETS[sheet]
            df = _clean(pd.read_excel(xls, sheet_name=sheet))
            missing = set(cols) - set(df.columns)
            if missing:
                raise ValueError(f"Sheet {sheet} is missing columns: {sorted(missing)}")
            df = df[list(cols)].rename(columns=cols)
            rows = [tuple(None if pd.isna(v) else (v.item() if hasattr(v, "item") else v) for v in r)
                    for r in df.itertuples(index=False)]
            placeholders = ",".join("?" * len(df.columns))
            conn.executemany(
                f"INSERT INTO {table} ({','.join(df.columns)}) VALUES ({placeholders})", rows)
            counts[table] = len(rows)
        conn.execute("INSERT INTO meta VALUES ('reference_date', ?)", (config.REFERENCE_DATE.isoformat(),))
        conn.execute("INSERT INTO meta VALUES ('source_workbook', ?)", (workbook.name,))
        problems = conn.execute("PRAGMA foreign_key_check").fetchall()
        # Retailer distributor IDs are not a declared FK (no distributor master); check them here.
        unmapped = conn.execute(
            "SELECT DISTINCT r.distributor_id FROM retailers r WHERE NOT EXISTS "
            "(SELECT 1 FROM distributor_inventory d WHERE d.distributor_id = r.distributor_id)").fetchall()
        if problems or unmapped:
            raise ValueError(f"Integrity problems: fk={len(problems)} unmapped_distributors={unmapped}")
    conn.close()
    return counts


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workbook", default=None)
    ap.add_argument("--db", default=None)
    args = ap.parse_args()
    t0 = time.perf_counter()
    counts = load(args.workbook, args.db)
    for table, n in counts.items():
        print(f"{table:24s} {n:5d}")
    print(f"Loaded into {args.db or config.DB_PATH} in {time.perf_counter() - t0:.2f}s "
          f"(reference date {config.REFERENCE_DATE})")


if __name__ == "__main__":
    main()
