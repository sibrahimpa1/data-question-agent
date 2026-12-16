"""The service API (FastAPI). Scripts and BI tools use API keys (X-API-Key) and act as the user the key
belongs to; people use X-User until SSO is wired in (AUTH=keys turns X-User off). Every caller has a
token-bucket rate limit, so a loop can't spend the model budget.

    pip install "fastapi<0.130" "uvicorn<0.40"
    QUARRY_SERVICE=1 QUARRY_DB=var/quarry.db uvicorn quarry.api:app --port 8000

    POST /api/ask                          {"question": ...}: answered through the guard, as the asker's role
    GET  /api/answers                      the question log: paged, ?q= search, ?kind=, ?user=
    GET  /api/answers/{key}                one answer with its SQL, rows and review
    POST /api/answers/{key}/review         {"verdict": "verified"|"corrected", "sql": ..., "note": ...} (analysts)
    GET  /api/definitions/suggestions      conditions corrections keep adding, proposed as metric definitions
    GET  /api/definitions/{id}/what-if     every query the definition would change, before and after
    POST /api/definitions/{id}/apply|dismiss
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
    GET  /api/jobs, /api/errors, /api/audit, /api/logs, /api/settings, /api/health
    POST /api/errors/{job}/retry|drop, PUT /api/settings/{key}, POST /api/worker/run
"""
from __future__ import annotations

import os
import time

try:
    from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
    from fastapi.responses import PlainTextResponse
except ImportError:  # pragma: no cover
    FastAPI = None

from .platform.auth import Forbidden
from .service import Service


def make_app(svc=None, today=lambda: time.strftime("%Y-%m-%d")):
    from .platform.logs import RECENT

    svc = svc or Service()
    app = FastAPI(title="Quarry", version="3.0")
    keys_only = os.environ.get("AUTH") == "keys" or not svc.allow_user_header

    def identity(x_api_key: str = Header(None), x_user: str = Header(None)):
        who = svc.keys.verify(x_api_key) if x_api_key else None
        if x_api_key and who is None:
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
        except ValueError as e:
            raise HTTPException(409, str(e))

    def read(who):
        guard(svc._require, who, "read")

    @app.post("/api/ask")
    def ask(body: dict = Body(...), who: str = Depends(identity)):
        job = guard(svc.ask, who, body.get("question", ""), today())
        svc.jobs.run_due()
        rec = svc.s.get("answers", svc.jobs.get(job["id"])["payload"]["key"])
        return {"job": job, "answer": rec}

    @app.get("/api/answers")
    def answers(q: str = None, kind: str = None, user: str = None, limit: int = 25, offset: int = 0, who: str = Depends(identity)):
        return guard(svc.answers, who, q=q, kind=kind, user=user, limit=limit, offset=offset)

    @app.get("/api/answers/{akey}")
    def answer(akey: str, who: str = Depends(identity)):
        read(who)
        a = svc.s.get("answers", akey)
        if not a:
            raise HTTPException(404, "Not found.")
        return a

    @app.post("/api/answers/{akey}/review")
    def review(akey: str, body: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.review, who, akey, body.get("verdict"), body.get("sql"), body.get("note"))

    @app.get("/api/definitions")
    def definitions(who: str = Depends(identity)):
        read(who)
        return svc.s.list("definitions", limit=100)

    @app.get("/api/definitions/suggestions")
    def suggestions(who: str = Depends(identity)):
        return guard(svc.suggestions, who)

    @app.get("/api/definitions/{sid}/what-if")
    def what_if(sid: str, who: str = Depends(identity)):
        return guard(svc.what_if, who, sid)

    @app.post("/api/definitions/{sid}/{what}")
    def decide(sid: str, what: str, who: str = Depends(identity)):
        return guard(svc.decide_definition, who, sid, what)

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
        return guard(svc.load_webhook, dict(request.headers), await request.body())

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
    def revoke_key(key_id: int, who: str = Depends(identity)):
        guard(svc.revoke_key, who, key_id)

    @app.get("/api/webhooks")
    def webhooks(who: str = Depends(identity)):
        guard(svc._require, who, "webhooks.manage")
        return svc.webhook_subscriptions()

    @app.post("/api/webhooks", status_code=201)
    def add_webhook(body: dict = Body(...), who: str = Depends(identity)):
        return guard(svc.subscribe_webhook, who, body.get("url"), body.get("events"))

    @app.delete("/api/webhooks/{sub_id}", status_code=204)
    def remove_webhook(sub_id: int, who: str = Depends(identity)):
        guard(svc.unsubscribe_webhook, who, sub_id)

    @app.get("/api/export/{what}.csv")
    def export(what: str, who: str = Depends(identity)):
        return PlainTextResponse(guard(svc.export_csv, who, what), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="{what}.csv"'})

    @app.post("/api/worker/run")
    def worker(who: str = Depends(identity)):
        read(who)
        return svc.jobs.run_due()

    @app.get("/api/jobs")
    def jobs(who: str = Depends(identity)):
        read(who)
        return svc.jobs.list(limit=200)

    @app.get("/api/errors")
    def errors(who: str = Depends(identity)):
        read(who)
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, who: str = Depends(identity)):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "Use retry or drop.")
        guard(svc.error_action, who, job_id, what)
        return svc.jobs.get(job_id)

    @app.get("/api/settings")
    def settings(who: str = Depends(identity)):
        read(who)
        return svc.settings()

    @app.put("/api/settings/{k}")
    def setting(k: str, body: dict = Body(...), who: str = Depends(identity)):
        guard(svc.update_setting, who, k, body.get("value"))
        return {"key": k, "value": svc.settings()[k]}

    @app.get("/api/audit")
    def audit(who: str = Depends(identity)):
        read(who)
        return {"entries": svc.audit.entries(limit=200), "verify": svc.audit.verify()}

    @app.get("/api/logs")
    def logs(who: str = Depends(identity)):
        read(who)
        return list(RECENT)

    @app.get("/api/health")
    def health():
        return {"ok": True, "jobs": svc.jobs.counts(), "audit": svc.audit.verify(), "schema": svc.s.schema_version(),
                "integrations": svc.integrations()}

    return app


def _service():
    from .platform.logs import setup
    from .platform.store import Store
    setup()
    return make_app(Service(Store(os.environ.get("QUARRY_DB", "var/quarry.db"))))


app = _service() if FastAPI and os.environ.get("QUARRY_SERVICE") == "1" else None
