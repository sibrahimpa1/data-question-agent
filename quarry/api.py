"""The service API (FastAPI). X-User stands in for your SSO.

    pip install "fastapi<0.130" "uvicorn<0.40"
    QUARRY_SERVICE=1 QUARRY_DB=var/quarry.db uvicorn quarry.api:app --port 8000

    POST /api/ask                         {"question": ...}: answered through the guard, as the asker's role
    GET  /api/answers                     what was asked, by whom, and how it ended
    POST /api/subscriptions               {"channel": "slack"|"email", "target": ...}: signal alerts
    POST /api/signals/scan                queue the signal scan for a month (alerts follow as jobs)
    POST /api/report/send                 build the Monday report and deliver it per recipient
    POST /api/schema/sync                 list the warehouse's columns; new ones are quarantined
    GET  /api/schema/columns              new columns and how each was classified
    PUT  /api/schema/columns/{table.col}  {"class": "allowed"|"finance"|"pii"}
    GET  /api/jobs, /api/errors, /api/audit, /api/logs, /api/health
    POST /api/errors/{job}/retry|drop, PUT /api/settings/{key}, POST /api/worker/run
"""
from __future__ import annotations

import os
import time

try:
    from fastapi import Body, FastAPI, Header, HTTPException
except ImportError:  # pragma: no cover
    FastAPI = None

from .platform.auth import Forbidden
from .service import Service


def make_app(svc=None, today=lambda: time.strftime("%Y-%m-%d")):
    from .platform.logs import RECENT

    svc = svc or Service()
    app = FastAPI(title="Quarry", version="2.0")

    def guard(fn, *a):
        try:
            return fn(*a)
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")
        except ValueError as e:
            raise HTTPException(409, str(e))

    def read(who):
        guard(svc.roles.require, who, "read")

    @app.post("/api/ask")
    def ask(body: dict = Body(...), x_user: str = Header(...)):
        job = guard(svc.ask, x_user, body.get("question", ""), today())
        svc.jobs.run_due()
        rec = svc.s.get("answers", svc.jobs.get(job["id"])["payload"]["key"])
        return {"job": job, "answer": rec}

    @app.get("/api/answers")
    def answers(x_user: str = Header(...)):
        read(x_user)
        return svc.s.list("answers", limit=200)

    @app.post("/api/subscriptions")
    def subscribe(body: dict = Body(...), x_user: str = Header(...)):
        guard(svc.subscribe, x_user, body.get("channel"), body.get("target"))
        return {"ok": True}

    @app.post("/api/signals/scan", status_code=202)
    def scan(body: dict = Body(...), x_user: str = Header(...)):
        return guard(svc.scan, x_user, body.get("month", today()[:7]))

    @app.post("/api/report/send", status_code=202)
    def send_report(x_user: str = Header(...)):
        return guard(svc.send_report, x_user)

    @app.post("/api/schema/sync", status_code=202)
    def sync(x_user: str = Header(...)):
        return guard(svc.sync_schema, x_user, today())

    @app.get("/api/schema/columns")
    def columns(x_user: str = Header(...)):
        read(x_user)
        return svc.s.list("columns", limit=1000)

    @app.put("/api/schema/columns/{column}")
    def classify(column: str, body: dict = Body(...), x_user: str = Header(...)):
        guard(svc.classify, x_user, column, body.get("class"))
        return svc.s.get("columns", column)

    @app.post("/api/worker/run")
    def worker(x_user: str = Header(...)):
        read(x_user)
        return svc.jobs.run_due()

    @app.get("/api/jobs")
    def jobs(x_user: str = Header(...)):
        read(x_user)
        return svc.jobs.list(limit=200)

    @app.get("/api/errors")
    def errors(x_user: str = Header(...)):
        read(x_user)
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, x_user: str = Header(...)):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "Use retry or drop.")
        guard(svc.error_action, x_user, job_id, what)
        return svc.jobs.get(job_id)

    @app.put("/api/settings/{k}")
    def setting(k: str, body: dict = Body(...), x_user: str = Header(...)):
        guard(svc.update_setting, x_user, k, body.get("value"))
        return {"key": k, "value": svc.s.setting(k)}

    @app.get("/api/audit")
    def audit(x_user: str = Header(...)):
        read(x_user)
        return {"entries": svc.audit.entries(limit=200), "verify": svc.audit.verify()}

    @app.get("/api/logs")
    def logs(x_user: str = Header(...)):
        read(x_user)
        return list(RECENT)

    @app.get("/api/health")
    def health():
        return {"ok": True, "jobs": svc.jobs.counts(), "audit": svc.audit.verify(), "integrations": svc.integrations()}

    return app


def _service():
    from .platform.logs import setup
    from .platform.store import Store
    setup()
    return make_app(Service(Store(os.environ.get("QUARRY_DB", "var/quarry.db"))))


app = _service() if FastAPI and os.environ.get("QUARRY_SERVICE") == "1" else None
