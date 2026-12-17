"""The owner's inbox: every card that waits for him, from one function. Today's "Your turn" block and the Queue badge both read `your_turn`.
Also the one clock (Settings timezone), the days a card has waited, the 7-day set-aside for questions, and the stop-everything switch."""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from cc import config, db, jobs, ledger, phase, tplset

SET_ASIDE_DAYS = 7
ASIDE_UNTIL_DAYS = 3650  # "later" with no date: it stops counting until he brings it back
VERBS = {"yes": "Say yes or no", "answer": "Answer", "go": "Say go", "preview": "Look at the first run", "review": "Review the pull request", "look": "Take a look",
         "handoff": "Run it in a Claude session", "retry": "Retry or stop", "limit": "Raise the limit or stop", "release": "Record the release",
         "acceptance": "Check it in the release", "review_evidence": "Record what was done", "outreach_review": "Review in Scout"}
OVER = ("idea", "done", "declined", "killed", "rejected", "expired")


def zone() -> ZoneInfo:
    """The one time zone every screen uses (Settings)."""
    try:
        return ZoneInfo(config.cfg().get("timezone") or "UTC")
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


def days_waiting(created_at: str | None, now: datetime | None = None) -> int:
    """Whole calendar days since the card was made, in the one time zone. A rewrite never resets it: it counts from creation."""
    if not created_at:
        return 0
    now = now or db.utcnow()
    z = zone()
    return max(0, (now.astimezone(z).date() - db.parse_iso(created_at).astimezone(z).date()).days)


def is_set_aside(m, now_s: str) -> bool:
    return m["status"] == "waiting" and bool(m["cooldown_until"]) and m["cooldown_until"] > now_s


def your_turn(conn, app: str | None = None, now: datetime | None = None) -> list[dict]:
    """Every card in phase "you" that is not set aside, oldest first. The one list behind Today's block and the Queue badge."""
    now = now or db.utcnow()
    now_s = db.iso(now)
    w = phase.worker_state(conn, now)
    sql = "SELECT * FROM mission WHERE status NOT IN (%s)" % ",".join("?" * len(OVER)) + (" AND app=?" if app else "") + " ORDER BY created_at"
    out = []
    for m in conn.execute(sql, (*OVER, *((app,) if app else ()))).fetchall():
        if is_set_aside(m, now_s):
            continue
        card = json.loads(m["card"] or "{}")
        ph = phase.of(conn, m, w, now)
        if ph["phase"] != "you":
            continue
        q = tplset.quote(conn, card)
        out.append({"id": m["id"], "app": m["app"], "title": m["title"], "need": ph["need"], "verb": VERBS.get(ph["need"], "Look"), "why": ph["why"],
                    "days_waiting": days_waiting(m["created_at"], now), "created_at": m["created_at"], "max_usd": q["total_max_usd"], "step": ph["step"]})
    return out


def view(conn, app: str | None = None) -> dict:
    """The block as the screens read it: the list, its one count, and the clock they all use."""
    items = your_turn(conn, app)
    return {"count": len(items), "ids": [i["id"] for i in items], "items": items, "timezone": str(zone()), "window": "now", "source": "queue"}


def set_aside_old_questions(conn, now: datetime | None = None) -> list[str]:
    """A question nobody answered in 7 days is set aside (it stops counting; "Bring it back" works). Returns the ids."""
    now = now or db.utcnow()
    cut = db.iso(now - timedelta(days=SET_ASIDE_DAYS))
    now_s = db.iso(now)
    gone = []
    for m in conn.execute("SELECT id,card,cooldown_until FROM mission WHERE status='waiting' AND created_at<=?", (cut,)).fetchall():
        card = json.loads(m["card"] or "{}")
        if (m["cooldown_until"] or "") > now_s or card.get("steps") or not (card.get("question") or card.get("lane") == "decision"):
            continue
        conn.execute("UPDATE mission SET cooldown_until=? WHERE id=?", (db.iso(now + timedelta(days=ASIDE_UNTIL_DAYS)), m["id"]))
        ledger.emit(conn, m["id"], "note", f"Set aside after {SET_ASIDE_DAYS} days with no answer. It stops counting; bring it back any time.")
        gone.append(m["id"])
    return gone


def stop_everything(conn, on: bool, actor: str = "owner") -> dict:
    """On: no new step starts (the switch) and every running step is cut short now, back in the queue or paused for a look, so running reaches 0.
    Off ("Start again"): the switch clears and queued steps run by themselves."""
    db.set_setting(conn, "stop", "1" if on else "0")
    cut = []
    if on:
        for j in conn.execute("SELECT id FROM job WHERE status='running'").fetchall():
            if jobs.interrupt(conn, j["id"], why="stopped by Stop everything"):
                cut.append(j["id"])
    db.set_setting(conn, "stop.by", f"{actor} {db.iso()}")
    return {"stop": on, "interrupted": cut, "running": conn.execute("SELECT COUNT(*) FROM job WHERE status='running'").fetchone()[0]}


# ---- one "Make a card" (R22): a stable subject, no duplicate, the lane allowance --------------------------------------------------------------

def subject_key(title: str) -> str:
    """A title as a stable subject: lower case words only, so "Fix the paywall drop!" and "fix the paywall  drop" are one subject."""
    import re
    return " ".join(re.findall(r"[a-z0-9]+", (title or "").lower()))


def open_card_for(conn, app: str, title: str) -> dict | None:
    """The open card (waiting, approved, running or paused) on the same subject, if any."""
    key = subject_key(title)
    if not key:
        return None
    for r in conn.execute("SELECT id, title, status FROM mission WHERE app=? AND status IN ('waiting','approved','running','paused')", (app,)):
        if subject_key(r["title"]) == key:
            return dict(r)
    return None


def refuse_unless_room(conn, app: str, card, title: str) -> None:
    """Raise ValueError when a card on this subject is already open, or its lane has no free slot. Read in the same transaction as the insert."""
    if (dup := open_card_for(conn, app, title)):
        raise ValueError(f"A card on this is already {dup['status']} ({dup['id']}).")
    from cc import missions
    if why := missions.Room(conn, app).why_not(card, round_cap=False):
        raise ValueError(f"No room for another card: {why}.")
