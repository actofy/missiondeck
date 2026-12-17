"""`cc worker`: one always-on process that runs jobs within seconds. The 15-minute tick is the fallback when it is off."""
import fcntl
import os
import signal
import threading
import time

from cc import config, db, jobs, logs, missions, registry

LOOP_S = 2.0
GRACE_S = 20.0  # after SIGTERM, how long the step in hand may keep going before it is marked interrupted


def stop_agents(log=None) -> None:
    """Kill any coding agent this process started and record what it cost. `agent.stop_all(record=True)` is built by the agent stream; until it exists this does nothing."""
    try:
        from cc import agent
        fn = getattr(agent, "stop_all", None)
        if fn:
            fn(record=True)
    except Exception as e:  # noqa: BLE001 - shutting down must finish
        (log or print)(f"{db.iso()} stop_all failed: {type(e).__name__}")


def shutdown(grace: float | None = None, *, exit_fn=os._exit, done: threading.Event | None = None) -> None:
    """SIGTERM arrived. No more claims. If a step is running, give it `grace` seconds; then mark it interrupted (requeued with no try used, or paused
    for the owner's look if it publishes), stop the agents, clear the beat and leave. `done` is set by the loop when it has already ended."""
    jobs.STOPPING.set()
    grace = GRACE_S if grace is None else grace
    deadline = time.monotonic() + grace
    while jobs._ACTIVE and time.monotonic() < deadline and not (done and done.is_set()):
        time.sleep(0.05)
    active = list(jobs._ACTIVE.values())
    if active:
        try:
            with db.connect() as c:
                for a in active:  # every lane's step in hand
                    jobs.interrupt(c, a["id"], a.get("lease"))
                db.set_setting(c, "worker.heartbeat", "")
                db.set_setting(c, "worker.job", "")
        except Exception as e:  # noqa: BLE001
            print(f"{db.iso()} interrupt failed: {type(e).__name__}", flush=True)
        stop_agents()
        exit_fn(0)


def loop_once(conn) -> list[dict]:
    """One pass: beat, then (unless stop is on) watchdog, advance running missions, run one due job."""
    from cc import alerts, cli
    db.set_setting(conn, "worker.heartbeat", db.iso())
    db.set_setting(conn, "worker.last_beat", db.iso())  # never cleared: how long the worker has been silent
    cli._guard("alerts", lambda: alerts.worker_beat(conn))
    if db.get_setting(conn, "stop") == "1":
        db.set_setting(conn, "worker.job", "")
        return []
    now = db.utcnow()
    from cc import workflow
    if (db.get_setting(conn, "release_checks.minute") or "") != db.iso(now)[:16]:
        workflow.maintenance(conn,cli._guard)
        db.set_setting(conn, "release_checks.minute", db.iso(now)[:16])
    cli._guard("workflow events", lambda: workflow.dispatch(conn))
    cli._guard("watchdog", lambda: jobs.watchdog(conn, now))
    cli._guard("slots", lambda: missions.resume_waiting(conn))
    cli._guard("self-clearing pauses", lambda: missions.resume_clearing(conn))  # REVIEW R20
    for m in missions.list_running(conn):
        cli._guard(f"mission {m['id']}", lambda: missions.advance(conn, m["id"], now.date()))
    due = jobs.candidates(conn, db.iso(now), 1)
    db.set_setting(conn, "worker.job", due[0]["id"] if due else "")
    done = cli._guard("jobs", lambda: jobs.run_due(conn, limit=1, lane="short")) or []
    for r in done:
        if r["status"] in ("failed", "paused"):
            cli._log("jobs", f"{r['id']} {r['type']}: {r['status']} ({r['error']})")
    if done:
        db.set_setting(conn, "worker.job", "")
    return done


def long_lane(stop: list, every: float = LOOP_S) -> None:
    """The second lane (REVIEW R11): its own thread and connection, taking only the long steps (the agent, renders, paid scrapes), so a 90-minute
    agent run does not hold a short step behind it. Ends when `stop` is set (the main loop's stop list)."""
    with db.connect() as conn:
        while not stop and not jobs.STOPPING.is_set():
            try:
                if db.get_setting(conn, "stop") != "1":
                    jobs.run_due(conn, limit=1, lane="long")
            except Exception as e:  # noqa: BLE001 - the lane must outlive one bad pass
                print(f"{db.iso()} long lane pass failed: {type(e).__name__}: {e}\n{logs.trace(e)}", flush=True)
            time.sleep(every)


def run(every: float = LOOP_S) -> None:
    from cc import cli
    path = cli._data_dir() / "worker.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another worker is running: nothing to do", flush=True)
            return
        jobs.WHO = "worker"
        jobs.EXIT_ON_CEILING = True  # a step past its ceiling means this process cannot be trusted: it ends and launchd starts a fresh one
        stop, done = [], threading.Event()

        def on_signal(*_):
            if not stop:
                stop.append(1)
                threading.Thread(target=shutdown, kwargs={"done": done, "grace": float(config.cfg().get("worker_grace_s", GRACE_S))}, daemon=True).start()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, on_signal)
        with db.connect() as conn:
            db.init_db(conn)
            registry.load(cli._log)
            print(f"{db.iso()} worker started", flush=True)
            lane = threading.Thread(target=long_lane, args=(stop, every), daemon=True, name="long-lane")
            lane.start()
            while not stop:
                try:
                    loop_once(conn)
                except Exception as e:  # noqa: BLE001 - the loop must outlive one bad pass
                    print(f"{db.iso()} worker pass failed: {type(e).__name__}: {e}\n{logs.trace(e)}", flush=True)
                time.sleep(every)
            done.set()
            db.set_setting(conn, "worker.heartbeat", "")
            db.set_setting(conn, "worker.job", "")
            stop_agents()
