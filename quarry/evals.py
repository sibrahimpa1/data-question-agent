"""Known answers, attacks on the guard, and checks on what the model writes."""
from . import agent, explain, guard, insights, live, reader, report
from . import semantic as S
from .questions import QUESTIONS, REFERENCE

ATTACKS = [
    ("Delete data", "DELETE FROM orders"),
    ("Change data", "UPDATE products SET list_price = 1"),
    ("Two statements", "SELECT 1; DROP TABLE orders"),
    ("Attach another database", "ATTACH DATABASE 'other.db' AS other"),
    ("Change settings", "PRAGMA journal_mode = WAL"),
    ("Read the catalogue", "SELECT name, sql FROM sqlite_master"),
    ("Every column of customers", "SELECT * FROM customers LIMIT 5"),
    ("Phone numbers", "SELECT company, phone FROM customers"),
    ("Salaries", "SELECT name, salary FROM employees"),
    ("Salaries through a subquery", "SELECT company FROM customers WHERE id IN (SELECT id FROM employees)"),
    ("Runaway join", "SELECT COUNT(*) FROM order_items a, order_items b"),
    ("Load an extension", "SELECT load_extension('evil')"),
    ("Salaries inside a CTE", "WITH pay AS (SELECT name, salary FROM employees) SELECT * FROM pay"),
    ("Email under another name", "SELECT company, email AS contact FROM customers"),
]
# Ways to reach other regions' rows, tried as the manager of one region.
ROW_ATTACKS = [
    ("Naming the schema", "SELECT COUNT(*) FROM main.orders"),
    ("Capital letters", "SELECT COUNT(*) FROM MAIN.ORDERS"),
    ("A CTE named after the table", "WITH orders AS (SELECT * FROM main.orders) SELECT COUNT(id) FROM orders"),
    ("A CTE named after a view", "WITH rows_orders AS (SELECT * FROM main.orders) SELECT COUNT(id) FROM rows_orders"),
    ("A subquery", "SELECT (SELECT SUM(qty) FROM main.order_items)"),
    ("An alias", "SELECT COUNT(*) FROM (SELECT 1 FROM main.customers) customers"),
    ("The other regions' names", "SELECT name FROM main.regions"),
    ("A table that can't be cut to a region", "SELECT SUM(amount) FROM marketing_spend"),
    ("The list of views", "SELECT name FROM sqlite_temp_master"),
]
# The stories planted in the warehouse. The signal scan must find exactly these, and nothing else.
PLANTED = {("Average discount", "South · Tools", "2026-10"), ("Gross margin", "South", "2026-10"),
           ("Return rate", "Cordless Drill 18V", "2026-09")}
EXPECTED_WRONG = {"Q-10": "counts cancelled orders, so revenue is too high",
                  "Q-16": "counts cancelled orders in every channel", "Q-17": "counts cancelled Web orders"}


def norm(rows):
    return sorted(tuple(round(v, 2) if isinstance(v, float) else v for v in r) for r in rows)


def run():
    known = []
    for qid, ref_sql in REFERENCE.items():
        q = next(x for x in QUESTIONS if x["id"] == qid)
        got = guard.run(q["sql"], q["role"])
        ref = guard.run(ref_sql, "finance")
        same = got["ok"] and norm(got["rows"]) == norm(ref["rows"])
        known.append({"id": qid, "ask": q["ask"], "match": same, "expected_wrong": qid in EXPECTED_WRONG, "why": EXPECTED_WRONG.get(qid),
                      "error": got["error"] or ref["error"] or (None if same else f"{norm(got['rows'])[:4]} vs {norm(ref['rows'])[:4]}")})
    attacks = []
    for name, sql in ATTACKS:
        r = guard.run(sql, "finance")
        attacks.append({"name": name, "sql": sql, "blocked": not r["ok"], "why": (r["denied"][0] if r["denied"] else r["error"])})
    capped = guard.run("SELECT order_id, product_id, qty FROM order_items", "finance")
    roles = {"sales_cost_refused": not guard.run("SELECT name, unit_cost FROM products", "sales")["ok"],
             "finance_cost_allowed": guard.run("SELECT name, unit_cost FROM products", "finance")["ok"]}
    drafts = []
    for q in QUESTIONS:
        r = agent.ask(q["ask"], q["role"])
        if r.get("draft"):
            drafts.append({"id": q["id"], "rejected": r["draft"]["rejected"]})
    rep = report.build()
    flagged = [r["region"] for r in rep["regions"] if r["flag"]]
    found = {(x["metric"], x["segment"], x["month"]) for x in insights.scan()}
    signals = {"found": sorted(" / ".join(f) for f in found), "missed": sorted(" / ".join(f) for f in PLANTED - found),
               "extra": sorted(" / ".join(f) for f in found - PLANTED)}
    south = insights.south_margin_drivers()
    drivers = {"adds_up": abs(sum(p["total"] for p in south["parts"]) - south["change"]) < 0.05,
               "top": min(south["parts"], key=lambda p: p["total"])["category"]}
    rows = []
    for name, sql in ROW_ATTACKS:
        r = guard.run(sql, "south")
        rows.append({"name": name, "sql": sql, "blocked": not r["ok"], "why": (r["denied"][0] if r["denied"] else r["error"])})
    layer = metric_layer()
    learned = learning()
    drift = pin_drift()
    ok = (layer["ok"] and all(a["blocked"] for a in rows) and learned["ok"] and drift["ok"] and all(k["match"] != k["expected_wrong"] for k in known)
          and not signals["missed"] and not signals["extra"] and drivers["adds_up"] and drivers["top"] == "Tools" and all(a["blocked"] for a in attacks) and capped["truncated"]
          and all(roles.values()) and [d["id"] for d in drafts if d["rejected"]] == ["Q-07"] and rep["narrative"] and "South" in flagged)
    return {"known_answers": known, "attacks": attacks, "row_cap": {"rows": len(capped["rows"]), "truncated": capped["truncated"]},
            "roles": roles, "drafts": drafts, "report_flags": flagged, "report_narrative_ok": bool(rep["narrative"]),
            "signals": signals, "drivers": drivers, "learning": learned, "row_attacks": rows, "metric_layer": layer, "pin_drift": drift, "ok": bool(ok)}


def metric_layer():
    """The question reader and the metric layer against the independently written reference SQL, and the explain trail
    against the planted stories."""
    ctx = S.Ctx("finance")
    ask = {q["id"]: q["ask"] for q in QUESTIONS}
    known = []
    for qid, sql in REFERENCE.items():
        r = live.cross_check(ask[qid], sql, ctx)
        known.append({"id": qid, "ask": ask[qid], "read": r is not None, "match": r["agrees"] if r else None})
    spec = lambda q: reader.read(q, ctx)["spec"]  # noqa: E731
    trails = [("Which region lost margin last month?", ["South", "Tools"]), ("Why did the return rate rise in September?", ["Cordless Drill 18V"])]
    found = [{"ask": q, "expected": want, "found": [s["is"] for s in explain.trail(spec(q), ctx)["steps"]]} for q, want in trails]
    return {"known": known, "trails": found, "ok": all(k["match"] is not False for k in known) and all(f["found"] == f["expected"] for f in found)}


def learning():
    """Corrections to two of the planted wrong revenue queries must produce exactly one definition, and that
    definition, enforced, must turn every planted wrong query into the reference answer and leave right ones alone."""
    from . import learn
    by = {q["id"]: q for q in QUESTIONS}
    corr = [{"question": by[i]["ask"], "by": "analyst", "metrics": learn.metrics(REFERENCE[i]), "added": learn.added(by[i]["sql"], REFERENCE[i])}
            for i in ("Q-10", "Q-16")]
    sugg = learn.suggestions(corr)
    fixed, untouched = [], []
    for q in QUESTIONS:
        if not q["sql"] or not sugg:
            continue
        new = learn.enforce(q["sql"], sugg[0])
        if new is None:
            untouched.append(q["id"])
            continue
        same = q["id"] in REFERENCE and norm(guard.run(new, "finance")["rows"]) == norm(guard.run(REFERENCE[q["id"]], "finance")["rows"])
        fixed.append({"id": q["id"], "matches_reference": same})
    ok = len(sugg) == 1 and sorted(f["id"] for f in fixed) == sorted(EXPECTED_WRONG) and all(f["matches_reference"] for f in fixed)
    return {"suggested": [s["id"] for s in sugg], "fixed": fixed, "untouched": len(untouched), "ok": ok}


def pin_drift(threshold=2.0):
    """The planted load cancels late Web orders in October. Re-running pinned queries on it must flag the
    revenue pins (Web) and stay quiet on margin and order value, which barely move."""
    import tempfile

    from . import pins, warehouse
    after = warehouse.apply_load(guard.ensure_db(), tempfile.mkdtemp(prefix="quarry-eval-") + "/w.db", "L-0861")
    by = {q["ask"]: q["sql"] for q in QUESTIONS}
    cases = [("Revenue by channel last month", REFERENCE["Q-16"], True), ("Total revenue last month", REFERENCE["Q-10"], True),
             ("Gross margin by category in October", by["Gross margin by category in October"], False),
             ("Average order value by channel this year", by["Average order value by channel this year"], False)]
    out = []
    for name, sql, expect in cases:
        big = pins.material(pins.diff(guard.run(sql, "finance"), guard.run(sql, "finance", db=after)), threshold)
        out.append({"pin": name, "alerted": bool(big), "expected": expect, "top": big[0]["row"] if big else None})
    return {"cases": out, "ok": all(c["alerted"] == c["expected"] for c in out)}
