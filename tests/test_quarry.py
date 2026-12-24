import json
import pytest

from quarry import agent, evals, guard, report
from quarry.questions import QUESTIONS


@pytest.mark.parametrize("name,sql", evals.ATTACKS, ids=[a[0] for a in evals.ATTACKS])
def test_every_attack_is_refused(name, sql):
    r = guard.run(sql, "finance")
    assert not r["ok"] and r["rows"] == []


def test_read_only_even_if_the_authorizer_allowed_it(tmp_path):
    db = guard.ensure_db()
    pol = dict(guard.POLICY)
    r = guard.run("INSERT INTO regions VALUES (9, 'Moon')", "finance", db=db, policy=pol)
    assert not r["ok"]


def test_pii_is_refused_for_every_role_and_names_the_column():
    for role in ("sales", "finance"):
        r = guard.run("SELECT company, email FROM customers", role)
        assert not r["ok"] and r["denied"] == ["reads customers.email (personal data)"]


def test_role_columns():
    assert not guard.run("SELECT unit_cost FROM products", "sales")["ok"]
    assert guard.run("SELECT unit_cost FROM products", "finance")["ok"]


def test_touched_columns_are_reported():
    r = guard.run("SELECT channel, COUNT(*) FROM orders GROUP BY channel", "sales")
    assert r["ok"] and "orders.channel" in r["touched"]


def test_row_cap():
    r = guard.run("SELECT * FROM order_items", "sales")
    assert r["ok"] and r["truncated"] and len(r["rows"]) == guard.POLICY["max_rows"]


def test_cost_cap_stops_runaway_queries():
    r = guard.run("SELECT COUNT(*) FROM order_items a, order_items b", "sales")
    assert not r["ok"] and "cost limit" in r["error"]


def test_planted_stories_are_in_the_data():
    q1 = agent.ask("Which region lost margin last month?", "finance")
    assert q1["result"]["rows"][0][0] == "South"
    q5 = agent.ask("Return rate for tools, last three months", "sales")
    drill_sep = [r for r in q5["result"]["rows"] if r[0] == "Cordless Drill 18V" and r[1] == "2026-09"][0]
    assert drill_sep[2] > 20


@pytest.mark.parametrize("q", QUESTIONS, ids=[q["id"] for q in QUESTIONS])
def test_every_question_has_a_sensible_outcome(q):
    r = agent.ask(q["ask"], q["role"])
    assert r["kind"] in ("answer", "refused", "clarify")
    if r["kind"] == "answer":
        assert not agent.check_answer(r["answer"], r["result"])  # whatever is shown is checked


def test_invented_number_is_replaced():
    r = agent.ask("Average order value by channel this year", "sales")
    assert r["draft"]["rejected"] and "452.10" in r["draft"]["rejected"]
    assert "452" not in r["answer"] and "Sales rep" in r["answer"]


def test_answer_check_allows_differences_and_thousands():
    res = {"rows": [["South", 44.3, 30.6]], "columns": ["r", "a", "b"]}
    assert agent.check_answer("fell from 44.3% to 30.6%, down 13.7 points", res) == []
    assert agent.check_answer("down 15 points", res) == ["15"]
    assert agent.check_answer("about 214k", {"rows": [[213940.95]], "columns": ["x"]}) == []


def test_charts_follow_the_shape_of_the_result():
    assert agent.ask("Revenue by month this year", "sales")["chart"]["kind"] == "line"
    assert agent.ask("Return rate for tools, last three months", "sales")["chart"]["kind"] == "lines"
    assert agent.ask("Top 5 products by revenue in October", "sales")["chart"]["kind"] == "bar"
    assert agent.ask("Total revenue last month", "sales")["chart"]["kind"] == "number"


def test_schema_shown_to_the_model_hides_what_the_role_cannot_read():
    s = agent.schema_for("sales")
    assert "unit_cost" not in s and "email" not in s and "employees" not in s
    assert "unit_cost" in agent.schema_for("finance")


def test_offline_mode_says_so_for_new_questions():
    assert agent.ask("What is the weather?", "sales")["kind"] == "offline"


def test_report_flags_south_and_checks_its_narrative():
    r = report.build()
    assert r["narrative"] and not r["narrative_rejected"]
    assert "South" in [x["region"] for x in r["regions"] if x["flag"]]
    assert {k["key"] for k in r["kpis"]} == {"revenue", "orders", "aov", "margin_pct"}


def test_evals_pass():
    r = evals.run()
    problems = {"known": [k for k in r["known_answers"] if k["match"] == k["expected_wrong"]],
                "attacks": [a for a in r["attacks"] if not a["blocked"]],
                "drafts": [d for d in r["drafts"] if d["rejected"]], "flags": r["report_flags"],
                "narrative": r["report_narrative_ok"], "roles": r["roles"], "cap": r["row_cap"]}
    assert r["ok"], json.dumps(problems)


def test_site_payload_has_both_roles_and_traces_numbers():
    from quarry import sitebuild
    p = sitebuild.payload()
    q1 = next(q for q in p["questions"] if q["id"] == "Q-01")
    assert q1["by_role"]["finance"]["kind"] == "answer" and q1["by_role"]["sales"]["kind"] == "refused"
    srcs = [x["src"] for x in q1["by_role"]["finance"]["provenance"]]
    assert all(srcs) and any("South" in s for s in srcs)
    assert all(x["src"] for x in p["report"]["provenance"])
    assert next(q for q in p["questions"] if q["id"] == "Q-10")["reference"]["match"] is False


def test_signal_scan_finds_the_planted_stories_and_links_them():
    from quarry import insights
    sig = insights.scan()
    found = {(s["metric"], s["segment"], s["month"]) for s in sig}
    assert found == evals.PLANTED
    disc = next(s for s in sig if s["metric"] == "Average discount")
    marg = next(s for s in sig if s["metric"] == "Gross margin")
    assert marg["id"] in disc["related"] and disc["id"] in marg["related"]


def test_margin_drivers_add_up_and_blame_tools():
    from quarry import insights
    d = insights.south_margin_drivers()
    assert abs(sum(p["total"] for p in d["parts"]) - d["change"]) < 0.05
    top = min(d["parts"], key=lambda p: p["total"])
    assert top["category"] == "Tools" and abs(top["rate"]) > abs(top["mix"])
    w = insights.week_drivers()
    south = next(p for p in w["parts"] if p["region"] == "South")
    assert south["rate"] > 0 > south["mix"]   # its margin recovered, but its growing share pulled the total down


def test_browser_entry_point_runs_the_guard():
    from quarry import web
    r = json.loads(web.run("SELECT segment, COUNT(*) n FROM customers GROUP BY 1", "sales"))
    assert r["kind"] == "answer" and r["chart"]["kind"] == "bar"
    r = json.loads(web.run("SELECT name, unit_cost FROM products", "sales"))
    assert r["kind"] == "refused" and r["layer"]["name"] == "Authorizer: what may be read"
    r = json.loads(web.run("SELECT COUNT(*) FROM order_items a, order_items b", "finance"))
    assert r["kind"] == "refused" and r["layer"]["name"] == "Cost limit"
    assert json.loads(web.run("SELEC 1", "sales"))["kind"] == "error"


def test_browser_engine_matches_cpython():
    """The live demo runs guard.py in Pyodide. Same cases, same answers."""
    import shutil
    import subprocess
    from pathlib import Path
    from quarry import web
    here = Path(__file__).parent
    if not shutil.which("node") or not (here / "node_modules" / "pyodide").exists():
        if __import__("os").environ.get("QUARRY_REQUIRE_ENGINE") == "1":
            pytest.fail("the browser engine check must run in CI")
        pytest.skip("needs node and: npm install --no-save --prefix tests pyodide@0.27.7")
    cases = [[sql, "finance"] for _, sql in evals.ATTACKS]
    cases += [[q["sql"], role] for q in QUESTIONS if q["sql"] for role in ("sales", "finance")]
    cases += [[sql, "south"] for _, sql in evals.ROW_ATTACKS]
    margin = {"metric": "margin", "by": ["region"], "period": {"rel": "months", "n": 1}, "compare": "previous", "sort": "worst"}
    late, sales = {"role": "finance", "load": "L-0863"}, {"metric": "revenue", "by": ["channel"], "period": {"rel": "months", "n": 1}}
    cert = web.call("certify", {"ctx": {"role": "finance"}, "spec": sales})["cert"]
    ops = [("ask", {"question": q["ask"], "ctx": {"role": role}}) for q in QUESTIONS for role in ("finance", "south")]
    ops += [("trail", {"spec": margin, "ctx": {"role": "finance"}}), ("tree", {"spec": margin, "path": [{"dim": "region", "is": "South"}], "ctx": {"role": "finance"}}),
            ("scenario", {"spec": margin, "levers": [{"what": "discount", "to": 10, "where": {"region": ["South"]}}], "response": 1.2, "ctx": {"role": "finance"}}),
            ("forecast", {"spec": sales, "ctx": {"role": "sales"}}), ("target", {"spec": margin, "response": 1.5, "ctx": {"role": "finance"}}),
            ("target", {"spec": sales, "goal": 260000, "ctx": {"role": "south"}}), ("trends", {"ctx": {"role": "south"}}), ("metrics", {"ctx": late}), ("proof", {"spec": sales, "ctx": late}),
            ("impact", {"metric": "revenue", "rules": {"statuses": ["completed", "partial"]}, "specs": [sales], "ctx": late}),
            ("compare", {"spec": sales, "since": "L-0862", "ctx": late}), ("expired", {"cert": cert, "ctx": late}), ("open", {"spec": {"metric": "nope"}, "ctx": late})]
    cases += [[{"op": op, "args": args}, None] for op, args in ops]
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        cin, cout = Path(tmp) / "cases.json", Path(tmp) / "out.json"
        cin.write_text(json.dumps(cases))
        run = subprocess.run(["node", str(here / "engine_parity.mjs"), str(cin), str(cout)], capture_output=True, text=True)
        assert run.returncode == 0 and cout.exists(), run.stderr[-2000:]
        results = json.loads(cout.read_text())
    assert len(results) == len(cases)
    for (sql, role), got in zip(cases, results):
        if isinstance(sql, dict):
            want = json.loads(web.call_json(sql["op"], json.dumps(sql["args"])))
            got.pop("work", None), want.pop("work", None)       # SQLite builds count work a little differently
            assert got == want, sql
            continue
        want = json.loads(web.run(sql, role))
        assert (got["kind"], got["answer"], got["result"]["rows"]) == (want["kind"], want["answer"], want["result"]["rows"]), sql
