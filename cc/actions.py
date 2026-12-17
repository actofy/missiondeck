"""What the owner can do with a card right now: the one list the UI draws its buttons from (`api._card` sends it as `actions`).
Each entry is {op, label, primary?, hint?}; the ops and the routes behind them are in the sweep plan's contract table. Computed from the card's status,
its phase (cc/phase.py) and the kind of its pause reason (cc/states.py), so a state with no way forward cannot hide: tests/test_actions.py walks every kind."""
import json

from cc import states, tplset

DONE = ("done", "declined", "killed", "rejected", "expired")
HINT_SELF = "It also releases by itself when the cause clears."


def _a(op: str, label: str, primary: bool = False, hint: str | None = None, **more) -> dict:
    return {"op": op, "label": label, "primary": primary, **({"hint": hint} if hint else {}), **more}


def _stop() -> dict:
    return _a("stop", "Stop the card here")


def _close() -> dict:
    return _a("close", "Close it", hint="It is already done, not needed, or a duplicate of another card.")


def _adopt(conn, m) -> list[dict]:
    """The adopt action, only where `agent.adopt_pr` would accept this card's pause."""
    from cc import agent
    return [_a("adopt_pr", "Use a pull request I made", hint="Paste the pull request's address and confirm you looked at its changes.")] if agent.adoptable(conn, m) else []


def _replan() -> dict:
    return _a("replan", "Make a new version of this card", hint="Edit the card, then approve the new one. This card closes as replaced.")


def _agent_ok(m) -> bool:
    """What `missions.agent_version` asks of a card paused on a handoff: its template has code for the agent to write, and it has no agent step yet."""
    card = m["card"] if isinstance(m["card"], dict) else json.loads(m["card"] or "{}")
    return tplset.agent_capable(card.get("template")) and tplset.AGENT_STEP not in [s.get("type") for s in card.get("steps") or []]


def _look(conn, m, ph: dict, kind: str, arg: str, r: str) -> list[dict]:
    """A `look:` pause: the agent's finding or stop, a step cut off mid-way, a pull request closed unmerged, or another step that stopped."""
    from cc import agent, decision_work, jobs
    job = jobs.held(conn, m["id"], r, last=True)
    step = job["type"] if job else ph["step"]
    if kind == "look_stopped" or r.startswith(states.LOOK_OUTSIDE):
        return [_a("clear_hold", "I checked it, run it again", True, f"{step}: {r}", job_id=job["id"] if job else None), _replan(), _close()]
    if kind == "pr_closed":
        return [*_adopt(conn, m), _replan(), _close()]
    on_agent = step == tplset.AGENT_STEP
    out = []
    if kind in ("no_change", "legacy_no_change"):
        if not (agent.investigation_report(conn, m["id"]) and decision_work.can_recover(conn, m["id"])):  # a billing recovery card does not take new evidence
            out.append(_a("retry_evidence", "Try again with new evidence", True, "The same brief runs again with what you add. Evidence never widens the scope."))
    elif not on_agent:
        return [_a("retry", "Try again", True, f"{step} stopped: {arg.strip()}"), _close()]
    elif not arg.startswith(states.AGENT_LOOPS):  # stopped on an error, a time limit or failed checks: another run may do better
        out.append(_a("retry", "Try again", True))
    out += _adopt(conn, m)
    if on_agent:
        if cursor := _cursor(conn, m["id"]):
            out.append(cursor)
    return [*out, _replan(), _close()]


def _cursor(conn, mid: str) -> dict | None:
    from cc import agent
    try:
        handoff = agent.cursor_handoff(conn, mid)
    except Exception:  # noqa: BLE001 - a missing worktree is only a missing button
        return None
    return _a("cursor_edits", "Check my Cursor edits") if handoff and handoff.get("can_verify") else None


def _paused(conn, m, ph: dict) -> list[dict]:
    r = m["pause_reason"] or ""
    kind, arg = states.split(r)
    if kind in ("preview", "ask") and ph["need"] == "retry":
        return [_a("retry", "Try again", True, ph["why"])]
    if kind == "preview":
        return [*([_a("go", "Start the coding agent" if ph["step"] == tplset.AGENT_STEP else "Go", True)] if ph["need"] == "preview" else []), *_adopt(conn, m)]
    if kind == "ask":
        return [*([_a("go", "Go", True, ph["why"])] if ph["need"] == "go" else []), *_adopt(conn, m)]
    if kind == "evidence":
        return [_a("record_delivery", "Record what was done", True), *_adopt(conn, m)]
    if kind == "handoff":
        return [*_adopt(conn, m), *([_a("agent_version", "Make an agent version", hint="The agent writes the change and opens a draft pull request.")] if _agent_ok(m) else []),
                _a("resume", "I ran it in a Claude session"), _close()]
    if kind == "review":
        from cc import jobs
        job = jobs.held(conn, m["id"], r, tplset.AGENT_STEP)
        adopted = bool(job and jobs.output(conn, job["id"]).get("adopted"))
        return [_a("merged", "I merged it", True, "You adopted this pull request. Say it is merged to go on." if adopted else "The agent opened a draft pull request. Merge it, then say so.")]
    if kind in ("look", "no_change", "legacy_no_change", "look_stopped", "pr_closed"):
        return _look(conn, m, ph, kind, arg, r)
    if kind == "stalled":
        return [_a("retry", "Try again", True, r)]
    if kind == "claude_limit":
        return [_a("raise_limit", "Raise this card's Claude limit", True, "Only this card's own limit. Resume does not refill it."), _replan(), _close()]
    if kind == "month_cap":
        return [_a("resume", "Resume", True, f"{r}. It frees itself on the 1st of the month. To go on sooner, the owner raises caps_monthly_usd in config.yaml, then press Resume.")]
    if kind == "plan":
        return [_replan(), _close()]
    if kind in ("slot", "lock", "daily", "no_slot", "review_slots"):
        return [_a("resume", "Resume", True, HINT_SELF)]
    if kind == "billing_ended":  # the follow-up ended without confirming delivery: Resume reads it again, or close it
        return [_a("resume", "Resume", True, "Reads the follow-up again. A later check that confirms delivery closes the card."), _close()]
    if kind in ("gmail", "stop"):
        return [_a("resume", "Resume", True, "Sign in to Gmail again, then Resume." if kind == "gmail" else "Turn Stop everything off first.")]
    if ph["phase"] in ("results", "blocked") and ph["need"] is None:  # a follow-up the engine handles itself (billing): close it or stop it
        return [_close()]
    return [_a("retry", "Try again", True, r)]


def _running(conn, m, ph: dict) -> list[dict]:
    need = ph["need"]
    if need == "retry":
        return [_a("retry", "Try again", True, ph["why"])]
    if need in ("release", "acceptance"):
        return [_a("record_release", "Record the release evidence", True)]
    if need == "review_evidence":
        return [_a("record_delivery", "Record what was done", True)]
    if need == "outreach_review":
        return [_a("scout", "Review it in Scout", True)]
    return []


def for_card(conn, m, ph: dict) -> list[dict]:
    """The owner's actions on this card now, the main one first. [] for a card that is finished (or an idea). Every card still alive but a waiting one
    can be stopped (a waiting card is answered, approved or declined on the plan tab)."""
    status = m["status"]
    if status in DONE or status == "idea":
        return []
    if status == "waiting":
        if ph["need"] == "answer":
            return [_a("answer", "Open the plan", True)]
        return [_a("approve", "Open the plan", True)] if ph["need"] == "yes" else [_replan()]  # blocked by what it needs first: change the card
    out = _paused(conn, m, ph) if status == "paused" else _running(conn, m, ph)
    return [*out, _stop()]
