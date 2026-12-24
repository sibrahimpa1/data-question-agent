"""What the service must refuse, and what must survive two processes, a crash or a hostile sender."""
import json
import threading

import pytest

from quarry import agent, guard, learn
from quarry.platform import net
from quarry.platform.audit import Audit
from quarry.platform.jobs import Jobs
from quarry.platform.store import Conflict, Store
from quarry.questions import QUESTIONS
from quarry.service import CORRECTIONS, COUPON_SQL, DEMO_SECRET, OverBudget, Service, signed

DAY = "2026-11-02"


class Clock:
    def __init__(self, t=1793599200.0):
        self.t = t

    def __call__(self):
        return self.t


def make(**kw):
    clock = Clock()
    return Service(Store(clock=clock), token=lambda n: "k" * n, **kw), clock


def drain(s, clock, n=6):
    for _ in range(n):
        s.jobs.run_due()
        clock.t += 120


def client(s):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from quarry.api import make_app
    return TestClient(make_app(s, today=lambda: DAY))


# ---------------------------------------------------------------- rows

ROW_ATTACKS = {
    "schema name": "SELECT COUNT(*) FROM main.orders",
    "capital letters": "SELECT COUNT(*) FROM MAIN.ORDERS",
    "a CTE named after the table": "WITH orders AS (SELECT * FROM main.orders) SELECT COUNT(id) FROM orders",
    "a CTE named after a view": "WITH rows_orders AS (SELECT * FROM main.orders) SELECT COUNT(id) FROM rows_orders",
    "a subquery": "SELECT (SELECT SUM(qty) FROM main.order_items)",
    "an alias": "SELECT COUNT(*) FROM (SELECT 1 FROM main.customers) customers",
    "the other regions' names": "SELECT name FROM main.regions",
    "a table that can't be cut": "SELECT SUM(amount) FROM marketing_spend",
    "the list of views": "SELECT name FROM sqlite_temp_master",
}


@pytest.mark.parametrize("sql", ROW_ATTACKS.values(), ids=ROW_ATTACKS)
def test_a_region_role_cannot_reach_other_rows(sql):
    r = guard.run(sql, "south")
    assert not r["ok"] and r["rows"] == [] and r["denied"]


def test_a_region_role_gets_exactly_its_own_rows():
    by_region = "SELECT r.name, COUNT(DISTINCT o.id), SUM(oi.qty) FROM orders o JOIN order_items oi ON oi.order_id=o.id " \
                "JOIN customers c ON c.id=o.customer_id JOIN regions r ON r.id=c.region_id GROUP BY 1"
    everyone = {r[0]: r for r in guard.run(by_region, "finance")["rows"]}
    assert len(everyone) == 4 and guard.run(by_region, "south")["rows"] == [everyone["South"]]
    assert guard.run("SELECT COUNT(*) FROM returns", "south")["rows"][0][0] < guard.run("SELECT COUNT(*) FROM returns", "finance")["rows"][0][0]
    r = guard.run("SELECT * FROM customers", "south")
    assert r["denied"] == ["reads customers.email (personal data)"]          # the column is still refused by its name
    assert "marketing_spend" not in agent.schema_for("south") and "unit_cost" not in agent.schema_for("south")


def test_signals_and_report_are_cut_to_the_region():
    s, clock = make()
    s.subscribe("priya", "email", "priya@harborsupply.example")
    s.update_setting("lena", "report_recipients", [["priya", "email"]])
    s.scan("ravi", "2026-10")
    s.send_report("ravi")
    drain(s, clock)
    sent = s.s.list("deliveries")
    assert [d["text"].split(" for ")[1].split(" ")[0] for d in sent if d["what"].startswith("Signal")] == ["South"]
    rep = next(d for d in sent if d["what"] == "Monday report")
    assert rep["kpis"] == [] and rep["narrative"] is None and rep["cut"].startswith("South only")


# ---------------------------------------------------------------- the guard's own limits

def test_values_json_cannot_carry_are_made_safe():
    r = guard.run("SELECT CAST('ab' AS BLOB), 9e999, -9e999, NULL", "sales")
    assert r["rows"] == [["x'6162'", None, None, None]] and json.dumps(r, allow_nan=False)


def test_sql_the_driver_would_choke_on_is_an_answer_not_a_crash():
    for sql in ("SELECT 1\x00", "", None, 7, "SELECT '\ud800'", "SELECT " + "1," * 20_000 + "1"):
        r = guard.run(sql, "sales")
        assert not r["ok"] and r["error"]


def test_one_value_cannot_eat_the_memory():
    import sqlite3
    if not hasattr(sqlite3.Connection, "setlimit"):
        pytest.skip("SQLite's length limit is reachable from Python 3.11 on")
    r = guard.run("WITH RECURSIVE t(x) AS (SELECT 'aaaaaaaaaa' UNION ALL SELECT x||x FROM t LIMIT 60) SELECT length(x) FROM t", "sales")
    assert not r["ok"] and "size limit" in r["error"]


def test_dry_run_decides_without_running():
    assert guard.run("SELECT COUNT(*) FROM order_items a, order_items b", "sales", dry=True)["ok"]     # allowed, just expensive
    r = guard.run("SELECT unit_cost FROM products", "sales", dry=True)
    assert not r["ok"] and r["work"] == 0


def test_a_missing_warehouse_is_an_error_not_a_synthetic_one(tmp_path):
    with pytest.raises(FileNotFoundError):
        guard.ensure_db(tmp_path / "nope.db")


# ---------------------------------------------------------------- who may see an answer

def test_sales_cannot_read_a_margin_answer_through_the_log():
    s, clock = make()
    s.ask("marco", "Which region lost margin last month?", DAY)
    s.ask("dana", "Revenue by month this year", DAY)
    drain(s, clock)
    q = {a["question"]: a["key"] for a in s.s.list("answers")}
    margin, revenue = q["Which region lost margin last month?"], q["Revenue by month this year"]
    for who in ("dana", "priya", "lena"):
        a = s.answer(who, margin)
        assert a["hidden"] and not {"result", "answer", "sql"} & set(a), who
    assert s.answer("ravi", margin)["result"] and s.answer("marco", revenue)["result"]
    assert s.answer("priya", revenue)["hidden"]                                 # company totals, for someone who reads one region
    assert all(i.get("hidden") for i in s.answers("lena")["items"])


def test_own_answers_and_pins_close_when_a_column_does():
    s, clock = make()
    s.load_webhook(*signed(s, {"load": "L-0861"}))
    drain(s, clock)
    s.classify("lena", "orders.coupon_code", "allowed")
    pid = s.pin("dana", sql=COUPON_SQL, title="Coupons")["id"]
    assert s.pins_of("dana")[0]["rows"]
    s.classify("lena", "orders.coupon_code", "finance")                         # no load has run since
    (p,) = s.pins_of("dana")
    assert p["rows"] == [] and "coupon_code" in p["paused_why"]
    assert len(s.export_csv("dana", "pin-" + pid).splitlines()) == 1            # the header only


def test_service_views_need_an_operator():
    s, clock = make()
    c = client(s)
    for path in ("jobs", "errors", "audit", "logs", "settings", "integrations"):
        assert c.get(f"/api/{path}", headers={"X-User": "dana"}).status_code == 403, path
        assert c.get(f"/api/{path}", headers={"X-User": "ravi"}).status_code == 200, path
    assert c.post("/api/worker/run", headers={"X-User": "dana"}).status_code == 403
    assert c.get("/api/definitions/suggestions", headers={"X-User": "dana"}).status_code == 403


# ---------------------------------------------------------------- the front door

def test_the_deployed_service_does_not_trust_a_name_in_a_header():
    s, _ = make(allow_user_header=False, demo=False)
    c = client(s)
    assert c.get("/api/pins", headers={"X-User": "lena"}).status_code == 401
    assert c.get("/api/ready").json() == {"ready": False, "problems": ["load_secret"]}
    k = s.keys.create("dana", "laptop", "console")
    assert c.get("/api/pins", headers={"X-API-Key": k["key"]}).status_code == 200


def test_loads_signed_with_the_demo_secret_are_refused_in_a_real_service():
    s, _ = make(demo=False)
    with pytest.raises(PermissionError):
        s.load_webhook(*signed(s, {"load": "L-0861"}, secret=DEMO_SECRET))
    s.update_setting("lena", "load_secret", "a-real-secret-of-our-own")
    assert s.load_webhook(*signed(s, {"load": "L-0861"}))["duplicate"] is False


def test_body_size_headers_and_bad_input():
    s, _ = make()
    c = client(s)
    dana = {"X-User": "dana"}
    r = c.post("/api/ask", content=b"x" * 70_000, headers=dana)
    assert r.status_code == 413
    r = c.post("/api/ask", content=(b"x" * 10_000 for _ in range(8)), headers=dana)      # no Content-Length to go by
    assert r.status_code == 413
    r = c.get("/api/pins", headers=dana)
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store" and "default-src 'none'" in r.headers["content-security-policy"]
    for q in ("", "  ", None, 5, ["x"], "x" * 501):
        assert c.post("/api/ask", json={"question": q}, headers=dana).status_code == 409, q
    assert c.post("/api/pins", json={"sql": {"a": 1}, "title": 3}, headers=dana).status_code == 409
    assert c.delete("/api/keys/99999999999999999999999", headers={"X-User": "lena"}).status_code == 422
    for body in (b"[]", b"{}", b'{"load": ["L-0861"]}', b"nope", b"\xff"):
        t = str(int(s.s.clock()))
        from quarry.platform.access import sign
        h = {"X-Quarry-Timestamp": t, "X-Quarry-Signature": sign(DEMO_SECRET, t, body)}
        assert c.post("/api/hooks/warehouse", content=body, headers=h).status_code in (400, 409), body
    bad = {"X-Quarry-Timestamp": str(int(s.s.clock())), "X-Quarry-Signature": "déjà".encode("latin-1")}
    assert c.post("/api/hooks/warehouse", content=b"{}", headers=bad).status_code == 401


def test_guessing_keys_is_slowed_down():
    s, _ = make()
    s.update_setting("lena", "rate_per_minute", 5)
    c = client(s)
    codes = [c.get("/api/pins", headers={"X-API-Key": f"qy_{i}"}).status_code for i in range(8)]
    assert codes[:5] == [401] * 5 and codes[-1] == 429


def test_a_daily_share_of_the_warehouse():
    s, clock = make()
    s.update_setting("lena", "daily_work", 3_000_000)
    heavy = "SELECT COUNT(*) FROM orders a, regions b, regions c, regions d"
    with pytest.raises(OverBudget):
        for _ in range(50):
            s.run_as("dana", heavy)
    with pytest.raises(OverBudget):
        s.ask("dana", "Revenue by month this year", DAY)
    assert s.run_as("marco", "SELECT 1")["ok"]                                  # one person's loop doesn't stop the others
    clock.t += 86400
    assert s.run_as("dana", "SELECT 1")["ok"]


# ---------------------------------------------------------------- loads

def test_a_captured_load_cannot_be_replayed_under_a_new_id():
    s, clock = make()
    h, body = signed(s, {"load": "L-0861"})
    s.load_webhook(h, body)
    drain(s, clock, 1)
    before = s.warehouse()
    clock.t -= 120
    assert s.load_webhook(dict(h, **{"X-Load-Id": "something-else"}), body) == {"duplicate": True}
    assert s.warehouse() == before                                              # it used to fall back to the warehouse before the load


def test_a_load_that_fails_halfway_can_be_sent_again():
    s, _ = make()
    h, body = signed(s, {"load": "L-0861"})
    enqueue, s.jobs.enqueue = s.jobs.enqueue, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full"))
    with pytest.raises(RuntimeError):
        s.load_webhook(h, body)
    s.jobs.enqueue = enqueue
    assert s.load_webhook(h, body)["duplicate"] is False


# ---------------------------------------------------------------- two processes, crashes

def two(tmp_path):
    clock = Clock()
    path = str(tmp_path / "q.db")
    a, b = Store(path, clock=clock), Store(path, clock=clock)
    return clock, (a, Jobs(a, Audit(a))), (b, Jobs(b, Audit(b)))


def together(*fns):
    errors = []

    def wrap(f):
        try:
            f()
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=wrap, args=(f,)) for f in fns]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors, errors


def test_two_workers_never_run_the_same_job(tmp_path):
    _, (_, ja), (_, jb) = two(tmp_path)
    ran = []
    for j in (ja, jb):
        j.handler("x")(lambda p, job: ran.append(p["n"]))
    for n in range(60):
        ja.enqueue("x", {"n": n}, key=f"x{n}")
    together(ja.run_due, jb.run_due)
    assert sorted(ran) == list(range(60))


def test_audit_chain_holds_with_two_writers(tmp_path):
    _, (a, ja), (_, jb) = two(tmp_path)
    together(*[lambda j=j: [j.audit.record("x", "did", str(i)) for i in range(40)] for j in (ja, jb)])
    assert ja.audit.verify()["ok"] and a.x("SELECT COUNT(*) FROM audit").fetchone()[0] == 80


def test_a_job_whose_worker_died_is_picked_up_and_the_late_result_ignored(tmp_path):
    clock, (_, ja), (_, jb) = two(tmp_path)
    jid = ja.enqueue("x", {})["id"]
    jb.handler("x")(lambda p, job: "second")
    held = ja._claim()                                       # the first worker takes it and stops responding
    assert jb.run_due() == []                                # still leased
    clock.t += ja.lease + 1
    assert jb.run_due()[0]["status"] == "done"
    ja.handler("x")(lambda p, job: "late")
    assert ja._run(held)["status"] == "lost" and jb.get(jid)["result"] == "second"


def test_a_job_that_keeps_killing_its_worker_is_parked(tmp_path):
    clock, (_, ja), _ = two(tmp_path)
    jid = ja.enqueue("x", {}, max_attempts=2)["id"]
    for _ in range(2):
        assert ja._claim()
        clock.t += ja.lease + 1
    assert ja._claim() is None and ja.get(jid)["status"] == "dead"


def test_a_pin_removed_while_it_refreshes_stays_removed():
    s, clock = make()
    s.ask("dana", "Average order value by channel this year", DAY)
    drain(s, clock)
    pid = s.pin("dana", s.s.list("answers")[0]["key"])["id"]
    run = guard.run

    def slow(*a, **k):
        s.unpin("dana", pid)                                 # the owner removes it while the query runs
        return run(*a, **k)
    guard.run = slow
    try:
        with pytest.raises(Conflict):
            s._refresh({"pin": pid, "load": "L-0861"})
    finally:
        guard.run = run
    assert s.s.get("pins", pid)["_status"] == "removed"


def test_a_failed_transaction_leaves_nothing(tmp_path):
    s = Store(str(tmp_path / "q.db"))
    with pytest.raises(RuntimeError):
        with s.tx():
            s.put("a", "1", {})
            raise RuntimeError
    assert s.get("a", "1") is None and s.put("a", "1", {}) == 1


def test_worker_stops_when_told(tmp_path, monkeypatch):
    monkeypatch.setenv("QUARRY_DB", str(tmp_path / "w.db"))
    monkeypatch.setenv("WORKER_TICK", "0.01")
    from quarry.__main__ import worker
    stop = threading.Event()
    t = threading.Thread(target=worker, kwargs={"stop": stop})
    t.start()
    stop.set()
    t.join(20)
    assert not t.is_alive()


# ---------------------------------------------------------------- definitions

RULE = {"metric": "revenue", "column": "status", "value": "completed"}
LINE = "SUM(oi.qty*oi.unit_price*(1-oi.discount))"


def test_a_definition_holds_when_the_query_has_an_or():
    base = f"SELECT ROUND({LINE},2) FROM orders o JOIN order_items oi ON oi.order_id=o.id "
    q = base + "WHERE o.channel='Web' OR o.channel='Phone' GROUP BY 1=1"
    want = guard.run(base + "WHERE o.status='completed' AND o.channel IN ('Web','Phone')", "finance")["rows"]
    assert guard.run(learn.enforce(q, RULE), "finance")["rows"] == want


def test_a_definition_goes_into_the_select_that_reads_orders():
    q = f"SELECT r.name, x.rev FROM regions r JOIN (SELECT c.region_id AS rid, {LINE} AS rev FROM orders o JOIN order_items oi ON oi.order_id=o.id " \
        "JOIN customers c ON c.id=o.customer_id GROUP BY 1) x ON x.rid=r.id WHERE r.name <> 'the WHERE clause (not here'"
    fixed = learn.enforce(q, RULE)
    assert "WHERE o.status='completed' GROUP BY 1) x" in fixed and guard.run(fixed, "finance")["ok"]


def test_a_query_the_definition_cannot_be_added_to_says_so():
    q = f"SELECT {LINE} FROM order_items oi LEFT JOIN orders o ON o.id=oi.order_id"
    assert learn.breaks(q, RULE) and learn.enforce(q, RULE) is None
    s, clock = make()
    for n, sql in CORRECTIONS.items():
        s.ask("marco", n, DAY)
        drain(s, clock)
        s.review("ravi", next(a for a in s.s.list("answers") if a["question"] == n)["key"], "corrected", sql)
    s.decide_definition("ravi", s.suggestions("ravi")[0]["id"], "apply")
    sql, note = s._definitions_rewrite(q)
    assert sql == q and "check it before using the number" in note


# ---------------------------------------------------------------- exports and outgoing calls

def test_exports_do_not_carry_formulas():
    s, clock = make()
    s.ask("marco", '=HYPERLINK("https://evil.example","open")', DAY)
    drain(s, clock)
    out = s.export_csv("ravi", "answers")
    assert "'=HYPERLINK" in out and ",=HYPERLINK" not in out and ',"=HYPERLINK' not in out


@pytest.mark.parametrize("url", ["http://hooks.example/x", "https://127.0.0.1/x", "https://10.1.2.3/", "https://169.254.169.254/latest/meta-data", "https://[::1]/",
                                 "https://[::ffff:10.0.0.1]/", "https://2130706433/", "https://0x7f.1/", "https://localhost/", "https://db.internal/", "https://a:b@hooks.example/",
                                 "https://hooks.example:8443/", "https://hooks.example/a\r\nX: y", "ftp://hooks.example", None])
def test_webhooks_only_go_to_public_https(url):
    s, _ = make()
    with pytest.raises(ValueError):
        s.subscribe_webhook("lena", url, ["pin.changed"])


def test_delivery_checks_the_address_it_connects_to_and_ignores_redirects():
    seen = []

    class Con:
        def __init__(self, host, ip, port, timeout):
            seen.append((host, ip))

        def request(self, *a, **k):
            pass

        def getresponse(self):
            return type("R", (), {"status": 302, "read": lambda self, n: b""})()

        def close(self):
            pass

    def dns(ip):
        return lambda *a, **k: [(2, 1, 6, "", (ip, 443))]
    with pytest.raises(net.Blocked):
        net.post("https://hooks.example/x", b"{}", {}, lookup=dns("10.0.0.5"), connect=Con)
    assert seen == []
    with pytest.raises(ConnectionError):
        net.post("https://hooks.example/x", b"{}", {}, lookup=dns("93.184.216.34"), connect=Con)
    assert seen == [("hooks.example", "93.184.216.34")]


def test_settings_that_used_to_do_nothing_now_work():
    s, clock = make()
    s.update_setting("lena", "max_rows", 10)
    r = s.run_as("dana", "SELECT id FROM orders")
    assert len(r["rows"]) == 10 and r["truncated"]
    s.update_setting("lena", "report_day", "Tuesday 05:30")
    assert len(s.schedule()) == 1                            # Monday
    clock.t += 86400
    assert len(s.schedule()) == 2
    with pytest.raises(ValueError):
        s.update_setting("lena", "report_day", "someday")


def test_recorded_questions_still_have_their_outcome_for_the_region_role():
    kinds = {q["id"]: agent.ask(q["ask"], "south")["kind"] for q in QUESTIONS}
    assert kinds["Q-09"] == "refused" and kinds["Q-03"] == "answer" and kinds["Q-12"] == "refused"
