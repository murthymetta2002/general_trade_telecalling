"""docs/scale.md must show exactly what scripts/cost_model.py computes (#44)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cost_model", ROOT / "scripts" / "cost_model.py")
cm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cm)


def test_doc_tables_match_model():
    doc = (ROOT / "docs" / "scale.md").read_text(encoding="utf-8")
    rows = [l for l in cm.markdown().splitlines() if l.startswith("| ") and "---" not in l]
    missing = [r for r in rows if r not in doc]
    assert not missing, "scale.md is out of date; re-run scripts/cost_model.py:\n" + "\n".join(missing)


def test_model_sanity():
    s = cm.summary(cm.A)
    assert s["peak_concurrency"] > s["avg_concurrency"]
    assert abs(sum(cm.per_call(cm.A).values()) - s["cost_per_call"]) < 1e-9
    cheaper = cm.summary({**cm.A, "cached_share": 0.8})
    assert cheaper["cost_per_call"] < s["cost_per_call"]
