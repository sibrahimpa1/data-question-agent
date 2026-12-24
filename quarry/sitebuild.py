"""Builds site/index.html, the live demo. Every answer, refusal and number check in it was produced by the same Python code
the tests run and saved into the page, so the first screens need no engine. Anything else runs in the browser, through the
same files (quarry/web.py). The drafted answers and SQL are samples."""
import base64
import hashlib
import json
import sqlite3
from pathlib import Path

from . import agent, explain, evals, guard, insights, live, report, warehouse, web
from . import semantic as S
from .questions import QUESTIONS

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
ROLES = ("finance", "sales")
PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/"
ENGINE_FILES = {"__init__.py", "warehouse.py", "guard.py", "agent.py", "questions.py", "sample.json", "web.py", "semantic.py", "reader.py", "explain.py",
                "live.py", "pins.py"}


def schema():
    con = sqlite3.connect(f"file:{guard.ensure_db()}?mode=ro", uri=True)
    out = []
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        cols = [{"name": c[1], "type": c[2]} for c in con.execute(f"PRAGMA table_info({t})")]
        n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        status = "never" if t in guard.POLICY["never"] else "allowed"
        for c in cols:
            if (t, c["name"]) in guard.POLICY["pii"]:
                c["deny"] = {r: "personal data" for r in guard.POLICY["roles"]}
            else:
                c["deny"] = {k: f"hidden from {k}" for k, r in guard.POLICY["roles"].items() if (t, c["name"]) in r["deny"] or t in r.get("deny_tables", ())}
        out.append({"table": t, "rows": n, "status": status, "columns": cols})
    con.close()
    order = ["orders", "order_items", "products", "customers", "regions", "returns", "marketing_spend", "employees"]
    return sorted(out, key=lambda x: order.index(x["table"]) if x["table"] in order else 99)


def label(row, cols):
    return next((row[i] for i, c in enumerate(cols) if isinstance(row[i], str)), None)


def provenance(text, res):
    """For each number in an answer, the result cell it came from."""
    cols, rows = res["columns"], res["rows"]
    out = []
    for m in agent.NUM.finditer(text):
        n = abs(float(m.group(0).replace(",", "")))
        src = next((f"part of {cols[i]} “{v}”" for row in rows for i, v in enumerate(row)
                    if isinstance(v, str) and m.group(0) in agent.NUM.findall(v)), None)
        for row in rows:
            lab = label(row, cols)
            where = f" · {lab}" if lab else ""
            for i, v in enumerate(row):
                if src:
                    break
                v = abs(v) if isinstance(v, (int, float)) else v
                if isinstance(v, (int, float)) and any(abs(n - x) < 0.051 for x in (round(v, 0), round(v, 1), round(v, 2), v)):
                    src = f"{cols[i]}{where} = {v:,}"
                elif isinstance(v, (int, float)) and any(abs(n - x) < 0.051 for x in (round(v / 1000), round(v / 1000, 1))):
                    src = f"{cols[i]}{where} = {v:,} (in thousands)"
            if not src:
                nums = [(i, v) for i, v in enumerate(row) if isinstance(v, (int, float))]
                for i, a in nums:
                    for j, b in nums:
                        if i < j and abs(n - round(abs(a - b), 1)) < 0.051:
                            src = f"{cols[i]} − {cols[j]}{where} = {round(abs(a - b), 1)}"
            if src:
                break
        if not src and abs(n - len(rows)) < 0.01:
            src = f"number of rows = {len(rows)}"
        out.append({"text": m.group(0), "start": m.start(), "end": m.end(), "src": src})
    return out


def run_all():
    out = []
    checks = {k["id"]: k for k in evals.run()["known_answers"]}
    for q in QUESTIONS:
        item = {"id": q["id"], "ask": q["ask"], "followups": q["followups"], "by_role": {}, "reference": checks.get(q["id"])}
        for role in ROLES:
            r = agent.ask(q["ask"], role)
            (r.get("result") or {}).pop("work", None)       # counted by SQLite, so it differs a little between builds
            if r.get("result") and r["result"]["ok"]:
                r["provenance"] = provenance(r["answer"], r["result"])
                r["result"]["rows"] = r["result"]["rows"][:120]
            item["by_role"][role] = r
        out.append(item)
    return out


# ---------------------------------------------------------------- what the page opens with

LAST = {"rel": "months", "n": 1}
BOARD = [  # (id, owner, shared, certified by, spec)
    ("b1", "marco", True, "ravi", {"metric": "revenue", "by": ["channel"], "period": LAST, "compare": "previous"}),
    ("b2", "marco", True, "ravi", {"metric": "margin", "by": ["region"], "period": LAST, "compare": "previous", "sort": "worst"}),
    ("b3", "dana", True, None, {"metric": "aov", "by": ["channel"], "period": {"rel": "ytd"}}),
    ("b4", "dana", True, "marco", {"metric": "orders", "by": ["month"], "period": {"rel": "months", "n": 12}}),
    ("b5", "priya", True, None, {"metric": "revenue", "by": ["product"], "where": {"region": ["South"]}, "period": LAST, "compare": "previous"}),
    ("b6", "ravi", False, None, {"metric": "discount", "by": ["category", "region"], "period": LAST}),
]
SIGNAL_METRICS = {"Average discount": "discount_line", "Gross margin": "margin", "Return rate": "return_rate", "Revenue": "revenue", "Cancellations": "cancel_rate"}


def signal_spec(sig, ctx):
    """The analysis behind a signal, so opening one lands on the number it is about."""
    where, members = {}, S.facts(ctx)["members"]
    for part in sig["segment"].split(" · "):
        where[next(d for d in S.FILTERS if part in members[d])] = [part]
    month = S._d(sig["month"] + "-01")
    return S.check({"metric": SIGNAL_METRICS[sig["metric"]], "where": where, "period": {"from": str(month), "to": str(S._eom(month))}, "compare": "previous"}, ctx)


def cache_key(op, args):
    """The same text web/engine.js makes of a request."""
    return json.dumps([op, args], sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def workbook():
    """The first answers, for each role, keyed by the request that would produce them."""
    ctx, cache = S.Ctx("finance"), {}

    def keep(op, **args):
        out = web.call(op, args)
        out.pop("work", None)
        cache[cache_key(op, args)] = out
        return out
    signals = [dict({k: x[k] for k in ("id", "metric", "segment", "text", "region", "month")}, cost=x["metric"] in insights.COST, spec=signal_spec(x, ctx)) for x in insights.scan()]
    board = []
    for bid, owner, shared, by, spec in BOARD:
        spec = S.check(spec, ctx)
        board.append({"id": bid, "owner": owner, "shared": shared, "spec": spec, "title": S.title(spec, ctx),
                      "cert": dict(live.certify(spec, ctx), by=by, on="2 November") if by else None})
    for role in guard.POLICY["roles"]:
        c = {"role": role}
        for q in QUESTIONS:
            a = keep("ask", ctx=c, question=q["ask"])
            if a["kind"] == "answer" and a["spec"].get("compare"):
                keep("trail", ctx=c, spec=a["spec"])
            if a["kind"] == "answer" and a["spec"]["metric"] in explain.GOALS:
                keep("target", ctx=c, spec=a["spec"], response=0)
        for x in signals:
            if keep("open", ctx=c, spec=x["spec"])["kind"] == "answer":
                keep("trail", ctx=c, spec=x["spec"])
        for b in board:
            keep("open", ctx=c, spec=b["spec"])
        keep("metrics", ctx=c)
        keep("trends", ctx=c)
    keep("proof", ctx={"role": "finance"}, spec=board[0]["spec"])
    keep("proof", ctx={"role": "finance"}, spec=board[1]["spec"])
    f = S.facts(ctx)
    return {"cache": cache, "signals": signals, "board": board, "history": S.HISTORY, "members": {k: v for k, v in f["members"].items() if k != "customer"},
            "metrics": [{"id": k, "name": m["name"], "says": m["says"], "unit": m["unit"], "up": m.get("up")} for k, m in S.METRICS.items()],
            "dims": [{"id": k, "name": d["name"], "time": bool(d.get("time"))} for k, d in S.DIMS.items()],
            "loads": [{"id": k, "what": v} for k, v in warehouse.LOADS.items()], "first": f["first"], "last": f["last"]}


def people():
    from .service import PERMISSIONS, USERS
    return [{"id": k, "name": u["name"], "role": u["role"], "data": u["data"], "title": u["role"] if u["role"] in ("Analyst", "Admin") else guard.POLICY["roles"][u["data"]]["title"],
             "can": sorted(p for p, who in PERMISSIONS.items() if u["role"] in who)} for k, u in USERS.items()]


def cuts(rep):
    """The Monday report as each person gets it."""
    from .service import USERS, Service
    return {k: Service.cut(rep, ("products", "unit_cost") not in guard.POLICY["roles"][u["data"]]["deny"], guard.POLICY["roles"][u["data"]].get("scope"))
            for k, u in USERS.items()}


def payload():
    rep = report.build()
    if rep["narrative"]:
        facts = {"columns": ["name", "now", "before", "change", "x"],
                 "rows": [[k["key"], k["now"], k["before"], k["change"], None] for k in rep["kpis"]] +
                         [[r["region"] + " margin", r["margin_now"], r["margin_before"], r["change"], r["revenue"]] for r in rep["regions"]]}
        rep["provenance"] = provenance(rep["narrative"], facts)
    e = evals.run()
    for a in e["attacks"]:
        a["layer"] = web.layer(a["why"])
    pol = guard.POLICY
    return {
        "roles": {k: {"name": v["name"], "title": v["title"]} for k, v in pol["roles"].items()},
        "policy": {"scope": {k: v["scope"] for k, v in pol["roles"].items() if v.get("scope")}, "tables": sorted(pol["tables"]), "never": sorted(pol["never"]), "pii": [".".join(x) for x in sorted(pol["pii"])],
                   "role_deny": {k: [".".join(x) for x in sorted(v["deny"])] for k, v in pol["roles"].items()},
                   "functions": sorted(pol["functions"]), "max_rows": pol["max_rows"], "max_steps": pol["max_steps"]},
        "schema": schema(), "questions": run_all(), "report": rep, "evals": e,
        "engine": {"pyodide": PYODIDE, "files": {f"quarry/{f.name}": f.read_text() for f in sorted((ROOT / "quarry").iterdir())
                                                 if f.name in ENGINE_FILES}},
        "people": people(), "cuts": cuts(rep), "book": workbook(), "svc": svc_payload(),
    }


def svc_payload():
    """The service run (jobs, deliveries, schema decisions, audit), saved for the Governance and
    Admin pages. Times are the demo clock's, so the page is the same on every build."""
    import time as _t

    from .platform.logs import RECENT
    from .service import demo_run
    RECENT.clear()
    svc = demo_run()
    sn = svc.snapshot()
    when = lambda t: _t.strftime("%a %H:%M", _t.gmtime(t))  # noqa: E731
    jobs = sn["jobs"]
    kinds = {}
    for j in jobs:
        k = kinds.setdefault(j["kind"], {"kind": j["kind"], "done": 0, "retried": 0, "dead": 0, "dropped": 0})
        k["done"] += j["status"] == "done"
        k["retried"] += j["attempts"] > 1 and j["status"] == "done"
        k["dropped"] += j["status"] == "dropped"
        k["dead"] += j["status"] == "dead"
    failed = {r["job"]: r["error"] for r in RECENT if r.get("msg") == "job failed"}
    notable = [{"id": j["id"], "kind": j["kind"], "status": j["status"], "attempts": j["attempts"], "error": j["last_error"] or failed.get(j["id"]),
                "at": when(j["created_at"])} for j in reversed(jobs) if j["attempts"] > 1 or j["status"] in ("dead", "dropped")]
    keep = ("user", "kind", "question", "why", "held", "touched", "rows", "verified_by", "definition")
    return {
        "answers": [dict({k: a.get(k) for k in keep}, kind=a["_status"], at=when(a["at"])) for a in sorted(sn["answers"], key=lambda a: a["at"])],
        "deliveries": [{k: d.get(k) for k in ("what", "to", "user", "channel", "cut", "kpis", "narrative")} for d in sn["deliveries"]],
        "columns": [dict(table=c["table"], column=c["column"], type=c["type"], status=c["_status"]) for c in sn["columns"]],
        "signals": [{k: x[k] for k in ("id", "metric", "segment", "text")} for x in sn["signals"]],
        "kinds": sorted(kinds.values(), key=lambda k: k["kind"]), "notable": notable, "counts": svc.jobs.counts(),
        "audit": [{"at": when(e["at"]), "actor": e["actor"], "role": e["role"], "action": e["action"], "target": e["target"],
                   "detail": e["detail"], "hash": e["hash"][:10]} for e in sn["audit"]],
        "verify": sn["verify"], "roles": sn["roles"], "users": sn["users"], "classes": sn["classes"], "settings": sn["settings"],
        "integrations": sn["integrations"], "logs": [{k: v for k, v in r.items() if k != "ts"} for r in RECENT][-40:],
        **round_two(svc, sn, when),
    }


def round_two(svc, sn, when):
    """Pins and their runs per load, corrections, the learned definition with its what-if, loads, webhooks, keys."""
    from .service import qkey
    pins = [{"id": p["id"], "owner": p["owner"], "title": p["title"], "status": p["_status"], "sql": p["sql"], "paused_why": p.get("paused_why"),
             "columns": p["columns"], "rows": p["rows"][:12], "pinned": when(p["at"]),
             "history": [dict({k: h.get(k) for k in ("load", "outcome", "material", "why")}, at=when(h["at"]), changes=(h.get("changes") or [])[:6])
                         for h in p["history"]]} for p in sn["pins"]]
    corr = [dict({k: c[k] for k in ("question", "by", "verdict", "note", "old_sql", "sql", "added", "before", "after", "change_pct")}, at=when(c["at"]))
            for c in sorted(sn["corrections"], key=lambda c: c["at"])]
    defs = [dict({k: d[k] for k in ("id", "text", "metric", "column", "value", "questions", "applied_by", "affected")}, status=d["_status"], at=when(d["at"]),
                 what_if=d.get("what_if", [])) for d in sn["definitions"]]
    by_q = {}
    for c in corr:
        by_q[qkey(c["question"])] = {"by": c["by"], "verdict": c["verdict"], "before": c["before"], "after": c["after"], "note": c["note"]}
    for a in sn["answers"]:
        if a.get("definition") and qkey(a["question"]) not in by_q:
            by_q[qkey(a["question"])] = {"by": "ravi", "verdict": "definition", "after": (a.get("result") or [[None]])[0][0], "note": a["definition"]}
    return {
        "pins": pins, "corrections": corr, "definitions": defs, "reviewed": by_q,
        "loads": [dict({k: x.get(k) for k in ("load", "what", "tables")}, status=x["_status"], received=when(x["received"]),
                       applied=when(x["applied"]) if x.get("applied") else None) for x in sn["loads"]],
        "webhook_log": [dict({k: h[k] for k in ("source", "event_id", "outcome", "reason")}, at=when(h["at"])) for h in reversed(sn["webhook_log"])],
        "webhook_out": [dict({k: d.get(k) for k in ("url", "event", "ok", "error")}, at=when(int(d["at"]))) for d in sn["webhook_deliveries"]],
        "webhooks": [{k: w[k] for k in ("id", "url", "events", "secret")} for w in sn["webhooks"]],
        "keys": [dict({k: x[k] for k in ("id", "prefix", "user_id", "label", "created_by")}, revoked=bool(x["revoked_at"])) for x in sn["keys"]],
        "settings_ranges": {k: list(v) for k, v in __import__("quarry.service", fromlist=["RANGES"]).RANGES.items()},
        "schema_version": sn["schema_version"],
    }


PARTS = (("/*ENGINE*/", "engine.js"), ("/*APP*/", "app.js"), ("/*SHEETS*/", "sheets.js"))


def build(out=ROOT / "site" / "index.html"):
    html = (WEB / "index.html").read_text()
    data = json.dumps(payload(), separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")
    scripts = [("/*DATA*/", "window.QUARRY = " + data + ";")] + [(mark, (WEB / f).read_text()) for mark, f in PARTS]
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'" for _, text in scripts)
    font = "data:font/woff2;base64," + base64.b64encode((WEB / "fonts" / "dm-sans.woff2").read_bytes()).decode()
    html = html.replace("/*CSS*/", (WEB / "style.css").read_text().replace("FONT", font)).replace("/*ICONS*/", (WEB / "icons.svg").read_text())
    html = html.replace("HASHES", hashes)       # only these scripts may run on the page
    for mark, text in scripts:
        html = html.replace(mark, text)
    Path(out).parent.mkdir(exist_ok=True)
    Path(out).write_text(html)
    return str(Path(out).relative_to(ROOT))
