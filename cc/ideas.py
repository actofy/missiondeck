"""Ideas: what the planner noticed that needs no answer. A mission with status `idea` (no new table). The planner's order is its
ranking: when a lane or the total is full the rest are dropped, and an idea nobody promotes within `idea_days` becomes `expired`
(kept, never deleted). The owner can promote one into a card (cc/brain.py `promote`)."""
import re
from datetime import timedelta

from pydantic import BaseModel, ConfigDict

from cc import config, db, missions
from cc.templates import DraftOut, TEMPLATES

REPEAT_DAYS = 30  # an idea is not made again while a mission of that title waits, runs, was declined or lapsed this recently
OPEN = ("idea", "waiting", "approved", "running", "paused")


class IdeaOut(BaseModel):
    """An idea as the model returns it: a title, a sentence of why with the number behind it, the lane, and the template fields
    that let code build the card if the owner promotes it (no purchases: an idea costs nothing)."""
    model_config = ConfigDict(extra="forbid")
    lane: str
    template: str
    title: str
    why: str
    cites: list[str]
    theme: str
    books: list[str]
    formats: list[str]
    channels: list[str]
    per_day: int
    days: int
    page_key: str
    keywords: list[str]
    question: str


def _lim(conn=None, app: str = "demo") -> dict:
    if conn is None:
        return config.cfg()["limits"]
    from cc import prefs
    return prefs.limits(conn, app)


def _cutoff(conn=None, app: str = "demo") -> str:
    return db.iso(db.utcnow() - timedelta(days=_lim(conn, app)["idea_days"]))


def _key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def live(conn, app: str) -> list[dict]:
    """Ideas still open (younger than idea_days), newest first."""
    return missions._dicts(conn.execute("SELECT * FROM mission WHERE app=? AND status='idea' AND created_at>=? ORDER BY created_at DESC, rowid DESC",
                                        (app, _cutoff(conn, app))).fetchall())


def by_lane(conn, app: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for m in live(conn, app):
        out.setdefault(m["lane"], []).append(m)
    return out


def expire(conn, app: str) -> int:
    """Idea rows past their week become `expired`."""
    return conn.execute("UPDATE mission SET status='expired', updated_at=? WHERE app=? AND status='idea' AND created_at<?", (db.iso(), app, _cutoff(conn, app))).rowcount


def view(conn, app: str, lanes: list[str]) -> dict:
    """What the planner is told about idea slots (and the titles already stored, so it does not repeat them)."""
    held = by_lane(conn, app)
    lim = _lim(conn, app)
    return {"ideas_free_by_lane": {l: max(lim["ideas_per_lane"] - len(held.get(l, [])), 0) for l in dict.fromkeys([*lanes, *held])},
            "ideas_free_any_other_lane": lim["ideas_per_lane"], "ideas_free_total": max(lim["ideas_total"] - sum(map(len, held.values())), 0)}


def titles(conn, app: str) -> list[str]:
    return [m["title"] for m in live(conn, app)]


def seen(conn, app: str, title: str) -> bool:
    since = db.iso(db.utcnow() - timedelta(days=REPEAT_DAYS))
    rows = conn.execute(f"SELECT title,json_extract(card,'$.intake.request') AS request FROM mission WHERE app=? AND (status IN ({','.join('?' * len(OPEN))}) OR (status IN ('declined','expired') AND updated_at>=?))",
                        (app, *OPEN, since)).fetchall()
    return any(_key(r["request"]) == _key(title) if r["request"] else _key(r["title"]) == _key(title[:80]) for r in rows)


def store(conn, app: str, ideas: list[IdeaOut]) -> list[str]:
    """Keep the ideas that are new, name a template that exists and fit a free slot, in the planner's order."""
    held = by_lane(conn, app)
    count, total, ids = {l: len(v) for l, v in held.items()}, sum(map(len, held.values())), []
    for i in ideas:
        lane, title = i.lane.strip().lower(), i.title.strip()
        if (not lane or not title or not i.why.strip() or i.template not in TEMPLATES or seen(conn, app, title)
                or count.get(lane, 0) >= _lim(conn, app)["ideas_per_lane"] or total >= _lim(conn, app)["ideas_total"]):
            continue
        draft = DraftOut(**i.model_dump(exclude={"lane"}), buys=[]).to_draft()
        ids.append(missions.create(conn, app=app, lane=lane, title=title[:80], theme=draft.theme, status="idea",
                                   card={"result": title, "lane": lane, "why": i.why.strip(), "idea": True, "draft": draft.model_dump()}))
        count[lane], total = count.get(lane, 0) + 1, total + 1
    return ids
