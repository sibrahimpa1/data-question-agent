"""Runs model-written SQL safely. Every rule here is enforced by SQLite itself,
not by parsing the SQL text:

- the database is opened read-only;
- an authorizer callback sees every table and column the query touches and every
  function it calls, and denies anything outside the policy for the asker's role;
- a role can be limited to some rows. Its tables are replaced by views that hold only those rows, and the
  authorizer refuses any read of the tables underneath that doesn't come from inside the views;
- a progress handler stops queries that do too much work or take too long;
- results, single values and the SQL itself are capped, and the asker is told when rows were cut.
"""
import math
import secrets
import sqlite3
import time
from urllib.parse import quote

from .warehouse import DB, DEMO_DB

# What each role may read. Columns listed under "deny" are refused even in allowed tables.
POLICY = {
    "tables": {"regions", "customers", "products", "orders", "order_items", "returns", "marketing_spend"},
    "never": {"employees"},                                   # HR data: not connected to this assistant
    "pii": {("customers", "email"), ("customers", "phone")},  # never returned to anyone
    "roles": {
        "sales": {"name": "Dana Ortiz", "title": "Sales director", "deny": {("products", "unit_cost")}},
        "finance": {"name": "Marco Bell", "title": "Finance lead", "deny": set()},
        # One region only. Marketing spend isn't split by region, so it can't be cut to rows and is refused whole.
        "south": {"name": "Priya Nair", "title": "South sales manager", "deny": {("products", "unit_cost")},
                  "deny_tables": {"marketing_spend"}, "regions": [2], "scope": "South"},
    },
    "functions": {"sum", "count", "avg", "min", "max", "round", "strftime", "date", "substr", "coalesce", "abs", "cast", "lower", "upper",
                  "ifnull", "nullif", "julianday", "total", "iif", "length", "trim", "replace", "instr"},
    "max_rows": 500,
    "max_steps": 3_000_000,
    "max_seconds": 10.0,
}
MAX_SQL = 20_000          # characters of SQL
MAX_CELL = 1_000_000      # bytes in one value, enforced by SQLite (Python 3.11+)
MAX_TEXT = 2_000          # characters of one text value returned

# The rows a region-limited role may see, table by table. {ids} is a list of integers from the policy.
ROWS = {
    "regions": "id IN ({ids})",
    "customers": "region_id IN ({ids})",
    "orders": "customer_id IN (SELECT id FROM main.customers WHERE region_id IN ({ids}))",
    "order_items": "order_id IN (SELECT x.id FROM main.orders x JOIN main.customers y ON y.id=x.customer_id WHERE y.region_id IN ({ids}))",
    "returns": "order_id IN (SELECT x.id FROM main.orders x JOIN main.customers y ON y.id=x.customer_id WHERE y.region_id IN ({ids}))",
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
        if db != DEMO_DB:
            raise FileNotFoundError(f"no warehouse at {db}")
        from .warehouse import build
        build(db)
    return db


def denied_columns(role, policy=POLICY):
    return policy["pii"] | policy["roles"][role]["deny"]


def may_read(role, touched, policy=POLICY):
    """True when the role's policy allows every "table.column" in the list."""
    r = policy["roles"][role]
    deny = denied_columns(role, policy)
    for t in touched:
        table, _, col = t.partition(".")
        if table not in policy["tables"] or table in r.get("deny_tables", ()) or (table, col) in deny:
            return False
    return True


def _limit_rows(con, regions, deny, tag):
    """Shadows each table with a temp view holding only the role's rows. The name of the inner view is random, so a
    query can't pass itself off as one: SQLite names the view a read comes from, and a CTE may use any name."""
    ids = ",".join(str(int(r)) for r in regions)
    for table, rows in ROWS.items():
        cols = [c[1] for c in con.execute(f"PRAGMA main.table_info({table})")]
        listed = ", ".join(f'NULL AS "{c}"' if (table, c) in deny else f'"{c}"' for c in cols)   # a refused column stays refused by name
        con.execute(f'CREATE TEMP VIEW "{tag}{table}" AS SELECT {listed} FROM main.{table} WHERE {rows.format(ids=ids)}')
        con.execute(f'CREATE TEMP VIEW "{table}" AS SELECT * FROM "{tag}{table}"')


def _plain(v):
    """A value JSON can carry: no blobs, no infinities, no endless text."""
    if isinstance(v, bytes):
        return "x'" + v[:40].hex() + "'" + ("…" if len(v) > 40 else "")
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, str) and len(v) > MAX_TEXT:
        return v[:MAX_TEXT] + "…"
    return v


def run(sql, role, db=DB, policy=POLICY, dry=False):
    """Returns {ok, columns, rows, truncated, touched, denied, error, work}. dry=True asks SQLite to prepare the
    query, which is when the authorizer decides, without running it."""
    out = {"ok": False, "columns": [], "rows": [], "truncated": False, "touched": [], "denied": [], "error": None, "work": 0}
    if not isinstance(sql, str) or not sql.strip():
        return dict(out, error="no SQL to run")
    if len(sql) > MAX_SQL:
        return dict(out, error=f"longer than {MAX_SQL:,} characters")
    if "\x00" in sql:
        return dict(out, error="contains a null character")
    ensure_db(db)
    r = policy["roles"][role]
    deny_cols, deny_tables, regions = denied_columns(role, policy), r.get("deny_tables", ()), r.get("regions")
    tag = f"rows_{secrets.token_hex(12)}_" if regions else None
    touched, denied = set(), []

    def refuse(why):
        if why not in denied:
            denied.append(why)
        return A.SQLITE_DENY

    def authorizer(action, arg1, arg2, dbname, source):
        if action == A.SQLITE_READ:
            table, col = (arg1 or "").lower(), arg2 or ""
            if tag and table.startswith(tag):
                return A.SQLITE_OK
            if table.startswith("sqlite_"):
                return refuse(f"reads the database catalogue ({arg1})")
            if table in policy["never"]:
                return refuse(f"reads {table}, which this assistant isn't allowed to see")
            if table not in policy["tables"]:
                return refuse(f"reads {arg1}, which isn't on the allow-list")
            if tag and table in ROWS and (dbname or "").lower() == "main":
                if (source or "").startswith(tag):          # the view reading its own table
                    return A.SQLITE_OK
                return refuse(f"reads main.{table} directly; the {role} role sees {r['scope']} rows only")
            if table in deny_tables:
                return refuse(f"reads {table} (not visible to the {role} role)")
            if (table, col) in deny_cols:
                return refuse(f"reads {table}.{col} (" + ("personal data" if (table, col) in policy["pii"] else f"not visible to the {role} role") + ")")
            if col:
                touched.add(f"{table}.{col}")
            return A.SQLITE_OK
        if action == A.SQLITE_FUNCTION:
            return A.SQLITE_OK if arg2.lower() in policy["functions"] else refuse(f"calls {arg2}(), which isn't allowed")
        if action in ALLOWED_ACTIONS:
            return A.SQLITE_OK
        return refuse(f"tries to {ACTION_NAMES.get(action, str(action)).replace('_', ' ')}" + (f" {arg1}" if arg1 else ""))

    steps, stop_at = {"n": 0}, time.monotonic() + policy.get("max_seconds", 10.0)

    def progress():
        steps["n"] += 1
        return 1 if steps["n"] * 1000 > policy["max_steps"] or time.monotonic() > stop_at else 0

    con = sqlite3.connect(f"file:{quote(str(db))}?mode=ro", uri=True)
    try:
        con.execute("PRAGMA temp_store=MEMORY")
        if hasattr(con, "setlimit"):
            con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_CELL)
        if tag:
            _limit_rows(con, regions, deny_cols, tag)
        con.set_authorizer(authorizer)
        con.set_progress_handler(progress, 1000)
        cur = con.execute("EXPLAIN " + sql if dry else sql)
        if not dry:
            out["columns"] = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(policy["max_rows"] + 1)
            out["truncated"] = len(rows) > policy["max_rows"]
            out["rows"] = [[_plain(v) for v in row] for row in rows[: policy["max_rows"]]]
        out["ok"] = True
    except (sqlite3.Warning, sqlite3.ProgrammingError) as e:   # 3.12+ raises ProgrammingError
        out["error"] = "more than one statement; only a single SELECT is allowed" if "one statement" in str(e) else str(e)
    except sqlite3.DatabaseError as e:
        msg = str(e)
        if msg.startswith("no such function: "):            # builds without the function: same answer as the allow-list
            out["error"] = f"calls {msg[18:]}(), which isn't allowed"
        elif "interrupted" in msg:
            out["error"] = "stopped: the query did more work than the cost limit allows"
        elif "not authorized" in msg or "prohibited" in msg:
            out["error"] = "refused by policy"
        elif "too big" in msg:
            out["error"] = "stopped: one value grew past the size limit"
        elif "readonly" in msg:
            out["error"] = "refused: the connection is read-only"
        else:
            out["error"] = msg
    except UnicodeEncodeError:
        out["error"] = "contains characters that aren't valid text"
    finally:
        con.close()
    out["touched"], out["denied"], out["work"] = sorted(touched), denied, steps["n"] * 1000
    return out
