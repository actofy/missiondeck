"""The reels track: one approved card runs write, render, check, book, measure and result for daily reels.
Models write text only (reels.write); renderers, checks, booking and scoring are code. Importing this module registers
the `reels.daily` template and the gated job handlers."""
import base64
import hashlib
import json
import re
import shutil
import statistics
import textwrap

import httpx
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from cc import checks, config, db, facebook, hydrate, jobs, llm, missions, posts, proc, states, templates, youtube
from cc.checks import Booked
from cc.measure import bootstrap_lines
from cc.missions import Card, Publish, Step
from cc.templates import Draft, Template

PROMPT = "projects/demo/command-center/reel-batch.md"
TAGS = ("hook_type", "pacing", "topic", "format")
CONTROL_EVERY = 5  # one reel in five, across a mission, is a plain control with no learned pattern
STAGES = (24, 72, 168)  # measure reads, hours after the last post
POSTER_S = 2.5
GLIMPSE_POSTER_S = 0.5   # promo_cut always opens on the poster still; this is as short as it goes and still be the first frame (the poster check reads frame 0)
LIST_POSTER_S = 2.0      # the list opener: 2.0 s of poster, then 0.5 s of a muted film cut, so the opening line holds 2.5 s
CUT_S = 0.625            # one fast cut: 15 frames at 24 fps
CUT_N = 4                # fast cuts after the poster beat; the opening is GLIMPSE_POSTER_S + CUT_N * CUT_S = 3.0 s
CUT_SPREAD = (0.30, 0.45, 0.60, 0.75)  # where in a film each fast cut is taken (a share of its length), never in its first seconds
MIN_CUT_AT = 8.0
EXCERPT_S = {"glimpse": (7.0, 5.0, 8.0), "list": (5.0, 4.0, 6.0)}  # whole-cue excerpt length: wanted, shortest, longest
NEW_FORMATS = ("glimpse", "list")
CHECK_NAMES = ["AI-disclosure line in every caption", "links only to demo domains, tagged watch link on YouTube", "caption and title lengths",
               "claims only from the facts list (claims scan)", "spoken words pass the claims scan", "four frames: text legible, right book, on brand",
               "music only from the allowlisted library", "opens on the book's 3:4 poster",
               "1080x1920 with audio, length in range", "posting limits: 3 a day, 3 h apart, same book 4 days", "no cut posted twice"]
# How `_cut_spec` opens a promo or text_hook: the poster art carries the book's own title in large type, and the opening line is one boxed overlay
# below the middle (size 80 at h*0.55). Said exactly, so the vision check does not read the title over the hook box as two stacked captions.
POSTER_HOOK = ("the book's poster (its own art, with the book's title in large type at the top) with the opening line drawn over it in one boxed caption "
               "below the middle for about 3 s; the title and that box together are the format's opening, not stacked captions")
FORMAT_SHOWS = {  # what each format draws, so the vision check expects only that (the hook is drawn only where `hook` is True)
    "clip": {"hook": False, "shows": "a 2.5 s poster, the whole chapter film from its clean master with one white caption line added at the bottom, then an end card. It draws no hook text and no on-screen lines."},
    "promo": {"hook": True, "lines": " with small on-screen lines at the top", "shows": POSTER_HOOK + ", then three short excerpts from the book's clean films{captions}{lines}."},
    "text_hook": {"hook": True, "lines": " with the on-screen lines at the top", "shows": POSTER_HOOK + ", then one excerpt from the book's clean film{captions}{lines}."},
    "glimpse": {"hook": True, "lines": " with the book's title near the top",
                "shows": "the poster for an instant, then four fast cuts (each about half a second) of the book's clean films with the opening line in large type for about 3 s, then one excerpt from a clean film{captions}{lines}.",
                "plain": "the poster with the opening line in large type for about 3 s, then one excerpt from the book's published film (which has its own burned-in captions)."},
    "list": {"hook": True, "mix": False, "lines": " with one large numbered line (1., 2., 3.) near the top of each",
             "shows": "the poster with the opening line in large type for about 2.5 s, then three short excerpts from the book's clean films{captions}{lines}."},
    "motion": {"hook": False, "shows": "an animated short with a voice-over; it has its own text."},
}
VISION_PROMPT = "projects/demo/command-center/reel-vision.md"


class Tags(BaseModel):
    hook_type: str
    pacing: str
    topic: str
    length_s: int


class Post(BaseModel):
    channel: str
    caption: str
    title: str  # empty where the channel has no title


class Reel(BaseModel):
    book: str
    chapter: int
    format: str
    theme: str
    hook_text: str
    on_screen_lines: list[str]
    posts: list[Post]
    tags: Tags


class ReelBatch(BaseModel):
    reels: list[Reel]


class Vision(BaseModel):
    ok: bool
    problems: list[str]


def captions(spec: dict) -> dict[str, str]:
    return {p["channel"]: p["caption"] for p in spec["posts"]}


def titles(spec: dict) -> dict[str, str]:
    return {p["channel"]: p["title"] for p in spec["posts"] if p["title"]}


def rcfg(app: str) -> dict:
    return _ready(config.app_yaml(app, "reels"))


def _now() -> datetime:
    return db.utcnow()


# ---- a book's files on the drive (read only) --------------------------------------------------------------------------

def _version(p: Path) -> int:
    m = re.search(r"-v(\d+)(?:-3x4)?\.png$", p.name)
    return int(m.group(1)) if m else 1


def book_info(cfg: dict, slug: str) -> dict:
    root = Path(cfg["stories"]) / slug
    p3 = max((root / "posters/3x4").glob("*.png"), key=_version)
    name = p3.name.removesuffix("-3x4.png") + ".png"
    p9 = root / "posters" / (name if (root / "posters" / name).exists() else name.replace("-poster-", "-poster-9x16-", 1))
    chapters = {int(re.search(r"ch(\d+)", f.name).group(1)): json.loads(f.read_text())["title"] for f in sorted((root / "film/03-post").glob("published-ch[0-9][0-9].json"))}
    cat = json.loads((root / "book.json").read_text()).get("category")
    return {"slug": slug, "root": root, "poster3": p3, "poster9": p9, "chapters": chapters, "theme": cfg["theme_by_category"].get(cat),
            "music": next(b["music"] for b in cfg["books"] if b["slug"] == slug)}


def chapter_files(info: dict, ch: int) -> dict:
    post = info["root"] / "film/03-post"
    film = post / json.loads((post / f"published-ch{ch:02d}.json").read_text())["film"]
    return {"film": film, "vtt": film.with_suffix(".vtt")}


def clean_files(info: dict, ch: int) -> dict:
    """The chapter's clean master (`<film>-clean.mp4`, no burned captions or cards; the app draws those from its overlay file) when it
    exists, else the published film. The clip render adds its own captions, so it must start from the clean master or two layers show."""
    f = chapter_files(info, ch)
    clean = f["film"].with_name(f["film"].stem + "-clean.mp4")
    if not clean.is_file():
        return f
    vtt = clean.with_suffix(".vtt")
    return {"film": clean, "vtt": vtt if vtt.is_file() else f["vtt"]}


def _cue_spans(vtt: Path) -> list[tuple[float, float, str]]:
    """(start seconds, end seconds, text) for each cue in a WebVTT file."""
    out = []
    for block in re.split(r"\n\n+", vtt.read_text(errors="replace")):
        m = re.search(r"(\d+):(\d+):([\d.]+) --> (\d+):(\d+):([\d.]+)", block)
        if not m:
            continue
        def sec(h, mi, s):
            return int(h) * 3600 + int(mi) * 60 + float(s)
        lines = [ln.strip() for ln in block.splitlines() if "-->" not in ln and ln.strip() and ln.strip() != "WEBVTT" and not ln.strip().isdigit()]
        out.append((sec(*m.group(1, 2, 3)), sec(*m.group(4, 5, 6)), " ".join(lines)))
    return out


def cap_at(vtt: Path, max_s: float) -> float | None:
    """The end of the last whole caption cue that still fits under max_s, or None."""
    ends = [e for _, e, _ in _cue_spans(vtt) if e <= max_s + 1e-3]
    return ends[-1] if ends else None


def _window(vtt: Path, start: float, length: float) -> tuple[float, float]:
    """Whole caption cues: from the first cue starting at or after `start`, to the first cue end at least `length` later."""
    cues = [(int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]), int(m[4]) * 3600 + int(m[5]) * 60 + float(m[6]))
            for m in re.finditer(r"(\d+):(\d+):([\d.]+) --> (\d+):(\d+):([\d.]+)", vtt.read_text())]
    a = next((s for s, _ in cues if s >= start), start)
    return round(a, 3), round(next((e for _, e in cues if e >= a + length), a + length), 3)


# ---- the card ---------------------------------------------------------------------------------------------------------

def _rows(conn, app: str, mission_id: str | None = None) -> list[dict]:
    """One row per reel post on the judged channel that has its numbers: tags, views, watch ratio, shares+saves per view."""
    q = "SELECT p.id pid, a.id aid, a.tags FROM post p JOIN asset a ON a.id=p.asset_id WHERE p.app=? AND p.channel=? AND a.kind='reel' AND a.mission_id IS NOT NULL"
    args = [app, rcfg(app)["judged_channel"]]
    if mission_id:
        q, args = q + " AND a.mission_id=?", [*args, mission_id]
    out = []
    for r in conn.execute(q, args):
        m = {x["metric"]: x["value"] for x in conn.execute("SELECT metric, value FROM metric_daily WHERE app=? AND dim=? ORDER BY day", (app, f"post:{r['pid']}"))}
        t = json.loads(r["tags"])
        length, views, wt = t.get("length_s"), m.get("views"), m.get("avg_watch_time_ms")
        if length and views and wt is not None:
            out.append({"asset": r["aid"], "tags": {**t["tags"], "format": t["spec"]["format"]}, "views": views, "hook": t["spec"]["hook_text"],
                        "watch": wt / 1000 / length, "engage": (m.get("shares", 0) + m.get("saves", m.get("saved", 0))) / views})
    return out


def _history_rows(conn, app: str) -> list[dict]:
    """Imported posts (no mission) on the judged channel with a hook type, views and a watch ratio. Only `hook_type` is scored from them:
    the app's other tags have no imported equivalent, and imported `format` words differ from the app's own formats."""
    return [{"asset": r["asset_id"], "tags": {"hook_type": r["hook_type"]}, "views": r["views"], "hook": r["hook"], "watch": r["watch_ratio"],
             "engage": ((r["shares"] or 0) + (r["saves"] or 0)) / r["views"]}
            for r in conn.execute("SELECT * FROM post_result WHERE app=? AND channel=? AND mission_id IS NULL AND hook_type IS NOT NULL "
                                  "AND views>0 AND watch_ratio IS NOT NULL", (app, rcfg(app)["judged_channel"]))]


MIN_HISTORY = 8  # posts a range needs before its percentiles mean anything
CHANNEL_NAMES = {"youtube": "YouTube", "tiktok": "TikTok"}


def format_range(app: str, formats: list[str]) -> tuple[int, int]:
    """The shortest and longest length in seconds the listed formats allow."""
    f = rcfg(app)["formats"]
    return min(f[x]["min_s"] for x in formats), max(f[x]["max_s"] for x in formats)


def set_target(conn, app: str, metric: str, max_s: int, value: float, source: str) -> None:
    """The outside standard for `metric` up to `max_s` seconds: one current fact per band; a new value closes the old row."""
    db.set_fact(conn, app, f"benchmark:{metric}", f"max_s:{max_s}", value, db.iso(), source)


def targets(conn, app: str, metric: str | None = None) -> list[dict]:
    """The current outside standards (all metrics, or one), shortest band first. Empty until the owner sets some."""
    now = db.iso()
    rows = conn.execute("SELECT subject, predicate, value, source, valid_from FROM fact WHERE app=? AND subject LIKE 'benchmark:%' AND valid_from<=? "
                        "AND (valid_to IS NULL OR valid_to>?)", (app, now, now)).fetchall()
    out = [{"metric": r["subject"].split(":", 1)[1], "max_s": int(r["predicate"].split(":", 1)[1]), "value": json.loads(r["value"]), "source": r["source"], "since": r["valid_from"]} for r in rows]
    return sorted((t for t in out if metric in (None, t["metric"])), key=lambda t: (t["metric"], t["max_s"]))


def watch_sample(conn, app: str, channel: str, lo: int, hi: int) -> tuple[list[tuple], bool]:
    """The account's own posts on `channel` with a watch ratio, as (length_s, watch_ratio, day): those of `lo` to `hi` seconds, or every
    length (second value True) when fewer than MIN_HISTORY fall in range."""
    rows = [(r["length_s"], r["watch_ratio"], (r["posted_at"] or r["scheduled_at"] or "")[:10]) for r in conn.execute(
        "SELECT length_s, watch_ratio, posted_at, scheduled_at FROM post_result WHERE app=? AND channel=? AND views>0 AND watch_ratio IS NOT NULL", (app, channel))]
    use = [r for r in rows if lo <= r[0] <= hi]
    return (use, False) if len(use) >= MIN_HISTORY else (rows, True)


def target_for(conn, app: str, lo: int, hi: int) -> dict | None:
    """The outside watch-ratio standard for videos of `lo` to `hi` seconds: the first band whose limit the middle length fits under."""
    return next((t for t in targets(conn, app, "watch_ratio") if (lo + hi) / 2 <= t["max_s"]), None)


def watch_lines(conn, app: str, channel: str, lo: int, hi: int, default: float, d=None, n: int | None = None) -> dict:
    """The pass and stop lines for a watch measure, from the account's own posts on `channel` (imported or app-made, from `post_result`) of
    `lo` to `hi` seconds, widened to every length when fewer than MIN_HISTORY fall in range, else the lane's `default` baseline.
    baseline = median, success_at = top quarter, kill_at = median x kill_x. `target` is the outside standard for that length: shown, never
    a line. `basis` says in words where the numbers came from. A number set by hand on the draft `d` replaces its line and is named in `basis`."""
    sc = rcfg(app)["scoring"]
    use, widened = watch_sample(conn, app, channel, lo, hi)
    name, span = CHANNEL_NAMES.get(channel, channel.capitalize()), "of any length" if widened else f"of {lo}–{hi} s"
    if len(use) >= MIN_HISTORY:
        w, days = sorted(r[1] for r in use), sorted(r[2] for r in use if r[2])
        med, top = statistics.median(w), statistics.quantiles(w, n=4, method="inclusive")[2]
        lines = {"baseline": round(med, 3), "success_at": round(top, 3), "kill_at": round(med * sc["kill_x"], 3)}
        if n:  # R85: lines from a bootstrap of the median of n reels, not the top quarter of single posts
            lines = bootstrap_lines(w, n)
        tail = f"pass line {lines['success_at']:g}, a bootstrap of the median of {n} reels" if n else f"top quarter {round(top, 3):g}"
        basis = f"own results: {len(use)} {name} posts {span}" + (", " + " to ".join(dict.fromkeys([days[0], days[-1]])) if days else "") + f", median {round(med, 3):g}, {tail}"
    else:
        lines = {"baseline": default, "success_at": round(default * sc["success_x"], 3), "kill_at": round(default * sc["kill_x"], 3)}
        basis = f"no history yet: {len(use)} {name} posts with a watch ratio, {MIN_HISTORY} needed; the default baseline {default:g} applies"
    by_hand = [k for k in lines if d is not None and getattr(d, k) is not None]
    return {**lines, **{k: getattr(d, k) for k in by_hand}, "target": (target_for(conn, app, lo, hi) or {}).get("value"), "basis": basis + (f"; {', '.join(by_hand)} set by hand" if by_hand else "")}


VIEWS_METRIC = "reels.views_per_post"


def judge_on(app: str) -> list[str]:
    """R86 (owner Decision 15): the channels where the audience is. When set, a reel card is judged on views per post there, with shares and
    saves per view beside it, not on the Instagram watch ratio. Empty means the old watch-ratio judging."""
    return list(rcfg(app).get("judge_on") or [])


def views_history(conn, app: str, channels: list[str]) -> list[float]:
    """Views of every post on those channels that has any (imported or app-made)."""
    ph = ",".join("?" * len(channels))
    return [r["views"] for r in conn.execute(f"SELECT views FROM post_result WHERE app=? AND channel IN ({ph}) AND views>0", (app, *channels))]


def views_rows(conn, app: str, mission_id: str | None = None) -> list[dict]:
    """One row per reel post on a judge_on channel that has views: tags, views, shares+saves per view. No watch time needed."""
    chans = judge_on(app)
    q = f"SELECT p.id pid, a.id aid, a.tags FROM post p JOIN asset a ON a.id=p.asset_id WHERE p.app=? AND p.channel IN ({','.join('?' * len(chans))}) AND a.kind='reel' AND a.mission_id IS NOT NULL"
    args: list = [app, *chans]
    if mission_id:
        q, args = q + " AND a.mission_id=?", [*args, mission_id]
    out = []
    for r in conn.execute(q, args):
        m = {x["metric"]: x["value"] for x in conn.execute("SELECT metric, value FROM metric_daily WHERE app=? AND dim=? ORDER BY day", (app, f"post:{r['pid']}"))}
        t = json.loads(r["tags"])
        if m.get("views"):
            out.append({"asset": r["aid"], "tags": {**t["tags"], "format": t["spec"]["format"]}, "views": m["views"], "hook": t["spec"]["hook_text"],
                        "watch": None, "engage": (m.get("shares", 0) + m.get("saves", m.get("saved", 0))) / m["views"]})
    return out


def views_lines(conn, app: str, planned: int, d=None) -> dict:
    """Pass and stop lines for the median views of `planned` posts, from a bootstrap of the account's own posts on the judge_on channels
    (the default baseline until MIN_HISTORY posts exist). The pass line plans for a 2x effect when there is no history."""
    sc, hist = rcfg(app)["scoring"], views_history(conn, app, judge_on(app))
    if len(hist) >= MIN_HISTORY:
        lines = bootstrap_lines(hist, max(1, planned))
        basis = f"own results: {len(hist)} posts on {', '.join(judge_on(app))}, median {lines['baseline']:g} views; lines from a bootstrap of the median of {planned} posts"
    else:
        base = float(sc.get("default_views", 150))
        lines = {"baseline": base, "success_at": round(base * sc.get("views_success_x", 2.0), 1), "kill_at": round(base * sc["kill_x"], 1)}
        basis = f"no history yet: {len(hist)} posts with views on {', '.join(judge_on(app))}, {MIN_HISTORY} needed; the default {base:g} views applies and the pass line plans for a 2x effect"
    by_hand = [k for k in lines if d is not None and getattr(d, k, None) is not None]
    return {**lines, **{k: getattr(d, k) for k in by_hand}, "basis": basis + (f"; {', '.join(by_hand)} set by hand" if by_hand else "")}


def mission_result(conn, mission_id: str) -> tuple[float | None, int]:
    """Median watch time over reel length of the learned reels on the judged channel (controls are reported apart, see `lift`),
    and total views; None under the views floor."""
    m = conn.execute("SELECT app, card FROM mission WHERE id=?", (mission_id,)).fetchone()
    app = m["app"]
    if json.loads(m["card"] or "{}").get("target_metric") == VIEWS_METRIC:  # R86: median views per learned post on the audience's channels; the sample is posts
        posts = [r["views"] for r in views_rows(conn, app, mission_id) if not r["tags"].get("control")]
        return (statistics.median(posts) if posts else None), len(posts)
    rows = _rows(conn, app, mission_id)
    views = int(sum(r["views"] for r in rows))
    learned = [r["watch"] for r in rows if not r["tags"].get("control")]
    return (statistics.median(learned) if learned and views >= rcfg(app)["scoring"]["min_views"] else None), views


def lift(rows: list[dict]) -> dict:
    """Learned reels against the plain control reels: median watch ratio of each, and learned over control (None without both)."""
    learned, control = ([r["watch"] for r in rows if bool(r["tags"].get("control")) is c] for c in (False, True))
    med_l, med_c = (statistics.median(x) if x else None for x in (learned, control))
    return {"learned": {"watch_ratio": med_l, "reels": len(learned)}, "control": {"watch_ratio": med_c, "reels": len(control)},
            "lift": round(med_l / med_c, 3) if med_l is not None and med_c else None}


def score_tags(conn, app: str, min_posts: int | None = None, min_views: int | None = None) -> dict:
    """Shrunk mean watch ratio and shares+saves per view, per value of each tag, for tags with enough posts and views.
    Counts the app's own reels and the imported posts on the judged channel (hook type only)."""
    sc, rows = rcfg(app)["scoring"], [*_rows(conn, app), *_history_rows(conn, app)]
    min_posts, min_views = min_posts or sc["tag_min_posts"], min_views or sc["tag_min_views"]
    if not rows:
        return {}
    k, gw, ge = sc["shrink"], statistics.mean(r["watch"] for r in rows), statistics.mean(r["engage"] for r in rows)
    out = {}
    for name in TAGS:
        groups: dict[str, list[dict]] = defaultdict(list)
        for r in rows:
            if r["tags"].get(name) is not None:
                groups[str(r["tags"][name])].append(r)
        scores = {v: {"posts": len(g), "views": sum(r["views"] for r in g), "lift": round((sum(r["watch"] for r in g) + k * gw) / (len(g) + k) / gw, 3),
                      "watch": round((sum(r["watch"] for r in g) + k * gw) / (len(g) + k), 4),
                      "engage": round((sum(r["engage"] for r in g) + k * ge) / (len(g) + k), 4)}
                  for v, g in groups.items() if len(g) >= min_posts and sum(r["views"] for r in g) >= min_views}
        if scores:
            out[name] = scores
            db.set_fact(conn, app, f"tag:{name}", "score", scores, db.iso(), "reels")
    return out


def winners(conn, app: str) -> list[str]:
    """Reels above both the absolute floor and the 90th percentile of the account's own reels."""
    from cc import prefs
    rows = _rows(conn, app)
    if not rows:
        return []
    p90 = sorted(r["watch"] for r in rows)[int(0.9 * (len(rows) - 1))]
    bar = max(prefs.overlay_reels(conn, app, rcfg(app))["scoring"]["winner_floor"], p90)
    return [r["asset"] for r in rows if r["watch"] > bar]


def next_mix(conn, app: str, n: int = 10) -> dict:
    """70% of the day's reels lean on tag values that beat the account's mean, 30% try something new."""
    win = {}
    for name in TAGS:
        scores = db.fact_at(conn, app, f"tag:{name}", "score") or {}
        if top := [v for v, s in sorted(scores.items(), key=lambda x: -x[1]["lift"])[:3] if s["lift"] > 1]:
            win[name] = top
    k = round(0.7 * n) if win else 0
    return {"winning_tags": win, "from_winning": k, "new": n - k}


def _daily_card(conn, app: str, d: Draft) -> Card:
    from cc import prefs
    cfg, hard = prefs.overlay_reels(conn, app, rcfg(app)), prefs.limits(conn, app)
    channels, formats = d.channels or cfg["default_channels"], d.formats or cfg["default_formats"]
    books = d.books or [b["slug"] for b in cfg["books"]]
    if bad := [c for c in channels if c not in cfg["channels"]]:
        raise ValueError(f"unknown channels: {', '.join(bad)}")
    if bad := [b for b in books if b not in {x["slug"] for x in cfg["books"]}]:
        raise ValueError(f"books not eligible (need a finished film and a 3:4 poster): {', '.join(bad)}")
    for f in formats:
        if f not in cfg["formats"]:
            raise ValueError(f"unknown format {f!r}")
        if (need := cfg["formats"][f].get("needs_buy")) and not any(b.provider.lower() == need for b in d.buys):
            raise ValueError(f"format {f!r} needs a quoted {need} buy on the card")
    slots = set.intersection(*(set(cfg["channels"][c]["slots"]) for c in channels))
    cap = min(len(slots), hard["posts_per_platform_per_day"])
    if not 1 <= d.per_day <= cap:
        raise ValueError(f"per_day must be 1 to {cap}: {', '.join(channels)} share {len(slots)} daily slot(s) and the limit is {hard['posts_per_platform_per_day']}")
    named = all(v.get("book") in books for v in d.plan)  # a plan entry may name its own book; one without uses the card's only book
    if d.plan and ((len(books) != 1 and not named) or len(formats) != 1 or len(d.plan) > d.per_day * d.days):
        raise ValueError("a fixed plan names one format and, unless every video names its own book, one book, and its videos must fit in per_day x days")
    j = judging(conn, app, cfg, channels, format_range(app, formats), d, d.per_day * d.days)
    metric, min_sample, lines, judged = j["metric"], j["min_sample"], j["lines"], j["judged"]
    return Card(
        result=((f"{len(d.plan)} video(s) from {len(books)} books, {d.per_day} a day, on {', '.join(channels)}, measured on {judged}" if len(books) > 1
                 else f"{len(d.plan)} mixed video(s) from one chapter on {', '.join(channels)}, measured on {judged}") if d.plan
                else f"{d.per_day} reel(s) a day for {d.days} day(s) on {', '.join(channels)}, measured on {judged}"), lane="reels", theme=d.theme,
        why=d.why, cites=d.cites, buys=d.buys, days=d.days, checks=CHECK_NAMES, lock_keys=[f"reels:{judged}"],
        steps=[*([Step(type="sources.fetch", input={"buys": [b.model_dump() for b in d.buys]})] if d.buys else []),
               Step(type="reels.write", input={"books": books, "formats": formats, "theme": d.theme, "channels": channels, "per_day": d.per_day, "days": d.days, **({"plan": d.plan} if d.plan else {}), **({"hook_type": d.hook_type} if d.hook_type else {})}),
               Step(type="reels.render"), Step(type="reels.check"),
               Step(type="reels.book", input={"channels": channels, "count": d.per_day, **({"post_from": d.params["post_from"]} if post_from(d.params) else {})},
                    publishes=True),
               Step(type="reels.measure", input={"when": "end", "after_hours": STAGES[0], "stage": 0}),
               Step(type="reels.result", input={"when": "end", "after_hours": STAGES[-1] + 1})],
        publishes=[Publish(channel=c, count=d.per_day) for c in channels], target_metric=metric, min_sample=min_sample,
        decide_on=j["decide_on"], **lines)


def judging(conn, app: str, cfg: dict, channels: list[str], span: tuple[int, int], d: Draft, posts: int) -> dict:
    """How a reels card is judged (every reels template the same way): views per post where the audience is (R86), else the watch ratio on the
    judged channel for reels `span` seconds long. `posts` is how many reels the card makes. Returns metric, min_sample, lines, judged, decide_on."""
    sc = cfg["scoring"]
    on = [c for c in judge_on(app) if c in channels]
    if on:
        metric, min_sample = VIEWS_METRIC, d.min_sample or sc.get("min_posts", 3)
        lines = views_lines(conn, app, posts * len(on), d)
        taken = {r["lock_key"] for r in conn.execute("SELECT lock_key FROM mission_lock WHERE until > ?", (db.iso(),))}
        judged = next((c for c in on if f"reels:{c}" not in taken), on[0])  # another card is measuring the first: judge on the next where the audience is
    else:
        metric, min_sample = "reels.watch_ratio", d.min_sample or sc["min_views"]
        lines = watch_lines(conn, app, cfg["judged_channel"], *span, sc["default_baseline"], d, n=posts)
        judged = cfg["judged_channel"] if cfg["judged_channel"] in channels else channels[0]
    last = date.fromisoformat(db.iso()[:10]) + timedelta(days=d.days - 1 + sc["decide_after_days"])
    return {"metric": metric, "min_sample": min_sample, "lines": lines, "judged": judged, "decide_on": d.decide_on or last.isoformat()}


templates.register(Template(
    "reels.daily", "Reels each day from finished book films: written by a model, rendered, checked and booked by code, measured on the judged channel.",
    "Writing, rendering and checking reels, booking them on the listed channels inside the posting limits, reading their numbers for 7 days, and the result card. Nothing else.",
    ("theme", "books", "formats", "channels", "per_day", "days", "buys", "target_metric", "baseline", "min_sample", "success_at", "kill_at", "decide_on"), _daily_card))


# ---- shared job helpers -----------------------------------------------------------------------------------------------

def _day(ctx) -> int:
    key = ctx.job["idem_key"] or ""
    return int(key.split(":")[1]) if key.count(":") >= 3 else 1


def _assets(ctx, *statuses: str) -> list:
    mid = ctx.job["mission_id"]
    return ctx.conn.execute(f"SELECT * FROM asset WHERE mission_id=? AND id LIKE ? AND status IN ({','.join('?' * len(statuses))}) ORDER BY id",
                            (mid, f"{mid}-d{_day(ctx)}-%", *statuses)).fetchall()


def _update(conn, asset_id: str, status: str | None = None, **tags) -> None:
    row = conn.execute("SELECT tags, status FROM asset WHERE id=?", (asset_id,)).fetchone()
    conn.execute("UPDATE asset SET status=?, tags=? WHERE id=?", (status or row["status"], json.dumps({**json.loads(row["tags"]), **tags}), asset_id))


def _run(cmd: list[str], cwd: Path | None = None, timeout: int = 1200) -> str:
    """Run one command and return its output. Nothing runs without a timeout (20 minutes by default, the render ceiling); a hung child is killed."""
    return proc.run(cmd, cwd, timeout=timeout).stdout


# ---- reels.write -------------------------------------------------------------------------------------------------------

MUST_LINK = ("youtube",)  # the booking tool refuses a YouTube caption without its tagged link (checks.YT_LINK)
BIO = re.compile(r"(?:(?<=[.!?])\s+|^)(?:the\s+)?link(?:\s+is)?\s+in\s+(?:the\s+|our\s+|my\s+)?bio\b[^.!?\n]*[.!?]?"
                 r"|\s*[,;:–—-]\s*(?:the\s+)?link(?:\s+is)?\s+in\s+(?:the\s+|our\s+|my\s+)?bio\b", re.I)
PLACE = re.compile(r"{(\w+)}")
DEMO_URL = re.compile(r"https?://(?:www\.)?demo\.ai\S*")


def link_code(asset_id: str, channel: str) -> str:
    """Six lowercase base-32 characters from the SHA-256 of the asset id and the channel. A retry hashes the same pair, so it gets the same code."""
    digest = hashlib.sha256(f"{asset_id}\n{channel}".encode()).digest()
    return base64.b32encode(digest).decode("ascii").lower().rstrip("=")[:6]


def posting_id(key: str | None) -> str | None:
    """The asset id a unit call was keyed with. A card run uses `{asset}:{step}`. A try uses `try:{id}` whole, so the rehearsal code stays stable."""
    if not key:
        return None
    if key.startswith("try:"):
        return key
    asset, sep, _step = key.rpartition(":")
    return asset if sep and asset else key


def _link_template(cfg: dict, channel: str, slug: str | None) -> str | None:
    return ((cfg.get("links") or {}).get(channel) or {}).get("book" if slug else "app")


def link_for(cfg: dict, channel: str, slug: str | None = None, asset_id: str | None = None) -> str | None:
    """The tagged link code adds to a channel's caption, from the reels settings' `links`: per channel, `book` for a reel from a book ({slug}
    is the book's short slug) and `app` for a reel with no book. `{code}` is filled from the asset id. Without an asset id the template is
    returned as stored, so a missing link is still detectable, and an unfilled `{code}` is never written into a caption.
    A channel not listed carries no link: Instagram and TikTok captions can't hold a clickable one, so theirs point to the bio."""
    one = _link_template(cfg, channel, slug)
    if not one:
        return None
    values = {}
    if slug:
        values["slug"] = slug
    if asset_id:
        values["code"] = link_code(asset_id, channel)
    if not set(PLACE.findall(one)) <= set(values):
        return one if asset_id is None else None
    return one.format(**values)


def scheduled_code(cfg: dict, asset_id: str, channel: str) -> str | None:
    """The code stored on a post for a channel that has a link. Other channels store nothing."""
    if not (cfg.get("links") or {}).get(channel):
        return None
    return link_code(asset_id, channel)


def no_book_gap(cfg: dict, channels: list[str]) -> str | None:
    """Why a reel with no book can't be made for these channels: one of them must carry a link (or lists one in `links`) and has no `app` link."""
    if miss := [c for c in channels if (c in MUST_LINK or c in (cfg.get("links") or {})) and not link_for(cfg, c)]:
        return f"A reel with no book links to the app: set `links.{miss[0]}.app` in the workspace's reels settings first."
    return None


def _strip_tracked(cfg: dict, text: str) -> str:
    """Drop an earlier Demo link, and the line that introduced it, so dressing again keeps one token."""
    prefixes = {p.strip() for p in (cfg.get("link_lines") or {}).values() if isinstance(p, str) and p.strip()}
    kept = []
    for line in text.splitlines():
        stripped = line.strip()
        if DEMO_URL.search(line):
            continue
        if stripped in prefixes:
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def dress_caption(cfg: dict, channel: str, caption: str, slug: str | None = None, asset_id: str | None = None) -> str:
    """Code adds what a caption must carry, so a forgetful model cannot fail the check: the AI line, and on a channel with a link (`links`)
    the tagged link, in place of any "link in bio" the writer put there. `slug` is the book's short slug, None for a reel with no book.
    The per-post code is filled only when `asset_id` is known. An unfilled `{code}` is left out rather than published."""
    text = (caption or "").strip()
    link = link_for(cfg, channel, slug, asset_id)
    filled = bool(link) and "{" not in link
    if filled:
        text = _strip_tracked(cfg, BIO.sub("", text).strip())
    if cfg["ai_line"].lower() not in text.lower():
        text = f"{text} {cfg['ai_line']}".strip()
    if filled and link not in text:
        text += "\n\n" + (cfg.get("link_lines") or {}).get("book" if slug else "app", "") + link
    return text


def _dress(cfg: dict, reel: Reel, info: dict | None, asset_id: str | None = None) -> None:
    slug = info["slug"].split("-", 1)[1] if info else None
    for p in reel.posts:
        p.caption = dress_caption(cfg, p.channel, p.caption, slug, asset_id)


def _squash(text: str) -> str:
    """Lower case, one space between words, no end punctuation: how two wordings are compared."""
    return " ".join(text.lower().split()).rstrip(".!?…,;:· ")


def active_rules(conn, app: str, check: str | None = None) -> list[dict]:
    """The owner's active rules for reels (`rule` table, written by cc.editing), oldest first; `check` keeps one kind (words, picture, ...)."""
    return [{"n": r["n"], "text": r["text"], "check": r["check_kind"]} for r in conn.execute(
        "SELECT n, text, check_kind FROM rule WHERE app=? AND active=1 AND applies_to='reels' AND (? IS NULL OR check_kind=?) ORDER BY n", (app, check, check))]


def ask(conn, app: str, mid: str, brief: dict, prompt: str = PROMPT, schema: type[BaseModel] = ReelBatch):
    """One worker call for a prompt loaded by name (llm.prompt_text)."""
    from cc import card_brief
    task = card_brief.stored(conn, app, mid)
    if task and task["source"]["area"]:
        brief = {**brief, "task_brief": card_brief.writer_context(task)}
    kw = dict(user_content=json.dumps(brief, default=str), schema=schema, app=app, mission_id=mid, label=prompt, conn=conn)
    return llm.call("worker", prompt_name=prompt, **kw)


def _fetched(ctx: jobs.Ctx) -> list | None:
    """The patterns this day's sources.fetch job collected, when the card has bought data."""
    row = ctx.conn.execute("SELECT output FROM job WHERE mission_id=? AND type='sources.fetch' AND status='done' AND idem_key LIKE ?",
                           (ctx.job["mission_id"], f"{ctx.job['mission_id']}:{_day(ctx)}:%")).fetchone()
    return json.loads(row["output"] or "{}").get("patterns") if row else None


def _controls(n: int, days: int, day: int) -> int:
    """How many of the day's n reels are controls: every fifth reel of the mission (none when the mission has fewer than five)."""
    first = (day - 1) * n
    return sum((first + k + 1) % CONTROL_EVERY == 0 for k in range(n)) if n * days >= CONTROL_EVERY else 0


@jobs.handler("reels.write", gated=True)
def write(ctx: jobs.Ctx) -> dict:
    app, mid, day, inp = ctx.job["app"], ctx.job["mission_id"], _day(ctx), ctx.input
    cfg, n = rcfg(app), inp["per_day"]
    chunk = inp["plan"][(day - 1) * n:day * n] if inp.get("plan") else None  # a mix card fixes every video; each day writes its slice
    want = len(chunk) if chunk is not None else n
    if len(_assets(ctx, "written", "rendered", "checked", "held", "booked")) >= want:
        return {"written": 0, "note": "already written"}
    if chunk:  # a fixed plan: each video names its own book (else the card's first), and only its chapter is offered
        keep = {}
        for v in chunk:
            keep.setdefault(v.get("book") or inp["books"][0], set()).add(v["chapter"])
        infos = {s: book_info(cfg, s) for s in keep}
    else:
        infos = {s: book_info(cfg, s) for s in inp["books"]}
        keep = {s: {inp["chapter"]} if inp.get("chapter") else None for s in infos}  # one finished chapter fanned out (multiply.chapter)
    for slug, i in infos.items():
        i["chapters"] = {c: t for c, t in i["chapters"].items() if keep[slug] is None or c in keep[slug]}
    plain = 0 if chunk else _controls(n, inp.get("days", 1), day)
    brief = {"day": day, "count": want - plain, "formats": inp["formats"], "theme": inp.get("theme"), "channels": inp["channels"],
             "books": [{"slug": s, "theme": i["theme"], "chapters": i["chapters"]} for s, i in infos.items()],
             "allowed_claims": cfg["allowed_claims"] + checks.facts_allowed(ctx.conn, app), "ai_line": cfg["ai_line"], "banned": cfg["banned"],
             **({"hook_type": inp["hook_type"]} if inp.get("hook_type") else {}),
             **({"fixed": [{"chapter": v["chapter"], "opening": v["opening"]["text"], "ending": v["ending"]["text"], **({"book": v["book"]} if v.get("book") else {})} for v in chunk]} if chunk else {})}
    if words := active_rules(ctx.conn, app, "words"):
        brief["owner_rules"] = [{"n": r["n"], "text": r["text"]} for r in words]  # in both briefs: the control batch follows the owner's rules too
    learned = {**brief, "mix": next_mix(ctx.conn, app, want - plain), "lessons": missions.lessons(ctx.conn, app, 8)}
    if (patterns := _fetched(ctx)) is not None:
        learned["patterns"] = patterns
    control = {**brief, "count": plain, "formats": ["clip"]}  # no mix, no lessons, no patterns: the baseline the learning is judged against
    if ctx.dry_run:
        return {"would_call": PROMPT, "role": "worker", "brief": learned, **({"control_brief": control} if plain else {})}
    reels = [(r, False) for r in (ask(ctx.conn, app, mid, learned).parsed.reels[:want - plain] if want - plain else [])]
    reels += [(r, True) for r in (ask(ctx.conn, app, mid, control).parsed.reels[:plain] if plain else [])]
    if chunk is not None:
        if len(reels) != want:
            raise ValueError(f"the writer returned {len(reels)} reels for {want} planned videos")
        for (r, _), v in zip(reels, chunk):  # the stored opening and ending are used exactly; the model wrote only what is left
            r.book, r.chapter, r.format, r.hook_text = v.get("book") or inp["books"][0], v["chapter"], inp["formats"][0], v["opening"]["text"]
            for p in r.posts:
                if _squash(v["ending"]["text"]) not in _squash(p.caption):
                    p.caption = f"{p.caption.strip()} {v['ending']['text']}"
    for r, plain_reel in reels:
        if r.book not in infos or r.format not in (["clip"] if plain_reel else inp["formats"]) or (r.chapter not in infos[r.book]["chapters"] and r.format != "clip"):
            raise ValueError(f"reel names a book, chapter or format outside the brief: {r.book} ch{r.chapter} {r.format}")
        if why := list_problem(None, r.model_dump()):
            raise ValueError(f"{why} ({r.book} ch{r.chapter})")
        if missing := [c for c in inp["channels"] if c not in {p.channel for p in r.posts}]:
            raise ValueError(f"reel has no caption for {', '.join(missing)}")
        r.chapter = 1 if r.format == "clip" else r.chapter  # the chapter reel tool makes chapter 1
    for i, (r, plain_reel) in enumerate(reels):
        aid = f"{mid}-d{day}-{i}"
        _dress(cfg, r, infos[r.book], aid)  # the code is hashed from this id, which is also the asset row
        extra = {"spec": {**r.model_dump(), "ending_text": chunk[i]["ending"]["text"]}, "parts": chunk[i]["parts"]} if chunk else {"spec": r.model_dump()}
        ctx.conn.execute("INSERT OR IGNORE INTO asset(id,app,kind,theme,mission_id,title,path,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (aid, app, "reel", r.theme, mid, r.hook_text, None,
                          json.dumps({**extra, "tags": {**r.tags.model_dump(), **({"control": True} if plain_reel else {})}}), "written", db.iso()))
    return {"written": len(reels), "controls": plain}


# ---- reels.render ------------------------------------------------------------------------------------------------------

def _stage_clip(info: dict, work: Path) -> None:
    """chapter_reel.py reads fixed names, so give it a staging folder of links to this book's chapter 1 (the clean master: the tool burns its own captions)."""
    f, post = clean_files(info, 1), work / "book/film/03-post"
    (work / "book/film/02-assets/images").mkdir(parents=True, exist_ok=True)
    post.mkdir(parents=True, exist_ok=True)
    for dst, src in ((post / "chapter-01.mp4", f["film"]), (post / "chapter-01.vtt", f["vtt"]), (work / "book/film/02-assets/images/cover.png", info["poster9"])):
        if not dst.exists():
            dst.symlink_to(src)
    (post / "published.json").write_text(json.dumps({"title": info["chapters"][1]}))


def _glimpse_cut_chapters(info: dict, ch: int) -> list[int]:
    """The chapters a glimpse takes its fast cuts from: the book's other chapters first, then its own, only those with a clean master."""
    nch = sorted(info["chapters"])
    i = nch.index(ch)
    order = [nch[(i + 1 + k) % len(nch)] for k in range(len(nch))]
    return [c for c in order if clean_files(info, c)["film"].name.endswith("-clean.mp4")]


def _cut_chapters(info: dict, spec: dict) -> list[int]:
    nch = sorted(info["chapters"])
    if spec["format"] == "glimpse":
        return [spec["chapter"], *_glimpse_cut_chapters(info, spec["chapter"])]
    return [spec["chapter"]] if spec["format"] == "text_hook" else [nch[(nch.index(spec["chapter"]) + i) % len(nch)] for i in range(min(3, len(nch)))]


def lines_drawn(info: dict, spec: dict) -> bool:
    """The on-screen lines go over clean masters only: the published films have captions burned in, and a second text layer on top of those is refused."""
    return all(clean_files(info, ch)["film"].name.endswith("-clean.mp4") for ch in _cut_chapters(info, spec))


def book_title(info: dict) -> str:
    try:
        return re.sub(r"^\d+\.\s*", "", json.loads((info["root"] / "book.json").read_text())["title"])
    except (OSError, ValueError, KeyError):
        return info["slug"].split("-", 1)[-1].replace("-", " ").title()


def list_problem(info: dict, spec: dict) -> str | None:
    """Why a `list` reel cannot be made, in plain words, or None. Other formats have no such rule."""
    if spec.get("format") != "list":
        return None
    if len(spec.get("on_screen_lines") or []) < 3:
        return f"a list reel needs three on-screen lines, this one has {len(spec.get('on_screen_lines') or [])}"
    if info and len(info["chapters"]) < 3:
        return f"a list reel needs three chapters with finished films, this book has {len(info['chapters'])}"
    return None


def _excerpt(vtt: Path, start: float, want: float, lo: float, hi: float) -> tuple[float, float]:
    """Whole caption cues from the first cue starting at or after `start`: the first run that is `want` to `hi` seconds long, else `lo` to `hi`."""
    cues = [(s, e) for s, e, _ in _cue_spans(vtt)]
    firsts = [i for i, (s, _) in enumerate(cues) if s >= start - 1e-3]
    for floor in (want, lo):
        for i in firsts:
            for j in range(i, len(cues)):
                length = cues[j][1] - cues[i][0]
                if length > hi + 1e-3:
                    break
                if length >= floor - 1e-3:
                    return round(cues[i][0], 3), round(cues[j][1], 3)
    return _window(vtt, start, lo)


def _excerpts(info: dict, spec: dict, files=clean_files) -> list[tuple[int, float, float]]:
    """(chapter, a, b) of every whole-cue excerpt a glimpse (one) or list (three) plays with its own sound."""
    want, lo, hi = EXCERPT_S[spec["format"]]
    chapters = [spec["chapter"]] if spec["format"] == "glimpse" else _cut_chapters(info, spec)
    return [(ch, *_excerpt(files(info, ch)["vtt"], 6.0, want, lo, hi)) for ch in chapters]


def _moment(f: dict, share: float, length: float) -> float:
    """A start time `share` of the way through a film, never in its first seconds and leaving `length` before its end."""
    span = max((e for _, e, _ in _cue_spans(f["vtt"])), default=0.0)
    return round(max(min(max(MIN_CUT_AT, share * span), span - length - 0.2), 0.0), 3)


def _closing(spec: dict, t: float) -> list[dict]:
    return [{"text": textwrap.fill(spec["ending_text"], 26), "start": round(t - 2.6, 2), "end": round(t - 0.4, 2), "y": "h*0.8", "size": 48}] if spec.get("ending_text") else []


def _glimpse_spec(cfg: dict, info: dict, spec: dict, out: Path) -> dict:
    """The poster for half a second, four fast muted cuts from spread-out moments of the book's clean films (the opening line over all of it, 3 s),
    then one whole-cue excerpt with its own sound and the book's title on screen, the closing line in the last seconds. When a master is not clean,
    nothing may be drawn over the burned-in captions: it falls back to the poster for 2.5 s and the excerpt, with no title."""
    ch, clean = spec["chapter"], lines_drawn(info, spec)
    (_, a, b), = _excerpts(info, spec)
    f = clean_files(info, ch)
    hook = {"text": textwrap.fill(spec["hook_text"], 18), "start": 0.2, "end": POSTER_S + 0.4, "y": "h*0.55", "size": 80}
    segs, poster_s, t = [], POSTER_S, 0.0
    if clean:
        poster_s, cuts = GLIMPSE_POSTER_S, _glimpse_cut_chapters(info, ch)
        for k, share in enumerate(CUT_SPREAD[:CUT_N]):
            cf = clean_files(info, cuts[k % len(cuts)])
            at = _moment(cf, share, CUT_S + (GLIMPSE_POSTER_S if k == 0 else 0))
            length = CUT_S + (GLIMPSE_POSTER_S if k == 0 else 0)  # the poster covers the first cut's opening half second
            segs.append({"master": str(cf["film"]), "a": at, "b": round(at + length, 3), "mute": True})
            t += length
        hook.update(start=0.15, end=round(t - 0.1, 2))
    segs.append({"master": str(f["film"]), "a": a, "b": b})
    overlays = [hook]
    if clean:
        overlays.append({"text": textwrap.fill(book_title(info), 22), "start": round(t + 0.3, 2), "end": round(t + b - a - 0.3, 2), "y": "h*0.07", "size": 52})
    t += b - a
    overlays += _closing(spec, t)
    return {"segments": segs, "master": segs[0]["master"], "out": str(out), "poster": str(info["poster9"]), "poster_secs": poster_s, "duration": round(t, 3),
            "music": {"file": str(Path(cfg["music"]["folder"]) / info["music"]), "volume": 0.12}, "overlays": overlays, "fade_out": 0.5}


def _list_spec(cfg: dict, info: dict, spec: dict, out: Path) -> dict:
    """The poster for 2 s and a muted half-second cut under the opening line (2.5 s), then three ideas: a whole-cue excerpt from a different chapter each,
    with one large numbered line ("1. ...") from the reel's on_screen_lines, then the closing line. Refused (ValueError) without three lines, three
    chapters or clean masters, since the numbered lines may not go over burned-in captions."""
    if why := list_problem(info, spec):
        raise ValueError(why)
    if not lines_drawn(info, spec):
        raise ValueError("a list reel's numbered lines go over clean masters only, and one of its three chapters has none")
    exs = _excerpts(info, spec)
    f0 = clean_files(info, exs[0][0])
    at = _moment(f0, 0.5, 2.5)
    segs = [{"master": str(f0["film"]), "a": at, "b": round(at + 2.5, 3), "mute": True}]
    overlays, t = [{"text": textwrap.fill(spec["hook_text"], 18), "start": 0.2, "end": 2.3, "y": "h*0.55", "size": 80}], 2.5
    for i, (ch, a, b) in enumerate(exs):
        segs.append({"master": str(clean_files(info, ch)["film"]), "a": a, "b": b})
        overlays.append({"text": textwrap.fill(f"{i + 1}. {spec['on_screen_lines'][i]}", 22), "start": round(t + 0.2, 2), "end": round(t + b - a - 0.2, 2), "y": "h*0.09", "size": 64})
        t += b - a
    overlays += _closing(spec, t)
    return {"segments": segs, "master": segs[0]["master"], "out": str(out), "poster": str(info["poster9"]), "poster_secs": LIST_POSTER_S, "duration": round(t, 3),
            "music": {"file": str(Path(cfg["music"]["folder"]) / info["music"]), "volume": 0.12}, "overlays": overlays, "fade_out": 0.5}


def _cut_spec(cfg: dict, info: dict, spec: dict, out: Path) -> dict:
    """A promo_cut spec: the poster opens (with the hook in large type), then whole-cue excerpts of the book's own clean films (the published film when
    there is no clean master, and then no on-screen lines), music under."""
    if spec["format"] == "glimpse":
        return _glimpse_spec(cfg, info, spec, out)
    if spec["format"] == "list":
        return _list_spec(cfg, info, spec, out)
    hook = spec["format"] == "text_hook"
    chapters = _cut_chapters(info, spec)
    segs, overlays, t = [], [{"text": textwrap.fill(spec["hook_text"], 18), "start": 0.2, "end": POSTER_S + 0.4, "y": "h*0.55", "size": 80}], 0.0
    lines = spec["on_screen_lines"] if lines_drawn(info, spec) else []
    for i, ch in enumerate(chapters):
        f = clean_files(info, ch)
        a, b = _window(f["vtt"], 6.0, 18.0 if hook else 7.0)
        segs.append({"master": str(f["film"]), "a": a, "b": b})
        if not hook and i < len(lines):
            overlays.append({"text": textwrap.fill(lines[i], 26), "start": round(t + (POSTER_S + 0.6 if i == 0 else 0.3), 2), "end": round(t + b - a - 0.3, 2), "y": "h*0.07", "size": 48})
        t += b - a
    if hook and lines:
        span = (t - 0.5 - POSTER_S - 0.8) / len(lines)
        overlays += [{"text": textwrap.fill(x, 26), "start": round(POSTER_S + 0.8 + j * span, 2), "end": round(POSTER_S + 0.8 + (j + 1) * span - 0.2, 2), "y": "h*0.07", "size": 48}
                     for j, x in enumerate(lines)]
    if spec.get("ending_text"):  # a mix draws its closing line in the last seconds
        overlays.append({"text": textwrap.fill(spec["ending_text"], 26), "start": round(t - 2.6, 2), "end": round(t - 0.4, 2), "y": "h*0.8", "size": 48})
    return {"segments": segs, "master": segs[0]["master"], "out": str(out), "poster": str(info["poster9"]), "poster_secs": POSTER_S, "duration": round(t, 3),
            "music": {"file": str(Path(cfg["music"]["folder"]) / info["music"]), "volume": 0.12}, "overlays": overlays, "fade_out": 0.5}


def _cap_clip(video: Path, vtt: Path, max_s: float) -> None:
    """Trim a chapter reel to the last whole cue that fits under max_s, with a short fade. No-op when it already fits."""
    if not video.is_file() or not vtt.is_file():
        return
    if checks.probe(video)["duration"] <= max_s:
        return
    end = cap_at(vtt, max_s)
    if end is None:
        return
    fade = min(0.4, end / 10)
    tmp = video.with_suffix(".capped.mp4")
    _run(["ffmpeg", "-y", "-i", str(video), "-t", f"{end:.3f}",
          "-vf", f"fade=t=out:st={max(0.0, end - fade):.3f}:d={fade:.3f}",
          "-af", f"afade=t=out:st={max(0.0, end - fade):.3f}:d={fade:.3f}",
          "-c:v", "libx264", "-c:a", "aac", str(tmp)])
    tmp.replace(video)


def _motion_source(cfg: dict, slug: str) -> Path | None:
    tool = Path(cfg["tools"].get("motion") or "")
    folder = tool.parent / "configs" / "shorts"
    if not folder.is_dir():
        return None
    for p in sorted(folder.glob("*.json")):
        try:
            data = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("book") == slug or p.stem.startswith(slug.split("-", 1)[0]):
            return p
    return None


def _quoted_left(conn, mission_id: str, provider: str) -> float:
    card = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mission_id,)).fetchone()["card"])
    quoted = sum(b["max_usd"] for b in card.get("buys", []) if str(b.get("provider", "")).lower() == provider)
    spent = conn.execute("SELECT COALESCE(SUM(usd),0) AS s FROM spend WHERE mission_id=? AND provider=?", (mission_id, provider)).fetchone()["s"]
    return quoted - spent


def _motion_cost(data: dict) -> float:
    from cc import sources
    text = " ".join(b.get("vo") or "" for b in data.get("beats") or [])
    rate = (sources.source("cartesia") or {}).get("usd_per_1000") or 0
    return round(len(text) / 1000 * float(rate), 4)


def _render_motion(ctx, cfg: dict, info: dict, work: Path, final: Path) -> dict:
    """voice, setup, build, render, deliver. The project path is absolute, so the tool writes under work, not on the drive."""
    src = _motion_source(cfg, info["slug"])
    if src is None:
        return {"held": f"no motion config for {info['slug']}"}
    data = json.loads(src.read_text())
    data["project"] = str((work / "motion").resolve())
    prepared = work / "motion.json"
    cost = _motion_cost(data)
    left = _quoted_left(ctx.conn, ctx.job["mission_id"], "cartesia")
    tool = cfg["tools"]["motion"]
    cmds = [["python3", tool, "voice", str(prepared)], ["python3", tool, "setup", str(prepared)], ["python3", tool, "build", str(prepared)],
            ["npx", "hyperframes", "render", "--fps", "24", "--output", str(work / "motion" / "render.mp4")],
            ["python3", tool, "deliver", str(prepared), str(work / "motion" / "render.mp4")]]
    if ctx.dry_run:
        return {"would_run": cmds, "voice_usd": cost}
    if cost > left + 0.005:
        raise jobs.PauseMission(f"the voice would cost ${cost:.2f} and the card has ${max(left, 0):.2f} left for cartesia")
    work.mkdir(parents=True, exist_ok=True)
    prepared.write_text(json.dumps(data))
    _run(cmds[0])
    db.add_spend(ctx.conn, "cartesia", cost, app=ctx.job["app"], mission_id=ctx.job["mission_id"], job_id=ctx.job["id"], label="motion voice")
    for cmd in cmds[1:]:
        _run(cmd)
    made = work / "motion" / "render.mp4"
    if not made.is_file():
        found = list((work / "motion").rglob("*.mp4")) if (work / "motion").is_dir() else []
        made = max(found, key=lambda p: p.stat().st_mtime) if found else made
    if made.is_file() and made != final:
        shutil.copyfile(made, final)
    return {}


@jobs.handler("reels.render", gated=True)
def render(ctx: jobs.Ctx) -> dict:
    app, cfg, out = ctx.job["app"], rcfg(ctx.job["app"]), []
    for a in _assets(ctx, "written"):
        t = json.loads(a["tags"])
        spec, info = t["spec"], book_info(cfg, t["spec"]["book"])
        work, final = config.ROOT / cfg["render_dir"] / a["mission_id"] / a["id"], config.ROOT / cfg["render_dir"] / a["mission_id"] / f"{a['id']}.mp4"
        if spec["format"] == "motion":
            if ctx.dry_run:
                planned = _render_motion(ctx, cfg, info, work, final)
                out.append({"asset": a["id"], "format": "motion", **planned})
                continue
            if (why := _render_motion(ctx, cfg, info, work, final)).get("held"):
                _update(ctx.conn, a["id"], "held", reasons=[why["held"]])
                out.append({"asset": a["id"], "status": "held", "file": None})
                continue
        elif spec["format"] == "clip":
            cmd, made = ["python3", cfg["tools"]["chapter_reel"], str(work / "book"), str(work / "clip")], work / "clip/chapter-1-reel.mp4"
        else:
            made, cmd = final, ["python3", cfg["tools"]["promo_cut"], str(work / "spec.json")]
        if spec["format"] != "motion":
            if ctx.dry_run:
                out.append({"asset": a["id"], "format": spec["format"], "would_run": cmd})
                continue
            work.mkdir(parents=True, exist_ok=True)
            if spec["format"] == "clip":
                _stage_clip(info, work)
            else:
                try:
                    (work / "spec.json").write_text(json.dumps(_cut_spec(cfg, info, spec, final), indent=1))
                except ValueError as e:  # a list reel with too few lines, chapters or clean masters is refused, in plain words
                    _update(ctx.conn, a["id"], "held", reasons=[str(e)])
                    out.append({"asset": a["id"], "status": "held", "file": None})
                    continue
            if not made.exists():
                _run(cmd)
            if spec["format"] == "clip":
                _cap_clip(made, work / "book/film/03-post/chapter-01.vtt", cfg["formats"]["clip"]["max_s"])
            if made != final:
                shutil.copyfile(made, final)
        fmt = cfg["formats"][spec["format"]]
        why, made_ok = checks.media_ok(final, fmt["min_s"], fmt["max_s"]), final.is_file()
        music = None if spec["format"] in ("clip", "motion") else str(Path(cfg["music"]["folder"]) / info["music"])
        cut = spec["format"] in ("promo", "text_hook", *NEW_FORMATS)
        _update(ctx.conn, a["id"], "held" if why else "rendered", reasons=why, **({"lines_drawn": lines_drawn(info, spec)} if cut else {}), length_s=round(checks.probe(final)["duration"], 2) if made_ok else None,
                sha=checks.file_sha(final) if made_ok else None, poster3=str(info["poster3"]), poster9=str(info["poster9"]), music=music)
        ctx.conn.execute("UPDATE asset SET path=? WHERE id=?", (str(final), a["id"]))
        out.append({"asset": a["id"], "status": "held" if why else "rendered", "file": str(final),
                    **({"note": "no clean master: the on-screen lines were left out so captions do not stack"} if cut and not lines_drawn(info, spec) else {})})
    return {"rendered": out}


# ---- reels.check -------------------------------------------------------------------------------------------------------

def spoken_text(cfg: dict, spec: dict, work: Path) -> str:
    """Words the reel speaks: the caption track chapter_reel writes, the motion voice file, or the clipped chapter cues."""
    fmt = spec.get("format")
    if fmt == "clip":
        ass = work / "clip" / "captions.ass"
        if not ass.is_file():
            return ""
        return " ".join(line.split(",", 9)[-1].replace("\\N", " ") for line in ass.read_text(errors="replace").splitlines() if line.startswith("Dialogue:"))
    if fmt == "motion":
        words = work / "motion" / "assets" / "audio" / "vo.words.json"
        return (json.loads(words.read_text()).get("text") or "") if words.is_file() else ""
    info = book_info(cfg, spec["book"])
    if spec.get("chapter") not in info["chapters"]:
        return ""
    if fmt in NEW_FORMATS:
        if list_problem(info, spec):
            return ""
        return " ".join(" ".join(text for s, e, text in _cue_spans(chapter_files(info, ch)["vtt"]) if e > a and s < b) for ch, a, b in _excerpts(info, spec, chapter_files))
    hook = fmt == "text_hook"
    nch = sorted(info["chapters"])
    chapters = [spec["chapter"]] if hook else [nch[(nch.index(spec["chapter"]) + i) % len(nch)] for i in range(min(3, len(nch)))]
    bits = []
    for ch in chapters:
        f = chapter_files(info, ch)
        a, b = _window(f["vtt"], 6.0, 18.0 if hook else 7.0)
        bits.append(" ".join(text for s, e, text in _cue_spans(f["vtt"]) if e > a and s < b))
    return " ".join(bits)


def _frames(video: Path, n: int = 4) -> list[tuple[str, bytes]]:
    dur = checks.probe(video)["duration"]
    dest = video.parent / "frames"
    dest.mkdir(parents=True, exist_ok=True)
    images = []
    for i in range(n):
        t = max(0.0, dur * (i + 0.5) / n - 0.05)
        p = dest / f"frame-{i}.jpg"
        _run(["ffmpeg", "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1", "-q:v", "3", str(p)])
        if p.is_file() and p.stat().st_size:
            images.append(("image/jpeg", p.read_bytes()))
    return images


def _vision(conn, app: str, mid: str, video: Path, spec: dict) -> list[str]:
    try:
        images = _frames(video)
        if len(images) < 4:
            return ["could not sample 4 frames"]
        fmt = FORMAT_SHOWS.get(spec.get("format"), {"hook": False, "shows": "an Demo short video"})
        shows = (fmt["shows"] if spec.get("lines_drawn", True) or "plain" not in fmt else fmt["plain"]).format(lines=fmt.get("lines", "") if spec.get("lines_drawn", True) else "",
                                    captions=" (no other captions)" if spec.get("lines_drawn", True) else " (the published film, which has its own burned-in captions)") + (f" The last seconds also show the closing line “{spec['ending_text']}” near the bottom." if spec.get("ending_text") else "")
        approved = rcfg(app)["allowed_claims"] + checks.facts_allowed(conn, app)  # the claims scan's own list
        user = json.dumps({"book": spec.get("book"), "format": spec.get("format"), "format_shows": shows,
                           "opening_line": spec.get("hook_text") if fmt["hook"] else None, **({"approved_phrases": approved} if approved else {}),
                           **({"owner_rules": rules} if (rules := active_rules(conn, app)) else {})})
        parsed = llm.call("worker", user_content=user, prompt_name=VISION_PROMPT, schema=Vision, images=images, app=app,
                          mission_id=mid, label="reel vision", conn=conn, max_tokens=2000).parsed
        if parsed.ok and not parsed.problems:
            return []
        return list(parsed.problems) or ["vision check failed"]
    except Exception as e:  # a failed look holds the reel; it does not retry the whole job
        return [f"vision check could not run: {type(e).__name__}"]


def _measures(cfg: dict, a, work: Path) -> dict:
    """Numbers measured on the finished file: integrated loudness and the overlay texts that leave the safe area. Neither holds a reel."""
    out = {"loudness_lufs": checks.loudness(a["path"]), "captions_outside": None}
    try:
        spec = json.loads((work / "spec.json").read_text())
        out["captions_outside"] = checks.caption_area(spec, cfg.get("safe_area") or {"top": 0.10, "bottom": 0.18})
    except (OSError, ValueError, KeyError):
        pass  # a clip or motion reel has no cut spec: not measured
    return out


def _check_asset(conn, app: str, cfg: dict, a, dry: bool = False) -> list[str]:
    t = json.loads(a["tags"])
    spec, fmt = t["spec"], cfg["formats"][t["spec"]["format"]]
    why = checks.media_ok(a["path"], fmt["min_s"], fmt["max_s"]) + checks.music_ok(t.get("music"), cfg["music"]["folder"], cfg["music"]["index"])
    why += checks.poster_first_ok(a["path"], t["poster9"], t["poster3"])
    for ch, text in captions(spec).items():
        why += checks.caption_ok(ch, text, titles(spec).get(ch), cfg["ai_line"], cfg["domains"], cfg["banned"])
    allowed = cfg["allowed_claims"] + checks.facts_allowed(conn, app)
    work = config.ROOT / cfg["render_dir"] / a["mission_id"] / a["id"]
    said = spoken_text(cfg, spec, work)
    texts = [spec["hook_text"], *spec["on_screen_lines"], *captions(spec).values(), *titles(spec).values(), *([spec["ending_text"]] if spec.get("ending_text") else [])]
    if said.strip():
        texts.append(said)
    else:
        why.append("no caption track to check the spoken words")
    why += checks.claims_ok(texts, allowed, cfg["claims_scan"], config.ROOT / cfg["render_dir"] / a["mission_id"] / "claims")
    if not dry and a["path"] and Path(a["path"]).is_file():
        _update(conn, a["id"], measures=_measures(cfg, a, work))  # shown in the inspector, never a reason
        why += _vision(conn, app, a["mission_id"], Path(a["path"]), {**spec, "lines_drawn": t.get("lines_drawn", True)})
    return why + checks.not_reupload(conn, app, a["id"])


def run_checks(ctx: jobs.Ctx, check_asset, what: str, *statuses: str) -> dict:
    """Check every asset in `statuses`, and those an earlier check held, so a fixed one can pass (a pass is `checked`, anything else `held` with its reasons); pause the mission when nothing passed."""
    res = {}
    for a in _assets(ctx, *statuses, "held"):
        if a["status"] == "held" and not json.loads(a["tags"]).get("checked_at"):
            continue  # held by the render (nothing to check yet), not by an earlier check: a Retry re-checks only those a check held
        res[a["id"]] = check_asset(a)
        if not ctx.dry_run:
            _update(ctx.conn, a["id"], "held" if res[a["id"]] else "checked", reasons=res[a["id"]], checked_at=db.iso())
    if not ctx.dry_run and not _assets(ctx, "checked", "booked"):
        held = {a["id"]: json.loads(a["tags"]).get("reasons") or [] for a in _assets(ctx, "held")}
        raise jobs.PauseMission(f"no {what} passed its checks. " + "; ".join(f"{i}: {', '.join(r)}" for i, r in held.items())[:400])
    return {"passed": [i for i, r in res.items() if not r], "held": {i: r for i, r in res.items() if r}}


@jobs.handler("reels.check", gated=True)
def check(ctx: jobs.Ctx) -> dict:
    app, cfg = ctx.job["app"], rcfg(ctx.job["app"])
    return run_checks(ctx, lambda a: _check_asset(ctx.conn, app, cfg, a, dry=ctx.dry_run), "reel", "rendered", "checked")


# ---- reels.pull --------------------------------------------------------------------------------------------------------

def _pull_card(conn, app: str, d: Draft) -> Card:
    row = conn.execute("SELECT id, channel, platform_post_id, status FROM post WHERE id=? AND app=?", (d.post_id or "", app)).fetchone()
    if row is None:
        raise ValueError("name the one post to pull")
    if row["status"] == "deleted":
        raise ValueError("that post is already pulled")
    if not row["platform_post_id"]:
        raise ValueError("this post has no scheduler id, so it cannot be pulled from here")
    return Card(result=f"Pull one {row['channel']} post", lane="system", theme="pull",
                why=d.why or f"Remove the {row['channel']} post.",
                steps=[Step(type="reels.pull", input={"post_id": row["id"]}, publishes=True)],
                checks=["removes that one post through the scheduler and no other"], lock_keys=[f"pull:{row['id']}"], days=1)


templates.register(Template(
    "reels.pull", "Removes one already-posted channel post through the scheduler. One post at a time.",
    "Deleting that one post. Nothing else is posted or removed.", (), _pull_card))


@jobs.handler("reels.pull", gated=True)
def pull(ctx: jobs.Ctx) -> dict:
    """Mark one post deleted in the database. Platform-side removal is manual (posts go out from this Mac, not a cloud scheduler)."""
    row = ctx.conn.execute("SELECT id, channel, platform_post_id, status FROM post WHERE id=? AND app=?",
                           (ctx.input.get("post_id"), ctx.job["app"])).fetchone()
    if row is None:
        raise jobs.PauseMission("this post cannot be pulled: it was not found")
    if row["status"] == "deleted":
        return {"deleted": row["id"], "note": "already pulled"}
    if ctx.dry_run:
        return {"would_delete": row["id"], "post": row["id"], "channel": row["channel"],
                "note": "marks the row deleted here; remove it on the platform yourself if it is still live"}
    ctx.conn.execute("UPDATE post SET status='deleted' WHERE id=?", (row["id"],))
    return {"deleted": row["id"], "channel": row["channel"],
            "note": "marked deleted here; remove it on the platform yourself if it is still live"}


# ---- reels.book --------------------------------------------------------------------------------------------------------

def _week_dir(cfg: dict, when: datetime) -> Path:
    y, w, _ = when.isocalendar()
    return Path(cfg["store_root"]) / cfg["week_dir"] / str(y) / f"{y}-W{w:02d}"


def _booked(conn, app: str, cfg: dict, now: datetime) -> list[Booked]:
    """Everything already scheduled around now: the week slates, plus post rows the slates do not show."""
    out, seen = [], set()
    for off in range(-2, 4):
        f = _week_dir(cfg, now + timedelta(weeks=off)) / "posts.json"
        for p in json.loads(f.read_text())["posts"] if f.is_file() else []:
            seen.add(p["id"])
            out += [Booked(datetime.fromisoformat(p["when"]), ch, (p.get("labels", {}).get("book") or "").split("-")[0]) for ch in p["channels"]]
    for r in conn.execute("SELECT p.id, p.channel, p.scheduled_at, a.tags FROM post p LEFT JOIN asset a ON a.id=p.asset_id WHERE p.scheduled_at IS NOT NULL AND p.status!='deleted'"):
        if r["id"].rsplit(":", 1)[0].removeprefix("cc:") not in seen:
            spec = json.loads(r["tags"] or "{}").get("spec", {})
            out.append(Booked(datetime.fromisoformat(r["scheduled_at"].replace("Z", "+00:00")), r["channel"], (spec.get("book") or "").split("-")[0]))
    return out


def pick_slot(booked: list[Booked], cfg: dict, channels: list[str], book: str, hard: dict, now: datetime, horizon: int = 15,
              not_before: date | None = None) -> datetime:
    """The next slot every channel has that the posting limits allow, at least an hour from now and not on a day before `not_before` (the
    card's "post from" date, in the slate's own time zone), looking `horizon` days ahead."""
    tz = ZoneInfo(cfg["timezone"])
    times = sorted(set.intersection(*(set(cfg["channels"][c]["slots"]) for c in channels)))
    for day in range(horizon):
        d = now.astimezone(tz).date() + timedelta(days=day)
        if not_before and d < not_before:
            continue
        for hhmm in times:
            when = datetime.combine(d, datetime.strptime(hhmm, "%H:%M").time(), tzinfo=tz)
            if when >= now + timedelta(hours=1) and not checks.slots_ok(booked, when, channels, book.split("-")[0], hard):
                return when
    raise jobs.PauseMission(f"{states.NO_SLOT}{horizon} days for " + ", ".join(channels))


def _entry(cfg: dict, a, when: datetime, rel: str, channels: list[str], mid: str) -> dict:
    t = json.loads(a["tags"])
    s, cap = t["spec"], {c: {"caption": captions(t["spec"])[c]} for c in channels}
    for c in channels:
        if c in titles(s) and c != "instagram":
            cap[c]["title"] = titles(s)[c]
    if "youtube" in cap:
        cap["youtube"]["thumbnail"] = f"{rel}/thumb.jpg"
    if "instagram" in cap and (cfg.get("routes") or {}).get("instagram", "local") != "local":
        cap["instagram"]["route"] = cfg["routes"]["instagram"]
    return {"id": a["id"], "when": when.isoformat(timespec="seconds"), "media": [f"{rel}/{a['id']}.mp4"], "cover": f"{rel}/cover-3x4.jpg",
            "labels": {"format": "video", "book": s["book"] or "", "asset": f"{s['format']} reel",
                       "poster": "book poster, 3:4 crop as cover" if s["book"] else "its own first scene, 3:4 crop as cover", "approval": f"mission {mid} (owner yes)"},
            "channels": cap}


def plan_slot(booked: list[Booked], cfg: dict, channels: list[str], book: str, kind: str, asset_id: str, now: datetime, make, hard: dict | None = None,
              not_before: date | None = None) -> dict:
    """The next free slot for one post (not before `not_before`) and its folder. `make(rel, when)` returns the slate entry and the files to copy;
    `booked` grows by the post."""
    when = pick_slot(booked, cfg, channels, book, hard or config.cfg()["limits"], now, not_before=not_before)
    wd = _week_dir(cfg, when)
    slot = wd / when.strftime("%Y-%m-%d-%a").lower() / f"{when:%H%M}-{kind}-{asset_id}-{book}"
    entry, copies = make(str(slot.relative_to(Path(cfg["store_root"]))), when)
    booked += [Booked(when, c, book.split("-")[0]) for c in channels]
    return {"asset": asset_id, "week_dir": str(wd), "slot_dir": str(slot), "entry": entry, "when": when, "copies": copies,
            "local": [c for c in channels if (cfg.get("routes") or {}).get(c, "local") == "local"]}


def plan_booking(conn, app: str, cfg: dict, channels: list[str], assets: list, now: datetime, not_before: date | None = None) -> list[dict]:
    from cc import prefs
    cfg = prefs.overlay_reels(conn, app, cfg)
    hard = prefs.limits(conn, app)
    booked, store = _booked(conn, app, cfg, now), Path(cfg["store_root"])

    def make(a):
        poster = json.loads(a["tags"])["poster3"]

        def build(rel, when):
            d = store / rel
            return (_entry(cfg, a, when, rel, channels, a["mission_id"]),
                    [{"from": a["path"], "to": str(d / f"{a['id']}.mp4")}, {"jpg_of": poster, "to": str(d / "cover-3x4.jpg")}, {"jpg_of": poster, "to": str(d / "thumb.jpg")}])
        return build
    # a reel with no book is kept apart from other posts by its own id, so the same-book gap never holds it
    return [plan_slot(booked, cfg, channels, json.loads(a["tags"])["spec"]["book"] or a["id"].replace("-", "_"), "reel", a["id"], now, make(a), hard, not_before) for a in assets]


def _write_slate(plan: list[dict]) -> None:
    """Copy media into each slot folder. Cloud-scheduler slates are not written (posts go out from this Mac)."""
    for p in plan:
        Path(p["slot_dir"]).mkdir(parents=True, exist_ok=True)
        for c in p["copies"]:
            if not Path(c["to"]).exists():
                shutil.copyfile(c["from"], c["to"]) if "from" in c else _run(["ffmpeg", "-v", "error", "-y", "-i", c["jpg_of"], "-q:v", "2", c["to"]])


LOCAL_RECEIPT = "local-receipt.json"  # in the week folder: "<asset>:<channel>" -> {video_id, permalink, when}; cc.hydrate reads it like meta-receipt.json
PUBLISHERS = {"youtube": youtube.publish, "facebook": facebook.publish}


def _publish_local(ctx: jobs.Ctx, cfg: dict, p: dict, ch: str) -> None:
    """Post one channel from this Mac, scheduled for the slot, exactly once: the receipt file in the week folder is the proof."""
    key, f = f"{p['asset']}:{ch}", Path(p["week_dir"]) / LOCAL_RECEIPT
    store = Path(cfg["store_root"])

    def verify():
        return (json.loads(f.read_text()) if f.is_file() else {}).get(key)

    def do():
        extra = {"receipt_at": (f, key)} if ch == "youtube" else {}  # the YouTube comment job writes its result into this entry later
        receipt = PUBLISHERS[ch](ctx.conn, p["entry"]["channels"][ch], store / p["entry"]["media"][0], p["when"], store, **extra)
        data = json.loads(f.read_text()) if f.is_file() else {}
        tmp = f.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({**data, key: receipt}, indent=2) + "\n")
        tmp.replace(f)
        return receipt
    jobs.external_write(ctx, f"local:{ch}:{p['asset']}", do, verify)


def commit(ctx: jobs.Ctx, cfg: dict, plan: list[dict], channels: list[str]) -> list[str]:
    """Copy media into slot folders, record the posts, and publish every channel from this Mac
    (apps/*.reels.yaml `routes`, default local; verified by the week's local-receipt.json).
    Used by every publishing step. Returns the asset ids booked."""
    _write_slate(plan)
    for p in plan:
        for ch in channels:
            ctx.conn.execute("INSERT OR IGNORE INTO post(id,app,asset_id,channel,scheduled_at,status,link_code) VALUES(?,?,?,?,?,'scheduled',?)",
                             (f"cc:{p['asset']}:{ch}", ctx.job["app"], p["asset"], ch, db.iso(p["when"]), scheduled_code(cfg, p["asset"], ch)))
    for p in plan:
        for ch in p["local"]:
            if ch not in PUBLISHERS:
                raise jobs.PauseMission(f"{ch} cannot post from this Mac yet (no local publisher)")
            _publish_local(ctx, cfg, p, ch)
    for p in plan:
        _update(ctx.conn, p["asset"], "booked", booked_for=p["when"].isoformat())
    return [p["asset"] for p in plan]


def post_from(step_input: dict) -> date | None:
    """A booking step's "post from" date (YYYY-MM-DD, the slate's own day): the card asked for its posts to start then. None: the next free slot."""
    raw = step_input.get("post_from") or (step_input.get("brief") or {}).get("post_from")
    try:
        return date.fromisoformat(raw) if raw else None
    except (TypeError, ValueError):
        return None


def first_slot(conn, app: str, channels: list[str], book: str, not_before: date | None = None) -> datetime | None:
    """When one more post of `book` on `channels` would go out if it were booked now: the first free slot, inside the posting limits, not before
    `not_before`. None when there is none inside the booking horizon. Books nothing."""
    from cc import prefs
    cfg = prefs.overlay_reels(conn, app, rcfg(app))
    try:
        return pick_slot(_booked(conn, app, cfg, _now()), cfg, channels, book, prefs.limits(conn, app), _now(), not_before=not_before)
    except jobs.PauseMission:
        return None


def dry_booking(cfg: dict, plan: list[dict]) -> dict:
    return {"would_write": [{"week_dir": p["week_dir"], "entry": p["entry"], "copies": p["copies"]} for p in plan], "would_run": _commands(cfg, plan),
            "would_publish_local": [f"{p['asset']}:{c}" for p in plan for c in p["local"]]}


@jobs.handler("reels.book", gated=True)
def book(ctx: jobs.Ctx) -> dict:
    cfg, channels = rcfg(ctx.job["app"]), ctx.input["channels"]
    plan = plan_booking(ctx.conn, ctx.job["app"], cfg, channels, _assets(ctx, "checked"), _now(), post_from(ctx.input))
    if ctx.dry_run:
        return dry_booking(cfg, plan)
    return {"booked": len(plan), "ids": commit(ctx, cfg, plan, channels)} if plan else {"booked": 0}


# ---- reels.measure and reels.result ------------------------------------------------------------------------------------

def last_post_at(conn, mid: str) -> datetime | None:
    """When the mission's last booked post goes out (or went out). None: it has no post with a time."""
    r = conn.execute("SELECT MAX(p.scheduled_at) m FROM post p JOIN asset a ON a.id=p.asset_id WHERE a.mission_id=?", (mid,)).fetchone()["m"]
    return datetime.fromisoformat(r.replace("Z", "+00:00")) if r else None


def _last_post(conn, mid: str) -> datetime:
    return last_post_at(conn, mid) or _now()


for _step in ("reels.measure", "reels.result"):
    missions.END_CLOCK[_step] = last_post_at  # the end steps are queued from the last post's time, not from the booking


@jobs.handler("reels.measure", gated=True)
def measure(ctx: jobs.Ctx) -> dict:
    app, mid, stage = ctx.job["app"], ctx.job["mission_id"], ctx.input.get("stage", 0)
    if ctx.dry_run:
        return {"would_collect": "posts.collect_posts", "stage": stage}
    last, hours = last_post_at(ctx.conn, mid), STAGES[min(stage, len(STAGES) - 1)]
    if last and _now() < last + timedelta(hours=hours):  # queued from the booking, or the post was moved: a read before its hour confirms nothing
        raise jobs.RunLater(db.iso(last + timedelta(hours=hours)), f"The last post is booked for {db.iso(last)}: this read waits until {hours} hours after it.")
    hydrate.run(ctx.conn, app, "posts")  # receipts -> platform ids on the post rows
    ctx.conn.execute("UPDATE post SET platform_post_id=(SELECT h.platform_post_id FROM post h WHERE h.id=substr(post.id,4)), "
                     "url=COALESCE(url,(SELECT h.url FROM post h WHERE h.id=substr(post.id,4))) WHERE id LIKE 'cc:%' AND platform_post_id IS NULL")
    out = posts.collect_posts(ctx.conn, app)
    if stage + 1 < len(STAGES):
        at = max(_last_post(ctx.conn, mid) + timedelta(hours=STAGES[stage + 1]), _now() + timedelta(hours=1))
        jobs.enqueue(ctx.conn, ctx.job["type"], {**ctx.input, "stage": stage + 1}, app=app, mission_id=mid, run_after=db.iso(at), idem_key=f"{mid}:end:measure{stage + 1}")
    return {"stage": stage, "collected": {k: out[k] for k in ("posts", "written", "errors")}}


RESULT_WAITS = 3  # a result step with no post to wait for tries this many weekly waits, then closes the mission as inconclusive
RESULT_AFTER_READ = timedelta(minutes=10)  # a result that finds a read still open looks again this long after that read is due


def _open_read(conn, mid: str) -> datetime | None:
    """When the mission's latest read (a `*.measure` job) that has not run yet is due. None: no read is waiting or running."""
    r = conn.execute("SELECT MAX(run_after) m FROM job WHERE mission_id=? AND type LIKE '%.measure' AND status IN ('queued','running')", (mid,)).fetchone()["m"]
    return db.parse_iso(r) if r else None


def _has_posts(conn, mid: str) -> bool:
    return conn.execute("SELECT 1 FROM post p JOIN asset a ON a.id=p.asset_id WHERE a.mission_id=? AND p.scheduled_at IS NOT NULL", (mid,)).fetchone() is not None


def ready_or_wait(ctx: jobs.Ctx) -> dict | None:
    """None when the last post is a week old; else what a result step reports now (and, for real, queues itself again for then, under a
    key of its own). A mission that has no post at all waits at most RESULT_WAITS times, then closes as inconclusive and frees its lock."""
    mid, posted = ctx.job["mission_id"], _has_posts(ctx.conn, ctx.job["mission_id"])
    ready = _last_post(ctx.conn, mid) + timedelta(hours=STAGES[-1])
    if ctx.dry_run:
        return {"would_finish": mid, "ready_at": ready.isoformat()}
    if posted and _now() >= ready:
        if (read := _open_read(ctx.conn, mid)) is not None:  # the verdict is written from the last read's numbers, never before them
            raise jobs.RunLater(db.iso(max(read, _now()) + RESULT_AFTER_READ), "The last read of the posts has not run yet: the result waits for it.")
        return None
    waits = ctx.input.get("waits", 0)
    if not posted and waits >= RESULT_WAITS:
        why = f"no post was ever made for this mission after {waits} weekly waits, so there is nothing to measure"
        close_out(ctx.conn, mid, "inconclusive", {"reason": why})
        ctx.conn.execute("DELETE FROM mission_lock WHERE mission_id=?", (mid,))
        return {"closed": "inconclusive", "reason": why}
    jobs.enqueue(ctx.conn, ctx.job["type"], {**ctx.input, "waits": waits + 1}, app=ctx.job["app"], mission_id=mid, run_after=db.iso(ready),
                 idem_key=f"{mid}:end:result-wait{waits + 1}")
    return {"waiting_until": ready.isoformat()}


def close_out(conn, mid: str, verdict: str, result: dict) -> None:
    """Finish the mission with its numbers, what it cost, and the assets that were held back."""
    held = [{"asset": a["id"], "reasons": json.loads(a["tags"]).get("reasons")} for a in conn.execute("SELECT * FROM asset WHERE mission_id=? AND status='held'", (mid,))]
    cost = conn.execute("SELECT COALESCE(SUM(usd),0) FROM spend WHERE mission_id=?", (mid,)).fetchone()[0]
    missions.finish(conn, mid, {**result, "cost_usd": round(cost, 4), "held": held}, verdict)


@jobs.handler("reels.result", gated=True)
def result(ctx: jobs.Ctx) -> dict:
    app, mid = ctx.job["app"], ctx.job["mission_id"]
    if (early := ready_or_wait(ctx)) is not None:
        return early
    value, sample = mission_result(ctx.conn, mid)
    if json.loads(ctx.conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"] or "{}").get("target_metric") == VIEWS_METRIC:
        rows = views_rows(ctx.conn, app, mid)
        verdict = missions.judge(ctx.conn, mid, value, sample) if value is not None else "inconclusive"
        close_out(ctx.conn, mid, verdict, {"views_per_post": value, "posts": sample, "shares_saves_per_view": round(statistics.median(r["engage"] for r in rows), 4) if rows else None,
                                           "reels": [{k: r[k] for k in ("asset", "hook", "views", "engage")} for r in rows], "judged_on": judge_on(app)})
        return {"verdict": verdict, "views_per_post": value, "posts": sample}
    rows = _rows(ctx.conn, app, mid)
    per_tag = {n: {v: round(statistics.mean(r["watch"] for r in rows if str(r["tags"].get(n)) == v), 4) for v in {str(r["tags"].get(n)) for r in rows if r["tags"].get(n) is not None}}
               for n in TAGS}
    verdict = missions.judge(ctx.conn, mid, value, sample) if value is not None else "inconclusive"
    close_out(ctx.conn, mid, verdict, {"watch_ratio": value, "views": sample, "reels": [{k: r[k] for k in ("asset", "hook", "views", "watch", "engage")} for r in rows],
                                       "tags": per_tag, **lift(rows)})
    score_tags(ctx.conn, app)
    return {"verdict": verdict, "watch_ratio": value, "views": sample}


def _ready(cfg: dict) -> dict:
    """A book listed with `ready: false` is in the pool's plan but has no 3:4 poster yet: it goes to `waiting_books`, out of `books`, so no card
    or render picks it (the poster is the owner's Codex job, REVIEW R87). Repo-relative paths (the committed mock tree) resolve against ROOT."""
    cfg = dict(cfg)
    for key in ("store_root", "stories", "claims_scan"):
        if cfg.get(key):
            cfg[key] = str(config.resolve_path(cfg[key]))
    if isinstance(cfg.get("tools"), dict):
        cfg["tools"] = {k: (str(config.resolve_path(v)) if v else v) for k, v in cfg["tools"].items()}
    if isinstance(cfg.get("music"), dict):
        music = dict(cfg["music"])
        for key in ("folder", "index"):
            if music.get(key):
                music[key] = str(config.resolve_path(music[key]))
        cfg["music"] = music
    cfg["waiting_books"] = [b for b in cfg["books"] if b.get("ready") is False]
    cfg["books"] = [b for b in cfg["books"] if b.get("ready") is not False]
    return cfg
