"""The Whiteboard: the posting engine drawn as a team of agents, every one live (GET /api/v1/whiteboard).

An agent is one kind of step ("unit.draw_picture" is the Illustrator). Agents sit in six stages and ten roles, in pipeline order.
The side panels (logs, stores, charts, lanes, queue, memory) are small reads of what the engine already keeps.
It only reads: starting, stopping and approving stay on the Queue. Each panel is read on its own, so one bad read leaves the rest.
"""
import json
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from cc import config, db, jobs, logs, states

# (id, name, stage, role, step types). The posting engine's own vocabulary, in pipeline order.
AGENTS = [
    ("decode_source", "Source decoder", "research", "research", ["unit.decode_source"]),
    ("pick_moment", "Moment picker", "research", "research", ["unit.pick_moment"]),
    ("reel_puller", "Reel puller", "research", "research", ["reels.pull"]),
    ("source_fetch", "Source fetch", "research", "research", ["sources.fetch"]),
    ("market_ingest", "Market reader", "market", "market", ["market.ingest"]),
    ("lane_run", "Lane fetcher", "market", "market", ["button.market_lane_run", "button.market_run"]),
    ("retro", "Retro", "market", "market", ["retro.run"]),
    ("write_script", "Script writer", "script", "scripts", ["unit.write_script"]),
    ("reel_writer", "Hook writer", "script", "hooks", ["reels.write", "longform.write", "pins.write"]),
    ("split_scenes", "Scene splitter", "script", "scenes", ["unit.split_scenes"]),
    ("parts", "Parts maker", "script", "scenes", ["unit.part"]),
    ("draw", "Illustrator", "video", "pictures", ["unit.draw_picture"]),
    ("speak", "Voice", "video", "voice", ["unit.speak"]),
    ("render_clip", "Clip renderer", "video", "render", ["unit.render_clip"]),
    ("reel_render", "Reel renderer", "video", "render", ["reels.render"]),
    ("studio_render", "Studio renderer", "video", "render", ["studio.render"]),
    ("stitch", "Stitcher", "edit", "render", ["unit.stitch"]),
    ("check_reel", "Reel checker", "edit", "check", ["unit.check_reel", "reels.check"]),
    ("other_checks", "Pin and studio checker", "edit", "check", ["pins.check", "studio.check", "longform.check"]),
    ("book", "Scheduler", "post", "post", ["reels.book", "pins.book", "studio.book", "longform.book"]),
    ("comment", "Commenter", "post", "post", ["youtube.comment"]),
    ("measure", "Analytics loop", "post", "post", ["reels.measure", "pins.measure", "longform.measure", "button.posts_confirm", "button.numbers_refresh"]),
    ("result", "Lesson writer", "post", "post", ["reels.result", "pins.result", "longform.result", "multiply.result"]),
]
STAGES = [("research", "Researcher"), ("market", "Market Researcher"), ("script", "Script Writer & Hooks"),
          ("video", "Video Generator"), ("edit", "Video Editor"), ("post", "Approval & Post")]
ROLES = [("research", "Research"), ("market", "Market"), ("scripts", "Scripts"), ("hooks", "Hooks"), ("scenes", "Scenes"),
         ("pictures", "Pictures"), ("voice", "Voice"), ("render", "Render"), ("check", "Check"), ("post", "Post")]

# ---- the other lanes' boards: the same screen with their own agents. A step type sits on exactly one board. An agent with no step type is a
# "phase": a named part of one run (the search loop), free rules, or CPP Studio's designs. cc/boards.py reads its state. -----------------------
SEARCH_AGENTS = [
    ("search_loop", "Loop runner", "read", "read", ["button.search_run"]),
    ("search_pages", "Page reader", "read", "read", []),
    ("search_visits", "Visit reader", "read", "read", []),
    ("search_ask", "Engine asker", "ask", "ask", []),
    ("search_panel", "Panel asker", "ask", "ask", ["aeo.panel"]),
    ("search_gaps", "Gap finder", "find", "find", []),
    ("search_winners", "Winner reader", "find", "find", []),
    ("search_cards", "Card maker", "find", "plan", []),
    ("search_write", "Page writer", "write", "write", ["web.write"]),
    ("search_handoff", "Site handoff", "handoff", "handoff", ["web.handoff"]),
    ("search_result", "Result reader", "measure", "measure", ["web.result"]),
    ("search_measure", "28-day measure", "measure", "measure", []),
]
STORE_AGENTS = [
    ("aso_read", "Store reader", "read", "read", ["button.stores_refresh"]),
    ("aso_fetch", "Fact fetcher", "read", "read", ["button.stores_fetch"]),
    ("aso_rules", "Rule finder", "find", "find", []),
    ("aso_ask", "Asker", "find", "find", ["aso.ask"]),
    ("aso_cards", "Card maker", "find", "plan", ["aso.cards"]),
    ("aso_write", "Listing writer", "write", "write", ["aso.write"]),
    ("aso_check", "Limit checker", "check", "check", ["aso.check"]),
    ("aso_push", "Pusher", "push", "push", ["store.push"]),
    ("aso_handoff", "Handoff", "push", "push", ["store.handoff"]),
    ("aso_measure", "Measurer", "measure", "measure", ["aso.measure"]),
    ("aso_result", "Verdict", "measure", "measure", ["aso.result"]),
]
CPP_AGENTS = [
    ("cpp_diagnose", "Page diagnoser", "diagnose", "diagnose", ["pages.record"]),
    ("cpp_brief", "Brief writer", "brief", "brief", ["pages.brief"]),
    ("cpp_design", "Designer", "design", "design", []),
    ("cpp_build", "Page builder", "design", "build", ["pages.build"]),
    ("cpp_check", "Page checker", "check", "check", ["pages.check"]),
    ("cpp_submit", "Submitter", "publish", "publish", ["pages.submit"]),
    ("cpp_publish", "Publisher", "publish", "publish", ["cpp.publish_brief"]),
    ("cpp_readback", "Read-back checker", "publish", "publish", ["cpp.publish_readback"]),
    ("cpp_measure", "Measurer", "measure", "measure", ["pages.measure"]),
    ("cpp_result", "Verdict", "measure", "measure", ["pages.result"]),
]
BOARDS = {
    "posting": {"title": "Posting", "sub": "posting engine", "engine": "Posting Engine", "agents": AGENTS, "stages": STAGES, "roles": ROLES, "check": "check_reel"},
    "search": {"title": "Search", "sub": "SEO · AEO · GEO", "engine": "Search Engine", "agents": SEARCH_AGENTS, "check": None,
               "stages": [("read", "Read our pages"), ("ask", "Ask the engines"), ("find", "Find gaps"), ("write", "Write"), ("handoff", "Approve & hand off"), ("measure", "Measure")],
               "roles": [("read", "Read"), ("ask", "Ask"), ("find", "Find"), ("plan", "Plan"), ("write", "Write"), ("handoff", "Hand off"), ("measure", "Measure")]},
    "store": {"title": "App Store", "sub": "ASO · both stores", "engine": "Store Engine", "agents": STORE_AGENTS, "check": "aso_check",
              "stages": [("read", "Read the stores"), ("find", "Find"), ("write", "Write"), ("check", "Check"), ("push", "Approve & push"), ("measure", "Measure")],
              "roles": [("read", "Read"), ("find", "Find"), ("plan", "Plan"), ("write", "Write"), ("check", "Check"), ("push", "Push"), ("measure", "Measure")]},
    "cpp": {"title": "CPP", "sub": "custom product pages", "engine": "CPP Engine", "agents": CPP_AGENTS, "check": "cpp_check",
            "stages": [("diagnose", "Diagnose"), ("brief", "Brief"), ("design", "Design & build"), ("check", "Check"), ("publish", "Approve & publish"), ("measure", "Measure")],
            "roles": [("diagnose", "Diagnose"), ("brief", "Brief"), ("design", "Design"), ("build", "Build"), ("check", "Check"), ("publish", "Publish"), ("measure", "Measure")]},
}
# Step types that sit on no board, and where their work shows instead. A new step type must join a board or this list (tests/test_whiteboard.py).
OFF_BOARD = {
    "trial.run": "Settings (model trials)", "product.handoff": "Product board (not built)", "agent.code": "Product board (not built)", "agent.adopt": "Product board (not built)",
    "agent.fetch": "Product board (not built)", "decision.collect": "Product board (not built)", "decision.verify": "Product board (not built)",
    "billing.evidence": "Product board (not built)", "billing.assess": "Product board (not built)", "scout.run": "Outreach board (not built)",
    "outreach.arm": "Outreach board (not built)", "outreach.watch": "Outreach board (not built)", "outreach.send": "Outreach board (not built)",
    "outreach.call": "Outreach board (not built)", "outreach.result": "Outreach board (not built)",
}
BY_TYPE = {t: a[0] for b in BOARDS.values() for a in b["agents"] for t in a[4]}
BOARD_OF = {t: bid for bid, b in BOARDS.items() for a in b["agents"] for t in a[4]}


def board_types(board: str) -> list[str]:
    return [t for a in BOARDS[board]["agents"] for t in a[4]]


def available(app: str) -> list[str]:
    """The boards this workspace has: Posting always, the others when their lane is set up for it (apps/<app>.*.yaml, or CPP Studio's own app)."""
    from cc import cpp_studio, search, stores
    out = ["posting"]
    if search.configured(app):
        out.append("search")
    if stores.configured(app):
        out.append("store")
    if cpp_studio.studio_app() == app or stores.configured(app):
        out.append("cpp")
    return out
RENDER = {"clips": ("render_clip", "reel_render", "studio_render"), "pictures": ("draw",), "stitch": ("stitch",)}
CARDS_SHOWN = 6
LOG_LINES = 8
WINDOW_H = 24
QUIET_KINDS = ("lease",)


def agent_of(step_type: str) -> str | None:
    """The agent that runs this kind of step, on whichever board it sits, or None for a step on no board."""
    return BY_TYPE.get(step_type)


# A paused step's kind, from its hold text or its card's pause reason: what would let it go on.
CAP_KINDS = ("month_cap", "claude_limit", "daily")
APPROVAL_KINDS = ("preview", "ask", "review", "evidence", "handoff")


def pause_kind(error: str | None, card_reason: str | None) -> str:
    """approval (waits for the owner's yes), cap (a spend or posting limit), stop (the stop switch), else check (something to look at)."""
    if states.hold_of(error) is not None:
        return "approval"
    kind, _ = states.split(card_reason or error)
    if kind == "stop":
        return "stop"
    if kind in CAP_KINDS or (kind == "plan" and states.MONEY_RE.search(card_reason or error or "")):
        return "cap"
    return "approval" if kind in APPROVAL_KINDS else "check"


def state_of(a: dict) -> str:
    """Loudest first: stuck, needs_you, held (by a cap or the stop switch), working, queued, failed (today), done (today), idle."""
    if a["working"] and all(w["stalled"] for w in a["working"]):
        return "stuck"
    if a["paused"]:
        return "needs_you"
    if a["held_n"]:
        return "held"
    if a["working"]:
        return "working"
    if a["queued"]:
        return "queued"
    if a["failed_24h"] and (a["last"] or {}).get("status") == "failed":
        return "failed"
    return "done" if a["done_24h"] else "idle"


def _title_sql() -> str:
    return "COALESCE(json_extract(d.intake,'$.title'), m.title)"


def _agents(conn, app: str, now, board: str = "posting") -> list[dict]:
    now_s, since = db.iso(now), db.iso(now - timedelta(hours=WINDOW_H))
    rows = conn.execute(
        f"SELECT j.id, j.type, j.status, j.mission_id, j.seq, j.run_after, j.locked_at, j.heartbeat_at, j.updated_at, j.error, m.pause_reason, {_title_sql()} AS title"
        " FROM job j LEFT JOIN mission m ON m.id=j.mission_id LEFT JOIN mission_display d ON d.mission_id=m.id AND d.app=m.app AND d.card_sig=m.card_sig"
        " WHERE j.app=? AND (j.status IN ('running','queued','paused') OR j.updated_at>?) ORDER BY j.updated_at DESC, j.id", (app, since)).fetchall()
    spend = conn.execute("SELECT j.type, SUM(s.usd) FROM spend s JOIN job j ON j.id=s.job_id WHERE j.app=? AND s.at>? GROUP BY j.type", (app, since)).fetchall()
    out = {aid: {"id": aid, "name": name, "stage": stage, "role": role, "steps": types, "working": [], "queued": 0, "later": 0, "paused": 0, "held_n": 0,
                 "done_24h": 0, "failed_24h": 0, "spent_24h_usd": 0.0, "last": None, "held": None, "cards": [], "more_cards": 0}
           for aid, name, stage, role, types in BOARDS[board]["agents"]}
    seen: dict[str, set] = defaultdict(set)
    first_paused: dict[str, int] = {}  # a card with several paused steps needs the owner at the earliest one; the rest wait behind it
    for r in rows:
        if r["status"] == "paused" and r["mission_id"] and agent_of(r["type"]) in out:
            first_paused[r["mission_id"]] = min(first_paused.get(r["mission_id"], r["seq"]), r["seq"])
    for r in rows:
        aid = agent_of(r["type"])
        if aid not in out:
            continue
        a, st = out[aid], r["status"]
        card = {"mission_id": r["mission_id"], "title": r["title"] or r["type"], "state": st, "step": r["type"]}
        if st == "running":
            beat = db.age_s(r["heartbeat_at"] or r["locked_at"], now)
            line = conn.execute("SELECT kind, text, at FROM run_event WHERE job_id=? ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
            a["working"].append({**card, "job_id": r["id"], "started_at": r["locked_at"], "heartbeat_s": None if beat is None else int(beat),
                                 "stalled": beat is not None and beat >= jobs.STALL_AFTER, "line": dict(line) if line else None})
        elif st == "queued":
            a["queued" if (r["run_after"] or "") <= now_s else "later"] += 1
        elif st == "paused" and r["seq"] != first_paused.get(r["mission_id"], r["seq"]):
            a["later"] += 1
            card["state"] = "behind"
        elif st == "paused":
            kind = pause_kind(r["error"], r["pause_reason"])
            a["held_n" if kind in ("cap", "stop") else "paused"] += 1
            if a["held"] is None or (a["held"]["kind"] in ("cap", "stop") and kind not in ("cap", "stop")):
                a["held"] = {**card, "kind": kind, "why": (r["error"] or r["pause_reason"] or "")[:240] or None}
        elif st in ("done", "failed") and (r["updated_at"] or "") > since:
            a[f"{st}_24h"] += 1
            if a["last"] is None:
                a["last"] = {"title": card["title"], "mission_id": r["mission_id"], "step": r["type"], "status": st, "at": r["updated_at"]}
        if st in ("running", "queued", "paused") and r["mission_id"] and r["mission_id"] not in seen[aid]:
            seen[aid].add(r["mission_id"])
            if len(a["cards"]) < CARDS_SHOWN:
                a["cards"].append(card)
            else:
                a["more_cards"] += 1
    for t, usd in spend:
        if (aid := agent_of(t)) in out:
            out[aid]["spent_24h_usd"] = round(out[aid]["spent_24h_usd"] + (usd or 0), 4)
    for a in out.values():
        a["state"] = state_of(a)
    return list(out.values())


# ---- the side panels --------------------------------------------------------------------------------------------------

def _days(now, n: int) -> list[str]:
    return [db.iso(now - timedelta(days=n - 1 - i))[:10] for i in range(n)]


def _only(col: str, board: str) -> tuple[str, list[str]]:
    """Posting keeps every line of the workspace (as it always did); another board keeps the lines of its own steps."""
    types = [] if board == "posting" else board_types(board)
    return (f" AND {col} IN ({','.join('?' * len(types))})", types) if types else ("", [])


def _signal_log(conn, app: str, board: str = "posting") -> list[dict]:
    only, types = _only("r.step", board)
    rows = conn.execute("SELECT r.at, r.kind, r.step, r.text, r.mission_id FROM run_event r JOIN mission m ON m.id=r.mission_id WHERE m.app=? AND r.kind NOT IN (?)"
                        f"{only} ORDER BY r.id DESC LIMIT ?", (app, *QUIET_KINDS, *types, LOG_LINES)).fetchall()
    return [{"at": r["at"], "kind": r["kind"], "step": r["step"], "agent": agent_of(r["step"] or ""), "text": (r["text"] or "")[:140], "mission_id": r["mission_id"]} for r in rows]


def _edit_log(conn, app: str, board: str = "posting") -> list[dict]:
    only, types = _only("type", board)
    rows = conn.execute(f"SELECT type, status, updated_at, mission_id FROM job WHERE app=? AND status IN ('done','failed','paused','running'){only} ORDER BY updated_at DESC, id LIMIT ?",
                        (app, *types, LOG_LINES)).fetchall()
    return [{"step": r["type"], "agent": agent_of(r["type"]), "status": r["status"], "at": r["updated_at"], "mission_id": r["mission_id"]} for r in rows]


SPEND_H = 24
VIEW_DAYS = 14


def _tokens(conn, app: str, now) -> list[dict]:
    """Model and media spend per hour for the last day, by provider."""
    since = db.iso(now - timedelta(hours=SPEND_H))
    rows = conn.execute("SELECT substr(at,1,13) AS h, provider, SUM(usd) FROM spend WHERE app=? AND at>? GROUP BY 1, 2", (app, since)).fetchall()
    hours = [db.iso(now - timedelta(hours=SPEND_H - 1 - i))[:13] for i in range(SPEND_H)]
    by = defaultdict(dict)
    for h, p, usd in rows:
        by[h][p] = round(usd or 0, 4)
    return [{"hour": h, "by_provider": by.get(h, {}), "usd": round(sum(by.get(h, {}).values()), 4)} for h in hours]


# ---- posts by day, on the Settings clock ------------------------------------------------------------------------------
CAL_BACK, CAL_AHEAD = 27, 7  # 35 cells: four weeks back, today, a week ahead
UNCONFIRMED_H = 26  # a post turns "posted" when the posts read runs (the measure step, 24 h after the last post); past this it is worth a look
DAY_SHOWN = 20


def _zone():
    from cc import inbox
    return inbox.zone()


def _parse(iso: str | None):
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def post_state(status: str | None, at, now) -> str:
    """posted, failed (the provider said so), scheduled (its time is ahead), confirming (its time passed, not read back yet), unconfirmed (still not, UNCONFIRMED_H on), removed."""
    if status == "posted":
        return "posted"
    if status == "deleted":
        return "removed"
    if status == "failed":
        return "failed"
    if at is None or at > now:
        return "scheduled"
    return "unconfirmed" if (now - at).total_seconds() >= UNCONFIRMED_H * 3600 else "confirming"


def _local_day(at, zone) -> str:
    return at.astimezone(zone).date().isoformat()


def one_per_post(rows) -> list:
    """A booked post has two rows: the booking (`cc:<asset>:<channel>`, written by reels.book) and the receipt's (`<asset>:<channel>`, written by the
    posts read). They are one post. The posted row wins, then the receipt's."""
    best: dict[str, object] = {}
    rank = lambda r: (r["status"] == "posted", not r["id"].startswith("cc:"))
    for r in rows:
        key = r["id"].removeprefix("cc:")
        if key not in best or rank(r) > rank(best[key]):
            best[key] = r
    return [r for r in rows if best[r["id"].removeprefix("cc:")] is r]


def _posts_between(conn, app: str, start, end) -> list:
    return one_per_post(conn.execute("SELECT p.id, p.channel, p.status, p.url, p.posted_at, p.scheduled_at, p.asset_id, r.views, r.watch_ratio, a.mission_id, a.title"
                        " FROM post p LEFT JOIN post_result r ON r.post_id=p.id LEFT JOIN asset a ON a.id=p.asset_id"
                        " WHERE p.app=? AND COALESCE(p.posted_at, p.scheduled_at)>=? AND COALESCE(p.posted_at, p.scheduled_at)<?"
                        " ORDER BY COALESCE(p.posted_at, p.scheduled_at), p.id", (app, db.iso(start), db.iso(end))).fetchall())


def _calendar(conn, app: str, now) -> dict:
    zone = _zone()
    today = now.astimezone(zone).date()
    days = [(today + timedelta(days=i)).isoformat() for i in range(-CAL_BACK, CAL_AHEAD + 1)]
    cells = {d: {"day": d, "posts": 0, "posted": 0, "measured": 0, "scheduled": 0, "confirming": 0, "unconfirmed": 0, "failed": 0, "removed": 0} for d in days}
    for r in _posts_between(conn, app, now - timedelta(days=CAL_BACK + 2), now + timedelta(days=CAL_AHEAD + 2)):
        at = _parse(r["posted_at"] or r["scheduled_at"])
        cell = cells.get(_local_day(at, zone)) if at else None
        if cell is None:
            continue
        st = post_state(r["status"], at, now)
        cell[st] += 1
        if st != "removed":
            cell["posts"] += 1
        if st == "posted" and r["views"] is not None:
            cell["measured"] += 1
    return {"timezone": str(zone), "today": today.isoformat(), "unconfirmed_after_h": UNCONFIRMED_H, "days": list(cells.values())}


def _views(conn, app: str, now) -> list[dict]:
    """Views of posts by the Settings day they went out. `views` is null for a day whose posts have no number yet (never 0)."""
    zone = _zone()
    today = now.astimezone(zone).date()
    days = [(today - timedelta(days=VIEW_DAYS - 1 - i)).isoformat() for i in range(VIEW_DAYS)]
    cells = {d: {"day": d, "posts": 0, "measured": 0, "views": None} for d in days}
    for r in _posts_between(conn, app, now - timedelta(days=VIEW_DAYS + 2), now + timedelta(days=1)):
        at = _parse(r["posted_at"])
        cell = cells.get(_local_day(at, zone)) if at and r["status"] == "posted" else None
        if cell is None:
            continue
        cell["posts"] += 1
        if r["views"] is not None:
            cell["measured"] += 1
            cell["views"] = int((cell["views"] or 0) + r["views"])
    return list(cells.values())


def day_view(conn, app: str, day: str, now=None) -> dict:
    """One Settings day of posts for the calendar drawer: each with its state, channel, time, numbers and card."""
    now = now or db.utcnow()
    zone = _zone()
    d = date.fromisoformat(day)
    start = datetime.combine(d, time.min, zone).astimezone(timezone.utc)
    rows = [r for r in _posts_between(conn, app, start, start + timedelta(days=1, hours=2))
            if (at := _parse(r["posted_at"] or r["scheduled_at"])) and _local_day(at, zone) == day]
    posts = [{"post_id": r["id"], "channel": r["channel"], "at": r["posted_at"] or r["scheduled_at"],
              "state": post_state(r["status"], _parse(r["posted_at"] or r["scheduled_at"]), now), "url": r["url"],
              "views": r["views"], "watch_ratio": r["watch_ratio"], "mission_id": r["mission_id"], "title": r["title"] or r["asset_id"]} for r in rows]
    return {"day": day, "timezone": str(zone), "total": len(posts), "posts": posts[:DAY_SHOWN], "more": max(0, len(posts) - DAY_SHOWN),
            "unconfirmed_after_h": UNCONFIRMED_H}


def _installs(conn, app: str, now) -> list[dict]:
    """Per day: App Store downloads (Apple's own count, a day or two late) and PostHog first opens; `installs` is Apple's when it has reported,
    else the first opens. Only the total rows count: a source also stores the same installs split by platform or campaign (`dim`)."""
    days = _days(now, 14)
    def per_day(source: str, metric: str) -> dict:
        return dict(conn.execute("SELECT day, SUM(value) FROM metric_daily WHERE app=? AND source=? AND metric=? AND dim='' AND day>=? GROUP BY day",
                                 (app, source, metric, days[0])).fetchall())
    asc, opens = per_day("asc", "downloads"), per_day("posthog", "installs")
    asc_until = conn.execute("SELECT MAX(day) FROM metric_daily WHERE app=? AND source='asc' AND metric='downloads'", (app,)).fetchone()[0]
    out = []
    for d in days:
        dl = int(asc[d]) if d in asc else (0 if asc_until and d <= asc_until else None)  # Apple leaves out a day with no downloads
        fo = int(opens[d]) if d in opens else None
        out.append({"day": d, "installs": dl if dl is not None else (fo or 0), "downloads": dl, "first_opens": fo, "source": "asc" if dl is not None else "posthog" if fo is not None else None})
    return out


def _market(conn, app: str, now) -> dict:
    items, decoded = conn.execute("SELECT COUNT(*), SUM(dna IS NOT NULL) FROM market_item WHERE app=?", (app,)).fetchone()
    days = _days(now, 35)
    per = dict(conn.execute("SELECT substr(decoded_at,1,10), COUNT(*) FROM market_item WHERE app=? AND decoded_at>=? GROUP BY 1", (app, days[0])).fetchall())
    patterns = dict(conn.execute("SELECT status, COUNT(*) FROM market_pattern WHERE app=? GROUP BY status", (app,)).fetchall())
    return {"items": items or 0, "decoded": int(decoded or 0), "heat": [{"day": d, "decoded": per.get(d, 0)} for d in days], "patterns": patterns}


def _parts(conn, app: str) -> dict:
    kinds = dict(conn.execute("SELECT COALESCE(json_extract(tags,'$.part'),'part'), COUNT(*) FROM asset WHERE app=? AND kind='part' GROUP BY 1", (app,)).fetchall())
    return {"parts": sum(kinds.values()), "by_kind": kinds}


def _reels(conn, app: str) -> dict:
    """Reels made, reels that went out, the posts they became (one per channel) and the posts with numbers."""
    reels = conn.execute("SELECT COUNT(*) FROM asset WHERE app=? AND kind='reel'", (app,)).fetchone()[0]
    posts, measured, out = conn.execute("SELECT COUNT(*), COUNT(views), COUNT(DISTINCT asset_id) FROM post_result WHERE app=? AND posted_at IS NOT NULL", (app,)).fetchone()
    return {"reels": reels, "posted": out, "posts": posts, "measured": measured}


def _render_queue(conn, app: str) -> list[dict]:
    """Reels still being made (not posted yet), newest first, with how far each has got."""
    from cc import api
    order = ["written", "made", "checked", "booked"]
    rows = conn.execute(f"SELECT a.id, a.status, a.mission_id, a.title, {_title_sql()} AS card FROM asset a LEFT JOIN mission m ON m.id=a.mission_id"
                        " LEFT JOIN mission_display d ON d.mission_id=m.id AND d.app=m.app AND d.card_sig=m.card_sig"
                        " WHERE a.app=? AND a.kind='reel' AND a.status NOT IN ('posted','live') AND NOT EXISTS (SELECT 1 FROM post p WHERE p.asset_id=a.id AND p.status='posted')"
                        " ORDER BY a.created_at DESC, a.id LIMIT 6", (app,)).fetchall()
    out = []
    for r in rows:
        stage = api.STAGES.get(r["status"], "written")
        if stage == "posted":
            continue  # out already: posted before the post table kept it
        if conn.execute("SELECT 1 FROM post WHERE asset_id=? AND status='scheduled'", (r["id"],)).fetchone():
            stage = "booked"
        out.append({"asset_id": r["id"], "mission_id": r["mission_id"], "title": r["title"] or r["card"] or r["id"], "stage": stage,
                    "progress": round((order.index(stage) + 1) / len(order), 2) if stage in order else 0.5})
    return out


def _memory(conn, app: str) -> dict:
    lessons = conn.execute("SELECT COUNT(*) FROM mission WHERE app=? AND lesson IS NOT NULL AND lesson<>''", (app,)).fetchone()[0]
    rules = conn.execute("SELECT COUNT(*) FROM rule WHERE app=? AND active=1", (app,)).fetchone()[0]
    patterns = conn.execute("SELECT COUNT(*) FROM market_pattern WHERE app=? AND status NOT IN ('rejected','dropped')", (app,)).fetchone()[0]
    return {"lessons": lessons, "rules": rules, "patterns": patterns}


def _lanes(conn, agents: list[dict], worker: dict) -> dict:
    from cc import api
    running = [w["step"] for a in agents for w in a["working"]]
    last = api._last_tick()
    return {"short": sum(1 for s in running if jobs.lane_of(s) == "short"), "long": sum(1 for s in running if jobs.lane_of(s) == "long"),
            "worker_on": worker["on"], "heartbeat_s": worker["heartbeat_s"], "tick_on": api.timer_on(last)}


def _render_farm(agents: list[dict]) -> dict:
    by = {a["id"]: a for a in agents}
    return {k: {"running": sum(len(by[i]["working"]) for i in ids), "queued": sum(by[i]["queued"] for i in ids), "done_24h": sum(by[i]["done_24h"] for i in ids)}
            for k, ids in RENDER.items()}


def _channels(app: str) -> list[dict]:
    from cc import reels
    rc = reels.rcfg(app)
    return [{"id": ch, "route": rc.get("routes", {}).get(ch, "postiz")} for ch in rc["channels"]]


def _sources(conn, app: str) -> list[dict]:
    from cc import read_sources
    return [{"slug": s["slug"], "state": s["state"], "age_hours": s.get("age_hours"), "words": s.get("words")} for s in read_sources.view(conn, app)["sources"]]


def card_boards(conn, mission_id: str, step: str | None = None) -> set[str]:
    """The boards a card is drawn on: every board that has one of its steps."""
    row = conn.execute("SELECT card FROM mission WHERE id=?", (mission_id,)).fetchone()
    steps = [s.get("type") for s in (json.loads(row["card"] or "{}") if row else {}).get("steps") or []]
    return {BOARD_OF[t] for t in [*steps, step] if t in BOARD_OF}


def _needs_you(conn, app: str, board: str = "posting", inbox_rows: list | None = None) -> dict:
    """The owner's inbox, split: the cards this board draws (a step of theirs is one of its agents), and how many wait elsewhere."""
    from cc import inbox
    mine, other = [], 0
    for i in (inbox.your_turn(conn, app) if inbox_rows is None else inbox_rows):
        if board in card_boards(conn, i["id"], i["step"]):
            mine.append({k: i[k] for k in ("id", "title", "need", "verb", "why", "days_waiting", "step")})
        else:
            other += 1
    return {"count": len(mine), "items": mine, "other_lanes": other}


def _running_cards(conn, app: str, board: str) -> int:
    types = board_types(board)
    return conn.execute(f"SELECT COUNT(DISTINCT m.id) FROM mission m JOIN job j ON j.mission_id=m.id WHERE m.app=? AND m.status='running' AND j.type IN ({','.join('?' * len(types))})",
                        (app, *types)).fetchone()[0]


def _boards(conn, app: str, now, board: str, agents: list[dict]) -> list[dict]:
    """One line per board this workspace has, for the tabs: how many agents work, how many cards wait for the owner, and whether it is quiet."""
    from cc import boards, inbox
    rows = inbox.your_turn(conn, app)
    out = []
    for bid in available(app):
        ags = agents if bid == board else _agents(conn, app, now, bid)
        light = boards.light(conn, app, bid) if bid != "posting" else {"working": 0, "last_at": None}
        last = max([x for x in [light["last_at"], *[(a["last"] or {}).get("at") for a in ags]] if x] or [None], key=lambda x: x or "")
        # The board on screen has its phase agents set already; another board adds its running phases from the light read.
        busy = sum(1 for a in ags if a["state"] in ("working", "stuck")) + (0 if bid == board else light["working"])
        open_ = any(a["working"] or a["queued"] or a["paused"] or a["held_n"] or a["later"] for a in ags)
        age = db.age_s(last, now) if last else None
        out.append({"id": bid, "title": BOARDS[bid]["title"], "sub": BOARDS[bid]["sub"], "working": busy, "needs_you": _needs_you(conn, app, bid, rows)["count"],
                    "stuck": any(a["state"] == "stuck" for a in ags), "last_at": last,
                    "quiet": not busy and not open_ and (age is None or age > boards.QUIET_DAYS * 86400)})
    return out


def _today(conn, app: str, agents: list[dict]) -> dict:
    from cc import pricing
    by = {a["id"]: a for a in agents}
    total, _ = pricing.monthly(conn)
    posted = conn.execute("SELECT COUNT(*) FROM post WHERE app=? AND status='posted'", (app,)).fetchone()[0]
    measured = conn.execute("SELECT COUNT(views) FROM post_result WHERE app=? AND posted_at IS NOT NULL", (app,)).fetchone()[0]
    return {"scripts_written": by["write_script"]["done_24h"] + by["reel_writer"]["done_24h"], "pictures_drawn": by["draw"]["done_24h"],
            "reels_checked": by["check_reel"]["done_24h"], "posts_out": posted, "posts_measured": measured,
            "spent_month_usd": round(total["spent_usd"], 2), "cap_month_usd": total["cap_usd"]}


def _safe(name: str, fn, *args):
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - one panel's bad read must not blank the board
        print(f"{db.iso()} whiteboard {name} failed: {type(e).__name__}: {config.redact(str(e))[:160]}\n{logs.trace(e)}", flush=True)
        return None


def view(conn, app: str, now=None, board: str = "posting") -> dict | None:
    """One board, live. None for a board this workspace does not have (the route answers 404)."""
    from cc import phase
    if board not in BOARDS or board not in available(app):
        return None
    now = now or db.utcnow()
    w = phase.worker_state(conn, now)
    b = BOARDS[board]
    agents = _agents(conn, app, now, board)
    worker = {"on": w["on"], "heartbeat_s": w["heartbeat_s"], "job_id": w["job_id"]}
    base = {
        "app": app, "at": db.iso(now), "stop": db.get_setting(conn, "stop") == "1", "worker": worker, "window_h": WINDOW_H,
        "board": {"id": board, "title": b["title"], "sub": b["sub"], "engine": b["engine"], "check": b["check"]},
        "running_cards": _running_cards(conn, app, board),
        "agents": agents,
        "stages": [{"id": sid, "n": i + 1, "title": t, "agents": [a[0] for a in b["agents"] if a[2] == sid]} for i, (sid, t) in enumerate(b["stages"])],
        "roles": [{"id": rid, "name": n, "agents": [a[0] for a in b["agents"] if a[3] == rid]} for rid, n in b["roles"]],
        "needs_you": _safe("needs_you", _needs_you, conn, app, board),
        "sources": _safe("sources", _sources, conn, app),
    }
    if board != "posting":
        from cc import boards
        # The lane's own read: it sets the phase agents' states in place, and answers the board's cards and side panels.
        base.update(_safe(f"board {board}", boards.extra, conn, app, board, agents, now) or {"outlet": None, "status": None, "rails": None, "actions": [], "link": None})
        base["panels"] = {"signal_log": _safe("signal_log", _signal_log, conn, app, board), "edit_log": _safe("edit_log", _edit_log, conn, app, board),
                          "lanes": _safe("lanes", _lanes, conn, agents, worker)}
        base["boards"] = _safe("boards", _boards, conn, app, now, board, agents)
        return base
    return {
        **base,
        "boards": _safe("boards", _boards, conn, app, now, board, agents),
        "channels": _safe("channels", _channels, app),
        "today": _safe("today", _today, conn, app, agents),
        "panels": {
            "signal_log": _safe("signal_log", _signal_log, conn, app),
            "edit_log": _safe("edit_log", _edit_log, conn, app),
            "tokens": _safe("tokens", _tokens, conn, app, now),
            "calendar": _safe("calendar", _calendar, conn, app, now),
            "views": _safe("views", _views, conn, app, now),
            "installs": _safe("installs", _installs, conn, app, now),
            "market": _safe("market", _market, conn, app, now),
            "parts": _safe("parts", _parts, conn, app),
            "reels": _safe("reels", _reels, conn, app),
            "render_queue": _safe("render_queue", _render_queue, conn, app),
            "memory": _safe("memory", _memory, conn, app),
            "lanes": _safe("lanes", _lanes, conn, agents, worker),
            "render_farm": _safe("render_farm", _render_farm, agents),
        },
    }


def card_view(conn, app: str, mission_id: str) -> dict | None:
    """One card as the board's detail panel shows it: its steps with their agents and the last ledger lines."""
    m = conn.execute(f"SELECT m.id, m.status, m.pause_reason, {_title_sql()} AS title FROM mission m LEFT JOIN mission_display d ON d.mission_id=m.id AND d.app=m.app"
                     " AND d.card_sig=m.card_sig WHERE m.id=? AND m.app=?", (mission_id, app)).fetchone()
    if m is None:
        return None
    steps = [{"step": r["type"], "agent": agent_of(r["type"]), "status": r["status"], "at": r["updated_at"]}
             for r in conn.execute("SELECT type, status, updated_at FROM job WHERE mission_id=? ORDER BY seq, created_at, id", (mission_id,))]
    lines = [{"at": r["at"], "kind": r["kind"], "step": r["step"], "agent": agent_of(r["step"] or ""), "text": (r["text"] or "")[:300],
              "cost_usd": r["cost_usd"] or 0, "data": json.loads(r["data"]) if r["data"] else None}
             for r in conn.execute("SELECT * FROM run_event WHERE mission_id=? AND kind NOT IN (?) ORDER BY id DESC LIMIT 40", (mission_id, *QUIET_KINDS))]
    return {"mission_id": m["id"], "title": m["title"], "status": m["status"], "pause_reason": m["pause_reason"], "steps": steps, "lines": lines}


# ---- one part of the board, for its detail panel -------------------------------------------------------------------------
# Every part answers in one shape, so the screen has one panel: {kind, key, title, sub, stats: [{label, value}], sections: [{title, empty, rows: [{text, meta,
# mission_id?, url?, day?, agent?}]}], actions: [{op, label, cost}], note}. A kind it does not know is None (the route answers 404).
ROWS = 10


def _row(text, meta=None, **more) -> dict:
    return {"text": text or "", "meta": meta, **{k: v for k, v in more.items() if v is not None}}


def _usd(v) -> str:
    v = v or 0
    return "<$0.01" if 0 < v < 0.01 else f"${v:,.2f}"


def _part_engine(conn, app, key, now) -> dict:
    from cc import phase
    w = phase.worker_state(conn, now)
    stop = db.get_setting(conn, "stop") == "1"
    open_cards = conn.execute(f"SELECT m.id, {_title_sql()} AS title, m.updated_at FROM mission m LEFT JOIN mission_display d ON d.mission_id=m.id AND d.app=m.app"
                              " AND d.card_sig=m.card_sig WHERE m.app=? AND m.status='running' ORDER BY m.updated_at DESC LIMIT ?", (app, ROWS)).fetchall()
    return {"title": "Posting engine", "sub": "the worker, the stop switch and the open cards",
            "stats": [{"label": "worker", "value": "on" if w["on"] else "off"}, {"label": "last beat", "value": "never" if w["heartbeat_s"] is None else f"{int(w['heartbeat_s'])} s ago"},
                      {"label": "stop switch", "value": "on" if stop else "off"}],
            "sections": [{"title": "Open cards", "empty": "No card is open.", "rows": [_row(r["title"], f"last moved {r['updated_at']}", mission_id=r["id"]) for r in open_cards]}],
            "actions": [{"op": "numbers_refresh", "label": "Read the numbers now", "cost": "free"}],
            "note": "The stop switch is in the bar at the top of the app."}


def _part_market(conn, app, key, now) -> dict:
    from cc import market
    m, st = _market(conn, app, now), market.refresh_state(conn) or {}
    lanes = conn.execute("SELECT COALESCE(platform,'?'), COUNT(*), SUM(dna IS NOT NULL) FROM market_item WHERE app=? GROUP BY 1 ORDER BY 2 DESC", (app,)).fetchall()
    return {"title": "market.db", "sub": "reference videos the market lanes pulled, and what was decoded from them",
            "stats": [{"label": "items", "value": m["items"]}, {"label": "decoded", "value": m["decoded"]}, {"label": "waiting to decode", "value": m["items"] - m["decoded"]},
                      {"label": "numbers last read", "value": st.get("finished_at") or ("running" if st.get("state") == "running" else "never")}],
            "sections": [{"title": "By platform", "empty": "Fills after the first market read.", "rows": [_row(p, f"{n} items · {int(d or 0)} decoded") for p, n, d in lanes]},
                         {"title": "Patterns", "empty": "No pattern yet.", "rows": [_row(k, f"{v}") for k, v in sorted(m["patterns"].items())]}],
            "actions": [{"op": "market_pull", "label": "Pull the market now", "cost": "a priced card: nothing is bought until your yes"}]}


def _part_decoded(conn, app, key, now) -> dict:
    day = date.fromisoformat(key).isoformat()
    rows = conn.execute("SELECT title, account, views, url, platform FROM market_item WHERE app=? AND substr(decoded_at,1,10)=? ORDER BY views DESC LIMIT ?", (app, day, ROWS)).fetchall()
    n = conn.execute("SELECT COUNT(*) FROM market_item WHERE app=? AND substr(decoded_at,1,10)=?", (app, day)).fetchone()[0]
    return {"title": f"Decoded on {day}", "sub": "reference videos decoded that day, most viewed first", "stats": [{"label": "decoded", "value": n}],
            "sections": [{"title": "Videos", "empty": "Nothing was decoded that day.",
                          "rows": [_row(r["title"] or r["url"], f"{r['account'] or r['platform']} · {int(r['views'] or 0):,} views", url=r["url"]) for r in rows]}], "actions": []}


def _part_spend(conn, app, key, now) -> dict:
    from cc import pricing
    if key:  # one hour: "2026-12-11T09"
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}", key):
            raise ValueError(key)
        rows = conn.execute(f"SELECT s.provider, s.label, s.usd, s.mission_id, j.type, {_title_sql()} AS title FROM spend s LEFT JOIN job j ON j.id=s.job_id LEFT JOIN mission m ON m.id=s.mission_id"
                            " LEFT JOIN mission_display d ON d.mission_id=m.id AND d.app=m.app AND d.card_sig=m.card_sig WHERE s.app=? AND substr(s.at,1,13)=? ORDER BY s.usd DESC LIMIT ?",
                            (app, key, ROWS)).fetchall()
        total = conn.execute("SELECT SUM(usd), COUNT(*) FROM spend WHERE app=? AND substr(at,1,13)=?", (app, key)).fetchone()
        return {"title": f"Spend · {key[11:]}:00 UTC", "sub": key[:10], "stats": [{"label": "spent", "value": _usd(total[0])}, {"label": "calls", "value": total[1]}],
                "sections": [{"title": "Largest calls", "empty": "Nothing was spent in this hour.",
                              "rows": [_row(r["title"] or r["label"] or r["provider"], f"{r['provider']} · {_usd(r['usd'])}", mission_id=r["mission_id"], agent=agent_of(r["type"] or "")) for r in rows]}],
                "actions": []}
    total, by = pricing.monthly(conn)
    return {"title": "Spend this month", "sub": total["month"], "stats": [{"label": "spent", "value": _usd(total["spent_usd"])}, {"label": "cap", "value": _usd(total["cap_usd"])}],
            "sections": [{"title": "By provider", "empty": "Nothing spent yet.", "rows": [_row(v["name"], f"{_usd(v['month_usd'])} of {_usd(v['cap_usd'])}", provider=p) for p, v in by.items()]}], "actions": []}


TOOL_KEYS = {"cartesia": ("Cartesia voice", "CARTESIA_API_KEY"), "postiz": ("Postiz scheduler", "POSTIZ_API_KEY"), "elevenlabs": ("ElevenLabs voice", "ELEVENLABS_API_KEY")}


def _part_provider(conn, app, key, now) -> dict:
    from cc import boardkeys, pricing
    _, by = pricing.monthly(conn)
    rows = conn.execute("SELECT at, label, usd, mission_id FROM spend WHERE provider=? AND app=? ORDER BY id DESC LIMIT ?", (key, app, ROWS)).fetchall()
    if key not in by:  # a tool the engine calls with its own key and no budget of ours
        if key not in TOOL_KEYS:
            raise KeyError(key)
        name, env = TOOL_KEYS[key]
        month = conn.execute("SELECT SUM(usd) FROM spend WHERE provider=? AND app=? AND substr(at,1,7)=?", (key, app, db.iso(now)[:7])).fetchone()[0]
        return {"title": name, "sub": "a tool the engine calls", "provider": key, "cap_usd": None, "key_info": boardkeys.origin(env),
                "stats": [{"label": "this month", "value": _usd(month)}, {"label": "last call", "value": rows[0]["at"] if rows else "never recorded"}],
                "sections": [{"title": "Latest calls", "empty": "No call recorded from this workspace.", "rows": [_row(r["label"] or key, f"{_usd(r['usd'])} · {r['at']}", mission_id=r["mission_id"]) for r in rows]}],
                "actions": []}
    v, spec = by[key], pricing.RATES[key]
    return {"title": v["name"], "sub": "a provider the engine calls", "provider": key, "cap_usd": v["cap_usd"], "key_info": boardkeys.origin(spec["key_env"]) if spec.get("key_env") else None,
            "stats": [{"label": "this month", "value": _usd(v["month_usd"])}, {"label": "budget", "value": _usd(v["cap_usd"])}, {"label": "last call", "value": rows[0]["at"] if rows else "never"}],
            "sections": [{"title": "Latest calls", "empty": "No call from this workspace yet.", "rows": [_row(r["label"] or key, f"{_usd(r['usd'])} · {r['at']}", mission_id=r["mission_id"]) for r in rows]}],
            "actions": [{"op": "provider_budget", "label": "Set the monthly budget", "cost": "free"}]}


def _part_parts(conn, app, key, now) -> dict:
    p = _parts(conn, app)
    rows = conn.execute("SELECT title, COALESCE(json_extract(tags,'$.part'),'part') AS kind, created_at FROM asset WHERE app=? AND kind='part' ORDER BY created_at DESC LIMIT ?", (app, ROWS)).fetchall()
    return {"title": "parts.db", "sub": "openings, endings and story parts cut from finished reels", "stats": [{"label": k, "value": n} for k, n in sorted(p["by_kind"].items())] or [{"label": "parts", "value": 0}],
            "sections": [{"title": "Newest parts", "empty": "Parts appear once a reel is cut.", "rows": [_row(r["title"], f"{r['kind']} · {r['created_at']}") for r in rows]}], "actions": []}


def _part_channel(conn, app, key, now) -> dict:
    if key not in [c["id"] for c in _channels(app)]:
        raise KeyError(key)
    rows = one_per_post(conn.execute("SELECT p.id, p.status, p.url, p.posted_at, p.scheduled_at, p.asset_id, r.views, a.mission_id, a.title FROM post p LEFT JOIN post_result r ON r.post_id=p.id"
                                     " LEFT JOIN asset a ON a.id=p.asset_id WHERE p.app=? AND p.channel=? ORDER BY COALESCE(p.posted_at, p.scheduled_at) DESC LIMIT 60", (app, key)).fetchall())
    def row(r):
        at = _parse(r["posted_at"] or r["scheduled_at"])
        st = post_state(r["status"], at, now)
        views = "waiting for numbers" if st == "posted" and r["views"] is None else f"{int(r['views']):,} views" if r["views"] is not None else None
        return _row(r["title"] or r["asset_id"], " · ".join(x for x in (st, r["posted_at"] or r["scheduled_at"], views) if x), mission_id=r["mission_id"], url=r["url"], state=st)
    ahead = [r for r in rows if post_state(r["status"], _parse(r["posted_at"] or r["scheduled_at"]), now) == "scheduled"]
    past = [r for r in rows if r not in ahead and r["status"] != "deleted"]
    route = next(c["route"] for c in _channels(app) if c["id"] == key)
    return {"title": key, "sub": f"a channel · posts go out via {route}", "stats": [{"label": "next slots", "value": len(ahead)}, {"label": "last post", "value": (past[0]["posted_at"] or past[0]["scheduled_at"]) if past else "never"}],
            "sections": [{"title": "Next slots", "empty": "Nothing is booked.", "rows": [row(r) for r in reversed(ahead[-5:])]},
                         {"title": "Last posts", "empty": "Nothing has gone out on this channel.", "rows": [row(r) for r in past[:5]]}], "actions": []}


def _part_memory(conn, app, key, now) -> dict:
    m = _memory(conn, app)
    lessons = conn.execute(f"SELECT m.id, {_title_sql()} AS title, m.lesson, m.updated_at FROM mission m LEFT JOIN mission_display d ON d.mission_id=m.id AND d.app=m.app AND d.card_sig=m.card_sig"
                           " WHERE m.app=? AND m.lesson IS NOT NULL AND m.lesson<>'' ORDER BY m.updated_at DESC LIMIT ?", (app, ROWS)).fetchall()
    rules = conn.execute("SELECT text, applies_to FROM rule WHERE app=? AND active=1 ORDER BY n LIMIT ?", (app, ROWS)).fetchall()
    return {"title": "Memory", "sub": "what the engine has learned and applies to the next card",
            "stats": [{"label": "lessons", "value": m["lessons"]}, {"label": "rules", "value": m["rules"]}, {"label": "patterns", "value": m["patterns"]}],
            "sections": [{"title": "Latest lessons", "empty": "No lesson yet. A lesson is written when a card closes with its numbers.", "rows": [_row(r["lesson"], f"{r['title']} · {r['updated_at']}", mission_id=r["id"]) for r in lessons]},
                         {"title": "Editing rules in force", "empty": "No rule yet.", "rows": [_row(r["text"], r["applies_to"]) for r in rules]}], "actions": []}


def _part_reels(conn, app, key, now) -> dict:
    r = _reels(conn, app)
    rows = conn.execute("SELECT post_id, channel, posted_at, mission_id, hook FROM post_result WHERE app=? AND posted_at IS NOT NULL AND views IS NULL ORDER BY posted_at LIMIT ?", (app, ROWS)).fetchall()
    return {"title": "reels.db", "sub": "reels made and posted; one reel becomes one post per channel", "stats": [{"label": "reels made", "value": r["reels"]}, {"label": "reels posted", "value": r["posted"]},
                                                                                     {"label": "posts", "value": r["posts"]}, {"label": "posts measured", "value": r["measured"]},
                                                                                     {"label": "posts, no numbers yet", "value": r["posts"] - r["measured"]}],
            "sections": [{"title": "Posted, no numbers yet (oldest first)", "empty": "Every posted reel has numbers.",
                          "rows": [_row(x["hook"] or x["post_id"], f"{x['channel']} · {x['posted_at']}", mission_id=x["mission_id"]) for x in rows]}],
            "actions": [{"op": "numbers_refresh", "label": "Read the numbers now", "cost": "free"}]}


def _part_lane(conn, app, key, now) -> dict:
    if key not in ("short", "long"):
        raise KeyError(key)
    rows = conn.execute(f"SELECT j.type, j.status, j.locked_at, j.run_after, j.mission_id, {_title_sql()} AS title FROM job j LEFT JOIN mission m ON m.id=j.mission_id"
                        " LEFT JOIN mission_display d ON d.mission_id=m.id AND d.app=m.app AND d.card_sig=m.card_sig"
                        " WHERE j.app=? AND (j.status='running' OR (j.status='queued' AND COALESCE(j.run_after,'')<=?)) ORDER BY j.status DESC, j.run_after, j.seq", (app, db.iso(now))).fetchall()
    mine = [r for r in rows if jobs.lane_of(r["type"]) == key][:ROWS]
    running = sum(1 for r in mine if r["status"] == "running")
    return {"title": f"Worker lane · {key}", "sub": "long steps (renders, model calls) and short steps run side by side", "stats": [{"label": "running", "value": running}, {"label": "waiting", "value": len(mine) - running}],
            "sections": [{"title": "In order", "empty": "Nothing is running or waiting on this lane.",
                          "rows": [_row(r["title"] or r["type"], f"{r['status']} · {r['type']} · since {r['locked_at'] or r['run_after'] or '?'}", mission_id=r["mission_id"], agent=agent_of(r["type"])) for r in mine]}],
            "actions": []}


def _part_installs(conn, app, key, now) -> dict:
    day = date.fromisoformat(key).isoformat()
    rows = conn.execute("SELECT source, metric, SUM(value) FROM metric_daily WHERE app=? AND metric IN ('installs','downloads') AND dim='' AND day=? GROUP BY source, metric ORDER BY 3 DESC",
                        (app, day)).fetchall()
    split = conn.execute("SELECT source, dim, SUM(value) FROM metric_daily WHERE app=? AND metric='installs' AND dim<>'' AND value>0 AND day=? GROUP BY source, dim ORDER BY 3 DESC LIMIT ?",
                         (app, day, ROWS)).fetchall()
    word = {("asc", "downloads"): "App Store downloads", ("posthog", "installs"): "PostHog first opens", ("appleads", "installs"): "Apple Ads installs"}
    best = next((r for r in rows if (r[0], r[1]) == ("asc", "downloads")), None) or next((r for r in rows if (r[0], r[1]) == ("posthog", "installs")), None)
    return {"title": f"Installs on {day}", "sub": "each source counts the same people its own way: they overlap, so they are never added up",
            "stats": [{"label": word.get((best[0], best[1]), best[0]) if best else "installs", "value": int(best[2] or 0) if best else 0}],
            "sections": [{"title": "By source", "empty": "No source has reported this day yet.", "rows": [_row(word.get((r[0], r[1]), f"{r[0]} {r[1]}"), f"{int(r[2] or 0)}") for r in rows]},
                         {"title": "Split", "empty": "No split for this day.", "rows": [_row(f"{r[0]} · {r[1]}", f"{int(r[2] or 0)}") for r in split]}], "actions": []}


PARTS = {"engine": _part_engine, "market": _part_market, "decoded": _part_decoded, "spend": _part_spend, "provider": _part_provider, "parts": _part_parts,
         "channel": _part_channel, "memory": _part_memory, "reels": _part_reels, "lane": _part_lane, "installs": _part_installs}


def part_view(conn, app: str, kind: str, key: str | None = None, now=None) -> dict | None:
    """One part of the board for its panel. None for a kind or key the board does not have; ValueError for a key that is not shaped right."""
    fn = PARTS.get(kind)
    if fn is None:
        return None
    try:
        out = fn(conn, app, key or "", now or db.utcnow())
    except KeyError:
        return None
    return {"kind": kind, "key": key, "note": None, **out}


def source_view(conn, app: str, slug: str) -> dict | None:
    """One read source for its panel: its state, and where its key comes from (never the key)."""
    from cc import boardkeys, read_sources
    row = next((s for s in read_sources.view(conn, app)["sources"] if s["slug"] == slug), None)
    if row is None:
        return None
    name = next((k for sl, _, _, k, _ in read_sources.READ_TODAY if sl == slug), None)
    return {"slug": slug, "state": row["state"], "words": row.get("words"), "age_hours": row.get("age_hours"), "last_fetch": row.get("last_fetch"), "newest_day": row.get("newest_day"),
            "missing_key": row.get("missing_key"), "key": boardkeys.origin(name) if name else None}
