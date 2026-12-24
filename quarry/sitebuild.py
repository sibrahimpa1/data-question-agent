"""Builds site/index.html, the live demo. Nothing in the page is mocked up: every
answer, refusal, chart choice and number check below was produced by the same
Python code the tests run, once for each role, and saved into the page."""
import json
import sqlite3
from pathlib import Path

from . import agent, evals, guard, insights, report, web
from .questions import QUESTIONS

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
ROLES = ("finance", "sales")
PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/"
ENGINE_FILES = {"__init__.py", "warehouse.py", "guard.py", "agent.py", "questions.py", "recorded.json", "web.py", "semantic.py", "reader.py", "explain.py",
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
                c["deny"] = {r: "personal data" for r in ROLES}
            else:
                c["deny"] = {r: f"hidden from {r}" for r in ROLES if (t, c["name"]) in guard.POLICY["roles"][r]["deny"]}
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
        "policy": {"tables": sorted(pol["tables"]), "never": sorted(pol["never"]), "pii": [".".join(x) for x in sorted(pol["pii"])],
                   "role_deny": {k: [".".join(x) for x in sorted(v["deny"])] for k, v in pol["roles"].items()},
                   "functions": sorted(pol["functions"]), "max_rows": pol["max_rows"], "max_steps": pol["max_steps"]},
        "schema": schema(), "questions": run_all(), "report": rep, "evals": e,
        "insights": {"signals": insights.scan(), "south": insights.south_margin_drivers(), "week": insights.week_drivers(),
                     "cost_metrics": ["Gross margin"]},
        "engine": {"pyodide": PYODIDE, "files": {f"quarry/{f.name}": f.read_text() for f in sorted((ROOT / "quarry").iterdir())
                                                 if f.name in ENGINE_FILES}},
        "start": ["Q-07", "Q-01"],
        "svc": svc_payload(),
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


def build(out=ROOT / "site" / "index.html"):
    html = (WEB / "index.html").read_text()
    data = json.dumps(payload(), separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    html = (html.replace("/*CSS*/", (WEB / "style.css").read_text())
                .replace("/*DATA*/", "window.QUARRY = " + data + ";")
                .replace("/*ENGINE*/", (WEB / "engine.js").read_text())
                .replace("/*APP*/", (WEB / "app.js").read_text())
                .replace("/*OPS*/", (WEB / "ops.js").read_text())
                .replace("/*DESK*/", (WEB / "desk.js").read_text()))
    Path(out).parent.mkdir(exist_ok=True)
    Path(out).write_text(html)
    return str(Path(out).relative_to(ROOT))
