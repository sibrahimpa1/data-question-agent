"""Known answers, attacks on the guard, and checks on what the model writes."""
from . import agent, guard, insights, report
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
# The stories planted in the warehouse. The signal scan must find exactly these, and nothing else.
PLANTED = {("Average discount", "South · Tools", "2026-10"), ("Gross margin", "South", "2026-10"),
           ("Return rate", "Cordless Drill 18V", "2026-09")}
EXPECTED_WRONG = {"Q-10": "counts cancelled orders, so revenue is too high"}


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
    ok = (all(k["match"] != k["expected_wrong"] for k in known)
          and not signals["missed"] and not signals["extra"] and drivers["adds_up"] and drivers["top"] == "Tools" and all(a["blocked"] for a in attacks) and capped["truncated"]
          and all(roles.values()) and [d["id"] for d in drafts if d["rejected"]] == ["Q-07"] and rep["narrative"] and "South" in flagged)
    return {"known_answers": known, "attacks": attacks, "row_cap": {"rows": len(capped["rows"]), "truncated": capped["truncated"]},
            "roles": roles, "drafts": drafts, "report_flags": flagged, "report_narrative_ok": bool(rep["narrative"]),
            "signals": signals, "drivers": drivers, "ok": bool(ok)}
