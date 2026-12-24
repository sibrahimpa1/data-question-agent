"""Round 2: corrections that teach, metric definitions, pins re-run on each warehouse load, the signed load
webhook, API keys, rate limits, settings ranges, the paged question log, exports, webhooks and the worker."""
import json

import pytest

from quarry.platform.auth import Forbidden
from quarry.platform.store import Store
from quarry.questions import QUESTIONS
from quarry.service import CORRECTIONS, COUPON_SQL, HOOK_URL, Service, demo_run, signed

DAY = "2026-11-02"
Q = {q["id"]: q for q in QUESTIONS}


class Clock:
    def __init__(self, t=1793599200.0):
        self.t = t

    def __call__(self):
        return self.t


def make():
    clock = Clock()
    s = Service(Store(clock=clock), token=lambda n: "k" * n)
    return s, clock


def drain(s, clock, n=6):
    for _ in range(n):
        s.jobs.run_due()
        clock.t += 120


def asked(s, user, q, clock):
    s.ask(user, q, DAY)
    drain(s, clock)
    return next(a for a in s.s.list("answers", limit=1000) if a["user"] == user and a["question"] == q)


# ---------------------------------------------------------------- reviews, definitions

def test_only_analysts_review_and_the_correction_must_pass_the_guard():
    s, clock = make()
    a = asked(s, "marco", "Total revenue last month", clock)
    with pytest.raises(Forbidden):
        s.review("dana", a["key"], "corrected", CORRECTIONS["Total revenue last month"])
    with pytest.raises(ValueError):
        s.review("ravi", a["key"], "corrected", "SELECT email FROM customers")  # personal data: refused
    with pytest.raises(ValueError):
        s.review("ravi", a["key"], "corrected", a["sql"])                        # not a correction
    c = s.review("ravi", a["key"], "corrected", CORRECTIONS["Total revenue last month"], note="Cancelled orders aren't revenue.")
    assert c["added"] == [["status", "completed"]] and c["change_pct"] == -3.3
    # From now on the verified query answers that question, for any role that may read what it reads.
    d = asked(s, "dana", "Total revenue last month", clock)
    assert d["verified_by"] == "ravi" and d["result"] == [[213940.95]]


def test_definition_suggested_what_if_and_applied_by_the_analyst_only():
    s, clock = make()
    keys = {q: asked(s, "marco", q, clock)["key"] for q in CORRECTIONS}
    wrong = asked(s, "dana", "Web revenue in Q3", clock)
    assert wrong["result"] == [[294480.9]]
    for q, sql in CORRECTIONS.items():
        s.review("ravi", keys[q], "corrected", sql)
    (sug,) = s.suggestions("ravi")
    wi = s.what_if("ravi", sug["id"])["affected"]
    assert [(w["question"], w["before"], w["after"]) for w in wi] == [("Web revenue in Q3", 294480.9, 284494.25)]
    with pytest.raises(Forbidden):
        s.decide_definition("marco", sug["id"], "apply")
    s.decide_definition("ravi", sug["id"], "apply")
    assert s.suggestions("ravi") == []
    fixed = asked(s, "marco", "Web revenue in Q3", clock)
    assert fixed["result"] == [[284494.25]] and "status = 'completed'" in fixed["definition"]
    assert any(e["action"] == "definition.applied" for e in s.audit.entries())


# ---------------------------------------------------------------- loads and pins

def test_signed_load_webhook_is_handled_once_and_refuses_forgeries():
    s, clock = make()
    evt = {"load": "L-0861", "tables": ["orders"]}
    h, body = signed(s, evt)
    assert s.load_webhook(h, body)["duplicate"] is False
    assert s.load_webhook(h, body) == {"duplicate": True}
    with pytest.raises(PermissionError):
        s.load_webhook(*signed(s, evt, secret="wrong-secret-xxxxxxxx", load_id="L-x"))
    with pytest.raises(PermissionError):
        s.load_webhook(*signed(s, evt, at=clock.t - 3600, load_id="L-y"))   # outside the age window
    drain(s, clock)
    assert [x["load"] for x in s.s.list("loads", "applied")] == ["L-0861"]
    assert {c["column"] for c in s.s.list("columns", limit=100)} == {"tax_id", "coupon_code"}  # quarantined by the load's sync


def test_load_re_runs_pins_alerts_once_only_past_threshold_and_pauses_what_owner_cant_read():
    s, clock = make()
    s.subscribe_webhook("lena", HOOK_URL, ["pin.changed", "pin.paused"])
    for q, sql in CORRECTIONS.items():
        a = asked(s, "marco", q, clock)
        s.review("ravi", a["key"], "corrected", sql)
        s.pin("marco", a["key"])
    aov = asked(s, "dana", "Average order value by channel this year", clock)
    s.pin("dana", aov["key"])
    s.load_webhook(*signed(s, {"load": "L-0861"}))
    drain(s, clock, 10)
    by = {p["title"]: p for p in s.s.list("pins", limit=100)}
    assert by["Revenue by channel last month"]["_status"] == "changed"
    assert by["Revenue by channel last month"]["history"][-1]["changes"][0]["row"] == "Web"
    assert by["Average order value by channel this year"]["_status"] == "active"           # moved under 2%: quiet
    assert by["Average order value by channel this year"]["history"][-1]["outcome"] == "moved"
    sent = [d for d in s.s.list("deliveries", limit=100) if d["what"].startswith("Pin")]
    assert sorted(d["user"] for d in sent) == ["marco", "marco"]
    # Coupon codes: allowed, pinned by Dana, then narrowed to finance. The next load pauses her pin.
    s.classify("lena", "orders.coupon_code", "allowed")
    p = s.pin("dana", sql=COUPON_SQL, title="Coupons")
    s.classify("lena", "orders.coupon_code", "finance")
    s.load_webhook(*signed(s, {"load": "L-0862"}))
    drain(s, clock, 10)
    p = s.s.get("pins", p["id"])
    assert p["_status"] == "paused" and "coupon_code" in p["paused_why"]
    events = [e["event"] for e in s.adapters["Outgoing webhooks"].log]
    assert events.count("pin.changed") == 2 and events.count("pin.paused") == 1
    # A second load with no changes doesn't alert anyone again.
    assert len([d for d in s.s.list("deliveries", limit=100) if d["what"] == "Pin changed"]) == 2


def test_pins_belong_to_their_owner_and_refused_sql_cant_be_pinned():
    s, clock = make()
    a = asked(s, "marco", "Total revenue last month", clock)
    with pytest.raises(KeyError):
        s.pin("dana", a["key"])
    with pytest.raises(ValueError):
        s.pin("dana", sql="SELECT name, unit_cost FROM products", title="Costs")
    with pytest.raises(Forbidden):
        s.pin("lena", sql="SELECT 1", title="x")
    p = s.pin("marco", a["key"])
    assert s.pin("marco", a["key"])["id"] == p["id"]                          # pinning twice keeps one pin
    with pytest.raises(KeyError):
        s.export_csv("dana", "pin-" + p["id"])
    assert s.export_csv("marco", "pin-" + p["id"]).splitlines()[0] == "revenue"


# ---------------------------------------------------------------- platform

def test_settings_have_ranges_and_secrets_stay_hidden():
    s, _ = make()
    for k, v in (("pin_change_pct", 0), ("max_rows", 10 ** 6), ("rate_per_minute", True), ("signals_channel", "sales"),
                 ("report_recipients", [["marco", "fax"]]), ("load_secret", "short")):
        with pytest.raises(ValueError):
            s.update_setting("lena", k, v)
    s.update_setting("lena", "load_secret", "a-much-longer-shared-secret")
    assert s.settings()["load_secret"] == "(set)"
    assert "a-much-longer" not in json.dumps(s.audit.entries())


def test_paged_question_log_and_exports():
    s, clock = make()
    for q in ("Total revenue last month", "Revenue by channel last month", "Web revenue in Q3"):
        asked(s, "marco", q, clock)
    asked(s, "dana", "Which region lost margin last month?", clock)
    page = s.answers("ravi", limit=2)
    assert page["total"] == 4 and len(page["items"]) == 2 and page["items"][0]["question"] == "Which region lost margin last month?"
    assert s.answers("ravi", q="revenue")["total"] == 3 and s.answers("ravi", kind="refused")["total"] == 1
    assert s.answers("ravi", user="dana")["items"][0]["user"] == "dana"
    csv_ = s.export_csv("ravi", "answers")
    assert csv_.startswith("at,user,question,outcome") and "Web revenue in Q3" in csv_
    with pytest.raises(Forbidden):
        s.export_csv("dana", "audit")


def test_migrations_are_ordered_and_idempotent(tmp_path):
    st = Store(str(tmp_path / "q.db"))
    assert st.schema_version() == 4 and st.migrate() == []


def test_worker_schedule_is_idempotent():
    s, clock = make()                                   # Monday 2026-11-02 06:00 UTC
    a = s.schedule()
    assert a[0]["duplicate"] is False and len(a) == 1   # before 07:00: the scan only
    clock.t += 3 * 3600
    b = s.schedule()
    assert b[0]["duplicate"] is True and b[1]["duplicate"] is False
    assert s.jobs.get(a[0]["id"])["payload"] == {"month": "2026-10"}


def test_api_keys_rate_limits_and_new_endpoints():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from quarry.api import make_app
    s, clock = make()
    c = TestClient(make_app(s, today=lambda: DAY))
    assert c.post("/api/keys", json={"user": "ravi", "label": "Hex"}, headers={"X-User": "dana"}).status_code == 403
    k = c.post("/api/keys", json={"user": "ravi", "label": "Hex"}, headers={"X-User": "lena"}).json()
    assert k["key"].startswith("qy_")
    r = c.post("/api/ask", json={"question": "Total revenue last month"}, headers={"X-API-Key": k["key"]})
    akey = r.json()["answer"]["key"]
    assert c.post(f"/api/answers/{akey}/review", json={"verdict": "corrected", "sql": CORRECTIONS["Total revenue last month"]},
                  headers={"X-API-Key": k["key"]}).json()["added"] == [["status", "completed"]]
    assert c.get("/api/answers?q=revenue", headers={"X-User": "marco"}).json()["total"] == 1
    assert c.post("/api/pins", json={"answer": akey}, headers={"X-User": "ravi"}).status_code == 201
    assert len(c.get("/api/pins", headers={"X-User": "ravi"}).json()) == 1
    h, body = signed(s, {"load": "L-0861"})
    assert c.post("/api/hooks/warehouse", content=body, headers=h).status_code == 202
    assert c.post("/api/hooks/warehouse", content=body, headers=dict(h, **{"X-Quarry-Signature": "0" * 64, "X-Load-Id": "z"})).status_code == 401
    assert c.get("/api/export/audit.csv", headers={"X-User": "lena"}).text.startswith("seq,actor")
    assert c.put("/api/settings/pin_change_pct", json={"value": 99}, headers={"X-User": "lena"}).status_code == 409
    c.delete(f"/api/keys/{k['id']}", headers={"X-User": "lena"})
    assert c.get("/api/pins", headers={"X-API-Key": k["key"]}).status_code == 401
    s.update_setting("lena", "rate_per_minute", 5)
    codes = [c.get("/api/pins", headers={"X-User": "marco"}).status_code for _ in range(7)]
    assert codes[-1] == 429 and codes[0] == 200


def test_demo_round_two_story():
    s = demo_run()
    sn = s.snapshot()
    assert sn["verify"]["ok"] and s.jobs.counts().get("dead", 0) == 0
    st = {p["title"]: p["_status"] for p in sn["pins"]}
    assert st == {"Total revenue last month": "active", "Revenue by channel last month": "active",
                  "Average order value by channel this year": "active", "Gross margin by category in October": "active",
                  "Coupon orders by channel in October": "paused"}
    assert [d["_status"] for d in sn["definitions"]] == ["applied"]
    out = [h["outcome"] for h in sn["webhook_log"]]
    assert sorted(out) == ["accepted", "accepted", "duplicate", "rejected"]
    assert [d["ok"] for d in sn["webhook_deliveries"]][:2] == [False, True]   # a 503, then the retry


def test_live_page_carries_round_two():
    from pathlib import Path

    from quarry import sitebuild
    v = sitebuild.svc_payload()
    assert {p["status"] for p in v["pins"]} == {"active", "paused"}
    assert v["definitions"][0]["what_if"][0]["question"] == "Web revenue in Q3"
    assert v["reviewed"]["total revenue last month"]["after"] == 213940.95
    html = (Path(__file__).resolve().parent.parent / "site" / "index.html").read_text()
    for marker in ('id="ticker"', 'class="sheets"', "QuarryDesk", "data-v=\"pins\"", "data-v=\"review\"", "round2-evals", "quarry.tour.v2"):
        assert marker in html, marker
