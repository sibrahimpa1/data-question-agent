"""Corrections that teach and pinned-answer diffs: the pure code behind them, and the warehouse loads."""
import pytest

from quarry import learn, pins, warehouse
from quarry.questions import QUESTIONS, REFERENCE

Q = {q["id"]: q for q in QUESTIONS}


def test_corrections_add_the_condition_and_two_questions_make_a_definition():
    assert learn.metrics(Q["Q-10"]["sql"]) == ["revenue"] and learn.metrics(Q["Q-11"]["sql"]) == ["margin", "revenue"]
    one = [{"question": "Total revenue last month", "by": "ravi", "metrics": ["revenue"], "added": [["status", "completed"]]}]
    assert learn.suggestions(one) == []                                     # one correction is a fix, not a pattern
    two = one + [{"question": "Revenue by channel last month", "by": "ravi", "metrics": ["revenue"], "added": [["status", "completed"]]}]
    (d,) = learn.suggestions(two)
    assert d["id"] == "revenue:status=completed" and len(d["questions"]) == 2
    assert learn.suggestions(two, applied=[d["id"]]) == [] and learn.suggestions(two, dismissed=[d["id"]]) == []


def test_enforced_definition_gives_the_reference_answer():
    from quarry import guard
    d = {"metric": "revenue", "column": "status", "value": "completed"}
    for qid in ("Q-10", "Q-16", "Q-17"):
        fixed = learn.enforce(Q[qid]["sql"], d)
        got, ref = guard.run(fixed, "finance"), guard.run(REFERENCE[qid], "finance")
        assert sorted(map(tuple, got["rows"])) == sorted(map(tuple, ref["rows"])), qid
    assert learn.enforce(Q["Q-03"]["sql"], d) is None                       # already follows it: untouched
    assert learn.enforce("SELECT 1", d) is None                              # computes no revenue


def test_pin_diff_lines_up_rows_and_only_material_changes_alert():
    old = {"columns": ["channel", "revenue"], "rows": [["Web", 100.0], ["Phone", 50.0]]}
    new = {"columns": ["channel", "revenue"], "rows": [["Web", 92.0], ["Phone", 50.5], ["Fax", 1.0]]}
    ch = pins.diff(old, new)
    assert [c["row"] for c in ch][:2] == ["Fax", "Web"] and ch[1]["change_pct"] == -8.0
    big = pins.material(ch, 2.0)
    assert {c["row"] for c in big} == {"Web", "Fax"}                         # Phone +1% stays quiet
    assert "Web revenue 100.0 → 92.0 (-8.0%)" in pins.explain("Revenue by channel", [ch[1]], "L-1")


def test_warehouse_load_is_applied_to_a_copy(tmp_path):
    from quarry import guard
    out = warehouse.apply_load(guard.ensure_db(), tmp_path / "w.db", "L-1102-0630")
    base = guard.run("SELECT COUNT(*) FROM orders WHERE status='cancelled'", "finance")["rows"][0][0]
    after = guard.run("SELECT COUNT(*) FROM orders WHERE status='cancelled'", "finance", db=out)["rows"][0][0]
    assert after == base + 14
    with pytest.raises(KeyError):
        warehouse.apply_load(guard.ensure_db(), tmp_path / "x.db", "L-unknown")


def test_evals_cover_learning_and_pin_drift():
    from quarry import evals
    assert evals.learning()["ok"] and evals.pin_drift()["ok"]
