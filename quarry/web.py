"""Entry point for the live demo's in-browser engine. The page loads Python (Pyodide)
and runs these same files, so SQL typed into the demo goes through the real guard,
not a JavaScript copy of it. Also importable and tested in plain Python."""
import json

from . import agent, guard

LAYERS = [  # (text in the refusal, layer that stopped it, what that layer does)
    ("one statement", "Single statement", "Only one statement runs per call."),
    ("cost limit", "Cost limit", "A progress handler counts the work SQLite does and stops the query past the limit."),
    ("which isn't allowed", "Function allow-list", "Only listed SQL functions may run; extensions are never loaded."),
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


def run(sql, role):
    """Runs SQL as a role through the guard. Returns JSON for the page."""
    res = guard.run(sql, role)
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
    return json.dumps(out)
