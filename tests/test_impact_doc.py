"""docs/impact.md 'Data' figures must match scripts/impact_evidence.py (#46)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_impact_doc_matches_evidence(db_path):  # fixture DB: CI has no local gtt.db
    spec = importlib.util.spec_from_file_location("impact_evidence", ROOT / "scripts" / "impact_evidence.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    e = mod.evidence(db_path)
    doc = (ROOT / "docs" / "impact.md").read_text(encoding="utf-8")
    expected = [
        f"{e['planned_today']} of the {e['callable']} callable retailers",
        f"{e['oos_with_alternative']} of {e['pairs']} retailer-SKU pairs",
        f"**{e['retailers_missing_a_preferred_brand']} of {e['retailers']}** retailers",
        f"{e['planned_with_cross_sell']} of {e['planned_today']} planned calls",
        f"**₹{e['cross_sell_value_median']:,.0f}**",
        f"**{e['basket_vs_typical_median']:.2f}×**",
        f"**{e['basket_all_due_vs_typical_median']:.2f}×**",
        f"(₹{e['typical_value_median']:,.0f})",
        f"{e['languages']} languages",
    ]
    missing = [s for s in expected if s not in doc]
    assert not missing, f"impact.md out of date; re-run scripts/impact_evidence.py: {missing}"
    assert e["oos_pairs"] == e["oos_with_alternative"]   # doc claims every OOS usual item has an alternative
