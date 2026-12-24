"""What happens to a number after it was answered: it is saved, shared, certified, and the data underneath it moves.

- An analysis is saved as its spec, never as rows. Sharing one shares the question; whoever opens it gets the answer
  their own role allows.
- certify() records what the number rested on: the version of the metric's rules, the type and classification of every
  column it read, and the order statuses that existed. expired() compares that with today and names each difference.
- impact() shows what a changed definition would do to every number built on it, before anyone approves it.
- proof() runs one analysis as every role and checks the row limits from the outside: what a regional role gets must equal
  what an unrestricted role gets for that region.
"""
import sqlite3
from urllib.parse import quote

from . import guard, pins, reader
from . import semantic as S
from .questions import QUESTIONS


def columns(db, policy):
    """{table.column: type and class}: the shape of the warehouse as the policy sees it."""
    con = sqlite3.connect(f"file:{quote(str(guard.ensure_db(db)))}?mode=ro", uri=True)
    try:
        out = {}
        for t in sorted(policy["tables"]):
            for c in con.execute(f"PRAGMA table_info({t})"):
                k = (t, c[1])
                hidden = [r for r in policy["roles"] if k in policy["roles"][r]["deny"]]
                out[f"{t}.{c[1]}"] = f"{c[2]}, {'personal data' if k in policy['pii'] else 'hidden from ' + ' and '.join(hidden) if hidden else 'open'}"
        return out
    finally:
        con.close()


def certify(spec, ctx):
    """What the number rests on today."""
    spec = S.check(spec, ctx)
    a = S.run(spec, ctx)
    if a["kind"] != "answer":
        raise S.Bad(f"it can't be certified: {a['why']}")
    cols = columns(ctx.db, ctx.policy)
    return {"metric": S.owner_of_rules(spec["metric"]), "version": S.version(spec["metric"], ctx), "statuses": S.facts(ctx)["statuses"],
            "columns": {c: cols[c] for c in a["touched"]}}


def expired(cert, ctx):
    """Why a certification no longer holds, in words. Empty when it does."""
    out, cols = [], columns(ctx.db, ctx.policy)
    now = S.version(cert["metric"], ctx)
    if now != cert["version"]:
        out.append(f"{S.METRICS[cert['metric']]['name']} is now version {now}; this was certified on version {cert['version']}")
    for c, was in cert["columns"].items():
        if c not in cols:
            out.append(f"{c} is gone from the warehouse")
        elif cols[c] != was:
            out.append(f"{c} changed from {was} to {cols[c]}")
    if S.rules(cert["metric"], ctx).get("statuses"):
        new = [s for s in S.facts(ctx)["statuses"] if s not in cert["statuses"]]
        if new:
            out.append(f"orders have a new status, {S._list(new)}, that no one has decided how to count")
        gone = [s for s in cert["statuses"] if s not in S.facts(ctx)["statuses"]]
        if gone:
            out.append(f"no order has the status {S._list(gone)} any more")
    return out


def compare(spec, before, after):
    """What moved in an analysis between two warehouses: the total, then row by row."""
    a, b = S.run(S.check(spec, before), before), S.run(S.check(spec, after), after)
    if "answer" not in (a["kind"], b["kind"]) or a["kind"] != b["kind"]:
        return {"kind": "refused", "why": b.get("why") or a.get("why")}
    plain = lambda r: {"columns": r["columns"], "rows": [[S.period_name((S._d(v + "-01"), S._eom(S._d(v + "-01")))) if i == 0 and r["columns"][0] == "month" else v  # noqa: E731
                                                          for i, v in enumerate(row)] for row in r["rows"]]}
    changes = [c for c in pins.diff(plain(a), plain(b)) if c["column"] in (None, spec["metric"])] if spec.get("by") else []
    return {"kind": "compared", "unit": b["unit"], "before": a["total"], "after": b["total"], "change": S.change(b["unit"], b["total"], a["total"]), "changes": changes[:8]}


def impact(metric, rules, specs, ctx):
    """Every number that follows this metric's rules, under the current ones and under the proposed ones."""
    if metric not in ctx.layer:
        raise S.Bad("that metric follows another one's rules")
    rules = S.check_rules(rules, ctx)
    if rules == S.check_rules(ctx.layer[metric]["rules"], ctx):
        raise S.Bad("nothing would change")
    after = S.Ctx(ctx.role, ctx.db, ctx.policy, dict(ctx.layer, **{metric: {"v": ctx.layer[metric]["v"] + 1, "rules": rules}}))
    out, last = [], {"rel": "months", "n": 1}
    plain = [{"metric": m, "period": last} for m in S.METRICS if S.owner_of_rules(m) == metric]
    for saved, sp in [(False, s) for s in plain] + [(True, s) for s in specs]:
        sp = S.check(sp, ctx)
        if S.owner_of_rules(sp["metric"]) != metric:
            continue
        flat = {k: v for k, v in sp.items() if k not in ("compare", "sort", "top")}
        a, b = S.run(dict(flat, by=[]), ctx), S.run(dict(flat, by=[]), after)
        row = {"title": S.title(sp, ctx) if saved else S.METRICS[sp["metric"]]["name"], "saved": saved, "unit": S.METRICS[sp["metric"]]["unit"]}
        if a["kind"] != "answer":
            out.append(dict(row, refused=a["why"]))
            continue
        out.append(dict(row, before=a["total"], after=b["total"], change=S.change(a["unit"], b["total"], a["total"])))
    ctx.work += after.work
    return {"metric": metric, "rules": rules, "from": ctx.layer[metric]["v"], "to": ctx.layer[metric]["v"] + 1, "period": S.period_name(S.resolve(last, S.facts(ctx)["last"])),
            "rows": out}


def proof(spec, ctx):
    """One analysis, as each role gets it."""
    out = []
    for role, r in ctx.policy["roles"].items():
        c = S.Ctx(role, ctx.db, ctx.policy, ctx.layer)
        sp = S.check(spec, ctx)         # named by someone who may see every region
        a = S.run(sp, c)
        row = {"role": role, "name": r["name"], "title": r["title"], "scope": r.get("scope"), "unit": a["unit"], "kind": a["kind"], "total": a.get("total"),
               "why": a.get("why"), "rows": len(a.get("rows", [])), "matches": None}
        if r.get("scope") and a["kind"] == "answer" and sp["where"].get("region", [r["scope"]]) == [r["scope"]]:
            full = S.Ctx("finance", ctx.db, ctx.policy, ctx.layer)
            other = S.run(S.check(dict(sp, where=dict(sp["where"], region=[r["scope"]])), full), full)
            row["matches"] = other["rows"] == a["rows"] and other["total"] == a["total"]
        out.append(row)
    return out


def cross_check(question, sql, ctx):
    """Runs drafted SQL next to the metric layer's own answer to the same question. None when the reader didn't
    understand all of the question, or the two results can't be lined up."""
    r = reader.read(question, ctx)
    if r["kind"] != "spec" or r["unused"]:
        return None
    a, d = S.run(r["spec"], ctx), ctx.run(sql)
    if a["kind"] != "answer" or not d["ok"] or not d["rows"]:
        return None
    n = len(r["spec"]["by"])
    drafted = {tuple(v for v in row if isinstance(v, str)): [v for v in row if isinstance(v, (int, float))] for row in d["rows"]}
    if n and not any(tuple(row[:n]) in drafted for row in a["rows"]):
        return None
    for row in a["rows"]:
        got = drafted.get(tuple(row[:n]))
        if got is None or row[n] is None:
            continue
        near = min(got, key=lambda v: abs(v - row[n]), default=None)
        if near is None or abs(near - row[n]) > max(0.06, abs(row[n]) * 1e-6):
            why = None
            for m in ("booked", "revenue", "kept", "placed", "orders"):
                alt = S.run(dict(r["spec"], metric=m), ctx)
                hit = next((x[n] for x in alt.get("rows", []) if x[:n] == row[:n]), None)
                if hit is not None and near is not None and abs(hit - near) <= 0.06:
                    why = f"the draft measured {S.METRICS[m]['name'].lower()}"
                    break
            return {"agrees": False, "where": ", ".join(map(str, row[:n])) or None, "draft": near, "metric": row[n], "unit": a["unit"], "why": why}
    return {"agrees": True}


def sample(question, role):
    """The sample query for a question, if there is one."""
    k = " ".join(question.lower().split())
    q = next((q for q in QUESTIONS if " ".join(q["ask"].lower().split()) == k and q["sql"]), None)
    return q and q["sql"]
