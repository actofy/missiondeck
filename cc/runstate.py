"""One run's state per app, under a single setting key, and the one-flight run framework market and search share.

Saving for a named app keeps every other app's last result. `claim` takes the single flight, `run_steps` walks the steps on a background
connection, `start_thread` starts the run.
"""
import json
import threading
from datetime import timedelta

from cc import config, db

STALE_S = 2 * 3600  # a run that says "running" for longer than this died with its process


def all_(conn, key: str) -> dict[str, dict]:
    raw = json.loads(db.get_setting(conn, key) or "{}")
    if not isinstance(raw, dict) or not raw:
        return {}
    if all(isinstance(v, dict) and "state" in v for v in raw.values()):
        return {k: dict(v) for k, v in raw.items()}
    return {}


def one(conn, key: str, app: str | None = None) -> dict:
    """This app's state. With no app, the only stored state (the tests and a single-app install)."""
    runs = all_(conn, key)
    if app is not None:
        return runs.get(app, {})
    if len(runs) == 1:
        return next(iter(runs.values()))
    live = [s for s in runs.values() if s.get("state") == "running"]
    return live[0] if len(live) == 1 else {}


def patch(conn, key: str, app: str, **fields) -> None:
    runs = all_(conn, key)
    runs[app] = {**runs.get(app, {}), **fields}
    db.set_setting(conn, key, json.dumps(runs))


def any_running(conn, key: str, is_running) -> bool:
    return any(is_running(s) for s in all_(conn, key).values())


def running(state: dict) -> bool:
    """Whether a run is going: its state says so and it started less than STALE_S ago."""
    started = state.get("started_at")
    return state.get("state") == "running" and bool(started) and started > db.iso(db.utcnow() - timedelta(seconds=STALE_S))


def claim(conn, key: str, app: str, first_step: str, declined: type[Exception]) -> None:
    """Take the single flight: refuses (with `declined`) while the stop switch is on or a run is going."""
    if db.get_setting(conn, "stop") == "1":
        raise declined("The stop switch is on, so no run was started.")
    with db.tx(conn):
        if any_running(conn, key, running):
            raise declined("A run is already going.")
        patch(conn, key, app, state="running", step=first_step, started_at=db.iso(), spent_usd=0.0, note=None, finished_at=None)


def run_steps(conn, key: str, app: str, steps: dict, on_step) -> dict:
    """Run `steps` ({name: fn(conn, app)}) in order and record the state. Stops between steps when the stop switch goes on.
    `on_step(name, out)` may return `(state, note)` (state None keeps the current one) to stop or to leave a note; a step that raises ends the run as stopped."""
    out, state, note = {}, "idle", None
    try:
        for step, fn in steps.items():
            if db.get_setting(conn, "stop") == "1":
                state, note = "stopped", "The stop switch was turned on."
                break
            patch(conn, key, app, step=step)
            out[step] = fn(conn, app)
            if got := on_step(step, out):
                state, note = got[0] or state, got[1]
    except Exception as e:  # the thread must not die silently: the owner sees the reason on the screen
        state, note = "stopped", f"{type(e).__name__}: {config.redact(str(e))[:200]}"
    patch(conn, key, app, state=state, step=None, finished_at=db.iso(), note=note)
    return {"state": state, "note": note, **out}


def start_thread(name: str, run, app: str) -> dict:
    """Start `run(app, True)` (an already claimed run) in a daemon thread and answer at once."""
    threading.Thread(target=run, args=(app, True), daemon=True, name=name).start()
    return {"ok": True, "state": "running"}
