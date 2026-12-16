"""Corrections that teach. All code, no model.

When an analyst corrects an answer, the conditions the corrected SQL adds (o.status = 'completed') are
recorded against the metric the query computes (revenue, margin). When corrections to at least two
different questions add the same condition to the same metric, that is no longer a one-off fix but a
definition the team keeps applying by hand, so code proposes it as a metric definition.

A what-if lists every query that would break the definition and what its number would become with the
condition added. Once the analyst lead applies it, a query that computes the metric without the
condition is answered with the condition added and says so, instead of quietly counting the wrong rows.
"""
import re

METRICS = {
    "revenue": re.compile(r"unit_price\s*\*\s*\(\s*1\s*-\s*(?:\w+\.)?discount\s*\)", re.I),
    "margin": re.compile(r"unit_cost", re.I),
}
LABEL = {"revenue": "Revenue", "margin": "Gross margin"}
COND = re.compile(r"(?:\b(\w+)\.)?\b(\w+)\s*=\s*'([^']*)'")
ORDERS_ALIAS = re.compile(r"\b(?:FROM|JOIN)\s+orders(?:\s+(?:AS\s+)?(\w+))?", re.I)
MIN_QUESTIONS = 2


def metrics(sql):
    return sorted(m for m, rx in METRICS.items() if sql and rx.search(sql))


def conditions(sql):
    """Equality conditions on a literal anywhere in the query, without table aliases: {(column, value)}."""
    return {(col.lower(), val) for _alias, col, val in COND.findall(sql or "")}


def added(old_sql, new_sql):
    return sorted(conditions(new_sql) - conditions(old_sql))


def def_id(metric, col, val):
    return f"{metric}:{col}={val}"


def describe(metric, col, val):
    return f"{LABEL.get(metric, metric.title())} counts only orders where {col} = '{val}'"


def suggestions(corrections, applied=(), dismissed=()):
    """Corrections: [{question, by, metrics, added: [[col, val]]}]. A condition added for the same metric in
    corrections to MIN_QUESTIONS different questions becomes a suggested definition."""
    seen = {}
    for c in corrections:
        for metric in c["metrics"]:
            for col, val in c["added"]:
                k = def_id(metric, col, val)
                s = seen.setdefault(k, {"id": k, "metric": metric, "column": col, "value": val, "text": describe(metric, col, val),
                                        "questions": [], "by": []})
                if c["question"] not in s["questions"]:
                    s["questions"].append(c["question"])
                if c["by"] not in s["by"]:
                    s["by"].append(c["by"])
    return [s for k, s in sorted(seen.items()) if len(s["questions"]) >= MIN_QUESTIONS and k not in applied and k not in dismissed]


def breaks(sql, d):
    """True when a query computes the metric without the definition's condition."""
    return d["metric"] in metrics(sql) and (d["column"], d["value"]) not in conditions(sql)


def enforce(sql, d):
    """The query with the condition added on the orders table, or None when that can't be done safely."""
    if not breaks(sql, d) or d["column"] != "status":
        return None
    m = ORDERS_ALIAS.search(sql)
    if not m:
        return None
    alias = m.group(1) if m.group(1) and m.group(1).upper() not in ("JOIN", "WHERE", "ON", "GROUP", "ORDER", "LIMIT") else "orders"
    cond = f"{alias}.{d['column']}='{d['value']}'"
    w = re.search(r"\bWHERE\b", sql, re.I)
    if w:
        return sql[:w.end()] + f" {cond} AND" + sql[w.end():]
    g = re.search(r"\b(GROUP\s+BY|ORDER\s+BY|LIMIT)\b", sql, re.I)
    at = g.start() if g else len(sql)
    return sql[:at].rstrip() + f" WHERE {cond} " + sql[at:]


def first_number(res):
    for row in (res or {}).get("rows", []):
        for v in row:
            if isinstance(v, (int, float)):
                return v
    return None


def what_if(d, queries, run):
    """queries: [{key, question, sql, role}]; run(sql, role) -> guard result. Every query that breaks the
    definition, with its first number before and after the condition is added."""
    out = []
    for q in queries:
        if not q.get("sql") or not breaks(q["sql"], d):
            continue
        fixed = enforce(q["sql"], d)
        before, after = run(q["sql"], q["role"]), run(fixed, q["role"]) if fixed else None
        b, a = first_number(before), first_number(after)
        out.append({"key": q["key"], "question": q["question"], "before": b, "after": a, "fixed_sql": fixed,
                    "change_pct": round(100.0 * (a - b) / b, 1) if a is not None and b else None})
    return out
