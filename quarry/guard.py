"""Runs model-written SQL safely. Every rule here is enforced by SQLite itself,
not by parsing the SQL text:

- the database is opened read-only;
- an authorizer callback sees every table and column the query touches and every
  function it calls, and denies anything outside the policy for the asker's role;
- a progress handler stops queries that do too much work;
- results are capped, and the asker is told when they were cut.
"""
import sqlite3

from .warehouse import DB

# What each role may read. Columns listed under "deny" are refused even in allowed tables.
POLICY = {
    "tables": {"regions", "customers", "products", "orders", "order_items", "returns", "marketing_spend"},
    "never": {"employees"},                                   # HR data: not connected to this assistant
    "pii": {("customers", "email"), ("customers", "phone")},  # never returned to anyone
    "roles": {
        "sales": {"name": "Dana Ortiz", "title": "Sales director", "deny": {("products", "unit_cost")}},
        "finance": {"name": "Marco Bell", "title": "Finance lead", "deny": set()},
    },
    "functions": {"sum", "count", "avg", "min", "max", "round", "strftime", "date", "substr", "coalesce", "abs", "cast", "lower", "upper",
                  "ifnull", "nullif", "julianday", "total", "iif", "printf", "length", "trim", "replace", "instr"},
    "max_rows": 500,
    "max_steps": 3_000_000,
}

A = sqlite3
ALLOWED_ACTIONS = {A.SQLITE_SELECT, A.SQLITE_READ, A.SQLITE_FUNCTION, getattr(A, "SQLITE_RECURSIVE", 33)}
# Authorizer action codes (fixed by SQLite). Listed by hand: newer Pythons also export
# SQLITE_LIMIT_* and error constants whose values overlap these.
ACTION_NAMES = {1: "create index", 2: "create table", 9: "delete", 10: "drop index", 11: "drop table", 18: "insert",
                19: "change the setting", 22: "begin or end a transaction", 23: "update", 24: "attach", 25: "detach", 26: "alter table",
                27: "reindex", 28: "analyze", 29: "create a virtual table", 30: "drop a virtual table", 32: "use a savepoint"}


def ensure_db(db=DB):
    if not db.exists():
        from .warehouse import build
        build(db)
    return db


def run(sql, role, db=DB, policy=POLICY):
    """Returns {ok, columns, rows, truncated, touched, denied, error}."""
    ensure_db(db)
    deny_cols = policy["pii"] | policy["roles"][role]["deny"]
    touched, denied = set(), []

    def authorizer(action, arg1, arg2, dbname, source):
        if action == A.SQLITE_READ:
            if arg1 == "sqlite_master" or arg1 and arg1.startswith("sqlite_"):
                denied.append(f"reads the database catalogue ({arg1})")
                return A.SQLITE_DENY
            if arg1 in policy["never"]:
                denied.append(f"reads {arg1}, which this assistant isn't allowed to see")
                return A.SQLITE_DENY
            if arg1 not in policy["tables"]:
                denied.append(f"reads {arg1}, which isn't on the allow-list")
                return A.SQLITE_DENY
            if (arg1, arg2) in deny_cols:
                why = "personal data" if (arg1, arg2) in policy["pii"] else f"not visible to the {role} role"
                denied.append(f"reads {arg1}.{arg2} ({why})")
                return A.SQLITE_DENY
            touched.add(f"{arg1}.{arg2}")
            return A.SQLITE_OK
        if action == A.SQLITE_FUNCTION:
            if arg2.lower() not in policy["functions"]:
                denied.append(f"calls {arg2}(), which isn't allowed")
                return A.SQLITE_DENY
            return A.SQLITE_OK
        if action in ALLOWED_ACTIONS:
            return A.SQLITE_OK
        denied.append(f"tries to {ACTION_NAMES.get(action, str(action)).replace('_', ' ')}" + (f" {arg1}" if arg1 else ""))
        return A.SQLITE_DENY

    steps = {"n": 0}

    def progress():
        steps["n"] += 1
        return 1 if steps["n"] * 1000 > policy["max_steps"] else 0

    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.set_authorizer(authorizer)
    con.set_progress_handler(progress, 1000)
    out = {"ok": False, "columns": [], "rows": [], "truncated": False, "touched": [], "denied": [], "error": None}
    try:
        cur = con.execute(sql)
        out["columns"] = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(policy["max_rows"] + 1)
        out["truncated"] = len(rows) > policy["max_rows"]
        out["rows"] = [list(r) for r in rows[: policy["max_rows"]]]
        out["ok"] = True
    except (sqlite3.Warning, sqlite3.ProgrammingError) as e:   # 3.12+ raises ProgrammingError
        out["error"] = "more than one statement; only a single SELECT is allowed" if "one statement" in str(e) else str(e)
    except sqlite3.OperationalError as e:
        msg = str(e)
        if msg.startswith("no such function: "):            # builds without the function: same answer as the allow-list
            out["error"] = f"calls {msg[18:]}(), which isn't allowed"
        elif "interrupted" in msg:
            out["error"] = "stopped: the query did more work than the cost limit allows"
        elif "not authorized" in msg or "prohibited" in msg:
            out["error"] = "refused by policy"
        elif "readonly" in msg:
            out["error"] = "refused: the connection is read-only"
        else:
            out["error"] = msg
    except sqlite3.DatabaseError as e:
        out["error"] = "refused by policy" if "prohibited" in str(e) or "not authorized" in str(e) else str(e)
    finally:
        con.close()
    out["touched"], out["denied"] = sorted(touched), denied
    return out
