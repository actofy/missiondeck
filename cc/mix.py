"""A mix: one chapter of one book, one or more openings, one or more endings and a format. Every opening meets every ending, so the videos
differ by one part and a result reads per part. A mix card is the reels lane's own `reels.daily` card carrying a fixed plan (`Draft.plan`):
the same steps, checks, limits, preview rule and judging. `preview` changes nothing; `make` builds the card, runs the Constitution's review and
the critic exactly as `brain.promote` does for an idea, and takes a slot under the queue limits."""
import json
import math
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from cc import brain, config, constitution, db, jobs, missions, parts, reels, state
from cc.checks import Booked
from cc.missions import Room
from cc.templates import Draft, build_card

MAX_PICKS = 6          # openings, and endings, one mix may use
CARD_DAYS = 14         # a card runs at most this many days (cc.missions.Card)
WITHIN_DAYS = 14       # the window the interface asks the mix to finish in
LATE_DAYS = 400        # how far a schedule looks once the lane's own 15-day booking window has run out


def hook_formats(cfg: dict) -> list[str]:
    """The formats that draw the opening line and can draw the ending, and need no purchase: the only ones where parts show in the video.
    `list` is left out: it draws three model-written lines, which a mix does not fix, so videos of one mix would differ by more than one part."""
    return [f for f, v in reels.FORMAT_SHOWS.items() if v["hook"] and v.get("mix", True) and not cfg["formats"][f].get("needs_buy")]


def _day(iso: str | None) -> str:
    try:
        d = date.fromisoformat(iso)
        return f"{d.day} {d:%b}"
    except (TypeError, ValueError):
        return "none"


def card_block(conn, app: str) -> dict | None:
    """Why no new reels card can be made right now, in plain words: None when every health row of the scoreboard is ok (the rule `constitution.review` applies),
    else {"reason", "stale"}. `stale` names the number sources that are too old, the only ones a refresh can fix."""
    names = constitution.HEALTH_NAMES
    bad = [h for h in state.scoreboard(conn, app).get("health", []) if not h["ok"]]
    if not bad:
        return None
    src = [h for h in bad if h["key"].startswith("source:")]
    stale = [names.get(h["key"], h["key"]) for h in src]
    other = [h for h in bad if h not in src]
    said = []
    if stale:
        who = stale[0] if len(stale) == 1 else ", ".join(stale[:-1]) + " and " + stale[-1]
        newest = max((h["newest"] for h in src if h.get("newest")), default=None)
        said.append(f"The numbers from {who} are more than {getattr(state, 'FRESH_DAYS', 2)} days old (newest day: {_day(newest)}). The app makes no new cards on old numbers. Refresh the numbers, then try again.")
    if other:
        said.append(f"A health check is failing: {'; '.join(h.get('detail') or names.get(h['key'], h['key']) for h in other)}. The app makes no new cards until it passes.")
    return {"reason": " ".join(said), "stale": stale}


def max_videos(cfg: dict, channels: list[str]) -> int:
    hard = config.cfg()["limits"]
    return CARD_DAYS * min(len(set.intersection(*(set(cfg["channels"][c]["slots"]) for c in channels))), hard["posts_per_platform_per_day"])


def _pick(conn, app: str, ids: list[str], kind: str) -> list[dict]:
    if not 1 <= len(ids) <= MAX_PICKS or len(set(ids)) != len(ids):
        raise ValueError(f"choose 1 to {MAX_PICKS} different {kind}s")
    out = []
    for pid in ids:
        row = conn.execute("SELECT tags FROM asset WHERE id=? AND app=? AND kind='part'", (pid, app)).fetchone()
        tags = json.loads(row["tags"]) if row else {}
        if tags.get("part") != kind:
            raise ValueError(f"{pid} is not a stored {kind}")
        out.append({"id": pid, "text": tags["text"]})
    return out


def videos(conn, app: str, book: str, chapter: int, openings: list[str], endings: list[str], fmt: str, channels: list[str]) -> tuple[list[dict], dict]:
    """The planned videos, every opening with every ending in order, and the book's details. Raises ValueError, in plain words, for a bad choice."""
    cfg = reels.rcfg(app)
    if book not in [b["slug"] for b in cfg["books"]]:
        raise ValueError("that book is not in the reels pool")
    info = reels.book_info(cfg, book)
    if chapter not in info["chapters"]:
        raise ValueError(f"that book has no chapter {chapter} with a finished film")
    if fmt not in hook_formats(cfg):
        raise ValueError(f"a mix needs a format that draws the opening line: {', '.join(hook_formats(cfg))}")
    if bad := [c for c in channels if c not in cfg["channels"]]:
        raise ValueError(f"unknown channels: {', '.join(bad)}")
    story = parts.part_id("story", f"{book[:3]}:ch{chapter}")
    story = [story] if conn.execute("SELECT 1 FROM asset WHERE id=? AND kind='part'", (story,)).fetchone() else []
    plan = [{"chapter": chapter, "opening": o, "ending": e, "parts": [o["id"], *story, e["id"]]}
            for o in _pick(conn, app, openings, "opening") for e in _pick(conn, app, endings, "ending")]
    if len(plan) > max_videos(cfg, channels):
        raise ValueError(f"{len(plan)} videos is too many for one card: at most {max_videos(cfg, channels)} on {', '.join(channels)}")
    return plan, {"cfg": cfg, "info": info, "name": parts.book_names(cfg).get(book[:3], book), "title": info["chapters"][chapter]}


def schedule(conn, app: str, cfg: dict, n: int, per_day: int, channels: list[str], book: str | list[str], name: str) -> dict:
    """When each video would post, by the lane's own booking rules (`reels.pick_slot` against everything already booked), one card day per calendar day.
    The lane books at most 15 days ahead and pauses the card when it cannot: from there on the times assume you resume it, and say so."""
    now, hard = reels._now(), config.cfg()["limits"]
    booked, whens, pause = reels._booked(conn, app, cfg, now), [], None
    many = not isinstance(book, str)  # a plan whose videos each name their own book: one book per video, in order
    for i in range(n):
        book_i = book[i] if many else book
        today = now + timedelta(days=i // per_day)
        try:
            when = reels.pick_slot(booked, cfg, channels, book_i, hard, today)
        except jobs.PauseMission:
            pause = i if pause is None else pause
            try:
                when = reels.pick_slot(booked, cfg, channels, book_i, hard, today, horizon=LATE_DAYS)
            except jobs.PauseMission:
                raise ValueError(f"no free slot in the next {LATE_DAYS} days for {', '.join(channels)}")
        booked += [Booked(when, c, book_i.split("-")[0]) for c in channels]
        whens.append(when)
    span, lead = (whens[-1] - whens[0]).days, (whens[0] - now).days
    reason = (f"{n} videos from {len(set(book))} books, taken in turn so a book comes back only after the other books have had their turn "
              f"(a book may post once every {hard['same_book_gap_days']} days on a channel)." if many else
              "One video, so it takes the next free slot." if n == 1 else
              f"{name} may post once every {hard['same_book_gap_days']} days on a channel (at most {hard['posts_per_platform_per_day']} posts a day, "
              f"{hard['min_hours_between_posts']} hours apart), so {n} videos from one chapter are spread over {span} days.")
    if lead > 1:
        reason += f" The first slot is {lead} days away because other posts are already booked."
    if pause is not None:
        reason += f" The lane books at most 15 days ahead, so the card pauses after video {pause} and needs a Resume to book the rest."
    return {"now": now, "whens": whens, "last": whens[-1], "span_days": span, "reason": reason, "pauses_after": pause,
            "fits_in_14_days": sum(w <= now + timedelta(days=WITHIN_DAYS) for w in whens)}


def _build(conn, app: str, choices: dict, why: str | None = None, hook_type: str | None = None):
    """The mix's card. `why` and `hook_type` let a card made from one market pattern (`market.pattern_card`) say so and ask the writer for that hook type."""
    choices = {**choices, "channels": choices.get("channels") or reels.rcfg(app)["default_channels"]}
    plan, ctx = videos(conn, app, **choices)
    cfg, info, channels, n = ctx["cfg"], ctx["info"], choices["channels"], len(plan)
    per_day = math.ceil(n / CARD_DAYS)
    when = schedule(conn, app, cfg, n, per_day, channels, choices["book"], ctx["name"])
    decide = when["last"].astimezone(ZoneInfo(cfg["timezone"])).date() + timedelta(days=cfg["scoring"]["decide_after_days"])
    card = build_card(conn, app, Draft(
        template="reels.daily", title=f"{ctx['name']} chapter {choices['chapter']} mix", channels=channels, formats=[choices["fmt"]], books=[choices["book"]],
        per_day=per_day, days=math.ceil(n / per_day), theme=info["theme"], plan=plan, decide_on=decide.isoformat(), hook_type=hook_type,
        why=why or f"The same chapter made {n} ways, each video differing from the next by one part, so a result says which opening and which ending held viewers."))
    return choices, plan, ctx, when, card


def build_plan(conn, app: str, plan: list[dict], fmt: str, channels: list[str] | None, why: str, hook_type: str | None, title: str):
    """The card for a fixed plan whose every entry names its own `book` (one video a day, in order): scheduled and built like a mix card.
    Returns (card, when). Raises ValueError in plain words."""
    cfg = reels.rcfg(app)
    channels = channels or cfg["default_channels"]
    slugs = list(dict.fromkeys(v["book"] for v in plan))
    when = schedule(conn, app, cfg, len(plan), 1, channels, [v["book"] for v in plan], "")
    decide = when["last"].astimezone(ZoneInfo(cfg["timezone"])).date() + timedelta(days=cfg["scoring"]["decide_after_days"])
    card = build_card(conn, app, Draft(template="reels.daily", title=title, channels=channels, formats=[fmt], books=slugs, per_day=1, days=len(plan),
                                       theme=reels.book_info(cfg, slugs[0])["theme"], plan=plan, decide_on=decide.isoformat(), hook_type=hook_type, why=why))
    return card, when


def preview(conn, app: str, **choices) -> dict:
    """What a mix would be, and what making its card would cost. Writes nothing and calls no model (the cost is the critic's worst case, read from the prompt files)."""
    choices, plan, ctx, when, card = _build(conn, app, choices)
    cfg, board = ctx["cfg"], state.scoreboard(conn, app)
    o, e = len({v["opening"]["id"] for v in plan}), len({v["ending"]["id"] for v in plan})
    fit = when["fits_in_14_days"]
    best = max(((a, b) for a in range(1, o + 1) for b in range(1, e + 1) if a * b <= fit), key=lambda ab: (ab[0] * ab[1], ab[0]), default=None)
    cost = brain._ask("critic", brain.CRITIC, {"snapshot": brain.snapshot(conn, app), "cards": [card.model_dump()]}, brain.Verdicts, conn, app=app, dry_run=True, rules=True).cost_usd
    return {"app": app, "book": choices["book"], "book_name": ctx["name"], "chapter": choices["chapter"], "chapter_title": ctx["title"], "format": choices["fmt"],
            "channels": choices["channels"], "formats": hook_formats(cfg), "max_videos": max_videos(cfg, choices["channels"]), "openings": o, "endings": e,
            "videos": [{"n": i + 1, "opening": v["opening"], "ending": v["ending"], "parts": v["parts"], "when": db.iso(w)} for i, (v, w) in enumerate(zip(plan, when["whens"]))],
            "schedule": {"first": db.iso(when["whens"][0]), "last": db.iso(when["last"]), "span_days": when["span_days"], "reason": when["reason"],
                         "pauses_after": when["pauses_after"], "fits_in_14_days": fit, "within_14_days": fit == len(plan),
                         "suggestion": {"openings": best[0], "endings": best[1], "videos": best[0] * best[1]} if best and best[0] * best[1] < len(plan) else None},
            "card": {"title": card.result, "days": card.days, "per_day": card.publishes[0].count,
                     "review": constitution.review(conn, app, card, board, state.metric_ids(conn, app)), "no_free_slot": Room(conn, app).why_not(card)},
            "cost": {"worst_case_usd": round(cost, 4), "what": "the critic's call that scores the card; writing, stitching and checking the videos costs more later, after your Yes"}}


def make(conn, app: str, client=None, **choices) -> str:
    """Build the card, review it and have the critic score it, as `brain.promote` does for an idea. Returns the card's id (waiting for the owner).
    Raises ValueError, in plain words, when a choice is bad, no slot is free, the review turned it down or the critic scored it under the pass mark;
    a card that was reviewed and turned down is stored as `rejected`, with the reasons."""
    return settle(conn, app, _build(conn, app, choices)[-1].from_source("Market", book=choices["book"], chapter=str(choices["chapter"])), client)


def settle(conn, app: str, card, client=None) -> str:
    """The queue's room, the Constitution's review and the critic for one built card the owner asked for; stores it waiting whatever the critic's score
    (the score and reasons are kept on it with `asked_by_owner`), or rejected with the reasons when the review turns it down, and returns its id.
    Raises ValueError in plain words. `cc.editing.gap_card` and `market.pattern_card` use it too."""
    if why := Room(conn, app).why_not(card):
        raise ValueError(f"No free slot, so no card was made: {why}. Answer one of those first.")
    if reasons := constitution.review(conn, app, card, state.scoreboard(conn, app), state.metric_ids(conn, app)):
        missions.propose(conn, app=app, card=card, critic={"by": "code", "reasons": reasons}, status="rejected")
        raise ValueError("The review turned it down: " + "; ".join(reasons))
    asked = brain._ask("critic", brain.CRITIC, {"snapshot": brain.snapshot(conn, app), "cards": [card.model_dump()]}, brain.Verdicts, conn, app=app, client=client, rules=True)
    s = next((x for x in asked.parsed.scores if x.index == 0), None) or brain.Score(index=0, score=0, reasons=["the critic did not score this card"])
    critic = {"by": "model", "score": s.score, "reasons": s.reasons, "asked_by_owner": True}  # the owner asked for this card: the score sits on it, the owner decides
    return missions.propose(conn, app=app, card=card, critic=critic, trace_id=getattr(asked, "trace_id", None))
