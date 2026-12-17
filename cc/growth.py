"""Phase 3, "Growth that compounds" (REVIEW R73, R74, R80, R82, R89, R91, R92, R94). Free code only: nothing here calls a model, spends,
posts or writes to a store. Every card it proposes waits for the owner's yes.

  growth.planner_feedback   what the critic and the owner said lately, for the planner (R89)
  growth.lessons_to_rules   each verdict's lesson and each owner decline reason becomes a row in `rule` (R89)
  growth.tick               the weekly and daily proposals the 15-minute tick raises (R73, R74, R80, R91)
  growth.market_parked      market and judge stay parked until reels post daily and installs tie to a post (R94)
  growth.record_ratings     the daily rating count in metric_daily (R91)
"""
import json
from datetime import datetime, timedelta

from cc import config, db, missions, templates
from cc.missions import Card
from cc.templates import Draft, Template

FEEDBACK_N = 15
PLANNER = "planner"  # rule.applies_to of a rule made from a verdict or a decline; the reels rulebook (cc/editing.py) does not list these
MIN_POSTED_DAYS = 6  # of the last 7: "reels post daily"
NOTE = "growth.note."


# ---- R89: what was said about earlier cards goes back to the planner ----------------------------------------------------

def critic_feedback(conn, app: str, limit: int = FEEDBACK_N) -> list[dict]:
    """The last `limit` rejected cards: title, lane, who rejected it (the critic or the code review), the score and the reasons. Newest first."""
    out = []
    for r in conn.execute("SELECT title, lane, critic, created_at FROM mission WHERE app=? AND status='rejected' AND critic IS NOT NULL ORDER BY created_at DESC LIMIT ?", (app, limit)):
        c = json.loads(r["critic"])
        out.append({"title": r["title"], "lane": r["lane"], "by": c.get("by"), "score": c.get("score"),
                    "reasons": [str(x)[:240] for x in c.get("reasons") or []][:4], "at": r["created_at"][:10]})
    return out


def planner_rules(conn, app: str, limit: int = 20) -> list[str]:
    return [r["text"] for r in conn.execute("SELECT text FROM rule WHERE app=? AND applies_to=? AND active=1 ORDER BY n DESC LIMIT ?", (app, PLANNER, limit))]


def planner_feedback(conn, app: str) -> dict:
    """Added to the planner's snapshot: do not propose these again, and these are the rules the verdicts and declines made."""
    return {"rejected_recently": critic_feedback(conn, app), "learned_rules": planner_rules(conn, app)}


def _add_rule(conn, app: str, rid: str, text: str, source: dict) -> bool:
    text = " ".join(text.split())[:300]
    if len(text) < 3 or conn.execute("SELECT 1 FROM rule WHERE id=?", (rid,)).fetchone():
        return False
    n = (conn.execute("SELECT MAX(n) FROM rule WHERE app=?", (app,)).fetchone()[0] or 0) + 1
    now = db.iso()
    conn.execute("INSERT INTO rule(id,app,n,text,applies_to,check_kind,active,source,created_at,updated_at) VALUES(?,?,?,?,?,?,1,?,?,?)",
                 (rid, app, n, text, PLANNER, "lesson", json.dumps(source, sort_keys=True), now, now))
    return True


def lessons_to_rules(conn, app: str) -> int:
    """One rule per judged mission that has a lesson, and one per owner "no" that came with a reason. Idempotent: a mission is turned into a rule once."""
    made = 0
    for m in conn.execute("SELECT id, title, verdict, lesson FROM mission WHERE app=? AND verdict IS NOT NULL AND lesson IS NOT NULL AND lesson!='' AND json_extract(card,'$.imported') IS NULL", (app,)):
        made += _add_rule(conn, app, f"rule_les_{m['id']}", f"Lesson from \"{m['title']}\" ({m['verdict']}): {m['lesson']}", {"mission_id": m["id"], "from": "verdict"})
    for m in conn.execute("SELECT id, title, decline_reason FROM mission WHERE app=? AND status='declined' AND decline_reason IS NOT NULL AND decline_reason NOT IN ('', 'tweaked')", (app,)):
        made += _add_rule(conn, app, f"rule_no_{m['id']}", f"The owner declined \"{m['title']}\": {m['decline_reason']}", {"mission_id": m["id"], "from": "decline"})
    return made


# ---- R94: market and judge stay parked ------------------------------------------------------------------------------------

def market_parked(conn, app: str) -> str | None:
    """None when market and judge work may run; else the plain reason they stay parked. They wait until reels post on at least 6 of the last 7 days
    and some install is tied to one of our posts (a `post:` series on installs)."""
    since = (db.utcnow() - timedelta(days=7)).date().isoformat()
    days = conn.execute("SELECT COUNT(DISTINCT substr(posted_at,1,10)) FROM post WHERE app=? AND status='posted' AND posted_at>=?", (app, since)).fetchone()[0]
    if days < MIN_POSTED_DAYS:
        return f"reels posted on {days} of the last 7 days; market and judge work waits for {MIN_POSTED_DAYS}"
    since28 = (db.utcnow() - timedelta(days=28)).date().isoformat()
    tied = conn.execute("SELECT COALESCE(SUM(value),0) FROM metric_daily WHERE app=? AND metric='installs' AND dim LIKE 'post:%' AND day>=?", (app, since28)).fetchone()[0]
    if not tied:
        return "no install is tied to one of our posts yet, so there is nothing to judge a pattern against"
    return None


# ---- R91: the daily rating count ------------------------------------------------------------------------------------------

def record_ratings(conn, app: str, day: str | None = None) -> int:
    """Today's rating count per store country into metric_daily (source `stores`, metric `rating_count`, dim `ios:US` or `android`), from the rows the store
    read keeps. A day's value is rewritten by a later read the same day. Returns rows written."""
    from cc import stores
    day, n = day or db.iso()[:10], 0
    for r in stores.rows(conn, app):
        v = r["value"]
        if (r["store"], r["kind"]) == ("ios", "lookup") and isinstance(v.get("rating_count"), (int, float)):
            db.upsert_metric(conn, app, day, "stores", "rating_count", float(v["rating_count"]), f"ios:{v.get('country') or r['key']}")
            n += 1
            if isinstance(v.get("rating"), (int, float)):
                db.upsert_metric(conn, app, day, "stores", "rating_avg", float(v["rating"]), f"ios:{v.get('country') or r['key']}")
        elif (r["store"], r["kind"]) == ("android", "public") or (r["store"] == "android" and r["key"] in ("public", "play_public")):
            rc = str(v.get("rating_count") or "").replace(",", "")
            if rc.isdigit():
                db.upsert_metric(conn, app, day, "stores", "rating_count", float(rc), "android")
                n += 1
    return n


# ---- cards the tick proposes -----------------------------------------------------------------------------------------------

def _week(now: datetime) -> str:
    y, w, _ = now.isocalendar()
    return f"{y}-W{w:02d}"


def _note(conn, key: str, text: str) -> None:
    db.set_setting(conn, NOTE + key, text)


def _exists(conn, app: str, theme: str) -> bool:
    return conn.execute("SELECT 1 FROM mission WHERE app=? AND theme=?", (app, theme)).fetchone() is not None


def _put(conn, app: str, card: Card, key: str) -> str | None:
    """The code review, then the card in the Queue as `waiting`. A card that fails review is not stored; the plain reason goes to a settings note.
    The lane's slot count is checked, but a standing or season card is never made to wait for the planner's round cap."""
    from cc import constitution, state
    from cc.missions import Room
    reasons = constitution.review(conn, app, card, state.scoreboard(conn, app), state.metric_ids(conn, app))
    if not reasons and (why := Room(conn, app).why_not(card, round_cap=False)) and card.lane != "decision":
        reasons = [why]
    if reasons:
        _note(conn, key, "; ".join(reasons)[:300])
        return None
    _note(conn, key, "")
    return missions.propose(conn, app=app, card=card, critic={"by": "code", "reasons": []})


def _pre_registered(card: Card, window_days: int) -> str:
    unit = card.target_metric or "the measure"
    return (f"\n\nPre-registered before anything runs: judged on {unit} over {window_days} days, from a baseline of {card.baseline}; "
            f"it wins above {card.success_at} and is stopped below {card.kill_at} (at least {card.min_sample} to count). Decided on {card.decide_on}.")


def appstore_weekly(conn, app: str, now: datetime) -> str | None:
    """R74: one App Store card every Monday, measured over four weeks, waiting for the owner's yes. The first kind that can be built and passes review
    wins (store text for the next version, then keywords for the custom pages); a kind whose lock is held by an earlier card is skipped, so cards do not pile up."""
    from cc import aso_lane, stores
    if not stores.configured(app):
        return None
    theme = f"weekly:appstore:{_week(now)}"
    if _exists(conn, app, theme):
        return None
    kinds = [("ios.metadata", "App Store text this week: new name, subtitle and keywords, judged on impressions a day for 4 weeks"),
             ("ios.cpp_keywords", "App Store page keywords this week, judged on search rank for 4 weeks")]
    for kind, title in (kinds if now.isocalendar()[1] % 2 == 0 else kinds[::-1]):  # the two take turns, so the pages without keywords (R82) get theirs too
        try:
            card = templates.build_card(conn, app, Draft(template=kind, title=title, why="The weekly App Store card: search is where nearly every identified install comes from (REVIEW R74).",
                                                         theme=theme, params={"store": "ios"}).from_source("Weekly App Store", theme))
        except (ValueError, KeyError) as e:
            _note(conn, "appstore." + kind, str(e)[:300])
            continue
        card = card.model_copy(update={"theme": theme, "why": card.why + _pre_registered(card, aso_lane.MEASURE_DAYS[-1])})
        if mid := _put(conn, app, card, "appstore." + kind):
            return mid
    return None


def daily_cap(app: str, conn=None) -> int:
    """Reels a day per platform the posting rule allows now: books in the pool divided by the days a book must rest, at most the hard limit (the pool of four books
    with a four-day gap gives one)."""
    from cc import prefs, reels
    hard = prefs.limits(conn, app) if conn is not None else config.cfg()["limits"]
    pool = len(reels.rcfg(app)["books"])
    return max(1, min(hard["posts_per_platform_per_day"], pool // max(1, hard["same_book_gap_days"])))


def reels_weekly(conn, app: str, now: datetime) -> str | None:
    """R73: a standing reels card every Monday for the coming 7 days on the default channels, waiting for the owner's yes. One a day per platform while the pool is four books."""
    from cc import reels
    try:
        reels.rcfg(app)
    except (OSError, ValueError):
        return None
    theme = f"weekly:reels:{_week(now)}"
    if _exists(conn, app, theme):
        return None
    per_day = daily_cap(app, conn)
    try:
        card = templates.build_card(conn, app, Draft(template="reels.daily", title=f"Reels for the week: {per_day} a day on every platform for 7 days", theme=theme, per_day=per_day, days=7,
                                                     why=f"Standing weekly card (REVIEW R73): nothing posted since 11-19. {per_day} a day per platform is what the pool allows under the posting rule. One yes covers 7 days of writing, checking and booking inside the limits.")
                                    .from_source("Weekly reels", theme))
    except (ValueError, KeyError, OSError) as e:
        _note(conn, "reels.weekly", str(e)[:300])
        return None
    return _put(conn, app, card.model_copy(update={"theme": theme}), "reels.weekly")


def event_card(season: dict) -> Card:
    """An In-App Event for a season: the owner submits it in App Store Connect himself. A yes records the go-ahead and posts nothing."""
    name, start, end = season["name"], season["start"], season["end"]
    q = (f"Create an In-App Event for {name} ({start} to {end})? Draft: name \"{name}: read one book idea a day\", short description from the season note "
         f"({season.get('note') or 'a seasonal push'}), badge Special Event, starts {start}. A yes records the go-ahead and nothing else: you make and submit "
         f"the event in App Store Connect yourself, and Apple reviews it first.")
    return Card(result=f"In-App Event for {name}", lane="decision", theme=f"event:{name}:{start}", why=f"{name} starts {start}; an event needs Apple's review, so it is raised early.", steps=[], question=q,
                on_yes={"subject": f"season:{name}:{start}", "predicate": "event_go_ahead", "value": True}, template="store.event")


def _event_build(conn, app: str, d: Draft) -> Card:
    p = d.params or {}
    if not (p.get("name") and p.get("start") and p.get("end")):
        raise ValueError("an event card needs params name, start and end")
    return event_card({"name": p["name"], "start": p["start"], "end": p["end"], "note": p.get("note")})


templates.register(Template("store.event", "Asks whether to make an In-App Event for a season. The owner makes and submits the event in App Store Connect himself.",
                            "Recording the go-ahead as a fact. Nothing is written to App Store Connect.", ("params",), _event_build))


def season_cards(conn, app: str, now: datetime) -> list[str]:
    """R80: from the tick, not the planner round. A season card and an In-App Event card 14 days before each season in the app's file (or while it is on).
    These decision cards skip the planner's question cap."""
    from cc import brain
    out = []
    for c in brain.season_cards(conn, app, now.date()):
        out.append(missions.propose(conn, app=app, card=c, critic={"by": "code", "reasons": []}))
    for s in brain.seasons_near(app, now.date(), within=14):
        card = event_card(s)
        if not _exists(conn, app, card.theme):
            out.append(missions.propose(conn, app=app, card=card, critic={"by": "code", "reasons": []}))
    return out


RATING_THEME = "rating_ask:v1"


def rating_ask(conn, app: str) -> str | None:
    """R91: one product question, once: ask for an App Store rating after chapter 1. A yes records the go-ahead; the build is its own card."""
    if _exists(conn, app, RATING_THEME):
        return None
    n = conn.execute("SELECT value FROM metric_daily WHERE app=? AND metric='rating_count' AND dim='ios:US' ORDER BY day DESC LIMIT 1", (app,)).fetchone()
    seen = f"The US App Store shows {int(n[0])} rating(s)." if n else "The App Store shows almost no ratings."
    card = Card(result="Ask for an App Store rating after chapter 1", lane="decision", theme=RATING_THEME,
                why=f"{seen} Competitors show 47K to 160K and nothing in the app asks (REVIEW R91). The daily rating count is now kept, so the effect can be read.",
                steps=[], question="Should the app ask for a rating once, after a person finishes chapter 1 (Apple's own prompt, at most once a year)? A yes records the go-ahead; the change is its own product card and release.",
                on_yes={"subject": "product:rating_ask", "predicate": "go_ahead", "value": True})
    return missions.propose(conn, app=app, card=card, critic={"by": "code", "reasons": []})


def tick(conn, now: datetime | None = None) -> dict:
    """Called by `cc tick` after the other work. Daily: the rating count, lessons into rules, season cards, the rating ask. Mondays: the App Store card and the reels card.
    Each piece is isolated so one failing never stops the next. Returns what was proposed, for the log."""
    from cc import cli
    now = now or db.utcnow()
    out: dict = {"cards": [], "rules": 0}
    for app in config.store_apps():
        steps = [("ratings", lambda: record_ratings(conn, app, now.date().isoformat())), ("rules", lambda: out.__setitem__("rules", out["rules"] + lessons_to_rules(conn, app))),
                 ("seasons", lambda: out["cards"].extend(season_cards(conn, app, now))), ("rating ask", lambda: out["cards"].append(rating_ask(conn, app)))]
        if now.weekday() == 0:
            steps += [("app store", lambda: out["cards"].append(appstore_weekly(conn, app, now))), ("reels", lambda: out["cards"].append(reels_weekly(conn, app, now)))]
        for name, fn in steps:
            cli._guard(f"growth {app} {name}", fn)
    out["cards"] = [c for c in out["cards"] if c]
    return out


# ---- R92: the lifecycle lane, one template ----------------------------------------------------------------------------------

def day2_read(conn, app: str, days: int = 28) -> dict:
    """The day-2 cohort read the lifecycle card is judged on: people who installed on a day, and the share with any event on the next two days (trailing `days`)."""
    since = (db.utcnow() - timedelta(days=days)).date().isoformat()
    got = {r["metric"]: r["n"] for r in conn.execute("SELECT metric, SUM(value) AS n FROM metric_daily WHERE app=? AND source='posthog' AND metric IN ('day2_cohort','day2_returned') AND day>=? GROUP BY metric", (app, since))}
    cohort, back = int(got.get("day2_cohort") or 0), int(got.get("day2_returned") or 0)
    return {"cohort": cohort, "returned": back, "rate": round(back / cohort, 4) if cohort else None, "days": days}


def _lifecycle(conn, app: str, d: Draft) -> Card:
    from cc import product
    read = day2_read(conn, app)
    seen = (f"Day-2 return is {read['rate'] * 100:.1f}% ({read['returned']} of {read['cohort']} installs came back within two days, trailing {read['days']} days)."
            if read["rate"] is not None else "No day-2 cohort has been read yet, so the baseline is the scoreboard's.")
    card = product.build_engineering_card(
        conn, app, kind="experiment", repo_id=d.theme if d.theme in ("app", "web") else "app", title=d.title, why=f"{d.why}\n\n{seen} Judged on the day-2 cohort first, then day 7." if d.why else seen,
        root_cause="Nothing brings a new person back in the first two days.",
        files=["lib/"], plan=["Choose one comeback nudge for day 1 (a reminder or an in-app prompt to resume chapter 1), behind a PostHog flag.",
                              "Track the day-2 and day-7 return of the people who get it against those who do not.", "Add tests, open a Draft PR for the owner."],
        verify_metric="day2_return", cites=["day2_return"])
    if read["rate"] is not None:  # the cohort read is the measurement: the line to beat is a quarter above today's day-2 return, the stop line a tenth below
        card = card.model_copy(update={"target_metric": "day2_return", "baseline": read["rate"], "min_sample": 100, "success_at": round(read["rate"] * 1.25, 4), "kill_at": round(read["rate"] * 0.9, 4)})
    return card


templates.register(Template("lifecycle.day2", "A comeback nudge for new installs, judged on the day-2 and day-7 return of the cohort (the scoreboard's day2_return).",
                            "Writing the change as a Draft PR behind a flag; the owner merges and releases. The verdict is read from the day-2 cohort after the release.", ("theme",), _lifecycle))
