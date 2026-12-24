"""The question loop. The model writes the SQL and a short answer (hand-written samples offline;
QUARRY_LIVE=1 calls the API with the schema the asker's role may see). Code runs
the SQL through the guard, picks the chart from the shape of the result, and
checks that every number in the answer is in the result before showing it."""
import json
import os
import re
import sqlite3
from pathlib import Path
from urllib.parse import quote

from . import guard
from .questions import QUESTIONS

SAMPLE = json.loads((Path(__file__).parent / "sample.json").read_text())
MODEL = "claude-opus-5-5"
BY_TEXT = {q["ask"].lower(): q for q in QUESTIONS}


def schema_for(role, policy=None, db=None):
    """The schema text Claude sees: only what this role may read."""
    policy = policy or guard.POLICY
    deny = policy["pii"] | policy["roles"][role]["deny"]
    con = sqlite3.connect(f"file:{quote(str(db or guard.ensure_db()))}?mode=ro", uri=True)
    hidden = policy["roles"][role].get("deny_tables", ())
    out = []
    for t in sorted(policy["tables"] - set(hidden)):
        cols = [c[1] for c in con.execute(f"PRAGMA table_info({t})") if (t, c[1]) not in deny]
        out.append(f"{t}({', '.join(cols)})")
    con.close()
    return "\n".join(out)


# ---------------------------------------------------------------- charts

def is_period(v):
    return isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", v) is not None


def chart_for(res):
    cols, rows = res["columns"], res["rows"]
    if not rows:
        return {"kind": "empty"}
    nums = [i for i, c in enumerate(cols) if all(isinstance(r[i], (int, float)) or r[i] is None for r in rows)]
    if len(rows) == 1 and len(cols) == 1 and nums:
        return {"kind": "number", "value": 0}
    texts = [i for i in range(len(cols)) if i not in nums]
    period = next((i for i in texts if all(is_period(r[i]) for r in rows)), None)
    if period is not None and nums:
        others = [i for i in texts if i != period]
        if len(others) == 1:  # period + a series column: one line per series
            return {"kind": "lines", "x": period, "series": others[0], "y": nums[0]}
        return {"kind": "line", "x": period, "y": nums}
    if len(texts) == 1 and nums and len(rows) <= 20:
        return {"kind": "bar", "x": texts[0], "y": nums}
    return {"kind": "table"}


# ---------------------------------------------------------------- answer checks

NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def allowed_numbers(res):
    ok = set()
    for row in res["rows"]:
        vals = [v for v in row if isinstance(v, (int, float))]
        for v in vals:
            for d in (0, 1, 2):
                ok.add(round(v, d))
            ok.add(round(v / 1000))         # "214k"
            ok.add(round(v / 1000, 1))
        for a in vals:                      # differences inside a row: "down 13.7 points"
            for b in vals:
                ok.add(round(abs(a - b), 1))
        for v in row:
            if isinstance(v, str):
                for n in NUM.findall(v):
                    ok.add(float(n.replace(",", "")))
    ok.add(len(res["rows"]))
    return ok


def check_answer(text, res):
    ok = allowed_numbers(res)
    bad = []
    for m in NUM.finditer(text):
        n = float(m.group(0).replace(",", ""))
        if not any(abs(n - a) < 0.051 for a in ok):
            bad.append(m.group(0))
    return bad


def nothing(res):
    """No rows, or one row of empty totals, which is what SUM gives when no row matches."""
    return not res["rows"] or len(res["rows"]) == 1 and all(v is None for v in res["rows"][0])


def template(res):
    cols, rows = res["columns"], res["rows"]
    if nothing(res):
        return "Nothing matches that question."
    if len(rows) == 1 and len(cols) == 1:
        return f"{cols[0].replace('_', ' ').capitalize()}: {rows[0][0]:,}."
    texts = [i for i, c in enumerate(cols) if isinstance(rows[0][i], str)]
    nums = [i for i, c in enumerate(cols) if isinstance(rows[0][i], (int, float))]
    if texts and nums:
        return f"{rows[0][texts[0]]} comes first on {cols[nums[0]].replace('_', ' ')}, at {rows[0][nums[0]]:,}. The full result is below."
    return f"The result has {len(rows)} rows; see the table below."


# ---------------------------------------------------------------- the loop

def live_sql(question, role, policy=None, db=None):  # pragma: no cover - needs an API key
    import anthropic
    msg = anthropic.Anthropic(timeout=40.0, max_retries=1).beta.messages.create(
        model=MODEL, max_tokens=900, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": {
            "type": "object", "additionalProperties": False, "required": ["sql", "answer", "followups"],
            "properties": {"sql": {"type": ["string", "null"]}, "answer": {"type": "string"}, "followups": {"type": "array", "items": {"type": "string"}}}}}},
        system="You write one read-only SQLite SELECT for a sales warehouse, then a two-sentence answer using only numbers the query returns. "
               "If the question is too vague to answer, set sql to null and ask what they mean. Schema:\n" + schema_for(role, policy, db),
        messages=[{"role": "user", "content": question}])
    return json.loads("".join(b.text for b in msg.content if b.type == "text"))


def ask(question, role, policy=None, db=None, sql=None, rewrite=None):
    """sql: a verified query to use instead of the model's. rewrite(sql) -> (sql, note or None): the service's
    metric definitions, applied before the query runs."""
    q = BY_TEXT.get(question.strip().lower())
    if sql is not None:
        followups, answers = (q["followups"], SAMPLE.get(q["id"], {})) if q else ([], {})
    elif os.environ.get("QUARRY_LIVE") == "1":
        rec = live_sql(question, role, policy, db)
        sql, followups = rec["sql"], rec["followups"]
        answers = {role: rec["answer"]}
    elif q:
        sql, followups, answers = q["sql"], q["followups"], SAMPLE.get(q["id"], {})
    else:
        return {"question": question, "role": role, "kind": "offline", "message": "Offline mode answers the sample questions only. Set QUARRY_LIVE=1 to ask anything."}
    out = {"id": q["id"] if q else None, "question": question, "role": role, "sql": sql, "followups": followups}
    if sql is None:
        return dict(out, kind="clarify", answer=answers.get("clarify") or answers.get(role) or "What would you like to know?")
    if rewrite:
        sql, note = rewrite(sql)
        if note:
            out.update(sql=sql, definition=note)
    res = guard.run(sql, role, db=db or guard.DB, policy=policy or guard.POLICY)
    out["result"] = res
    if not res["ok"]:
        why = res["denied"][0] if res["denied"] else res["error"]
        return dict(out, kind="refused", answer=f"I can't answer that: the query {why}.")
    out["chart"] = chart_for(res)
    draft = answers.get(role) or answers.get("any") or ""
    if nothing(res):                    # a draft written before the rows were seen has nothing to stand on
        return dict(out, kind="answer", answer=template(res), draft={"text": draft, "rejected": "the query found nothing" if draft else None})
    bad = check_answer(draft, res) if draft else ["(no draft)"]
    if bad:
        out.update(kind="answer", answer=template(res), draft={"text": draft, "rejected": f"states {', '.join(bad)}, which isn't in the result"})
    else:
        out.update(kind="answer", answer=draft, draft={"text": draft, "rejected": None})
    return out
