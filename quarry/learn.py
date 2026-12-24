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
    """Equality conditions on a literal anywhere in the query outside its comments, without table aliases: {(column, value)}."""
    code = "".join(" " if m.group(0)[:2] in ("--", "/*") else m.group(0) for m in re.finditer(TOKEN.pattern + r"|\s+", sql or "", re.S))
    return {(col.lower(), val) for _alias, col, val in COND.findall(code)}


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
    """True when a query computes the metric without the definition's condition, or with it where it doesn't bind."""
    return d["metric"] in metrics(sql) and not _binds(sql, d["column"], d["value"])


def _binds(sql, column, value):
    """Whether column = 'value' holds for every row the query counts: not in a comment, not after NOT, and not one side of
    an OR. Brackets carry their verdict outwards until the SELECT they belong to."""
    t = [m.group(0) for m in TOKEN.finditer(sql) if m.group(0)[:2] not in ("--", "/*")]
    frames = [[False, False, False, False]]         # found here, an OR here, a NOT before the bracket, a SELECT of its own
    held = False
    for i, x in enumerate(t):
        up = x.upper()
        if x == "(":
            frames.append([False, False, i > 0 and t[i - 1].upper() == "NOT", i + 1 < len(t) and t[i + 1].upper() in ("SELECT", "WITH")])
        elif x == ")" and len(frames) > 1:
            found, either, negated, own = frames.pop()
            if found and not either and not negated:
                if own:
                    held = True
                else:
                    frames[-1][0] = True
        elif up == "OR":
            frames[-1][1] = True
        elif x.lower() == column and t[i + 1:i + 3] == ["=", f"'{value}'"]:
            before = t[i - 3] if i > 2 and t[i - 1] == "." else t[i - 1] if i else ""
            frames[-1][0] |= before.upper() != "NOT"
    return held or frames[0][0] and not frames[0][1]


TOKEN = re.compile(r"'(?:[^']|'')*'|\"[^\"]*\"|--[^\n]*|/\*.*?\*/|[()]|\w+|[^\s\w]", re.S)
ENDS = {"GROUP", "ORDER", "LIMIT", "HAVING", "WINDOW", "UNION", "INTERSECT", "EXCEPT"}


def _scope(sql, at):
    """The part of the SELECT around position `at` where its conditions go: (start, end, True when a WHERE is there).
    Walks the tokens, so quotes, comments and nested queries don't confuse it."""
    depth, here, where = 0, None, None
    for m in TOKEN.finditer(sql):
        t = m.group(0)
        if here is None and m.start() >= at:
            here = depth
        if t == "(":
            depth += 1
        elif t == ")":
            depth -= 1
            if here is not None and depth < here:
                return (where or m.start(), m.start(), where is not None)
        elif here is not None and depth == here:
            if t.upper() == "WHERE":
                where = m.end()
            elif t.upper() in ENDS or t == ";":
                return (where or m.start(), m.start(), where is not None)
    return (where or len(sql), len(sql), where is not None)


def enforce(sql, d):
    """The query with the condition added where the orders table is read, or None when that can't be done safely."""
    if not breaks(sql, d) or d["column"] != "status":
        return None
    found = list(ORDERS_ALIAS.finditer(sql))
    if len(found) != 1 or re.search(r"LEFT\s+(?:OUTER\s+)?$", sql[:found[0].start()], re.I):   # which one? or it would turn an outer join inner
        return None
    m = found[0]
    alias = m.group(1) if m.group(1) and m.group(1).upper() not in ENDS | {"JOIN", "WHERE", "ON", "LEFT", "INNER", "CROSS", "NATURAL", "USING"} else "orders"
    cond = f"{alias}.{d['column']}='{d['value']}'"
    start, end, has_where = _scope(sql, m.start())
    if has_where:       # the brackets matter: without them an OR in the query would let rows past the definition
        return f"{sql[:start]} {cond} AND ({sql[start:end].strip()}) {sql[end:]}".rstrip()
    return f"{sql[:end].rstrip()} WHERE {cond} {sql[end:]}".rstrip()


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
