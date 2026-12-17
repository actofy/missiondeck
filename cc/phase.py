"""Where a card is in its life, and what (if anything) the owner must do. Cheap: one job query per card, plus two settings."""
import json
from datetime import datetime

from cc import config, db, jobs, missions, preflight, states, tplset

WORKER_ON_S = 30  # a worker beat younger than this means the worker is on


def _replaced(m) -> bool:
    """A card closed because he or the agent made a new version of it (R68): it was not a "no"."""
    try:
        return m["decline_reason"] == "tweaked"
    except (KeyError, IndexError):
        return False


def _closed_note(m) -> str | None:
    """What the owner wrote when he closed the card as already done, not needed or a duplicate (missions.close_as)."""
    try:
        result = json.loads(m["result"] or "{}")
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return result.get("summary") if isinstance(result, dict) and result.get("closed_as") else None


def worker_state(conn, now: datetime | None = None) -> dict:
    """{on, heartbeat_s, job_id}: `on` means the always-on worker beat in the last 30 seconds."""
    now = now or db.utcnow()
    age = db.age_s(db.get_setting(conn, "worker.heartbeat"), now)
    return {"on": age is not None and age < WORKER_ON_S, "heartbeat_s": None if age is None else max(0, int(age)), "job_id": db.get_setting(conn, "worker.job") or None}


def _day(at: str) -> str:
    d = db.parse_iso(at)
    return f"{d.strftime('%b')} {d.day}"


def _out(phase, why, need=None, step=None, heartbeat_s=None, handoff_path=None, pr_url=None) -> dict:
    return {"phase": phase, "need": need, "why": why, "step": step, "heartbeat_s": heartbeat_s, "handoff_path": handoff_path, "pr_url": pr_url}


def of(conn, m, worker: dict | None = None, now: datetime | None = None, pre: dict | None = None) -> dict:
    """phase, need, why, step, heartbeat_s, handoff_path, pr_url for one mission row (or dict). `pre` is the card's preflight when the caller has it."""
    now = now or db.utcnow()
    status, reason = m["status"], m["pause_reason"]
    card = m["card"] if isinstance(m["card"], dict) else json.loads(m["card"] or "{}")
    if status == "idea":
        return _out("idea", "An idea. Not a plan yet.")
    if status in ("done", "declined", "killed", "rejected", "expired"):
        if status == "declined" and _replaced(m):
            return _out("done", "Replaced by a new version of this card.")
        if note := _closed_note(m):
            return _out("done", f"Closed: {note}")
        return _out("done", {"done": "Finished.", "declined": "You said no.", "killed": "Stopped.", "rejected": "Turned down at review.", "expired": "Expired."}[status])
    if status == "waiting":
        if m["lane"] == "decision" or not card.get("steps"):
            return _out("you", "A question for you.", "answer")
        if card.get("steps") and (why := preflight.why_not(pre or preflight.check(conn, card, m["app"]))):
            return _out("blocked", why)
        return _out("you", "Needs your yes before it runs.", "yes")
    if status == "paused":
        return _paused(conn, m, card, reason or "", worker, now)
    return _working(conn, m, worker, now)


def _paused(conn, m, card: dict, r: str, worker: dict | None, now: datetime) -> dict:
    """A paused card: what it waits for, by the kind of its reason (cc/states.py)."""
    kind, arg = states.split(r)
    if kind == "slot":
        n = missions.running_slots(conn)
        return _out("ready", f"Waits for a running slot: {n} of {missions.limits_for(conn, m['app'])['running_missions']} in use.")
    if kind in ("preview", "ask"):
        failed = conn.execute("SELECT type,error FROM job WHERE mission_id=? AND status='failed' ORDER BY seq,id LIMIT 1", (m["id"],)).fetchone()
        if failed:
            return _out("you", f"{failed['type']} failed: {failed['error'] or 'no reason recorded'}", "retry", step=failed["type"])
    if kind == "preview":
        # Compilation, gathering and preparation can already be running before the held step.
        if conn.execute("SELECT 1 FROM job WHERE mission_id=? AND status IN ('queued','running') AND seq < "
                        "COALESCE((SELECT MIN(seq) FROM job WHERE mission_id=? AND status='paused' AND error=?), 0) LIMIT 1",
                        (m["id"], m["id"], states.HOLD_PREVIEW)).fetchone():
            return _working(conn, m, worker, now)
        held = jobs.held(conn, m["id"], states.HOLD_PREVIEW)
        step = held["type"] if held else None
        return _out("you", "Review the brief before the coding agent starts." if step == tplset.AGENT_STEP else "Look at the first run, then say go.", "preview", step=step)
    if kind == "ask":
        if not conn.execute("SELECT 1 FROM job WHERE mission_id=? AND status IN ('queued','running') LIMIT 1", (m["id"],)).fetchone():
            return _out("you", f"Waiting for your go before {tplset.label(arg)}.", "go", step=arg)
        return _working(conn, m, worker, now)  # the steps before it are still running
    from cc import workflow
    if hold := workflow.managed_pause(m, card):
        return _out(hold["phase"], hold["why"], step=hold["step"])
    if kind == "evidence":
        held = jobs.held(conn, m["id"], r)
        return _out("you", arg, "review_evidence", step=held["type"] if held else "decision.verify")
    if kind == "handoff":
        return _out("you", f"Needs a Claude session: {arg.strip()}", "handoff", handoff_path=arg.strip())
    if kind == "review":
        url = arg.strip()
        adopted = (jobs.output(conn, j["id"]) if (j := jobs.held(conn, m["id"], r, tplset.AGENT_STEP)) else {}).get("adopted")
        return _out("you", f"You adopted this pull request: {url}. Say you merged it to go on." if adopted else f"The agent opened a draft pull request: {url}",
                    "review", step=tplset.AGENT_STEP, pr_url=url)
    if kind in ("look", "no_change", "legacy_no_change", "look_stopped", "pr_closed"):
        return _look(conn, m, r, kind, arg)
    if kind == "stalled":
        return _out("you", r, "retry")
    if kind in (None, "plan") and "check" in r.lower() and "fail" in r.lower():
        return _out("you", r, "retry")
    if kind == "claude_limit":
        return _out("you", r, "limit")  # the card's own limit: the owner may raise it
    if kind == "plan":
        return _out("you", f"{r}. Only a new version of this card can change that.", "replan")
    clearing = missions.self_clearing(conn, m)  # REVIEW R20: waits, then lets go by itself on the tick
    if kind == "month_cap":
        return _out("ready", f"{r}. Tries again by itself in a new month.") if clearing else _out("blocked", f"{r}. It frees itself on the 1st of the month.")
    if kind == "lock":
        return _out("ready", "Waits for the lock to clear, then starts by itself." if clearing else f"{r}. Starts by itself when that clears.")
    if kind in ("daily", "no_slot", "review_slots"):
        return _out("ready", f"{r}. Tries again tomorrow by itself." if clearing else f"{r}. Starts by itself when that clears.")
    if kind in ("gmail", "stop") or "not signed in" in r.lower() or "gmail" in r.lower() or not r:  # signed out or stopped on purpose: said plainly (Resume is in the card's actions)
        return _out("blocked", r or "Paused.")
    return _out("you", r, "retry")  # REVIEW R20: every other pause has a button ("Try again")


def _look(conn, m, r: str, kind: str, arg: str) -> dict:
    """A `look:` pause: the agent's finding, a step cut off mid-way, a pull request closed unmerged, or any other step that stopped for the owner."""
    from cc import agent
    job = jobs.held(conn, m["id"], r, last=True)
    step = job["type"] if job else tplset.AGENT_STEP
    if finding := agent.investigation_report(conn, m["id"]):
        return _out("you", finding["reason"], "look", step=tplset.AGENT_STEP)
    if kind == "look_stopped" or r.startswith(states.LOOK_OUTSIDE):
        return _out("you", f"{step} was cut off while it may have been changing something outside. Check what happened, then say you checked. {arg.strip()}".strip(), "look", step=step)
    if kind == "pr_closed":
        return _out("you", f"The pull request was closed without merging: {arg.strip()}", "look", step=step)
    text = arg.strip() or "It needs a look."
    if step == tplset.AGENT_STEP:
        return _out("you", text if kind == "look" and arg.strip() else "The agent needs a look.", "look", step=step)
    return _out("you", f"{step} stopped: {text}", "retry", step=step)  # a check or a push, not the agent


def _working(conn, m, worker: dict | None, now: datetime) -> dict:
    """An approved or running mission (or one stopped before a step it asks about while earlier steps still run): by its jobs."""
    worker = worker or worker_state(conn, now)
    rows = conn.execute("SELECT type, status, run_after, heartbeat_at, locked_at, error, input FROM job WHERE mission_id=? "
                        "AND status IN ('running','queued','failed','paused') ORDER BY seq, id", (m["id"],)).fetchall()
    running = [j for j in rows if j["status"] == "running"]
    if running:
        j = running[0]
        age = db.age_s(j["heartbeat_at"] or j["locked_at"], now)
        age = None if age is None else max(0, int(age))
        if age is not None and age >= jobs.STALL_AFTER:
            return _out("stalled", f"{j['type']} stopped answering {age} s ago.", step=j["type"], heartbeat_s=age)
        return _out("running", f"Working on {j['type']}.", step=j["type"], heartbeat_s=age)
    if m["lane"] == "outreach":
        from cc import outreach
        if any(j["type"] == "outreach.send" and j["status"] == "paused" and j["error"] == outreach.PREVIEW_HOLD for j in rows):
            return _out("you", "An email is waiting for review in Scout.", "outreach_review", step="outreach.send")
        if conn.execute("SELECT 1 FROM outreach_touch WHERE mission_id=? AND channel='call' AND status='ready' LIMIT 1", (m["id"],)).fetchone():
            return _out("you", "Record the call outcome in Scout.", "outreach_review", step="outreach.call")
    failed = [j for j in rows if j["status"] == "failed"]
    if failed:
        return _out("you", f"{failed[0]['type']} failed: {(failed[0]['error'] or 'no reason given')[:160]}", "retry", step=failed[0]["type"])
    queued = [j for j in rows if j["status"] == "queued"]
    due = jobs.candidates(conn, db.iso(now), 1, mission=m["id"]) if queued else []
    if due:
        if db.get_setting(conn, "stop") == "1":
            return _out("blocked", "The stop switch is on.", step=due[0]["type"])
        why = "The worker takes it within seconds." if worker["on"] else "Waits for the 15-minute timer."
        return _out("ready", why, step=due[0]["type"])
    if queued:
        # The earliest due date may belong to a blocked successor. Describe the prerequisite's own retry or clock.
        j = queued[0]
        if j["error"]:
            return _out("ready", f"{j['type']} waits to retry at {j['run_after']}. {j['error'][:150]}", step=j["type"])
        inp = json.loads(j["input"] or "{}")
        if inp.get("when") == "end":
            return _out("results", f"Waits for its result on {_day(j['run_after'])}.", step=j["type"])
        return _out("ready", f"Next step is scheduled for {j['run_after']}.", step=j["type"])
    held = [j for j in rows if j["status"] == "paused"]
    if held:
        return _out("blocked", held[0]["error"] or "A step is paused.", step=held[0]["type"])
    card = m["card"] if isinstance(m["card"], dict) else json.loads(m["card"] or "{}")
    from cc import product
    if product.requires_release(card) and missions.work_delivered(conn, m["id"], card):
        proof = product.verification_for(conn, m["app"], m["id"])
        if proof["state"] == "awaiting_release":
            return _out("you", "Record the deployed version, reviewed change and passing checks.", "release")
        if proof["state"] in {"awaiting_acceptance", "failed"}:
            return _out("you", "Production check failed. Record a passing check before closure." if proof["state"] == "failed"
                        else "Verify the feature in the deployed version and attach the result.", "acceptance")
        return _out("results", f"Production check recorded. The scheduled review can close this task from {proof['due_at']} when the required evidence is available.")
    from cc import workflow
    status=workflow.snapshot(conn,m,card)["state"]
    if status=="invalid_policy":return _out("blocked","The outcome checks on this plan are invalid. Review its configuration.")
    if status=="awaiting_outcome":return _out("you","The approved steps ran. Record the outcome and its evidence to close the task.","review_evidence")
    if status in {"awaiting_measurement","awaiting_evidence","observing","ready"}:
        return _out("results",{"awaiting_measurement":"Waiting for the approved measurement.","awaiting_evidence":"Waiting for the required outcome evidence.","observing":"Waiting for the observation window.","ready":"The approved checks passed. Finalizing the result."}[status])
    return _out("ready", "Nothing queued.")
