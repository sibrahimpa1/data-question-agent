"""The service API (FastAPI). Scripts and BI tools use API keys (X-API-Key) and act as the user the key
belongs to. AUTH=dev also accepts a bare X-User header, for local work only: it proves nothing about who is calling.
Every caller has a token-bucket rate limit and a daily share of the warehouse. Make the first key with
`python -m quarry key lena "First key"`.

    pip install "fastapi<0.130" "uvicorn<0.40"
    QUARRY_SERVICE=1 QUARRY_DB=var/quarry.db uvicorn quarry.api:app --port 8000

    POST /api/ask                          {"question": ...}: answered through the guard, as the asker's role
    GET  /api/answers                      the question log: paged, ?q= search, ?kind=, ?user=
    GET  /api/answers/{key}                one answer with its SQL, rows and review
    POST /api/answers/{key}/review         {"verdict": "verified"|"corrected", "sql": ..., "note": ...} (analysts)
    GET  /api/definitions/suggestions      conditions corrections keep adding, proposed as metric definitions
    GET  /api/definitions/{id}/what-if     every query the definition would change, before and after
    POST /api/definitions/{id}/apply|dismiss
    POST /api/read                         {"question": ...}: read into a governed metric, with every other reading and its value
    POST /api/analysis/{op}                {"spec": ...}: open, trail, tree, scenario, target, forecast, proof
    GET/POST /api/analyses                 saved analyses, own and shared; DELETE /api/analyses/{id}; POST /api/analyses/{id}/certify
    GET  /api/metrics                      every metric, its rules, version and last month's value
    GET/POST /api/metrics/changes          {"metric": ..., "rules": ..., "note": ...}: propose a new version, with its impact
    POST /api/metrics/changes/{id}/approve|reject   (approve: not by whoever proposed it)
    GET  /api/pins, POST /api/pins         {"answer": key} or {"sql": ..., "title": ...}; DELETE /api/pins/{id}
    POST /api/hooks/warehouse              signed "load finished" from dbt, Fivetran or the ERP (HMAC, age window, once)
    POST /api/subscriptions                {"channel": "slack"|"email", "target": ...}: signal alerts
    POST /api/signals/scan                 queue the signal scan for a month (alerts follow as jobs)
    POST /api/report/send                  build the Monday report and deliver it per recipient
    POST /api/schema/sync                  list the warehouse's columns; new ones are quarantined
    GET  /api/schema/columns               new columns and how each was classified
    PUT  /api/schema/columns/{table.col}   {"class": "allowed"|"finance"|"pii"}
    GET/POST /api/keys, DELETE /api/keys/{id}; GET/POST /api/webhooks, DELETE /api/webhooks/{id}
    GET  /api/export/{answers|errors|audit|pin-<id>}.csv
    GET  /api/jobs, /api/errors, /api/audit, /api/logs, /api/settings, /api/integrations (analysts and admins)
    GET  /api/health                       the process is up; /api/ready: it can reach its store and the warehouse
    POST /api/errors/{job}/retry|drop, PUT /api/settings/{key}, POST /api/worker/run
"""
from __future__ import annotations

import json
import os
import sys
import time

try:
    from fastapi import Body, Depends, FastAPI, Header, HTTPException, Path, Request
    from fastapi.responses import JSONResponse, PlainTextResponse
except ImportError:  # pragma: no cover
    FastAPI = None

from .platform.auth import Forbidden
from .platform.store import Conflict
from .service import OverBudget, Service

MAX_BODY = 64 * 1024
HEADERS = [(b"x-content-type-options", b"nosniff"), (b"cache-control", b"no-store"), (b"referrer-policy", b"no-referrer"),
           (b"x-frame-options", b"DENY"), (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'")]


class Edge:
    """Caps the request body, whether or not the client declared its size, and adds the security headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def reply(msg):
            if msg["type"] == "http.response.start" and scope["path"] not in ("/docs", "/redoc"):   # the docs page loads its own scripts
                msg = dict(msg, headers=list(msg.get("headers", [])) + HEADERS)
            await send(msg)

        parts, size, more = [], 0, True
        while more:
            m = await receive()
            if m["type"] != "http.request":
                return
            parts.append(m.get("body", b""))
            size, more = size + len(parts[-1]), m.get("more_body", False)
            if size > MAX_BODY:
                body = json.dumps({"detail": f"Requests can be up to {MAX_BODY // 1024} KB."}).encode()
                await reply({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json"), (b"connection", b"close")]})
                return await send({"type": "http.response.body", "body": body})
        whole = {"type": "http.request", "body": b"".join(parts), "more_body": False}
        sent = []

        async def replay():
            if not sent:
                sent.append(1)
                return whole
            return await receive()

        await self.app(scope, replay, reply)


def make_app(svc=None, today=lambda: time.strftime("%Y-%m-%d")):
    from .platform.logs import RECENT

    svc = svc or Service()
    app = FastAPI(title="Quarry", version="4.0")
    app.add_middleware(Edge)
    keys_only = os.environ.get("AUTH") == "keys" or not svc.allow_user_header

    def stranger(request):
        """Failed sign-ins and bad signatures are rate limited by address, so nobody gets to guess quickly."""
        wait = svc.limits.take("ip:" + (request.client.host if request.client else "?"))
        if wait:
            raise HTTPException(429, f"Rate limit: try again in {wait} s.", headers={"Retry-After": str(int(wait) + 1)})

    def identity(request: Request, x_api_key: str = Header(None), x_user: str = Header(None)):
        who = svc.keys.verify(x_api_key) if x_api_key else None
        if x_api_key and who is None:
            stranger(request)
            raise HTTPException(401, "Unknown or revoked API key.")
        if who is None and x_user and not keys_only:
            who = x_user
        if who is None:
            raise HTTPException(401, "Send X-API-Key" + ("" if keys_only else " or X-User") + ".")
        if who not in svc.roles.users:
            raise HTTPException(403, "Unknown user.")
        wait = svc.limits.take(who)
        if wait:
            raise HTTPException(429, f"Rate limit: try again in {wait} s.", headers={"Retry-After": str(int(wait) + 1)})
        return who

    def guard(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except PermissionError as e:
            raise HTTPException(401, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")
        except OverBudget as e:
            raise HTTPException(429, str(e))
        except json.JSONDecodeError:
            raise HTTPException(400, "The body isn't valid JSON.")
        except UnicodeDecodeError:
            raise HTTPException(400, "The body isn't UTF-8.")
        except (ValueError, Conflict) as e:
            raise HTTPException(409, str(e))

    def read(who):
        guard(svc._require, who, "read")

    def ops(who):
        """Jobs, logs, the audit trail and settings carry other people's questions and numbers."""
        guard(svc._require, who, "ops.read")

    @app.post("/api/ask")
    def ask(body: dict = Body(...), who: str = Depends(identity)):
        job = guard(svc.ask, who, body.get("question", ""), today())
        svc.jobs.run_due(only=job["id"])        # this question now; the worker sees to the rest of the queue
        rec = svc.s.get("answers", svc.jobs.get(job["id"])["payload"]["key"])
        rec = rec and svc.visible(who, rec)
        return {"job": job, "answer": rec}

    @app.get("/api/answers")
    def answers(q: str = None, kind: str = None, user: str = None, limit: int = 25, offset: int = 0, who: str = Depends(identity)):
        return guard(svc.answers, who, q=q, kind=kind, user=user, limit=limit, offset=offset)

    @app.get("/api/answers/{akey}")
    def answer(akey: str, who: str = Depends(identity)):
        return guard(svc.answer, who, akey)

    @app.post("/api/answers/{akey}/review")
    def review(akey: str, body: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.review, who, akey, body.get("verdict"), body.get("sql"), body.get("note"))

    @app.get("/api/definitions")
    def definitions(who: str = Depends(identity)):
        read(who)       # the wording is for everyone; the what-if carries numbers and stays with the analysts
        return [{k: v for k, v in d.items() if k != "what_if"} for d in svc.s.list("definitions", limit=100)]

    @app.get("/api/definitions/suggestions")
    def suggestions(who: str = Depends(identity)):
        return guard(svc.suggestions, who)

    @app.get("/api/definitions/{sid}/what-if")
    def what_if(sid: str, who: str = Depends(identity)):
        return guard(svc.what_if, who, sid)

    @app.post("/api/definitions/{sid}/{what}")
    def decide(sid: str, what: str, who: str = Depends(identity)):
        return guard(svc.decide_definition, who, sid, what)

    @app.post("/api/read")
    def read_question(body: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.analyse, who, "ask", body)

    @app.post("/api/analysis/{op}")
    def analysis(op: str, body: dict = Body(...), who: str = Depends(identity)):
        if op not in ("open", "trail", "tree", "scenario", "target", "forecast", "proof"):
            raise HTTPException(404, "Not found.")
        return guard(svc.analyse, who, op, body)

    @app.get("/api/analyses")
    def analyses(who: str = Depends(identity)):
        return guard(svc.analyses, who)

    @app.post("/api/analyses", status_code=201)
    def save_analysis(body: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.save_analysis, who, body.get("spec"), body.get("title"), body.get("shared", False))

    @app.delete("/api/analyses/{aid}", status_code=204)
    def remove_analysis(aid: str, who: str = Depends(identity)):
        guard(svc.remove_analysis, who, aid)

    @app.post("/api/analyses/{aid}/certify")
    def certify(aid: str, who: str = Depends(identity)):
        return guard(svc.certify, who, aid)

    @app.get("/api/metrics")
    def metrics(who: str = Depends(identity)):
        return guard(svc.analyse, who, "metrics", {})

    @app.get("/api/metrics/changes")
    def metric_changes(who: str = Depends(identity)):
        guard(svc._require, who, "metrics.propose")
        return svc.s.list("metric_changes", limit=1000)

    @app.post("/api/metrics/changes", status_code=201)
    def propose(body: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.propose_metric, who, body.get("metric"), body.get("rules"), body.get("note"))

    @app.post("/api/metrics/changes/{cid}/{what}")
    def decide_metric(cid: str, what: str, who: str = Depends(identity)):
        return guard(svc.decide_metric, who, cid, what)

    @app.get("/api/pins")
    def pins(who: str = Depends(identity)):
        return guard(svc.pins_of, who)

    @app.post("/api/pins", status_code=201)
    def pin(body: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.pin, who, body.get("answer"), body.get("sql"), body.get("title"))

    @app.delete("/api/pins/{pid}", status_code=204)
    def unpin(pid: str, who: str = Depends(identity)):
        guard(svc.unpin, who, pid)

    @app.post("/api/hooks/warehouse", status_code=202)
    async def load_hook(request: Request):
        try:
            return guard(svc.load_webhook, dict(request.headers), await request.body())
        except HTTPException as e:
            if e.status_code == 401:
                stranger(request)
            raise

    @app.post("/api/subscriptions")
    def subscribe(body: dict = Body(...), who: str = Depends(identity)):
        guard(svc.subscribe, who, body.get("channel"), body.get("target"))
        return {"ok": True}

    @app.post("/api/signals/scan", status_code=202)
    def scan(body: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.scan, who, body.get("month", today()[:7]))

    @app.post("/api/report/send", status_code=202)
    def send_report(who: str = Depends(identity)):
        return guard(svc.send_report, who)

    @app.post("/api/schema/sync", status_code=202)
    def sync(who: str = Depends(identity)):
        return guard(svc.sync_schema, who, today())

    @app.get("/api/schema/columns")
    def columns(who: str = Depends(identity)):
        read(who)
        return svc.s.list("columns", limit=1000)

    @app.put("/api/schema/columns/{column}")
    def classify(column: str, body: dict = Body(...), who: str = Depends(identity)):
        guard(svc.classify, who, column, body.get("class"))
        return svc.s.get("columns", column)

    @app.get("/api/keys")
    def keys(who: str = Depends(identity)):
        guard(svc._require, who, "keys.manage")
        return svc.keys.list()

    @app.post("/api/keys", status_code=201)
    def create_key(body: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.create_key, who, body.get("user"), body.get("label"))

    @app.delete("/api/keys/{key_id}", status_code=204)
    def revoke_key(key_id: int = Path(ge=1, le=2**53), who: str = Depends(identity)):
        guard(svc.revoke_key, who, key_id)

    @app.get("/api/webhooks")
    def webhooks(who: str = Depends(identity)):
        guard(svc._require, who, "webhooks.manage")
        return svc.webhook_subscriptions()

    @app.post("/api/webhooks", status_code=201)
    def add_webhook(body: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.subscribe_webhook, who, body.get("url"), body.get("events"))

    @app.delete("/api/webhooks/{sub_id}", status_code=204)
    def remove_webhook(sub_id: int = Path(ge=1, le=2**53), who: str = Depends(identity)):
        guard(svc.unsubscribe_webhook, who, sub_id)

    @app.get("/api/export/{what}.csv")
    def export(what: str, who: str = Depends(identity)):
        return PlainTextResponse(guard(svc.export_csv, who, what), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="{what}.csv"'})

    @app.post("/api/worker/run")
    def worker(who: str = Depends(identity)):
        ops(who)
        return svc.jobs.run_due()

    @app.get("/api/jobs")
    def jobs(who: str = Depends(identity)):
        ops(who)
        return svc.jobs.list(limit=200)

    @app.get("/api/errors")
    def errors(who: str = Depends(identity)):
        ops(who)
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(what: str, job_id: int = Path(ge=1, le=2**53), who: str = Depends(identity)):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "Use retry or drop.")
        guard(svc.error_action, who, job_id, what)
        return svc.jobs.get(job_id)

    @app.get("/api/settings")
    def settings(who: str = Depends(identity)):
        ops(who)
        return svc.settings()

    @app.put("/api/settings/{k}")
    def setting(k: str, body: dict = Body(...), who: str = Depends(identity)):
        guard(svc.update_setting, who, k, body.get("value"))
        return {"key": k, "value": svc.settings()[k]}

    @app.get("/api/audit")
    def audit(who: str = Depends(identity)):
        ops(who)
        return {"entries": svc.audit.entries(limit=200), "verify": svc.audit.verify()}

    @app.get("/api/logs")
    def logs(who: str = Depends(identity)):
        ops(who)
        return list(RECENT)

    @app.get("/api/integrations")
    def integrations(who: str = Depends(identity)):
        ops(who)
        return {"integrations": svc.integrations(), "jobs": svc.jobs.counts(), "schema": svc.s.schema_version()}

    chain = {"at": None, "ok": None}

    @app.get("/api/health")
    def health():
        now = svc.s.clock()
        if chain["at"] is None or now - chain["at"] > 60:      # walking the whole chain on every probe would be a cheap way to load the service
            chain.update(at=now, ok=svc.audit.verify()["ok"])
        return {"ok": True, "audit": {"ok": chain["ok"]}}

    @app.get("/api/ready")
    def ready():
        problems = svc.problems()
        return JSONResponse({"ready": not problems, "problems": problems}, 503 if problems else 200)

    return app


def _service():
    from .platform.logs import setup
    from .platform.store import Store
    setup(stream=sys.stdout)
    return make_app(Service(Store(os.environ.get("QUARRY_DB", "var/quarry.db")), demo=False, allow_user_header=os.environ.get("AUTH") == "dev"))


app = _service() if FastAPI and os.environ.get("QUARRY_SERVICE") == "1" else None
