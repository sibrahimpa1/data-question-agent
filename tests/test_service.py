import shutil
import sqlite3

import pytest

from quarry import agent, guard, report
from quarry.platform.auth import Forbidden
from quarry.platform.store import Store
from quarry.service import Service, demo_run

DAY = "2026-11-02"


def svc():
    return Service(Store())


def drain(s, n=6):
    for _ in range(n):
        s.jobs.run_due()
        s.s.clock = (lambda t: (lambda: t))(s.s.clock() + 600)


def test_question_asked_twice_is_answered_once():
    s = svc()
    a = s.ask("marco", "Which region lost margin last month?", DAY)
    b = s.ask("marco", "  which region lost margin last month? ", DAY)
    assert b["duplicate"] and a["id"] == b["id"]
    drain(s)
    assert len(s.s.list("answers")) == 1


def test_model_outage_retries_and_still_answers():
    s = svc()
    s.adapters["Claude"].fail_next(1, ConnectionError("Model API 529: overloaded"))
    j = s.ask("dana", "Return rate for tools, last three months", DAY)
    drain(s)
    job = s.jobs.get(j["id"])
    assert job["status"] == "done" and job["attempts"] == 2
    assert s.s.list("answers")[0]["_status"] == "answer"


def test_each_question_is_audited_with_its_outcome():
    s = svc()
    s.ask("dana", "Which region lost margin last month?", DAY)
    s.ask("marco", "What do we pay the sales reps in the South?", DAY)
    drain(s)
    acts = {(e["actor"], e["action"]) for e in s.audit.entries()}
    assert ("dana", "question.refused") in acts and ("marco", "question.refused") in acts
    rec = {a["user"]: a for a in s.s.list("answers")}
    assert "unit_cost" in rec["dana"]["why"] and "employees" in rec["marco"]["why"]


def test_new_column_is_quarantined_until_classified(tmp_path):
    db = tmp_path / "wh.db"
    shutil.copy(guard.ensure_db(), db)
    con = sqlite3.connect(db)
    con.execute("ALTER TABLE customers ADD COLUMN tax_id TEXT")
    con.commit()
    con.close()
    s = svc()
    s.sync_schema("ravi", DAY)
    drain(s)
    assert {c["column"]: c["_status"] for c in s.s.list("columns")} == {"tax_id": "quarantined", "coupon_code": "quarantined"}
    sql = "SELECT company, tax_id FROM customers LIMIT 3"
    for role in ("finance", "sales"):
        r = guard.run(sql, role, db=db, policy=s.policy())
        assert not r["ok"] and "tax_id" in r["denied"][0]
    assert "tax_id" not in agent.schema_for("finance", s.policy())
    with pytest.raises(Forbidden):
        s.classify("ravi", "customers.tax_id", "allowed")
    s.classify("lena", "customers.tax_id", "finance")
    assert guard.run(sql, "finance", db=db, policy=s.policy())["ok"]
    assert not guard.run(sql, "sales", db=db, policy=s.policy())["ok"]
    s.classify("lena", "customers.tax_id", "allowed")
    assert guard.run(sql, "sales", db=db, policy=s.policy())["ok"]


def test_sync_twice_quarantines_once():
    s = svc()
    s.sync_schema("ravi", DAY)
    s.sync_schema("lena", DAY)
    drain(s)
    assert len(s.s.list("columns")) == 2
    assert sum(e["action"] == "schema.quarantined" for e in s.audit.entries()) == 2


def test_cost_signals_never_reach_sales():
    s = svc()
    s.subscribe("dana", "email", "dana@x.example")
    s.subscribe("marco", "slack", "@marco")
    s.scan("ravi", "2026-10")
    drain(s)
    got = {(d["user"], d["what"]) for d in s.s.list("deliveries")}
    assert ("marco", "Signal S-02") in got and ("dana", "Signal S-02") not in got
    assert ("dana", "Signal S-01") in got
    assert any(e["action"] == "alert.withheld" for e in s.audit.entries())


def test_slack_outage_retries_alert_once():
    s = svc()
    s.subscribe("marco", "slack", "@marco")
    s.adapters["Slack"].fail_next(1, ConnectionError("Slack 503"))
    s.scan("ravi", "2026-10")
    s.scan("ravi", "2026-10")
    drain(s)
    posts = [c for c in s.adapters["Slack"].calls if c["op"] == "chat.postMessage"]
    assert len(posts) == len({d["what"] for d in s.s.list("deliveries")}) + 1   # one failed attempt, then each once


def test_report_cut_for_sales_keeps_only_checked_numbers():
    rep = report.build()
    cut = Service.cut(rep, sees_cost=False)
    assert "margin_pct" not in [k["key"] for k in cut["kpis"]]
    assert all(set(r) == {"region", "revenue"} for r in cut["regions"])
    assert cut["narrative"] and "margin" not in cut["narrative"].lower()
    assert cut["narrative"] in rep["narrative"]
    assert Service.cut(rep, sees_cost=True)["narrative"] == rep["narrative"]


def test_report_bounce_goes_to_errors_and_only_admin_drops_it():
    s = svc()
    with pytest.raises(Forbidden):
        s.send_report("dana")
    s.send_report("ravi")
    drain(s)
    sent = {d["user"]: d for d in s.s.list("deliveries")}
    assert set(sent) == {"marco", "dana", "ravi"} and sent["dana"]["cut"] and not sent["marco"]["cut"]
    dead = s.jobs.list("dead")
    assert len(dead) == 1 and "550" in dead[0]["last_error"]
    with pytest.raises(Forbidden):
        s.error_action("ravi", dead[0]["id"], "drop")
    s.error_action("lena", dead[0]["id"], "drop")
    assert s.jobs.get(dead[0]["id"])["status"] == "dropped"


def test_roles():
    s = svc()
    with pytest.raises(Forbidden):
        s.ask("lena", "Total revenue last month", DAY)
    with pytest.raises(Forbidden):
        s.update_setting("dana", "signals_channel", "#x")
    s.update_setting("lena", "signals_channel", "#x")
    assert s.s.setting("signals_channel") == "#x"
    with pytest.raises(ValueError):
        s.subscribe("dana", "fax", "123")


def test_demo_is_deterministic_and_chain_intact():
    a, b = demo_run(), demo_run()
    ha = [e["hash"] for e in a.audit.entries(limit=1000)]
    assert ha == [e["hash"] for e in b.audit.entries(limit=1000)]
    assert a.audit.verify()["ok"]
    assert not a.jobs.list("dead")


def test_api():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from quarry.api import make_app
    c = TestClient(make_app(svc(), today=lambda: DAY))
    r = c.post("/api/ask", json={"question": "Which region lost margin last month?"}, headers={"X-User": "dana"})
    assert r.status_code == 200 and r.json()["answer"]["_status"] == "refused"
    assert c.post("/api/ask", json={"question": "x"}, headers={"X-User": "lena"}).status_code == 403
    assert c.post("/api/schema/sync", headers={"X-User": "ravi"}).status_code == 202
    c.post("/api/worker/run", headers={"X-User": "ravi"})
    assert c.put("/api/schema/columns/orders.coupon_code", json={"class": "allowed"}, headers={"X-User": "lena"}).json()["_status"] == "allowed"
    assert c.put("/api/schema/columns/orders.coupon_code", json={"class": "bogus"}, headers={"X-User": "lena"}).status_code == 409
    assert c.get("/api/health").json()["audit"]["ok"]
