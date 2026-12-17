"""The one system for coding findings: a no-change report is classified, shown, and retried with new evidence, whether it came from the agent
worker, a handler's NoCodeChange or a manual handoff. The agent keeps writing its report (`agent._save_investigation`) and the older excerpts' history
(`agent.legacy_details`); everything else about a finding lives here."""
import json
import re

from cc import config, db, missions, states

HANDOFF, NO_CHANGE, LEGACY = states.HANDOFF, states.NO_CHANGE, states.LEGACY_NO_CHANGE
CATEGORIES = {"SCOPE_CONFLICT", "ALREADY_SATISFIED", "MISSING_EVIDENCE"}
REPORT_LIMIT = 16_384
REPORT_INSTRUCTIONS = ("If no code changes, start your report with SCOPE_CONFLICT, ALREADY_SATISFIED, "
                       "or MISSING_EVIDENCE, followed by a colon and the reason. Include the evidence you inspected "
                       "and which checks you ran. Return the report to the queue.")
LEAD_LINES = 3  # how many non-empty lines at the top of a report may name its category
LABEL = re.compile(r"^(SCOPE[_ ]CONFLICT|ALREADY[_ ]SATISFIED|MISSING[_ ]EVIDENCE)\b\s*[:.\-\u2013\u2014]?\s*(.*)$", re.I)
PLAIN = {  # conservative plain-language equivalents of the labels, for reports that did not use them
    "scope_conflict": ("precondition fails", "deliberately", "conflicts with", "conflict with"),
    "already_satisfied": ("already present", "already satisfied", "already in place", "already covered", "found no fault"),
    "missing_evidence": ("missing evidence", "not enough evidence", "need more evidence"),
}


class NoCodeChange(Exception):
    """A coding handler can raise this with its report instead of returning a successful output."""


def _lead_lines(report: str) -> list[str]:
    """The first few non-empty lines with markdown marks (bold, code ticks, heading, quote and list marks) taken off."""
    lines = (re.sub(r"^[\s#>\-_|]+", "", re.sub(r"[*`]+", "", ln)).strip() for ln in str(report).splitlines())
    return [ln for ln in lines if ln][:LEAD_LINES]


def describe(report: str) -> tuple[str, str]:
    """(category, reason): the label the report starts with (bold, headings, case and a space for the underscore are all fine), else a plain-language
    equivalent in its first lines when exactly one category fits, else "unclassified" with the first line as the reason."""
    lead = _lead_lines(report)
    for i, line in enumerate(lead):
        if m := LABEL.match(line):
            reason = m[2].strip() or (lead[i + 1] if i + 1 < len(lead) else "")
            if reason:
                return m[1].lower().replace(" ", "_"), reason[:480]
    text = " ".join(lead).lower()
    hits = [k for k, words in PLAIN.items() if any(w in text for w in words)]
    return (hits[0] if len(hits) == 1 else "unclassified"), (lead[0][:480] if lead else "The coding session left no explanation.")


def _store(conn, job, report, *, handoff=None, preview=False):
    body = config.redact(report.strip())
    category, reason = describe(body)
    stamp = db.utcnow().isoformat()
    finding = {"state": "no_change", "job_id": job["id"], "recorded_at": stamp,
               "category": category, "reason": reason, "body": body[:REPORT_LIMIT], "truncated": len(body) > REPORT_LIMIT}
    out = json.loads(job["output"] or "{}")
    out["investigation"] = finding
    if preview:
        out["finding_preview"] = True
    if handoff is not None:
        out["finding_handoff"] = handoff
    pause = NO_CHANGE + reason
    conn.execute("UPDATE job SET status='paused',locked_at=NULL,error=?,output=?,updated_at=? WHERE id=?",
                 (pause, json.dumps(out), db.iso(), job["id"]))
    missions.pause(conn, job["mission_id"], pause)


def worker_stopped(conn, job, report):
    with db.tx(conn):
        from cc import jobs
        lease = jobs._LEASE.get()  # a stale run (its lease taken over) must not record a finding, as _finish refuses it
        live = conn.execute("SELECT * FROM job WHERE id=? AND status='running' AND dry_run=0" + (" AND worker=?" if lease else ""),
                            (job["id"], *((lease,) if lease else ()))).fetchone()
        if not live:
            return
        mission = missions.get(conn, live["mission_id"])
        preview = mission["status"] == "paused" and mission["pause_reason"] == "preview"
        if mission["status"] in ("running", "approved") or preview:
            _store(conn, live, report, preview=preview)
            # Keep subsequent steps pending across this investigation. Leave unrelated holds alone.
            conn.execute("UPDATE job SET status='paused',error=?,updated_at=? WHERE mission_id=? AND seq>? AND status='queued'",
                         (_hold(live["id"]), db.iso(), live["mission_id"], live["seq"]))
        else:
            # The owner may have stopped the mission during the coding session.
            conn.execute("UPDATE job SET status='paused',locked_at=NULL,error=?,updated_at=? WHERE id=?",
                         (NO_CHANGE + describe(config.redact(report))[1], db.iso(), live["id"]))


_hold = states.coding_hold


def release_dependents(conn, job, preview):
    if preview:
        conn.execute("UPDATE mission SET status='paused',pause_reason='preview',updated_at=? WHERE id=? AND status='running'",
                     (db.iso(), job["mission_id"]))

    conn.execute("UPDATE job SET status='queued',error=NULL,updated_at=? WHERE mission_id=? AND status='paused' AND error=?",
                 (db.iso(), job["mission_id"], _hold(job["id"])))


def handoff_file(path: str):
    """The brief a stored path names, as this install holds it: a path written inside an old release folder (`.../data/handoffs/<card>.md` under
    `~/cc-releases/<release>/`) is the same file name under `config.handoffs_dir()`; any other path is left alone."""
    from pathlib import Path
    p = Path(path)
    return config.handoffs_dir() / p.name if p.parent.name == "handoffs" else p


def _finding(conn, job, out, pause):
    """The finding behind a no-change pause. Reads what the agent saved (`investigation`), the older worker's excerpt kept in the pause text, and,
    for that excerpt, the run lines around it (`agent.legacy_details`). The category and reason are always read again from the body."""
    stored = out.get("investigation") or {}
    legacy = pause.startswith(LEGACY)
    # Read the older worker's excerpts, too. Never replay a known no-change stop just because its full report is absent.
    body = config.redact(stored.get("body") or (pause.removeprefix(NO_CHANGE) if pause.startswith(NO_CHANGE) else pause.removeprefix(LEGACY).removeprefix(". It said: ")))
    category, reason = describe(body)
    extra = {}
    if legacy and not stored:
        from cc import agent
        extra = agent.legacy_details(conn, job)
    return {**extra, **{k: stored[k] for k in ("checks", "repo", "model", "cost_usd", "tool_uses") if k in stored}, "mode": "finding", "state": "no_change",
            "job_id": job["id"], "recorded_at": stored.get("recorded_at") or job["updated_at"], "category": category, "reason": reason,
            "body": body[:REPORT_LIMIT], "truncated": bool(stored.get("truncated") or (legacy and len(body) >= 200)), "historical_excerpt": bool(legacy and not stored)}


def _current(conn, mission):
    """Match the precise step holding this card: (job, its output, the handoff or finding). Some legacy handoffs finished writing their brief before pausing."""
    pause = mission["pause_reason"] or ""
    if mission["status"] != "paused" or not pause.startswith((HANDOFF, NO_CHANGE, LEGACY)):
        return None
    rows = conn.execute("SELECT * FROM job WHERE mission_id=? AND app=? AND dry_run=0 AND status IN ('paused','done') ORDER BY seq DESC,id DESC",
                        (mission["id"], mission["app"]))
    for job in rows:
        out = json.loads(job["output"] or "{}")
        held = job["status"] == "paused" and job["error"] == pause
        if pause.startswith(HANDOFF):
            written = job["status"] == "done" and job["type"] == "product.handoff" and handoff_file(out.get("handoff_path") or "") == handoff_file(pause[len(HANDOFF):])
            if held or written:
                return job, out, {"mode": "handoff", "job_id": job["id"], "recorded_at": out.get("retry_at") or job["updated_at"],
                                  "retry_context": retry_context(out)}
        elif held:
            return job, out, _finding(conn, job, out, pause)
    return None


def view(conn, mission):
    """The handoff or finding this card waits at, for the interface: {"mode": "handoff" | "finding", job_id, recorded_at, ...}; None when it waits at neither."""
    current = _current(conn, mission)
    return current[2] if current else None


def report(conn, mission_id: str):
    """The finding (no-change report) this paused card waits at, or None. The agent worker's, a handler's and an older worker's excerpt all read the same."""
    row = conn.execute("SELECT * FROM mission WHERE id=?", (mission_id,)).fetchone()
    found = view(conn, row) if row else None
    return found if found and found["mode"] == "finding" else None


def retry_context(output):
    if not output.get("retry_evidence"):
        return ""
    return ("Evidence for the original approved brief. A scope change needs its own plan.\nPrevious finding:\n"
            + (output.get("investigation") or {}).get("body", "")[:REPORT_LIMIT]
            + "\nNew evidence:\n" + output["retry_evidence"])


def _reviewed(conn, mid, app, job_id, stamp, mode):
    mission = missions.get(conn, mid)
    if mission["app"] != app:
        raise KeyError(mid)
    current = _current(conn, mission)
    if not current or (current[2]["mode"], current[2]["job_id"], current[2]["recorded_at"]) != (mode, job_id, stamp):
        raise ValueError("This coding step changed. Review the latest finding or handoff.")
    card = json.loads(mission["card"])
    job = current[0]
    steps = card.get("steps") or []
    if (mission["approved_sig"] != missions.card_sig(card) or not 0 <= job["seq"] < len(steps)
            or steps[job["seq"]]["type"] != job["type"] or (steps[job["seq"]].get("input") or {}) != json.loads(job["input"] or "{}")):
        raise ValueError("This step is no longer covered by the original approval.")
    return mission, *current


def report_handoff(conn, mid, app, job_id, stamp, report):
    if not report.strip() or len(report) > REPORT_LIMIT:
        raise ValueError("Describe why no code changed in up to 16384 characters.")
    with db.tx(conn):
        mission, job, _, _ = _reviewed(conn, mid, app, job_id, stamp, "handoff")
        _store(conn, job, report, handoff={"pause": mission["pause_reason"], "status": job["status"], "error": job["error"]})


def retry(conn, mid, app, job_id, stamp, evidence):
    """Attach new evidence to the reviewed attempt without changing the signed brief or its budget. The agent's finding goes back to the agent worker
    (the card's limit and ledger stay); a manual handoff goes back to its owner. Returns the card's status: "running" or "paused"."""
    from cc import jobs, ledger
    note = config.redact(evidence.strip())
    if not note or len(evidence) > 1000:
        raise ValueError("Describe the new evidence in up to 1000 characters.")
    with db.tx(conn):
        _, job, out, finding = _reviewed(conn, mid, app, job_id, stamp, "finding")
        if note == out.get("retry_evidence") or any(r["new_evidence"] == note for r in out.get("finding_history", [])):
            raise ValueError("This evidence was already used. Review the latest finding.")
        now = db.iso()
        conn.execute("UPDATE mission SET status='running',pause_reason=NULL,updated_at=? WHERE id=?", (now, mid))
        ok, why = missions.authorize(conn, job, mutate=False)
        if not ok:
            raise ValueError(why)
        original = out.pop("finding_handoff", None)
        if not original and job["type"] not in jobs.types():
            raise ValueError("The original coding handler is unavailable. The card remains paused.")
        saved = {k: v for k, v in finding.items() if k != "mode"}
        if finding["historical_excerpt"]:
            ledger.emit(conn, mid, "agent", "Kept the historical finding before retry.", job_id=job_id, step=job["type"], data={"investigation": saved})
        entry = out.get("investigation") or saved
        out.setdefault("finding_history", []).append({"investigation": entry, "new_evidence": note})
        out.pop("adopt_request", None)  # evidence goes back to the coding run, not to an adoption that was asked for earlier
        out.update(investigation=entry, retry_evidence=note, retry_at=db.utcnow().isoformat())
        status, error = "queued", None
        if original:
            # A manual retry returns the brief to the owner. Queuing the handoff here would count the existing file as finished work.
            status, error = original["status"], original["error"]
            missions.pause(conn, mid, original["pause"])
        else:
            ledger.emit(conn, mid, "resume", "Retry requested with new evidence.", job_id=job_id, step=job["type"], data={"evidence": note, "finding_at": stamp})
        conn.execute("UPDATE job SET status=?,error=?,run_after=?,updated_at=?,output=? WHERE id=?",
                     (status, error, now, now, json.dumps(out), job_id))
        return "paused" if original else "running"
