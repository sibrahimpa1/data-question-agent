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
ENGINE_FILES = {"__init__.py", "warehouse.py", "guard.py", "agent.py", "questions.py", "recorded.json", "web.py"}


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
    }


def build(out=ROOT / "site" / "index.html"):
    html = (WEB / "index.html").read_text()
    data = json.dumps(payload(), separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    html = (html.replace("/*CSS*/", (WEB / "style.css").read_text())
                .replace("/*DATA*/", "window.QUARRY = " + data + ";")
                .replace("/*ENGINE*/", (WEB / "engine.js").read_text())
                .replace("/*APP*/", (WEB / "app.js").read_text()))
    Path(out).parent.mkdir(exist_ok=True)
    Path(out).write_text(html)
    return str(Path(out).relative_to(ROOT))
