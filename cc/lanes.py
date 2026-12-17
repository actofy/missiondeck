"""The other organic lanes: one finished book chapter reused across channels. Each lane is a registered template plus gated,
idempotent job handlers; slots, slate, booking, checks and measuring are the reels track's own functions (cc/reels.py,
cc/checks.py), so the posting rules hold per channel everywhere. Models write text only; code checks and books.
    youtube.chapter  chapter 1 of each book as a normal YouTube video    pins.batch  Pinterest pins from Read Visually cards
    multiply.chapter one chapter into every active lane                  seo.page / aeo.page / web.sitemap  site changes, handed to a Claude session"""
import json
import math
import re
import statistics
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

from pydantic import BaseModel

from cc import agent, checks, coding_findings, config, db, jobs, links, measure, merge_watch, missions, reels, states, templates, tplset
from cc.missions import Card, Publish, Step
from cc.reels import STAGES
from cc.templates import Draft, Template

PROMPTS = {"long": "projects/demo/command-center/long-form.md", "pins": "projects/demo/command-center/pins.md",
           "web": "projects/demo/command-center/web-page.md"}
HELD = {"pins": "Pinterest is paused (owner 2026-10-31, core/rules/social-posting.md)"}
LIVE = ("written", "checked", "held", "booked")
LONG_CHECKS = ["AI-disclosure line in the description", "links only to demo domains, tagged watch link", "title 60 characters at most, description limit",
               "claims only from the facts list (claims scan)", "a local master of the chapter film, over a minute", "the book's 3:4 poster for the thumbnail",
               "posting limits: 3 a day, 3 h apart, same book 4 days", "no film posted twice"]
PIN_CHECKS = ["AI-disclosure line in the description", "link only to demo domains, with a ct= tag", "title 100 and description 500 characters at most",
              "claims only from the facts list (claims scan)", "posting limits: 3 a day, 3 h apart, same book 4 days", "no card pinned twice"]


class Mark(BaseModel):
    start_s: int
    label: str


class LongForm(BaseModel):
    book: str
    title: str
    description: str
    tags: list[str]
    chapters: list[Mark]


class LongBatch(BaseModel):
    videos: list[LongForm]


class Pin(BaseModel):
    book: str
    card: int
    title: str
    description: str


class PinBatch(BaseModel):
    pins: list[Pin]


class Section(BaseModel):
    heading: str
    body: list[str]
    bullets: list[str]


class Faq(BaseModel):
    question: str
    answer: str


class Source(BaseModel):
    label: str
    url: str
    note: str


class WebPage(BaseModel):
    title: str
    metaTitle: str
    metaDescription: str
    headline: str
    subheadline: str
    answerSummary: str
    sections: list[Section]
    faqs: list[Faq]
    relatedSlugs: list[str]
    sources: list[Source]


def lcfg(app: str) -> dict:
    cfg = dict(config.app_yaml(app, "lanes"))
    if isinstance(cfg.get("web"), dict) and cfg["web"].get("clone"):
        cfg["web"] = {**cfg["web"], "clone": str(config.resolve_path(cfg["web"]["clone"]))}
    return cfg


def _sched(app: str) -> dict:
    """The reels config with Pinterest's slots added, so reels.pick_slot and the slate functions serve every lane."""
    r = reels.rcfg(app)
    return {**r, "channels": {**r["channels"], "pinterest": lcfg(app)["pins"]["channel"]}}


def _on(app: str, lane: str, conn=None) -> dict:
    from cc import prefs
    active = prefs.lane_list(conn, app) if conn is not None else lcfg(app)["active"]
    if lane not in active:
        raise ValueError(f"the {lane} lane is off" + (f": {HELD[lane]}" if lane in HELD else " in Settings" if conn is not None else f" in apps/{app}.lanes.yaml"))
    return lcfg(app)[lane]


def _books(app: str, books: list[str]) -> list[str]:
    if not books:
        raise ValueError("name at least one book")
    if bad := [b for b in books if b not in {x["slug"] for x in reels.rcfg(app)["books"]}]:
        raise ValueError(f"books not eligible (need a finished film and a 3:4 poster): {', '.join(bad)}")
    return books


def _cap_of(app: str, channel: str, conn=None) -> int:
    from cc import prefs
    hard = prefs.limits(conn, app)["posts_per_platform_per_day"] if conn is not None else config.cfg()["limits"]["posts_per_platform_per_day"]
    return min(len(_sched(app)["channels"][channel]["slots"]), hard)


def _cap(app: str, channel: str, per_day: int, conn=None) -> None:
    cap = _cap_of(app, channel, conn)
    if not 1 <= per_day <= cap:
        raise ValueError(f"per_day must be 1 to {cap}: {channel} has {cap} usable daily slot(s)")


def _card(app: str, lane: str, d: Draft, parts: list[tuple[list[Step], list[Publish]]], *, result: str, checks_: list[str], days: int = 1,
          metric: str | None = None, lc: dict | None = None, locks: list[str] = [], lines: dict | None = None) -> Card:
    """One card from the lanes' steps: publishes added up per channel, measured and judged on the lane's own metric. `lines` (from
    reels.watch_lines) replaces the lane's default baseline, pass and stop lines and adds the target and basis."""
    sc, steps, counts = reels.rcfg(app)["scoring"], [], {}
    for s, pubs in parts:
        steps += s
        for p in pubs:
            counts[p.channel] = counts.get(p.channel, 0) + p.count
    base = d.baseline if d.baseline is not None else lc["baseline"] if lc else None
    nums = {"baseline": base, "success_at": d.success_at if d.success_at is not None else (lc or {}).get("success_at", round(base * sc["success_x"], 4) if base is not None else None),
            "kill_at": d.kill_at if d.kill_at is not None else (lc or {}).get("kill_at", round(base * sc["kill_x"], 4) if base is not None else None), **(lines or {})}
    last = date.fromisoformat(db.iso()[:10]) + timedelta(days=days - 1 + (lc or {}).get("decide_after_days", sc["decide_after_days"]))
    return Card(result=result, lane=lane, theme=d.theme, why=d.why, cites=d.cites, steps=steps, days=days, checks=checks_, lock_keys=list(locks),
                publishes=[Publish(channel=c, count=n) for c, n in counts.items()], target_metric=metric,
                min_sample=d.min_sample or (lc["min_views"] if lc else None), decide_on=d.decide_on or last.isoformat(), **nums)


def _tail(prefix: str, after: int = STAGES[-1] + 1) -> list[Step]:
    return [Step(type=f"{prefix}.measure", input={"when": "end", "after_hours": STAGES[0], "stage": 0}), Step(type=f"{prefix}.result", input={"when": "end", "after_hours": after})]


# ---- books' files (read only) ---------------------------------------------------------------------------------------------

def _meta(cfg: dict, slug: str) -> dict:
    root = Path(cfg["stories"]) / slug
    b = json.loads((root / "book.json").read_text())
    return {"root": root, "title": re.sub(r"^\d+\.\s*", "", b["title"]), "author": b.get("author"), "theme": cfg["theme_by_category"].get(b.get("category")), "short": slug.split("-", 1)[1]}


def _master(info: dict, ch: int) -> Path:
    """The chapter film on disk. A film that exists only as a published URL stops the mission: nothing is downloaded."""
    post = info["root"] / "film/03-post"
    pub = json.loads((post / f"published-ch{ch:02d}.json").read_text())
    film = post / pub["film"]
    if not film.is_file():
        raise jobs.PauseMission(f"{info['slug']} chapter {ch} has no local master ({pub['film']}); only the published playback_url "
                                f"({pub.get('playback_url', 'none')}) exists. Nothing is downloaded: put the master back on the drive.")
    return film


def _marks(vtt: Path, gap: float = 20.0) -> list[int]:
    """Chapter start times, in whole seconds: cue starts at least `gap` apart, the first at 0."""
    marks: list[int] = []
    for h, m, s in re.findall(r"(\d+):(\d+):([\d.]+) -->", vtt.read_text()):
        t = int(h) * 3600 + int(m) * 60 + float(s)
        if not marks or t - marks[-1] >= gap:
            marks.append(int(t))
    return [0, *marks[1:]]


def _pack(cfg: dict, slug: str) -> dict:
    """The newest Read Visually pack that has its images."""
    meta, root = _meta(cfg, slug), Path(cfg["stories"]) / slug / "read-visually"
    packs = sorted((p for p in root.glob("v*") if (p / "content.json").is_file() and any((p / "images").glob("*.png"))), key=lambda p: int(p.name[1:]))
    if not packs:
        raise ValueError(f"{slug} has no Read Visually pack with images")
    content = json.loads((packs[-1] / "content.json").read_text())
    return {**meta, "dir": packs[-1], "cards": content["cards"], "accent": content["palette"]["accent"]}


# ---- shared handler parts -----------------------------------------------------------------------------------------------

def _insert(ctx: jobs.Ctx, kind: str, rows: list[tuple[str | None, str, str, dict]]) -> None:
    """Assets for today's batch, ids `<mission>-d<day>-<n>`, as `written`; writing twice changes nothing."""
    mid, day = ctx.job["mission_id"], reels._day(ctx)
    for i, (theme, title, path, tags) in enumerate(rows):
        ctx.conn.execute("INSERT OR IGNORE INTO asset(id,app,kind,theme,mission_id,title,path,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?,'written',?)",
                         (f"{mid}-d{day}-{i}", ctx.job["app"], kind, theme, mid, title, path, json.dumps(tags), db.iso()))


def _book_lane(ctx: jobs.Ctx, kind: str, channel: str, entry) -> dict:
    """Book today's checked assets into the next free slots (the reels track's own planner, slate writer and scheduler call)."""
    from cc import prefs
    cfg, now = prefs.overlay_reels(ctx.conn, ctx.job["app"], _sched(ctx.job["app"])), reels._now()
    booked = reels._booked(ctx.conn, ctx.job["app"], cfg, now)
    hard = prefs.limits(ctx.conn, ctx.job["app"])
    plan = [reels.plan_slot(booked, cfg, [channel], json.loads(a["tags"])["spec"]["book"], kind, a["id"], now, entry(cfg, a), hard) for a in reels._assets(ctx, "checked")]
    if ctx.dry_run:
        return reels.dry_booking(cfg, plan)
    return {"booked": len(plan), "ids": reels.commit(ctx, cfg, plan, [channel])} if plan else {"booked": 0}


def _numbers(conn, app: str, mid: str, kind: str) -> list[dict]:
    """One row per post of the mission's assets of `kind`: its latest platform numbers and its length."""
    out = []
    for r in conn.execute("SELECT p.id pid, a.tags FROM post p JOIN asset a ON a.id=p.asset_id WHERE p.app=? AND a.kind=? AND a.mission_id=?", (app, kind, mid)):
        m = {x["metric"]: x["value"] for x in conn.execute("SELECT metric, value FROM metric_daily WHERE app=? AND dim=? ORDER BY day", (app, f"post:{r['pid']}"))}
        out.append({**m, "length_s": json.loads(r["tags"]).get("length_s")})
    return out


def _long_value(rows: list[dict]) -> tuple[float, str, int]:
    """Average view duration over length where the platform gave it, else views; and the views."""
    views = int(sum(r.get("views", 0) for r in rows))
    shares = [r["avg_watch_time_ms"] / 1000 / r["length_s"] for r in rows if r.get("avg_watch_time_ms") is not None and r["length_s"]]
    return (statistics.median(shares), "view_fraction", views) if shares else (views, "views", views)


def _pin_value(rows: list[dict]) -> tuple[float, str, int]:
    """Saves and outbound clicks per view, where the platform numbers exist."""
    views = int(sum(r.get("views", 0) for r in rows))
    acts = sum(r.get("saves", 0) + r.get("clicks", 0) for r in rows)
    return (acts / views, "save_rate", views) if views else (0, "views", 0)


def _lane_result(ctx: jobs.Ctx, kind: str, lane: str, value_of) -> dict:
    if (early := reels.ready_or_wait(ctx)) is not None:
        return early
    value, unit, views = value_of(_numbers(ctx.conn, ctx.job["app"], ctx.job["mission_id"], kind))
    verdict = missions.judge(ctx.conn, ctx.job["mission_id"], value, views) if unit == lcfg(ctx.job["app"])[lane]["metric"] else "inconclusive"
    reels.close_out(ctx.conn, ctx.job["mission_id"], verdict, {"metric": unit, "value": value, "views": views})
    return {"verdict": verdict, "metric": unit, "value": value, "views": views}


for _lane in ("longform", "pins"):
    jobs.handler(f"{_lane}.measure", gated=True)(reels.measure)  # it reads every post of the mission, whatever the channel
for _step in ("longform.measure", "longform.result", "pins.measure", "pins.result", "multiply.result"):
    missions.END_CLOCK[_step] = reels.last_post_at  # like the reels' end steps: hours after the last post, not after the booking


# ---- youtube.chapter ---------------------------------------------------------------------------------------------------

def _long_parts(books: list[str], chapter: int, per_day: int) -> tuple[list[Step], list[Publish]]:
    return ([Step(type="longform.write", input={"books": books, "chapter": chapter, "per_day": per_day}), Step(type="longform.check"),
             Step(type="longform.book", input={"channels": ["youtube"], "count": per_day}, publishes=True)], [Publish(channel="youtube", count=per_day)])


def _youtube_card(conn, app: str, d: Draft) -> Card:
    lc = _on(app, "youtube", conn)
    books, per_day = _books(app, d.books), d.per_day or lc["per_day"]
    _cap(app, "youtube", per_day, conn)
    return _card(app, "youtube", d, [_long_parts(books, lc["chapter"], per_day), (_tail("longform"), [])], result=f"Chapter {lc['chapter']} of {len(books)} book(s) as normal YouTube videos, "
                 f"{per_day} a day", checks_=LONG_CHECKS, days=math.ceil(len(books) / per_day), metric=f"youtube.{lc['metric']}", lc=lc, locks=["longform:youtube"],
                 lines=reels.watch_lines(conn, app, "youtube", lc["min_s"], lc["max_s"], lc["baseline"], d))


templates.register(Template(
    "youtube.chapter", "Chapter 1 of each listed book, as a normal YouTube video with chapters and a tagged watch link. The film already exists; a model writes the text.",
    "Writing the titles and descriptions, checking them, booking each video on YouTube inside the posting limits, reading its numbers for 7 days, and the result card. Nothing else.",
    ("books", "per_day", "theme", "baseline", "min_sample", "success_at", "kill_at", "decide_on"), _youtube_card))


@jobs.handler("longform.write", gated=True)
def long_write(ctx: jobs.Ctx) -> dict:
    app, inp, day = ctx.job["app"], ctx.input, reels._day(ctx)
    cfg, n, ch = reels.rcfg(app), inp["per_day"], inp["chapter"]
    slugs = inp["books"][(day - 1) * n:day * n]
    if not slugs or len(reels._assets(ctx, *LIVE)) >= len(slugs):
        return {"written": 0, "note": "nothing to write"}
    found = {s: reels.book_info(cfg, s) for s in slugs}
    films, metas = {s: _master(i, ch) for s, i in found.items()}, {s: _meta(cfg, s) for s in slugs}
    marks = {s: _marks(films[s].with_suffix(".vtt")) for s in slugs}
    brief = {"day": day, "videos": [{"book": s, "title": metas[s]["title"], "author": metas[s]["author"], "theme": i["theme"], "chapter": ch, "chapter_title": i["chapters"][ch],
                                     "transcript": " ".join(l for l in films[s].with_suffix(".vtt").read_text().splitlines() if l and "-->" not in l and l != "WEBVTT"),
                                     "chapter_starts_s": marks[s]} for s, i in found.items()],
             "allowed_claims": cfg["allowed_claims"] + checks.facts_allowed(ctx.conn, app), "ai_line": cfg["ai_line"], "banned": cfg["banned"]}
    if ctx.dry_run:
        return {"would_call": PROMPTS["long"], "role": "worker", "brief": brief}
    got = {v.book: v for v in reels.ask(ctx.conn, app, ctx.job["mission_id"], brief, PROMPTS["long"], LongBatch).parsed.videos}
    if set(got) != set(slugs):
        raise ValueError(f"the model wrote videos for {sorted(got)}, the brief asked for {sorted(slugs)}")
    rows = []
    for s in slugs:
        v = got[s]
        if len(v.chapters) < 3 or v.chapters[0].start_s != 0 or any(m.start_s not in marks[s] for m in v.chapters):
            raise ValueError(f"{s}: chapters must be at least three, start at 0:00 and use the offered start times")
        lines = "\n".join(f"{m.start_s // 60}:{m.start_s % 60:02d} {m.label}" for m in sorted(v.chapters, key=lambda m: m.start_s))
        aid = f"{ctx.job['mission_id']}-d{day}-{len(rows)}"
        link = reels.link_for(cfg, "youtube", metas[s]["short"], aid)
        text = f"{v.description.strip()}\n\n{lines}\n\n{(cfg.get('link_lines') or {}).get('book', '')}{link}"
        text += "" if cfg["ai_line"].lower() in text.lower() else f"\n\n{cfg['ai_line']}"
        rows.append((found[s]["theme"], v.title, str(films[s]),
                     {"spec": {"book": s, "chapter": ch, "format": "long", "hook_text": v.title, "title": v.title, "description": text, "tags": v.tags},
                      "poster3": str(found[s]["poster3"]), "length_s": round(checks.probe(films[s])["duration"], 2), "sha": checks.file_sha(films[s])}))
    _insert(ctx, "longform", rows)
    return {"written": len(rows)}


def _check_long(conn, app: str, cfg: dict, a) -> list[str]:
    t, y = json.loads(a["tags"]), lcfg(app)["youtube"]
    spec, why = t["spec"], checks.media_ok(a["path"], y["min_s"], y["max_s"])
    why += [] if Path(t["poster3"]).is_file() and "3x4" in Path(t["poster3"]).parts else [f"no 3:4 poster at {t['poster3']}"]
    why += checks.caption_ok("youtube", spec["description"], spec["title"], cfg["ai_line"], cfg["domains"], cfg["banned"])
    why += [f"tags are {len(','.join(spec['tags']))} characters, limit {y['tags_max_chars']}"] if len(",".join(spec["tags"])) > y["tags_max_chars"] else []
    why += checks.claims_ok([spec["title"], spec["description"]], cfg["allowed_claims"] + checks.facts_allowed(conn, app), cfg["claims_scan"],
                            config.ROOT / cfg["render_dir"] / a["mission_id"] / "claims")
    return why + checks.not_reupload(conn, app, a["id"], "longform")


@jobs.handler("longform.check", gated=True)
def long_check(ctx: jobs.Ctx) -> dict:
    app, cfg = ctx.job["app"], reels.rcfg(ctx.job["app"])
    return reels.run_checks(ctx, lambda a: _check_long(ctx.conn, app, cfg, a), "video", "written", "checked")


def _long_entry(cfg: dict, a):
    t, s = json.loads(a["tags"]), json.loads(a["tags"])["spec"]

    def build(rel: str, when):
        d = Path(cfg["store_root"]) / rel
        return ({"id": a["id"], "when": when.isoformat(timespec="seconds"), "media": [f"{rel}/{a['id']}.mp4"],
                 "labels": {"format": "video", "book": s["book"], "asset": "chapter film (long-form)", "poster": "book poster, 3:4 crop as thumbnail",
                            "approval": f"mission {a['mission_id']} (owner yes)"},
                 "channels": {"youtube": {"caption": s["description"], "title": s["title"], "thumbnail": f"{rel}/thumb.jpg", "tags": s["tags"]}}},
                [{"from": a["path"], "to": str(d / f"{a['id']}.mp4")}, {"jpg_of": t["poster3"], "to": str(d / "thumb.jpg")}])
    return build


@jobs.handler("longform.book", gated=True)
def long_book(ctx: jobs.Ctx) -> dict:
    return _book_lane(ctx, "long", "youtube", _long_entry)


@jobs.handler("longform.result", gated=True)
def long_result(ctx: jobs.Ctx) -> dict:
    return _lane_result(ctx, "longform", "youtube", _long_value)


# ---- what the planner is shown ----------------------------------------------------------------------------------------

def _ranges(nums) -> str:
    """[1,2,3,4,6] -> "1-4,6"."""
    out, run = [], []
    for n in sorted(nums):
        if run and n != run[-1] + 1:
            out.append(run)
            run = []
        run.append(n)
    out += [run] if run else []
    return ",".join(str(r[0]) if len(r) == 1 else f"{r[0]}-{r[-1]}" for r in out)


def planner_view(conn, app: str) -> dict:
    """The lanes that are on and the books eligible now, compact, for the CEO snapshot. Uses the same checks the cards use:
    `active` and HELD for lanes, reels.rcfg books and reels.book_info for eligibility, _cap_of for the daily limit."""
    from cc import prefs
    lc, rc = lcfg(app), reels.rcfg(app)
    active = prefs.lane_list(conn, app)
    on = [l for l in active if l in ("reels", "youtube", "web")]
    rows = {"reels": lambda: {"posts": "short reels cut from a chapter film", "where": list(rc["channels"]), "default": rc["default_channels"],
                              "per_day_max": min(_cap_of(app, c, conn) for c in rc["default_channels"]), "judged": f"reels.watch_ratio on {rc['judged_channel']}"},
            "youtube": lambda: {"posts": f"chapter {lc['youtube']['chapter']} as a normal YouTube video", "where": ["youtube"], "per_day": lc["youtube"]["per_day"],
                                "per_day_max": _cap_of(app, "youtube", conn), "judged": f"youtube.{lc['youtube']['metric']}"},
            "web": lambda: {"posts": "a site page per chapter, opened as a PR", "where": ["web"], "judged": f"{lc['web']['metric']} (not collected yet)"}}
    last = {r["book"]: r["m"][:10] for r in conn.execute(  # the view keys books by their 3-digit number, imported and own posts alike
        "SELECT book, MAX(posted_at) m FROM post_result WHERE app=? AND posted_at IS NOT NULL AND posted_at<=? AND book IS NOT NULL GROUP BY book", (app, db.iso()))}
    books = []
    for b in rc["books"]:
        try:
            info, meta = reels.book_info(rc, b["slug"]), _meta(rc, b["slug"])
        except (OSError, ValueError, KeyError, StopIteration):
            continue  # no finished film or poster: not eligible
        books.append({"id": b["slug"], "title": meta["title"], "theme": info["theme"], "chapters": _ranges(info["chapters"]),
                      **({"last_post": last[b["slug"][:3]]} if b["slug"][:3] in last else {})})
    return {"lanes": [{"id": l, **rows[l]()} for l in on],
            "lanes_off": {l: ("You switched it off." if l in lc["active"] else HELD.get(l, "off").split(" (")[0])
                          for l in prefs.known_lanes(app) if l not in active},
            "books": books}


# ---- pins.batch --------------------------------------------------------------------------------------------------------

def _pin_parts(books: list[str], per_day: int) -> tuple[list[Step], list[Publish]]:
    return ([Step(type="pins.write", input={"books": books, "per_day": per_day}), Step(type="pins.check"),
             Step(type="pins.book", input={"channels": ["pinterest"], "count": per_day}, publishes=True)], [Publish(channel="pinterest", count=per_day)])


def _pins_card(conn, app: str, d: Draft) -> Card:
    lc = _on(app, "pins", conn)
    per_day = d.per_day or lc["per_day"]
    if not d.books or per_day > len(d.books):
        raise ValueError("pins.batch needs a book for each pin of a day: the same-book gap would push a second pin of one book out by days")
    _cap(app, "pinterest", per_day, conn)
    cfg = reels.rcfg(app)
    for slug in d.books:
        if (need := math.ceil(per_day * d.days / len(d.books))) > len(_pack(cfg, slug)["cards"]):
            raise ValueError(f"{slug} has fewer than {need} Read Visually cards")
        if _meta(cfg, slug)["theme"] not in lc["boards"]:
            raise ValueError(f"{slug}: no Pinterest board for its theme")
    return _card(app, "pins", d, [_pin_parts(d.books, per_day), (_tail("pins"), [])], result=f"{per_day} pin(s) a day for {d.days} day(s) from {len(d.books)} book(s)'s Read Visually cards",
                 checks_=PIN_CHECKS, days=d.days, metric=f"pins.{lc['metric']}", lc=lc, locks=["pins:pinterest"])


templates.register(Template(
    "pins.batch", "Pinterest pins from a book's Read Visually cards: a model writes each pin's title and description, code picks the board and the tagged link.",
    "Writing, checking and booking the pins on Pinterest inside the posting limits, reading saves and views for 7 days, and the result card. Nothing else.",
    ("books", "per_day", "days", "theme", "baseline", "min_sample", "success_at", "kill_at", "decide_on"), _pins_card))


@jobs.handler("pins.write", gated=True)
def pins_write(ctx: jobs.Ctx) -> dict:
    app, inp, day = ctx.job["app"], ctx.input, reels._day(ctx)
    cfg, lc, n = reels.rcfg(app), lcfg(app)["pins"], inp["per_day"]
    if len(reels._assets(ctx, *LIVE)) >= n:
        return {"written": 0, "note": "already written"}
    used = {(t["book"], t["chapter"]) for r in ctx.conn.execute("SELECT tags FROM asset WHERE app=? AND kind='pin' AND status IN ('written','checked','booked','posted')", (app,))
            for t in [json.loads(r["tags"])["spec"]]}
    picks = []
    for i in range(n):
        slug = inp["books"][((day - 1) * n + i) % len(inp["books"])]
        pack = _pack(cfg, slug)
        card = next((c for c in pack["cards"] if (slug, c["order"]) not in used), None)
        if card is None:
            raise ValueError(f"{slug}: every Read Visually card is already pinned")
        used.add((slug, card["order"]))
        picks.append((slug, pack, card))
    brief = {"day": day, "pins": [{"book": s, "book_title": p["title"], "author": p["author"], "card": c["order"], "chip": c["chip"], "headline": c["headline"], "sub": c["sub"],
                                   "explanation": c["explanation"], "action": c.get("action", {}).get("text")} for s, p, c in picks],
             "allowed_claims": cfg["allowed_claims"] + checks.facts_allowed(ctx.conn, app), "ai_line": cfg["ai_line"], "banned": cfg["banned"]}
    if ctx.dry_run:
        return {"would_call": PROMPTS["pins"], "role": "worker", "brief": brief}
    got = {(p.book, p.card): p for p in reels.ask(ctx.conn, app, ctx.job["mission_id"], brief, PROMPTS["pins"], PinBatch).parsed.pins}
    if set(got) != {(s, c["order"]) for s, _, c in picks}:
        raise ValueError("the model's pins are not the cards the brief asked for")
    rows = []
    for slug, pack, card in picks:
        p, token = got[(slug, card["order"])], f"{pack['short']}-{card['order']:02d}"
        text = p.description.strip() + ("" if cfg["ai_line"].lower() in p.description.lower() else f" {cfg['ai_line']}")
        file = pack["dir"] / card["file"]
        rows.append((pack["theme"], p.title, str(file), {"spec": {"book": slug, "chapter": card["order"], "format": "pin", "hook_text": card["headline"], "title": p.title, "description": text,
                                                              "board": lc["boards"][pack["theme"]], "link": lc["link"].format(slug=pack["short"], pin=token), "dominant_color": pack["accent"]},
                                                         "sha": checks.file_sha(file)}))
    _insert(ctx, "pin", rows)
    return {"written": len(rows)}


def _check_pin(conn, app: str, cfg: dict, a) -> list[str]:
    spec = json.loads(a["tags"])["spec"]
    why = [] if Path(a["path"]).is_file() else [f"file missing: {a['path']}"]
    why += checks.caption_ok("pinterest", spec["description"], spec["title"], cfg["ai_line"], cfg["domains"], cfg["banned"])
    why += [] if urlparse(spec["link"]).hostname in cfg["domains"] and "ct=" in spec["link"] else [f"pin link {spec['link']} is not a tagged example.com link"]
    why += checks.claims_ok([spec["title"], spec["description"]], cfg["allowed_claims"] + checks.facts_allowed(conn, app), cfg["claims_scan"],
                            config.ROOT / cfg["render_dir"] / a["mission_id"] / "claims")
    return why + checks.not_reupload(conn, app, a["id"], "pin")


@jobs.handler("pins.check", gated=True)
def pins_check(ctx: jobs.Ctx) -> dict:
    app, cfg = ctx.job["app"], reels.rcfg(ctx.job["app"])
    return reels.run_checks(ctx, lambda a: _check_pin(ctx.conn, app, cfg, a), "pin", "written", "checked")


def _pin_entry(cfg: dict, a):
    s = json.loads(a["tags"])["spec"]

    def build(rel: str, when):
        return ({"id": a["id"], "when": when.isoformat(timespec="seconds"), "media": [f"{rel}/{a['id']}.png"],
                 "labels": {"format": "pin (Read Visually card)", "book": s["book"], "approval": f"mission {a['mission_id']} (owner yes)"},
                 "channels": {"pinterest": {"caption": s["description"], "title": s["title"], "link": s["link"], "board": s["board"], "dominant_color": s["dominant_color"]}}},
                [{"from": a["path"], "to": str(Path(cfg["store_root"]) / rel / f"{a['id']}.png")}])
    return build


@jobs.handler("pins.book", gated=True)
def pins_book(ctx: jobs.Ctx) -> dict:
    return _book_lane(ctx, "pin", "pinterest", _pin_entry)


@jobs.handler("pins.result", gated=True)
def pins_result(ctx: jobs.Ctx) -> dict:
    return _lane_result(ctx, "pin", "pins", _pin_value)


# ---- site pages: seo.page, aeo.page, web.sitemap ------------------------------------------------------------------------

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _page_card(kind: str):
    def build(conn, app: str, d: Draft) -> Card:
        _on(app, "web", conn)
        slug = d.page_key or _slug(d.title)
        if not d.keywords:
            raise ValueError("a page needs the searches or questions it answers, as keywords")
        steps = [Step(type="web.write", input={"kind": kind, "slug": slug, "topic": d.title, "queries": d.keywords, "book": d.books[0] if d.books else None}),
                 Step(type="web.handoff", input={"task": "page", "slug": slug}), Step(type="web.result", input={"when": "end", "after_hours": 1})]
        return _card(app, kind, d, [(steps, [Publish(channel="web", count=1)])], result=f"One {kind.upper()} page, /learn/{slug}, as an open pull request", checks_=WEB_CHECKS,
                     metric=f"web.{lcfg(app)['web']['metric']}", lc=lcfg(app)["web"])
    return build


WEB_CHECKS = ["the site's own gates: lint, types, tests, build, content check", "claims scan of the built page", "the owner merges: nothing goes live from here"]
for _kind, _what in (("seo", "an answer page for a searched question"), ("aeo", "a question-and-answer page written to be quoted by AI assistants")):
    templates.register(Template(f"{_kind}.page", f"A /learn guide on the website: {_what}. A model writes the entry; a Claude session opens the pull request.",
                                "Writing the page entry and a handoff brief. A Claude session then builds it and opens the PR (the owner merges). Nothing is published from here.",
                                ("title", "page_key", "keywords", "books", "theme"), _page_card(_kind)))


def _open_page_card(conn, app: str, url: str) -> str | None:
    """The id of a waiting, approved, running or paused web card that already writes or rewrites this page, or None."""
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    for r in conn.execute("SELECT id, status, card FROM mission WHERE app=? AND lane IN ('seo','aeo') AND status IN ('waiting','approved','running','paused') ORDER BY created_at, id", (app,)):
        step = next((x for x in json.loads(r["card"]).get("steps") or [] if x.get("type") == "web.write"), None)
        i = (step or {}).get("input") or {}
        if step and (i.get("url") == url or i.get("slug") == tail):
            return f"{r['id']} ({r['status']})"
    return None


def _refresh_card(conn, app: str, d: Draft) -> Card:
    """A rewrite of one page of ours for one question. `page_key` is the page's address; the first keyword is the question's search (its slug names the brief)."""
    wc = _on(app, "web", conn)
    if not d.page_key or not d.keywords:
        raise ValueError("a refresh needs the address of the page and the searches or questions it answers, as keywords")
    if open_ := _open_page_card(conn, app, d.page_key):
        raise ValueError(f"A card for this page is already open: {open_}.")
    slug = _slug(d.keywords[0])
    steps = [Step(type="web.write", input={"kind": "refresh", "slug": slug, "url": d.page_key, "topic": d.title, "queries": d.keywords, "book": None}),
             Step(type="web.handoff", input={"task": "refresh", "slug": slug}), Step(type="web.result", input={"when": "end", "after_hours": 1})]
    return _card(app, "seo", d, [(steps, [Publish(channel="web", count=1)])], result=f"A rewrite of {urlparse(d.page_key).path or d.page_key}, as an open pull request", checks_=WEB_CHECKS,
                 metric=f"web.{wc['metric']}", lc=wc)


templates.register(Template("refresh.page", "A rewrite of one page already live on the website, for one question: add what the page lacks. A Claude session opens the pull request.",
                            "A brief with the page's stored faults and what the AI engines say, then a Claude session rewrites the page and opens the PR (the owner merges). Nothing is published from here.",
                            ("title", "page_key", "keywords"), _refresh_card))


def _sitemap_card(conn, app: str, d: Draft) -> Card:
    wc = _on(app, "web", conn)
    return _card(app, "seo", d, [([Step(type="web.handoff", input={"task": "sitemap"}), Step(type="web.result", input={"when": "end", "after_hours": 1})], [Publish(channel="web", count=1)])],
                 result="Check /watch sitemap coverage and open a pull request for any missing indexable pages", checks_=WEB_CHECKS, metric=f"web.{wc['metric']}", lc=wc)


templates.register(Template("web.sitemap", "Check the /watch hub and title pages against the site's indexing policy. Fix confirmed sitemap omissions.",
                            "A handoff brief for a Claude session that opens the pull request. Nothing is published from here.", (), _sitemap_card))


def _guides(wc: dict) -> list[str]:
    return re.findall(r'^    slug: "([^"]+)"', (Path(wc["clone"]) / wc["content_file"]).read_text(), re.M)


@jobs.handler("web.write", gated=True)
def web_write(ctx: jobs.Ctx) -> dict:
    app, inp, mid = ctx.job["app"], ctx.input, ctx.job["mission_id"]
    wc = lcfg(app)["web"]
    out = config.ROOT / wc["data_dir"] / mid / f"{inp['slug']}.json"
    if out.is_file():
        return {"entry": str(out), "note": "already written"}
    if inp["kind"] == "refresh":
        from cc import search  # not at the top: cc.search imports this module
        facts = {**search.refresh_facts(ctx.conn, app, inp["slug"], inp["url"]), "queries": inp["queries"]}
        from cc.card_brief import writer_context
        facts["task_brief"] = writer_context(ctx.task_brief)
        if ctx.dry_run:
            return {"would_write": str(out), "brief": facts}
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(facts, indent=2, ensure_ascii=False) + "\n")
        return {"entry": str(out)}
    guides, today = _guides(wc), db.iso()[:10]
    if inp["slug"] in guides:
        raise ValueError(f"/learn/{inp['slug']} already exists")
    brief = {"kind": inp["kind"], "topic": inp["topic"], "queries": inp["queries"], "slug": inp["slug"], "existing_slugs": guides,
             "book": {k: _meta(reels.rcfg(app), inp["book"])[k] for k in ("title", "author", "theme")} if inp.get("book") else None}
    if ctx.dry_run:
        return {"would_call": PROMPTS["web"], "role": "worker", "brief": brief}
    page = reels.ask(ctx.conn, app, mid, brief, PROMPTS["web"], WebPage).parsed
    if len(page.faqs) < 3 or not page.sources:
        raise ValueError("a page needs at least three questions with answers and one source")
    entry = {"slug": inp["slug"], **page.model_dump(exclude={"relatedSlugs"}), "datePublished": today, "dateModified": today,
             **({"bookSlug": inp["book"].split("-", 1)[1]} if inp.get("book") else {}), "relatedSlugs": [s for s in page.relatedSlugs if s in guides]}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(entry, indent=2, ensure_ascii=False) + "\n")
    return {"entry": str(out)}


def _texts(value) -> list[str]:
    return [value] if isinstance(value, str) else [t for v in (value.values() if isinstance(value, dict) else value if isinstance(value, list) else []) for t in _texts(v)]


def _brief_for(mid: str, task: str, entry: Path, wc: dict, cfg: dict, allowed: list[str], *, automated: bool = False) -> tuple[str, str]:
    """The handoff text and the branch, for a page entry or for the sitemap change."""
    allow = Path(cfg["claims_scan"]).parent / "allowlist.tsv"
    content_gate = ("`node scripts/check-content.mjs` (0 fails)" if automated and task == "sitemap"
                    else "`node scripts/check-content.mjs --report` (0 fails, then `git checkout -- docs/voice-report.json`)")
    gates = (f"   - `npm run lint`\n   - `npx tsc --noEmit`\n   - `npm test`\n   - `npm run build`\n   - {content_gate}\n"
             f"   - Claims scan of the built site: `python3 \"{cfg['claims_scan']}\" scan --surface web --label web-html-article --root \"$W/.next/server/app\" --allow \"{allow}\" "
             "--exclude \"node_modules,.git,docs/,tests/,build/,.nft.json,.rsc,.segment\" --out <new scratch folder>` = 0 blockers, 0 failed")
    if task == "sitemap":
        branch = "seo/sitemap-watch-pages"
        change = (f"## The change\nCompare the /watch hub and the routes from `getAllWatchSlugs()` with `{wc['sitemap_file']}`. "
                  "Check route metadata, HTTP robots headers, canonical URLs and the site's existing indexing tests. "
                  "Add only missing, self-canonical, indexable URLs using real content dates for lastModified. "
                  "Preserve intentional noindex exclusions and keep llms.txt consistent with the site contract. "
                  "If coverage is already correct, report the evidence and stop. A change to indexing policy needs separate scope. "
                  "Add regression coverage for any change without weakening the SEO guards.\n")
        pr = "Title: add the /watch pages to the sitemap."
    elif task == "refresh":
        facts = json.loads(entry.read_text())
        slug = facts["url"].rstrip("/").rsplit("/", 1)[-1]
        branch = f"article/refresh-{slug}"
        engines = "\n".join(f"- {e['engine']}: named us in {e['named']} of {e['asked']} answers; named instead: {', '.join(e['competitors']) or 'no other app'}; cited: {', '.join(e['cited']) or 'nothing'}"
                            for e in facts["engines"]) or "- no stored answers"
        c = facts["counts"]
        change = (f"## The change\nRewrite the existing page {facts['url']} (title now: \"{facts['title']}\"; its entry is the one with slug `{slug}` in `geoIntentPages` in `{wc['content_file']}`) so it answers this question better: "
                  f"{facts['question']} (close variants: {'; '.join(facts['queries'])}).\n\n"
                  f"Stored faults of the page (from our crawl): {'; '.join(facts['issues']) or 'none listed'}.\n"
                  f"Its numbers now: {c['words']} words, direct answer first: {'yes' if c['answer_first'] else 'no'}, statistics with a source: {c['statistics']}, quotations: {c['quotes']}, sources: {c['sources']}, "
                  f"markup: {', '.join(c['schema']) or 'none'}, last modified: {c['updated'] or 'unknown'}.\n\n"
                  f"What the AI engines said when asked (stored answers, who is named and cited instead of us):\n{engines}\n\n"
                  "Do this and nothing else:\n- Keep the URL, the slug and everything on the page that is already right.\n- Add a direct answer near the top if the page has none.\n"
                  "- Add at least two statistics, each with a linked source, and one quotation with a named source. All real and checkable: open every source, never invent a figure, quote or source; the site's own fact-check rules apply "
                  f"(write the evidence bundle and `growth/seo/factcheck/{slug}.md` first, RULES.md section 2).\n"
                  "- Add the missing Article or FAQ markup the faults above list.\n- Update `dateModified` to today. Change nothing else, and do not touch `datePublished`.\n")
        pr = f"Title: refresh /learn/{slug}. Body starts \"Opened by the demo-article-drafts routine\": the question, what changed and why, sources with access dates, gates, what the AI did. Commit only the entry and any images."
    else:
        page = json.loads(entry.read_text())
        flagged = checks.claims_ok(_texts(page), allowed, cfg["claims_scan"], config.handoffs_dir() / mid)
        branch = f"article/{page['slug']}"
        change = (f"## The change\nAdd the entry in `{entry}` (JSON; its keys are valid TypeScript) to the end of `geoIntentPages` in `{wc['content_file']}`, in the shape of the latest merged guide. "
                  "A model wrote it: check every statement against a source you can open before it ships, and write the evidence bundle and factcheck file first "
                  f"(`growth/seo/factcheck/{page['slug']}.md`, RULES.md section 2); fix or cut anything unsupported. Images: WebP at most 800 px with alt text; pack art only from `stories/<NNN-title>/read-visually/v1/`.\n"
                  f"Pre-check by code, claims scan of the entry's text: {'clean' if not flagged else '; '.join(flagged)}\n")
        pr = "Body starts \"Opened by the demo-article-drafts routine\": query, evidence, rubric, sources with access dates, gates, what the AI did. Commit only the entry, images, asset and campaign row."
    protected = ("Preserve existing guard tests and scripts. Add regression tests for the changed behavior." if task == "sitemap"
                 else "Leave scripts/, tests/ and docs/*.json unchanged.")
    if automated and task == "sitemap":
        return (f"# Handoff {mid}\n\nWork in the current task worktree. The worker handles git and opens the draft PR.\n\n"
                f"{change}\n## Verification\n{protected}\nUse the current worktree for $W.\n{gates}\n"), branch
    return (f"# Handoff {mid}: {branch}\n\nNeeds a Claude session. Nothing here is merged or deployed by the Command Center. Stop at the open pull request and wait for the owner's \"merge\".\n\n"
            f"`W=\"{wc['clone']}\"` is the only clone articles are written in (never the ops-hq copy). Rules: `growth/seo/articles/RULES.md` (sections 1, 2, 4, 6, 7) and `docs/content-rules.md` in W.\n\n{change}\n"
            f"## Steps\n1. `cd \"$W\" && git switch main && git fetch origin && git pull --ff-only` (`npm ci` if `node_modules` is missing).\n2. `git switch -C {branch} origin/main`\n3. Make the change above.\n"
            f"4. {protected} All gates must pass.\n{gates}\n5. Commit, push, `gh pr create` (not a draft). {pr}\n6. Report: the PR link, gate results, what is left for the owner.\n\n{coding_findings.REPORT_INSTRUCTIONS}\n"), branch


@jobs.handler("web.handoff", gated=True)
def web_handoff(ctx: jobs.Ctx) -> dict:
    app, mid = ctx.job["app"], ctx.job["mission_id"]
    wc, cfg = lcfg(app)["web"], reels.rcfg(app)
    path = config.handoffs_dir() / f"{mid}.md"
    if ctx.dry_run:
        return {"would_write": str(path)}
    if path.is_file():  # the owner's go after the pause: the session has been
        return {"handoff": str(path)}
    entry = config.ROOT / wc["data_dir"] / mid / f"{ctx.input.get('slug')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    row = ctx.conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()
    automated = bool(row and row["card"] and any(s.get("type") == tplset.AGENT_STEP for s in json.loads(row["card"]).get("steps") or []))
    path.write_text(_brief_for(mid, ctx.input["task"], entry, wc, cfg, cfg["allowed_claims"] + checks.facts_allowed(ctx.conn, app), automated=automated)[0])
    if automated:
        return {"handoff": str(path), "summary": "Brief written for the agent worker"}
    raise jobs.PauseMission(states.make("handoff", str(path)))


WEB_RECEIPT = states.make("evidence", "Record the completed web change, its passing checks and pull request URL.")


def record_web_delivery(conn, mid: str, summary: str, reference: str) -> dict:
    """Attest to the PR a manual web handoff promised; never treat a generated brief as the deliverable."""
    summary, reference = summary.strip(), reference.strip()
    try:
        reference = links.canonical_pr(links.https_ref(reference, allow_query=True, check_secrets=False))
    except ValueError:
        reference = None
    if not reference:
        raise ValueError("Enter the pull request's link for the completed web change: https://github.com/<owner>/<repo>/pull/<number>.")
    if not 3 <= len(summary) <= 2000:
        raise ValueError("Describe the completed change and its passing checks (up to 2000 characters).")
    with db.tx(conn):
        m=conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()
        if not m:
            raise KeyError(mid)
        if other := agent.recorded_prs(conn, exclude=mid).get(reference.lower()):
            raise ValueError(f"That pull request is already recorded on card {other}.")
        j=conn.execute("SELECT id FROM job WHERE mission_id=? AND type='web.result' AND status='paused' AND error=?", (mid,WEB_RECEIPT)).fetchone()
        if not j or m["status"]!="paused" or m["pause_reason"]!=WEB_RECEIPT or m["approved_sig"]!=missions.card_sig(json.loads(m["card"])):
            raise ValueError("This task is not waiting for a manual web delivery receipt.")
        rec={"summary":config.redact(summary),"reference":reference,"at":db.iso(),"source":"operator"}
        db.set_fact(conn,m["app"],f"delivery:{mid}","web",rec,rec["at"],"owner")
        conn.execute("UPDATE job SET status='queued',error=NULL,run_after=?,updated_at=? WHERE id=?", (rec["at"],rec["at"],j["id"]))
        conn.execute("UPDATE mission SET status='running',pause_reason=NULL,updated_at=? WHERE id=?", (rec["at"],mid))
        from cc import ledger
        ledger.emit(conn,mid,"you","Operator recorded the delivered web change and checks",data=rec)
    return {"id":mid,"status":"running"}


@jobs.handler("web.result", gated=True)
def web_result(ctx: jobs.Ctx) -> dict:
    path = config.handoffs_dir() / f"{ctx.job['mission_id']}.md"
    if not ctx.dry_run:
        from cc import search  # search imports this module, so it is loaded late
        mid, app = ctx.job["mission_id"], ctx.job["app"]
        row = ctx.conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()
        card = json.loads(row["card"]) if row else {}
        delivery = db.fact_at(ctx.conn, app, f"delivery:{mid}", "web")
        if (proof := merge_watch.proof(ctx.conn, mid)) and proof.get("checks_passed"):
            delivery = {"reference": proof["pr_url"], "at": proof["done_at"],
                        "source": "adopted pull request" if proof.get("adopted") else "reviewed agent pull request", "summary": proof.get("check_command") or "Repository checks passed"}
        if not delivery:
            raise jobs.PauseMission(WEB_RECEIPT)
        live = measure.go_live(delivery.get("reference"), delivery["at"])  # R29: an unmerged PR is not delivered; read at live + 28 days
        if live.get("closed"):
            raise agent.Look(f"pull request closed without merge: {live['closed']}")  # it will never be merged: the card stops here for the owner
        if live["wait"]:
            raise jobs.RunLater(live["wait"], live["why"])
        step = next((s for s in card.get("steps") or [] if s.get("type") == "web.write"), None)
        url = ((step or {}).get("input") or {}).get("url")
        verdict, extra = search.page_verdict(ctx.conn, app, url, live["started"] or delivery["at"])
        note = extra or {"note": "No post-delivery Search Console measurement is available."}
        reels.close_out(ctx.conn, mid, verdict, {"handoff": str(path), "delivery":delivery,
                      "summary":f"Web change recorded at {delivery['reference']}. Search outcome: {verdict}.", **note})
    return {"handoff": str(path)}


# ---- multiply.chapter ---------------------------------------------------------------------------------------------------

def _multiply_card(conn, app: str, d: Draft) -> Card:
    active, cfg = lcfg(app)["active"], reels.rcfg(app)
    book = _books(app, d.books[:1])[0]
    ch = int(m[1]) if (m := re.search(r"\bch(?:apter)?\.?\s*(\d+)", d.title, re.I)) else 1
    info = reels.book_info(cfg, book)
    if ch not in info["chapters"]:
        raise ValueError(f"{book} has no finished chapter {ch}")
    if "reels" not in active:
        raise ValueError("multiply.chapter is judged on the reels lane, which is off")
    daily = reels._daily_card(conn, app, Draft(template="reels.daily", title=d.title, why=d.why, theme=d.theme, books=[book], per_day=1, days=1,
                                               formats=["clip", "text_hook", "glimpse"] if ch == 1 else ["text_hook", "glimpse"]))
    rsteps = daily.steps[:4]
    rsteps[0].input["chapter"] = ch
    parts, checks_, locks = [(rsteps, daily.publishes)], list(daily.checks), list(daily.lock_keys)
    if "youtube" in active:
        parts.append(_long_parts([book], ch, 1))
        checks_ += LONG_CHECKS
        locks.append("longform:youtube")
    if "pins" in active:
        parts.append(_pin_parts([book], 1))
        checks_ += PIN_CHECKS
        locks.append("pins:pinterest")
    if "web" in active:
        meta, slug = _meta(cfg, book), d.page_key or _slug(f"{_meta(cfg, book)['short']}-{info['chapters'][ch]}")
        parts.append(([Step(type="web.write", input={"kind": "seo", "slug": slug, "topic": f"{meta['title']}: {info['chapters'][ch]}", "queries": d.keywords or [info["chapters"][ch]], "book": book}),
                       Step(type="web.handoff", input={"task": "page", "slug": slug})], [Publish(channel="web", count=1)]))
        checks_ += WEB_CHECKS
    parts.append(([Step(type="reels.measure", input={"when": "end", "after_hours": STAGES[0], "stage": 0}),
                   Step(type="multiply.result", input={"when": "end", "after_hours": STAGES[-1] + 1})], []))
    judged = d.model_copy(update={"baseline": daily.baseline, "min_sample": daily.min_sample, "success_at": daily.success_at, "kill_at": daily.kill_at, "decide_on": daily.decide_on})
    return _card(app, "multiply", judged, parts, result=f"Chapter {ch} of {book} on {', '.join(dict.fromkeys(p.channel for _, ps in parts for p in ps))}",
                 checks_=list(dict.fromkeys(checks_)), metric=daily.target_metric, locks=list(dict.fromkeys(locks)),
                 lines={"target": daily.target, "basis": daily.basis})


templates.register(Template(
    "multiply.chapter", "One finished chapter of one book into every active lane: reels, a long YouTube video, pins and a site page, on one card. Put the chapter in the title (default 1).",
    "Everything the single-lane cards cover, for that one chapter, each channel inside its own posting limits; judged on the reels' watch ratio, the other lanes' numbers reported beside it.",
    ("books", "title", "theme", "page_key", "keywords"), _multiply_card))


@jobs.handler("multiply.result", gated=True)
def multiply_result(ctx: jobs.Ctx) -> dict:
    app, mid = ctx.job["app"], ctx.job["mission_id"]
    if (early := reels.ready_or_wait(ctx)) is not None:
        return early
    value, sample = reels.mission_result(ctx.conn, mid)
    rows = reels._rows(ctx.conn, app, mid)
    lanes = {name: dict(zip(("value", "metric", "views"), fn(_numbers(ctx.conn, app, mid, kind)))) for name, kind, fn in (("youtube", "longform", _long_value), ("pins", "pin", _pin_value))}
    verdict = missions.judge(ctx.conn, mid, value, sample) if value is not None else "inconclusive"
    reels.close_out(ctx.conn, mid, verdict, {"watch_ratio": value, "views": sample, "reels": [{k: r[k] for k in ("asset", "hook", "views", "watch")} for r in rows], **reels.lift(rows), "lanes": lanes})
    return {"verdict": verdict, "watch_ratio": value, "views": sample}
