"""cc init-db | status | serve | tick | collect | posts | import | scoreboard | brain | ask | stop | schedule

`cc tick` is the one thing the timer runs every 15 minutes: heartbeat, due collections, mission days, due jobs,
the morning round and the weekly work and whatever else `cc schedule list` says is due now, and today.md. Each stage is isolated: one failing stage is logged and the next one runs."""
import argparse
import fcntl
import importlib
import json
import os
import subprocess
import sys
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import httpx

from cc import config, db, envpath, logs, registry


class _Lazy:
    """A module imported on first use. `cc.cli` must import with only config, db and registry, so one broken optional module (a half-saved
    gmail.py) cannot stop the tick, the worker or the web: it breaks only the command that needs it. Reads and `setattr` go to the real module."""

    def __init__(self, name: str):
        object.__setattr__(self, "_name", name)

    def _mod(self):
        return importlib.import_module(object.__getattribute__(self, "_name"))

    def __getattr__(self, attr):
        return getattr(self._mod(), attr)

    def __setattr__(self, attr, value):
        setattr(self._mod(), attr, value)

    @property
    def __dict__(self):  # pytest's monkeypatch reads and restores the old value through the object's __dict__: that is the module's
        return self._mod().__dict__


pricing, ask, brain, collect, editing, facebook, fetcher, gmail, hydrate, jobs, judge, llm, market, missions, outreach, parts, postreport, posts, \
    reels, schedule, search, state, stores, youtube = (_Lazy(f"cc.{n}") for n in (
        "pricing", "ask", "brain", "collect", "editing", "facebook", "fetcher", "gmail", "hydrate", "jobs", "judge", "llm", "market", "missions",
        "outreach", "parts", "postreport", "posts", "reels", "schedule", "search", "state", "stores", "youtube"))
templates = _Lazy("cc.templates")
growth = _Lazy("cc.growth")
covers = _Lazy("cc.covers")
openai_api = _Lazy("cc.openai_api")

LANGFUSE_HEALTH = "http://localhost:3300/api/public/health"
TABLES = ("metric_daily", "fact", "mission", "mission_lock", "job", "asset", "post", "spend", "setting", "market_item", "market_pattern", "market_event",
          "search_page", "search_answer", "search_event", "rule", "app_account", "outreach_idea", "outreach_person", "outreach_touch", "outreach_event")
MIN_DAYS = 3                      # a collection always re-reads at least this many days
WEEKLY_MISSIONS = (("retro.weekly", "Weekly review of the system", "Standing weekly review of predictions against results, declines and holds."),
                   ("scout.weekly", "Weekly AI radar", "Standing weekly search for AI improvements that fit this system's weak points."))
def _plain() -> dict:
    return {llm.CapExceeded: "the monthly model budget is used up", llm.Stopped: "the stop switch is on", llm.PromptUnavailable: "a prompt could not be loaded",
            llm.EmptyReply: "Claude returned an empty reply", llm.InvalidReply: "Claude returned an invalid reply",
            llm.Truncated: "the model reached a limit before finishing", llm.Refused: "the model declined the request"}


def _langfuse_up() -> bool:
    try:
        return httpx.get(LANGFUSE_HEALTH, timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def init_db_cmd() -> None:
    with db.connect() as conn:
        db.init_db(conn)
    print(f"database ready at {config.db_path()}")


def status_cmd() -> None:
    with db.connect() as conn:
        db.init_db(conn)
        for t in TABLES:
            print(f"{t:14} {conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]}")
        for provider, cap in pricing.caps(conn).items():
            print(f"spend {provider}: ${db.month_spend(conn, provider):.2f} of ${cap} this month")
        print(f"stop switch    {'ON' if db.get_setting(conn, 'stop') == '1' else 'off'}")
        from cc import backup, migrate
        print(f"migrations     {len(migrate.pending(conn))} pending (latest {migrate.latest()})")
        age = backup.age_hours(conn)
        print(f"last backup    {'never' if age is None else f'{age:.1f} h ago'}")
        print(f"release        {db.get_setting(conn, 'release.revision') or 'not set'}")
    print(f"drive mounted  {'yes' if config.drive_available() else 'no'}")
    print(f"langfuse       {'reachable' if _langfuse_up() else 'not reachable'}")


WEB_LABEL = "ai.missiondeck.web"


def serve_cmd(reload: bool = False) -> None:
    import uvicorn
    cfg = config.cfg()
    # A page keeps the live stream (/api/v1/stream) open for as long as it is shown, and uvicorn waits for open responses before it stops:
    # without a limit, a stop or a reload hangs until every page is closed.
    kw = dict(host=cfg["host"], port=cfg["port"], log_level="warning", timeout_graceful_shutdown=3)
    if reload:
        # uvicorn only reloads an import string, and create_app is a factory
        uvicorn.run("cc.web:create_app", factory=True, reload=True, reload_dirs=[str(config.ROOT / "cc")], **kw)
        return
    from cc.web import create_app
    uvicorn.run(create_app(), **kw)


def restart_cmd() -> None:
    """Kick the launchd web job when it is loaded. Otherwise say how to restart. Does not install or load the job."""
    target = f"gui/{os.getuid()}/{WEB_LABEL}"
    try:
        probe = subprocess.run(["launchctl", "print", target], capture_output=True, text=True)
    except FileNotFoundError:  # no launchd here: the app runs in its container
        print("No launchd here. The app runs in its container: restart it with ops/container/live.sh restart")
        return
    if probe.returncode == 0:
        kick = subprocess.run(["launchctl", "kickstart", "-k", target], capture_output=True, text=True)
        if kick.returncode:
            print("could not restart the web job: " + (kick.stderr or kick.stdout).strip())
            return
        print(f"restarted {target}")
        return
    print("The web job is not loaded, so it was not restarted.")
    print(f"If you start it with launchd later: launchctl kickstart -k {target}")
    print("If you started it by hand, stop that process and run: cc serve")


# ---- tick -------------------------------------------------------------------------------------------------------

def _data_dir() -> Path:
    return config.db_path().parent


def _log(stage: str, message: str) -> None:
    """One line in data/logs/tick.log, with the stage name and time. Secrets are removed."""
    path = _data_dir() / "logs" / "tick.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(f"{db.iso()} [{stage}] {config.redact(message)}\n")


def _guard(stage: str, fn: Callable):
    """Run one piece of work. An error goes to the log and is not raised, so the next piece still runs."""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - a stage must never stop the next one
        _log(stage, _plain().get(type(e)) or f"{type(e).__name__}: {e}")


STUCK_TICK_MIN = 90   # longer than the longest step ceiling (agent.code 90 min): a tick that has held the lock this long is stuck


@contextmanager
def _tick_lock():
    """Yields True when this process holds data/tick.lock, False when another tick does. Never waits. The holder writes `pid started_epoch` into the
    file; a holder older than STUCK_TICK_MIN minutes is stuck: it is sent SIGTERM and logged, and the next tick (15 min later) takes the lock."""
    import signal
    import time
    path = _data_dir() / "tick.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                f.seek(0)
                pid, started = (int(x) for x in f.read().split()[:2])
                if time.time() - started > STUCK_TICK_MIN * 60:
                    _log("tick", f"tick {pid} has held the lock for over {STUCK_TICK_MIN} min: stopping it")
                    os.kill(pid, signal.SIGTERM)
            except (ValueError, OSError):
                pass
            yield False
            return
        f.seek(0)
        f.truncate()
        f.write(f"{os.getpid()} {int(time.time())}\n")
        f.flush()
        yield True


def due_sources(conn, now: datetime) -> dict[str, int]:
    """Source -> days to read, for each source whose last good pull is older than its interval in config.yaml (or never happened).
    A machine that was off reads further back: whole days since the last pull, plus two. A source the owner switched off in Settings is never due."""
    out = {}
    for source in config.cfg().get("collect_every_hours", {}):
        if schedule.due(conn, f"collect.{source}", now):
            last = db.get_setting(conn, f"collect.{source}.last_ok")
            age = now - datetime.fromisoformat(last) if last else None
            out[source] = max(MIN_DAYS, age.days + 2 if age else 0)
    return out


def _start_system_mission(conn, app: str, template: str, title: str, why: str) -> None:
    """Raise a thinking-only system mission and start it by the standing rule; skipped while its lock from the last run is held."""
    card = templates.build_card(conn, app, templates.Draft(template=template, title=title, why=why).from_source("Weekly schedule", template))
    if missions.locked(conn, card.lock_keys):
        return
    mid = missions.propose(conn, app=app, card=card, critic={"by": "code", "reasons": []})
    missions.auto_approve(conn, mid, "weekly")
    missions.start(conn, mid)


def _weekly_work(conn, app: str, ids=None) -> None:
    """Score the reel tags, stage ad drafts for winners, start the two system missions: the ones in `ids` (the schedule says which are due). Each piece is isolated."""
    ids = schedule.WEEKLY_JOBS if ids is None else ids
    if "reels.score_tags" in ids:
        _guard(f"weekly {app} score_tags", lambda: reels.score_tags(conn, app))
    try:
        from cc import ads
    except ImportError:
        ads = None
    if ads and "ads.stage_winners" in ids:
        _guard(f"weekly {app} stage_winners", lambda: ads.stage_winners(conn, app))
    if search.configured(app):
        _guard(f"weekly {app} search notes", lambda: search.weekly_notes(conn, app))
    for template, title, why in WEEKLY_MISSIONS:
        if template in ids:
            _guard(f"weekly {app} {template}", lambda: _start_system_mission(conn, app, template, title, why))


def _pull(conn, app: str, source: str, days: int) -> None:
    if source == "posts":
        youtube.refresh_check(conn)
        out = posts.collect_posts(conn, app)
        db.set_setting(conn, "collect.posts.last_ok", db.iso())
        if out.get("stopped"):
            _log(f"collect {app} posts", out["stopped"])
        if out["errors"] or out["missing_secrets"]:
            _log(f"collect {app} posts", f"{out['errors']} of {out['posts']} posts failed; missing secrets {out['missing_secrets']}; {out['error_samples']}")
        return
    result = collect.run(conn, app, [source], days)[source]
    if result["error"]:
        _log(f"collect {app} {source}", result["error"])


def _write_today(conn) -> None:
    parts = [p for app in config.store_apps() if (p := _guard(f"brief {app}", lambda: brain.brief_md(conn, app)))]
    path = _data_dir() / "today.md"
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n\n".join(parts) + "\n")
    os.replace(tmp, path)


def _plan_week(conn, app: str) -> dict:
    """The weekly card planner. Nothing worth a card is a normal week, not an error: it leaves a plain line for the Settings page."""
    try:
        out = search.propose(conn, app)
    except search.Declined:
        db.set_setting(conn, "schedule.search.propose.note", "No gap worth a card this week")
        return {"cards": [], "held": [], "usd": 0.0}
    db.set_setting(conn, "schedule.search.propose.note", "")
    return out


def _agent_fetch(conn, app: str) -> None:
    """The weekly agent fetch (off until the owner switches it on): each standing topic once, each with its own maximum. One that fails never stops the next."""
    for topic in fetcher.TOPICS:
        _guard(f"stores.agent_fetch {app} {topic}", lambda t=topic: fetcher.run_topic(conn, app, t))


FREE_READS = ("stores.refresh",)   # free and harmless to repeat: marked done only after they succeed (REVIEW R14)
RETRY_AFTER_MIN = 30               # a free read that failed is tried once more this long afterwards, then the period is given up


def _scheduled_runs(conn, now: datetime) -> None:
    """The jobs the owner switches on in Settings: the market run, the judge's exam, the search run and the card planner. A job that buys is marked
    BEFORE it starts, so a crash cannot repeat paid calls in the same period. A free read is marked after it succeeds; if it fails it is tried once more
    RETRY_AFTER_MIN minutes later, and the period is only then given up. Each is isolated; the model cap and the stop switch are enforced by the calls."""
    for job_id, configured, run in (("market.run", market.configured, lambda app: market.run(app)),
                                    ("judge.exam", market.configured, lambda app: judge.exam(conn, app, None, schedule.EXAM_PAIRS, schedule.EXAM_MAX_USD)),
                                    ("search.run", search.configured, lambda app: search.run(app)),
                                    ("search.propose", search.configured, lambda app: _plan_week(conn, app)),
                                    ("outreach.scout", outreach.configured, lambda app: outreach.scout(conn, app)),
                                    ("stores.refresh", stores.configured, lambda app: stores.start_refresh(app, sync=True)),
                                    ("stores.agent_fetch", stores.configured, lambda app: _agent_fetch(conn, app))):
        if not schedule.due(conn, job_id, now):
            continue
        free = job_id in FREE_READS
        failed_key = f"schedule.{job_id}.failed_at"
        if free:
            failed_at = db.get_setting(conn, failed_key)
            if failed_at and (now - datetime.fromisoformat(failed_at.replace("Z", "+00:00"))).total_seconds() < RETRY_AFTER_MIN * 60:
                continue  # the retry is not due yet
        else:
            schedule.mark(conn, job_id, now)
        ok = True
        for app in config.apps():
            if job_id in ("market.run", "judge.exam") and (why := growth.market_parked(conn, app)):
                _log(job_id, f"{app}: parked, {why}")  # REVIEW R94: no market or judge work until reels post daily and one number ties to installs
                continue
            if configured(app):
                out = _guard(f"{job_id} {app}", lambda a=app: run(a))
                ok = ok and out is not None and not (isinstance(out, dict) and out.get("ok") is False)
        if free:
            if ok or failed_at:  # success, or the second failure: either way this period is done
                schedule.mark(conn, job_id, now)
                db.set_setting(conn, failed_key, "")
                if not ok:
                    _log(job_id, f"failed twice, {RETRY_AFTER_MIN} min apart: this period is given up")
            else:
                db.set_setting(conn, failed_key, db.iso(now))
                _log(job_id, f"failed: trying once more in {RETRY_AFTER_MIN} min")
        print(f"{job_id} {'ran' if ok or not free else 'failed'}")


def _backup_if_due(conn, now: datetime) -> None:
    """The daily database backup (schedule entry backup.daily). It is free, so the stop switch does not hold it back."""
    from cc import backup
    if schedule.due(conn, "backup.daily", now):
        schedule.mark(conn, "backup.daily", now)
        r = backup.run(conn, now)
        print(f"backup: {len(r['ok'])} copy made" + (f", failed: {', '.join(r['failed'])}" if r["failed"] else ""))
        for folder, why in r["failed"].items():
            _log("backup", f"{folder}: {why}")


def _rotate_logs() -> None:
    """Every tick: a service log over 10 MB is rotated (5 kept), so none grows for a year (REVIEW R15)."""
    done = logs.rotate_all(_data_dir() / "logs")
    if done:
        print("logs rotated: " + ", ".join(done))


def _cleanup_if_due(conn, now: datetime) -> None:
    """The weekly cleanup (schedule entry cleanup.weekly): free, never deletes without a fresh backup (cc/cleanup.py)."""
    from cc import cleanup
    if schedule.due(conn, "cleanup.weekly", now):
        schedule.mark(conn, "cleanup.weekly", now)
        r = cleanup.run(conn, apply=True)
        print(f"cleanup: removed {r['removed']} of {r['would_remove']}" + (f" ({r['refused']})" if r["refused"] else ""))
        if r["refused"]:
            _log("cleanup", r["refused"])


def _run_tick(conn, now: datetime) -> None:
    _guard("backup", lambda: _backup_if_due(conn, now))
    _guard("cleanup", lambda: _cleanup_if_due(conn, now))
    _guard("log rotation", _rotate_logs)
    if db.get_setting(conn, "stop") == "1":
        print("stop switch is on: writing today.md only")
        _guard("today", lambda: _write_today(conn))
        return
    due = due_sources(conn, now)
    for app in config.store_apps():
        for source, days in due.items():
            _guard(f"collect {app} {source}", lambda: _pull(conn, app, source, days))
    print(f"collected: {', '.join(due) or 'nothing due'}")
    from cc import phase
    worker_on = phase.worker_state(conn, now)["on"]  # the worker runs jobs; this tick is only the fallback
    if not worker_on:
        from cc import workflow
        workflow.maintenance(conn,_guard)
        _guard("workflow events",lambda:workflow.dispatch(conn))
        _guard("slots", lambda: missions.resume_waiting(conn))
        _guard("self-clearing pauses", lambda: missions.resume_clearing(conn))  # REVIEW R20
        for m in missions.list_running(conn):
            _guard(f"mission {m['id']}", lambda: missions.advance(conn, m["id"], now.date()))
    failed = registry.load(_log) or {}
    db.set_setting(conn, "registry.failed", json.dumps(failed, sort_keys=True))  # a module that did not import: shown, not fatal
    done = [] if worker_on else _guard("jobs", lambda: jobs.run_due(conn)) or []
    for r in done:
        if r["status"] in ("failed", "paused"):
            _log("jobs", f"{r['id']} {r['type']}: {r['status']} ({r['error']})")
    print("worker is on: jobs left to it" if worker_on else f"{len(done)} job(s) processed")
    brain_jobs = [j for j in ("brain.morning", "brain.judge") if schedule.due(conn, j, now)]  # all asked before any is marked: they share a day
    for j in brain_jobs:
        schedule.mark(conn, j, now)  # before the paid calls, so a crash cannot repeat them in the same period
    for app in config.store_apps():
        if "brain.morning" in brain_jobs:
            _guard(f"brain {app} morning", lambda: brain.morning(conn, app))
        if "brain.judge" in brain_jobs:
            _guard(f"brain {app} judge", lambda: brain.judge_due(conn, app))
    if brain_jobs:
        print("morning round ran" if "brain.morning" in brain_jobs else "verdicts ran")
    if weekly := [j for j in schedule.WEEKLY_JOBS if schedule.due(conn, j, now)]:
        for j in weekly:
            schedule.mark(conn, j, now)  # before the work, so a crash cannot repeat the paid calls this week
        for app in config.store_apps():
            _weekly_work(conn, app, weekly)
        print("weekly work ran")
    _scheduled_runs(conn, now)
    from cc import inbox
    _guard("set aside old questions", lambda: inbox.set_aside_old_questions(conn))
    from cc import merge_watch
    _guard("merge watch", lambda: merge_watch.check_merged(conn))  # read only (gh pr view): a merged draft PR moves its card on
    _guard("growth", lambda: growth.tick(conn, now))
    _guard("today", lambda: _write_today(conn))
    from cc import alerts
    for app in config.store_apps():
        if "." not in app:
            _guard(f"alerts {app}", lambda a=app: alerts.tick_alerts(conn, a))
    _guard("daily digest", lambda: alerts.daily_digest(conn))
    # the dead-man ping is the last call of alerts.tick_alerts (alerts.ping "tick"), so it fires only after everything above ran


def _dry_run(conn, now: datetime) -> None:
    print("tick dry run: nothing is written or called")
    if db.get_setting(conn, "stop") == "1":
        print("stop switch is ON: a tick would write today.md and stop")
        return
    print(f"heartbeat: {'would be sent' if config.cfg().get('heartbeat_url') else 'not configured'}")
    due = due_sources(conn, now)
    for app in config.store_apps():
        print(f"{app}: would collect " + (", ".join(f"{s} ({d} days)" for s, d in due.items()) or "nothing") +
              "; not due: " + (", ".join(s for s in config.cfg().get("collect_every_hours", {}) if s not in due) or "none"))
    running = missions.list_running(conn)
    print(f"missions: would advance {len(running)} running mission(s)" + "".join(f"\n  {m['id']} {m['title']}" for m in running))
    registry.load(_log)
    queued = jobs.run_due(conn, dry_run=True)
    print(f"jobs: {len(queued)} due job(s)" + "".join(f"\n  {r['id']} {r['type']}: {r['status']}" for r in queued))
    print(f"schedules (times in {config.cfg()['timezone']}; the next start is \"now\" when the next tick would start the job):")
    print("\n".join("  " + line for line in schedule.table(conn, next(iter(config.apps())), now).splitlines()))
    print("today.md: would be written")


def tick_cmd(dry_run: bool = False) -> None:
    now = db.utcnow()
    jobs.EXIT_ON_CEILING = True  # a step past its ceiling means this process cannot be trusted: it exits and the next tick starts fresh
    with db.connect() as conn:
        db.init_db(conn)
        if dry_run:
            return _dry_run(conn, now)
        with _tick_lock() as held:
            if held:
                _run_tick(conn, now)
            else:
                print("another tick is running: skipped")


def timer_cmd() -> None:
    """The timer as a service (the container's tick service): `cc tick` in a fresh process now and then every tick_minutes, for as long as it
    runs. A fresh process each time, as launchd gave one: a tick that stops itself past a step's ceiling never stops the timer."""
    import time
    every = config.tick_minutes() * 60
    cmd = [sys.executable, "-c", "import sys; from cc.cli import main; sys.exit(main())", "tick"]
    while True:
        started = time.monotonic()
        code = subprocess.run(cmd).returncode
        if code:
            print(f"tick exited with {code}; the next one starts on time", flush=True)
        time.sleep(max(30.0, every - (time.monotonic() - started)))


def container_cmd(a) -> None:
    """`cc container mounts`: the folders and files the container mounts from this computer, read from the settings (cc/container.py)."""
    from cc import container
    print(container.lines(container.mounts()))


def migrate_cmd(dry_run: bool = False) -> int:
    from cc import migrate
    return migrate.run_cmd(dry_run)


def pg_cmd(a) -> int:
    """`cc pg migrate` applies the Postgres engine schema. With no CC_PG_DSN it lists the files and writes nothing."""
    from cc.pg import migrate
    names = migrate(dry_run=a.dry_run)
    print("\n".join(names) if names else "nothing pending")
    return 0


def proof_cmd() -> int:
    """Run the engine proof tests. They use stand-ins and Temporal's time-skipping server."""
    import pytest
    return pytest.main(["-q", "tests/test_engine.py", "tests/test_engine_flow.py"])


def mock_cmd(a) -> int:
    """Install committed mock fonts/metrics so a fresh clone can run without private paths or keys."""
    from cc import mockdata
    if a.action != "seed":
        sys.exit(f"unknown mock action: {a.action}")
    print(json.dumps(mockdata.seed(), indent=2, default=str))
    return 0


def logs_cmd(a) -> int:
    """`cc logs clear web.log` empties one service log and its rotated copies; `cc logs rotate` rotates the ones over 10 MB now."""
    folder = _data_dir() / "logs"
    if a.action == "rotate":
        print(", ".join(logs.rotate_all(folder)) or "nothing over 10 MB")
        return 0
    if not a.name:
        sys.exit("give the log name, like web.log")
    print("cleared" if logs.clear(folder, a.name) else "no such log")
    return 0


def cleanup_cmd(action: str) -> int:
    """`cc cleanup plan` (dry run) or `cc cleanup now` (removes, only with a fresh backup)."""
    from cc import cleanup
    with db.connect() as conn:
        db.init_db(conn)
        r = cleanup.run(conn, apply=action == "now")
    _show({k: v for k, v in r.items() if k != "items"} | {"items": [f"{i['kind']}: {i['path']} ({i['bytes']} bytes) {i['why']}" for i in r["items"]]})
    return 1 if r["refused"] else 0


def backup_cmd(action: str) -> int:
    from cc import backup
    with db.connect() as conn:
        db.init_db(conn)
        r = backup.run(conn)
    for p in r["ok"]:
        print(f"backed up: {p}")
    for folder, why in r["failed"].items():
        print(f"FAILED {folder}: {why}")
    return 0 if r["ok"] else 1   # one good copy is enough to go on; the failed folder is printed and kept in backup.last_error


def release_cmd(a) -> int:
    """`cc release mark <revision>` (the deploy script) records which release is live in settings; `cc release show` prints it."""
    with db.connect() as conn:
        db.init_db(conn)
        if a.action == "mark":
            if not a.revision:
                sys.exit("mark needs the revision (the tag)")
            db.set_setting(conn, "release.revision", a.revision)
            db.set_setting(conn, "release.at", db.iso())
        print(f"{db.get_setting(conn, 'release.revision') or 'not set'} since {db.get_setting(conn, 'release.at') or '-'}")
    return 0


def health_cmd(a) -> int:
    """`cc health`: the web answers 200 on /api/v1/status and the worker has beat in the last 30 s. Exit 0 when both are true. The deploy script
    asks it after a restart, with `--wait` seconds to let the services come up. Reads only."""
    import time
    deadline = time.monotonic() + a.wait
    while True:
        bad = []
        try:
            code = httpx.get(f"http://{config.cfg()['host']}:{config.cfg()['port']}/api/v1/status", timeout=5).status_code
            if code != 200:
                bad.append(f"web answered {code}")
        except httpx.HTTPError as e:
            bad.append(f"web did not answer ({type(e).__name__})")
        with db.connect() as conn:
            from cc import phase
            w = phase.worker_state(conn)
        if not w["on"]:
            bad.append("worker has not beat in the last 30 s" if w["heartbeat_s"] is not None else "worker has never beat")
        if not bad:
            print("health ok: web 200, worker beating")
            return 0
        if time.monotonic() >= deadline:
            print("health FAILED: " + "; ".join(bad))
            return 1
        time.sleep(2)


def worker_cmd() -> None:
    from cc import worker
    worker.run()


# ---- the other commands -------------------------------------------------------------------------------------------

def _apps(app: str | None) -> list[str]:
    known = list(config.apps())
    if app is not None and app not in known:
        sys.exit(f"unknown app {app!r}; known: {', '.join(known)}")
    return config.store_apps() if app is None else [app]


def _show(data) -> None:
    print(json.dumps(data, indent=2, default=str))


def _model_call(fn: Callable):
    try:
        return fn()
    except tuple(_plain()) as e:
        sys.exit(f"stopped: {_plain()[type(e)]}")


def collect_cmd(a) -> int:
    with db.connect() as conn:
        db.init_db(conn)
        out = {app: collect.run(conn, app, a.source, a.days) for app in _apps(a.app)}
    _show(out)
    return int(any(r["error"] for per_app in out.values() for r in per_app.values()))


def posts_cmd(a) -> None:
    if sum(map(bool, (a.report, a.rows, a.label_hooks))) > 1:
        sys.exit("pick one of --report, --rows, --label-hooks")
    if (a.dry_run or a.max_usd is not None) and not a.label_hooks:
        sys.exit("--dry-run and --max-usd go with --label-hooks")
    with db.connect() as conn:
        db.init_db(conn)
        apps = _apps(a.app)
        if a.report or a.rows:
            print("\n\n".join((postreport.report if a.report else postreport.rows_csv)(conn, app, a.weeks, a.channel) for app in apps))
        elif a.label_hooks:
            try:
                _show({app: _model_call(lambda: postreport.label_hooks(conn, app, a.dry_run, 0.25 if a.max_usd is None else a.max_usd)) for app in apps})
            except ValueError as e:
                sys.exit(str(e))
        else:
            _show({app: posts.collect_posts(conn, app, a.weeks) for app in apps})


def market_cmd(a) -> int:
    apps = [app for app in _apps(a.app) if market.configured(app)]
    if not apps:
        sys.exit("no app has a market config (apps/<app>.market.yaml)")
    if (a.max_usd is not None or a.limit is not None) and a.action != "decode":
        sys.exit("--max-usd and --limit go with decode")
    with db.connect() as conn:
        db.init_db(conn)
        for app in apps:
            try:
                if a.action == "run":
                    out = market.run(app)
                elif a.action == "status":
                    out = market.status(conn, app)
                else:
                    out = {"sweep": lambda: market.sweep(conn, app), "gate": lambda: market.gate(conn, app), "patterns": lambda: market.patterns(conn, app),
                           "decode": lambda: market.decode(conn, app, a.max_usd, limit=a.limit)}[a.action]()
            except market.Declined as e:
                sys.exit(str(e))
            _show({app: out})
    return 0


def search_cmd(a) -> int:
    if a.action == "auth":
        from cc import console
        try:
            console.auth()
        except console.NotSignedIn as e:
            sys.exit(str(e))
        return 0
    apps = [app for app in _apps(a.app) if search.configured(app)]
    if not apps:
        sys.exit("no app has a search config (apps/<app>.search.yaml)")
    if (a.max_usd is not None or a.limit is not None) and a.action != "panel":
        sys.exit("--max-usd and --limit go with panel")
    with db.connect() as conn:
        db.init_db(conn)
        for app in apps:
            try:
                if a.action == "pull":
                    from cc import console
                    try:
                        out = console.pull(conn, app, search.scfg(app)["site"])
                    except console.NotSignedIn as e:
                        sys.exit(str(e))
                else:
                    out = {"crawl": lambda: search.crawl(conn, app), "panel": lambda: search.panel(conn, app, a.max_usd, limit=a.limit), "run": lambda: search.run(app),
                           "status": lambda: search.status(conn, app), "propose": lambda: search.propose(conn, app)}[a.action]()
            except search.Declined as e:
                sys.exit(str(e))
            except (llm.CapExceeded, llm.Stopped, RuntimeError) as e:
                sys.exit(f"stopped: {_plain().get(type(e)) or e}")
            _show({app: out})
    return 0


def judge_cmd(a) -> int:
    apps = [app for app in _apps(a.app) if market.configured(app)]
    if not apps:
        sys.exit("no app has a market config (apps/<app>.market.yaml)")
    if a.action == "status" and (a.model or a.pairs is not None or a.max_usd is not None):
        sys.exit("--model, --pairs and --max-usd go with exam")
    with db.connect() as conn:
        db.init_db(conn)
        for app in apps:
            try:
                out = judge.status(conn, app) if a.action == "status" else judge.exam(conn, app, a.model, 150 if a.pairs is None else a.pairs, 0.5 if a.max_usd is None else a.max_usd)
            except (llm.CapExceeded, llm.Stopped, RuntimeError) as e:
                sys.exit(f"stopped: {_plain().get(type(e)) or e}")
            _show({app: out})
    return 0


def import_cmd(a) -> int:
    with db.connect() as conn:
        db.init_db(conn)
        out = {app: hydrate.run(conn, app, a.only) for app in _apps(a.app)}
    _show(out)
    return int(any("error" in r for r in out.values()))


def parts_cmd(a) -> int:
    with db.connect() as conn:
        db.init_db(conn)
        _show({app: parts.run(conn, app, dry=a.dry_run) for app in _apps(a.app)})
    return 0


def scoreboard_cmd(a) -> None:
    with db.connect() as conn:
        db.init_db(conn)
        _show({app: state.scoreboard(conn, app) for app in _apps(a.app)})


def brain_cmd(a) -> None:
    if a.judge and a.dry_run:
        sys.exit("--judge has no dry run")
    with db.connect() as conn:
        db.init_db(conn)
        _show({app: _model_call(lambda: brain.judge_due(conn, app) if a.judge else brain.morning(conn, app, dry_run=a.dry_run)) for app in _apps(a.app)})


def ask_cmd(a) -> None:
    apps = _apps(a.app)
    if len(apps) != 1:
        sys.exit("name the app with --app")
    out = _model_call(lambda: ask.ask_data(apps[0], a.question, dry_run=a.dry_run))
    if a.dry_run:
        _show(out)
    else:
        print(out["answer"])
    for q in out["queries"]:
        print(f"-- sql: {q}")
    print(f"-- cost ${out['cost_usd']:.4f}")


def stop_cmd(a) -> None:
    with db.connect() as conn:
        db.init_db(conn)
        db.set_setting(conn, "stop", "1" if a.state == "on" else "0")
    print(f"stop switch {'ON: no step runs and no model is called' if a.state == 'on' else 'off'}")


def targets_cmd(a) -> None:
    """Outside standards (facts `benchmark:<metric>`, one per length band) shown beside results; never a pass or stop line."""
    with db.connect() as conn:
        db.init_db(conn)
        if a.action == "set":
            if None in (a.metric, a.max_s, a.value) or not a.source:
                sys.exit("targets set needs --metric, --max-s, --value and --source")
            reels.set_target(conn, _apps(a.app)[0], a.metric, a.max_s, a.value, a.source)
        _show({app: reels.targets(conn, app) for app in _apps(a.app)})


def outreach_cmd(a) -> int:
    try:
        if a.action == "gmail-auth":
            gmail.auth()
        else:
            with db.connect() as conn:
                db.init_db(conn)
                print("signed in" if gmail.token_path().is_file() else "not signed in")
    except (gmail.NotSignedIn, ValueError, RuntimeError, httpx.HTTPError) as e:
        print(config.redact(str(e)))
        return 1
    return 0


def youtube_cmd(a) -> int:
    if a.action == "upload" and not (a.file and a.title and a.description):
        sys.exit("upload needs --file, --title, --description and --publish-at (or --private-test)")
    with db.connect() as conn:
        db.init_db(conn)
        try:
            if a.action == "auth":
                youtube.auth()
            elif a.action == "status":
                _show(youtube.status(conn))
            else:
                _show(youtube.upload(conn, Path(a.file), a.title, a.description, a.publish_at, Path(a.thumb) if a.thumb else None, a.comment,
                                     a.tags.split(",") if a.tags else None, a.category, a.private_test, a.dry_run))
        except (youtube.NotSignedIn, ValueError, RuntimeError, httpx.HTTPError) as e:
            sys.exit(config.redact(str(e)))
    return 0


def rules_cmd(a) -> int:
    """The owner's rulebook: list, add one from a comment on a reel (one small model call), switch one off or on."""
    apps = _apps(a.app)
    if len(apps) != 1:
        sys.exit("name the app with --app")
    with db.connect() as conn:
        db.init_db(conn)
        if a.action == "list":
            _show(editing.rules(conn, apps[0]))
        elif a.action == "add":
            if not a.text or a.at is None or bool(a.asset) == bool(a.post):
                sys.exit("add needs --text, --at and one of --asset or --post")
            out = _model_call(lambda: editing.comment(conn, apps[0], asset_id=a.asset, post_id=a.post, at_s=a.at, text=a.text))
            _show(out)
            return 0 if out["ok"] else 1
        else:
            if not a.id:
                sys.exit(f"{a.action} needs the rule's id")
            try:
                _show(editing.set_rule(conn, apps[0], a.id, active=a.action == "on"))
            except ValueError as e:
                sys.exit(str(e))
    return 0


def schedule_cmd(a) -> int:
    """`cc schedule list` shows every recurring job; `cc schedule set <id>` switches one on or off or changes how often it runs (a change is kept in the database)."""
    app = _apps(a.app)[0]
    with db.connect() as conn:
        db.init_db(conn)
        if a.action == "list":
            print(schedule.table(conn, app))
            return 0
        if not a.id:
            sys.exit("set needs the job's id (see cc schedule list)")
        try:
            every = schedule.parse_every(a.every) if a.every else None
            job = schedule.set(conn, app, a.id, True if a.on else False if a.off else None, every, a.reset)
        except ValueError as e:
            sys.exit(str(e))
        print(f"{job['id']}: {schedule.phrase(job['enabled'], job['every'])}")
    return 0


def facebook_cmd(a) -> None:
    try:
        _show(facebook.app_mode())
    except config.MissingSecret as e:
        sys.exit(str(e))


def covers_cmd(a) -> int:
    """Covers for books, or the symbols their pictures show: a rehearsal unless --yes."""
    if not a.app:
        sys.exit("covers needs --app")
    if (a.art or a.symbol) and (a.action != "make" or len(a.books) != 1 or a.books == ["all"]):
        sys.exit("--symbol and --art are for making one book's cover")
    if a.art and a.symbol:
        sys.exit("give --symbol (a new picture is drawn) or --art (the words are set on that picture), not both")
    stops, dry = {**_plain(), openai_api.NotAllowed: None, openai_api.RunMax: None}, not a.yes
    with db.connect() as conn:
        db.init_db(conn)
        books = covers.shelf(a.app) if a.books == ["all"] else a.books
        try:
            if a.action == "symbols":
                kept = covers.symbols(covers.ccfg(a.app))
                missing = [b for b in books if b not in kept]
                if a.yes and missing:
                    covers.write_symbols(conn, a.app, missing)
                    kept = covers.symbols(covers.ccfg(a.app))
                _show({"symbols": {b: kept[b]["symbol"] for b in books if b in kept}, "missing": [b for b in books if b not in kept],
                       **({} if a.yes or not missing else {"rehearsal": "nothing was written or spent; add --yes to write the missing symbols"})})
                return 0
            if a.art or a.symbol:
                out = [covers.make(conn, a.app, books[0], symbol=a.symbol, art=Path(a.art) if a.art else None, dry_run=dry)]
            else:
                out = covers.batch(conn, a.app, books, dry_run=dry)
        except ValueError as e:
            sys.exit(str(e))
        except tuple(stops) as e:
            sys.exit(f"stopped: {stops[type(e)] or e}")
    good, bad = [r for r in out if "error" not in r], [r for r in out if "error" in r]
    total = round(sum(r["cost_usd"] for r in good), 4)
    said = {"made": len(good), "spent_usd": total} if a.yes else {"rehearsal": "nothing was drawn, written or spent; add --yes to make them", "would_make": len(good),
                                                                 "most_it_could_cost_usd": total, "symbols_still_to_write": sum(r["symbol"] is None and r["look"] is not None for r in good)}
    said["to_look_at"] = [f"{r['book']}: {n}" for r in good for n in r.get("notes", [])]
    _show({**said, "failed": bad, **({"items": [{k: v for k, v in r.items() if k != "prompt"} for r in good]} if len(out) <= 12 else {})})
    return int(bool(bad))


def workspace_cmd(a) -> None:
    from cc import workspaces
    conn = db.connect()
    db.init_db(conn)
    if a.action == "import":
        made = workspaces.import_files(conn, a.app)
        print("\n".join(f"  {m['app']}: {m['part']}" for m in made) or "  nothing to import: every part is saved already")
        return
    for w in workspaces.listing(conn):
        if a.app and w["app"] != a.app:
            continue
        parts = ", ".join(f"{k} ({'v' + str(v['version']) if v['source'] == 'saved' else 'file'})" for k, v in w["parts"].items())
        print(f"  {w['app']:<12} {w['name']:<24} {parts}")


def cpp_cmd(a) -> int:
    """Inventory, back up, or copy the Demo CPP Studio dataset. Reads no store credentials."""
    from cc import cpp_migrate, cpp_studio
    if a.action == "publish":
        return cpp_publish_cmd(a)
    if a.action == "mascots":
        library = cpp_studio.serving()
        if library is None:
            print("Import the dataset before registering mascots.", file=sys.stderr)
            return 1
        manifest = Path(a.manifest) if a.manifest else (cpp_studio.source_root() or Path()) / "cpp-manager" / "mascot-library-manifest.json"
        try:
            print(json.dumps(library.import_mascots(manifest), indent=2))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 0
    src = Path(a.source) if a.source else cpp_studio.manager_data()
    if src is None:
        print("No CPP source data directory is configured.", file=sys.stderr)
        return 2
    try:
        if a.action == "inventory":
            print(json.dumps(cpp_migrate.inventory(src)["report"], indent=2))
            return 0
        if a.action == "backup":
            root = Path(a.backup_dir) if a.backup_dir else src.parent / "backups"
            print(cpp_migrate.backup(src, root))
            return 0
        if a.action == "refresh":
            library = cpp_studio.serving()
            if library is None:
                print("Import the dataset before refreshing.", file=sys.stderr)
                return 1
            print(json.dumps(library.refresh(), indent=2))
            return 0
        dest = Path(a.dest) if a.dest else cpp_studio.data_dir()
        result = cpp_migrate.migrate(src, dest, dry_run=a.dry_run, resync=a.resync, backup_root=Path(a.backup_dir) if a.backup_dir else None)
    except cpp_migrate.MigrateError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0 if result["result"] != "diverged" else 2


def cpp_publish_cmd(a) -> int:
    """One publish card's pages against App Store Connect (cc/cpp_publish.py). GET only unless --apply; App Review only with --submit."""
    from cc import cpp_publish
    if not a.card:
        print("Name the publish card: --card m_...", file=sys.stderr)
        return 2
    with db.connect() as conn:
        try:
            out = cpp_publish.apply(conn, a.card, write=a.apply, owner_go=a.owner_go or "", submit=a.submit)
        except cpp_publish.Refused as exc:
            print(str(exc), file=sys.stderr)
            return 1
    return 1 if any(p.get("error") for p in out["pages"]) else 0


def main(argv: list[str] | None = None) -> int | None:
    # Repo-relative paths in config/apps (mock/drive, data/, …) resolve against ROOT, not the caller's cwd.
    try:
        os.chdir(config.ROOT)
    except OSError:
        pass
    ap = argparse.ArgumentParser(prog="cc")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def command(name: str, app: bool = True) -> argparse.ArgumentParser:
        p = sub.add_parser(name)
        if app:
            p.add_argument("--app", help="one app id (default: every app)")
        return p

    for name in ("init-db", "status"):
        command(name, app=False)
    command("serve", app=False).add_argument("--reload", action="store_true", help="restart when the code changes (development)")
    command("restart", app=False)
    command("tick", app=False).add_argument("--dry-run", action="store_true")
    command("worker", app=False)
    command("timer", app=False)
    command("container", app=False).add_argument("action", choices=("mounts",), help="mounts: what the container mounts from this computer")
    command("migrate", app=False).add_argument("--dry-run", action="store_true", help="list the pending migrations, change nothing")
    p = command("release", app=False)
    p.add_argument("action", choices=("mark", "show"))
    p.add_argument("revision", nargs="?")
    command("health", app=False).add_argument("--wait", type=int, default=0, help="keep trying for this many seconds")
    command("backup", app=False).add_argument("action", choices=("now",))
    command("cleanup", app=False).add_argument("action", choices=("plan", "now"))
    lg = command("logs", app=False)
    lg.add_argument("action", choices=("rotate", "clear"))
    lg.add_argument("name", nargs="?")
    p = command("collect")
    p.add_argument("--days", type=int, default=MIN_DAYS)
    p.add_argument("--source", action="append", choices=list(collect.SOURCES))
    p = command("posts")
    p.add_argument("--weeks", type=int, default=8)
    p.add_argument("--channel")
    p.add_argument("--report", action="store_true", help="plain-text results by tag, to paste into a prompt")
    p.add_argument("--rows", action="store_true", help="the same rows as CSV")
    p.add_argument("--label-hooks", action="store_true", help="one cheap model call labels each hook's type")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--max-usd", type=float)
    p = command("market")
    p.add_argument("action", choices=("sweep", "gate", "decode", "patterns", "run", "status"))
    p.add_argument("--max-usd", type=float, help="decode: stop before the run's model spend would pass this (default from apps/<app>.market.yaml)")
    p.add_argument("--limit", type=int, help="decode: at most this many items")
    p = command("search")
    p.add_argument("action", choices=("crawl", "panel", "run", "status", "propose", "auth", "pull"))
    p.add_argument("--max-usd", type=float, help="panel: stop before the run's model spend would pass this (default from apps/<app>.search.yaml)")
    p.add_argument("--limit", type=int, help="panel: only the first this many questions")
    p = command("judge")
    p.add_argument("action", choices=("exam", "status"))
    p.add_argument("--model", help="exam: a role (parse, worker) or local:<name> (default from apps/<app>.market.yaml)")
    p.add_argument("--pairs", type=int, help="exam: how many pairs (default 150)")
    p.add_argument("--max-usd", type=float, help="exam: stop before a billed exam would pass this (default 0.5)")
    command("import").add_argument("--only", choices=hydrate.PART_NAMES)
    p = command("workspace")
    p.add_argument("action", choices=("import", "list"), help="import: copy apps/*.yaml into the database where a part is not saved yet")
    p = command("parts")
    p.add_argument("action", choices=("import",))
    p.add_argument("--dry-run", action="store_true", help="count what would be stored, write nothing")
    command("scoreboard")
    p = command("brain")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--judge", action="store_true")
    p = command("ask")
    p.add_argument("question")
    p.add_argument("--dry-run", action="store_true")
    p = command("youtube", app=False)
    p.add_argument("action", choices=("auth", "status", "upload"))
    for flag in ("--file", "--title", "--description", "--publish-at", "--thumb", "--comment", "--tags"):
        p.add_argument(flag)
    p.add_argument("--category", default=youtube.DEFAULT_CATEGORY)
    p.add_argument("--private-test", action="store_true", help="upload private with no publish time")
    p.add_argument("--dry-run", action="store_true")
    p = command("targets")
    p.add_argument("action", choices=("list", "set"))
    p.add_argument("--metric")
    p.add_argument("--max-s", type=int, help="the band's upper length in seconds")
    p.add_argument("--value", type=float)
    p.add_argument("--source")
    p = command("rules")
    p.add_argument("action", choices=("list", "add", "off", "on"))
    p.add_argument("id", nargs="?", help="off, on: the rule's id")
    p.add_argument("--text", help="add: the owner's comment")
    p.add_argument("--at", type=float, help="add: the second of the video the comment is about")
    p.add_argument("--asset")
    p.add_argument("--post")
    p = command("schedule")
    p.add_argument("action", choices=("list", "set"))
    p.add_argument("id", nargs="?", help="set: the job's id, e.g. brain.morning")
    on = p.add_mutually_exclusive_group()
    on.add_argument("--on", action="store_true")
    on.add_argument("--off", action="store_true")
    p.add_argument("--every", help="hours:6, daily:6, weekly:mon:7 or monthly:1:7 (hours are local)")
    p.add_argument("--reset", action="store_true", help="back to the default in config.yaml")
    p = command("covers")
    p.add_argument("action", choices=("make", "symbols"), help="make: covers for books; symbols: the one-object line each book's picture shows")
    p.add_argument("books", nargs="+", help="book folders (002-5-am-club), or `all`")
    p.add_argument("--symbol", help="make, one book: the object to draw, e.g. 'a rising sun over low hills' (kept for the book)")
    p.add_argument("--art", help="make, one book: set the words on this finished picture; nothing is bought")
    p.add_argument("--yes", action="store_true", help="do it (without it: a rehearsal that says the most it could cost)")
    command("outreach", app=False).add_argument("action", choices=("gmail-auth", "gmail-status"))
    command("facebook", app=False).add_argument("action", choices=("app-mode",))
    command("stop", app=False).add_argument("state", choices=("on", "off"))
    pg = sub.add_parser("pg")
    pg_sub = pg.add_subparsers(dest="pg_cmd", required=True)
    pg_sub.add_parser("migrate").add_argument("--dry-run", action="store_true")
    command("proof", app=False)
    command("mock", app=False).add_argument("action", choices=("seed",), help="seed: fonts, sample metrics, workspace import from apps/*.yaml")
    p = command("cpp", app=False)
    p.add_argument("action", choices=("inventory", "backup", "migrate", "refresh", "mascots", "publish"))
    p.add_argument("--source", help="manager data directory (default: cpp.manager_data)")
    p.add_argument("--dest", help="migrate: destination data directory (default: cpp.data_dir)")
    p.add_argument("--backup-dir", help="where a timestamped backup is written")
    p.add_argument("--manifest", help="mascots: mascot-library-manifest.json")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--resync", action="store_true", help="migrate: replace a destination that differs from the source")
    p.add_argument("--card", help="publish: the approved publish card (m_...)")
    p.add_argument("--apply", action="store_true", help="publish: write to App Store Connect (without it: GET only)")
    p.add_argument("--owner-go", help="publish: the owner's words for this yes, kept in the receipt")
    p.add_argument("--submit", action="store_true", help="publish: also send the written pages to App Review (a separate yes)")
    a = ap.parse_args(argv)
    if a.cmd in ("serve", "tick", "worker", "timer") and not sys.stdout.isatty():
        logs.stamp_streams()  # a time on every service log line (REVIEW R15)
    envpath.ensure()  # REVIEW R9: launchd's short PATH never reaches a tool lookup or a child process
    handlers = {"init-db": init_db_cmd, "status": status_cmd, "serve": lambda: serve_cmd(a.reload), "restart": restart_cmd,
                "collect": lambda: collect_cmd(a),
                "posts": lambda: posts_cmd(a), "import": lambda: import_cmd(a), "parts": lambda: parts_cmd(a), "workspace": lambda: workspace_cmd(a), "market": lambda: market_cmd(a), "search": lambda: search_cmd(a), "judge": lambda: judge_cmd(a), "scoreboard": lambda: scoreboard_cmd(a),
                "brain": lambda: brain_cmd(a), "ask": lambda: ask_cmd(a), "stop": lambda: stop_cmd(a),
                "rules": lambda: rules_cmd(a), "schedule": lambda: schedule_cmd(a), "targets": lambda: targets_cmd(a), "youtube": lambda: youtube_cmd(a), "outreach": lambda: outreach_cmd(a), "covers": lambda: covers_cmd(a), "facebook": lambda: facebook_cmd(a), "tick": lambda: tick_cmd(a.dry_run), "worker": worker_cmd, "timer": timer_cmd, "container": lambda: container_cmd(a),
                "migrate": lambda: migrate_cmd(a.dry_run), "release": lambda: release_cmd(a), "health": lambda: health_cmd(a), "backup": lambda: backup_cmd(a.action), "cleanup": lambda: cleanup_cmd(a.action), "logs": lambda: logs_cmd(a),
                "cpp": lambda: cpp_cmd(a), "pg": lambda: pg_cmd(a), "proof": proof_cmd, "mock": lambda: mock_cmd(a)}
    return handlers[a.cmd]()
