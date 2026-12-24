"""Analysis nobody has to ask for. All of it is code and fixed SQL; no model.

- scan(): watches a few metric families per segment and month, and raises a signal
  when the latest months are both unusual for that series (robust z-score against
  its own last 12 months) and material (a minimum size of change and volume).
  Signals in the same region and month are linked, so a cause and its effect sit together.
- drivers(): splits a change in gross margin between two periods into what each
  segment contributed, and how much of that came from its own margin moving (rate)
  versus its share of revenue moving toward or away from the average (mix).
  The parts add up to the total exactly.
"""
import statistics

from . import guard

REV = "oi.qty*oi.unit_price*(1-oi.discount)"
PROFIT = "oi.qty*(oi.unit_price*(1-oi.discount)-p.unit_cost)"
BASE = """FROM order_items oi JOIN orders o ON o.id=oi.order_id JOIN products p ON p.id=oi.product_id
JOIN customers c ON c.id=o.customer_id JOIN regions r ON r.id=c.region_id"""

# name, SQL returning (segment, month, value, volume), unit, minimum material change, minimum volume, question to dig in
FAMILIES = [
    ("Return rate", f"""SELECT p.name, substr(o.order_date,1,7), 100.0*COALESCE(SUM(rt.q),0)/SUM(oi.qty), SUM(oi.qty)
FROM order_items oi JOIN orders o ON o.id=oi.order_id JOIN products p ON p.id=oi.product_id
LEFT JOIN (SELECT order_id, product_id, SUM(qty) q FROM returns GROUP BY 1,2) rt ON rt.order_id=oi.order_id AND rt.product_id=oi.product_id
WHERE o.status='completed' GROUP BY 1,2""", "%", 8.0, 100, "Q-06"),
    ("Average discount", f"""SELECT r.name||' · '||p.category, substr(o.order_date,1,7), 100.0*AVG(oi.discount), SUM(oi.qty)
{BASE} WHERE o.status='completed' GROUP BY 1,2""", "%", 8.0, 100, "Q-02"),
    ("Gross margin", f"""SELECT r.name, substr(o.order_date,1,7), 100.0*SUM({PROFIT})/SUM({REV}), SUM(oi.qty)
{BASE} WHERE o.status='completed' GROUP BY 1,2""", "%", 5.0, 200, "Q-01"),
    ("Revenue", f"""SELECT o.channel, substr(o.order_date,1,7), SUM({REV}), SUM(oi.qty)
FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.status='completed' GROUP BY 1,2""", "", None, 200, "Q-07"),
    ("Cancellation rate", """SELECT channel, substr(order_date,1,7), 100.0*SUM(status='cancelled')/COUNT(*), COUNT(*)
FROM orders GROUP BY 1,2""", "%", 4.0, 100, "Q-10"),
]
BY_REGION = {"Average discount", "Gross margin"}
COST = {"Gross margin"}          # built on unit cost
Z = 4.0
MONTHS = 2  # how many of the latest months to watch


def _q(sql, db=None):
    r = guard.run(sql, "finance", db=db or guard.DB, policy=dict(guard.POLICY, max_rows=20_000))
    assert r["ok"], r
    return r["rows"]


def month_name(m):
    y, mm = m.split("-")
    return ["January", "February", "March", "April", "May", "June", "July", "August", "September",
            "October", "November", "December"][int(mm) - 1] + " " + y


def scan(db=None):
    signals = []
    for name, sql, unit, min_abs, min_vol, ask in FAMILIES:
        series = {}
        for seg, m, v, vol in _q(sql, db):
            series.setdefault(seg, {})[m] = (v, vol)
        for seg, pts in series.items():
            months = sorted(pts)
            for m in months[-MONTHS:]:
                hist = [pts[x][0] for x in months if x < m][-12:]
                if len(hist) < 6:
                    continue
                v, vol = pts[m]
                med = statistics.median(hist)
                mad = statistics.median([abs(h - med) for h in hist])
                spread = max(1.4826 * mad, 0.5 if unit == "%" else abs(med) * 0.02)  # floor: noise in quiet series
                z = (v - med) / spread
                material = abs(v - med) >= min_abs if min_abs is not None else abs(v - med) >= 0.25 * abs(med)
                if abs(z) >= Z and material and vol >= min_vol:
                    up = v > med
                    val = f"{v:.1f}{unit}" if unit else f"{v:,.0f}"
                    usual = f"{med:.1f}{unit}" if unit else f"{med:,.0f}"
                    signals.append({
                        "id": f"S-{len(signals) + 1:02d}", "metric": name, "segment": seg, "month": m, "value": round(v, 1),
                        "usual": round(med, 1), "z": round(z, 1), "direction": "up" if up else "down", "unit": unit,
                        "text": f"{name} for {seg} {'rose' if up else 'fell'} to {val} in {month_name(m)}, against a usual {usual}.",
                        "history": [[x, round(pts[x][0], 2)] for x in months[-13:]], "ask": ask,
                        "region": seg.split(" · ")[0] if name in BY_REGION else None})
    signals.sort(key=lambda s: -abs(s["z"]))
    for i, s in enumerate(signals):
        s["id"] = f"S-{i + 1:02d}"
    for s in signals:  # same region and month: probably one story
        s["related"] = [t["id"] for t in signals if t is not s and s["region"] and t["region"] == s["region"] and t["month"] == s["month"]]
    return signals


def drivers(a, b, dim="r.name", where="1=1", label="region", db=None):
    """Margin change from period a to period b (each a (from, to) date pair), split by `dim`."""
    def per(rng):
        rows = _q(f"""SELECT {dim}, SUM({REV}), SUM({PROFIT}) {BASE}
WHERE o.status='completed' AND o.order_date BETWEEN '{rng[0]}' AND '{rng[1]}' AND {where} GROUP BY 1""", db)
        tot = sum(r[1] for r in rows)
        return {r[0]: (r[1] / tot, r[2] / r[1]) for r in rows}, sum(r[2] for r in rows) / tot
    pa, ma = per(a)
    pb, mb = per(b)
    parts, avg = [], (ma + mb) / 2
    for k in sorted(set(pa) | set(pb)):
        sa, ra = pa.get(k, (0.0, 0.0))
        sb, rb = pb.get(k, (0.0, 0.0))
        rate = (sa + sb) / 2 * (rb - ra) * 100
        mix = (sb - sa) * ((ra + rb) / 2 - avg) * 100   # share moving toward a below-average segment lowers margin
        parts.append({label: k, "share_before": round(sa * 100, 1), "share_after": round(sb * 100, 1),
                      "margin_before": round(ra * 100, 1), "margin_after": round(rb * 100, 1),
                      "rate": round(rate, 2), "mix": round(mix, 2), "total": round(rate + mix, 2)})
    parts.sort(key=lambda p: p["total"])
    top = parts[0] if (mb - ma) < 0 else parts[-1]
    effect = "its own margin moving" if abs(top["rate"]) >= abs(top["mix"]) else "its share of revenue changing"
    return {"before": round(ma * 100, 2), "after": round(mb * 100, 2), "change": round((mb - ma) * 100, 2), "parts": parts,
            "by": label, "periods": [list(a), list(b)],
            "summary": f"{top[label]} accounts for {top['total']:+.1f} of the {(mb - ma) * 100:+.1f} points, mostly from {effect}."}


def south_margin_drivers():
    """The Q-01 story: South, September vs October 2026, by product category."""
    return drivers(("2026-09-01", "2026-09-30"), ("2026-10-01", "2026-10-31"), dim="p.category", where="c.region_id=2", label="category")


def week_drivers():
    from .report import PREV, WEEK
    return drivers(PREV, WEEK)
