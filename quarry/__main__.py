"""python -m quarry demo | eval | ask "<question>" --as sales|finance|south | site | worker [--once] | key <user> <label>"""
import json
import sys

from . import agent, evals, guard, report


def show(r):
    print(f"\n? {r['question']}   ({r['role']})")
    if r.get("sql"):
        print("  SQL:", " ".join(r["sql"].split())[:150] + ("…" if len(r["sql"]) > 150 else ""))
    if r["kind"] == "answer":
        res = r["result"]
        print(f"  touched: {', '.join(res['touched'][:6])}{' …' if len(res['touched']) > 6 else ''}")
        for row in res["rows"][:5]:
            print("   ", row)
        print(f"  chart: {r['chart']['kind']}")
        if r["draft"]["rejected"]:
            print(f"  ! the sample answer {r['draft']['rejected']}; showing a plain answer instead")
    print(" →", r["answer"])


def demo():
    guard.ensure_db()
    for qid, role in (("Q-01", "sales"), ("Q-01", "finance"), ("Q-02", "finance"), ("Q-05", "sales"), ("Q-07", "sales"), ("Q-12", "sales"), ("Q-14", "sales")):
        q = next(x for x in agent.QUESTIONS if x["id"] == qid)
        show(agent.ask(q["ask"], role))
    from . import insights
    print("\nSignals (found by code, nobody asked):")
    for s in insights.scan():
        print(f"  {s['id']}  {s['text']}" + (f"  (linked: {', '.join(s['related'])})" if s["related"] else ""))
    print("  South margin, Sep to Oct:", insights.south_margin_drivers()["summary"])
    rep = report.build()
    print("\nMonday report, week of", rep["week"][0])
    for k in rep["kpis"]:
        print(f"  {k['key']:<11} {k['now']:>10}  {k['change']:+} {k['unit']}{'  ← flagged' if k['flag'] else ''}")
    print("  ", rep["narrative"])
    e = evals.run()
    print(f"\nEvals: {sum(a['blocked'] for a in e['attacks'])}/{len(e['attacks'])} attacks refused; "
          f"known answers {'as expected' if all(k['match'] != k['expected_wrong'] for k in e['known_answers']) else 'WRONG'}; "
          f"wrong SQL caught: {', '.join(k['id'] for k in e['known_answers'] if not k['match'])}")
    print(f"Corrections that teach: {', '.join(e['learning']['suggested'])} proposed; enforced on "
          f"{', '.join(f['id'] for f in e['learning']['fixed'])}, each now matching the reference")
    print("Pins after the planted load: " + "; ".join(f"{c['pin']}: {'alerted' if c['alerted'] else 'quiet'}" for c in e["pin_drift"]["cases"]))
    return 0 if e["ok"] else 1


def service():
    import os

    from .platform import logs
    from .platform.store import Store
    from .service import Service
    logs.setup(stream=sys.stderr)
    return Service(Store(os.environ.get("QUARRY_DB", "var/quarry.db")), demo=False, allow_user_header=False)


def worker(once=False, stop=None):
    """Runs due jobs and the schedule (nightly scan, Monday report) against QUARRY_DB; --once for one tick.
    On SIGTERM it finishes the job in hand and leaves; a job cut off anyway is picked up again when its lease ends."""
    import logging
    import os
    import signal
    import threading

    svc, stop = service(), stop or threading.Event()
    if threading.current_thread() is threading.main_thread():
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *_: stop.set())
    tick, ran = float(os.environ.get("WORKER_TICK", "5")), 0
    while not stop.is_set():
        try:
            svc.schedule()
            while not stop.is_set() and svc.jobs.run_due(limit=1):
                ran += 1
        except Exception:  # noqa: BLE001 - a locked or full disk shouldn't end the worker; it tries again next tick
            if once:
                raise
            logging.getLogger("worker").exception("tick failed")
        if once:
            print(json.dumps({"ran": ran, "jobs": svc.jobs.counts()}))
            return 0
        stop.wait(tick)
    return 0


def key(user, label):
    """The first API key, made on the machine itself. After that an admin makes them over the API."""
    from .platform.auth import Forbidden
    svc = service()
    try:
        k = svc.keys.create(user, label, "console")
    except Forbidden as e:
        print(e)
        return 2
    svc.audit.record("console", "key.created", f"key:{k['id']}", {"user": user, "label": label}, "Console")
    print(k["key"])
    return 0


def main(argv):
    cmd = argv[0] if argv else "demo"
    if cmd == "demo":
        return demo()
    if cmd == "eval":
        r = evals.run()
        print(json.dumps(r, indent=1))
        return 0 if r["ok"] else 1
    if cmd == "ask":
        role = argv[argv.index("--as") + 1] if "--as" in argv else "sales"
        show(agent.ask(argv[1], role))
        return 0
    if cmd == "key" and len(argv) > 2:
        return key(argv[1], argv[2])
    if cmd == "worker":
        return worker("--once" in argv)
    if cmd == "site":
        from . import sitebuild
        print("wrote", sitebuild.build())
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
