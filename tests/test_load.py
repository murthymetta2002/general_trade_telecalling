from datetime import date

from gtt import config
from gtt.data import load as loader

EXPECTED = {"retailers": 100, "products": 20, "purchase_history": 1000,
            "distributor_inventory": 200, "retailer_preferences": 100, "call_scenarios": 19}


def test_row_counts(conn):
    for table, n in EXPECTED.items():
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == n, table


def test_foreign_keys_resolve(conn):
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    orphan = conn.execute(
        "SELECT COUNT(*) FROM retailers r WHERE NOT EXISTS (SELECT 1 FROM distributor_inventory d "
        "WHERE d.distributor_id = r.distributor_id)").fetchone()[0]
    assert orphan == 0


def test_reference_date_matches_days_since_last_order(conn):
    assert conn.execute("SELECT value FROM meta WHERE key='reference_date'").fetchone()[0] == "2026-11-20"
    ref = config.REFERENCE_DATE
    for row in conn.execute("SELECT order_date, days_since_last_order FROM purchase_history"):
        assert (ref - date.fromisoformat(row["order_date"])).days == row["days_since_last_order"]


def test_reload_is_identical(tmp_path):
    a, b = tmp_path / "a.db", tmp_path / "b.db"
    loader.load(db_path=a)
    loader.load(db_path=b)
    loader.load(db_path=b)  # reload in place
    dump = lambda p: list(loader.connect(p).iterdump())
    assert dump(a) == dump(b)


def test_reload_keeps_runtime_tables(tmp_path):
    p = tmp_path / "rt.db"
    loader.load(db_path=p)
    c = loader.connect(p)
    c.execute("CREATE TABLE orders_runtime (x INTEGER)")
    c.execute("INSERT INTO orders_runtime VALUES (1)")
    c.commit(); c.close()
    loader.load(db_path=p)
    assert loader.connect(p).execute("SELECT COUNT(*) FROM orders_runtime").fetchone()[0] == 1
