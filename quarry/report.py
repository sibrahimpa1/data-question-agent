"""The Monday report. Every KPI comes from a fixed, reviewed query; code finds what
moved and by how much; Claude writes the paragraph, and its numbers are checked."""
import json
from pathlib import Path

from . import guard
from .agent import NUM

REV = "oi.qty*oi.unit_price*(1-oi.discount)"
WEEK = ("2026-10-25", "2026-10-31")
PREV = ("2026-10-18", "2026-10-24")

KPI_SQL = f"""SELECT ROUND(SUM({REV}),2) AS revenue, COUNT(DISTINCT o.id) AS orders,
 ROUND(SUM({REV})/COUNT(DISTINCT o.id),2) AS aov,
 ROUND(100.0*SUM(oi.qty*(oi.unit_price*(1-oi.discount)-p.unit_cost))/SUM({REV}),1) AS margin_pct
FROM orders o JOIN order_items oi ON oi.order_id=o.id JOIN products p ON p.id=oi.product_id
WHERE o.status='completed' AND o.order_date BETWEEN '{{a}}' AND '{{b}}'"""

REGION_SQL = f"""SELECT r.name AS region, ROUND(SUM({REV}),2) AS revenue,
 ROUND(100.0*SUM(oi.qty*(oi.unit_price*(1-oi.discount)-p.unit_cost))/SUM({REV}),1) AS margin_pct
FROM orders o JOIN order_items oi ON oi.order_id=o.id JOIN products p ON p.id=oi.product_id
JOIN customers c ON c.id=o.customer_id JOIN regions r ON r.id=c.region_id
WHERE o.status='completed' AND o.order_date BETWEEN '{{a}}' AND '{{b}}' GROUP BY r.name ORDER BY r.name"""

DAILY_SQL = f"""SELECT o.order_date AS day, ROUND(SUM({REV}),2) AS revenue FROM orders o JOIN order_items oi ON oi.order_id=o.id
WHERE o.status='completed' AND o.order_date BETWEEN '2026-09-01' AND '2026-10-31' GROUP BY 1 ORDER BY 1"""

THRESH = {"revenue": 10.0, "orders": 10.0, "aov": 8.0, "margin_pct": 3.0}   # % change, or points for margin
SAMPLE = json.loads((Path(__file__).parent / "sample.json").read_text())["report"]


def q(sql, db=None, **kw):
    r = guard.run(sql.format(**kw), "finance", db=db or guard.DB)
    assert r["ok"], r
    return r


def build(db=None):
    now = q(KPI_SQL, db, a=WEEK[0], b=WEEK[1])
    before = q(KPI_SQL, db, a=PREV[0], b=PREV[1])
    kpis = []
    for i, c in enumerate(now["columns"]):
        a, b = now["rows"][0][i], before["rows"][0][i]
        if a is None and c == "revenue":
            a = 0.0
        change = None if a is None or not b else round(a - b, 1) if c == "margin_pct" else round(100.0 * (a - b) / b, 1)
        kpis.append({"key": c, "now": a, "before": b, "change": change, "unit": "pts" if c == "margin_pct" else "%",
                     "flag": change is not None and abs(change) >= THRESH[c]})
    rn, rb = q(REGION_SQL, db, a=WEEK[0], b=WEEK[1]), q(REGION_SQL, db, a=PREV[0], b=PREV[1])
    regions = []
    new, old = ({r[0]: r[1:] for r in x["rows"]} for x in (rn, rb))
    for name in sorted(set(new) | set(old)):        # by name: a region that sold nothing in one of the weeks isn't in both lists
        (rev, m), was = new.get(name, (0.0, None)), old.get(name, (0.0, None))[1]
        move = None if m is None or was is None else round(m - was, 1)
        regions.append({"region": name, "revenue": rev, "margin_now": m, "margin_before": was, "change": move,
                        "flag": m is None or m < 35 or move is not None and abs(m - was) >= THRESH["margin_pct"]})
    daily = q(DAILY_SQL, db)["rows"]
    facts = [k["now"] for k in kpis] + [k["before"] for k in kpis] + [k["change"] for k in kpis] + \
            [v for r in regions for v in (r["revenue"], r["margin_now"], r["margin_before"], r["change"])]
    facts = [f for f in facts if f is not None]
    text = SAMPLE["text"]
    def known(n):
        n = abs(float(n.replace(",", "")))
        return any(abs(n - abs(f)) < 0.051 or abs(n - round(abs(f))) < 0.51 or abs(n - abs(f) / 1000) < 0.51 for f in facts)
    stray = [n for n in NUM.findall(text) if not known(n)]
    return {"week": WEEK, "previous": PREV, "kpis": kpis, "regions": regions, "daily": daily,
            "narrative": text if not stray else None, "narrative_rejected": stray or None,
            "queries": {"kpis": KPI_SQL.format(a=WEEK[0], b=WEEK[1]), "regions": REGION_SQL.format(a=WEEK[0], b=WEEK[1])}}
