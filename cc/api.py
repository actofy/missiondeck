"""The read-only JSON the new front end draws its screens from (`/api/v1`, GET only). Every function here reads stored numbers and
the existing rules (`reels`, `lanes`, `missions`, `ideas`, `checks`, `ads`); none writes, posts, books or calls a model.
Ratios are fractions (0.083 is 8.3%), times are ISO-8601 UTC strings, money is USD."""
import asyncio
import json
import math
import re
import statistics
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from cc import pricing, card_brief
from cc import jobs as jobs_mod
from cc import actions, ads, brain, checks, coding_findings, config, connections, db, ideas, identity, inbox, judge, merge_watch, lanes, learn_view, ledger, llm, market, missions, mix, openai_api, outreach, parts, phase, preflight, product, reels, search, state, states, stores, studio, templates, tplset, youtube

TIMER_GRACE = 2           # the timer counts as on while the last tick is at most this many of its intervals old (plus a minute or two)
BEST_MIN_VIEWS = 20       # a post needs this many views to count among the best
SHORT_S = 45              # the length that splits "short" from "longer" videos in the best-posts note
POSTS_CAP = 500
STREAM_EVERY_S = 3        # how often the stream looks for a change
HEARTBEAT_S = 25          # a quiet stream sends a comment this often, so a proxy keeps it open
WAITING_CHECK = ("written", "rendered")  # asset statuses before a check ran (`lanes.LIVE` and `reels.check` name the rest)


def apps() -> list[str]:
    """App ids (config.apps() also returns helper files such as demo.pages.yaml, whose stem has a dot)."""
    return [k for k in config.apps() if "." not in k]


def whole(v):
    """A stored number as a plain int when it is whole (views come back from SQLite as 130.0)."""
    return int(v) if isinstance(v, float) and v.is_integer() else v


def _iso(ts: float) -> str:
    return db.iso(datetime.fromtimestamp(ts, timezone.utc))


def _name(channel: str) -> str:
    return reels.CHANNEL_NAMES.get(channel, channel.capitalize())


def _count(conn, sql: str, *args) -> int:
    return conn.execute(sql, args).fetchone()[0]


# ---- status --------------------------------------------------------------------------------------------------------

def _last_tick() -> float | None:
    today = config.data_dir() / "today.md"  # `cc tick` rewrites it on every run, also with the stop switch on
    return today.stat().st_mtime if today.is_file() else None


def timer_on(last: float | None = None) -> bool:
    """Whether the timer runs, read from what it leaves behind rather than from how it was started (the container's tick service, or any other):
    a tick within the last two intervals (config.yaml tick_minutes)."""
    last = _last_tick() if last is None else last
    return last is not None and time.time() - last <= TIMER_GRACE * config.tick_minutes() * 60 + 120


def status(conn) -> dict:
    from cc import watch
    last = _last_tick()
    lim = config.cfg()["limits"]
    total, providers = pricing.monthly(conn)
    providers["openai"]["models_allowed"] = openai_api.cached_model_count()
    return {"stop": db.get_setting(conn, "stop") == "1",
            "timer": {"installed": timer_on(last), "last_tick": _iso(last) if last is not None else None},
            "spend": total, "spend_by_provider": providers,
            "missions": {"running": _count(conn, "SELECT COUNT(*) FROM mission WHERE status='running'"), "limit": lim["running_missions"]},
            "worker": phase.worker_state(conn),
            "posting": watch.posting(conn),   # false when nothing can post: the status strip stops saying the timer is fine
            "user_id": identity.USER_ID,
            "apps": [dict(r) for r in conn.execute("SELECT app_id, user_id, kind, name FROM app_account WHERE user_id=? ORDER BY name", (identity.USER_ID,))]}


# ---- flow ----------------------------------------------------------------------------------------------------------

def _next_up(conn, app: str) -> dict | None:
    r = conn.execute("SELECT p.id, p.channel, p.scheduled_at, p.url, COALESCE(pr.hook, a.title) AS title, pr.length_s FROM post p LEFT JOIN asset a ON a.id=p.asset_id "
                     "LEFT JOIN post_result pr ON pr.post_id=p.id WHERE p.app=? AND p.status='scheduled' AND p.scheduled_at>=? ORDER BY p.scheduled_at LIMIT 1",
                     (app, db.iso())).fetchone()
    return None if r is None else {"post_id": r["id"], "title": r["title"], "channel": r["channel"], "channel_name": _name(r["channel"]), "at": r["scheduled_at"],
                                   "timezone": reels.rcfg(app)["timezone"], "length_s": whole(round(r["length_s"], 1)) if r["length_s"] else None, "url": r["url"]}


def _pass_line(conn, app: str, rc: dict) -> dict:
    channel, lo_hi = rc["judged_channel"], reels.format_range(app, rc["default_formats"])
    use, widened = reels.watch_sample(conn, app, channel, *lo_hi)
    lines, target = reels.watch_lines(conn, app, channel, *lo_hi, rc["scoring"]["default_baseline"]), reels.target_for(conn, app, *lo_hi)
    days = sorted(r[2] for r in use if r[2])
    return {"channel": channel, "channel_name": _name(channel), "min_s": lo_hi[0], "max_s": lo_hi[1], "any_length": widened, "own_history": len(use) >= reels.MIN_HISTORY,
            "posts": len(use), "first_day": days[0] if days else None, "last_day": days[-1] if days else None,
            "median": lines["baseline"], "pass": lines["success_at"], "stop": lines["kill_at"],
            "target": {"value": target["value"], "source": target["source"], "max_s": target["max_s"]} if target else None, "basis": lines["basis"]}


def _best(conn, app: str, channel: str) -> dict:
    rows = conn.execute("SELECT r.post_id, r.hook, r.book, r.length_s, r.views, r.watch_ratio, p.url FROM post_result r JOIN post p ON p.id=r.post_id "
                        "WHERE r.app=? AND r.channel=? AND r.views>=? AND r.watch_ratio IS NOT NULL ORDER BY r.watch_ratio DESC", (app, channel, BEST_MIN_VIEWS)).fetchall()

    def median(rs):
        return round(statistics.median(r["watch_ratio"] for r in rs), 4) if rs else None
    return {"min_views": BEST_MIN_VIEWS, "short_s": SHORT_S,
            "top": [{"post_id": r["post_id"], "hook": r["hook"], "book": r["book"], "length_s": whole(round(r["length_s"], 1)), "views": whole(r["views"]), "watch_ratio": round(r["watch_ratio"], 4),
                     "url": r["url"]} for r in rows[:3]],
            "median_watch_ratio": {"under_short": median([r for r in rows if r["length_s"] < SHORT_S]), "from_short": median([r for r in rows if r["length_s"] >= SHORT_S])}}


def _platforms(conn, app: str, rc: dict) -> list[dict]:
    out = []
    for ch in rc["channels"]:
        views = sorted(r[0] for r in conn.execute("SELECT views FROM post_result WHERE app=? AND channel=? AND views IS NOT NULL", (app, ch)))
        out.append({"channel": ch, "name": _name(ch), "posts": _count(conn, "SELECT COUNT(*) FROM post_result WHERE app=? AND channel=?", app, ch), "with_views": len(views),
                    "median_views": whole(statistics.median(views)) if views else None,
                    "watch_known": bool(_count(conn, "SELECT COUNT(*) FROM post_result WHERE app=? AND channel=? AND avg_watch_time_ms IS NOT NULL", app, ch))})
    return sorted(out, key=lambda p: -(p["median_views"] if p["median_views"] is not None else -1))


def _openings(conn, app: str, rc: dict) -> dict:
    channel, floor = rc["judged_channel"], rc["scoring"]["tag_min_posts"]
    rows = conn.execute("SELECT hook_type, COUNT(*) AS n, AVG(watch_ratio) AS mean FROM post_result WHERE app=? AND channel=? AND hook_type IS NOT NULL "
                        "AND watch_ratio IS NOT NULL GROUP BY hook_type ORDER BY n DESC, mean DESC", (app, channel)).fetchall()
    return {"channel": channel, "channel_name": _name(channel), "min_posts": floor,
            "rows": [{"hook_type": r["hook_type"], "posts": r["n"], "mean_watch_ratio": round(r["mean"], 4), "enough": r["n"] >= floor} for r in rows]}


def _stages(conn, app: str, rc: dict, view: dict, missing: int) -> list[dict]:
    gap, goal = config.cfg()["limits"]["same_book_gap_days"], config.cfg()["limits"]["posts_per_platform_per_day"]
    books = len(view["books"])
    rate = round(books / gap, 1)
    status_n = dict(conn.execute("SELECT status, COUNT(*) FROM asset WHERE app=? GROUP BY status", (app,)).fetchall())
    posted, scheduled = (_count(conn, "SELECT COUNT(*) FROM post WHERE app=? AND status=?", app, s) for s in ("posted", "scheduled"))
    total, seen = _count(conn, "SELECT COUNT(*) FROM post WHERE app=?", app), _count(conn, "SELECT COUNT(*) FROM post_result WHERE app=? AND views IS NOT NULL", app)
    channel = rc["judged_channel"]
    scored = _count(conn, "SELECT COUNT(*) FROM post_result WHERE app=? AND channel=? AND watch_ratio IS NOT NULL", app, channel)
    finished, lessons = conn.execute("SELECT COUNT(*), COALESCE(SUM(lesson IS NOT NULL AND lesson!=''), 0) FROM mission WHERE app=? AND status IN ('done','killed') "
                                     "AND lane!='system' AND COALESCE(json_extract(card,'$.imported'), 0)=0", (app,)).fetchone()
    summary = ads.summary(conn, app)
    gate, staged = summary["gate"], len(summary["staged"])
    nxt = _next_up(conn, app)
    return [
        {"key": "make", "count": books, "unit": "books ready to cut", "detail": {"same_book_gap_days": gap, "reels_per_day": rate, "per_day_goal": goal, "books_needed": goal * gap},
         "fact": f"About {_reels(rate)} a day under the {gap}-day same-book rule"},
        {"key": "check", "count": sum(status_n.get(s, 0) for s in WAITING_CHECK), "unit": "waiting for a check", "detail": {"checked": status_n.get("checked", 0), "held": status_n.get("held", 0)},
         "fact": f"{status_n.get('checked', 0)} passed and ready to book, {status_n.get('held', 0)} held for a fix"},
        {"key": "post", "count": scheduled, "unit": "scheduled", "detail": {"scheduled": scheduled, "posted": posted, "next_channel": nxt["channel"] if nxt else None},
         "fact": (f"{nxt['channel_name']} is next. " if nxt else "") + f"{posted} posted so far"},
        {"key": "measure", "count": seen, "unit": f"of {total} posts have views", "detail": {"posts": total, "with_views": seen, "no_results": missing},
         "fact": f"{missing} posts return nothing" if missing else "Every post that is old enough has results"},
        {"key": "learn", "count": scored, "unit": f"{_name(channel)} posts scored", "detail": {"finished_missions": finished, "lessons": lessons},
         "fact": _lesson_fact(finished, lessons)},
        {"key": "ad_candidate", "count": staged, "unit": "winners marked", "detail": {"gate_open": bool(gate and gate["open"]), "have": gate and gate["have"], "need": gate and gate["need"]},
         "fact": "The paid-ads gate is open" if gate and gate["open"] else f"Paid stages are locked until {gate['need']:g} trial starts ({gate['have']:g} so far)" if gate else "Paid stages are locked"}]


def _reels(n: float) -> str:
    return f"{n:g} reel" + ("" if n == 1 else "s")


def _lesson_fact(finished: int, lessons: int) -> str:
    plural = "" if finished == 1 else "s"
    if lessons:
        return f"{lessons} lesson{'' if lessons == 1 else 's'} from {finished} finished mission{plural}"
    return f"No lesson yet: {finished} finished mission{plural} without one" if finished else "No lesson yet: no mission has finished"


def _blockers(conn, app: str, stages: list[dict]) -> list[dict]:
    make, measure = stages[0]["detail"], stages[3]["detail"]
    out = []
    if db.get_setting(conn, "stop") == "1":
        out.append({"key": "stop_switch", "text": "The stop switch is on, so nothing runs."})
    if stages[0]["count"] < make["books_needed"]:
        out.append({"key": "few_books", "text": f"Only {stages[0]['count']} books in the pool, so about {_reels(make['reels_per_day'])} a day. "
                                                f"{make['per_day_goal']} a day needs about {make['books_needed']}."})
    if not timer_on():
        out.append({"key": "timer_off", "text": "The timer is off, so nothing runs without you."})
    if measure["no_results"]:
        out.append({"key": "no_results", "text": f"{measure['no_results']} older posts return no results."})
    return out


def _empty_store_flow(conn, app: str) -> dict:
    """A store app that has no reels file yet. The shape is the one the content flow reads, with nothing in it."""
    room = missions.Room(conn, app)
    waiting_other = _count(conn, "SELECT COUNT(*) FROM mission WHERE app=? AND status='waiting' AND lane!='decision'", app)
    return {"app": app, "kind": "store", "next_up": None, "stages": [],
            "pass_line": {"channel": "", "channel_name": "", "min_s": 0, "max_s": 0, "any_length": False, "own_history": False, "posts": 0,
                          "first_day": None, "last_day": None, "median": None, "pass": None, "stop": None, "target": None, "basis": "No reels file yet."},
            "best": {"min_views": 0, "short_s": 45, "top": [], "median_watch_ratio": {"under_short": None, "from_short": None}},
            "waiting": {"decisions": {"waiting": room.decisions, "limit": room.lim["decisions_waiting"], "free": room.decisions_free()},
                        "cards": waiting_other, "ideas": len(ideas.live(conn, app)), "slots": {}},
            "blockers": [{"key": "no_reels", "text": "This app has no reels file yet, so the store screens stay empty."}],
            "platforms": {"channels": [], "lanes_off": {}},
            "openings": {"channel_name": "this app", "min_posts": 0, "rows": []}}


def flow(conn, app: str) -> dict:
    if identity.kind(conn, app) == "outreach":
        return outreach.flow_view(conn, app)
    if not (config.ROOT / "apps" / f"{app}.reels.yaml").is_file():
        return _empty_store_flow(conn, app)
    rc, lc, view = reels.rcfg(app), lanes.lcfg(app), lanes.planner_view(conn, app)
    missing = len(checks.results_missing(conn, app))
    stages = _stages(conn, app, rc, view, missing)
    room = missions.Room(conn, app)
    waiting_other = _count(conn, "SELECT COUNT(*) FROM mission WHERE app=? AND status='waiting' AND lane!='decision'", app)
    return {"app": app, "kind": "store", "next_up": _next_up(conn, app), "stages": stages, "pass_line": _pass_line(conn, app, rc), "best": _best(conn, app, rc["judged_channel"]),
            "waiting": {"decisions": {"waiting": room.decisions, "limit": room.lim["decisions_waiting"], "free": room.decisions_free()}, "cards": waiting_other,
                        "ideas": len(ideas.live(conn, app)), "slots": room.view(lc["active"])},
            "blockers": _blockers(conn, app, stages),
            "platforms": {"channels": _platforms(conn, app, rc), "lanes_off": view["lanes_off"]}, "openings": _openings(conn, app, rc)}


# ---- queue and ideas ------------------------------------------------------------------------------------------------

def _template_note(m: dict, c: dict) -> str | None:
    """Why a card has no template key, when there is a plain reason."""
    if m.get("template") or c.get("template"):
        return None
    if m.get("status") == "idea":
        return "idea, gets a template when made into a card"
    return None if c.get("steps") else "imported record, made before templates"


def _card(conn, m: dict, worker: dict | None = None) -> dict:
    c = m["card"]
    spent = {r["provider"]: r["s"] for r in conn.execute("SELECT provider, SUM(usd) AS s FROM spend WHERE mission_id=? GROUP BY provider", (m["id"],))}
    critic = m["critic"] or {}
    pf = preflight.check(conn, c, m["app"]) if m["status"] == "waiting" else None  # only a card that waits for its yes has to be ready to run
    ph = phase.of(conn, m, worker, pre=pf)
    last = conn.execute("SELECT kind, text, at FROM run_event WHERE mission_id=? ORDER BY id DESC LIMIT 1", (m["id"],)).fetchone()
    title, source_question = card_brief.saved_heading(m["title"], c)
    task_brief, title = card_brief.for_display(conn, m, c, title)
    eng = c.get("engineering") or {}
    brief = ({k:eng.get(k) for k in ("repo_label","root_cause","files","tests","plan","success_note","rollback")} if eng else None)
    scope = next((s.get("input") for s in c.get("steps",[]) if s["type"] == "billing.evidence"), None)
    from cc import cpp_publish
    return {"publish_changes": cpp_publish.changes(c), "brief":task_brief, "completion_policy":c.get("completion"), "source_question": source_question if isinstance(source_question,str) else None, "engineering_brief":brief, "billing_scope":scope, "phase": ph["phase"], "need": ph["need"], "phase_why": ph["why"], "step": ph["step"], "heartbeat_s": ph["heartbeat_s"], "handoff_path": ph["handoff_path"], "pr_url": ph["pr_url"],
            "now": dict(last) if last else None, "spent_usd": round(sum(spent.values()), 4),
            "preflight": pf, "release_prefill": merge_watch.release_prefill(conn, m["id"]) if ph["need"] == "release" else None, "quote": tplset.quote(conn, c), "template": c.get("template"), "template_key": m.get("template") or c.get("template"), "template_name": tplset.name_of(m.get("template") or c.get("template")),
            "template_inferred": bool(m.get("template_inferred")), "template_note": _template_note(m, c), "template_version": c.get("template_version"), "run": tplset.run_of(conn, c) if c.get("steps") else None,
            "id": m["id"], "lane": m["lane"], "title": title, "status": m["status"], "theme": m["theme"], "result": c.get("result"), "why": c.get("why"),
            "question": c.get("question"), "cites": c.get("cites", []), "days": c.get("days", 1), "day": missions.current_day(conn, m["id"]) if m["status"] == "running" else None,
            "lines": {"metric": c.get("target_metric"), "baseline": c.get("baseline"), "pass": c.get("success_at"), "stop": c.get("kill_at"), "min_sample": c.get("min_sample"),
                      "decide_on": c.get("decide_on")},
            "basis": c.get("basis"), "target": c.get("target"), "kill_rule": kill_rule(c), "locks": {"keys": c.get("lock_keys", []), "cooldown_days": c.get("cooldown_days", 14)},
            "show_me_first": bool(c.get("show_me_first")),
            "costs": {"buys": [{k: b[k] for k in ("provider", "what", "unit_price", "max_usd")} for b in c.get("buys", [])], "max_usd": sum(b["max_usd"] for b in c.get("buys", [])),
                      "spent_usd": round(sum(v for k, v in spent.items() if k != "anthropic"), 4), "model_usd": round(spent.get("anthropic", 0), 4)},
            "sheet": _sheet(conn, m, c), "pipeline": _pipeline(conn, m),
            "steps": [{"type": s["type"], "publishes": s.get("publishes", False)} for s in c.get("steps", [])], "publishes": c.get("publishes", []), "checks": c.get("checks", []),
            "critic": {"by": critic.get("by"), "score": critic.get("score"), "reasons": critic.get("reasons", []), "pass_mark": brain.MIN_SCORE,
                       "asked_by_owner": bool(critic.get("asked_by_owner"))} if critic else None,
            "pause_reason": m["pause_reason"], "app": m["app"], "coding": coding_findings.view(conn, m), "later": (later := bool(m["cooldown_until"] and m["cooldown_until"] > db.iso() and m["status"] == "waiting")),
            "back_at": m["cooldown_until"] if later else None,
            "signature": missions.card_sig(c), "pinned_at": m.get("pinned_at"), "created_at": m["created_at"], "updated_at": m["updated_at"], "actions": actions.for_card(conn, m, ph),
            "series": c.get("creative") if (c.get("creative") or {}).get("kind") == "outreach" else None}


def _sheet(conn, m: dict, c: dict) -> dict | None:
    """The pre-production sheet for a reels card: script, shots, voice, music and price, in plain words. None for every other lane."""
    creative = c.get("creative") or {}
    write = next((s.get("input") or {} for s in c.get("steps") or [] if s.get("type") == "reels.write"), None)
    if m.get("lane") != "reels" and not creative and write is None:
        return None
    from cc import reels
    try:
        rc = reels.rcfg(m["app"] if "app" in m else "")
    except (FileNotFoundError, KeyError, TypeError):
        rc = {}
    books = (write or {}).get("books") or ([creative.get("book")] if creative.get("book") else [])
    formats = (write or {}).get("formats") or ([creative.get("format")] if creative.get("format") else [])
    plan = (write or {}).get("plan") or []
    if creative.get("beats"):
        script = " ".join(b.get("spoken") or b.get("overlay") or "" for b in creative["beats"] if isinstance(b, dict)).strip()
        shots = [f"{b.get('t0', '')} {b.get('overlay') or b.get('spoken') or ''}".strip() for b in creative["beats"] if isinstance(b, dict)]
    elif plan:
        script = " ".join(p.get("opening", {}).get("text") or "" for p in plan if isinstance(p, dict)).strip()
        shots = [f"{p.get('format') or (formats[:1] or [''])[0]} from chapter {p.get('chapter')}: {p.get('opening', {}).get('text') or 'the stored opening'}" for p in plan if isinstance(p, dict)]
    else:
        brief = next(((s.get("input") or {}).get("brief") for s in c.get("steps") or [] if isinstance((s.get("input") or {}).get("brief"), dict)), None) or {}
        script = ("The script is written after you say yes, on a subject of its own (no book): every line, picture and the narration are new."
                  if "book" in brief and not brief["book"] else "The script is written after you say yes, from the book's chapter.")
        shots = [f"{name}: {((rc.get('formats') or {}).get(name) or {}).get('min_s', '')} to {((rc.get('formats') or {}).get(name) or {}).get('max_s', '')} seconds".replace("  to  seconds", "") for name in formats]
    music = []
    for slug in books:
        bed = next((b.get("music") for b in rc.get("books") or [] if b.get("slug") == slug), None)
        if bed:
            name = bed.removesuffix(".mp3").split("__")[0].replace("_", " ").replace("-", " ").strip()
            music.append(f"{name[:1].upper()}{name[1:]}, from our own library")
    voice_buy = next((b for b in c.get("buys") or [] if b.get("provider") in ("cartesia", "elevenlabs")), None)
    voice = f"{voice_buy['provider']}, at most ${voice_buy['max_usd']:.2f}" if voice_buy else "No spoken voice. The film's own sound is used."
    price = c.get("buys") or []
    price_line = "Nothing to buy." if not price else "At most " + " plus ".join(f"${b['max_usd']:.2f} for {b['what']}" for b in price)
    out = {"script": script or "No script yet.", "shots": [s for s in shots if s], "voice": voice, "music": ", ".join(music) or "No music bed on this book.", "price": price_line}
    if plan and books and formats:
        return {**out, **_plan_sheet(conn, m, c, rc, books, formats, plan)}
    return {**out, "posting": post} if (post := _posting(conn, m, c, books)) else out


def _posting(conn, m: dict, c: dict, books: list) -> dict | None:
    """Where and when a reels card posts: its booking step's channels and first day. Once booked, the booked time; before that, while the card
    is open, the first free slot every channel shares from that day (it is booked for real only after the reel passes its checks)."""
    from cc import reels
    book = next((s.get("input") or {} for s in c.get("steps") or [] if s.get("type") == "reels.book"), None)
    if book is None:
        return None
    channels, day = book.get("channels") or [p["channel"] for p in c.get("publishes") or []], reels.post_from(book)
    booked = conn.execute("SELECT MIN(p.scheduled_at) FROM post p JOIN asset a ON a.id=p.asset_id WHERE a.mission_id=? AND p.status!='deleted' "
                          "AND p.scheduled_at IS NOT NULL", (m["id"],)).fetchone()[0]
    if booked:
        return {"channels": channels, "when": booked, "post_from": day.isoformat() if day else None, "note": "Booked with the scheduler."}
    brief = book.get("brief") or {}
    when, slug = None, brief.get("book") or (books[0] if books else None) or ("no_book" if "book" in brief else None)  # a reel with no book has no same-book gap
    if slug and m["status"] in ("waiting", "approved", "running", "paused"):
        try:
            w = reels.first_slot(conn, m["app"], channels, slug, day)
            when = db.iso(w) if w else None
        except (OSError, ValueError, KeyError):
            when = None
    note = ("Booked once the reel passes its checks, at the first free slot every channel shares" + (f" from {day:%A %B} {day.day}" if day else "") +
            ("; the time shown is that slot as things stand now." if when else "."))
    return {"channels": channels, "when": when, "post_from": day.isoformat() if day else None, "note": note}


def _beats(fmt: str, ch: int, order: list[int], clean: bool) -> list[dict]:
    """What the render code does for a format, second by second, in plain words (`reels._cut_spec`, `_glimpse_spec`). `order` is the chapters its excerpts come from."""
    poster = {"at": "0 to 3 s", "what": f"The book's poster fills the screen for the first {reels.POSTER_S:g} s, with your opening line in large type over it until about 3 s."}
    lines = "Short on-screen lines written for this reel appear at the top" if clean else "Nothing is drawn over the film except the opening and closing lines, because it has captions of its own"
    if fmt == "glimpse" and clean:
        beats = [{"at": "0 to 3 s", "what": f"The poster shows for half a second, then {reels.CUT_N} fast cuts of about half a second each play, muted, from spread-out moments of the book's other chapters. "
                                         "Your opening line stays in large type over all of it."},
                 {"at": "3 s on", "what": f"One excerpt from chapter {ch} plays with its own sound, {reels.EXCERPT_S['glimpse'][1]:g} to {reels.EXCERPT_S['glimpse'][2]:g} s long (it ends on a whole caption line), "
                                          "with the book's title near the top."}]
    elif fmt == "glimpse":
        beats = [poster, {"at": f"{reels.POSTER_S:g} s on", "what": f"One excerpt from chapter {ch} of the published film plays with its own sound, {reels.EXCERPT_S['glimpse'][1]:g} to {reels.EXCERPT_S['glimpse'][2]:g} s long. {lines}."}]
    elif fmt == "text_hook":
        beats = [poster, {"at": f"{reels.POSTER_S:g} s to the end", "what": f"One excerpt from chapter {ch} of the film plays with its own sound, 18 s or a little more (it ends on a whole caption line). {lines}"
                                                                          f"{', one after another, from about 3 s' if clean else ''}."}]
    elif fmt == "promo":
        beats = [poster, {"at": f"{reels.POSTER_S:g} s on", "what": f"{len(order)} excerpts of 7 s or a little more each play with their own sound, from chapter{'s' if len(order) > 1 else ''} "
                                                                    f"{', '.join(map(str, order))}. {lines}{' of each excerpt' if clean else ''}."}]
    else:
        return []
    return [*beats, {"at": "last 2.6 to 0.4 s", "what": "Your closing line is drawn near the bottom."},
            {"at": "throughout", "what": "The book's own music bed plays quietly under it and fades out over the last half second."}]


def _source(conn, app: str, opening_id: str) -> dict | None:
    """The market pattern behind a card's opening line, with its best source reels; None when the opening has none (or the pattern is gone)."""
    row = conn.execute("SELECT json_extract(tags,'$.pattern') AS pid FROM asset WHERE id=?", (opening_id,)).fetchone()
    p = conn.execute("SELECT * FROM market_pattern WHERE id=? AND app=?", (row["pid"], app)).fetchone() if row and row["pid"] else None
    if p is None:
        return None
    s = _pattern_stats(conn, app, p["id"]).get(p["id"], {"reels": 0, "accounts": 0, "median_outlier": None})
    items = conn.execute("SELECT id, title, account, thumb, url, outlier, views, dna FROM market_item WHERE app=? AND pattern_id=? ORDER BY outlier DESC, views DESC, id LIMIT 4", (app, p["id"])).fetchall()
    return {"pattern": {"id": p["id"], "template": p["template"], "why": p["why"] or "", "hook_type": p["hook_type"], "format": p["format"], **s, "score": _score(s["median_outlier"], s["accounts"])},
            "reels": [_example(r) for r in items]}


def _plan_sheet(conn, m: dict, c: dict, rc: dict, books: list, formats: list, plan: list) -> dict:
    """What a card with a fixed plan (a mix, or one made from a market pattern) will make: our own film cut, the beats, how it is made and when it would post."""
    from cc import editing
    app, fmt, first = m["app"], formats[0], plan[0]
    slug = first.get("book") or books[0]  # a plan entry may name its own book
    names, many = parts.book_names(rc), len(plan) > 1
    ch, order, clean = first["chapter"], [first["chapter"]], True
    try:
        info = reels.book_info(rc, slug)
        title, nch = info["chapters"].get(ch), sorted(info["chapters"])
        clean = reels.lines_drawn(info, {"format": fmt, "chapter": ch})
        order = [nch[(nch.index(ch) + i) % len(nch)] for i in range(min(3, len(nch)))] if fmt == "promo" else order
    except (OSError, ValueError, KeyError, StopIteration):
        title = None
    spec = rc["formats"].get(fmt) or {}
    source = _source(conn, app, first["opening"]["id"])
    theirs = editing.MARKET_FORMATS.get(source["pattern"]["format"], ("other",)) if source else ()
    channels = (c.get("steps") and next((s["input"].get("channels") for s in c["steps"] if s.get("type") == "reels.write"), None)) or rc["default_channels"]
    when, whens, why = None, [], "The exact time is booked after the checks pass."
    if m["status"] == "waiting":
        try:
            per_day = next((s["input"].get("per_day") for s in c.get("steps") or [] if s.get("type") == "reels.write"), None) or 1
            who = [v.get("book") or books[0] for v in plan] if any(v.get("book") for v in plan) else slug
            s = mix.schedule(conn, app, rc, len(plan), per_day, channels, who, names.get(slug[:3]) or slug)
            whens = [db.iso(w) for w in s["whens"]]
            when = whens[0]
            if s["pauses_after"] == 0:
                why += " The lane books at most 15 days ahead, so the card will pause until you resume it."
        except (ValueError, OSError, KeyError) as e:
            why += f" The lane cannot book yet: {e}"
    ours = {"book": names.get(slug[:3]) or slug, "chapter": ch, "chapter_title": title, "format": fmt, "seconds": f"{spec.get('min_s')} to {spec.get('max_s')}",
            "opening": first["opening"]["text"], "closing": first["ending"]["text"], "beats": _beats(fmt, ch, order, clean)}
    if many:
        titles = {}
        for v in plan:
            b = v.get("book") or books[0]
            if b not in titles:
                try:
                    titles[b] = reels.book_info(rc, b)["chapters"]
                except (OSError, ValueError, KeyError, StopIteration):
                    titles[b] = {}
        ours["videos"] = [{"n": i + 1, "book": names.get((v.get("book") or books[0])[:3]) or v.get("book") or books[0], "chapter": v["chapter"],
                           "chapter_title": titles[v.get("book") or books[0]].get(v["chapter"]), "opening": v["opening"]["text"], "when": whens[i] if i < len(whens) else None}
                          for i, v in enumerate(plan)]
        ours["book"] = ", ".join(dict.fromkeys(v["book"] for v in ours["videos"]))
        ours["chapter"] = ours["chapter_title"] = None
    return {"ours": ours,
            "made": {"route": "own_film", "how": ("Cut from our own finished films, each video from its own book and chapter" if many else f"Cut from our own finished film of chapter {ch}") + ", with the opening and closing lines drawn on screen. Nothing is bought.",
                     "note": f"The source reels are “{source['pattern']['format']}” reels, which we do not make that way, so this is made as {fmt}." if source and fmt not in theirs else None},
            "posting": {"channels": channels, "when": when, "note": why}, "source": source}


STAGES = {"written": "written", "rendered": "made", "checked": "checked", "held": "held", "booked": "booked", "posted": "posted", "live": "posted"}


def _plain_error(error: str | None) -> str | None:
    """A failed job's first line without the exception's name; never a stack trace."""
    line = (error or "").strip().splitlines()[0] if (error or "").strip() else ""
    head, sep, rest = line.partition(": ")
    return (rest if sep and head.isidentifier() else line)[:140] or None


def _step_note(js: list, days: int, multi: bool, state: str) -> str | None:
    """Day of the card, a short count from what the step stored ("1 written"), or why it failed."""
    if state == "failed":
        return _plain_error(next(j["error"] for j in js if j["status"] == "failed"))
    done, counts = [j for j in js if j["status"] == "done"], {}
    for j in done:
        for k, v in json.loads(j["output"] or "{}").items():
            if isinstance(v, int) and not isinstance(v, bool):
                counts[k] = counts.get(k, 0) + v
    note = [f"day {max((int(j['idem_key'].split(':')[1]) for j in js), default=1)} of {days}"] if multi else []
    if state == "waiting" and any(j["status"] == "paused" for j in js):
        note.append(_plain_error(next(j["error"] for j in js if j["status"] == "paused")) or "paused")
    note += [f"{v} {k}" for k, v in counts.items() if v][:1]
    return ", ".join(note) or None


def _pipeline(conn, m: dict) -> dict | None:
    """A started card's own steps and reels, so the Queue shows how far it has got. None for a card that has not started (no job yet)."""
    jobs = conn.execute("SELECT seq, status, error, output, idem_key, updated_at FROM job WHERE mission_id=? ORDER BY seq, id", (m["id"],)).fetchall()
    if m["status"] in ("waiting", "rejected", "idea") or not jobs:
        return None
    days, steps = m["card"].get("days", 1), []
    for seq, s in enumerate(m["card"].get("steps") or []):
        js, end = [j for j in jobs if j["seq"] == seq], (s.get("input") or {}).get("when") == "end"
        have = {j["status"] for j in js}
        state = "running" if "running" in have else "failed" if "failed" in have else "waiting" if have & {"queued", "paused"} else "done" if "done" in have else "todo"
        multi = days > 1 and not end
        steps.append({"type": s["type"], "state": state, "at": max((j["updated_at"] for j in js), default=None), "note": _step_note(js, days, multi, state) if js else None})
    return {"steps": steps, "reels": _pipeline_reels(conn, m)}


def _pipeline_reels(conn, m: dict) -> list[dict]:
    from cc import editing
    assets = conn.execute("SELECT * FROM asset WHERE mission_id=? AND kind='reel' ORDER BY id", (m["id"],)).fetchall()
    if not assets:
        return []
    rc = reels.rcfg(m["app"])
    by: dict[str, list] = {}
    for r in conn.execute(f"SELECT p.asset_id, p.id, p.channel, p.url, p.status, p.scheduled_at, r.views, r.watch_ratio FROM post p LEFT JOIN post_result r ON r.post_id=p.id "
                          f"WHERE p.asset_id IN ({','.join('?' * len(assets))}) ORDER BY p.scheduled_at, p.id", [a["id"] for a in assets]):
        by.setdefault(r["asset_id"], []).append(r)
    out = []
    for a in assets:
        t, ps = json.loads(a["tags"] or "{}"), by.get(a["id"], [])
        spec = t.get("spec") or {}
        posted = [p for p in ps if p["status"] == "posted"]
        stage = "posted" if posted else "booked" if any(p["status"] == "scheduled" for p in ps) else STAGES.get(a["status"], "written")
        out.append({"id": a["id"], "hook": spec.get("hook_text") or a["title"] or "", "book": editing._asset_book(t), "format": spec.get("format"), "stage": stage,
                    "poster": media_file(t.get("poster9") or t.get("poster3")) is not None,
                    "checks": editing._checks(rc, t) if stage in ("checked", "held", "booked", "posted") else [],
                    "booked": [{"channel": p["channel"], "when": p["scheduled_at"]} for p in ps if p["status"] == "scheduled"],
                    "posts": [{"channel": p["channel"], "url": p["url"], "views": whole(p["views"]), "watch_ratio": round(p["watch_ratio"], 4) if p["watch_ratio"] is not None else None} for p in posted]})
    return out


RESULTS_SHOWN = 10


def _result(conn, m: dict, worker: dict | None = None) -> dict:
    """A finished card with its verdict, the numbers it measured in plain sentences, what it cost in all (model included) and its lesson."""
    r = json.loads(m["result"]) if m.get("result") else {}
    cost = conn.execute("SELECT COALESCE(SUM(usd), 0) FROM spend WHERE mission_id=?", (m["id"],)).fetchone()[0]
    return {**_card(conn, m, worker), "verdict": m.get("verdict"), "numbers": result_numbers(r, m["card"]), "cost_usd": round(cost, 4), "lesson": m.get("lesson"), "next_step": r.get("next")}


def queue(conn, app: str) -> dict:
    w = phase.worker_state(conn)
    out = {"app": app, "worker": w, **{k: [_card(conn, m, w) for m in fn(conn, app)] for k, fn in (("waiting", missions.list_waiting), ("running", missions.list_running), ("paused", missions.list_paused))}}
    out["results"] = [_result(conn, m, w) for m in missions.list_results(conn, app, limit=500) if not m["card"].get("imported")][:RESULTS_SHOWN]
    out["your_turn"] = inbox.view(conn, app)  # the Queue badge reads this; Today's "Your turn" block reads the same list
    return out


STEP_STATES = {"queued": "queued", "running": "running", "done": "done", "failed": "failed", "paused": "paused", "canceled": "canceled"}


def _label(step_type: str) -> str:
    return step_type.replace(".", " ").replace("_", " ").capitalize()


def runs(conn, mission_id: str, after: int = 0) -> dict | None:
    """One card's run: its steps with their states, and the ledger lines after id `after`. None when there is no such mission."""
    row = conn.execute("SELECT * FROM mission WHERE id=?", (mission_id,)).fetchone()
    if row is None:
        return None
    m = dict(row)
    m["card"] = c = json.loads(m["card"])
    now, w = db.utcnow(), phase.worker_state(conn)
    ph = phase.of(conn, m, w, now)
    jobs = conn.execute("SELECT * FROM job WHERE mission_id=? ORDER BY seq, created_at, id", (mission_id,)).fetchall()
    started = {r[0]: r[1] for r in conn.execute("SELECT job_id, MIN(at) FROM run_event WHERE mission_id=? AND kind='stage' GROUP BY job_id", (mission_id,))}
    steps = []
    plan = {(seq, s["type"]) for seq, s in enumerate(c.get("steps") or [])}
    keys = sorted(plan | {(j["seq"], j["type"]) for j in jobs}, key=lambda k: (k[0] or 0, k[1]))
    for seq, kind in keys:
        s = {"type": kind}
        mine = [j for j in jobs if j["seq"] == seq and j["type"] == kind]
        if not mine:
            steps.append({"type": s["type"], "label": _label(s["type"]), "state": "todo", "attempts": 0, "started_at": None, "finished_at": None, "run_after": None, "note": None})
        for j in mine:
            state = STEP_STATES.get(j["status"], j["status"])
            if state == "running" and (db.age_s(j["heartbeat_at"] or j["locked_at"], now) or 0) >= jobs_mod.STALL_AFTER:
                state = "stalled"
            steps.append({"job_id": j["id"], "type": j["type"], "label": _label(j["type"]), "state": state, "attempts": j["attempts"] or 0, "started_at": started.get(j["id"]),
                          "finished_at": j["updated_at"] if state in ("done", "failed", "canceled") else None, "run_after": j["run_after"], "note": j["error"]})
    spent = conn.execute("SELECT COALESCE(SUM(usd),0) FROM spend WHERE mission_id=?", (mission_id,)).fetchone()[0]
    from cc import agent, decision_work, prompt_log
    investigation = agent.investigation_report(conn, mission_id) if any(j["type"] == "agent.code" for j in jobs) else None
    assessment = next((json.loads(j["output"] or "{}").get("report") for j in reversed(jobs) if j["type"] == "billing.assess"), None)
    result = json.loads(m.get("result") or "{}")
    answer_only = bool(m["status"] == "done" and c.get("question") and not steps and result.get("answered") == "yes")
    from cc import billing_followup
    follow = billing_followup.status(conn,m["app"],mission_id)
    if not follow and assessment and assessment.get("repair_task_id"):
        follow = billing_followup.status(conn,m["app"],assessment["repair_task_id"])
    title, source_question = card_brief.saved_heading(m["title"], c)
    task_brief, title = card_brief.for_display(conn, m, c, title)
    from cc import workflow
    return {"brief":task_brief, "workflow":workflow.snapshot(conn,m,c,history=True), "billing_followup":follow, "verification": product.verification_for(conn, m["app"], mission_id) if product.requires_release(c) else None,
            "investigation": investigation, "billing_recovery": bool(investigation and decision_work.can_recover(conn, mission_id)),
            "cursor_handoff": agent.cursor_handoff(conn, mission_id) if investigation or ph["need"] == "look" else None,
            "billing_report": assessment, "parent_id": m["parent_id"], "answer_only": answer_only, "outcome": {"verdict": m.get("verdict"), "numbers": result_numbers(result, c), "summary": result.get("summary"),
                        "lesson": m.get("lesson"), "next": result.get("next")}, "app": m["app"], "prompt_uses": prompt_log.recent(conn, m["app"], mission=mission_id), "mission_id": mission_id, "title": title, "source_question":source_question, "lane": m["lane"], "template": c.get("template"), "template_key": m.get("template") or c.get("template"),
            "template_name": tplset.name_of(m.get("template") or c.get("template")), "template_inferred": bool(m.get("template_inferred")),
            "template_version": c.get("template_version"), "phase": ph["phase"], "need": ph["need"], "phase_why": ph["why"],
            "heartbeat_s": ph["heartbeat_s"], "worker": w, "steps": steps, "events": ledger.events(conn, mission_id, after), "spent_usd": round(spent, 4),
            "max_usd": round(sum(b["max_usd"] for b in c.get("buys", [])), 4)}


def learn(conn, mission_id: str) -> dict | None:
    """The data behind a card's Learn tab (cc/learn_view.py). None when there is no such mission."""
    return learn_view.view(conn, mission_id)


def templates_view(conn, app=None) -> list[dict]:
    """Every template with its settings now, its defaults, the steps and model roles it has, what it needs and its version history."""
    rows = connections.listing(conn)
    counts = tplset.card_counts(conn, app)
    is_outreach = app is not None and identity.kind(conn, app) == "outreach"
    from cc import prompt_catalog
    prompts = prompt_catalog.listing(conn, app) if app else []
    choices = tplset.model_choices(conn)
    return [{**tplset.template_row(conn, t, rows, counts, choices),
             "prompts": [{"name": p["name"], "title": p["title"]} for p in prompts if t.id in p["templates"]]} for t in templates.TEMPLATES.values()
            if app is None or (t.id == "outreach.series") == is_outreach]


def connections_view(conn) -> list[dict]:
    return connections.listing(conn)


def ideas_view(conn, app: str) -> dict:
    lim, held = config.cfg()["limits"], ideas.by_lane(conn, app)
    free = ideas.view(conn, app, lanes.lcfg(app)["active"])
    return {"app": app, "stored": sum(map(len, held.values())), "free_total": free["ideas_free_total"], "per_lane_limit": lim["ideas_per_lane"], "total_limit": lim["ideas_total"],
            "lanes": [{"lane": lane, "free": n, "ideas": [{"id": m["id"], "title": m["title"], "why": m["card"].get("why"), "theme": m["theme"], "created_at": m["created_at"],
                                                           "expires_at": db.iso(datetime.fromisoformat(m["created_at"]) + timedelta(days=lim["idea_days"]))} for m in held.get(lane, [])]}
                      for lane, n in free["ideas_free_by_lane"].items()]}


# ---- product ---------------------------------------------------------------------------------------------------------

PRODUCT_LANES = ("product", "pipeline")
PRODUCT_DONE = 10  # finished product missions shown


def _lane_missions(rows) -> list[dict]:
    return [{"id": r["id"], "lane": r["lane"], "title": r["title"], "status": r["status"], "why": r["card"].get("why"), "result": r["card"].get("result"), "created_at": r["created_at"]}
            for r in rows if r["lane"] in PRODUCT_LANES]


def product_view(conn, app: str) -> dict:
    """What the Product screen shows: the problems found in stored data, errors and low reviews, experiments, shipped fixes, and the
    engineering cards waiting or running. Stored data only: no model, no outside service, no write. Linear is status only (never a key)
    and a repo's folder path is left out."""
    from cc import billing_followup
    h = product.health_signals_view(conn, app)
    exp = product.experiments_view(conn, app)
    cards = [_card(conn, m) for fn in (missions.list_waiting, missions.list_running) for m in fn(conn, app) if (m["card"] or {}).get("engineering")]
    return {
        "app": app,
        "tracking_checks": [billing_followup.status(conn,app,row[0]) for row in conn.execute(
            "SELECT mission_id FROM billing_followup WHERE app=? ORDER BY anchor_at DESC,mission_id LIMIT 10",(app,))],
        "signals": [{k: s.get(k) for k in ("id", "severity", "kind", "title", "why", "source_label", "repo", "cites")} for s in product.detected_signals(conn, app)],
        "health": {"errors": [{k: e.get(k) for k in ("id", "type", "message", "users", "count", "source", "screen")} for e in h["errors"]],
                   "reviews": [{k: r.get(k) for k in ("id", "title", "body", "rating", "theme")} for r in h["negative_reviews"]]},
        "experiments": {"posthog": [{k: e.get(k) for k in ("id", "name", "flag_key", "status", "rollout_pct")} for e in exp["posthog"]],
                        "revenuecat": [{k: o.get(k) for k in ("id", "name", "lookup_key", "is_current")} for o in exp["revenuecat"]]},
        "shipped": [{k: r.get(k) for k in ("mission_id", "title", "version", "pr_url", "metric_label", "unit", "baseline", "current", "verdict", "days_since")} for r in product.shipped_report(conn, app)],
        "linear": {k: v for k, v in product.linear_status(app).items() if k != "env"},
        "repos": [{k: r[k] for k in ("id", "label", "exists", "default_branch")} for r in product.repos_for(app)],
        "kinds": [{k: v[k] for k in ("id", "label", "lane", "desc")} for v in product.KINDS.values()],
        "cards": cards,
        "missions": {"waiting": _lane_missions(missions.list_waiting(conn, app)), "running": _lane_missions(missions.list_running(conn, app) + missions.list_paused(conn, app)),
                     "ideas": _lane_missions(ideas.live(conn, app)), "done": _lane_missions(missions.list_results(conn, app, limit=200))[:PRODUCT_DONE]},
    }


# ---- parts ----------------------------------------------------------------------------------------------------------

PART_KINDS = ("opening", "story", "ending")


def parts_view(conn, app: str, kind: str | None = None, book: str | None = None, channel: str | None = None) -> dict:
    """Stored parts with their results on one channel (the judged one by default). `enough` is false under `tag_min_posts` posts with views."""
    rc = reels.rcfg(app)
    channel = channel or rc["judged_channel"]
    floor = rc["scoring"]["tag_min_posts"]
    rows = conn.execute("SELECT a.id, a.tags, r.posts, r.posts_with_views, r.median_views, r.mean_watch_ratio, r.shares_saves_per_view, r.last_used FROM asset a "
                        "LEFT JOIN part_result r ON r.part_id=a.id AND r.channel=? WHERE a.app=? AND a.kind='part' ORDER BY a.id", (channel, app)).fetchall()
    out, counts, books = [], {k: 0 for k in PART_KINDS}, set()
    for r in rows:
        t = json.loads(r["tags"])
        counts[t["part"]] += 1
        if t.get("book"):
            books.add(t["book"])
        if (kind and t["part"] != kind) or (book and t.get("book") != book):
            continue
        with_views = r["posts_with_views"] or 0
        out.append({"id": r["id"], "kind": t["part"], "text": t["text"], "book": t.get("book"), "hook_type": t.get("hook_type"),
                    "chapter": t.get("chapter"), "length_s": whole(t["length_s"]) if t.get("length_s") is not None else None, "clean_master": t.get("clean_master"),
                    "source": t.get("source"), "posts": r["posts"] or 0, "posts_with_views": with_views, "median_views": whole(r["median_views"]) if r["median_views"] is not None else None,
                    "mean_watch_ratio": round(r["mean_watch_ratio"], 4) if r["mean_watch_ratio"] is not None else None,
                    "shares_saves_per_view": round(r["shares_saves_per_view"], 4) if r["shares_saves_per_view"] is not None else None,
                    "last_used": r["last_used"], "enough": with_views >= floor})
    names = parts.book_names(rc)
    line = _pass_line(conn, app, rc)
    return {"app": app, "channel": channel, "channel_name": _name(channel), "min_posts": floor, "counts": counts,
            "books": [{"code": c, "name": names.get(c, f"Book {c}")} for c in sorted(books)], "parts": out,
            "pass_line": {k: line[k] for k in ("median", "pass", "stop", "own_history")}}


# ---- the board ------------------------------------------------------------------------------------------------------

BOARD_CAP = 12  # newest items shown in a column; the column's total counts them all
PAUSE_WORDS = {"preview": "Waiting for you to look at it and resume the card"}


def _video(conn, names: dict[str, str], a, **extra) -> dict:
    """What every card on the board shows about one reel asset: its opening line, book, format, length and the parts it used by name."""
    t = json.loads(a["tags"] or "{}")
    spec = t.get("spec", {})
    code = str(t.get("book") or spec.get("book") or "")[:3]
    ids = t.get("parts") or []
    named = conn.execute(f"SELECT id, title, json_extract(tags, '$.part') AS kind FROM asset WHERE kind='part' AND id IN ({','.join('?' * len(ids))})", ids).fetchall() if ids else []
    length = t.get("length_s") or t.get("tags", {}).get("length_s")
    return {"id": a["id"], "line": spec.get("hook_text") or t.get("hook") or a["title"], "book": code or None, "book_name": names.get(code), "format": spec.get("format") or t.get("format"),
            "length_s": whole(round(length, 1)) if length else None, "parts": [{"id": r["id"], "kind": r["kind"], "text": r["title"]} for r in sorted(named, key=lambda r: ids.index(r["id"]))], **extra}


def _stuck(conn, a) -> str | None:
    """Why a video is not moving: the check's reasons when it was held, else the pause reason of its card."""
    if a["status"] == "held":
        reasons = json.loads(a["tags"] or "{}").get("reasons") or []
        return "; ".join(reasons) or "Held, no reason recorded"
    m = conn.execute("SELECT pause_reason FROM mission WHERE id=? AND status='paused'", (a["mission_id"],)).fetchone() if a["mission_id"] else None
    return None if m is None else PAUSE_WORDS.get(m["pause_reason"], m["pause_reason"] or "The card is paused")


def _column(conn, names: dict[str, str], sql: str, args: tuple, extra) -> dict:
    rows = conn.execute(sql, args).fetchall()
    return {"total": len(rows), "items": [_video(conn, names, a, **extra(a)) for a in rows[:BOARD_CAP]]}


def _post_column(conn, names: dict[str, str], app: str, measured: bool) -> dict:
    """Posts, not videos: each channel has its own time and its own numbers. Measured is the posted ones that have views."""
    sql = "FROM post p JOIN post_result r ON r.post_id=p.id WHERE p.app=? AND p.status='posted'" + (" AND r.views IS NOT NULL" if measured else "")
    rows = conn.execute(f"SELECT p.id, p.asset_id, p.channel, p.url, r.posted_at, r.scheduled_at, r.views, r.watch_ratio, r.hook, r.book, r.format, r.length_s {sql} "
                        "ORDER BY COALESCE(r.posted_at, r.scheduled_at) DESC, p.id LIMIT ?", (app, BOARD_CAP)).fetchall()
    items = []
    for r in rows:
        a = conn.execute("SELECT * FROM asset WHERE id=?", (r["asset_id"],)).fetchone() if r["asset_id"] else None
        item = _video(conn, names, a) if a else {"id": r["asset_id"], "line": r["hook"], "book": r["book"], "book_name": names.get(r["book"]), "format": r["format"],
                                                  "length_s": whole(round(r["length_s"], 1)) if r["length_s"] else None, "parts": []}
        items.append({**item, "post_id": r["id"], "channel": r["channel"], "channel_name": _name(r["channel"]), "at": r["posted_at"] or r["scheduled_at"], "url": r["url"],
                      "views": whole(r["views"]), "watch_ratio": round(r["watch_ratio"], 4) if r["watch_ratio"] is not None else None})
    return {"total": _count(conn, f"SELECT COUNT(*) {sql}", app), "items": items}


def board(conn, app: str) -> dict:
    """Every video in the one column its stored state puts it in. `written` to `checked` count videos that are not on any post yet; `complete` counts
    videos with a post still scheduled (one card for all its channels); `posted` and `measured` count posts, since each channel has its own time and
    numbers (`measured` is the posted ones with views, so it is part of `posted`). A held video carries the check's reason; one on a paused card, the card's."""
    rc = reels.rcfg(app)
    names = parts.book_names(rc)
    no_post = "NOT EXISTS(SELECT 1 FROM post p WHERE p.asset_id=a.id)"

    def waiting(*statuses: str) -> str:
        return f"SELECT a.* FROM asset a WHERE a.app=? AND a.kind='reel' AND a.status IN ({','.join('?' * len(statuses))}) AND {no_post} ORDER BY a.created_at DESC, a.id"

    def stuck(a) -> dict:
        return {"held": a["status"] == "held", "reason": _stuck(conn, a)}

    def slots(a) -> dict:
        s = conn.execute("SELECT channel, scheduled_at FROM post WHERE asset_id=? AND status='scheduled' ORDER BY scheduled_at", (a["id"],)).fetchall()
        return {**stuck(a), "channels": [{"channel": r["channel"], "channel_name": _name(r["channel"]), "at": r["scheduled_at"]} for r in s], "at": s[0]["scheduled_at"] if s else None}

    complete = ("SELECT a.* FROM asset a WHERE a.app=? AND a.kind='reel' AND (EXISTS(SELECT 1 FROM post p WHERE p.asset_id=a.id AND p.status='scheduled') "
                f"OR (a.status='booked' AND {no_post})) ORDER BY (SELECT MIN(scheduled_at) FROM post p WHERE p.asset_id=a.id AND p.status='scheduled'), a.id")
    summary = ads.summary(conn, app)
    gate, staged = summary["gate"], summary["staged"]
    counts = {k: 0 for k in PART_KINDS}
    for r in conn.execute("SELECT json_extract(tags, '$.part') AS kind, COUNT(*) AS n FROM asset WHERE app=? AND kind='part' GROUP BY 1", (app,)):
        counts[r["kind"]] = r["n"]
    return {"app": app, "cap": BOARD_CAP, "parts": counts, "timezone": rc["timezone"],
            "written": _column(conn, names, waiting("written"), (app, "written"), stuck),
            "stitched": _column(conn, names, waiting("rendered"), (app, "rendered"), stuck),
            "checked": _column(conn, names, waiting("checked", "held"), (app, "checked", "held"), stuck),
            "complete": _column(conn, names, complete, (app,), slots),
            "posted": _post_column(conn, names, app, False), "measured": _post_column(conn, names, app, True),
            "ad_candidate": {"total": len(staged), "gate_open": bool(gate and gate["open"]), "gate": {"have": gate["have"], "need": gate["need"]} if gate else None,
                             "items": [{"id": d["id"], "line": d["title"], "tracking_name": d.get("tracking_name"), "source_reel": d.get("source_reel")} for d in staged[:BOARD_CAP]]}}


# ---- posts and settings ---------------------------------------------------------------------------------------------

def posts(conn, app: str, weeks: int | None = None, channel: str | None = None) -> dict:
    where, args = ["app=?"], [app]
    if weeks:
        where.append("COALESCE(posted_at, scheduled_at)>=?")
        args.append(db.iso(db.utcnow() - timedelta(weeks=weeks)))
    if channel:
        where.append("channel=?")
        args.append(channel)
    clause = " AND ".join(where)
    rows = conn.execute(f"SELECT * FROM post_result WHERE {clause} ORDER BY COALESCE(posted_at, scheduled_at) DESC, post_id LIMIT ?", (*args, POSTS_CAP)).fetchall()
    keys = ("post_id", "channel", "book", "format", "length_s", "hook", "hook_type", "series", "control", "mission_id", "posted_at", "scheduled_at",
            "views", "watch_ratio", "likes", "comments", "shares", "saves")
    return {"app": app, "total": _count(conn, f"SELECT COUNT(*) FROM post_result WHERE {clause}", *args), "cap": POSTS_CAP,
            "posts": [{k: (bool(r[k]) if k == "control" else whole(r[k])) for k in keys} for r in rows]}


def _pool(rc: dict) -> list[dict]:
    """The reels pool's books with their finished chapters, read from the drive (a book whose files cannot be read is left out, as in `cc parts import`)."""
    out, names = [], parts.book_names(rc)
    for b in rc["books"]:
        try:
            chapters = reels.book_info(rc, b["slug"])["chapters"]
        except (OSError, ValueError, KeyError, StopIteration):
            continue
        if chapters:
            out.append({"slug": b["slug"], "code": b["slug"][:3], "name": names.get(b["slug"][:3], b["slug"]), "chapters": [{"n": n, "title": t} for n, t in sorted(chapters.items())]})
    return out


def settings(conn, app: str) -> dict:
    from cc import prefs
    if identity.kind(conn, app) == "outreach" or not (config.ROOT / "apps" / f"{app}.reels.yaml").is_file():
        return {"app": app, "kind": identity.kind(conn, app), "caps_monthly_usd": pricing.caps(conn), "provider_pricing": pricing.catalog(),
                "timezone": config.cfg().get("timezone", "UTC")}
    rc = prefs.overlay_reels(conn, app, reels.rcfg(app))
    return {"app": app, "limits": prefs.limits(conn, app), "caps_monthly_usd": pricing.caps(conn), "provider_pricing": pricing.catalog(), "timezone": rc["timezone"],
            "lanes": {"active": prefs.lane_list(conn, app), "off": lanes.planner_view(conn, app)["lanes_off"]},
            "channels": {ch: {"slots": spec["slots"], "route": rc.get("routes", {}).get(ch, "postiz")} for ch, spec in rc["channels"].items()},
            "judged_channel": rc["judged_channel"], "default_channels": rc["default_channels"],
            "formats": {f: {"min_s": spec["min_s"], "max_s": spec["max_s"], "needs_buy": spec.get("needs_buy")} for f, spec in rc["formats"].items()}, "default_formats": rc["default_formats"],
            "scoring": rc["scoring"], "targets": reels.targets(conn, app),
            "editable": prefs.describe(conn, app),
            "mix": {"max_picks": mix.MAX_PICKS, "within_days": mix.WITHIN_DAYS, "formats": mix.hook_formats(rc), "books": _pool(rc)}}


def today(conn, app: str) -> dict:
    """What the Today screen adds to flow, queue and product: the goal numbers, the funnel's biggest drop, installs by source, and alerts."""
    sb = state.scoreboard(conn, app)
    nums = {n["key"]: n for n in sb["numbers"]}
    payers = (nums.get("payers") or {}).get("value")
    mrr = (nums.get("mrr") or {}).get("value")
    from cc import coverage
    bars = funnel_bars(conn, app)
    path = coverage.for_app(conn, app)
    by = state.funnel(conn, app).get("by", {}).get("source", {})
    total = sum(by.values()) or 0
    installs = [{"name": name, "count": round(n), "share": round(n / total, 3) if total else 0} for name, n in sorted(by.items(), key=lambda kv: -kv[1])]
    try:
        groups = ads.summary(conn, app)["ad_groups"]
    except (FileNotFoundError, KeyError):
        groups = []
    alerts = []
    for i, a in enumerate(alerts_for(conn, app, sb, groups)):
        alerts.append({"id": f"alert_{i}", "key": a["key"], "text": a["text"], "ask": a["ask"]})
    return {"app": app,
            "goals": {"payers": None if payers is None else round(payers), "monthly_revenue": None if mrr is None else round(mrr, 2),
                      "observations": {k: {field: nums.get(k, {}).get(field) for field in ("day", "fresh", "source", "d7")} for k in ("mrr", "payers")},
                      "marks": [{"label": "10 paying subscribers", "done": (payers or 0) >= 10}, {"label": "$1,000 a month", "done": (mrr or 0) >= 1000},
                                {"label": "$10,000 a month", "done": (mrr or 0) >= 10000}, {"label": "$50,000 a month", "done": (mrr or 0) >= 50000}]},
            "funnel": {"steps": [{"key": s["key"], "label": s["label"], "count": round(s["count"]), "drop": bool(s.get("drop"))} for s in bars["steps"]],
                       "drop": bars["drop_summary"], "fix": bars["fix"], "stages": path["stages"], "weakest": path["weakest"]},
            "gate": path["gate"], "payers": path["payers"],
            "installs": installs, "alerts": alerts, "your_turn": inbox.view(conn, app), **watch_view(conn, app)}


def watch_view(conn, app: str) -> dict:
    """The growth emergency on Today: the alarms that are on (`cc.watch`, worst first), the cards the critic held this week, and the restart-posting button."""
    from cc import restart, watch
    try:
        alarms = watch.checks(conn)
    except Exception:  # noqa: BLE001 - the screen still loads when a check cannot read its data
        alarms = []
    return {"alarms": alarms, "held": brain.held(conn, app), "posting": watch.posting(conn), "restart": {"label": watch.RESTART["label"], "title": restart.TITLE}}


def ads_ladder(conn, app: str) -> dict:
    """Test, Repeat, Ad candidate, and the two paid stages (locked). Thresholds are the ones in force."""
    from cc import prefs
    rc = prefs.overlay_reels(conn, app, reels.rcfg(app))
    line = _pass_line(conn, app, rc)
    floor = rc["scoring"]["winner_floor"]
    summary = ads.summary(conn, app)
    gate = summary["gate"]
    rows = conn.execute("SELECT post_id, hook, watch_ratio, views, book, format FROM post_result WHERE app=? AND channel=? AND views IS NOT NULL ORDER BY watch_ratio DESC",
                        (app, rc["judged_channel"])).fetchall()
    passed = line["pass"] or 0
    test, repeat, won = [], [], []
    for r in rows:
        hold = r["watch_ratio"]
        item = {"id": r["post_id"], "line": r["hook"] or "", "hold": round(hold, 4) if hold is not None else None, "views": whole(r["views"]), "book": r["book"], "format": r["format"]}
        if hold is None or hold < passed:
            test.append(item)
        elif hold < floor:
            repeat.append(item)
        else:
            won.append(item)
    locked = not (gate and gate["open"])
    rule_paid = "Locked until the paid-ads gate opens" + (f" ({gate['have']:g} of {gate['need']:g} trial starts)." if gate else ".")
    return {"app": app, "pass": line["pass"], "winner_floor": floor, "gate": {"open": bool(gate and gate["open"]), "have": gate and gate["have"], "need": gate and gate["need"]} if gate else None,
            "stages": [
                {"id": "test", "title": "Test", "locked": False, "rule": "Posted, and still under the pass line, or with no hold number yet.", "count": len(test), "items": test[:12]},
                {"id": "repeat", "title": "Repeat", "locked": False, "rule": f"At or above the pass line and under the winner floor ({floor:.0%} hold).", "count": len(repeat), "items": repeat[:12]},
                {"id": "ad_candidate", "title": "Ad candidate", "locked": False, "rule": f"Above the winner floor ({floor:.0%}) or already staged as a paused draft. Nothing is published.",
                 "count": len(summary["staged"]) + len(won), "items": [{"id": d["id"], "line": d["title"] or "", "hold": None, "views": None, "book": d.get("theme"), "format": "draft"} for d in summary["staged"][:8]] + won[:8]},
                {"id": "paid_test", "title": "Paid test", "locked": locked, "rule": rule_paid, "count": 0, "items": []},
                {"id": "scale", "title": "Scale", "locked": locked, "rule": "Locked. Nothing here spends or turns an ad on.", "count": 0, "items": []}],}


# ---- the market (reel engine v2) ------------------------------------------------------------------------------------

MARKET_OTHERS = 600       # items shown beside the kept ones, most viewed first, so the chart has its background
MARKET_ACCOUNTS = 40
MARKET_TRACE = 12
STRONG_ACCOUNTS = 3       # a kept, decoded item whose pattern is seen in this many accounts is "strong"
LOCKED_NOTE = "Needs an Apify key and a priced card"
SOURCES = {  # id: (label, sub, tool, key it needs, note while locked, what flows to the collector)
    "youtube": ("YouTube Shorts", "Official API", "YouTube Data API", "GOOGLE_API_KEY", "Needs a Google API key (GOOGLE_API_KEY) or the YouTube sign-in (cc youtube auth)", "searched shorts"),
    "instagram": ("Instagram Reels", "Apify", "Apify", "APIFY_TOKEN", LOCKED_NOTE, "reels"),
    "tiktok": ("TikTok", "Apify", "Apify", "APIFY_TOKEN", LOCKED_NOTE, "videos"),
    "ad_library": ("Meta Ad Library", "Apify", "Apify", "APIFY_TOKEN", LOCKED_NOTE, "live ads")}


def _age_days(posted_at: str | None) -> int | None:
    try:
        return max(0, (db.utcnow() - datetime.fromisoformat(posted_at.replace("Z", "+00:00"))).days)
    except (AttributeError, ValueError):
        return None


def _median(values: list) -> float | None:
    vals = [v for v in values if v is not None]
    return round(statistics.median(vals), 2) if vals else None


def _score(median_outlier: float | None, accounts: int) -> float:
    """How strong a pattern is: its median outlier times log2 of the number of different accounts using it. One account scores 0 however large
    its reel was (log2 of 1), so single-account patterns come last; 2 accounts count x1, 4 x2, 8 x3."""
    return round(median_outlier * math.log2(accounts), 1) if median_outlier and accounts > 1 else 0.0


def _pattern_stats(conn, app: str, only: str | None = None) -> dict[str, dict]:
    by: dict[str, list] = {}
    for r in conn.execute("SELECT pattern_id, account_id, outlier FROM market_item WHERE app=? AND pattern_id " + ("=?" if only else "IS NOT NULL"), (app, only) if only else (app,)):
        by.setdefault(r["pattern_id"], []).append(r)
    return {pid: {"reels": len(rs), "accounts": len({r["account_id"] for r in rs if r["account_id"]}), "median_outlier": _median([r["outlier"] for r in rs])} for pid, rs in by.items()}


def _example(r) -> dict:
    return {"id": r["id"], "title": r["title"] or "", "account": r["account"], "thumb": r["thumb"], "url": r["url"], "outlier": r["outlier"], "views": r["views"],
            "opening": json.loads(r["dna"]).get("opening") if r["dna"] else None}


def _item(r, stats: dict) -> dict:
    age = _age_days(r["posted_at"])
    kept = bool(r["kept"])
    dna = json.loads(r["dna"]) if r["dna"] else None
    strong = kept and dna and r["pattern_id"] and stats.get(r["pattern_id"], {}).get("accounts", 0) >= STRONG_ACCOUNTS
    return {"id": r["id"], "platform": r["platform"], "kind": r["kind"], "url": r["url"], "account": r["account"], "title": r["title"] or "", "thumb": r["thumb"], "query": r["query"],
            "views": r["views"], "likes": r["likes"], "comments": r["comments"], "posted_at": r["posted_at"], "age_days": age,
            "length_s": whole(round(r["length_s"], 1)) if r["length_s"] is not None else None,
            "views_per_day": round(r["views"] / max(age, 1)) if r["views"] is not None and age is not None else None, "outlier": r["outlier"],
            "rank": r["rank"], "of": r["of_n"], "top_pct": round(r["rank"] / r["of_n"], 4) if r["rank"] and r["of_n"] else None,
            "kept": kept, "verdict": "strong" if strong else "study" if kept else "ordinary", "pattern_id": r["pattern_id"], "dna": dna}


def _accounts(rows: list) -> list[dict]:
    outliers = sorted(r["outlier"] for r in rows if r["outlier"] is not None)
    top = outliers[int(len(outliers) * 0.9)] if outliers else None  # the top 10% by outlier across everything captured
    by: dict[str, list] = {}
    for r in rows:
        if r["account_id"]:
            by.setdefault(r["account_id"], []).append(r)
    out = []
    for rs in by.values():
        best = sorted(rs, key=lambda r: -(r["outlier"] or 0))
        per_day = [r["views"] / max(_age_days(r["posted_at"]) or 1, 1) for r in rs if r["views"] is not None]
        out.append({"account": rs[0]["account"], "platform": rs[0]["platform"], "url": rs[0]["account_url"], "subs": rs[0]["account_subs"], "items": len(rs), "kept": sum(r["kept"] or 0 for r in rs),
                    "median_outlier": _median([r["outlier"] for r in rs]),
                    "top_share": round(sum(1 for r in rs if top is not None and r["outlier"] is not None and r["outlier"] >= top) / len(rs), 2),
                    "median_views_per_day": round(statistics.median(per_day)) if per_day else None, "thumbs": [r["thumb"] for r in best if r["thumb"]][:3]})
    return sorted(out, key=lambda a: (-a["kept"], -(a["median_outlier"] or 0), a["account"] or ""))[:MARKET_ACCOUNTS]


def node(id_: str, kind: str, title: str, sub: str, state: str, stat: str, tool: str) -> dict:
    return {"id": id_, "kind": kind, "title": title, "sub": sub, "state": state, "stat": stat, "tool": tool}


def _judge_stat(exam: dict | None) -> str:
    if not exam:
        return "not examined yet"
    pct = lambda x: round(x * 100)  # noqa: E731
    say = f"right {pct(exam['correct'])}% of the time when steady ({pct(exam['consistent'])}% of {exam['pairs']} pairs)"
    if exam["passed"]:
        return say
    steady = float(exam.get("min_consistent", judge.MIN_CONSISTENT))
    if exam["pairs"] < exam["min_pairs"]:
        return f"{say}, needs {exam['min_pairs']} pairs"
    if exam["consistent"] < steady:
        return f"changes its answer with the order too often ({pct(exam['consistent'])}% steady, needs {pct(steady)}%)"
    return f"{say}, needs {pct(exam['pass_at'])}%"


def _graph(srcs: list[dict], n: dict, run: dict, mc: dict, exam: dict | None) -> dict:
    """The 16 boxes of the workflow in pipeline order, each with an honest state and one short number, and the links between them."""
    step = run["step"] if run["state"] == "running" else None

    def st(did: bool, *steps: str) -> str:
        return "running" if step in steps else "done" if did else "idle"
    role = lambda k: f"Claude ({mc[k]['role']})"  # noqa: E731
    nodes = [node(s["id"], "source", s["label"], "Posted reels and their numbers" if s["id"] == "own_results" else SOURCES[s["id"]][1], s["state"],
                   f"{s['items']} " + ("reels" if s["id"] == "own_results" else "records") if s["state"] != "locked" else "locked",
                   "Command Center results" if s["id"] == "own_results" else SOURCES[s["id"]][2]) for s in srcs]
    nodes += [
        node("collector", "rule", "Collector", "Search, merge, drop repeats", st(n["captured"] > 0, "sweep"), f"{n['captured']} records", "Command Center"),
        node("gate", "rule", "Outlier gate", f"Views at {mc['gate_x']:g}x the account's usual or more", st(n["gated"], "gate"), f"{n['kept']} kept of {n['captured']}", "Command Center"),
        node("vision", "agent", "Picture reader", "Title, description and thumbnail", st(n["pictures"] > 0, "decode"), f"{n['pictures']} read", role("decode")),
        node("extractor", "agent", "Signal extractor", "Hook, template, format, beats, ask", st(n["decoded"] > 0, "decode"), f"{n['decoded']} decoded", role("decode")),
        node("library", "store", "Pattern library", "Decoded reels grouped by hook and format", st(n["patterns"] > 0, "patterns"), f"{n['patterns']} patterns", "Command Center"),
        node("scorer", "rule", "Scorer", "Median outlier x accounts using it", st(n["patterns"] > 0, "patterns"), f"{n['multi']} used by 2+ accounts", "Command Center"),
        node("approval", "person", "Your pick", "You tick the patterns to use", "done" if n["approved"] else "idle", f"{n['waiting']} waiting for you" if n["waiting"] else f"{n['approved']} approved", "You"),
        node("writer", "agent", "Opening writer", "Lines for a book from an approved pattern", "done" if n["written"] else "idle", f"{n['written']} lines stored", role("write")),
        node("judge", "agent", "Judge", "Two lines at a time", "live" if exam and exam["passed"] else "off", _judge_stat(exam), mc["judge"]["model"]),
        node("maker", "agent", "Reel maker", "Mixer and renderer", "idle", "uses the stored openings", "Command Center"),
        node("queue", "store", "Post queue", "Checks, booking and posting", "done" if n["scheduled"] else "idle", f"{n['scheduled']} scheduled", "Command Center")]
    links = [{"from": s["id"], "to": "collector", "label": SOURCES[s["id"]][5] if s["id"] in SOURCES else "results (counted only)"} for s in srcs]
    links += [{"from": a, "to": b, "label": label} for a, b, label in (
        ("collector", "gate", "all records"), ("gate", "vision", "kept reels"), ("gate", "extractor", "kept reels"), ("vision", "library", "what the picture shows"),
        ("extractor", "library", "decoded fields"), ("library", "scorer", "patterns"), ("scorer", "approval", "ranked patterns"), ("approval", "writer", "approved patterns"),
        ("writer", "judge", "opening lines"), ("judge", "maker", "best lines"), ("maker", "queue", "finished reels"))]
    return {"state": "running" if run["state"] == "running" else "complete" if run["finished_at"] and n["patterns"] else "idle", "nodes": nodes, "links": links}


def market_view(conn, app: str) -> dict:
    """The whole Market screen in one read: evidence map, item panel, workflow graph with its trace, accounts. Reads stored rows only."""
    mc = market.mcfg(app)
    rows = conn.execute("SELECT * FROM market_item WHERE app=?", (app,)).fetchall()
    stats = _pattern_stats(conn, app)
    last = market.run_state(conn, app)
    state = "running" if market.running(last) else "stopped" if last.get("state") == "stopped" else "idle"
    run = {"state": state, "started_at": last.get("started_at"), "spent_usd": round(last.get("spent_usd") or 0, 4), "max_usd": mc["decode"]["max_usd"],
           "step": last.get("step"), "finished_at": last.get("finished_at")}
    kept = [r for r in rows if r["kept"]]
    decoded = [r for r in kept if r["dna"]]
    shown = sorted(kept, key=lambda r: -(r["views"] or 0)) + sorted((r for r in rows if not r["kept"]), key=lambda r: -(r["views"] or 0))[:MARKET_OTHERS]
    ages = [a for a in (_age_days(r["posted_at"]) for r in rows) if a is not None]
    pat = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) AS n FROM market_pattern WHERE app=? GROUP BY status", (app,))}
    own = market.own_count(conn, app)
    srcs = [{"id": "own_results", "label": "Our own reels", "state": "live", "items": own, "note": None}]
    for id_, (label, _sub, _tool, env, note, _link) in SOURCES.items():
        ok = config.secret_or_none(env) is not None or (id_ == "youtube" and youtube.token_path().is_file())  # the sweep falls back to the app's own sign-in
        srcs.append({"id": id_, "label": label, "state": "live" if ok and id_ == "youtube" else "idle" if ok else "locked", "items": sum(1 for r in rows if r["platform"] == id_),
                     "note": None if ok and id_ == "youtube" else "The key is there, but the sweep does not read this source yet" if ok else note})
    n = {"own": own, "captured": len(rows), "kept": len(kept), "decoded": len(decoded), "patterns": sum(pat.values()), "approved": pat.get("approved", 0), "waiting": pat.get("new", 0),
         "gated": any(r["outlier"] is not None for r in rows), "pictures": sum(1 for r in decoded if "picture" in (json.loads(r["dna"]).get("basis") or [])),
         "multi": sum(1 for s in stats.values() if s["accounts"] >= 2),
         "written": _count(conn, "SELECT COUNT(*) FROM asset WHERE app=? AND kind='part' AND json_extract(tags,'$.pattern') IS NOT NULL", app),
         "scheduled": _count(conn, "SELECT COUNT(*) FROM post WHERE app=? AND status='scheduled'", app)}
    trace = conn.execute("SELECT at, title, text FROM market_event WHERE app=? ORDER BY id DESC LIMIT ?", (app, MARKET_TRACE)).fetchall()
    return {"app": app,
            "totals": {"captured": n["captured"], "kept": n["kept"], "decoded": n["decoded"], "accounts": len({r["account_id"] for r in rows if r["account_id"]}), "patterns": n["patterns"],
                       "approved": n["approved"], "median_age_days": round(statistics.median(ages)) if ages else None, "gate_x": mc["gate_x"], "last_sweep": max((r["fetched_at"] for r in rows), default=None)},
            "decoding": {"done": n["decoded"], "of": n["kept"], "running": state == "running" and run["step"] == "decode"},
            "run": {k: run[k] for k in ("state", "started_at", "spent_usd", "max_usd")},
            "sources": srcs, "items": [_item(r, stats) for r in shown], "accounts": _accounts(rows), "graph": _graph(srcs, n, run, mc, judge.exam_result(conn, mc["judge"]["model"])), "trace": [dict(r) for r in trace]}


CARD_COST_TTL_S = 600     # the "Make a card" price is worked out at most this often
_card_costs: dict[tuple, tuple[float, dict]] = {}


def _card_cost(conn, app: str, rc: dict) -> dict:
    """The most one "Make a card" click can cost in model calls (writing opening lines, then the critic's score), remembered for ten minutes.
    No model is called: the worst case is read from the prompts' sizes as `mix.preview` does (a placeholder opening stands in), else the largest
    these two calls have cost before."""
    key = (app, str(config.db_path()))
    if (got := _card_costs.get(key)) and time.monotonic() - got[0] < CARD_COST_TTL_S:
        return got[1]
    out = {"usd": None, "what": "The price cannot be worked out yet: no model call has been made for this and the prompts could not be read."}
    try:  # a dry run reads prompts and files; whatever fails here only means the second way is used
        wc, text = market.mcfg(app)["write"], "x" * 80
        brief = {"book": {"code": "000", "title": text, "theme": None, "chapters": {}}, "pattern": {k: text for k in ("hook_type", "format", "template", "why")}, "count": wc["lines"],
                 "allowed_claims": rc["allowed_claims"], "banned": rc["banned"]}
        writer = llm.call(wc["role"], user_content=json.dumps(brief), prompt_name=market.WRITE_PROMPT, schema=market.Openings, max_tokens=2000, app=app, label="market openings", dry_run=True, conn=conn).cost_usd
        part = {"id": "part_0000000000", "text": text}
        card = templates.build_card(conn, app, templates.Draft(template="reels.daily", title=text, why=text * 3, books=[rc["books"][0]["slug"]], formats=["text_hook"], channels=rc["default_channels"], per_day=1, days=1,
                                                               plan=[{"chapter": 1, "opening": part, "ending": part, "parts": [part["id"]]}]))
        critic = brain._ask("critic", brain.CRITIC, {"snapshot": brain.snapshot(conn, app), "cards": [card.model_dump()]}, brain.Verdicts, conn, app=app, dry_run=True, rules=True).cost_usd
        out = {"usd": round(writer * len(rc["books"]) + critic, 4), "what": f"The most one click can cost in model calls: one call writing opening lines for each of the {len(rc['books'])} books (only for a book with too few stored lines) "
               "and the critic scoring the card. Worked out from the size of the prompts; nothing was called to find it."}
    except Exception:  # noqa: BLE001
        past = [conn.execute("SELECT MAX(usd) FROM spend WHERE app=? AND provider='anthropic' AND label=?", (app, label)).fetchone()[0] for label in ("market openings", brain.CRITIC)]
        if all(v is not None for v in past):
            out = {"usd": round(past[0] * len(rc["books"]) + past[1], 4), "what": f"The most one click can cost in model calls: the largest each call has cost before, with one call writing opening lines for each of the {len(rc['books'])} books and one for the critic scoring the card."}
    _card_costs[key] = (time.monotonic(), out)
    return out


_card_blocks: dict[tuple, dict] = {}


def _card_block(conn, app: str) -> dict:
    """Why no card can be made now (`mix.card_block`), whether a refresh of the numbers is going, and what it found. The block is remembered per
    (newest pull of any source, today), since the scoreboard behind it is slow; the refresh state is read every time."""
    newest = conn.execute("SELECT MAX(value) FROM setting WHERE key LIKE 'collect.%.last_ok'").fetchone()[0]
    key = (app, str(config.db_path()), newest, db.utcnow().date())
    if key not in _card_blocks:
        _card_blocks.clear()
        _card_blocks[key] = mix.card_block(conn, app)
    block = _card_blocks[key]
    return {"blocked": block["reason"] if block else None, "stale": block["stale"] if block else [], "refresh": market.refresh_state(conn)}


def patterns_view(conn, app: str) -> dict:
    """The pattern library with the owner's ticks, best score first (a pattern from one account only is last), and the books openings can be written for."""
    rc = reels.rcfg(app)
    stats, names = _pattern_stats(conn, app), parts.book_names(rc)
    items: dict[str, list] = {}
    for r in conn.execute("SELECT id, title, account, thumb, url, outlier, views, dna, pattern_id FROM market_item WHERE app=? AND pattern_id IS NOT NULL ORDER BY outlier DESC, views DESC, id", (app,)):
        items.setdefault(r["pattern_id"], []).append(r)
    openings: dict[str, list] = {}
    for r in conn.execute("SELECT id, title, tags FROM asset WHERE app=? AND kind='part' AND json_extract(tags,'$.pattern') IS NOT NULL ORDER BY rowid", (app,)):
        t = json.loads(r["tags"])
        openings.setdefault(t["pattern"], []).append({"id": r["id"], "text": r["title"], "book": t.get("book")})
    ours = {r["pid"]: r for r in conn.execute(
        "SELECT json_extract(a.tags,'$.pattern') AS pid, SUM(r.posts) AS posts, AVG(r.mean_watch_ratio) AS watch FROM part_result r JOIN asset a ON a.id=r.part_id "
        "WHERE r.app=? AND r.channel=? AND json_extract(a.tags,'$.pattern') IS NOT NULL GROUP BY pid", (app, rc["judged_channel"]))}
    made, out = market.pattern_cards(conn, app), []
    for p in conn.execute("SELECT * FROM market_pattern WHERE app=?", (app,)):
        s = stats.get(p["id"], {"reels": 0, "accounts": 0, "median_outlier": None})
        o = ours.get(p["id"])
        out.append({"id": p["id"], "hook_type": p["hook_type"], "format": p["format"], "template": p["template"], "why": p["why"] or "", "reels": s["reels"], "accounts": s["accounts"],
                    "median_outlier": s["median_outlier"], "score": _score(s["median_outlier"], s["accounts"]),
                    "ours": {"posts": whole(o["posts"]), "watch_ratio": round(o["watch"], 4) if o["watch"] is not None else None} if o and o["posts"] else None,
                    "status": p["status"], "decided_at": p["decided_at"],
                    "examples": [_example(r) for r in items.get(p["id"], [])[:4]], "openings": openings.get(p["id"], []),
                    "card_format": market.card_format(rc, p), "cards": [{k: c[k] for k in ("id", "title", "status")} for c in made.get(p["id"], [])]})
    out.sort(key=lambda p: (-p["score"], -p["reels"], p["id"]))
    st = judge.status(conn, app)
    exam = st["exam"] and {k: st["exam"][k] for k in ("at", "model", "pairs", "consistent", "correct", "baseline_shorter", "pass_at", "passed")}
    return {"app": app, "judge": {"model": st["model"], "state": st["state"], "exam": exam}, "card": {**_card_cost(conn, app, rc), **_card_block(conn, app)},
            "counts": {k: sum(1 for p in out if p["status"] == k) for k in ("new", "approved", "held", "rejected")},
            "books": [{"code": b["slug"][:3], "slug": b["slug"], "title": names.get(b["slug"][:3]) or b["slug"]} for b in rc["books"]], "patterns": out}


# ---- the studio (made-up reels with a paid engine) -------------------------------------------------------------------

STUDIO_CARDS = ("waiting", "running", "paused")


def studio_view(conn, app: str) -> dict:
    """What the Studio form needs: the video engines with their price and whether their keys exist (names only), the angles, the channels and the
    studio cards still open. `POST /api/studio/propose` makes cards; this reads."""
    rc = reels.rcfg(app)
    engines = [{"id": e["id"], "label": e["short"], "what": e["best_for"], "price": e["cost_label"].replace("~", "About ").replace(" / reel", " a reel"),
                "usd_per_reel": float(re.search(r"\d+(?:\.\d+)?", e["cost_label"]).group(0)), "ready": e["ready"], "missing_keys": e["missing_keys"]} for e in studio.engine_catalog()]
    cards = conn.execute(f"SELECT id, title, status, created_at FROM mission WHERE app=? AND status IN ({','.join('?' * len(STUDIO_CARDS))}) "
                         "AND json_extract(card,'$.template')='studio.reel' ORDER BY created_at DESC, id", (app, *STUDIO_CARDS)).fetchall()
    return {"app": app, "engines": engines, "archetypes": [{"id": a["id"], "label": a["label"]} for a in studio.ARCHETYPES],
            "channels": [{"id": c, "label": _name(c)} for c in rc["channels"]], "cards": [dict(c) for c in cards], "propose": {"max_count": studio.MAX_COUNT}}


# ---- the stream -----------------------------------------------------------------------------------------------------

def fingerprint(app: str) -> dict[str, tuple]:
    """One cheap value per endpoint that changes when what that screen shows changes. Opens its own connection and closes it
    again, so nothing holds the database between checks."""
    conn = db.connect()
    try:
        def one(sql: str, *args) -> tuple:
            return tuple(conn.execute(sql, args).fetchone())

        def rows(sql: str, *args) -> tuple:
            return tuple(tuple(r) for r in conn.execute(sql, args))
        budget = rows("SELECT key,value FROM setting WHERE key LIKE 'pricing.cap.%' ORDER BY key")
        spend_rev = (one("SELECT MAX(id) FROM spend"), db.get_setting(conn, "usage.last_update"))
        stop = db.get_setting(conn, "stop")
        events, beat = one("SELECT MAX(id) FROM run_event"), one("SELECT MAX(heartbeat_at) FROM job")
        # R72: the agent writes a line per tool use. Those move only the open card's own `runs` view; the board reloads on milestones (a step, a pause, a result, a yes).
        milestones = one("SELECT MAX(id) FROM run_event WHERE kind NOT IN ('tool','model','agent','note','lease')")
        w = phase.worker_state(conn)
        mission = one("SELECT COUNT(*), MAX(updated_at) FROM mission WHERE app=?", app)
        annotations = one("SELECT COUNT(*), MAX(rowid) FROM mission_display WHERE app=?", app)
        job = one("SELECT COUNT(*), MAX(updated_at) FROM job WHERE app=?", app)
        post = rows("SELECT status, COUNT(*), MAX(COALESCE(posted_at, scheduled_at)) FROM post WHERE app=? GROUP BY status", app)
        asset = rows("SELECT status, COUNT(*) FROM asset WHERE app=? GROUP BY status", app)
        fetched = one("SELECT MAX(value) FROM setting WHERE key LIKE 'collect.%.last_ok'")  # set when each source finishes a pull
        env = tuple(p.stat().st_mtime if p.is_file() else None for p in (config.env_file_path(), config.board_keys_path(), connections._token_path("signin:youtube"), connections._token_path("signin:search")))
        tick = (timer_on(), _last_tick())
        files = tuple(p.stat().st_mtime for p in [config.ROOT / "config.yaml", *sorted((config.ROOT / "apps").glob(f"{app}.*yaml"))])
        # The Whiteboard moves with every ledger line and heartbeat (each agent's live line and clock), and with posts and spend.
        from cc import boards
        whiteboard = (stop, events, beat, job, post, spend_rev, (w["on"], w["job_id"]), one("SELECT COUNT(*), MAX(created_at) FROM asset WHERE app=?", app), fetched, env, mission,
                      boards.fingerprint(conn, app))
        return {"whiteboard": whiteboard, "status": (stop, budget, db.iso()[:7], one("SELECT COUNT(*), MAX(updated_at) FROM mission WHERE status='running'"), spend_rev, tick, (w["on"], w["job_id"])),
                "ai-usage": (db.iso()[:7], spend_rev, mission, annotations, job, files, db.get_setting(conn, "search.engine.chatgpt")),
                "flow": (stop, mission, job, post, asset, fetched, tick, one("SELECT MAX(id) FROM fact WHERE app=?", app), one("SELECT MAX(id) FROM spend")),
                "queue": (stop, budget, mission, annotations, job, post, asset, milestones, w["on"], env), "runs": (events, beat, annotations, one("SELECT MAX(id) FROM workflow_event WHERE app=?",app), one("SELECT MAX(id) FROM prompt_use WHERE app=?", app)),
                "outreach": (one("SELECT MAX(id) FROM outreach_event WHERE app_id=?", app),
                             rows("SELECT status,COUNT(*),MAX(updated_at) FROM job WHERE app=? AND type LIKE 'outreach.%' GROUP BY status", app),
                             rows("SELECT status,outcome,COUNT(*) FROM outreach_touch WHERE app_id=? GROUP BY status,outcome", app),
                             rows("SELECT key,value FROM setting WHERE key IN (?,?)", f"outreach.brief.{app}", f"outreach.playbook.{app}")),
                "templates": (mission, job, budget, one("SELECT COUNT(*), MAX(created_at) FROM template_setting")), "connections": (env, budget, (w["on"],)), "ideas": (mission,), "product": (mission, one("SELECT MAX(id) FROM fact WHERE app=?", app), one("SELECT COUNT(*), MAX(checked_at), SUM(attempts), MAX(anchor_at) FROM billing_followup WHERE app=?", app)), "posts": (post, fetched), "parts": (post, asset, fetched), "board": (stop, mission, post, asset, one("SELECT COUNT(*), MAX(id) FROM asset WHERE app=? AND kind='ad_draft'", app), fetched),
                "settings": (files, budget, env, one("SELECT MAX(id) FROM fact WHERE app=?", app), rows("SELECT key, value FROM setting WHERE key LIKE 'prefs.%' OR key LIKE 'search.engine.%' ORDER BY key")),
                "today": (fetched, one("SELECT MAX(fetched_at), SUM(value) FROM metric_daily WHERE app=? AND source='revenuecat'", app), mission, one("SELECT MAX(id) FROM fact WHERE app=?", app), one("SELECT MAX(day), SUM(value) FROM metric_daily WHERE app=? AND metric='installs'", app)),
                "ads": (post, one("SELECT COUNT(*), MAX(id) FROM asset WHERE app=? AND kind='ad_draft'", app), one("SELECT MAX(id) FROM fact WHERE app=?", app)),
                "schedules": (files, spend_rev, budget, db.iso()[:7], rows("SELECT key, value FROM setting WHERE key LIKE 'schedule.%' OR key IN ('brain.last_morning', 'weekly.last_week', ?, ?) ORDER BY key", market.RUN_KEY, search.RUN_KEY),
                              fetched, one("SELECT MAX(id) FROM spend"), tick),
                "studio": (one("SELECT COUNT(*), MAX(updated_at) FROM mission WHERE app=? AND status IN ('waiting','running','paused') AND json_extract(card,'$.template')='studio.reel'", app),
                           tuple((e["id"], e["ready"]) for e in studio.engine_catalog())),
                "market": (one("SELECT COUNT(*), MAX(fetched_at), MAX(decoded_at), SUM(kept), SUM(dna IS NOT NULL) FROM market_item WHERE app=?", app), one("SELECT COUNT(*), MAX(id) FROM market_event WHERE app=?", app),
                           rows("SELECT status, COUNT(*) FROM market_pattern WHERE app=? GROUP BY status", app), db.get_setting(conn, market.RUN_KEY)),
                "editing": (post, asset, fetched, one("SELECT COUNT(*), MAX(updated_at) FROM rule WHERE app=?", app), one("SELECT COUNT(*), MAX(updated_at) FROM job WHERE app=? AND type LIKE 'reels.%'", app),
                            one("SELECT COUNT(*), MAX(decoded_at) FROM market_item WHERE app=? AND kept=1", app), rows("SELECT status, COUNT(*) FROM market_pattern WHERE app=? GROUP BY status", app)),
                "stores": (one("SELECT COUNT(*), MAX(fetched_at) FROM store_snapshot WHERE app=?", app), one("SELECT COUNT(*), MAX(at) FROM aso_suggestion WHERE app=?", app),
                           rows("SELECT key, value FROM setting WHERE key LIKE ? ORDER BY key", f"stores.%.{app}")),
                "search": (one("SELECT COUNT(*), MAX(fetched_at) FROM search_page WHERE app=?", app), one("SELECT COUNT(*), MAX(id) FROM search_answer WHERE app=?", app),
                           one("SELECT COUNT(*), MAX(id) FROM search_event WHERE app=?", app), one("SELECT COUNT(*), MAX(updated_at) FROM mission WHERE app=? AND lane IN ('seo','aeo')", app),
                           db.get_setting(conn, search.RUN_KEY)),
                "patterns": (rows("SELECT status, COUNT(*), MAX(updated_at) FROM market_pattern WHERE app=? GROUP BY status", app), one("SELECT COUNT(*), MAX(decoded_at), MAX(fetched_at) FROM market_item WHERE app=? AND pattern_id IS NOT NULL", app),
                             one("SELECT COUNT(*), MAX(rowid) FROM asset WHERE app=? AND kind='part' AND json_extract(tags,'$.pattern') IS NOT NULL", app),
                             rows("SELECT key, value FROM setting WHERE key LIKE 'collect.%' ORDER BY key"))}
    finally:
        conn.close()


async def stream(app: str, every: float, beat: float):
    """Server-sent events: one `changed` event naming the endpoints whose fingerprint moved, and a comment when quiet for `beat` seconds.
    It ends when the server drops the response (the client went away): the sleep is where the cancel arrives."""
    last, sent = await asyncio.to_thread(fingerprint, app), time.monotonic()
    yield ": connected\n\n"
    while True:
        await asyncio.sleep(every)
        now = await asyncio.to_thread(fingerprint, app)
        moved = [k for k in now if now[k] != last[k]]
        last = now
        if moved:
            yield f"event: changed\ndata: {json.dumps({'endpoints': moved})}\n\n"
            sent = time.monotonic()
        elif time.monotonic() - sent >= beat:
            yield ": heartbeat\n\n"
            sent = time.monotonic()


# ---- words and rules shared with the web routes (kill rule, result numbers, funnel, alerts, media files) ------------------

HEALTH = {"revenuecat": "Revenue numbers", "posthog": "App usage numbers", "posthog_web": "Website numbers", "appleads": "Apple Ads numbers",
          "asc": "App Store numbers", "drive": "External drive", "reconcile": "Billing event coverage"}


def fmt(v, unit="count") -> str:
    if v is None or not isinstance(v, (int, float)):
        return "No data yet"
    if unit == "usd":
        return f"${v:,.0f}" if abs(v) >= 1000 else f"${v:,.2f}"
    if unit == "pct":
        return f"{v:.1f}%"
    return f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.1f}"


def day_words(s) -> str:
    try:
        return date.fromisoformat(str(s)[:10]).strftime("%b %-d")
    except ValueError:
        return str(s or "")


def ago(iso) -> str:
    """A stored time in plain words: "12 minutes ago", "3 hours ago", "yesterday", "Dec 2"."""
    if not iso:
        return "never"
    try:
        then = db.parse_iso(iso)
    except ValueError:
        return day_words(iso)
    now = db.utcnow()
    secs = (now - then).total_seconds()
    if secs < 60:
        return "just now"
    for size, unit in ((3600, "minute"), (86400, "hour")):
        if secs < size:
            n = int(secs // (size / 60 if unit == "minute" else 3600))
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    return "yesterday" if (now.date() - then.date()).days == 1 else day_words(iso)


def health_line(h: dict) -> str:
    """One pipeline-health row as a sentence: "Revenue numbers: fresh, updated 12 minutes ago"."""
    label = HEALTH.get(h["key"].split(":")[-1], h["key"])
    if h["key"] == "reconcile":
        return h["detail"]
    if not h["key"].startswith("source:"):
        return f"{label}: {'OK' if h['ok'] else 'Problem'}"
    if h["ok"]:
        return f"{label}: fresh, " + (f"updated {ago(h['last_ok'])}" if h["last_ok"] else f"newest data from {day_words(h['newest'])}")
    return (f"{label}: out of date, " + (f"last updated {ago(h['last_ok'])}" if h["last_ok"] else "never updated")
            + (f"; newest data from {day_words(h['newest'])}" if h["newest"] else ""))


def pct(v) -> str:
    """A 0..1 share as a percentage, or a dash while there is nothing to show."""
    return "–" if v is None else f"{v * 100:.1f}%"


def kill_rule(c: dict) -> str:
    rule = "It pauses by itself if a step would cost more than quoted, touch a channel not on the card, or fail a check."
    if c.get("target_metric") and (c.get("kill_at") is not None or c.get("success_at") is not None):
        label = state.definitions()["metrics"].get(c["target_metric"], {}).get("label", c["target_metric"])
        rule = (f"Judged on {label}" + (f" on {day_words(c['decide_on'])}" if c.get("decide_on") else "") +
                (f": scale at {c['success_at']}" if c.get("success_at") is not None else "") +
                (f", stop at {c['kill_at']}" if c.get("kill_at") is not None else "") +
                (f" (now {c['baseline']})" if c.get("baseline") is not None else "") +
                (f", needs at least {c['min_sample']} samples" if c.get("min_sample") else "") + ". " + rule)
    if c.get("basis"):
        rule += f" The lines come from {c['basis']}. " + (f"Outside target {c['target']:g}: shown beside the result, it never passes or stops a mission." if c.get("target") is not None else "No outside target set yet.")
    return rule


def result_numbers(r: dict, card: dict | None = None) -> list[str]:
    """What a finished mission measured, as plain sentences (every lane stores its own keys); `card` adds the gap to its outside target."""
    out = []
    if r.get("value") is not None:
        out.append(f"{fmt(r['value'])} measured" + (f" on {fmt(r['sample'])} samples" if r.get("sample") is not None else ""))
    if r.get("watch_ratio") is not None:
        out.append(f"on average {pct(r['watch_ratio'])} of each reel was watched, over {fmt(r.get('views'))} views")
    if r.get("conversion") is not None:
        out.append(f"the page turned {pct(r['conversion'])} of its views into downloads" + (f", the default page {pct(r['default_conversion'])}" if r.get("default_conversion") is not None else "")
                   + f", on {fmt(r.get('page_views'))} page views")
    if (r.get("lift") is not None) and r.get("control", {}).get("watch_ratio") is not None:
        out.append(f"learned reels held {pct(r['learned']['watch_ratio'])} against {pct(r['control']['watch_ratio'])} for plain control reels, a lift of {r['lift']:.2f} times")
    if r.get("killed"):
        out.append(f"stopped: {r['killed']}")
    got = r["watch_ratio"] if r.get("watch_ratio") is not None else r.get("value") if r.get("metric") == "view_fraction" else None
    if got is not None and (card or {}).get("basis"):
        t = card.get("target")
        out.append(f"target {t:g}, this result is {got / t * 100:.0f}% of it" if t else "no outside target set yet")
    return out


def handoff(reason: str | None) -> dict | None:
    """The file a mission waits on when it is paused for a Claude session: its path and first lines (read only inside the allowed folders)."""
    kind, arg = states.split(reason)
    if kind != "handoff":
        return None
    path = arg.strip()
    file = media_file(path) if Path(path).is_absolute() else None
    lines = file.read_text(errors="replace").splitlines()[:12] if file else []
    return {"path": path, "lines": "\n".join(lines)}


def _sum_metric(conn, app: str, metric_id: str, days: int) -> float:
    return sum(state._window(state._daily(conn, app, metric_id), db.utcnow().date(), days))


def funnel_bars(conn, app: str, days: int = 28) -> dict:
    """Store impressions and page views, then the in-app steps. The biggest drop is marked."""
    steps = [{"key": key, "label": label, "count": _sum_metric(conn, app, key, days), "share_of_installs": None}
             for key, label in (("asc.store_impressions", "Store impressions"), ("asc.page_views", "Page views"))]
    steps += [{"key": s["key"], "label": s["label"], "count": s["count"], "share_of_installs": s.get("share_of_installs")}
              for s in state.funnel(conn, app, days)["steps"]]
    peak = max((s["count"] for s in steps), default=0) or 1
    drop_at, worst = None, 1.0
    for i in range(1, len(steps)):
        prev = steps[i - 1]["count"]
        if prev <= 0:
            continue
        ratio = steps[i]["count"] / prev
        if ratio < worst:
            worst, drop_at = ratio, i
    impressions = steps[0]["count"]
    for i, s in enumerate(steps):
        if i == 1 and impressions > 0:
            s["step_pct"] = s["count"] / impressions * 100
        elif i >= 3 and s["share_of_installs"] is not None:
            s["step_pct"] = s["share_of_installs"] * 100
        else:
            s["step_pct"] = None
        # Sqrt scaling keeps lower-funnel counts readable alongside 4-digit store impressions
        s["width"] = 0 if s["count"] <= 0 else max(4, round(100 * math.sqrt(s["count"] / peak)))
        s["drop"] = i == drop_at
    fix, drop_summary = "", ""
    if drop_at is not None:
        a, b = steps[drop_at - 1], steps[drop_at]
        drop_summary = f"{a['label']} to {b['label']} ({fmt(a['count'])} to {fmt(b['count'])})"
        fix = f"The biggest drop is from {a['label']} to {b['label']}. Propose one card that would fix that step."
    return {"steps": steps, "fix": fix, "drop_summary": drop_summary}


def snoozed(conn, key: str) -> bool:
    until = db.get_setting(conn, f"alert.snooze.{key}")
    return bool(until) and until > db.iso()


def alerts_for(conn, app: str, sb: dict, groups: list[dict]) -> list[dict]:
    out = [{"key": f"health:{h['key']}", "text": health_line(h), "ask": f"{health_line(h)} Make one card to fix it.", "details": []}
           for h in sb["health"] if not h["ok"] and h["key"] != "reconcile"]
    for h in sb["health"]:
        if h["key"] == "reconcile" and (h.get("status") == "review" or (h.get("status") == "missing" and any(n["key"] == "payers" and n["value"] for n in sb["numbers"]))):
            out.append({"key": "health:reconcile", "text": h["detail"], "ask": "Reconcile RevenueCat payers, Supabase accounts and PostHog purchase events.", "details": []})
    # R66: the owner's own pause is not a fault. Campaign state is not collected yet, so he says it (setting ads.campaigns_paused=1) or snoozes the alert.
    zero = [g["name"] for g in groups if not g.get("impressions")] if db.get_setting(conn, "ads.campaigns_paused") != "1" else []
    if len(zero) > 3:
        lead = f"All {len(zero)} Apple Ads groups" if len(zero) == len(groups) else f"{len(zero)} of {len(groups)} Apple Ads groups"
        text = f"{lead} had no impressions in the last 7 days."
        out.append({"key": "appleads:zero", "text": text, "ask": f"{text} Make one card to inspect why Apple Ads are not serving.", "details": zero})
    else:
        for name in zero:
            out.append({"key": f"appleads:{name}", "text": f"{name} had no impressions in the last 7 days.",
                        "ask": f"Ad group {name} has had no impressions for 7 days. Make one card about it.", "details": []})
    return [a for a in out if not snoozed(conn, a["key"])]


def media_roots() -> list[Path]:
    drive = (config.cfg().get("drive_root") or "").strip()
    roots = [(config.ROOT / "data").resolve()]
    if drive:
        roots.append((config.resolve_path(drive) / "store").resolve())
    return roots


def media_file(path: str | None) -> Path | None:
    """The file behind an asset path, only if it lies inside the allowed folders."""
    if not path or "://" in path:
        return None
    p = Path(path)
    p = (p if p.is_absolute() else media_roots()[1] / p).resolve()
    return p if p.is_file() and any(p.is_relative_to(r) for r in media_roots()) else None
