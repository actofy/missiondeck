"""The job queue and runner. Handlers do the work; gated ones need a valid approval; outside writes are idempotent."""
import json
import os
import sqlite3
import threading
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

from cc import card_brief, coding_findings, config, db, ledger, llm, missions, states, tplset, workflow

_LEASE = ContextVar("job_lease", default=None)

_RELEASE_STEPS: set[str] = set()
_HANDLERS: dict[str, tuple[Callable[["Ctx"], Any], bool]] = {}
WHO = "tick"  # who claims jobs in this process; the worker sets it to "worker"
BEAT_EVERY = 5.0  # seconds between a running job's heartbeats
STALL_AFTER = 120  # seconds without a heartbeat before a running job counts as stalled
# How long one step may run before it stops beating and the watchdog acts (minutes). `job_ceilings_min` in config.yaml overrides these;
# its "default" key replaces DEFAULT_CEILING_MIN.
DEFAULT_CEILING_MIN = 20
CEILINGS_MIN = {"reels.render": 45, "studio.render": 45, "pages.build": 45, "market.ingest": 60, "agent.code": 90, "agent.adopt": 45, "reels.book": 10, "store.push": 10}
# Steps that publish or change something outside. A stop or a hang pauses them for the owner's look instead of running them again.
NO_REQUEUE = {"agent.code", "store.push", "pages.submit", "reels.book", "longform.book", "pins.book", "studio.book", "outreach.send",
              "outreach.call", "youtube.comment", "product.handoff", "store.handoff", "web.handoff"}
LOOK_STOPPED = states.LOOK_STOPPED
HANDLER_WAIT_H = 24  # a step whose handler is not loaded waits this long before it fails
STOPPING = threading.Event()  # set by the worker on SIGTERM: claim nothing more
EXIT_ON_CEILING = False  # the worker sets this: a step past its ceiling means the process cannot be trusted, so it exits and launchd restarts it
_ACTIVE: dict = {}  # the jobs this process is running now, by thread (one per worker lane): {"id", "lease", "type"} each
LONG_STEPS = {"agent.code", "reels.render", "studio.render", "pages.build", "market.ingest", "agent.fetch"}  # the long lane (REVIEW R11)


def lane_of(kind: str) -> str:
    """"long" for a step that can run for many minutes (the agent, a render, a paid scrape); "short" for everything else."""
    return "long" if kind in LONG_STEPS or kind.startswith("agent.") or kind.endswith(".render") else "short"


class PauseMission(Exception):
    """Raised by a handler to stop its mission and ask the owner; the reason is shown."""


class HoldJob(Exception):
    """Raised by a handler to pause this job only. The mission keeps running, so the rest of a series stays on its clock."""


LATE_SHARE = 0.25  # a measuring read more than this share of its window late is flagged (R35)


def read_timing(job, now: datetime) -> dict | None:
    """For a measure or result step: when it was meant to read, when it did, and whether it was more than 25% of its window late."""
    if not str(job["type"]).endswith((".measure", ".result")) or not job["run_after"]:
        return None
    try:
        intended = datetime.fromisoformat(job["run_after"].replace("Z", "+00:00"))
        window_h = float((json.loads(job["input"] or "{}")).get("after_hours") or 0)
    except (ValueError, TypeError):
        return None
    late_h = max(0.0, (now - intended).total_seconds() / 3600)
    return {"intended": job["run_after"], "actual": db.iso(now), "late_hours": round(late_h, 1), "late": bool(window_h and late_h > LATE_SHARE * window_h)}


class RunLater(Exception):
    """Raised by a handler that is not due yet: the job goes back to the queue to run at `at` (an ISO time), attempts unchanged.
    A step that must wait for the world (a merge, a 28-day window) uses this instead of closing its card early."""
    def __init__(self, at: str, why: str = ""):
        super().__init__(why or f"not due until {at}")
        self.at = at


@dataclass
class Ctx:
    conn: sqlite3.Connection
    job: sqlite3.Row
    input: dict
    dry_run: bool
    config: dict

    @property
    def task_brief(self) -> dict | None:
        """The whole task for this handler. Step-specific execution arguments remain in self.input."""
        return card_brief.stored(self.conn, self.job["app"], self.job["mission_id"])

    @property
    def retry_context(self) -> str:
        """Additional context for a coding handler retrying the original approved input."""
        return coding_findings.retry_context(json.loads(self.job["output"] or "{}"))

    def previous_outputs(self, step_type=None):
        return workflow.previous(self,step_type)

    def saved(self) -> dict:
        """What this job has stored in its output so far (its receipts and notes)."""
        row = self.conn.execute("SELECT output FROM job WHERE id=?", (self.job["id"],)).fetchone()
        return json.loads(row["output"] or "{}") if row else {}

    def save(self, **kw) -> None:
        """Merge `kw` into this job's stored output now (so a later failure of the handler cannot lose it)."""
        self.conn.execute("UPDATE job SET output=?, updated_at=? WHERE id=?", (json.dumps({**self.saved(), **kw}, default=str), db.iso(), self.job["id"]))

    def emit(self, kind: str, text: str, cost: float = 0.0, data=None) -> None:
        """Add a line to this job's run. Also counts as a heartbeat."""
        ledger.emit(self.conn, self.job["mission_id"], kind, text, job_id=self.job["id"], step=self.job["type"], cost=cost, data=data)
        _beat(self.conn, self.job["id"])


def handler(type: str, gated: bool = False, *, requires_release: bool = False):
    def register(fn):
        if requires_release:
            _RELEASE_STEPS.add(type)
        _HANDLERS[type] = (fn, gated)
        return fn
    return register


def requires_release(kind: str) -> bool:
    return kind in _RELEASE_STEPS


def types() -> list[str]:
    """Every job type that has a handler (the named steps of this system)."""
    return sorted(_HANDLERS)


def enqueue(conn, type: str, input: dict, *, app: str, mission_id: str | None = None, run_after: str | None = None,
            idem_key: str | None = None, seq: int = 0, dry_run: bool = False) -> str:
    """Add a job; with an idem_key already used, return the existing job's id instead."""
    now = db.iso()
    job_id = "j_" + uuid.uuid4().hex[:12]
    try:
        conn.execute(
            "INSERT INTO job(id,mission_id,app,type,seq,input,status,run_after,idem_key,dry_run,created_at,updated_at) VALUES(?,?,?,?,?,?,'queued',?,?,?,?,?)",
            (job_id, mission_id, app, type, seq, json.dumps(input), run_after or now, idem_key, int(dry_run), now, now))
    except sqlite3.IntegrityError:
        return conn.execute("SELECT id FROM job WHERE idem_key=?", (idem_key,)).fetchone()["id"]
    return job_id


def no_requeue(kind: str) -> bool:
    return kind in NO_REQUEUE or (kind.startswith("agent.") and kind != "agent.adopt")  # the adoption check only reads until its last write


def ceiling_s(kind: str) -> float:
    """Seconds one step of this type may run."""
    cfg = config.cfg().get("job_ceilings_min") or {}
    minutes = cfg.get(kind) or CEILINGS_MIN.get(kind) or cfg.get("default") or DEFAULT_CEILING_MIN
    return float(minutes) * 60


def _owner_alive(job) -> bool:
    """Does the process that holds this job's lease still exist on this machine? The lease reads `who:pid:token`."""
    try:
        pid = int(str(job["worker"] or "").split(":")[1])
    except (IndexError, ValueError):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def output(conn, job_id: str) -> dict:
    """A job's stored output as a dict; {} when there is no such job or the text is not JSON."""
    row = conn.execute("SELECT output FROM job WHERE id=?", (job_id,)).fetchone()
    try:
        return json.loads(row["output"] or "{}") if row else {}
    except ValueError:
        return {}


_output = output  # the old private name; callers move to output()


def held(conn, mission_id: str, error: str | None, type: str | None = None, *, last: bool = False):
    """The paused job of this card whose error is `error` (a card's pause reason is the same text), the first by step order, or the last with
    `last`; narrowed to one step type with `type`. None when there is none."""
    sql = "SELECT * FROM job WHERE mission_id=? AND status='paused' AND error=?"
    args = [mission_id, error]
    if type:
        sql, args = sql + " AND type=?", [*args, type]
    return conn.execute(sql + (" ORDER BY seq DESC, id DESC" if last else " ORDER BY seq, id") + " LIMIT 1", args).fetchone()


def pending_writes(output: dict) -> list[str]:
    """Outside writes that started and have no receipt."""
    return [k for k in (output.get("_pending") or {}) if k not in output]


def clear_pending(conn, job_id: str, key: str | None = None) -> list[str]:
    """The owner looked and says the write did not happen: drop its pending marker so a retry may do it. Returns the keys cleared."""
    out = output(conn, job_id)
    gone = [k for k in pending_writes(out) if key in (None, k)]
    for k in gone:
        out["_pending"].pop(k, None)
    conn.execute("UPDATE job SET output=?, updated_at=? WHERE id=?", (json.dumps(out, default=str), db.iso(), job_id))
    return gone


def interrupt(conn, job_id: str, lease: str | None = None, why: str = "stopped by a restart") -> str | None:
    """A running job is cut short by a stop, not by its own fault. It goes back in the queue without using a try. A publishing or agent
    step, or one with an outside write that has no receipt, pauses with `look: stopped mid-step; check before retrying`.
    Returns the new status, or None when the job was no longer running under this lease."""
    job = conn.execute("SELECT * FROM job WHERE id=? AND status='running'" + (" AND worker=?" if lease else ""), (job_id, *((lease,) if lease else ()))).fetchone()
    if not job:
        return None
    now_s = db.iso()
    pause = no_requeue(job["type"]) or bool(pending_writes(output(conn, job_id)))
    cols = dict(status="paused", error=LOOK_STOPPED) if pause else dict(status="queued", run_after=now_s, error=None)
    cols.update(locked_at=None, heartbeat_at=None, worker=None, updated_at=now_s)
    if not conn.execute(f"UPDATE job SET {', '.join(f'{k}=?' for k in cols)} WHERE id=? AND status='running' AND worker IS ?",
                        (*cols.values(), job_id, job["worker"])).rowcount:
        return None
    ledger.emit(conn, job["mission_id"], "pause" if pause else "stage",
                f"{job['type']} {why}; " + ("paused, " + LOOK_STOPPED if pause else "it will run again (no try used)"), job_id=job_id, step=job["type"])
    if pause and job["mission_id"]:
        missions.pause(conn, job["mission_id"], LOOK_STOPPED)  # the card waits too: the owner checks, then says so (missions.clear_hold)
    return cols["status"]


def _finish(conn, job_id: str, status: str, **cols) -> bool:
    cols.update(status=status, updated_at=db.iso(), locked_at=None)
    lease=_LEASE.get()
    return bool(conn.execute(f"UPDATE job SET {', '.join(f'{k}=?' for k in cols)} WHERE id=? AND status='running'"
                             + (" AND worker=?" if lease else ""), (*cols.values(), job_id, *((lease,) if lease else ()))).rowcount)


def _beat(conn, job_id: str, at: str | None = None, lease=None) -> None:
    try:
        lease=lease or _LEASE.get()
        conn.execute("UPDATE job SET heartbeat_at=? WHERE id=? AND status='running'"+(" AND worker=?" if lease else ""), (at or db.iso(), job_id,*((lease,) if lease else ())))
    except Exception:  # noqa: BLE001 - a missed beat must not stop a job
        pass


class _Heartbeat:
    """While a handler runs, a thread with its own connection marks the job alive every BEAT_EVERY seconds. Past the step's ceiling it stops
    beating, runs the watchdog once on the step, and (in the worker) ends the process: a hung step must not keep the worker looking alive."""

    def __init__(self, conn, job_id: str, ceiling: float | None = None):
        row = conn.execute("PRAGMA database_list").fetchone()
        self.lease=_LEASE.get()
        self.path, self.job_id, self.stop = (row[2] if row else ""), job_id, threading.Event()
        self.ceiling, self.t0 = ceiling, time.monotonic()
        self.thread = threading.Thread(target=self._run, daemon=True) if self.path else None

    def _run(self) -> None:
        try:
            c = db.connect(self.path)
        except Exception:  # noqa: BLE001
            return
        try:
            while not self.stop.wait(BEAT_EVERY):
                if self.ceiling is not None and time.monotonic() - self.t0 > self.ceiling:
                    self._over(c)
                    return
                _beat(c, self.job_id, lease=self.lease)
                if WHO == "worker":  # the worker is busy in this job, not off: keep its own beat fresh so `cc tick` stays out of the way
                    try:
                        db.set_setting(c, "worker.heartbeat", db.iso())
                    except Exception:  # noqa: BLE001
                        pass
        finally:
            c.close()

    def _over(self, c) -> None:
        try:
            watchdog(c, db.utcnow() + timedelta(seconds=1))  # fails or pauses this step now; the lease is cleared, so its late finish does nothing
        except Exception:  # noqa: BLE001
            pass
        if EXIT_ON_CEILING:
            try:
                db.set_setting(c, "worker.heartbeat", "")
            except Exception:  # noqa: BLE001
                pass
            os._exit(75)  # launchd starts a fresh worker

    def __enter__(self):
        if self.thread:
            self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=2)


def watchdog(conn, now=None) -> list[dict]:
    """A running job fails the watchdog when it ran past its type's ceiling (whatever its beat says), or when it has not beaten for STALL_AFTER
    seconds (its locked_at when it never beat) and the process that holds it is gone. A stalled job whose process is still alive is left to the
    ceiling: the Mac may only have slept. Past a limit a job counts a try and runs again, or, out of tries, fails and pauses its mission.
    A publishing or agent step, or one with an outside write that has no receipt, pauses for the owner's look and never runs again by itself."""
    now = now or db.utcnow()
    now_s, cutoff = db.iso(now), db.iso(now - timedelta(seconds=STALL_AFTER))
    out = []
    for job in conn.execute("SELECT * FROM job WHERE status='running'").fetchall():
        ceiling = ceiling_s(job["type"])
        over = (db.age_s(job["locked_at"], now) or 0.0) > ceiling
        stalled = (job["heartbeat_at"] or job["locked_at"] or "") < cutoff
        if not over and not (stalled and not _owner_alive(job)):
            continue
        why = f"ran past its {ceiling / 60:.0f}-minute limit" if over else "stopped answering"
        attempts = job["attempts"] + 1
        pause = no_requeue(job["type"]) or bool(pending_writes(output(conn, job["id"])))
        again = attempts < tplset.retries(conn, job["mission_id"])  # the card's own tries
        if pause:
            cols = dict(status="paused", error=LOOK_STOPPED + f" ({job['type']} {why})")
        else:
            cols = dict(status="queued", run_after=now_s) if again else dict(status="failed")
            cols.update(attempts=attempts, error=f"stalled: {why} {attempts} time{'s' if attempts != 1 else ''}")
        cols.update(locked_at=None, heartbeat_at=None, worker=None, updated_at=now_s)
        if conn.execute(f"UPDATE job SET {', '.join(f'{k}=?' for k in cols)} WHERE id=? AND status='running' AND worker IS ?",
                        (*cols.values(), job["id"], job["worker"])).rowcount == 0:
            continue
        if pause:
            line = f"{job['type']} {why}; paused. {LOOK_STOPPED}"
        else:
            line = f"{job['type']} {why}" + ("; trying again" if again else f" {attempts} times; giving up")
        ledger.emit(conn, job["mission_id"], "stall", line, job_id=job["id"], step=job["type"])
        if job["mission_id"] and (pause or not again):
            missions.pause(conn, job["mission_id"], cols["error"] if pause else states.make("stalled", f"{job['type']} {why} {attempts} times"))
        out.append({"id": job["id"], "type": job["type"], "status": cols["status"]})
    return out


# Plan jobs are keyed mission:day:sequence:type (or mission:end:sequence:type).
# Dynamic children such as independent outreach recipients have their own ordering in their handler.
def _predecessor(extra=""):
    return f"""EXISTS (SELECT 1 FROM job prev WHERE prev.mission_id=j.mission_id AND prev.seq<j.seq
      AND prev.status!='done' AND prev.idem_key=(
        substr(j.idem_key,1,length(j.idem_key)-length(j.type)-length(CAST(j.seq AS TEXT))-1) || prev.seq || ':' || prev.type)
      AND (j.idem_key GLOB j.mission_id || ':[0-9]*:[0-9]*:*' OR j.idem_key GLOB j.mission_id || ':end:[0-9]*:*') {extra})"""


def candidates(conn, now_s: str, limit: int, *, seen=(), last_row=None, mission=None):
    # A delayed retry must not be starved by older due dates on its downstream jobs.
    where, args = ["j.status='queued'", "j.run_after<=?", f"NOT {_predecessor()}"], [now_s]
    if seen:
        where.append(f"j.id NOT IN ({','.join('?' for _ in seen)})")
        args.extend(seen)
    if last_row is not None:
        where.append("j.rowid<=?")
        args.append(last_row)
    if mission is not None:
        where.append("j.mission_id=?")
        args.append(mission)
    return conn.execute(f"SELECT j.* FROM job j WHERE {' AND '.join(where)} ORDER BY j.run_after,j.seq,j.rowid LIMIT ?",
                        (*args,limit)).fetchall()


def run_due(conn, now=None, limit: int = 20, dry_run: bool = False, lane: str | None = None) -> list[dict]:
    """Run due jobs. With dry_run=True nothing is changed or run: it only reports what would happen. With `lane` ("short" or "long") only the steps of
    that lane are taken, so the worker's second lane runs a short step while a long one is running (REVIEW R11)."""
    cfg = config.cfg()
    now = now or db.utcnow()
    now_s = db.iso(now)
    if not dry_run:
        watchdog(conn, now)
    last_row = conn.execute("SELECT COALESCE(MAX(rowid),0) FROM job").fetchone()[0]
    results, seen = [], set()
    while len(seen) < (limit if lane is None else 500) and not (STOPPING.is_set() and not dry_run):  # a worker told to stop claims nothing more
        if lane is not None and len(results) >= limit:
            break
        due = candidates(conn, now_s, 1, seen=seen, last_row=last_row)
        if not due:
            break
        job = due[0]
        seen.add(job["id"])
        if lane is not None and lane_of(job["type"]) != lane:
            continue
        entry = {"id": job["id"], "type": job["type"]}
        fn, gated = _HANDLERS.get(job["type"]) or _lazy_handler(job["type"])
        planned=job["mission_id"] and (job["idem_key"] or "").startswith(job["mission_id"]+":") and (job["idem_key"] or "").endswith(f":{job['seq']}:{job['type']}")
        ok, why = missions.authorize(conn, job, mutate=not dry_run) if gated or planned else (True, "")
        if planned and ok:
            ok, why = workflow.predecessors_ready(conn, job)
            if not ok and why is None:
                continue  # A predecessor is still active. Keep this step queued across retries.
        if not dry_run and not ok and why == missions.STOP_REASON:
            continue  # stop is on: nothing runs and the job stays queued, so it runs by itself once stop is cleared
        if dry_run:
            results.append({**entry, "status": "would_run" if fn and ok else "would_pause" if fn else "would_wait", "error": why or None})
            continue
        who = f"{WHO}:{os.getpid()}:{uuid.uuid4().hex[:12]}"
        if conn.execute(f"UPDATE job AS j SET status='running', locked_at=?, heartbeat_at=?, worker=? WHERE j.id=? AND j.status='queued' AND NOT {_predecessor()}",
                        (now_s, now_s, who, job["id"])).rowcount == 0:
            continue  # another runner took it
        if fn is None:
            _handler_missing(conn, job, now)
        elif not ok:
            _finish(conn, job["id"], "paused", error=why)
            m = conn.execute("SELECT status FROM mission WHERE id=?", (job["mission_id"],)).fetchone() if job["mission_id"] else None
            if m and m["status"] != "paused":
                ledger.emit(conn, job["mission_id"], "pause", why, job_id=job["id"], step=job["type"])
        else:
            ledger.emit(conn, job["mission_id"], "lease", f"Taken by {who}", job_id=job["id"], step=job["type"])
            ledger.emit(conn, job["mission_id"], "stage", f"Started {job['type']}", job_id=job["id"], step=job["type"])
            lease_token=_LEASE.set(who)
            try:
                _run_one(conn, job, fn, cfg, now)
            finally:
                _LEASE.reset(lease_token)
        row = conn.execute("SELECT status, error FROM job WHERE id=?", (job["id"],)).fetchone()
        results.append({**entry, "status": row["status"], "error": row["error"]})
    return results


def _lazy_handler(kind: str):
    """The button-run handlers live in cc.buttons, which registry.load does not import: load them when a job of that kind is first met."""
    if kind.startswith("button."):
        try:
            import importlib
            mod = importlib.import_module("cc.buttons")
            if kind not in _HANDLERS:
                importlib.reload(mod)  # imported earlier but its handlers were cleared
        except Exception:  # noqa: BLE001 - a broken module is a missing handler, which waits and is shown
            pass
    return _HANDLERS.get(kind, (None, False))


def _handler_missing(conn, job, now) -> None:
    """No handler is loaded for this type (a module failed to import, or has not shipped yet). The step waits and tries again every ten
    minutes for HANDLER_WAIT_H hours, using no try, then fails."""
    created = job["created_at"] or db.iso(now)
    if (db.age_s(created, now) or 0.0) > HANDLER_WAIT_H * 3600:
        _finish(conn, job["id"], "failed", error=f"no handler for {job['type']!r} after {HANDLER_WAIT_H} hours")
        ledger.emit(conn, job["mission_id"], "error", f"{job['type']} had no handler for {HANDLER_WAIT_H} hours; gave up", job_id=job["id"], step=job["type"])
        return
    _finish(conn, job["id"], "queued", run_after=db.iso(now + timedelta(minutes=10)), error="handler not loaded")
    if job["error"] != "handler not loaded":  # one line, not one per retry
        ledger.emit(conn, job["mission_id"], "stage", f"{job['type']}: handler not loaded; waiting and trying again", job_id=job["id"], step=job["type"])


def _line(result) -> str:
    """One plain line from a handler's result."""
    if isinstance(result, dict):
        for k in ("summary", "message", "note", "result", "text"):
            if isinstance(result.get(k), str) and result[k]:
                return result[k][:200]
        bits = [f"{k} {v}" for k, v in result.items() if isinstance(v, (str, int, float, bool)) and v not in ("", None)][:3]
        return ", ".join(bits)[:200] or "Done"
    return str(result)[:200] if result else "Done"


def _run_one(conn, job, fn, cfg, now) -> None:
    mid, jid, step = job["mission_id"], job["id"], job["type"]
    tries = tplset.retries(conn, mid)  # this card's tries replace limits.job_max_attempts for its jobs, handlers included
    cfg = {**cfg, "limits": {**cfg["limits"], "job_max_attempts": tries}}
    ctx = Ctx(conn, job, json.loads(job["input"] or "{}"), bool(job["dry_run"]), cfg)
    job_token = llm.JOB_ID.set(jid)
    token = llm.MODELS.set(tplset.models_for(conn, mid))  # this card's model choices, for this handler call only
    pending={"mid":mid,"conn":conn}
    scope=workflow.request.set(pending)
    _ACTIVE[threading.get_ident()] = {"id": jid, "lease": _LEASE.get(), "type": step}
    try:
        with _Heartbeat(conn, jid, ceiling_s(step)):
            with db.tx(conn):workflow.bind_inputs(ctx)
            result = fn(ctx)
    except coding_findings.NoCodeChange as e:
        if mid and not ctx.dry_run:
            coding_findings.worker_stopped(conn, job, str(e))
        elif _finish(conn, jid, "paused", error=coding_findings.NO_CHANGE + coding_findings.describe(config.redact(str(e)))[1]) and mid:
            ledger.emit(conn, mid, "pause", "No repository changes.", job_id=jid, step=step)
    except RunLater as e:
        if _finish(conn, jid, "queued", run_after=e.at, error=None) and mid:
            ledger.emit(conn, mid, "wait", f"{e}", job_id=jid, step=step)
    except HoldJob as e:
        if _finish(conn, jid, "paused", error=str(e)) and mid:
            if str(e).startswith(states.LOOK):  # an outside write with no receipt: the card waits for the owner's look; other holds are this job's only
                missions.pause(conn, mid, str(e))
            else:
                ledger.emit(conn, mid, "pause", str(e), job_id=jid, step=step)
    except PauseMission as e:
        if _finish(conn, jid, "paused", error=str(e)) and mid:
            missions.pause(conn, mid, str(e))  # writes the pause line
    except Exception as e:
        attempts = job["attempts"] + 1
        error = config.redact(f"{type(e).__name__}: {e}")[:500]
        if attempts >= tries:
            if _finish(conn, jid, "failed", attempts=attempts, error=error):
                ledger.emit(conn, mid, "error", f"{error[:300]}. Gave up after {attempts} tries.", job_id=jid, step=step)
        else:
            if _finish(conn, jid, "queued", attempts=attempts, error=error, run_after=db.iso(now + timedelta(minutes=2 ** attempts))):
                ledger.emit(conn, mid, "error", f"{error[:300]}. Retry in {2 ** attempts} min.", job_id=jid, step=step)
    else:
        with db.tx(conn):
            saved = ctx.saved()
            preview = saved.pop("finding_preview", False)
            timing = read_timing(job, db.utcnow()) if isinstance(result, dict) else None  # R35
            if _finish(conn, jid, "done", output=json.dumps({**saved, **(result or {}), **({"read_timing": timing} if timing else {})}, default=str), error=None):
                if saved.get("retry_evidence"):
                    coding_findings.release_dependents(conn, job, preview)
                ledger.emit(conn, mid, "done", _line(result), job_id=jid, step=step)
                if mid and not ctx.dry_run:
                    m=missions._get(conn,mid)
                    card=json.loads(m["card"])
                    if (m["app"]==job["app"] and "result" in pending and step in {s["type"] for s in card.get("steps",[])}
                            and missions.work_delivered(conn,mid,card)):
                        workflow.remember(conn,mid,pending["result"],pending["verdict"],pending.get("judgement"),jid)
        if mid and not ctx.dry_run: workflow.reconcile(conn,mid)
    finally:
        _ACTIVE.pop(threading.get_ident(), None)
        workflow.request.reset(scope)
        llm.MODELS.reset(token)
        llm.JOB_ID.reset(job_token)


class NotSent(Exception):
    """Raise from an external_write `do` when the call certainly never left (for example, a local check failed before the request)."""


def _surely_not_sent(e: Exception) -> bool:
    if isinstance(e, (NotSent, ValueError, KeyError, TypeError, AttributeError, FileNotFoundError)):
        return True
    try:
        import httpx
        if isinstance(e, httpx.HTTPStatusError):
            return 400 <= e.response.status_code < 500 and e.response.status_code != 408
        if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
            return True
        import re  # a service that answered "no" (HTTP 4xx, said in the message) did not write
        m = re.search(r"\bHTTP (4\d\d)\b", str(e))
        return bool(m and m.group(1) != "408")
    except ImportError:  # pragma: no cover
        return False


def _set_output(ctx: Ctx, out: dict) -> None:
    ctx.conn.execute("UPDATE job SET output=?, updated_at=? WHERE id=?", (json.dumps(out, default=str), db.iso(), ctx.job["id"]))


def external_write(ctx: Ctx, key: str, do: Callable[[], Any], verify: Callable[[], Any]) -> Any:
    """Make an outside write exactly once. If verify() already finds the receipt, return it. Otherwise write a pending marker under `_pending`
    BEFORE the call, do() it, and store the receipt under `key` in the job output right away (so a later failure of the handler cannot lose it).
    A pending marker with no receipt means an earlier run may have written: this one pauses the job for the owner's look and never repeats the
    write. Only an error that proves nothing was sent (NotSent, a local ValueError, a refused connection) takes the marker back."""
    if ctx.dry_run:
        return {"dry_run": True, "would": key}
    receipt = verify()
    if receipt:
        return receipt
    out = output(ctx.conn, ctx.job["id"])
    if key in (out.get("_pending") or {}) and key not in out:
        raise HoldJob(f"{states.LOOK_OUTSIDE}{key}) started at {out['_pending'][key]} and no receipt came back; check before repeating it")
    out.setdefault("_pending", {})[key] = db.iso()
    _set_output(ctx, out)  # durable before the call
    try:
        receipt = do()
    except Exception as e:
        if _surely_not_sent(e):
            out = output(ctx.conn, ctx.job["id"])
            (out.get("_pending") or {}).pop(key, None)
            _set_output(ctx, out)
        raise
    out = output(ctx.conn, ctx.job["id"])
    out[key] = receipt
    (out.get("_pending") or {}).pop(key, None)
    _set_output(ctx, out)
    return receipt
