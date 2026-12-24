"""The metric layer: what a question is read as, whether the arithmetic holds, and what happens when definitions,
columns or the warehouse change."""
import json

import pytest

from quarry import explain, guard, live, reader, warehouse, web
from quarry import semantic as S
from quarry.platform.auth import Forbidden
from quarry.platform.store import Store
from quarry.service import Service, signed

LAST = {"rel": "months", "n": 1}
FIN = S.Ctx("finance")


def read(q, ctx=FIN):
    r = reader.read(q, ctx)
    assert r["kind"] == "spec", (q, r)
    return r


def ask(q, role="finance", **kw):
    return reader.ask(q, S.Ctx(role, **kw))


def spec(metric="revenue", ctx=FIN, **kw):
    return S.check(dict({"metric": metric, "period": LAST}, **kw), ctx)


class Clock:
    t = 1793599200.0

    def __call__(self):
        return self.t


def service():
    clock = Clock()
    return Service(Store(clock=clock), token=lambda n: "k" * n), clock


def drain(s, clock, n=6):
    for _ in range(n):
        s.jobs.run_due()
        clock.t += 120


# ---------------------------------------------------------------- reading a question

@pytest.mark.parametrize("q,want", [
    ("Which region lost margin last month?", dict(metric="margin", by=["region"], sort="worst", compare="previous", period=LAST)),
    ("Top 5 products by revenue in October", dict(metric="revenue", by=["product"], top=5, period={"from": "2026-10-01", "to": "2026-10-31"})),
    ("worst 3 products by margin this year", dict(metric="margin", by=["product"], top=3, sort="low", period={"rel": "ytd"})),
    ("web revenue in Q3 vs Q2", dict(where={"channel": ["Web"]}, compare={"from": "2026-04-01", "to": "2026-06-30"}, period={"from": "2026-07-01", "to": "2026-09-30"})),
    ("revenue excluding web last month", {"not": {"channel": ["Web"]}, "where": {}}),
    ("orders in October vs last year", dict(metric="orders", compare="year")),
    ("why did margin fall from September to October", dict(metric="margin", period={"from": "2026-10-01", "to": "2026-10-31"}, compare={"from": "2026-09-01", "to": "2026-09-30"})),
    ("sales by region and month in 2026", dict(by=["month", "region"], period={"from": "2026-01-01", "to": "2026-10-31"})),
    ("revenue from November 2025 to February 2026", dict(period={"from": "2025-11-01", "to": "2026-02-28"})),
    ("sales rep orders last week", dict(metric="orders", where={"channel": ["Sales rep"]}, period={"rel": "weeks", "n": 1})),
    ("return rate for drills in september", dict(metric="return_rate", where={"product": ["Cordless Drill 18V", "Hammer Drill Pro"]})),
])
def test_questions_are_read_as_meant(q, want):
    r = read(q)
    assert {k: r["spec"].get(k) for k in want} == want and r["unused"] == []


def test_words_that_were_not_used_are_reported():
    assert read("Marketing spend vs revenue by month this year")["unused"] == ["marketing", "spend"]
    assert read("revenue by weekday")["unused"] == ["weekday"]
    assert ask("what is the weather")["kind"] == "unknown"


def test_a_vague_question_gets_figures_to_choose_from():
    a = ask("how is South doing?")
    assert a["kind"] == "clarify" and len(a["options"]) == 3 and all(o["spec"]["where"] == {"region": ["South"]} and o["value"] for o in a["options"])


def test_sensitive_words_go_to_the_guard():
    assert "personal data" in ask("Email addresses of our top 10 customers")["why"]
    assert "employees" in ask("What do we pay the sales reps?")["why"]
    assert ask("unit cost by product", "sales")["kind"] == "refused"


def test_every_reading_carries_its_own_value():
    a = ask("revenue last quarter")
    by = {(r["slot"], r["name"]): r for r in a["readings"]}
    assert by[("metric", "Net revenue")]["used"] and by[("period", "Q3 2026")]["used"]
    booked = guard.run("SELECT ROUND(SUM(oi.qty*oi.unit_price*(1-oi.discount)),2) FROM orders o JOIN order_items oi ON oi.order_id=o.id "
                       "WHERE o.order_date BETWEEN '2026-07-01' AND '2026-09-30'", "finance")["rows"][0][0]
    r = by[("metric", "Booked revenue")]
    assert r["value"] == booked and r["change"] == round(100 * (booked - a["total"]) / a["total"], 1)
    assert by[("period", "October 2026")]["change"] is None                   # one month against three isn't a difference


# ---------------------------------------------------------------- specs and SQL

@pytest.mark.parametrize("bad", [
    None, [], {}, {"metric": "x", "period": LAST}, {"metric": ["revenue"], "period": LAST}, {"metric": "revenue"}, {"metric": "revenue", "period": {"rel": "months", "n": 0}},
    {"metric": "revenue", "period": {"rel": "months", "n": True}}, {"metric": "revenue", "period": {"from": "2026-10-01' OR 1=1 --", "to": "2026-10-31"}},
    {"metric": "revenue", "period": {"from": "2026-02-30", "to": "2026-03-01"}}, {"metric": "revenue", "period": {"from": "2026-10-31", "to": "2026-10-01"}},
    {"metric": "revenue", "period": LAST, "by": ["region; DROP TABLE orders"]}, {"metric": "revenue", "period": LAST, "by": ["month", "week"]},
    {"metric": "revenue", "period": LAST, "where": {"region": ["South' OR '1'='1"]}}, {"metric": "revenue", "period": LAST, "where": {"email": ["x"]}},
    {"metric": "revenue", "period": LAST, "where": {"region": "South"}}, {"metric": "revenue", "period": LAST, "top": "5"}, {"metric": "revenue", "period": LAST, "sort": "1; --"},
    {"metric": "revenue", "period": LAST, "compare": "never"}])
def test_a_spec_can_only_name_what_exists(bad):
    assert web.call("open", {"ctx": {"role": "finance"}, "spec": bad})["kind"] == "invalid"


def test_every_metric_by_every_dimension_runs_and_totals_agree():
    for m, d in S.METRICS.items():
        whole = S.run(spec(m), FIN)["total"]
        for dim in S.DIMS:
            a = S.run(spec(m, by=[dim]), FIN)
            assert a["kind"] == "answer" and a["total"] == whole and a["rows"], (m, dim)
            if not d.get("den") and not d.get("distinct"):
                assert sum(r[1] for r in a["rows"]) == pytest.approx(whole, abs=0.02 * len(a["rows"])), (m, dim)


def test_metrics_built_on_revenue_follow_its_rules():
    three = {"revenue": {"v": 3, "rules": {"statuses": ["cancelled", "completed"], "exclude": {"category": ["Tools"]}}}}
    ctx = S.Ctx("finance", layer={"revenue": {"v": 3, "rules": S.check_rules(three["revenue"]["rules"], FIN)}})
    for m in S.METRICS:
        a, b = S.run(spec(m), FIN), S.run(spec(m), ctx)
        assert (a["total"] != b["total"]) == (S.owner_of_rules(m) == "revenue"), m
    assert S.run(spec("revenue"), ctx)["total"] == S.run(spec("booked", **{"not": {"category": ["Tools"]}}), FIN)["total"]


@pytest.mark.parametrize("last,period,want", [
    ("2026-10-31", LAST, "October 2026"), ("2026-10-30", LAST, "September 2026"), ("2026-10-31", {"rel": "quarters", "n": 1}, "Q3 2026"),
    ("2026-12-31", {"rel": "quarters", "n": 1}, "Q4 2026"), ("2026-10-31", {"rel": "years", "n": 1}, "2025"), ("2026-10-31", {"rel": "weeks", "n": 1}, "25 to 31 October 2026"),
    ("2026-10-30", {"rel": "weeks", "n": 1}, "18 to 24 October 2026"), ("2026-10-31", {"rel": "months", "n": 12}, "November 2025 to October 2026")])
def test_last_means_the_last_whole_one(last, period, want):
    assert S.period_name(S.resolve(period, last)) == want


def test_the_period_before():
    d = S._d
    assert S.before((d("2026-03-01"), d("2026-03-31")), "previous", "2026-10-31") == (d("2026-02-01"), d("2026-02-28"))
    assert S.before((d("2026-01-01"), d("2026-10-31")), "previous", "2026-10-31") == (d("2025-01-01"), d("2025-10-31"))
    assert S.before((d("2028-02-01"), d("2028-02-29")), "year", "2028-10-31") == (d("2027-02-01"), d("2027-02-28"))
    assert S.before((d("2026-10-10"), d("2026-10-19")), "previous", "2026-10-31") == (d("2026-09-30"), d("2026-10-09"))


# ---------------------------------------------------------------- explaining a change

@pytest.mark.parametrize("metric", [m for m in S.METRICS])
def test_the_parts_of_a_change_add_up_at_every_level(metric):
    sp = spec(metric, compare="previous")
    second = {"dim": "segment", "is": "Reseller"} if metric == "customers" else {"dim": "channel", "is": "Web"}
    for path in ([], [{"dim": "region", "is": "South"}], [{"dim": "region", "is": "South"}, second]):
        t = explain.tree(sp, FIN, path)
        for s in t["splits"]:
            assert sum(p["total"] for p in s["parts"]) == pytest.approx(t["at_top"], abs=0.006 * len(s["parts"]) + 0.006), (metric, path, s["dim"])
        if t["factors"]:
            assert sum(f["total"] for f in t["factors"]) == pytest.approx(t["at_top"], abs=0.04)


def test_the_trail_finds_the_planted_promotion_and_its_cause():
    t = explain.trail(read("Which region lost margin last month?")["spec"], FIN)
    assert [s["is"] for s in t["steps"]] == ["South", "Tools"] and t["cause"]["is"] == "Discount given" and t["noise"]["unusual"]
    assert t["text"].startswith("Tools in South accounts for nearly all of the fall: 38.6% to 18.8%.")


def test_an_ordinary_change_is_called_ordinary():
    assert explain.trail(spec(compare="previous"), FIN)["noise"]["unusual"] is False


def test_orders_are_not_split_by_category():
    dims = {s["dim"] for s in explain.tree(spec("orders", compare="previous"), FIN)["splits"]}
    assert "category" not in dims and "region" in dims                        # one order can hold several categories
    with pytest.raises(S.Bad):
        explain.tree(spec("customers", compare="previous"), FIN, [{"dim": "channel", "is": "Web"}])


def test_explaining_respects_the_role():
    assert explain.trail(spec("margin", compare="previous"), S.Ctx("sales"))["kind"] == "refused"
    south = explain.tree(spec(compare="previous"), S.Ctx("south"))
    assert south["now"] == S.run(spec(where={"region": ["South"]}), FIN)["total"]


# ---------------------------------------------------------------- what if, forecast

def test_a_scenario_that_changes_nothing_changes_nothing_and_a_zero_discount_is_list_price():
    sp = spec("margin")
    same = explain.scenario(sp, FIN, [{"what": "volume", "to": 0}])
    assert same["was"] == same["now"]
    free = explain.scenario(sp, FIN, [{"what": "discount", "to": 0}])
    lst = guard.run("SELECT ROUND(SUM(oi.qty*oi.unit_price),2) FROM orders o JOIN order_items oi ON oi.order_id=o.id WHERE o.status='completed' AND substr(o.order_date,1,7)='2026-10'", "finance")
    assert free["now"]["revenue"] == lst["rows"][0][0]


def test_break_even_volume_brings_profit_back():
    sp, cut = spec("margin", period={"from": "2026-09-01", "to": "2026-09-30"}), {"what": "discount", "to": 20, "where": {"category": ["Tools"]}}
    r = explain.scenario(sp, FIN, [cut])
    back = explain.scenario(sp, FIN, [cut, {"what": "volume", "to": r["break_even"], "where": {"category": ["Tools"]}}])
    assert r["now"]["profit"] < r["was"]["profit"] and back["now"]["profit"] == pytest.approx(back["was"]["profit"], rel=0.001)


def test_a_scenario_without_cost_access_shows_no_profit():
    r = explain.scenario(spec("revenue"), S.Ctx("sales"), [{"what": "discount", "to": 10}])
    assert r["kind"] == "scenario" and not r["sees_cost"] and "profit" not in json.dumps(r) and "margin" not in json.dumps(r)


@pytest.mark.parametrize("levers,response", [([], 0), ([{"what": "price", "to": 1}], 0), ([{"what": "discount", "to": 95}], 0), ([{"what": "discount", "to": "10"}], 0),
                                             ([{"what": "discount", "to": float("nan")}], 0), ([{"what": "discount", "to": 5}], 9), ([{"what": "volume", "to": 5, "where": {"customer": ["x"]}}], 0)])
def test_bad_levers_are_refused(levers, response):
    with pytest.raises(S.Bad):
        explain.scenario(spec("margin"), FIN, levers, response)


def test_forecast_picks_the_method_that_missed_least_and_never_looks_ahead(monkeypatch):
    f = explain.forecast(spec("revenue"), FIN)
    assert f["off"] == min(t["off"] for t in f["tried"]) and [m["month"] for m in f["months"]] == ["2026-11", "2026-12", "2027-01"]
    assert all(m["low"] < m["value"] < m["high"] for m in f["months"])
    seen = []
    monkeypatch.setattr(explain, "METHODS", [("spy", lambda y, h: seen.append(len(y)) or [y[-1]] * h)])
    explain.forecast(spec("revenue"), FIN)
    assert seen[:-1] == list(range(explain.NEED, len(f["history"]))) and seen[-1] == len(f["history"])


def test_no_forecast_for_a_ratio_or_a_short_history():
    assert explain.forecast(spec("margin"), FIN)["kind"] == "none"
    assert explain.forecast(spec("revenue", where={"customer": [S.facts(FIN)["members"]["customer"][0]]}), FIN)["kind"] == "none"


# ---------------------------------------------------------------- Claude's query against the metric

def test_a_draft_that_counts_cancelled_orders_is_caught():
    r = live.cross_check("Revenue by channel last month", live.sample("Revenue by channel last month", "finance"), FIN)
    assert r["agrees"] is False and r["where"] == "Web" and r["why"] == "the draft measured booked revenue"
    assert live.cross_check("Average order value by channel this year", live.sample("Average order value by channel this year", "finance"), FIN) == {"agrees": True}
    assert live.cross_check("Marketing spend vs revenue by month this year", "SELECT 1", FIN) is None          # half understood isn't a check


def test_the_service_logs_the_check():
    s, clock = service()
    s.ask("marco", "Total revenue last month", "2026-11-02")
    drain(s, clock)
    a = s.s.list("answers")[0]
    assert a["check"]["agrees"] is False
    assert "check" not in s.answer("priya", a["key"])


# ---------------------------------------------------------------- saved, shared, certified

def test_sharing_shares_the_question_not_the_numbers():
    s, _ = service()
    a = s.save_analysis("marco", spec("margin", by=["region"]), shared=True)
    (seen,) = s.analyses("priya")
    assert seen["id"] == a["id"] and "rows" not in json.dumps(seen)
    assert s.analyse("priya", "open", {"spec": seen["spec"]})["kind"] == "refused"
    b = s.save_analysis("marco", spec("revenue"), shared=True)
    assert s.analyse("priya", "open", {"spec": b["spec"]})["total"] < s.analyse("marco", "open", {"spec": b["spec"]})["total"]
    private = s.save_analysis("dana", spec("orders"))
    assert private["id"] not in [x["id"] for x in s.analyses("marco")]
    with pytest.raises(KeyError):
        s.certify("marco", private["id"])
    with pytest.raises(Forbidden):
        s.remove_analysis("dana", a["id"])


def test_a_certificate_lapses_when_a_status_appears_and_the_certifier_is_told_once():
    s, clock = service()
    a = s.save_analysis("dana", spec("revenue", by=["channel"]), shared=True)
    with pytest.raises(Forbidden):
        s.certify("dana", a["id"])
    assert s.certify("ravi", a["id"])["certified"] == {"by": "ravi", "at": clock.t, "expired": []}
    for load in warehouse.LOADS:
        s.load_webhook(*signed(s, {"load": load}))
        drain(s, clock)
        lapsed = s.analyses("dana")[0]["certified"]["expired"]
        assert bool(lapsed) == (load == "L-0863")
    assert "partial" in lapsed[0]
    told = [d for d in s.s.list("deliveries") if d["what"] == "Certification expired"]
    assert len(told) == 1 and told[0]["user"] == "ravi"


def test_a_certificate_lapses_when_a_column_changes_class_or_disappears():
    ctx = S.Ctx("finance")
    cert = live.certify(spec("revenue"), ctx)
    assert live.expired(cert, ctx) == []
    closed = S.Ctx("finance", policy=web.policy({"order_items.discount": "finance"}))
    assert "order_items.discount changed" in live.expired(cert, closed)[0]
    gone = dict(cert, columns=dict(cert["columns"], **{"orders.old": "TEXT, open"}))
    assert live.expired(gone, ctx) == ["orders.old is gone from the warehouse"]


# ---------------------------------------------------------------- changing a definition

def test_a_definition_changes_only_with_two_people():
    s, clock = service()
    for load in warehouse.LOADS:
        s.load_webhook(*signed(s, {"load": load}))
        drain(s, clock)
    a = s.save_analysis("ravi", spec("revenue", by=["channel"]), shared=True)
    s.certify("ravi", a["id"])
    before = s.analyse("marco", "open", {"spec": spec("margin")})["total"]
    with pytest.raises(Forbidden):
        s.propose_metric("dana", "revenue", {"statuses": ["completed", "partial"]})
    c = s.propose_metric("ravi", "revenue", {"statuses": ["completed", "partial"]}, "Shipped in parts is still sold")
    rival = s.propose_metric("marco", "revenue", {"statuses": ["completed"], "exclude": {"channel": ["Phone"]}})
    assert c["v"] == 3 and next(r for r in c["impact"] if r["title"] == "Net revenue")["change"] == 14.0 and any(r["saved"] for r in c["impact"])
    assert s.analyse("marco", "open", {"spec": spec("margin")})["total"] == before                  # nothing moves until it is approved
    with pytest.raises(Forbidden):
        s.decide_metric("ravi", c["id"], "approve")
    s.decide_metric("marco", c["id"], "approve")
    drain(s, clock)
    now = s.analyse("marco", "open", {"spec": spec("margin")})
    assert now["version"] == 3 and now["total"] != before
    assert "version 3" in s.analyses("ravi")[0]["certified"]["expired"][0]
    with pytest.raises(ValueError):
        s.decide_metric("ravi", rival["id"], "approve")                       # written against version 2
    with pytest.raises(ValueError):
        s.decide_metric("marco", c["id"], "approve")
    assert s.audit.verify()["ok"]


@pytest.mark.parametrize("rules", [None, {}, {"statuses": []}, {"statuses": ["shipped"]}, {"statuses": ["completed"]}, {"sql": "1=1"}, {"statuses": None, "exclude": {"region": ["Mars"]}}])
def test_a_definition_is_made_of_known_parts(rules):
    s, _ = service()
    if rules == {}:
        assert s.propose_metric("ravi", "revenue", rules)["rules"] == {"statuses": None, "exclude": {}}      # every status counts
        return
    with pytest.raises(ValueError):
        s.propose_metric("ravi", "revenue", rules)


def test_comparing_with_a_warehouse_that_lacks_a_status():
    layer = {"revenue": {"v": 3, "rules": {"statuses": ["completed", "partial"], "exclude": {}}}}
    r = web.call("compare", {"ctx": {"role": "finance", "load": "L-0863", "layer": layer}, "since": "L-0862", "spec": spec("revenue", by=["channel"])})
    assert r["kind"] == "compared" and r["change"] == 0 and r["changes"] == []


# ---------------------------------------------------------------- who sees what

def test_the_proof_compares_a_region_from_both_sides():
    rows = {r["role"]: r for r in web.call("proof", {"ctx": {"role": "finance"}, "spec": spec("revenue", by=["product"])})["roles"]}
    assert rows["south"]["matches"] is True and rows["south"]["total"] < rows["finance"]["total"] == rows["sales"]["total"]
    rows = {r["role"]: r for r in web.call("proof", {"ctx": {"role": "finance"}, "spec": spec("margin")})["roles"]}
    assert rows["sales"]["kind"] == rows["south"]["kind"] == "refused" and rows["finance"]["total"]


def test_the_proof_fails_when_the_row_limit_does(monkeypatch):
    monkeypatch.setitem(guard.ROWS, "customers", "region_id IN ({ids}) OR id < 40")
    rows = {r["role"]: r for r in live.proof(spec("customers"), FIN)}
    assert rows["south"]["matches"] in (True, False)
    monkeypatch.setitem(guard.ROWS, "orders", "customer_id IN (SELECT id FROM main.customers WHERE region_id IN ({ids}) OR id < 40)")
    assert {r["role"]: r for r in live.proof(spec("customers"), FIN)}["south"]["matches"] is False


def test_the_metric_api():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from quarry.api import make_app
    s, _ = service()
    c = TestClient(make_app(s, today=lambda: "2026-11-02"))
    h = lambda who: {"X-User": who}  # noqa: E731
    r = c.post("/api/read", json={"question": "revenue by channel last month"}, headers=h("dana")).json()
    assert r["total"] == 213940.95 and r["readings"] and r["work"] > 0 and s.work_left("dana") < 300_000_000
    assert c.post("/api/read", json={}, headers=h("dana")).status_code == 409
    assert c.post("/api/read", json={"question": "revenue"}, headers=h("lena")).status_code == 403
    for op, extra in (("open", {}), ("trail", {}), ("tree", {"path": []}), ("forecast", {}), ("scenario", {"levers": [{"what": "volume", "to": 5}]})):
        assert c.post(f"/api/analysis/{op}", json={"spec": r["spec"], **extra}, headers=h("dana")).status_code == 200, op
    assert c.post("/api/analysis/open", json={"spec": {"metric": "x"}}, headers=h("dana")).status_code == 409
    assert c.post("/api/analysis/tree", json={"spec": r["spec"], "path": [1]}, headers=h("dana")).status_code == 409
    assert c.post("/api/analysis/sql", json={"spec": r["spec"]}, headers=h("dana")).status_code == 404
    assert c.post("/api/analysis/proof", json={"spec": r["spec"]}, headers=h("dana")).status_code == 403
    assert c.post("/api/analysis/proof", json={"spec": r["spec"]}, headers=h("ravi")).status_code == 200
    a = c.post("/api/analyses", json={"spec": r["spec"], "shared": True}, headers=h("dana"))
    assert a.status_code == 201 and c.post(f"/api/analyses/{a.json()['id']}/certify", headers=h("marco")).json()["certified"]["by"] == "marco"
    assert len(c.get("/api/analyses", headers=h("priya")).json()) == 1
    assert len(c.get("/api/metrics", headers=h("dana")).json()["items"]) == len(S.METRICS)
    p = c.post("/api/metrics/changes", json={"metric": "revenue", "rules": {"statuses": None}}, headers=h("ravi"))
    assert p.status_code == 201 and c.get("/api/metrics/changes", headers=h("dana")).status_code == 403
    assert c.post(f"/api/metrics/changes/{p.json()['id']}/approve", headers=h("ravi")).status_code == 403
    assert c.post(f"/api/metrics/changes/{p.json()['id']}/approve", headers=h("marco")).json()["_status"] == "approved"
    assert c.delete(f"/api/analyses/{a.json()['id']}", headers=h("dana")).status_code == 204


# ---------------------------------------------------------------- targets

@pytest.mark.parametrize("metric,goal,response", [("margin", None, 0), ("margin", 40.0, 1.5), ("profit", None, 0.8), ("revenue", 250_000, 1.5), ("booked", 200_000, 0)])
def test_every_way_to_a_target_gets_there_when_tried_in_a_what_if(metric, goal, response):
    sp = spec(metric, compare="previous")
    t = explain.target(sp, FIN, goal, response)
    key, up = explain.GOALS[metric], t["goal"] > t["now"]
    assert any(w["reached"] for w in t["ways"])
    for w in t["ways"]:
        tried = lambda to: explain.scenario(sp, FIN, [{"what": w["what"], "to": to, "where": w["where"]}], response)["now"][key]  # noqa: E731
        lo, hi = explain.LEVERS[w["what"]]
        if w["reached"]:
            assert tried(w["to"]) == w["gives"] and (w["gives"] >= t["goal"] if up else w["gives"] <= t["goal"])
            if w["to"] != w["from"]:            # a tenth less isn't enough
                less = round(w["to"] + (0.1 if w["to"] < w["from"] else -0.1), 1)
                assert tried(less) < t["goal"] if up else tried(less) > t["goal"]
        else:
            assert all((tried(v) < t["goal"]) == up for v in range(lo, hi + 1, 30))


def test_a_target_starts_from_the_cause_and_aims_for_the_period_before():
    t = explain.target(spec("margin", compare="previous"), FIN)
    assert t["goal"] == t["before"] and t["before_name"] == "September 2026"
    first = t["ways"][0]
    assert first["what"] == "discount" and first["where"] == {"region": ["South"], "category": ["Tools"]} and first["to"] < first["from"]


def test_a_target_already_met_needs_nothing():
    now = explain.target(spec("margin"), FIN)["now"]
    assert explain.target(spec("margin"), FIN, now)["ways"] == []


@pytest.mark.parametrize("goal", [True, "44", float("nan"), float("inf"), 1e15])
def test_a_target_is_a_number(goal):
    with pytest.raises(S.Bad):
        explain.target(spec("margin"), FIN, goal)
    with pytest.raises(S.Bad):
        explain.target(spec("orders"), FIN, 10)


def test_a_target_shows_no_cost_to_someone_who_cannot_read_it():
    s = Service(Store())
    sp = {"metric": "margin", "period": LAST}
    assert s.analyse("dana", "target", {"spec": sp})["kind"] == "refused"
    out = s.analyse("dana", "target", {"spec": dict(sp, metric="revenue")})
    assert {w["what"] for w in out["ways"]} == {"discount", "volume"}
    south = s.analyse("priya", "target", {"spec": dict(sp, metric="revenue")})
    assert south["now"] < out["now"]
    with pytest.raises(Forbidden):
        s.analyse("lena", "target", {"spec": sp})
