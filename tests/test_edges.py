"""What goes wrong on the second day: a load that arrives out of order, a question asked again after the data moved,
a crash between two writes, an empty result, a pin longer than a screen, a name nobody should be able to guess."""
import shutil
import sqlite3

import pytest

from quarry import explain, guard, learn, pins, report, warehouse, web
from quarry import semantic as S
from quarry.service import CORRECTIONS, signed

from .test_round2 import DAY, asked, drain, make

LAST = {"rel": "months", "n": 1}
TOTAL = "Total revenue last month"


def load(s, clock, *ids):
    for i in ids:
        s.load_webhook(*signed(s, {"load": i}))
        drain(s, clock)


def changed(tmp_path, *sql):
    db = tmp_path / "changed.db"
    shutil.copy(guard.ensure_db(), db)
    con = sqlite3.connect(db)
    for q in sql:
        con.execute(q)
    con.commit()
    con.close()
    return db


# ---------------------------------------------------------------- the same question on the same day

def test_a_question_asked_again_after_a_load_gets_the_new_number():
    s, clock = make()
    before = asked(s, "marco", TOTAL, clock)
    load(s, clock, "L-0861")
    s.review("ravi", before["key"], "corrected", CORRECTIONS[TOTAL])
    again = s.ask("marco", TOTAL, DAY)
    assert again["duplicate"] is False
    drain(s, clock)
    now = s.s.get("answers", s.jobs.get(again["id"])["payload"]["key"])
    assert now["verified_by"] == "ravi" and now["result"] != before["result"]
    assert s.ask("marco", TOTAL, DAY)["duplicate"] is True       # and still once while nothing has changed


def test_answer_keys_do_not_depend_on_where_the_files_are():
    keys = []
    for _ in range(2):                                  # each service keeps its warehouses in a folder of its own
        s, clock = make()
        load(s, clock, "L-0861")
        keys.append(s.jobs.get(s.ask("marco", TOTAL, DAY)["id"])["payload"]["key"])
    assert keys[0] == keys[1]


def test_a_question_that_failed_can_be_asked_again():
    s, clock = make()
    s.adapters["Claude"].fail_next(4, ConnectionError("Model API 529: overloaded"))
    job = s.ask("marco", TOTAL, DAY)
    drain(s, clock, 12)
    assert s.jobs.get(job["id"])["status"] == "dead"
    s.ask("marco", TOTAL, DAY)
    drain(s, clock)
    assert [a["_status"] for a in s.s.list("answers")] == ["answer"]


@pytest.mark.parametrize("sql", ["SELECT channel, COUNT(*) AS n FROM orders WHERE status='lost' GROUP BY 1",
                                 "SELECT SUM(qty) AS units FROM order_items WHERE qty < 0"])
def test_a_question_with_nothing_to_count_is_answered(sql):
    s, clock = make()
    a = asked(s, "marco", TOTAL, clock)
    s.review("ravi", a["key"], "corrected", sql)
    got = s.ask("dana", TOTAL, DAY)
    drain(s, clock, 12)
    assert s.jobs.get(got["id"])["status"] == "done"
    rec = next(x for x in s.s.list("answers") if x["user"] == "dana")
    assert rec["answer"] == "Nothing matches that question."


# ---------------------------------------------------------------- loads

def test_loads_that_finish_out_of_order_are_all_kept():
    s, clock = make()
    s.adapters["Warehouse (Snowflake)"].fail_next(1, ConnectionError("warehouse busy"))
    s.load_webhook(*signed(s, {"load": "L-0861"}))
    s.jobs.run_due()                                   # fails, retries in a minute
    clock.t += 5
    s.load_webhook(*signed(s, {"load": "L-0862"}))
    s.jobs.run_due()
    drain(s, clock, 10)
    assert len(s.s.list("loads", "applied")) == 2
    r = guard.run("SELECT COUNT(coupon_code) FROM orders", "finance", db=s.warehouse())
    assert r["ok"] and r["rows"][0][0] > 0


def test_a_crash_after_a_load_was_applied_still_refreshes_the_pins(monkeypatch):
    s, clock = make()
    a = asked(s, "marco", TOTAL, clock)
    s.pin("marco", a["key"])
    real, left = s.jobs.enqueue, [1]

    def flaky(kind, *a, **kw):
        if kind == "pins.refresh" and left:
            left.pop()
            raise ConnectionError("the process stopped here")
        return real(kind, *a, **kw)
    monkeypatch.setattr(s.jobs, "enqueue", flaky)
    load(s, clock, "L-0861")
    drain(s, clock, 6)
    assert s.s.list("pins")[0]["load"] == "L-0861"


# ---------------------------------------------------------------- pins

def test_a_pin_taken_off_can_be_pinned_again():
    s, clock = make()
    p = s.pin("marco", sql="SELECT COUNT(*) AS n FROM orders", title="Orders")
    s.unpin("marco", p["id"])
    s.pin("marco", sql="SELECT COUNT(*) AS n FROM orders", title="Orders")
    assert [x["id"] for x in s.pins_of("marco")] == [p["id"]]


def test_a_long_pin_that_did_not_change_stays_quiet():
    s, clock = make()
    s.pin("marco", sql="SELECT 'order ' || id AS name, customer_id FROM orders ORDER BY id LIMIT 300", title="Orders by hand")
    load(s, clock, "L-0862")
    pin = s.s.list("pins")[0]
    assert pin["_status"] == "active" and pin["history"][-1]["outcome"] == "same"


def test_a_number_that_was_nothing_is_reported():
    s, clock = make()
    s.pin("marco", sql="SELECT COUNT(*) AS partial_orders FROM orders WHERE status='partial'", title="Part shipments")
    load(s, clock, "L-0863")
    drain(s, clock, 10)
    sent = [d for d in s.s.list("deliveries") if d["what"] == "Pin changed"]
    assert len(sent) == 1 and "partial orders 0 → " in sent[0]["text"]
    assert "nothing → 5" in pins.explain("x", [{"row": "(total)", "column": "n", "before": None, "after": 5, "change_pct": None}], "L")


def test_an_alert_lost_in_a_crash_is_sent_on_the_retry(monkeypatch):
    s, clock = make()
    s.review("ravi", asked(s, "marco", TOTAL, clock)["key"], "corrected", CORRECTIONS[TOTAL])
    s.pin("marco", s.s.list("answers")[0]["key"])
    real, left = s.jobs.enqueue, [1]

    def flaky(kind, *a, **kw):
        if kind == "pin.notify" and left:
            left.pop()
            raise ConnectionError("the process stopped here")
        return real(kind, *a, **kw)
    monkeypatch.setattr(s.jobs, "enqueue", flaky)
    load(s, clock, "L-0861")
    drain(s, clock, 6)
    assert len([d for d in s.s.list("deliveries") if d["what"] == "Pin changed"]) == 1


def test_rows_with_the_same_name_are_all_compared():
    old = {"columns": ["name", "n"], "rows": [["A", 1], ["A", 2]]}
    got = pins.diff(old, {"columns": ["name", "n"], "rows": [["A", 9], ["A", 2]]})
    assert [(c["before"], c["after"]) for c in got] == [(1, 9)]


# ---------------------------------------------------------------- signals

def test_the_scan_runs_every_night_and_repeats_no_alert():
    s, clock = make()
    s.subscribe("ravi", "slack", "#x")
    first = s.schedule()[0]
    drain(s, clock)
    sent = len(s.adapters["Slack"].calls)
    assert sent
    clock.t += 86400
    second = s.schedule()[0]
    assert first["duplicate"] is False and second["duplicate"] is False
    drain(s, clock)
    assert len(s.adapters["Slack"].calls) == sent


def test_a_new_signal_is_sent_even_when_it_takes_an_old_ones_number(monkeypatch):
    from quarry import insights
    s, clock = make()
    s.subscribe("ravi", "slack", "#x")
    one = {"id": "S-01", "metric": "Return rate", "segment": "Saw", "month": "2026-10", "text": "Saw rose.", "z": 5, "related": [], "region": None}
    monkeypatch.setattr(insights, "scan", lambda db=None: [one])
    s.schedule()
    drain(s, clock)
    monkeypatch.setattr(insights, "scan", lambda db=None: [dict(one, segment="Drill", text="Drill rose."), dict(one, id="S-02")])
    clock.t += 86400
    s.schedule()
    drain(s, clock)
    assert sorted(d["text"] for d in s.s.list("deliveries")) == ["Drill rose.", "Saw rose."]


# ---------------------------------------------------------------- the Monday report

def test_a_region_without_sales_last_week_is_not_compared_with_another(tmp_path):
    db = changed(tmp_path, f"DELETE FROM orders WHERE order_date BETWEEN '{report.PREV[0]}' AND '{report.PREV[1]}' "
                           "AND customer_id IN (SELECT id FROM customers WHERE region_id=(SELECT id FROM regions WHERE name='East'))")
    rows = {r["region"]: r for r in report.build(db)["regions"]}
    was = {r["region"]: r for r in report.build()["regions"]}
    assert rows["East"]["margin_before"] is None and rows["East"]["change"] is None
    assert rows["North"]["margin_before"] == was["North"]["margin_before"]


def test_a_week_without_orders_still_makes_a_report(tmp_path):
    db = changed(tmp_path, f"DELETE FROM orders WHERE order_date BETWEEN '{report.PREV[0]}' AND '{report.PREV[1]}'")
    rep = report.build(db)
    assert all(k["change"] is None and not k["flag"] for k in rep["kpis"]) and len(rep["regions"]) == 4


# ---------------------------------------------------------------- what if

def test_a_line_given_away_does_not_break_a_what_if(tmp_path):
    db = changed(tmp_path, "UPDATE order_items SET discount=1.0 WHERE order_id=(SELECT MAX(id) FROM orders WHERE status='completed')")
    ctx = S.Ctx("finance", db)
    out = explain.scenario(S.check({"metric": "revenue", "period": LAST}, ctx), ctx, [{"what": "discount", "to": 10, "where": {}}], response=1.5)
    assert out["kind"] == "scenario" and out["now"]["revenue"] > 0


# ---------------------------------------------------------------- names

def test_a_regional_role_cannot_find_out_who_buys_elsewhere():
    fin = guard.run("SELECT c.company, r.name FROM customers c JOIN regions r ON r.id=c.region_id", "finance")["rows"]
    theirs = next(c for c, r in fin if r == "North")
    ours = next(c for c, r in fin if r == "South")
    south = S.Ctx("south")
    spec = lambda who: {"metric": "revenue", "period": LAST, "where": {"customer": [who]}}  # noqa: E731
    S.check(spec(ours), south)
    said = []
    for name in (theirs, "No Such Company"):
        with pytest.raises(S.Bad) as e:
            S.check(spec(name), south)
        said.append(str(e.value))
    assert said[0] == said[1]
    out = web.call("ask", {"ctx": {"role": "south"}, "question": f"Revenue for {theirs} last month"})
    assert "customer" not in ((out.get("spec") or {}).get("where") or {})


# ---------------------------------------------------------------- definitions

@pytest.mark.parametrize("where", ["(o.status='completed' OR o.channel='Web')", "NOT o.status='completed'",
                                   "o.channel<>'x' -- status='completed'"])
def test_a_definition_is_not_taken_as_met_when_the_condition_does_not_hold(where):
    d = {"metric": "revenue", "column": "status", "value": "completed"}
    sql = f"SELECT SUM(oi.qty*oi.unit_price*(1-oi.discount)) FROM orders o JOIN order_items oi ON oi.order_id=o.id WHERE {where}\n"
    assert learn.breaks(sql, d)
