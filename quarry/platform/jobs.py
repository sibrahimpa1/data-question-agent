"""Background jobs. Enqueue with an idempotency key and the same work is never queued twice.
A worker runs due jobs; a failure is retried with exponential backoff until max_attempts, then it
is parked as dead for a person to retry or drop from the admin view. Errors that can't succeed
on retry (bad input, permission) raise Permanent and go straight to dead.

A job is claimed under a lease. If the process dies while running it, the lease runs out and the next worker
takes the job again, so work is done at least once; handlers write by key, which makes doing it twice harmless.
A worker that lost its lease can't record a result over the one that took over."""
import json
import logging
import traceback

log = logging.getLogger("jobs")


class Permanent(Exception):
    """Retrying won't help."""


class Jobs:
    def __init__(self, store, audit=None, base_delay=30.0, lease=300.0):
        self.s, self.audit, self.base_delay, self.lease, self.handlers = store, audit, base_delay, lease, {}
        self.on_dead = None  # called with (job, error) when a job is parked

    def handler(self, kind):
        def wrap(fn):
            self.handlers[kind] = fn
            return fn
        return wrap

    def enqueue(self, kind, payload, key=None, max_attempts=4, delay=0.0):
        now = self.s.clock()
        with self.s.tx():
            if key:
                row = self.s.x("SELECT id, status FROM jobs WHERE idempotency_key=?", (key,)).fetchone()
                if row:
                    return {"id": row["id"], "status": row["status"], "duplicate": True}
            cur = self.s.x("INSERT INTO jobs (kind, payload, idempotency_key, status, max_attempts, run_after, created_at) VALUES (?,?,?,?,?,?,?)",
                           (kind, json.dumps(payload), key, "queued", max_attempts, now + delay, now))
            return {"id": cur.lastrowid, "status": "queued", "duplicate": False}

    def get(self, job_id):
        r = self.s.x("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return None if r is None else self._row(r)

    def _row(self, r):
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        d["result"] = json.loads(d["result"]) if d["result"] else None
        return d

    def list(self, status=None, limit=200):
        q, a = "SELECT * FROM jobs", []
        if status:
            q, a = q + " WHERE status=?", [status]
        return [self._row(r) for r in self.s.x(q + " ORDER BY id DESC LIMIT ?", a + [limit]).fetchall()]

    def counts(self):
        return {r[0]: r[1] for r in self.s.x("SELECT status, COUNT(*) FROM jobs GROUP BY status")}

    def run_due(self, limit=100, only=None):
        """Run every job that is due now, or just job `only`. Returns what happened, for logs and tests."""
        done = []
        for _ in range(1 if only else limit):
            job = self._claim(only)
            if job is None:
                break
            done.append(self._run(job))
        return done

    def _claim(self, only=None):
        now = self.s.clock()
        due = "((status IN ('queued','retry') AND run_after<=?) OR (status='running' AND COALESCE(lease_until,0)<?))"
        with self.s.tx():
            while True:
                r = self.s.x(f"SELECT * FROM jobs WHERE {due}" + (" AND id=?" if only else "") + " ORDER BY run_after, id LIMIT 1",
                             (now, now, only) if only else (now, now)).fetchone()
                if r is None:
                    return None
                if r["status"] == "running" and r["attempts"] >= r["max_attempts"]:   # it keeps taking its worker down
                    self._finish(self._row(r), "dead", "the worker stopped while running this job")
                    continue
                self.s.x("UPDATE jobs SET status='running', attempts=attempts+1, lease_until=? WHERE id=?", (now + self.lease, r["id"]))
                return self._row(self.s.x("SELECT * FROM jobs WHERE id=?", (r["id"],)).fetchone())

    def _finish(self, job, status, error):
        """Record a failure, unless another worker has taken the job over since."""
        delay = self.base_delay * (2 ** (job["attempts"] - 1))
        with self.s.tx():
            if self.s.x("UPDATE jobs SET status=?, last_error=?, run_after=? WHERE id=? AND status='running' AND attempts=?",
                        (status, error, self.s.clock() + delay, job["id"], job["attempts"])).rowcount != 1:
                return False
            if status == "dead" and self.audit:
                self.audit.record("system", "job.dead", f"job:{job['id']}", {"kind": job["kind"], "error": error.split(": ", 1)[-1]})
        return True

    def _run(self, job):
        fn = self.handlers.get(job["kind"])
        ctx = {"job": job["id"], "kind": job["kind"], "attempt": job["attempts"]}
        try:
            if fn is None:
                raise Permanent(f"no handler for {job['kind']}")
            result = fn(job["payload"], job)
            if self.s.x("UPDATE jobs SET status='done', result=?, last_error=NULL, finished_at=? WHERE id=? AND status='running' AND attempts=?",
                        (json.dumps(result), self.s.clock(), job["id"], job["attempts"])).rowcount != 1:
                log.warning("job lease lost", extra={"ctx": ctx})
                return {"id": job["id"], "status": "lost"}
            log.info("job done", extra={"ctx": ctx})
            return {"id": job["id"], "status": "done"}
        except Exception as e:  # noqa: BLE001 - every failure is recorded on the job
            status = "dead" if isinstance(e, Permanent) or job["attempts"] >= job["max_attempts"] else "retry"
            if not self._finish(job, status, f"{type(e).__name__}: {e}"):
                return {"id": job["id"], "status": "lost"}
            log.warning("job failed", extra={"ctx": dict(ctx, status=status, error=str(e))})
            if status == "dead" and self.on_dead:
                self.on_dead(job, f"{type(e).__name__}: {e}")
            if not isinstance(e, (Permanent, ConnectionError, TimeoutError, RuntimeError, ValueError, KeyError)):
                log.debug(traceback.format_exc())
            return {"id": job["id"], "status": status, "error": str(e)}

    def reopen(self, job_id):
        """Someone asks again for work that was given up on or dropped: it gets a fresh set of attempts."""
        return self.s.x("UPDATE jobs SET status='queued', run_after=?, attempts=0, finished_at=NULL WHERE id=? AND status IN ('dead','dropped')",
                        (self.s.clock(), job_id)).rowcount == 1

    def retry(self, job_id, actor="system"):
        if self.s.x("UPDATE jobs SET status='queued', run_after=?, attempts=0 WHERE id=? AND status='dead'", (self.s.clock(), job_id)).rowcount != 1:
            raise KeyError(job_id)
        if self.audit:
            self.audit.record(actor, "job.retry", f"job:{job_id}")

    def drop(self, job_id, actor="system"):
        if self.s.x("UPDATE jobs SET status='dropped', finished_at=? WHERE id=? AND status IN ('dead','queued','retry')", (self.s.clock(), job_id)).rowcount != 1:
            raise KeyError(job_id)
        if self.audit:
            self.audit.record(actor, "job.drop", f"job:{job_id}")
