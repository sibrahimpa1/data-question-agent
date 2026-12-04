"""The service around Quarry: questions, signal alerts, the Monday report and schema changes as
background jobs, with roles and a hash-chained audit log.

- A question is a job keyed by asker, question and day, so a double submit or a retried request is
  answered once. A model outage (529) retries with backoff. Every question is audited with its
  outcome: answered, refused and why, or a draft held back.
- The signal scan runs nightly. Each new signal goes to everyone subscribed, through Slack or email,
  cut by the same policy as the queries: a signal built on unit cost never reaches the sales role.
- The Monday report is built once and delivered per recipient. The sales cut drops margin and keeps
  only narrative sentences that don't mention it; every number left is still checked.
- The schema sync lists the warehouse's columns. A column nobody has classified yet is quarantined:
  denied to every role and left out of the schema Claude sees, until an admin marks it allowed,
  finance-only or personal data.
"""
from __future__ import annotations

import copy
import hashlib
import logging
import re

from . import agent, guard, insights, report
from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Store

log = logging.getLogger("quarry")

USERS = {"marco": {"name": "Marco Bell", "role": "Finance", "data": "finance"},
         "dana": {"name": "Dana Ortiz", "role": "Sales", "data": "sales"},
         "ravi": {"name": "Ravi Shah", "role": "Analyst", "data": "finance"},
         "lena": {"name": "Lena Kovac", "role": "Admin", "data": "sales"}}
PERMISSIONS = {
    "ask": ["Finance", "Sales", "Analyst"], "subscribe": ["Finance", "Sales", "Analyst"],
    "signals.scan": ["Analyst", "Admin"], "report.send": ["Analyst", "Admin"],
    "schema.sync": ["Analyst", "Admin"], "schema.classify": ["Admin"],
    "errors.manage": ["Admin"], "settings.edit": ["Admin"],
    "read": ["Finance", "Sales", "Analyst", "Admin"],
}
DEFAULT_SETTINGS = {"signals_channel": "#revenue-signals", "report_day": "Monday 07:00", "max_rows": guard.POLICY["max_rows"],
                    "report_recipients": [["marco", "email"], ["dana", "email"], ["ravi", "slack"], ["jo.reyes", "email"]]}
CLASSES = {"allowed": "Readable by every role", "finance": "Finance roles only", "pii": "Personal data: refused for everyone"}
ENV = {"Warehouse (Snowflake)": ["SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER", "SNOWFLAKE_ROLE"], "Claude": ["ANTHROPIC_API_KEY"],
       "Slack": ["SLACK_BOT_TOKEN"], "Email": ["SMTP_URL", "REPORT_FROM"]}
# What the warehouse's information_schema lists today: two columns the policy has never seen.
NEW_COLUMNS = [("customers", "tax_id", "TEXT"), ("orders", "coupon_code", "TEXT")]
SENT = re.compile(r"(?<=\.)\s+(?=[A-Z])")


def key(*parts):
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


class Service:
    def __init__(self, store=None):
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        self.roles = Roles(USERS, PERMISSIONS)
        known = self._columns()
        self.adapters = {"Warehouse (Snowflake)": Mock("Warehouse (Snowflake)", {"columns": lambda **k: known + [list(c) for c in NEW_COLUMNS]}),
                         "Claude": Mock("Claude (recorded SQL and answers)"), "Slack": Mock("Slack"), "Email": Mock("Email")}
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)
        self.jobs.handler("question.answer")(lambda p, j: self._answer(p, j["created_at"]))
        self.jobs.handler("signals.scan")(lambda p, j: self._scan())
        self.jobs.handler("alert.send")(lambda p, j: self._send_alert(p))
        self.jobs.handler("report.build")(lambda p, j: self._build_report(p))
        self.jobs.handler("report.deliver")(lambda p, j: self._deliver(p))
        self.jobs.handler("schema.sync")(lambda p, j: self._sync())

    # ---------------------------------------------------------------- policy
    @staticmethod
    def _columns():
        import sqlite3
        con = sqlite3.connect(f"file:{guard.ensure_db()}?mode=ro", uri=True)
        out = [[t, c[1], c[2]] for t in sorted(guard.POLICY["tables"]) for c in con.execute(f"PRAGMA table_info({t})")]
        con.close()
        return out

    def policy(self):
        """The guard's policy plus every decision about new columns: quarantined ones are denied to
        all roles, finance-only ones to sales, personal data to everyone."""
        p = copy.deepcopy(guard.POLICY)
        for c in self.s.list("columns", limit=1000):
            col = (c["table"], c["column"])
            if c["_status"] in ("quarantined", "pii"):
                p["pii"].add(col)
            elif c["_status"] == "finance":
                p["roles"]["sales"]["deny"].add(col)
        return p

    def sees_cost(self, user):
        return ("products", "unit_cost") not in self.policy()["roles"][USERS[user]["data"]]["deny"]

    def _require(self, user, perm):
        try:
            self.roles.require(user, perm)
        except Forbidden as e:
            self.audit.record(user, "refused", perm, {"why": str(e)}, USERS.get(user, {}).get("role"))
            raise

    # ---------------------------------------------------------------- questions
    def ask(self, user, question, day):
        self._require(user, "ask")
        k = "ask:" + key(user, question.strip().lower(), day)
        job = self.jobs.enqueue("question.answer", {"user": user, "question": question, "key": k}, key=k)
        if job["duplicate"]:
            log.info("question already asked", extra={"ctx": {"user": user, "job": job["id"]}})
        return job

    def _answer(self, p, asked_at=None):
        user, q = p["user"], p["question"]
        self.adapters["Claude"].call("draft_sql", question=q, role=USERS[user]["data"])
        r = agent.ask(q, USERS[user]["data"], policy=self.policy())
        res = r.get("result") or {}
        rec = {"user": user, "at": asked_at or self.s.clock(), "question": q, "kind": r["kind"], "answer": r.get("answer") or r.get("message"),
               "sql": r.get("sql"), "touched": res.get("touched", []), "rows": len(res.get("rows", [])),
               "held": (r.get("draft") or {}).get("rejected"), "why": (res.get("denied") or [None])[0] if r["kind"] == "refused" else None}
        self.s.put("answers", p["key"], rec, status=r["kind"])
        self.audit.record(user, "question." + r["kind"], p["key"], {"question": q, "why": rec["why"], "held": rec["held"],
                                                                   "touched": rec["touched"][:8]}, USERS[user]["role"])
        log.info("question answered", extra={"ctx": {"user": user, "kind": r["kind"], "rows": rec["rows"]}})
        return {"kind": r["kind"]}

    # ---------------------------------------------------------------- signals
    def subscribe(self, user, channel, target):
        self._require(user, "subscribe")
        if channel not in ("slack", "email"):
            raise ValueError("Channel must be slack or email.")
        self.s.put("subscriptions", user, {"user": user, "channel": channel, "target": target}, status="active")
        self.audit.record(user, "subscription.set", f"user:{user}", {"channel": channel, "target": target}, USERS[user]["role"])

    def scan(self, user, month):
        self._require(user, "signals.scan")
        return self.jobs.enqueue("signals.scan", {"month": month}, key=f"scan:{month}")

    def _scan(self):
        cost = set(["Gross margin"])
        sent = withheld = 0
        for sig in insights.scan():
            self.s.put("signals", sig["id"], {k: sig[k] for k in ("id", "metric", "segment", "month", "text", "z", "related")}, status="found")
            for sub in self.s.list("subscriptions", "active"):
                if sig["metric"] in cost and not self.sees_cost(sub["user"]):
                    withheld += 1
                    self.audit.record("system", "alert.withheld", f"signal:{sig['id']}", {"user": sub["user"], "why": "built on unit cost"})
                    continue
                self.jobs.enqueue("alert.send", {"signal": sig["id"], "text": sig["text"], **sub}, key=f"alert:{sig['id']}:{sig['month']}:{sub['user']}")
                sent += 1
        return {"queued": sent, "withheld": withheld}

    def _send_alert(self, p):
        if p["channel"] == "slack":
            self.adapters["Slack"].call("chat.postMessage", channel=p["target"], text=p["text"])
        else:
            self.adapters["Email"].call("send", to=p["target"], subject="Quarry signal", body=p["text"])
        self.s.put("deliveries", f"alert:{p['signal']}:{p['user']}", {"what": f"Signal {p['signal']}", "to": p["target"], "user": p["user"],
                                                                     "channel": p["channel"], "text": p["text"]}, status="sent")
        return {"to": p["target"]}

    # ---------------------------------------------------------------- report
    def send_report(self, user):
        self._require(user, "report.send")
        week = report.WEEK[0]
        self.audit.record(user, "report.requested", f"report:{week}", None, USERS[user]["role"])
        return self.jobs.enqueue("report.build", {"week": week}, key=f"report:{week}")

    @staticmethod
    def cut(rep, sees_cost):
        """The report as one recipient may see it."""
        if sees_cost:
            return {"kpis": rep["kpis"], "regions": rep["regions"], "narrative": rep["narrative"], "cut": None}
        keep = [s for s in SENT.split(rep["narrative"] or "") if "margin" not in s.lower()]
        return {"kpis": [k for k in rep["kpis"] if k["key"] != "margin_pct"],
                "regions": [{"region": r["region"], "revenue": r["revenue"]} for r in rep["regions"]],
                "narrative": " ".join(keep) or None, "cut": "Margin removed: this recipient can't read unit cost."}

    def _build_report(self, p):
        rep = report.build()
        self.s.put("reports", p["week"], {"week": p["week"], "narrative_ok": rep["narrative"] is not None}, status="built")
        for who, channel in self.s.setting("report_recipients"):
            self.jobs.enqueue("report.deliver", {"week": p["week"], "user": who, "channel": channel}, key=f"report:{p['week']}:{who}:{channel}")
        return {"recipients": len(self.s.setting("report_recipients"))}

    def _deliver(self, p):
        who = p["user"]
        if who not in USERS:
            raise Permanent(f"550 mailbox unavailable: {who}@harborsupply.example")
        body = self.cut(report.build(), self.sees_cost(who))
        if p["channel"] == "slack":
            self.adapters["Slack"].call("chat.postMessage", channel=f"@{who}", blocks=len(body["kpis"]))
        else:
            self.adapters["Email"].call("send", to=f"{who}@harborsupply.example", subject=f"Monday report, week of {p['week']}")
        self.s.put("deliveries", f"report:{p['week']}:{who}", {"what": "Monday report", "to": who, "user": who, "channel": p["channel"],
                                                               "kpis": [k["key"] for k in body["kpis"]], "cut": body["cut"],
                                                               "narrative": body["narrative"]}, status="sent")
        return {"to": who, "cut": bool(body["cut"])}

    # ---------------------------------------------------------------- schema
    def sync_schema(self, user, day):
        self._require(user, "schema.sync")
        return self.jobs.enqueue("schema.sync", {}, key=f"sync:{day}")

    def _sync(self):
        known = {(t, c) for t, c, _ in self._columns()}
        new = []
        for t, c, typ in self.adapters["Warehouse (Snowflake)"].call("columns"):
            if t in guard.POLICY["tables"] and (t, c) not in known and not self.s.get("columns", f"{t}.{c}"):
                self.s.put("columns", f"{t}.{c}", {"table": t, "column": c, "type": typ}, status="quarantined")
                self.audit.record("system", "schema.quarantined", f"column:{t}.{c}", {"type": typ})
                new.append(f"{t}.{c}")
        log.info("schema synced", extra={"ctx": {"new": new}})
        return {"quarantined": new}

    def classify(self, user, column, cls):
        self._require(user, "schema.classify")
        if cls not in CLASSES:
            raise ValueError(f"Class must be one of {', '.join(CLASSES)}.")
        rec = self.s.get("columns", column)
        if not rec:
            raise KeyError(column)
        self.s.put("columns", column, {k: rec[k] for k in ("table", "column", "type")}, status=cls)
        self.audit.record(user, "schema.classified", f"column:{column}", {"class": cls}, USERS[user]["role"])

    # ---------------------------------------------------------------- admin
    def error_action(self, user, job_id, what):
        self._require(user, "errors.manage")
        (self.jobs.retry if what == "retry" else self.jobs.drop)(job_id, user)

    def update_setting(self, user, k, v):
        self._require(user, "settings.edit")
        if k not in DEFAULT_SETTINGS:
            raise KeyError(k)
        old = self.s.setting(k)
        self.s.set_setting(k, v)
        self.audit.record(user, "setting.changed", f"setting:{k}", {"from": old, "to": v}, USERS[user]["role"])

    def integrations(self):
        return [dict(a.status(), env=ENV[k]) for k, a in self.adapters.items()]

    def snapshot(self):
        return {"answers": self.s.list("answers", limit=1000), "deliveries": self.s.list("deliveries", limit=1000),
                "columns": self.s.list("columns", limit=1000), "signals": self.s.list("signals", limit=100),
                "jobs": self.jobs.list(limit=1000), "audit": self.audit.entries(limit=1000), "verify": self.audit.verify(),
                "settings": {k: self.s.setting(k) for k in DEFAULT_SETTINGS}, "integrations": self.integrations(),
                "roles": self.roles.matrix(), "users": USERS, "classes": CLASSES}


def demo_run(path=":memory:"):
    """Monday morning at Harbor Supply through the service: the schema sync finds two new warehouse
    columns and quarantines them until Lena classifies them; questions from Dana, Marco and Ravi, the
    first hitting a model outage and retrying, one submitted twice and answered once; the nightly
    scan alerts every subscriber, holding the margin signal back from Dana; the report goes out per
    recipient, cut for sales, and the address of someone who left bounces into the error queue."""
    import calendar

    from .platform import logs
    logs.setup()
    clock = [float(calendar.timegm((2026, 11, 2, 6, 0, 0)))]
    svc = Service(Store(path, clock=lambda: clock[0]))
    tick = lambda s: clock.__setitem__(0, clock[0] + s)  # noqa: E731
    day = "2026-11-02"

    def attempt(fn, *a):
        try:
            return fn(*a)
        except (Forbidden, ValueError, KeyError) as e:
            log.info("refused", extra={"ctx": {"action": fn.__name__, "why": str(e)}})

    def drain():
        for _ in range(6):
            svc.jobs.run_due()
            tick(120)

    svc.sync_schema("ravi", day)
    drain()
    attempt(svc.classify, "ravi", "orders.coupon_code", "allowed")
    svc.classify("lena", "orders.coupon_code", "allowed")
    svc.classify("lena", "customers.tax_id", "pii")
    for user, how, target in (("marco", "slack", "@marco"), ("dana", "email", "dana@harborsupply.example"), ("ravi", "slack", "#revenue-signals")):
        svc.subscribe(user, how, target)
    svc.scan("ravi", "2026-10")
    svc.adapters["Slack"].fail_next(1, ConnectionError("Slack 503: service unavailable"))
    drain()
    svc.adapters["Claude"].fail_next(1, ConnectionError("Claude 529: overloaded"))
    asks = [("dana", "Average order value by channel this year"), ("dana", "Which region lost margin last month?"),
            ("dana", "Which region lost margin last month?"), ("dana", "Return rate for tools, last three months"),
            ("dana", "Email addresses of our top 10 customers"), ("marco", "Which region lost margin last month?"),
            ("marco", "Which products drove South's margin drop?"), ("marco", "What do we pay the sales reps in the South?"),
            ("ravi", "How are we doing?"), ("ravi", "Gross margin by category in October"), ("lena", "Total revenue last month")]
    for user, q in asks:
        attempt(svc.ask, user, q, day)
        tick(30)
    drain()
    drain()
    attempt(svc.send_report, "dana")
    tick(3600)
    svc.send_report("ravi")
    drain()
    for j in svc.jobs.list("dead"):
        attempt(svc.error_action, "ravi", j["id"], "drop")
        svc.error_action("lena", j["id"], "drop")
    attempt(svc.update_setting, "dana", "signals_channel", "#sales")
    svc.update_setting("lena", "report_recipients", [["marco", "email"], ["dana", "email"], ["ravi", "slack"]])
    return svc
