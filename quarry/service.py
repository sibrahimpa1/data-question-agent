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
- Corrections teach: an analyst verifies or corrects an answer; the corrected SQL runs through the guard and
  answers that question for everyone from then on. A condition corrections keep adding to the same metric is
  proposed as a definition, with a what-if, and applied by the analyst lead (quarry/learn.py).
- Pins: anyone may pin an answer. Each warehouse load (a signed webhook from dbt, Fivetran or the ERP,
  handled once per load id) re-runs every pin as its owner; a move past the threshold is explained row by
  row and the owner is told once per load, and a pin its owner may no longer read is paused (quarry/pins.py).
- The metric layer: questions read into governed metrics, analyses saved and shared as specs, certifications that
  lapse when what they rested on changes, and definitions changed by one person and approved by another
  (quarry/semantic.py, reader.py, explain.py, live.py).
- API keys, rate limits, settings with ranges, paged question log, CSV exports, signed outgoing webhooks.
"""
from __future__ import annotations

import calendar
import copy
import csv
import hashlib
import http.client
import io
import json
import logging
import os
import re
import sqlite3
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

from . import agent, guard, insights, learn, live, pins, report, warehouse, web
from . import semantic as S
from .platform import net
from .platform.access import ApiKeys, RateLimit, WebhookLog, same, sign
from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Store

log = logging.getLogger("quarry")

USERS = {"marco": {"name": "Marco Bell", "role": "Finance", "data": "finance"},
         "dana": {"name": "Dana Ortiz", "role": "Sales", "data": "sales"},
         "priya": {"name": "Priya Nair", "role": "Sales", "data": "south"},
         "ravi": {"name": "Ravi Shah", "role": "Analyst", "data": "finance"},
         "lena": {"name": "Lena Kovac", "role": "Admin", "data": "sales"}}
PERMISSIONS = {
    "ask": ["Finance", "Sales", "Analyst"], "subscribe": ["Finance", "Sales", "Analyst"],
    "signals.scan": ["Analyst", "Admin"], "report.send": ["Analyst", "Admin"],
    "schema.sync": ["Analyst", "Admin"], "schema.classify": ["Admin"],
    "errors.manage": ["Admin"], "settings.edit": ["Admin"],
    "read": ["Finance", "Sales", "Analyst", "Admin"],
    "pin": ["Finance", "Sales", "Analyst"], "answers.review": ["Analyst"], "definitions.apply": ["Analyst"],
    "keys.manage": ["Admin"], "webhooks.manage": ["Admin"], "export": ["Finance", "Analyst", "Admin"],
    "ops.read": ["Analyst", "Admin"],
    "certify": ["Finance", "Analyst"], "metrics.propose": ["Finance", "Analyst"], "metrics.approve": ["Finance", "Analyst"],
    "access.proof": ["Finance", "Analyst"],
}
DEMO_SECRET = "demo-load-secret-0001"      # only good for the demo: a real service refuses loads signed with it
DEFAULT_SETTINGS = {"signals_channel": "#revenue-signals", "report_day": "Monday 07:00", "max_rows": guard.POLICY["max_rows"],
                    "report_recipients": [["marco", "email"], ["dana", "email"], ["ravi", "slack"], ["jo.reyes", "email"]],
                    "pin_change_pct": 2.0, "daily_work": 300_000_000, "rate_per_minute": 60, "webhook_tolerance_seconds": 300, "load_secret": os.environ.get("QUARRY_LOAD_SECRET") or DEMO_SECRET}
RANGES = {"max_rows": (10, 5000), "pin_change_pct": (0.1, 50.0), "rate_per_minute": (5, 6000), "webhook_tolerance_seconds": (30, 3600),
          "daily_work": (3_000_000, 10_000_000_000)}
SECRETS = {"load_secret"}
WEBHOOK_EVENTS = ("pin.changed", "pin.paused", "column.quarantined", "definition.applied", "metric.changed", "certification.expired")
CLASSES = {"allowed": "Readable by every role", "finance": "Finance roles only", "pii": "Personal data: refused for everyone"}
ENV = {"Warehouse (Snowflake)": ["SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER", "SNOWFLAKE_ROLE"], "Claude": ["ANTHROPIC_API_KEY"],
       "Slack": ["SLACK_BOT_TOKEN"], "Email": ["SMTP_URL", "REPORT_FROM"], "Outgoing webhooks": []}
# What the warehouse's information_schema lists today: two columns the policy has never seen.
NEW_COLUMNS = [("customers", "tax_id", "TEXT"), ("orders", "coupon_code", "TEXT")]
SENT = re.compile(r"(?<=\.)\s+(?=[A-Z])")
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MAX_QUESTION = 500


class OverBudget(ValueError):
    """The caller has used up today's share of the warehouse."""


def csv_cell(v):
    """Spreadsheets run a cell that starts with = + - @ as a formula. Text from people and tables is marked as text."""
    return "'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" and v[:1] else v


def qkey(question):
    return " ".join(question.strip().lower().split())


def key(*parts):
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


class Outbound(Mock):
    """Outgoing webhooks to the team's own URLs. Mock: records each delivery; a URL can be told to fail."""

    def __init__(self, name, send=None):
        super().__init__(name)
        self.failing, self.log, self.send = {}, [], send

    def status(self):
        return dict(super().status(), mode="live" if self.send else "mock")

    def call(self, op, **kw):
        url, h = kw.get("url", ""), kw.get("headers", {})
        entry = {"url": url, "event": h.get("X-Quarry-Event"), "at": h.get("X-Quarry-Timestamp"), "ok": True}
        self.log.append(entry)
        if self.failing.get(url):
            self.failing[url] -= 1
            super().call(op, **kw)
            entry.update(ok=False, error=f"{url} answered 503")
            raise ConnectionError(f"{url} answered 503")
        out = super().call(op, **kw)
        if self.send:
            try:
                return self.send(url, kw["body"].encode(), h)
            except net.Blocked as e:
                entry.update(ok=False, error=str(e))
                raise Permanent(str(e))
            except (OSError, http.client.HTTPException) as e:
                entry.update(ok=False, error=str(e))
                raise ConnectionError(str(e))
        return out


class WarehouseMock(Mock):
    """The warehouse. `columns` is information_schema; `load` applies an upstream load to a copy of the
    synthetic warehouse and returns its path (a real warehouse just reports the load as done)."""

    def __init__(self, name, known, workdir):
        super().__init__(name, {"columns": lambda **k: known + [list(c) for c in NEW_COLUMNS]})
        self.workdir = workdir

    def call(self, op, **kw):
        if op == "load":
            super().call(op, **kw)
            return str(warehouse.apply_load(kw["src"], os.path.join(self.workdir, f"warehouse-{kw['load']}.db"), kw["load"]))
        return super().call(op, **kw)


class Service:
    def __init__(self, store=None, token=None, allow_user_header=True, demo=True):
        self.demo = demo
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        self.roles = Roles(USERS, PERMISSIONS)
        known = self._columns()
        workdir = os.path.dirname(os.path.abspath(self.s.path)) if self.s.path != ":memory:" else tempfile.mkdtemp(prefix="quarry-")
        self.adapters = {"Warehouse (Snowflake)": WarehouseMock("Warehouse (Snowflake)", known, workdir),
                         "Claude": Mock("Language model (sample SQL and answers)"), "Slack": Mock("Slack"), "Email": Mock("Email"),
                         "Outgoing webhooks": Outbound("Outgoing webhooks", None if demo else net.post)}
        if len(DEFAULT_SETTINGS["load_secret"]) < 16:
            raise ValueError("QUARRY_LOAD_SECRET needs at least 16 characters")
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) in (None, DEMO_SECRET):      # a secret set in the environment later replaces the demo one
                self.s.set_setting(k, v)
        self.keys = ApiKeys(self.s, self.roles, token=token)
        self.hooks = WebhookLog(self.s)
        self.limits = RateLimit(self.s.clock, per_minute=self.s.setting("rate_per_minute"))
        self.allow_user_header = allow_user_header
        self.jobs.handler("load.apply")(lambda p, j: self._apply_load(p))
        self.jobs.handler("pins.refresh")(lambda p, j: self._refresh_all(p))
        self.jobs.handler("pin.refresh")(lambda p, j: self._refresh(p))
        self.jobs.handler("pin.notify")(lambda p, j: self._notify(p))
        self.jobs.handler("certificates.check")(lambda p, j: self._check_certificates(p))
        self.jobs.handler("webhook.deliver")(lambda p, j: self._deliver_webhook(p))
        self.jobs.handler("question.answer")(lambda p, j: self._answer(p, j["created_at"]))
        self.jobs.handler("signals.scan")(lambda p, j: self._scan())
        self.jobs.handler("alert.send")(lambda p, j: self._send_alert(p))
        self.jobs.handler("report.build")(lambda p, j: self._build_report(p))
        self.jobs.handler("report.deliver")(lambda p, j: self._deliver(p))
        self.jobs.handler("schema.sync")(lambda p, j: self._sync())

    # ---------------------------------------------------------------- policy
    @staticmethod
    def _columns():
        con = sqlite3.connect(f"file:{quote(str(guard.ensure_db()))}?mode=ro", uri=True)
        out = [[t, c[1], c[2]] for t in sorted(guard.POLICY["tables"]) for c in con.execute(f"PRAGMA table_info({t})")]
        con.close()
        return out

    def policy(self):
        """The guard's policy plus every decision about new columns: quarantined ones are denied to
        all roles, finance-only ones to sales, personal data to everyone."""
        p = copy.deepcopy(guard.POLICY)
        p["max_rows"] = int(self.s.setting("max_rows"))
        for c in self.s.list("columns", limit=1000):
            col = (c["table"], c["column"])
            if c["_status"] in ("quarantined", "pii"):
                p["pii"].add(col)
            elif c["_status"] == "finance":
                for name, r in p["roles"].items():
                    if name != "finance":
                        r["deny"].add(col)
        return p

    def sees_cost(self, user):
        return ("products", "unit_cost") not in self.policy()["roles"][USERS[user]["data"]]["deny"]

    @staticmethod
    def scope(user):
        """The one region this person is limited to, or None for everyone else."""
        return guard.POLICY["roles"][USERS[user]["data"]].get("scope")

    # ---------------------------------------------------------------- the daily share of the warehouse
    def _today(self):
        return time.strftime("%Y-%m-%d", time.gmtime(self.s.clock()))

    def work_left(self, user):
        r = self.s.x("SELECT work FROM usage WHERE user_id=? AND day=?", (user, self._today())).fetchone()
        return int(self.s.setting("daily_work")) - (r["work"] if r else 0)

    def run_as(self, user, sql, dry=False):
        """Runs SQL as this person, through the guard, and takes the work it did off their daily share."""
        if not dry and self.work_left(user) <= 0:
            raise OverBudget("today's query budget is used up; it starts again at midnight UTC")
        res = guard.run(sql, USERS[user]["data"], db=self.warehouse(), policy=self.policy(), dry=dry)
        self.charge(user, res["work"])
        return res

    def charge(self, user, work):
        if work:
            self.s.x("INSERT INTO usage VALUES (?,?,?) ON CONFLICT(user_id, day) DO UPDATE SET work=work+excluded.work", (user, self._today(), work))

    def visible(self, who, rec):
        """A logged answer as `who` may see it. The question and its outcome are shared; the numbers and the SQL only
        go to people whose own role could have run the query. Admins manage the service and don't read data."""
        mine, theirs = USERS[who], guard.POLICY["roles"].get(rec.get("role"), {}).get("scope")
        if rec["user"] == who:
            ok = guard.may_read(mine["data"], rec.get("touched", []), self.policy())
        else:
            ok = mine["role"] != "Admin" and self.scope(who) in (None, theirs) and guard.may_read(mine["data"], rec.get("touched", []), self.policy())
        if ok:
            return rec
        return dict({k: v for k, v in rec.items() if k not in ("answer", "sql", "result", "columns", "held", "why", "check")}, hidden=True)

    def _require(self, user, perm):
        try:
            self.roles.require(user, perm)
        except Forbidden as e:
            self.audit.record(user, "refused", perm, {"why": str(e)}, USERS.get(user, {}).get("role"))
            raise

    # ---------------------------------------------------------------- questions
    def ask(self, user, question, day):
        self._require(user, "ask")
        if not isinstance(question, str) or not question.strip():
            raise ValueError("ask a question")
        if len(question) > MAX_QUESTION:
            raise ValueError(f"questions can be up to {MAX_QUESTION} characters")
        if self.work_left(user) <= 0:
            raise OverBudget("today's query budget is used up; it starts again at midnight UTC")
        k = "ask:" + key(user, qkey(question), day, self._basis(question))
        job = self.jobs.enqueue("question.answer", {"user": user, "question": question, "key": k}, key=k)
        if job["duplicate"] and self.jobs.reopen(job["id"]):
            job["status"] = "queued"
        elif job["duplicate"]:
            log.info("question already asked", extra={"ctx": {"user": user, "job": job["id"]}})
        return job

    def _basis(self, question):
        """What today's answer rests on: the last load, a correction, the definitions and the column classes. When one of
        them changes, the same question is a new one."""
        ver = self.s.get("verified", qkey(question))
        return key((self._last_load() or {}).get("load"), ver and ver["sql"], *[(m, r["v"]) for m, r in sorted(self.layer().items())], *[d["id"] for d in self.s.list("definitions", "applied")],
                   *[(c["table"], c["column"], c["_status"]) for c in self.s.list("columns", limit=1000)])

    def _answer(self, p, asked_at=None):
        user, q = p["user"], p["question"]
        role = USERS[user]["data"]
        self.adapters["Claude"].call("draft_sql", question=q, role=role)
        ver = self.s.get("verified", qkey(q))
        r = agent.ask(q, role, policy=self.policy(), db=self.warehouse(), sql=ver["sql"] if ver else None, rewrite=self._definitions_rewrite)
        res = r.get("result") or {}
        self.charge(user, res.get("work", 0))
        rec = {"key": p["key"], "user": user, "at": asked_at or self.s.clock(), "question": q, "kind": r["kind"], "answer": r.get("answer") or r.get("message"),
               "sql": r.get("sql"), "touched": res.get("touched", []), "rows": len(res.get("rows", [])),
               "columns": res.get("columns", []), "result": res.get("rows", [])[:50], "role": role,
               "verified_by": ver["by"] if ver else None, "definition": r.get("definition"),
               "check": self._cross_check(user, q, r.get("sql")) if r["kind"] == "answer" else None,
               "held": (r.get("draft") or {}).get("rejected"), "why": (res.get("denied") or [None])[0] if r["kind"] == "refused" else None}
        self.s.put("answers", p["key"], rec, status=r["kind"])
        self.audit.record(user, "question." + r["kind"], p["key"], {"question": q, "why": rec["why"], "held": rec["held"],
                                                                   "verified": bool(ver), "definition": rec["definition"],
                                                                   "touched": rec["touched"][:8]}, USERS[user]["role"])
        log.info("question answered", extra={"ctx": {"user": user, "kind": r["kind"], "rows": rec["rows"]}})
        return {"kind": r["kind"]}

    def _cross_check(self, user, question, sql):
        """The drafted query next to the metric layer's own answer: a second opinion that isn't a second model."""
        ctx = self.ctx(user)
        out = live.cross_check(question, sql, ctx)
        self.charge(user, ctx.work)
        return out

    def _definitions_rewrite(self, sql):
        """Applied definitions, enforced on the query before it runs. Returns (sql, note or None)."""
        notes = []
        for d in self.s.list("definitions", "applied"):
            fixed = learn.enforce(sql, d)
            if not fixed and learn.breaks(sql, d):
                notes.append(f"{d['text']}, but this query is written in a way the definition can't be added to: check it before using the number")
            if fixed:
                sql = fixed
                notes.append(f"{d['text']} (definition applied by {USERS[d['applied_by']]['name']}); the query was changed to follow it")
        return sql, "; ".join(notes) or None

    def answers(self, who, q=None, kind=None, user=None, limit=25, offset=0):
        """The question log, newest first: search the question text, filter by outcome and asker."""
        self._require(who, "read")
        limit = max(1, min(int(limit), 200))
        ql = (q or "").strip().lower()
        where = lambda a: (not ql or ql in a["question"].lower()) and (not user or a["user"] == user)  # noqa: E731
        page = self.s.page("answers", status=kind, where=where, limit=limit, offset=max(0, int(offset)))
        return dict(page, items=[self.visible(who, a) for a in page["items"]])

    def answer(self, who, akey):
        self._require(who, "read")
        a = self.s.get("answers", akey)
        if not a:
            raise KeyError(akey)
        return self.visible(who, a)

    # ---------------------------------------------------------------- signals
    def subscribe(self, user, channel, target):
        self._require(user, "subscribe")
        if channel not in ("slack", "email"):
            raise ValueError("Channel must be slack or email.")
        target = target or (self.s.setting("signals_channel") if channel == "slack" else None)
        if not isinstance(target, str) or not 1 < len(target) <= 200 or any(c < " " for c in target):
            raise ValueError("Say where to send it.")
        if channel == "email" and not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", target):
            raise ValueError("That isn't one email address.")
        self.s.put("subscriptions", user, {"user": user, "channel": channel, "target": target}, status="active")
        self.audit.record(user, "subscription.set", f"user:{user}", {"channel": channel, "target": target}, USERS[user]["role"])

    def scan(self, user, month):
        self._require(user, "signals.scan")
        return self._queue_scan(month, self._today())

    def _queue_scan(self, month, day):
        """Once a day for the same warehouse. Alerts have keys of their own, so a signal that is still there isn't sent again."""
        return self.jobs.enqueue("signals.scan", {"month": month}, key=f"scan:{month}:{day}:{(self._last_load() or {}).get('load', '')}")

    def _scan(self):
        sent = withheld = 0
        for sig in insights.scan(self.warehouse()):
            self.s.put("signals", sig["id"], {k: sig[k] for k in ("id", "metric", "segment", "month", "text", "z", "related")}, status="found")
            for sub in self.s.list("subscriptions", "active"):
                why = "built on unit cost" if sig["metric"] in insights.COST and not self.sees_cost(sub["user"]) else \
                    f"covers more than {self.scope(sub['user'])}" if self.scope(sub["user"]) not in (None, sig["region"]) else None
                if why:
                    withheld += 1
                    self.audit.record("system", "alert.withheld", f"signal:{sig['id']}", {"user": sub["user"], "why": why})
                    continue
                about = key(sig["metric"], sig["segment"], sig["month"])         # not its number in the list, which is only a rank
                self.jobs.enqueue("alert.send", {"signal": sig["id"], "about": about, "text": sig["text"], **sub}, key=f"alert:{about}:{sub['user']}")
                sent += 1
        return {"queued": sent, "withheld": withheld}

    def _send_alert(self, p):
        if p["channel"] == "slack":
            self.adapters["Slack"].call("chat.postMessage", channel=p["target"], text=p["text"])
        else:
            self.adapters["Email"].call("send", to=p["target"], subject="Quarry signal", body=p["text"])
        self.s.put("deliveries", f"alert:{p.get('about', p['signal'])}:{p['user']}", {"what": f"Signal {p['signal']}", "to": p["target"], "user": p["user"],
                                                                     "channel": p["channel"], "text": p["text"]}, status="sent")
        return {"to": p["target"]}

    # ---------------------------------------------------------------- report
    def send_report(self, user):
        self._require(user, "report.send")
        week = report.WEEK[0]
        self.audit.record(user, "report.requested", f"report:{week}", None, USERS[user]["role"])
        return self.jobs.enqueue("report.build", {"week": week}, key=f"report:{week}")

    @staticmethod
    def cut(rep, sees_cost, scope=None):
        """The report as one recipient may see it."""
        if scope:       # company totals and the paragraph about them aren't theirs to read
            return {"kpis": [], "regions": [{"region": r["region"], "revenue": r["revenue"]} for r in rep["regions"] if r["region"] == scope],
                    "narrative": None, "cut": f"{scope} only: this recipient reads one region."}
        if sees_cost:
            return {"kpis": rep["kpis"], "regions": rep["regions"], "narrative": rep["narrative"], "cut": None}
        keep = [s for s in SENT.split(rep["narrative"] or "") if "margin" not in s.lower()]
        return {"kpis": [k for k in rep["kpis"] if k["key"] != "margin_pct"],
                "regions": [{"region": r["region"], "revenue": r["revenue"]} for r in rep["regions"]],
                "narrative": " ".join(keep) or None, "cut": "Margin removed: this recipient can't read unit cost."}

    def _build_report(self, p):
        rep = report.build(self.warehouse())
        self.s.put("reports", p["week"], {"week": p["week"], "narrative_ok": rep["narrative"] is not None}, status="built")
        for who, channel in self.s.setting("report_recipients"):
            self.jobs.enqueue("report.deliver", {"week": p["week"], "user": who, "channel": channel}, key=f"report:{p['week']}:{who}:{channel}")
        return {"recipients": len(self.s.setting("report_recipients"))}

    def _deliver(self, p):
        who = p["user"]
        if who not in USERS:
            raise Permanent(f"550 mailbox unavailable: {who}@harborsupply.example")
        body = self.cut(report.build(self.warehouse()), self.sees_cost(who), self.scope(who))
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
                self.emit("column.quarantined", {"column": f"{t}.{c}", "type": typ}, f"{t}.{c}")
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
        self._recheck(f"{column}:{cls}:{int(self.s.clock())}")
        self.audit.record(user, "schema.classified", f"column:{column}", {"class": cls}, USERS[user]["role"])

    # ---------------------------------------------------------------- warehouse loads
    def warehouse(self):
        """The warehouse as of the last load to be applied, which isn't always the last to arrive (the base file before any)."""
        last = self._last_load()
        return Path(last["path"]) if last else guard.ensure_db()

    def _last_load(self):
        done = [x for x in self.s.list("loads", "applied", limit=100000) if x.get("path")]
        return max(done, key=lambda x: (x.get("n", 0), x.get("applied", 0))) if done else None

    def load_webhook(self, headers, body: bytes):
        """Signed 'load finished' event from dbt, Fivetran or the ERP: HMAC over '<timestamp>.<body>', within the
        age window, once per load id. Starts the load job: schema sync and a refresh of every pin follow."""
        h = {k.lower(): v for k, v in headers.items()}
        try:
            age = abs(self.s.clock() - int(h.get("x-quarry-timestamp", "0")))
        except ValueError:
            age = float("inf")
        if age > int(self.s.setting("webhook_tolerance_seconds")):
            self.hooks.log("warehouse", None, "rejected", "timestamp outside the window")
            self.audit.record("warehouse", "webhook.rejected", "source:warehouse", {"why": "stale timestamp"}, "Service")
            raise PermissionError("stale timestamp")
        want = sign(self.s.setting("load_secret"), h.get("x-quarry-timestamp", ""), body)
        if not self.demo and self.s.setting("load_secret") == DEMO_SECRET:
            raise PermissionError("set QUARRY_LOAD_SECRET (or the load_secret setting) before sending loads")
        if not same(want, h.get("x-quarry-signature", "")):
            self.hooks.log("warehouse", None, "rejected", "bad signature")
            self.audit.record("warehouse", "webhook.rejected", "source:warehouse", {"why": "bad signature"}, "Service")
            raise PermissionError("bad signature")
        evt = json.loads(body)
        load, tables = (evt.get("load"), evt.get("tables") or []) if isinstance(evt, dict) else (None, [])
        if not isinstance(load, str) or load not in warehouse.LOADS:
            raise ValueError("unknown load")
        if not isinstance(tables, list) or not all(isinstance(t, str) for t in tables):
            raise ValueError("tables is a list of names")
        with self.s.tx():       # the id comes from the signed body. If anything below fails the load isn't marked as seen, so the retry works
            if not self.hooks.once("warehouse", load):
                self.audit.record("warehouse", "webhook.duplicate", f"load:{load}", {"handled": "once"}, "Service")
                return {"duplicate": True}
            self.s.put("loads", load, {"load": load, "what": warehouse.LOADS[load], "tables": tables[:50], "received": self.s.clock()}, status="received")
            self.audit.record("warehouse", "load.received", f"load:{load}", {"tables": tables[:50]}, "Service")
            return self.jobs.enqueue("load.apply", {"load": load}, key=f"load:{load}")

    def _apply_load(self, p):
        load, src = p["load"], self.warehouse()
        path = self.adapters["Warehouse (Snowflake)"].call("load", load=load, src=src)
        with self.s.tx():       # the load and what follows from it: all of it or none
            if self.warehouse() != src:
                raise ConnectionError("another load was applied meanwhile; this one starts again on top of it")
            rec, n = self.s.get("loads", load), len(self.s.list("loads", "applied", limit=100000))
            self.s.put("loads", load, dict({k: v for k, v in rec.items() if not k.startswith("_")}, path=path, applied=self.s.clock(), n=n + 1), status="applied")
            self.jobs.enqueue("schema.sync", {}, key=f"sync:load:{load}")
            self.jobs.enqueue("pins.refresh", {"load": load}, key=f"pins:{load}", delay=1)
            self._recheck(load)
        return {"load": load}

    # ---------------------------------------------------------------- pins
    def pin(self, who, answer_key=None, sql=None, title=None):
        """Pin an answer from the question log (its SQL, as asked) or your own SQL. It runs as you, through the guard."""
        self._require(who, "pin")
        if answer_key:
            a = self.s.get("answers", answer_key)
            if not a or a["user"] != who:
                raise KeyError(answer_key)
            if a["_status"] != "answer":
                raise ValueError("only answered questions can be pinned")
            ver = self.s.get("verified", qkey(a["question"]))
            sql, title = (ver["sql"] if ver else a["sql"]), title or a["question"]
        if not isinstance(sql, str) or not isinstance(title, str) or not sql.strip() or not title.strip() or len(title) > 200:
            raise ValueError("a pin needs SQL and a title")
        res = self.run_as(who, sql)
        if not res["ok"]:
            raise ValueError(f"the query {res['denied'][0] if res['denied'] else res['error']}")
        pid = "P-" + key(who, title, sql)[:6]
        old = self.s.get("pins", pid)
        if old and old["_status"] != "removed":
            return old
        self.s.put("pins", pid, {"id": pid, "owner": who, "title": title, "sql": sql, "from": answer_key, "columns": res["columns"],
                                 "rows": res["rows"], "load": None, "at": self.s.clock(), "history": []}, status="active")
        self.audit.record(who, "pin.created", f"pin:{pid}", {"title": title}, USERS[who]["role"])
        return self.s.get("pins", pid)

    def unpin(self, who, pid):
        p = self.s.get("pins", pid)
        if not p or p["owner"] != who:
            raise KeyError(pid)
        self.s.put("pins", pid, {k: v for k, v in p.items() if not k.startswith("_")}, status="removed")
        self.audit.record(who, "pin.removed", f"pin:{pid}", None, USERS[who]["role"])

    def pins_of(self, who):
        self._require(who, "read")
        return [self._still_theirs(x) for x in self.s.list("pins", limit=1000) if x["owner"] == who and x["_status"] != "removed"]

    def _still_theirs(self, p):
        """The stored rows of a pin, unless a column was closed to its owner since they were read. The next load pauses
        the pin; until then the old rows must not be served either."""
        if p["_status"] == "paused":
            return dict(p, rows=[])
        res = self.run_as(p["owner"], p["sql"], dry=True)
        return p if res["ok"] else dict(p, rows=[], history=[], paused_why=res["denied"][0] if res["denied"] else res["error"])

    def _refresh_all(self, p):
        n = 0
        for pin in self.s.list("pins", limit=10000):
            if pin["_status"] in ("active", "changed"):
                self.jobs.enqueue("pin.refresh", {"pin": pin["id"], "load": p["load"]}, key=f"pin:{pin['id']}:{p['load']}")
                n += 1
        return {"pins": n}

    def _refresh(self, p):
        pin = self.s.get("pins", p["pin"])
        if pin is None or pin["_status"] == "removed":
            raise Permanent("pin removed")
        seen = pin["_version"]          # if someone removes or edits the pin while it re-runs, this run gives way and is retried
        base = {k: v for k, v in pin.items() if not k.startswith("_")}
        res = guard.run(pin["sql"], USERS[pin["owner"]]["data"], db=self.warehouse(), policy=self.policy())
        with self.s.tx():       # the new rows and the news about them together, so a crash can't keep one without the other
            return self._settle(p, pin, base, seen, res)

    def _settle(self, p, pin, base, seen, res):
        if not res["ok"]:
            why = res["denied"][0] if res["denied"] else res["error"]
            base["history"] = base["history"] + [{"load": p["load"], "at": self.s.clock(), "outcome": "paused", "why": why}]
            self.s.put("pins", pin["id"], dict(base, load=p["load"], paused_why=why), status="paused", expect_version=seen)
            self.audit.record("system", "pin.paused", f"pin:{pin['id']}", {"owner": pin["owner"], "why": why, "load": p["load"]})
            text = f"Your pin “{pin['title']}” is paused after load {p['load']}: the query {why}. Nothing from it was sent."
            self.jobs.enqueue("pin.notify", {"pin": pin["id"], "owner": pin["owner"], "text": text, "event": "pin.paused", "load": p["load"]},
                              key=f"notify:{pin['id']}:{p['load']}")
            self.emit("pin.paused", {"pin": pin["id"], "owner": pin["owner"], "why": why, "load": p["load"]}, f"{pin['id']}:{p['load']}")
            return {"paused": why}
        changes = pins.diff({"columns": pin["columns"], "rows": pin["rows"]}, res)
        big = pins.material(changes, float(self.s.setting("pin_change_pct")))
        entry = {"load": p["load"], "at": self.s.clock(), "outcome": "changed" if big else ("moved" if changes else "same"),
                 "changes": changes[:12], "material": len(big)}
        self.s.put("pins", pin["id"], dict(base, columns=res["columns"], rows=res["rows"], load=p["load"],
                                           history=(base["history"] + [entry])[-60:]), status="changed" if big else "active", expect_version=seen)
        if big:
            text = pins.explain(pin["title"], big, p["load"])
            self.audit.record("system", "pin.changed", f"pin:{pin['id']}", {"owner": pin["owner"], "load": p["load"], "changes": len(big)})
            self.jobs.enqueue("pin.notify", {"pin": pin["id"], "owner": pin["owner"], "text": text, "event": "pin.changed", "load": p["load"]},
                              key=f"notify:{pin['id']}:{p['load']}")
            self.emit("pin.changed", {"pin": pin["id"], "owner": pin["owner"], "load": p["load"], "changes": big[:5]}, f"{pin['id']}:{p['load']}")
        return {"changes": len(changes), "material": len(big)}

    def _notify(self, p):
        self.adapters["Slack"].call("chat.postMessage", channel=f"@{p['owner']}", text=p["text"])
        self.s.put("deliveries", f"pin:{p['pin']}:{p['load']}", {"what": {"pin.paused": "Pin paused", "pin.changed": "Pin changed"}.get(p["event"], "Certification expired"),
                                                                "to": f"@{p['owner']}", "user": p["owner"], "channel": "slack", "text": p["text"]}, status="sent")
        return {"to": p["owner"]}

    # ---------------------------------------------------------------- corrections and definitions
    def review(self, who, answer_key, verdict, sql=None, note=None):
        """An analyst verifies an answer or corrects its SQL. The correction must pass the guard as the analyst;
        its result replaces the answer's for everyone who asks the same question from then on."""
        self._require(who, "answers.review")
        a = self.s.get("answers", answer_key)
        if not a:
            raise KeyError(answer_key)
        if a["_status"] != "answer":
            raise ValueError("only answered questions can be reviewed")
        if verdict not in ("verified", "corrected"):
            raise ValueError("verdict is verified or corrected")
        if sql is not None and not isinstance(sql, str) or note is not None and (not isinstance(note, str) or len(note) > 500):
            raise ValueError("sql and note are text; a note can be up to 500 characters")
        new_sql = a["sql"] if verdict == "verified" else (sql or "").strip()
        if verdict == "corrected" and (not new_sql or new_sql == a["sql"]):
            raise ValueError("a correction needs different SQL")
        res = self.run_as(who, new_sql)
        if not res["ok"]:
            raise ValueError(f"the corrected query {res['denied'][0] if res['denied'] else res['error']}")
        before = self.run_as(who, a["sql"])
        b, n = learn.first_number(before), learn.first_number(res)
        corr = {"answer": answer_key, "question": a["question"], "by": who, "verdict": verdict, "note": note, "old_sql": a["sql"], "sql": new_sql,
                "metrics": learn.metrics(new_sql), "added": [list(x) for x in learn.added(a["sql"], new_sql)],
                "before": b, "after": n, "change_pct": round(100.0 * (n - b) / b, 1) if verdict == "corrected" and b and n is not None else None,
                "at": self.s.clock()}
        self.s.put("corrections", answer_key, corr, status=verdict)
        self.s.put("verified", qkey(a["question"]), {"question": a["question"], "sql": new_sql, "by": who, "verdict": verdict, "at": self.s.clock()},
                   status=verdict)
        self.s.put("answers", answer_key, dict({k: v for k, v in a.items() if not k.startswith("_")}, reviewed={"by": who, "verdict": verdict, "note": note}),
                   status="answer")
        self.audit.record(who, "answer." + verdict, answer_key, {"question": a["question"], "added": corr["added"], "note": note}, USERS[who]["role"])
        return corr

    def suggestions(self, who):
        self._require(who, "answers.review")
        applied = [d["id"] for d in self.s.list("definitions", "applied")]
        dismissed = [d["id"] for d in self.s.list("definitions", "dismissed")]
        return learn.suggestions(self.s.list("corrections", "corrected", limit=10000), applied, dismissed)

    def _queries(self):
        """Every query the what-if should consider: the question log (latest per question) and pinned queries."""
        latest = {}
        for a in self.s.list("answers", "answer", limit=100000):
            latest[qkey(a["question"])] = {"key": a["key"], "question": a["question"], "sql": a["sql"], "role": "finance"}
        for v in self.s.list("verified", limit=100000):
            latest[qkey(v["question"])] = dict(latest.get(qkey(v["question"]), {"key": None, "role": "finance"}), question=v["question"], sql=v["sql"])
        out = list(latest.values())
        out += [{"key": p["id"], "question": "Pin: " + p["title"], "sql": p["sql"], "role": "finance"}
                for p in self.s.list("pins", limit=10000) if p["_status"] != "removed"]
        return out

    def what_if(self, who, sid):
        self._require(who, "answers.review")
        d = next((x for x in self.suggestions(who) if x["id"] == sid), None) or self.s.get("definitions", sid)
        if not d:
            raise KeyError(sid)
        if d.get("_status") == "applied":
            return {"definition": {k: d[k] for k in ("id", "metric", "column", "value", "text")}, "affected": d["what_if"], "as_of": "applied"}
        run = lambda sql, role: self.run_as(who, sql)  # noqa: E731
        return {"definition": {k: d[k] for k in ("id", "metric", "column", "value", "text")}, "affected": learn.what_if(d, self._queries(), run)}

    def decide_definition(self, who, sid, what):
        need = "definitions.apply"
        self._require(who, need)
        d = next((x for x in self.suggestions(who) if x["id"] == sid), None)
        if not d:
            raise KeyError(sid)
        if what not in ("apply", "dismiss"):
            raise ValueError("apply or dismiss")
        status = "applied" if what == "apply" else "dismissed"
        wi = self.what_if(who, sid)["affected"] if what == "apply" else []
        self.s.put("definitions", sid, dict(d, applied_by=who, at=self.s.clock(), affected=len(wi), what_if=wi), status=status)
        self.audit.record(who, "definition." + status, f"definition:{sid}", {"text": d["text"], "affected": len(wi)}, USERS[who]["role"])
        if status == "applied":
            self.emit("definition.applied", {"id": sid, "text": d["text"], "by": who, "affected": len(wi)}, sid)
        return self.s.get("definitions", sid)

    # ---------------------------------------------------------------- the metric layer
    def layer(self):
        """The rules in force: the ones the code ships with, then each approved change."""
        out = {m: h[-1] for m, h in S.HISTORY.items()}
        for c in self.s.list("metric_changes", "approved", limit=10000):
            if c["v"] > out[c["metric"]]["v"]:
                out[c["metric"]] = c
        return out

    def ctx(self, user):
        return S.Ctx(USERS[user]["data"], self.warehouse(), self.policy(), self.layer())

    def analyse(self, user, op, args):
        """One operation of the metric layer (read a question, open a spec, explain, what-if, forecast), as this person."""
        need = {"proof": "access.proof", "impact": "metrics.propose"}.get(op, "ask")
        self._require(user, need)
        if op not in ("ask", "open", "trail", "tree", "scenario", "target", "forecast", "metrics", "impact", "proof"):
            raise KeyError(op)
        if op == "ask" and (not isinstance(args.get("question"), str) or not 0 < len(args["question"].strip()) <= MAX_QUESTION):
            raise ValueError(f"ask a question of up to {MAX_QUESTION} characters")
        if self.work_left(user) <= 0:
            raise OverBudget("today's query budget is used up; it starts again at midnight UTC")
        ctx = self.ctx(user)
        try:
            out = web.OPS[op](ctx, args)
        except (KeyError, TypeError, AttributeError):          # the shape of the request, not its values
            raise ValueError("the request is missing something this operation needs")
        finally:
            self.charge(user, ctx.work)
        return dict(out, work=ctx.work)

    def _analysis(self, who, aid):
        a = self.s.get("analyses", aid)
        if not a or a["_status"] == "removed" or a["owner"] != who and not a["shared"]:
            raise KeyError(aid)
        return a

    def _shown(self, a):
        cert = a.get("certificate")
        return dict({k: a[k] for k in ("id", "owner", "title", "spec", "shared", "at")},
                    certified={"by": cert["by"], "at": cert["at"], "expired": self._lapsed(cert)} if cert else None)

    def _lapsed(self, cert):
        return live.expired(cert, S.Ctx("finance", self.warehouse(), self.policy(), self.layer()))

    def save_analysis(self, who, spec, title=None, shared=False):
        """Keeps the question, not the numbers: whoever opens it runs it as themselves."""
        self._require(who, "pin")
        ctx = self.ctx(who)
        spec = S.check(spec, ctx)
        if title is not None and (not isinstance(title, str) or not 0 < len(title.strip()) <= 200) or not isinstance(shared, bool):
            raise ValueError("a title is up to 200 characters; shared is true or false")
        aid = key(who, json.dumps(spec, sort_keys=True))
        old = self.s.get("analyses", aid)
        rec = {"id": aid, "owner": who, "title": (title or S.title(spec, ctx)).strip(), "spec": spec, "shared": shared, "at": self.s.clock(),
               "certificate": (old or {}).get("certificate") if old and old["_status"] == "saved" else None}
        self.s.put("analyses", aid, rec, status="saved")
        self.audit.record(who, "analysis.saved", f"analysis:{aid}", {"title": rec["title"], "shared": shared}, USERS[who]["role"])
        return self._shown(rec)

    def analyses(self, who):
        self._require(who, "read")
        return [self._shown(a) for a in self.s.list("analyses", "saved", limit=1000) if a["owner"] == who or a["shared"]]

    def remove_analysis(self, who, aid):
        a = self._analysis(who, aid)
        if a["owner"] != who:
            raise Forbidden("only its owner can remove an analysis")
        self.s.put("analyses", aid, {k: v for k, v in a.items() if not k.startswith("_")}, status="removed", expect_version=a["_version"])
        self.audit.record(who, "analysis.removed", f"analysis:{aid}", None, USERS[who]["role"])

    def certify(self, who, aid):
        self._require(who, "certify")
        a = self._analysis(who, aid)
        cert = dict(live.certify(a["spec"], self.ctx(who)), by=who, at=self.s.clock())
        self.s.put("analyses", aid, dict({k: v for k, v in a.items() if not k.startswith("_")}, certificate=cert), status="saved", expect_version=a["_version"])
        self.audit.record(who, "analysis.certified", f"analysis:{aid}", {"metric": cert["metric"], "version": cert["version"]}, USERS[who]["role"])
        return self._shown(self._analysis(who, aid))

    def _recheck(self, why):
        """Queues a look at every certificate after something they rest on may have changed."""
        if any(a.get("certificate") for a in self.s.list("analyses", "saved", limit=1000)):
            self.jobs.enqueue("certificates.check", {"after": why}, key=f"certs:{why}")

    def _check_certificates(self, p):
        """Tells whoever certified an analysis that it no longer holds. The page doesn't wait for this: it checks on every read."""
        n = 0
        for a in self.s.list("analyses", "saved", limit=1000):
            cert = a.get("certificate")
            why = self._lapsed(cert) if cert else []
            if not why:
                continue
            k = f"{a['id']}:{key(cert['at'], *why)}"
            self.audit.record("system", "certification.expired", f"analysis:{a['id']}", {"why": why, "after": p["after"]})
            self.jobs.enqueue("pin.notify", {"pin": a["id"], "owner": cert["by"], "text": f"“{a['title']}” is no longer certified: {'; '.join(why)}.",
                                             "event": "certification.expired", "load": p["after"]}, key=f"notify:{k}")
            self.emit("certification.expired", {"analysis": a["id"], "why": why}, k)
            n += 1
        return {"expired": n}

    def propose_metric(self, who, metric, rules, note=None):
        """A new version of a metric's rules, with what it would do to every number built on it. Someone else approves it."""
        self._require(who, "metrics.propose")
        if note is not None and (not isinstance(note, str) or len(note) > 500):
            raise ValueError("a note can be up to 500 characters")
        saved = [a["spec"] for a in self.s.list("analyses", "saved", limit=1000) if a["shared"] or a["owner"] == who]
        what = self.analyse(who, "impact", {"metric": metric, "rules": rules, "specs": saved[:20]})
        cid = f"{metric}-{what['to']}-{key(json.dumps(what['rules'], sort_keys=True), self.s.clock())[:6]}"
        self.s.put("metric_changes", cid, {"id": cid, "metric": metric, "v": what["to"], "from": what["from"], "rules": what["rules"], "note": note, "by": who,
                                           "at": self.s.clock(), "impact": what["rows"]}, status="proposed")
        self.audit.record(who, "metric.proposed", f"metric:{metric}", {"version": what["to"], "rules": what["rules"], "note": note}, USERS[who]["role"])
        return self.s.get("metric_changes", cid)

    def decide_metric(self, who, cid, what):
        self._require(who, "metrics.approve")
        if what not in ("approve", "reject"):
            raise ValueError("approve or reject")
        with self.s.tx():
            c = self.s.get("metric_changes", cid)
            if not c:
                raise KeyError(cid)
            if c["_status"] != "proposed":
                raise ValueError(f"this change was already {c['_status']}")
            if what == "approve" and c["by"] == who:
                self.audit.record(who, "refused", "metrics.approve", {"why": "own change"}, USERS[who]["role"])
                own = True
            else:
                own = False
                if what == "approve" and self.layer()[c["metric"]]["v"] != c["from"]:
                    raise ValueError(f"the metric has moved on since version {c['from']}; propose the change again")
                self.s.put("metric_changes", cid, dict({k: v for k, v in c.items() if not k.startswith("_")}, decided_by=who, decided_at=self.s.clock()),
                           status="approved" if what == "approve" else "rejected", expect_version=c["_version"])
                self.audit.record(who, f"metric.{'approved' if what == 'approve' else 'rejected'}", f"metric:{c['metric']}", {"version": c["v"]}, USERS[who]["role"])
        if own:
            raise Forbidden("someone else has to approve your change")
        if what == "approve":
            self.emit("metric.changed", {"metric": c["metric"], "version": c["v"], "by": c["by"], "approved_by": who}, cid)
            self._recheck(cid)
        return self.s.get("metric_changes", cid)

    # ---------------------------------------------------------------- outgoing webhooks, keys, exports
    def subscribe_webhook(self, who, url, events):
        self._require(who, "webhooks.manage")
        net.check_url(url)
        if not isinstance(events, list):
            raise ValueError("events is a list")
        bad = [e for e in events if e not in WEBHOOK_EVENTS]
        if bad or not events:
            raise ValueError(f"unknown events {bad}; choose from {list(WEBHOOK_EVENTS)}")
        secret = "whsec_" + self.keys.token(18)
        cur = self.s.x("INSERT INTO webhook_subscriptions (url, events, secret, created_by, created_at) VALUES (?,?,?,?,?)",
                       (url, json.dumps(sorted(events)), secret, who, self.s.clock()))
        self.audit.record(who, "webhook.subscribed", f"webhook:{cur.lastrowid}", {"url": url, "events": sorted(events)}, USERS[who]["role"])
        return {"id": cur.lastrowid, "url": url, "events": sorted(events), "secret": secret}

    def unsubscribe_webhook(self, who, sub_id):
        self._require(who, "webhooks.manage")
        if self.s.x("UPDATE webhook_subscriptions SET disabled_at=? WHERE id=? AND disabled_at IS NULL", (self.s.clock(), sub_id)).rowcount != 1:
            raise KeyError(sub_id)
        self.audit.record(who, "webhook.unsubscribed", f"webhook:{sub_id}", None, USERS[who]["role"])

    def webhook_subscriptions(self):
        return [dict(r, events=json.loads(r["events"]), secret=r["secret"][:9] + "…") for r in self.s.x("SELECT * FROM webhook_subscriptions ORDER BY id")]

    def emit(self, event, data, k):
        for sub in self.s.x("SELECT id, events FROM webhook_subscriptions WHERE disabled_at IS NULL").fetchall():
            if event in json.loads(sub["events"]):
                eid = f"{event}:{k}"
                self.jobs.enqueue("webhook.deliver", {"sub": sub["id"], "event": event, "id": eid, "data": data}, key=f"wh:{sub['id']}:{eid}", max_attempts=5)

    def _deliver_webhook(self, p):
        sub = self.s.x("SELECT * FROM webhook_subscriptions WHERE id=?", (p["sub"],)).fetchone()
        if sub is None or sub["disabled_at"]:
            raise Permanent("subscription removed")
        body = json.dumps({"id": p["id"], "event": p["event"], "data": p["data"]}, sort_keys=True).encode()
        t = str(int(self.s.clock()))
        return self.adapters["Outgoing webhooks"].call("post", url=sub["url"], body=body.decode(), headers={
            "X-Quarry-Event": p["event"], "X-Quarry-Timestamp": t, "X-Quarry-Signature": sign(sub["secret"], t, body)})

    def create_key(self, who, user, label):
        self._require(who, "keys.manage")
        if not isinstance(label, str) or not 0 < len(label.strip()) <= 80:
            raise ValueError("give the key a label, up to 80 characters")
        k = self.keys.create(user, label, who)
        self.audit.record(who, "key.created", f"key:{k['id']}", {"user": user, "label": label}, USERS[who]["role"])
        return k

    def revoke_key(self, who, key_id):
        self._require(who, "keys.manage")
        if not self.keys.revoke(key_id):
            raise KeyError(key_id)
        self.audit.record(who, "key.revoked", f"key:{key_id}", None, USERS[who]["role"])

    def export_csv(self, who, what):
        """CSV of the question log, a pin's current rows, the error queue or the audit trail."""
        if what.startswith("pin-"):
            self._require(who, "read")
            p = self.s.get("pins", what[4:])
            if not p or p["owner"] != who:
                raise KeyError(what)
            head, rows = p["columns"], self._still_theirs(p)["rows"]
        else:
            self._require(who, "export")
            if what == "answers":
                data = [{"at": time.strftime("%Y-%m-%d %H:%M", time.gmtime(a["at"])), "user": a["user"], "question": a["question"], "outcome": a["_status"],
                         "why": a.get("why") or "", "held_back": a.get("held") or "", "verified_by": a.get("verified_by") or "",
                         "definition": a.get("definition") or "", "rows": a.get("rows")} for a in self.s.list("answers", limit=1000000)]
            elif what == "errors":
                data = [{"job": j["id"], "kind": j["kind"], "attempts": j["attempts"], "error": j["last_error"] or ""} for j in self.jobs.list("dead", limit=100000)]
            elif what == "audit":
                data = [{k: e[k] for k in ("seq", "actor", "role", "action", "target")} for e in self.audit.entries(limit=1000000)]
            else:
                raise KeyError(what)
            head, rows = (list(data[0]) if data else []), [list(d.values()) for d in data]
        self.audit.record(who, "export", f"export:{what}", {"rows": len(rows)}, USERS[who]["role"])
        buf = io.StringIO()
        w = csv.writer(buf)
        if head:
            w.writerow([csv_cell(h) for h in head])
        w.writerows([csv_cell(v) for v in r] for r in rows)
        return buf.getvalue()

    # ---------------------------------------------------------------- schedule
    def schedule(self, now=None):
        """What the worker starts on its own: the signal scan once a night for the latest full month, the
        report on its day (the report_day setting, UTC). Idempotency keys make every tick after the first a no-op."""
        t = time.gmtime(now if now is not None else self.s.clock())
        month = time.strftime("%Y-%m", time.gmtime(calendar.timegm((t.tm_year, t.tm_mon, 1, 0, 0, 0)) - 86400))
        out = [self._queue_scan(month, time.strftime("%Y-%m-%d", t))]
        day, at = self.s.setting("report_day").split()
        if DAYS[t.tm_wday] == day and time.strftime("%H:%M", t) >= at:
            out.append(self.jobs.enqueue("report.build", {"week": report.WEEK[0]}, key=f"report:{report.WEEK[0]}"))
        return out

    # ---------------------------------------------------------------- admin
    def error_action(self, user, job_id, what):
        self._require(user, "errors.manage")
        (self.jobs.retry if what == "retry" else self.jobs.drop)(job_id, user)

    def update_setting(self, user, k, v):
        self._require(user, "settings.edit")
        if k not in DEFAULT_SETTINGS:
            raise KeyError(k)
        if k in RANGES:
            lo, hi = RANGES[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                raise ValueError(f"{k} must be a number from {lo} to {hi}")
        if k == "report_day" and not (isinstance(v, str) and re.fullmatch(rf"({'|'.join(DAYS)}) ([01]\d|2[0-3]):[0-5]\d", v)):
            raise ValueError("report_day is a day and a time, like Monday 07:00")
        if k == "signals_channel" and not (isinstance(v, str) and v[:1] == "#" and 1 < len(v) <= 80):
            raise ValueError("signals_channel is a Slack channel (#name)")
        if k == "report_recipients" and not (isinstance(v, list) and all(isinstance(r, list) and len(r) == 2 and r[1] in ("email", "slack") for r in v)):
            raise ValueError("report_recipients is a list of [user, email|slack]")
        if k in SECRETS and not (isinstance(v, str) and len(v) >= 16):
            raise ValueError(f"{k} needs at least 16 characters")
        old = self.s.setting(k)
        self.s.set_setting(k, v)
        if k == "rate_per_minute":
            self.limits = RateLimit(self.s.clock, per_minute=v)
        hide = k in SECRETS
        self.audit.record(user, "setting.changed", f"setting:{k}", {"from": "(hidden)" if hide else old, "to": "(hidden)" if hide else v}, USERS[user]["role"])

    def settings(self):
        return {k: ("(set)" if k in SECRETS else self.s.setting(k)) for k in DEFAULT_SETTINGS}

    def problems(self):
        """What stops this service from doing its work right now."""
        out = []
        try:
            if self.s.x("SELECT COUNT(*) FROM settings").fetchone()[0] == 0:
                out.append("store")
        except sqlite3.Error:
            out.append("store")
        try:
            if not guard.run("SELECT COUNT(*) FROM orders", "finance", db=self.warehouse(), policy=self.policy())["ok"]:
                out.append("warehouse")
        except (OSError, sqlite3.Error):
            out.append("warehouse")
        if not self.demo and self.s.setting("load_secret") == DEMO_SECRET:
            out.append("load_secret")
        return out

    def integrations(self):
        return [dict(a.status(), env=ENV[k]) for k, a in self.adapters.items()]

    def snapshot(self):
        return {"answers": self.s.list("answers", limit=1000), "deliveries": self.s.list("deliveries", limit=1000),
                "columns": self.s.list("columns", limit=1000), "signals": self.s.list("signals", limit=100),
                "jobs": self.jobs.list(limit=1000), "audit": self.audit.entries(limit=1000), "verify": self.audit.verify(),
                "settings": self.settings(), "integrations": self.integrations(),
                "roles": self.roles.matrix(), "users": USERS, "classes": CLASSES,
                "pins": self.s.list("pins", limit=1000), "corrections": self.s.list("corrections", limit=1000),
                "definitions": self.s.list("definitions", limit=100), "loads": self.s.list("loads", limit=100),
                "webhooks": self.webhook_subscriptions(), "webhook_deliveries": self.adapters["Outgoing webhooks"].log,
                "webhook_log": self.hooks.recent(60), "keys": self.keys.list(), "schema_version": self.s.schema_version()}


def demo_run(path=":memory:"):
    """Monday morning at Harbor Supply through the service: the schema sync finds two new warehouse
    columns and quarantines them until Lena classifies them; questions from Dana, Marco and Ravi, the
    first hitting a model outage and retrying, one submitted twice and answered once; the nightly
    scan alerts every subscriber, holding the margin signal back from Dana; the report goes out per
    recipient, cut for sales, and the address of someone who left bounces into the error queue."""
    from .platform import logs
    logs.setup()
    clock = [float(calendar.timegm((2026, 11, 2, 6, 0, 0)))]
    import random
    import string
    rnd = random.Random(2611)                       # seeded keys and secrets, so the demo page is the same on every build
    svc = Service(Store(path, clock=lambda: clock[0]), token=lambda n: "".join(rnd.choice(string.ascii_letters + string.digits) for _ in range(n)))
    tick = lambda s: clock.__setitem__(0, clock[0] + s)  # noqa: E731
    day = "2026-11-02"

    def attempt(fn, *a):
        try:
            return fn(*a)
        except (Forbidden, ValueError, KeyError, PermissionError) as e:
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
    svc.adapters["Claude"].fail_next(1, ConnectionError("Model API 529: overloaded"))
    asks = [("dana", "Average order value by channel this year"), ("dana", "Which region lost margin last month?"),
            ("dana", "Which region lost margin last month?"), ("dana", "Return rate for tools, last three months"),
            ("dana", "Email addresses of our top 10 customers"), ("marco", "Which region lost margin last month?"),
            ("marco", "Which products drove South's margin drop?"), ("marco", "What do we pay the sales reps in the South?"),
            ("ravi", "How are we doing?"), ("ravi", "Gross margin by category in October"), ("lena", "Total revenue last month"),
            ("marco", "Total revenue last month"), ("marco", "Revenue by channel last month"), ("dana", "Web revenue in Q3")]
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
    _round_two(svc, tick, drain, attempt, day)
    return svc


REV = "oi.qty*oi.unit_price*(1-oi.discount)"
CORRECTIONS = {
    "Total revenue last month": f"SELECT ROUND(SUM({REV}),2) AS revenue FROM orders o JOIN order_items oi ON oi.order_id=o.id "
                                "WHERE o.status='completed' AND substr(o.order_date,1,7)='2026-10'",
    "Revenue by channel last month": f"SELECT o.channel, ROUND(SUM({REV}),2) AS revenue FROM orders o JOIN order_items oi ON oi.order_id=o.id "
                                     "WHERE o.status='completed' AND substr(o.order_date,1,7)='2026-10' GROUP BY o.channel ORDER BY revenue DESC",
}
COUPON_SQL = ("SELECT channel, COUNT(*) AS orders_with_coupon FROM orders WHERE coupon_code IS NOT NULL "
              "AND status='completed' AND substr(order_date,1,7)='2026-10' GROUP BY channel ORDER BY orders_with_coupon DESC")
HOOK_URL = "https://hooks.harborsupply.example/quarry"


def signed(svc, evt, at=None, secret=None, load_id=None):
    body = json.dumps(evt, sort_keys=True).encode()
    t = str(int(at if at is not None else svc.s.clock()))
    return {"X-Quarry-Timestamp": t, "X-Quarry-Signature": sign(secret or svc.s.setting("load_secret"), t, body),
            "X-Load-Id": load_id or evt["load"]}, body              # the header is a courtesy; the signed body decides


def _round_two(svc, tick, drain, attempt, day):
    """Round two of the morning: Ravi corrects two revenue answers and Quarry proposes a revenue definition,
    which he applies after the what-if; people pin answers; the ERP's load of late cancellations arrives as a
    signed webhook (once, a retry ignored, a forged one refused), the pins re-run and only the ones that moved
    past the threshold alert their owners; Lena narrows coupon codes to finance, and the next load pauses
    Dana's coupon pin instead of showing it to her."""
    svc.subscribe_webhook("lena", HOOK_URL, ["pin.changed", "pin.paused", "definition.applied"])
    svc.adapters["Outgoing webhooks"].failing[HOOK_URL] = 1
    svc.create_key("lena", "ravi", "Hex notebook")
    old = svc.create_key("lena", "dana", "Sheets add-on (old laptop)")
    svc.revoke_key("lena", old["id"])
    log_ = {a["question"] + "|" + a["user"]: a["key"] for a in svc.s.list("answers", limit=1000)}
    attempt(svc.review, "dana", log_["Total revenue last month|marco"], "corrected", CORRECTIONS["Total revenue last month"])
    for q, sql in CORRECTIONS.items():
        svc.review("ravi", log_[q + "|marco"], "corrected", sql, note="Cancelled orders aren't revenue.")
        tick(60)
    svc.review("ravi", log_["Which region lost margin last month?|marco"], "verified")
    sug = svc.suggestions("ravi")[0]
    attempt(svc.decide_definition, "marco", sug["id"], "apply")
    svc.decide_definition("ravi", sug["id"], "apply")
    tick(300)
    for user, q in (("marco", "Web revenue in Q3"), ("dana", "Total revenue last month")):
        svc.ask(user, q, day)
        tick(30)
    drain()
    log_ = {a["question"] + "|" + a["user"]: a["key"] for a in svc.s.list("answers", limit=1000)}
    for user, q in (("marco", "Total revenue last month"), ("marco", "Revenue by channel last month"),
                    ("dana", "Average order value by channel this year"), ("ravi", "Gross margin by category in October")):
        svc.pin(user, log_[q + "|" + user])
    tick(600)
    evt = {"load": "L-0861", "source": "erp", "tables": ["orders", "customers"], "rows_changed": 14}
    h, body = signed(svc, evt)
    svc.load_webhook(h, body)
    svc.load_webhook(h, body)                                   # the sender retries: handled once
    attempt(svc.load_webhook, *signed(svc, evt, secret="not-the-shared-secret", load_id="L-forged"))
    drain()
    drain()
    svc.pin("dana", sql=COUPON_SQL, title="Coupon orders by channel in October")
    tick(1800)
    svc.classify("lena", "orders.coupon_code", "finance")
    tick(1800)
    svc.load_webhook(*signed(svc, {"load": "L-0862", "source": "dbt", "tables": ["orders"], "rows_changed": 0}))
    drain()
    drain()
