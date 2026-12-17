"""The run ledger: one line per thing that happened to a card, so the Queue can show a run as it goes."""
import contextvars
import json

from cc import db

KINDS = ("lease", "stage", "model", "tool", "note", "check", "done", "error", "pause", "stall", "you", "start", "resume", "wait", "result", "agent")


# Who is pressing (R42): the web layer sets it from the X-CC-Actor header; the interface sends "owner-ui", a script that sends nothing is "unattributed".
ACTOR = contextvars.ContextVar("cc_actor", default=None)


def emit(conn, mission_id, kind: str, text: str, *, job_id=None, step=None, cost: float = 0.0, data=None):
    """Add a line. Never raises: the ledger must not break a job. Returns the new id, or None."""
    if not mission_id:
        return None
    if kind == "you":  # every "you" event says who: a yes by an AI session must not look like his
        data = {**(data if isinstance(data, dict) else {}), "actor": ACTOR.get() or "engine"}
    try:
        cur = conn.execute("INSERT INTO run_event(mission_id,job_id,at,kind,step,text,cost_usd,data) VALUES(?,?,?,?,?,?,?,?)",
                           (mission_id, job_id, db.iso(), kind, step, str(text)[:500], float(cost or 0.0),
                            json.dumps(data, default=str) if data is not None else None))
        return cur.lastrowid
    except Exception:  # noqa: BLE001
        return None


def events(conn, mission_id: str, after: int = 0, limit: int = 300) -> list[dict]:
    """The lines after id `after`, oldest first."""
    out = []
    for r in conn.execute("SELECT * FROM run_event WHERE mission_id=? AND id>? ORDER BY id LIMIT ?", (mission_id, after, limit)):
        d = dict(r)
        d["data"] = json.loads(d["data"]) if d["data"] else None
        out.append(d)
    return out
