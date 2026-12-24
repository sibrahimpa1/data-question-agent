"""Entry point for the live demo's in-browser engine. The page loads Python (Pyodide) and runs these same files, so
what the page shows comes from the real guard and the real metric layer, not a JavaScript copy of them. The API answers
through the same functions. Also importable and tested in plain Python."""
import copy
import json
import tempfile
from pathlib import Path

from . import agent, explain, guard, live, reader, warehouse
from . import semantic as S

LAYERS = [  # (text in the refusal, layer that stopped it, what that layer does)
    ("one statement", "Single statement", "Only one statement runs per call."),
    ("cost limit", "Cost limit", "A progress handler counts the work SQLite does and stops the query past the limit."),
    ("which isn't allowed", "Function allow-list", "Only listed SQL functions may run; extensions are never loaded."),
    ("rows only", "Row limits", "The role's tables are views that hold only its rows, and the tables underneath can't be read directly."),
    ("reads ", "Authorizer: what may be read", "SQLite asks the authorizer about every table and column the query touches, including inside subqueries and SELECT *."),
    ("read-only", "Read-only connection", "The database file is opened read-only, underneath every other check."),
    ("tries to ", "Authorizer: actions", "Anything other than reading is denied before it runs."),
]


def layer(why):
    for needle, name, what in LAYERS:
        if why and needle in why:
            return {"name": name, "what": what}
    return {"name": "SQLite", "what": "SQLite rejected the query before it ran."}


def ensure():
    guard.ensure_db()
    return "ready"


def describe(sql, role, res):
    """A guard result with the words and the chart the page shows for it."""
    out = {"sql": sql, "role": role, "result": res}
    if res["ok"]:
        out["kind"] = "answer"
        out["chart"] = agent.chart_for(res)
        out["answer"] = agent.template(res) if res["rows"] else "The query ran and returned no rows."
    else:
        why = res["denied"][0] if res["denied"] else res["error"]
        if res["denied"] or why.startswith("calls "):   # some SQLite builds lack the function: same refusal
            out.update(kind="refused", answer=f"Refused: the query {why}.", layer=layer(why))
        elif why.startswith("stopped: "):
            out.update(kind="refused", answer=f"Stopped: {why[9:]}.", layer=layer(why))
        elif any(n in why for n, _, _ in LAYERS[:3]) or "refused" in why:
            out.update(kind="refused", answer=f"Refused: {why}.", layer=layer(why))
        else:  # not a policy decision: the SQL itself is wrong
            out.update(kind="error", answer=f"SQLite couldn't run it: {why}.")
    return out


def run(sql, role):
    """Runs SQL as a role through the guard. Returns JSON for the page."""
    return json.dumps(describe(sql, role, guard.run(sql, role)))


# ---------------------------------------------------------------- everything else the page asks for

_built = {}


def after(load):
    """The warehouse after every load up to and including `load`, built once."""
    if load is None:
        return guard.ensure_db()
    if load not in _built:
        names = list(warehouse.LOADS)
        prev = names[names.index(load) - 1] if names.index(load) else None
        _built[load] = warehouse.apply_load(after(prev), Path(tempfile.mkdtemp(prefix="quarry-")) / f"{load}.db", load)
    return _built[load]


def policy(classes):
    p = copy.deepcopy(guard.POLICY)
    for name, cls in (classes or {}).items():
        col = tuple(name.split(".", 1))
        if cls in ("quarantined", "pii"):
            p["pii"].add(col)
        elif cls == "finance":
            for role, r in p["roles"].items():
                if role != "finance":
                    r["deny"].add(col)
    return p


def context(c):
    if c.get("role") not in guard.POLICY["roles"] or c.get("load") not in (None, *warehouse.LOADS):
        raise S.Bad("unknown role or load")
    ctx = S.Ctx(c["role"], after(c.get("load")), policy(c.get("classes")))
    for m, d in (c.get("layer") or {}).items():
        if m not in S.HISTORY:
            raise S.Bad("unknown metric")
        known, rules = S.facts(ctx)["statuses"], dict(d["rules"])
        if rules.get("statuses"):       # an earlier warehouse may not have a status yet; it then has no orders to count either
            rules["statuses"] = [s for s in rules["statuses"] if s in known]
        ctx.layer[m] = {"v": int(d["v"]), "rules": S.check_rules(rules, ctx)}
    return ctx


def metrics(ctx):
    """The metric list with last month's value, as this role gets it."""
    out, last = [], {"rel": "months", "n": 1}
    for k, m in S.METRICS.items():
        a = S.run(S.check({"metric": k, "period": last, "compare": "previous"}, ctx), ctx)
        out.append({"id": k, "name": m["name"], "says": m["says"], "unit": m["unit"], "up": m.get("up"), "base": S.owner_of_rules(k), "version": a["version"],
                    "value": a.get("total"), "change": a.get("change"), "why": a.get("why"), "sql": a["sql"], "touched": a["touched"], "rules": S.rules(k, ctx)})
    return {"kind": "metrics", "period": S.period_name(S.resolve(last, S.facts(ctx)["last"])), "statuses": S.facts(ctx)["statuses"], "items": out}


def trends(ctx):
    """Every metric month by month, as this role gets it. None where the role may not read it."""
    out = {}
    for k in S.METRICS:
        try:
            out[k] = [[m, None if v is None else round(v, 2)] for m, v in explain._series(S.check({"metric": k, "period": {"rel": "months", "n": 1}}, ctx), ctx)]
        except PermissionError:
            out[k] = None
    return {"kind": "trends", "items": out}


def _ask(ctx, a):
    out = reader.ask(a["question"], ctx)
    sql = live.sample(a["question"], ctx.role)
    if sql:
        res = ctx.run(sql)
        out["draft"] = {"sql": sql, "ok": res["ok"], "check": live.cross_check(a["question"], sql, ctx) if res["ok"] else None}
    return out


OPS = {
    "ask": _ask,
    "open": lambda ctx, a: reader.open_spec(a["spec"], ctx, a.get("slots")),
    "trail": lambda ctx, a: explain.trail(S.check(a["spec"], ctx), ctx),
    "tree": lambda ctx, a: explain.tree(S.check(a["spec"], ctx), ctx, a.get("path") or []),
    "scenario": lambda ctx, a: explain.scenario(S.check(a["spec"], ctx), ctx, a["levers"], a.get("response", 0)),
    "target": lambda ctx, a: explain.target(S.check(a["spec"], ctx), ctx, a.get("goal"), a.get("response", 0)),
    "forecast": lambda ctx, a: explain.forecast(S.check(a["spec"], ctx), ctx),
    "metrics": lambda ctx, a: metrics(ctx),
    "trends": lambda ctx, a: trends(ctx),
    "impact": lambda ctx, a: live.impact(a["metric"], a["rules"], a.get("specs") or [], ctx),
    "proof": lambda ctx, a: {"kind": "proof", "title": S.title(S.check(a["spec"], ctx), ctx), "roles": live.proof(a["spec"], ctx)},
    "certify": lambda ctx, a: {"kind": "certificate", "cert": live.certify(a["spec"], ctx)},
    "expired": lambda ctx, a: {"kind": "expired", "why": live.expired(a["cert"], ctx)},
    "compare": lambda ctx, a: live.compare(a["spec"], context(dict(a["ctx"], load=a.get("since"))), ctx),
    "sql": lambda ctx, a: describe(a["sql"], ctx.role, ctx.run(a["sql"])),
}


def call(op, args):
    """One door for the page: an operation, its arguments, and who is asking of which warehouse (args["ctx"])."""
    try:
        ctx = context(args["ctx"])
        out = OPS[op](ctx, args)
        if op == "sql":
            out["result"].pop("work", None)
        return dict(out, work=ctx.work)
    except S.Bad as e:
        return {"kind": "invalid", "why": str(e)}


def call_json(op, args):
    return json.dumps(call(op, json.loads(args)), sort_keys=True)
