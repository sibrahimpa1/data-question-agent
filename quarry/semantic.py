"""The metric layer. A metric is defined once, by code and named rules, and everything that shows a number compiles it
from here: the question reader, saved analyses, the explain tree, what-ifs and forecasts.

An analysis is a small dict, the spec: {metric, by, where, not, period, compare, sort, top}. It is checked against fixed
lists before any SQL is written, so a spec that arrives in a link or an API call can only pick from what exists here.
The SQL still runs through the guard as the person asking.

Rules (which orders count, what is left out) have versions. Metrics built on another one follow its rules: change what
Net revenue counts and Gross margin, Orders and the rest change with it.
"""
import calendar
import datetime as dt
import re

from . import guard

NET = "oi.qty*oi.unit_price*(1-oi.discount)"
LIST = "oi.qty*oi.unit_price"

# num/den are kept apart because a ratio can't be averaged: totals and splits are rebuilt from the parts.
METRICS = {
    "revenue": {"name": "Net revenue", "unit": "money", "num": f"SUM({NET})", "needs": ["oi"], "says": "Price times quantity, after discounts"},
    "booked": {"name": "Booked revenue", "unit": "money", "num": f"SUM({NET})", "needs": ["oi"], "rules": {"statuses": None},
               "says": "Every order placed, cancelled ones included"},
    "kept": {"name": "Revenue after returns", "unit": "money", "num": "SUM((oi.qty-COALESCE(rt.qty,0))*oi.unit_price*(1-oi.discount))",
             "needs": ["oi", "rt"], "base": "revenue", "says": "Net revenue less the units that came back"},
    "profit": {"name": "Gross profit", "unit": "money", "num": "SUM(oi.qty*(oi.unit_price*(1-oi.discount)-p.unit_cost))", "needs": ["oi", "p"],
               "base": "revenue", "cost": True, "says": "Net revenue less unit cost"},
    "margin": {"name": "Gross margin", "unit": "pct", "num": "SUM(oi.qty*(oi.unit_price*(1-oi.discount)-p.unit_cost))", "den": f"SUM({NET})",
               "needs": ["oi", "p"], "base": "revenue", "cost": True, "says": "Gross profit as a share of Net revenue"},
    "orders": {"name": "Orders", "unit": "count", "num": "COUNT(DISTINCT o.id)", "needs": [], "base": "revenue", "distinct": True,
               "says": "Orders that Net revenue counts"},
    "placed": {"name": "Orders placed", "unit": "count", "num": "COUNT(DISTINCT o.id)", "needs": [], "rules": {"statuses": None}, "distinct": True,
               "says": "Every order, whatever became of it"},
    "aov": {"name": "Average order", "unit": "money", "num": f"SUM({NET})", "den": "COUNT(DISTINCT o.id)", "needs": ["oi"], "base": "revenue",
            "distinct": True, "says": "Net revenue divided by orders"},
    "units": {"name": "Units sold", "unit": "count", "num": "SUM(oi.qty)", "needs": ["oi"], "base": "revenue", "says": "Quantity on counted orders"},
    "customers": {"name": "Active customers", "unit": "count", "num": "COUNT(DISTINCT o.customer_id)", "needs": [], "base": "revenue", "distinct": True,
                  "says": "Customers with at least one counted order"},
    "discount": {"name": "Average discount", "unit": "pct", "num": f"SUM({LIST}*oi.discount)", "den": f"SUM({LIST})", "needs": ["oi"], "base": "revenue",
                 "up": "bad", "says": "Money given away as a share of list price"},
    "discount_line": {"name": "Average line discount", "unit": "pct", "num": "SUM(oi.discount)", "den": "COUNT(*)", "needs": ["oi"], "base": "revenue",
                      "up": "bad", "says": "Every order line counts the same, whatever its value"},
    "return_rate": {"name": "Return rate", "unit": "pct", "num": "SUM(COALESCE(rt.qty,0))", "den": "SUM(oi.qty)", "needs": ["oi", "rt"],
                    "base": "revenue", "up": "bad", "says": "Units that came back, by the month they were ordered"},
    "returned": {"name": "Units returned", "unit": "count", "num": "SUM(COALESCE(rt.qty,0))", "needs": ["oi", "rt"], "base": "revenue", "up": "bad",
                 "says": "Units that came back, by the month they were ordered"},
    "cancel_rate": {"name": "Cancellation rate", "unit": "pct", "num": "COUNT(DISTINCT CASE WHEN o.status='cancelled' THEN o.id END)",
                    "den": "COUNT(DISTINCT o.id)", "needs": [], "rules": {"statuses": None}, "distinct": True, "up": "bad",
                    "says": "Cancelled orders as a share of orders placed"},
}
DIMS = {
    "region": {"name": "region", "sql": "r.name", "needs": ["c", "r"]},
    "segment": {"name": "segment", "sql": "c.segment", "needs": ["c"]},
    "channel": {"name": "channel", "sql": "o.channel", "needs": []},
    "category": {"name": "category", "sql": "p.category", "needs": ["oi", "p"], "line": True},
    "product": {"name": "product", "sql": "p.name", "needs": ["oi", "p"], "line": True},
    "customer": {"name": "customer", "sql": "c.company", "needs": ["c"]},
    "month": {"name": "month", "sql": "substr(o.order_date,1,7)", "needs": [], "time": True},
    "quarter": {"name": "quarter", "sql": "substr(o.order_date,1,4)||' Q'||((CAST(substr(o.order_date,6,2) AS INTEGER)+2)/3)", "needs": [], "time": True},
    "week": {"name": "week", "sql": "date(o.order_date,'-'||strftime('%w',o.order_date)||' days')", "needs": [], "time": True},
    "day": {"name": "day", "sql": "o.order_date", "needs": [], "time": True},
}
FILTERS = ("region", "segment", "channel", "category", "product", "customer")
COLUMNS = {"region": "regions.name", "segment": "customers.segment", "channel": "orders.channel", "category": "products.category",
           "product": "products.name", "customer": "customers.company"}
JOINS = [("oi", "JOIN order_items oi ON oi.order_id=o.id"), ("p", "JOIN products p ON p.id=oi.product_id"),
         ("c", "JOIN customers c ON c.id=o.customer_id"), ("r", "JOIN regions r ON r.id=c.region_id"),
         ("rt", "LEFT JOIN (SELECT order_id, product_id, SUM(qty) AS qty FROM returns GROUP BY 1,2) rt\n  ON rt.order_id=oi.order_id AND rt.product_id=oi.product_id")]
# Net revenue's rules, version by version. Version 2 is what Ravi's corrections taught (see learn.py).
HISTORY = {"revenue": [
    {"v": 1, "rules": {"statuses": None, "exclude": {}}, "by": "marco", "approved_by": "ravi", "on": "2026-03-02", "note": "First definition"},
    {"v": 2, "rules": {"statuses": ["completed"], "exclude": {}}, "by": "ravi", "approved_by": "marco", "on": "2026-11-02",
     "note": "Cancelled orders aren't revenue"}]}
RELS = {"months": 36, "quarters": 12, "years": 3, "weeks": 104, "days": 730}
SORTS = ("value", "low", "worst", "best")


class Bad(ValueError):
    """A spec that names something that doesn't exist."""


class Ctx:
    """Who is asking, of which warehouse, under which policy and which version of the rules."""

    def __init__(self, role, db=None, policy=None, layer=None):
        self.role, self.db, self.policy = role, db or guard.DB, policy or guard.POLICY
        self.layer = dict({k: h[-1] for k, h in HISTORY.items()}, **(layer or {}))
        self.work, self.customers = 0, None

    def run(self, sql, role=None, max_rows=None):
        policy = dict(self.policy, max_rows=max_rows) if max_rows else self.policy
        r = guard.run(sql, role or self.role, db=self.db, policy=policy)
        self.work += r["work"]
        return r

    def scope(self):
        return self.policy["roles"][self.role].get("scope")


# ---------------------------------------------------------------- the warehouse's own facts

_facts = {}


def facts(ctx):
    """The last day in the warehouse and the members of each dimension. Read once per file."""
    st = guard.ensure_db(ctx.db).stat()
    k = (str(ctx.db), st.st_mtime_ns, st.st_size)
    if k not in _facts:
        read = lambda sql: guard.run(sql, "finance", db=ctx.db, policy=dict(guard.POLICY, max_rows=5000))["rows"]  # noqa: E731
        q = lambda sql: [r[0] for r in read(sql)]  # noqa: E731
        first, last = read("SELECT MIN(order_date), MAX(order_date) FROM orders")[0]
        _facts.clear()
        _facts[k] = {"first": first, "last": last, "statuses": q("SELECT DISTINCT status FROM orders ORDER BY 1"),
                     "members": {"region": q("SELECT name FROM regions ORDER BY id"), "segment": q("SELECT DISTINCT segment FROM customers ORDER BY 1"),
                                 "channel": q("SELECT DISTINCT channel FROM orders ORDER BY 1"), "category": q("SELECT DISTINCT category FROM products ORDER BY 1"),
                                 "product": q("SELECT name FROM products ORDER BY id"), "customer": q("SELECT company FROM customers ORDER BY id")}}
    return _facts[k]


# ---------------------------------------------------------------- periods. Weeks run Sunday to Saturday, as in the Monday report.

def _d(s):
    return dt.date(int(s[:4]), int(s[5:7]), int(s[8:10]))


def _eom(d):
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return dt.date(y, m + 1, 1)


def resolve(p, last):
    """A period as (from, to) dates. Relative periods count back from the last day in the warehouse and use whole
    months, quarters, weeks and years: a month that is still running isn't "last month"."""
    t = _d(last)
    if "from" in p:
        return _d(p["from"]), _d(p["to"])
    rel, n = p["rel"], p.get("n", 1)
    if rel == "months":
        end = t if t == _eom(t) else t.replace(day=1) - dt.timedelta(days=1)
        return _add_months(end, 1 - n), end
    if rel == "quarters":
        q = dt.date(t.year, (t.month - 1) // 3 * 3 + 1, 1)
        end = t if t == _eom(_add_months(q, 2)) else q - dt.timedelta(days=1)
        return _add_months(end, 1 - 3 * n), end
    if rel == "years":
        end = t if (t.month, t.day) == (12, 31) else dt.date(t.year - 1, 12, 31)
        return dt.date(end.year - n + 1, 1, 1), end
    if rel == "weeks":
        end = t - dt.timedelta(days=(t.weekday() - 5) % 7)
        return end - dt.timedelta(days=7 * n - 1), end
    if rel == "days":
        return t - dt.timedelta(days=n - 1), t
    if rel == "ytd":
        return dt.date(t.year, 1, 1), t
    if rel == "qtd":
        return dt.date(t.year, (t.month - 1) // 3 * 3 + 1, 1), t
    if rel == "mtd":
        return t.replace(day=1), t
    raise Bad(f"unknown period {rel}")


def before(rng, compare, last):
    """The period to compare with: the one just before, the same one a year earlier, or one that was named."""
    a, b = rng
    if isinstance(compare, dict):
        return resolve(compare, last)
    year = (a.replace(year=a.year - 1, day=min(a.day, 28)) if (a.month, a.day) == (2, 29) else a.replace(year=a.year - 1),
            _eom(b.replace(year=b.year - 1, day=1)) if b == _eom(b) else b.replace(year=b.year - 1, day=min(b.day, 28) if b.month == 2 else b.day))
    whole = a.day == 1 and b == _eom(b)
    if compare == "year" or whole and a.month == 1 and a.year == b.year and b.month > 3:      # a year so far is compared with the same months
        return year
    if whole:
        n = (b.year - a.year) * 12 + b.month - a.month + 1
        return _add_months(a, -n), a - dt.timedelta(days=1)
    return a - (b - a) - dt.timedelta(days=1), a - dt.timedelta(days=1)


def period_name(rng):
    a, b = rng
    m = lambda d: calendar.month_name[d.month]  # noqa: E731
    if a.day == 1 and b == _eom(b):
        n = (b.year - a.year) * 12 + b.month - a.month + 1
        if n == 1:
            return f"{m(a)} {a.year}"
        if n == 3 and a.month % 3 == 1:
            return f"Q{a.month // 3 + 1} {a.year}"
        if n == 12 and a.month == 1:
            return str(a.year)
        return f"{m(a)} to {m(b)} {b.year}" if a.year == b.year else f"{m(a)} {a.year} to {m(b)} {b.year}"
    if a == b:
        return f"{a.day} {m(a)} {a.year}"
    if a.year == b.year and a.month == b.month:
        return f"{a.day} to {b.day} {m(b)} {b.year}"
    return f"{a.day} {m(a)}{'' if a.year == b.year else ' ' + str(a.year)} to {b.day} {m(b)} {b.year}"


# ---------------------------------------------------------------- specs

def _period(p, what="period"):
    if not isinstance(p, dict):
        raise Bad(f"{what} is missing")
    if "rel" in p:
        rel, n = p["rel"], p.get("n", 1)
        if rel in ("ytd", "qtd", "mtd"):
            return {"rel": rel}
        if rel in RELS and isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= RELS[rel]:
            return {"rel": rel, "n": n}
        raise Bad(f"unknown {what}")
    a, b = p.get("from"), p.get("to")
    if not all(isinstance(x, str) and re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}", x) for x in (a, b)):
        raise Bad(f"{what} needs from and to dates, like 2026-10-01")
    try:
        if _d(a) > _d(b):
            raise Bad(f"{what} ends before it starts")
    except ValueError as e:
        raise Bad(str(e))
    return {"from": a, "to": b}


def customers(ctx):
    """The customers this role may name. Someone limited to a region gets theirs only: a name from elsewhere is as unknown
    as one that doesn't exist, so asking about it doesn't confirm who buys there."""
    if not ctx.scope():
        return facts(ctx)["members"]["customer"]
    if ctx.customers is None:
        ctx.customers = [r[0] for r in ctx.run("SELECT company FROM customers ORDER BY id", max_rows=5000)["rows"]]
    return ctx.customers


def members(ctx):
    return dict(facts(ctx)["members"], customer=customers(ctx))


def _members(v, what, ctx):
    if not isinstance(v, dict):
        raise Bad(f"{what} is a set of dimensions")
    out = {}
    for dim in FILTERS:
        if dim not in v:
            continue
        vals = v[dim]
        known = customers(ctx) if dim == "customer" else facts(ctx)["members"][dim]
        if not isinstance(vals, list) or not 0 < len(vals) <= 50 or not all(isinstance(x, str) and x in known for x in vals):
            raise Bad(f"unknown {dim}")
        out[dim] = sorted(set(vals), key=known.index)
    if set(v) - set(out):
        raise Bad(f"{what}: unknown dimension")
    return out


def check(spec, ctx):
    """The spec in its one normal form, or Bad. Nothing outside the fixed lists gets through."""
    if not isinstance(spec, dict) or not isinstance(spec.get("metric"), str) or spec["metric"] not in METRICS:
        raise Bad("unknown metric")
    by = spec.get("by") or []
    if not isinstance(by, list) or len(by) > 2 or len(set(map(str, by))) != len(by) or any(not isinstance(d, str) or d not in DIMS for d in by):
        raise Bad("split by at most two known dimensions")
    if sum(bool(DIMS[d].get("time")) for d in by) > 1:
        raise Bad("only one of the splits can be time")
    out = {"metric": spec["metric"], "by": sorted(by, key=lambda d: not DIMS[d].get("time")), "where": _members(spec.get("where") or {}, "where", ctx),
           "not": _members(spec.get("not") or {}, "not", ctx), "period": _period(spec.get("period"))}
    cmp_ = spec.get("compare")
    if cmp_ is not None:
        out["compare"] = cmp_ if isinstance(cmp_, str) and cmp_ in ("previous", "year") else _period(cmp_, "compare")
    if spec.get("sort") not in (None, "value"):
        if spec["sort"] not in SORTS:
            raise Bad("unknown sort")
        out["sort"] = spec["sort"]
    if spec.get("top") is not None:
        if isinstance(spec["top"], bool) or not isinstance(spec["top"], int) or not 1 <= spec["top"] <= 100:
            raise Bad("top is a number from 1 to 100")
        out["top"] = spec["top"]
    return out


def owner_of_rules(metric):
    m = METRICS[metric]
    while "base" in m:
        metric, m = m["base"], METRICS[m["base"]]
    return metric


def rules(metric, ctx):
    """The rules in force for a metric: its own, or those of the metric it is built on."""
    o = owner_of_rules(metric)
    if o in ctx.layer:
        return ctx.layer[o]["rules"]
    return METRICS[o]["rules"]


def version(metric, ctx):
    o = owner_of_rules(metric)
    return ctx.layer[o]["v"] if o in ctx.layer else 1


def check_rules(r, ctx):
    if not isinstance(r, dict) or set(r) - {"statuses", "exclude"}:
        raise Bad("a definition has statuses and exclusions")
    st, known = r.get("statuses"), facts(ctx)["statuses"]
    if st is not None and (not isinstance(st, list) or not st or any(not isinstance(s, str) or s not in known for s in st)):
        raise Bad("choose at least one order status that exists")
    return {"statuses": sorted(set(st)) if st is not None and set(st) != set(known) else None, "exclude": _members(r.get("exclude") or {}, "exclude", ctx)}


# ---------------------------------------------------------------- SQL

def _q(v):
    return "'" + v.replace("'", "''") + "'"


def _in(col, vals, neg=False):
    if len(vals) == 1:
        return f"{col}{'<>' if neg else '='}{_q(vals[0])}"
    return f"{col} {'NOT ' if neg else ''}IN ({','.join(_q(v) for v in vals)})"


def source(needs, where):
    needs = set(needs)
    if needs & {"p", "rt"}:
        needs.add("oi")
    if "r" in needs:
        needs.add("c")
    return "FROM orders o\n" + "".join(j + "\n" for k, j in JOINS if k in needs) + ("WHERE " + "\n  AND ".join(where) if where else "")


def conditions(spec, rng, ctx):
    """(tables needed, conditions): the period, the metric's rules, then the asker's filters."""
    needs, where = set(), [f"o.order_date BETWEEN '{rng[0]}' AND '{rng[1]}'"]
    ru = rules(spec["metric"], ctx)
    if ru.get("statuses"):
        where.insert(0, _in("o.status", ru["statuses"]))
    for group, neg in ((ru.get("exclude") or {}, True), (spec["where"], False), (spec["not"], True)):
        for dim, vals in group.items():
            needs |= set(DIMS[dim]["needs"])
            where.append(_in(DIMS[dim]["sql"], vals, neg))
    return needs, where


def compile_sql(spec, rng, ctx, by=None, parts=False):
    """One SELECT for one period. parts=True returns numerator and denominator instead of the value."""
    m, by = METRICS[spec["metric"]], spec["by"] if by is None else by
    needs, where = conditions(spec, rng, ctx)
    needs |= set(m["needs"]).union(*[DIMS[d]["needs"] for d in by])
    cols = [f"{DIMS[d]['sql']} AS {d}" for d in by]
    if parts:
        cols += [f"{m['num']} AS num", f"{m['den']} AS den"] if m.get("den") else [f"{m['num']} AS num"]
    else:
        v = f"{'100.0*' if m['unit'] == 'pct' else '1.0*'}{m['num']}\n    / {m['den']}" if m.get("den") else m["num"]
        cols.append((v if m["unit"] == "count" else f"ROUND({v}, {1 if m['unit'] == 'pct' else 2})") + f" AS {spec['metric']}")
    s = "SELECT " + ",\n  ".join(cols) + "\n" + source(needs, where)
    if by:
        n = ",".join(str(i + 1) for i in range(len(by)))
        s += f"\nGROUP BY {n}\nORDER BY {n if DIMS[by[0]].get('time') or parts else str(len(by) + 1) + ' DESC'}"
    return s


# ---------------------------------------------------------------- answers

def change(unit, now, was):
    """Points for a percentage, percent for everything else."""
    if now is None or was is None:
        return None
    if unit == "pct":
        return round(now - was, 1)
    return round(100.0 * (now - was) / abs(was), 1) if was else None


def why_refused(res):
    return res["denied"][0] if res["denied"] else res["error"]


def show(v, unit):
    if v is None:
        return "nothing"
    if unit == "pct":
        return f"{v:.1f}%"
    n = f"{abs(v):,.0f}" if unit == "count" or abs(v) >= 1000 else f"{abs(v):,.2f}"
    return ("-" if v < 0 else "") + ("$" if unit == "money" else "") + n


def show_change(c, unit):
    return f"{abs(c):.1f} point{'' if abs(c) == 1 else 's'}" if unit == "pct" else f"{abs(c):.1f}%"


def run(spec, ctx):
    """Runs a checked spec. Everything on the page comes from this: total, rows, comparison, chart, one-line summary."""
    last = facts(ctx)["last"]
    rng = resolve(spec["period"], last)
    prev = before(rng, spec["compare"], last) if spec.get("compare") else None
    m, unit = METRICS[spec["metric"]], METRICS[spec["metric"]]["unit"]
    sql = compile_sql(spec, rng, ctx)
    out = {"kind": "answer", "spec": spec, "sentence": sentence(spec, ctx), "sql": sql, "unit": unit, "version": version(spec["metric"], ctx),
           "period": [str(rng[0]), str(rng[1]), period_name(rng)], "previous": [str(prev[0]), str(prev[1]), period_name(prev)] if prev else None,
           "scope": ctx.scope()}
    res = ctx.run(sql)
    out["touched"] = res["touched"]
    if not res["ok"]:
        return dict(out, kind="refused", why=why_refused(res), denied=res["denied"])
    one = lambda r: r["rows"][0][-1] if r["ok"] and r["rows"] else None  # noqa: E731
    total = one(ctx.run(compile_sql(spec, rng, ctx, by=[]))) if spec["by"] else one(res)
    was = one(ctx.run(compile_sql(spec, prev, ctx, by=[]))) if prev else None
    n, cols, units, rows = len(spec["by"]), [d for d in spec["by"]] + [spec["metric"]], [None] * len(spec["by"]) + [unit], res["rows"]
    timed = bool(n) and bool(DIMS[spec["by"][0]].get("time"))
    if prev and not timed:
        old = {tuple(r[:n]): r[n] for r in ctx.run(compile_sql(spec, prev, ctx))["rows"]}
        zero = None if m.get("den") else 0
        new = {tuple(r[:n]): r[n] for r in rows}
        rows = [list(k) + [new.get(k, zero), old.get(k, zero)] for k in list(new) + [k for k in old if k not in new]]
        rows = [r + [change(unit, r[n], r[n + 1])] for r in rows]
        cols, units = cols + ["previous", "change"], units + [unit, "points" if unit == "pct" else "percent"]
    sort = spec.get("sort", "value")
    if n and not timed:
        at = len(cols) - 1 if sort in ("worst", "best") and prev else n
        rows.sort(key=lambda r: (r[at] is None, (r[at] or 0) * (1 if sort in ("worst", "low") else -1), str(r[:n])))
    cut = len(rows)
    if spec.get("top") and n and not timed:
        rows = rows[: spec["top"]]
    chart = "number" if not n else ("line" if n == 1 else "lines") if timed else "bar" if n == 1 and len(rows) <= 25 else "table"
    out.update(columns=cols, units=units, rows=rows, of=cut, truncated=res["truncated"], total=total, was=was, change=change(unit, total, was) if prev else None,
               chart=chart, empty=total is None or not rows)
    out["summary"] = summary(out, m)
    return out


def summary(o, m):
    if o["empty"]:
        return f"No orders match in {o['period'][2]}."
    spec, u, s = o["spec"], o["unit"], ""
    if o["change"] is not None:
        c = o["change"]
        s = f"{'Unchanged from' if c == 0 else ('Up ' if c > 0 else 'Down ') + show_change(c, u) + ' on'} {o['previous'][2]}, when it was {show(o['was'], u)}. "
    n, rows = len(spec["by"]), o["rows"]
    if not n:
        return s.strip()
    if o["chart"] in ("line",):
        have = [r for r in rows if r[1] is not None]
        hi, lo = max(have, key=lambda r: r[1]), min(have, key=lambda r: r[1])
        dim = spec["by"][0]
        if dim == "week":       # the first and last week are often cut short by the period, so a low there means nothing
            return s + f"Highest {_when(hi[0], dim)} at {show(hi[1], u)}."
        return s + (f"Highest {_when(hi[0], dim)} at {show(hi[1], u)}, lowest {_when(lo[0], dim)} at {show(lo[1], u)}." if len(have) > 1 else "")
    top = rows[0]
    name = " and ".join(str(x) for x in top[:n])
    if o["chart"] == "lines":
        top = max((r for r in rows if r[2] is not None), key=lambda r: r[2])
        return s + f"Highest: {top[1]} {_when(top[0], spec['by'][0])}, at {show(top[2], u)}."
    if spec.get("sort") in ("worst", "best") and o["change"] is not None:
        c = top[-1]
        if c is None or (c >= 0) == (spec["sort"] == "worst"):
            return s + f"No {DIMS[spec['by'][0]]['name']} {'fell' if spec['sort'] == 'worst' else 'rose'}."
        return s + f"{name} {'fell' if c < 0 else 'rose'} most, from {show(top[-2], u)} to {show(top[n], u)}."
    share = f", {100.0 * top[n] / o['total']:.0f}% of the total" if not m.get("den") and not m.get("distinct") and o["total"] and spec.get("sort") != "low" else ""
    return s + f"{name} is {'lowest' if spec.get('sort') == 'low' else 'highest'} at {show(top[n], u)}{share}."


def _when(v, dim):
    m = re.fullmatch(r"(\d{4})-(\d{2})(?:-(\d{2}))?", str(v))
    if not m:
        return f"in {v}"
    day = f"{int(m.group(3))} " if m.group(3) else ""
    return {"week": "in the week of ", "day": "on "}.get(dim, "in ") + day + calendar.month_name[int(m.group(2))]


def _list(xs):
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def sentence(spec, ctx):
    """The question as code understood it, in parts. A part with a slot can be changed."""
    last = facts(ctx)["last"]
    rng = resolve(spec["period"], last)
    noun = DIMS[spec["by"][0]]["name"] if spec["by"] else ""
    lead = {"worst": "biggest falls", "best": "biggest rises", "low": "lowest"}.get(spec.get("sort"))
    out = [{"t": METRICS[spec["metric"]]["name"], "slot": "metric"}]
    for i, d in enumerate(spec["by"]):
        out += [{"t": " by " if i == 0 else " and "}, {"t": DIMS[d]["name"], "slot": f"by{i}"}]
    if noun and (lead or spec.get("top")):
        out += [{"t": ", "}, {"t": f"{spec.get('top') or ''} {lead or ''}".strip() if spec.get("top") and lead else f"top {spec['top']}" if spec.get("top") else f"{lead} first", "slot": "sort"}]
    for dim, vals in sorted(spec["where"].items(), key=lambda x: x[0] == "region"):
        out += [{"t": " in " if dim == "region" else " and " if out[-1].get("slot", "")[:6] == "where." else " for "}, {"t": _list(vals), "slot": "where." + dim}]
    for dim, vals in spec["not"].items():
        out += [{"t": " without "}, {"t": _list(vals), "slot": "not." + dim}]
    out += [{"t": ", "}, {"t": period_name(rng), "slot": "period"}]
    if spec.get("compare"):
        out += [{"t": ", against "}, {"t": period_name(before(rng, spec["compare"], last)), "slot": "compare"}]
    return out


def title(spec, ctx):
    return "".join(p["t"] for p in sentence(spec, ctx))


def lineage(metric, ctx):
    """What a metric is made of: the metric whose rules it follows, and every column it reads."""
    spec = check({"metric": metric, "period": {"rel": "months", "n": 1}}, ctx)
    res = guard.run(compile_sql(spec, resolve(spec["period"], facts(ctx)["last"]), ctx), "finance", db=ctx.db, policy=ctx.policy, dry=True)
    return {"rules": owner_of_rules(metric), "columns": res["touched"], "roles": [r for r in ctx.policy["roles"] if guard.may_read(r, res["touched"], ctx.policy)]}
