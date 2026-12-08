from gtt.data import quality
from gtt.data.load import connect


def test_report_contains_all_findings(db_path):
    findings = quality.collect(connect(db_path))
    ids = [f["id"] for f in findings]
    assert ids == [f"DQ-{i:02d}" for i in range(1, 13)]
    text = quality.render(findings)
    for must in ["R001 Sharma Traders", "R025", "R082", "actual 200", "actual 19",
                 "Handling decision", "2026-11-20", "Boxes"]:
        assert must in text, must
    assert all(f["handling"] for f in findings)
