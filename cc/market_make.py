"""Market → Queue: one way for every place on the Market screen. Each makes the same card, one new reel with the Images + voice template
(cc/recipes.py `reels.still`) and no book: the source reels are decoded, a script of its own subject is written in their shape, a new picture
is drawn for every scene and the narration is said. Each scene is rendered, then the reel is joined (it opens on its own first scene, which is
also its cover) and checked, booked on the chosen channels at the first free slot from the chosen day, and measured.

The places differ only in what the card is built from:
  gap      a cell of the gap grid: a hook type in one of our formats where the market's outliers win and we have posted none. The cell's
           strongest pattern is the source.
  pattern  one pattern from the pattern library.
  reel     one market reel and its stored decode. The new reel takes its shape, never its words, pictures or voice: the script is our own,
           and the checks hold a reel that repeats a source (checks.not_reupload).

`preview` says what the card would do (its source, subject, channels, the first free slot, what it buys) and costs nothing. `make` builds the
card and puts it in the Queue, where it waits for the owner's yes like every card. Nothing is paid for or posted before that yes."""
import json
import statistics
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from cc import config, db, editing, market, mix, recipes, reels  # recipes registers the reels.still template
from cc.templates import Draft, build_card

KINDS = ("gap", "pattern", "reel")
TEMPLATE = "reels.still"
FORMAT_WORDS = {"text_hook": "text hook", "glimpse": "glimpse", "list": "list", "promo": "promo", "clip": "clip", "motion": "motion", "short": "short",
                "other": "other"}


def _best_pattern(conn, app: str, ids: list[str]) -> dict | None:
    """The strongest pattern among `ids`: one the owner approved first, then new, then held (the owner's tick outranks a count: a model's
    catch-all group can hold the most accounts), then most accounts using it, then the highest median outlier. A rejected one is never used."""
    rank = {"approved": 2, "new": 1, "held": 0}
    best, key = None, None
    for p in conn.execute(f"SELECT id, template, hook_type, format, status FROM market_pattern WHERE app=? AND id IN ({','.join('?' * len(ids))})",
                          (app, *ids)):
        if p["status"] == "rejected":
            continue
        rows = conn.execute("SELECT account_id, outlier FROM market_item WHERE app=? AND pattern_id=? AND kept=1", (app, p["id"])).fetchall()
        k = (rank.get(p["status"], 1), len({r["account_id"] for r in rows if r["account_id"]}),
             statistics.median([r["outlier"] for r in rows if r["outlier"] is not None] or [0]))
        if key is None or k > key:
            best, key = dict(p), k
    return best


def source(conn, app: str, kind: str, ref: str) -> dict:
    """What the card is built from: {kind, reference, hook, format, label, why}. Raises ValueError in plain words."""
    rc = reels.rcfg(app)
    if kind == "gap":
        hook, _, fmt = ref.partition(":")
        if hook not in market.HOOK_TYPES:
            raise ValueError(f"{hook!r} is not a hook type: use {', '.join(market.HOOK_TYPES)}.")
        cell = editing.market_cells(conn, app).get((hook, fmt))
        if not cell or not cell["pattern_ids"]:
            raise ValueError("The market has no stored pattern for that cell, so there is nothing to make a reel from.")
        p = _best_pattern(conn, app, cell["pattern_ids"])
        if p is None:
            raise ValueError("Every pattern in that cell is rejected. Undo one first.")
        label = f"{hook.capitalize()} in {FORMAT_WORDS.get(fmt, fmt)}"
        why = (f"The market's outliers use a {hook} opening in a {FORMAT_WORDS.get(fmt, fmt)} reel in {cell['accounts']} accounts "
               f"(median {cell['median_outlier']}x their usual views), and we have posted none. The script follows the cell's strongest pattern, “{p['template']}”.")
        return {"kind": kind, "reference": p["id"], "hook": hook, "format": fmt, "label": label, "why": why, "pattern": p["template"]}
    if kind == "pattern":
        p = conn.execute("SELECT id, template, hook_type, format, status FROM market_pattern WHERE id=? AND app=?", (ref, app)).fetchone()
        if p is None:
            raise ValueError("There is no such pattern.")
        if p["status"] == "rejected":
            raise ValueError("You rejected this pattern. Undo that first.")
        fmt = market.card_format(rc, p) or "text_hook"
        why = f"A new reel on the pattern “{p['template']}” ({p['hook_type']} opening, seen as {p['format']} in the market)."
        return {"kind": kind, "reference": p["id"], "hook": p["hook_type"], "format": fmt, "label": p["template"], "why": why, "pattern": p["template"]}
    if kind == "reel":
        r = conn.execute("SELECT id, account, title, url, views, outlier, dna, pattern_id FROM market_item WHERE id=? AND app=?", (ref, app)).fetchone()
        if r is None or not r["dna"]:
            raise ValueError("That market reel is not decoded yet, so there is no shape to follow.")
        dna = json.loads(r["dna"])
        hook = dna.get("hook_type") if dna.get("hook_type") in market.HOOK_TYPES else None
        fmt = next(iter(editing.MARKET_FORMATS.get(dna.get("format") or "other", ("other",))))
        said = dna.get("opening") or r["title"] or "its opening"
        why = (f"A new reel in the shape of one market reel by {r['account'] or 'an account'} ({r['views'] or 0:,} views, {round(r['outlier'] or 0, 1):g}x its usual): "
               f"its {hook or 'opening'} hook, beats and ask, written for our book. Its words, pictures and voice are not reused.")
        return {"kind": kind, "reference": r["id"], "hook": hook, "format": fmt, "label": f"{r['account'] or 'A reel'}: {said[:80]}", "why": why, "pattern": None}
    raise ValueError(f"make a reel from one of: {', '.join(KINDS)}")


def card_title(src: dict) -> str:
    """"A new promise reel in the text hook format, with a subject, pictures and narration of its own"."""
    shape = f"in the {FORMAT_WORDS.get(src['format'], src['format'])} format" if src["kind"] != "reel" else f"in the shape of {src['label'].split(':')[0]}'s reel"
    return f"A new {src['hook'] + ' ' if src.get('hook') else ''}reel {shape}, with a subject, pictures and narration of its own"[:200]


def tomorrow() -> str:
    """Tomorrow in the owner's own time zone (config.yaml `timezone`): the default first day a Market reel may post."""
    return (datetime.now(ZoneInfo(config.cfg().get("timezone") or "UTC")).date() + timedelta(days=1)).isoformat()


def _subject(conn, app: str, src: dict) -> str:
    """What the new reel is about, for the writer: one idea from the workspace's own niche (the categories its books are filed under, reels
    settings `theme_by_category`), so the subject is on-brand by construction. The market gives the shape, never the subject: its titles are
    other people's niches."""
    niche = list((reels.rcfg(app).get("theme_by_category") or {}))
    return (f"One big idea of the kind our audience follows ({', '.join(niche)}), told in the source reels' shape" if niche
            else "One big idea our audience would save and share, told in the source reels' shape")[:300]


def _draft(conn, app: str, src: dict, channels: list[str] | None, post_from: str | None) -> tuple[Draft, dict]:
    rc = reels.rcfg(app)
    chosen = channels or rc["default_channels"]
    if bad := [c for c in chosen if c not in rc["channels"]]:
        raise ValueError(f"unknown channels: {', '.join(bad)}")
    day = post_from or tomorrow()
    try:
        first = date.fromisoformat(day)
    except (TypeError, ValueError):
        raise ValueError("The first day to post must be a date, YYYY-MM-DD.") from None
    if first < datetime.now(ZoneInfo(config.cfg().get("timezone") or "UTC")).date():
        raise ValueError("The first day to post is in the past.")
    if gap := reels.no_book_gap(rc, chosen):
        raise ValueError(gap)
    topic = _subject(conn, app, src)
    angle = (f"A {src['hook']} opening on the pattern “{src['pattern']}”, its blanks filled in our own words" if src.get("pattern")
             else f"A {src['hook'] or 'strong'} opening in the shape of the market reel, in our own words")[:280]
    d = Draft(template=TEMPLATE, title=angle, why=src["why"], books=[], channels=chosen, per_day=1, days=1, theme=None,
              hook_type=src["hook"], params={"post_from": day, "no_book": True, "topic": topic})
    return d, {"book": None, "topic": topic, "channels": chosen, "post_from": day}


def preview(conn, app: str, kind: str, ref: str, channels: list[str] | None = None, post_from: str | None = None) -> dict:
    """What `make` would put in the Queue, priced, with the first slot it would post in today. Costs nothing and stores nothing."""
    try:
        src = source(conn, app, kind, ref)
        d, plan = _draft(conn, app, src, channels, post_from)
        card = build_card(conn, app, d)
    except (ValueError, OSError, KeyError, StopIteration) as e:
        return {"ok": False, "reason": str(e)}
    when = reels.first_slot(conn, app, plan["channels"], "no_book", date.fromisoformat(plan["post_from"]))  # no book: no same-book gap
    pic = recipes.pictures(app) or {}
    rc = reels.rcfg(app)
    return {"ok": True, "source": src, **plan, "first_slot": db.iso(when) if when else None, "timezone": rc["timezone"], "all_channels": list(rc["channels"]),
            "template": "Images + voice", "pictures": {"provider": pic.get("provider") or "openai", "model": pic.get("model")},
            "makes": ["the source decoded from the Market's stored decode", "a new script on a subject of its own (no book), with a caption per channel",
                      "a new picture for every scene", "the narration, read aloud", "each scene rendered, the reel joined (its first scene is the cover) and checked",
                      "booked at the first free slot from that day, then measured"],
            "buys": [{k: b[k] for k in ("provider", "what", "unit_price", "max_usd")} for b in (x.model_dump() for x in card.buys)],
            "max_usd": round(sum(b.max_usd for b in card.buys), 2), "claude_max_usd": card.run.get("claude_max_usd") if isinstance(card.run, dict) else None}


def make(conn, app: str, kind: str, ref: str, channels: list[str] | None = None, post_from: str | None = None, client=None) -> dict:
    """The card in the Queue, waiting for the owner's yes: {ok, id, title, book, channels, post_from, first_slot} or {ok: False, reason}.
    Built, reviewed and scored as every Market card is (mix.settle: the queue's room, the Constitution's review, the critic)."""
    try:
        src = source(conn, app, kind, ref)
        d, plan = _draft(conn, app, src, channels, post_from)
        card = build_card(conn, app, d)
        mid = mix.settle(conn, app, card.from_source("Market", src["reference"], request=f"A new reel from {src['label']}", hook=src["hook"] or "",
                                                     format=src["format"], way=kind), client)
    except (ValueError, OSError, KeyError, StopIteration) as e:
        return {"ok": False, "reason": str(e)}
    title = card_title(src)
    conn.execute("UPDATE mission SET title=? WHERE id=?", (title, mid))
    when = reels.first_slot(conn, app, plan["channels"], "no_book", date.fromisoformat(plan["post_from"]))
    return {"ok": True, "id": mid, "title": title, **plan, "first_slot": db.iso(when) if when else None}
