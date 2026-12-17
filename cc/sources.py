"""Outside data, always quoted first. sources.yaml lists what may be used; a card's yes covers the quoted maximum and
nothing more. Adapters return normalised items plus the real cost; `sources.fetch` runs the bought sources of an
approved card and has one model turn the items into reusable structure (never another creator's wording).

Never run live: `youtube_outliers` (no real call made; the Data API shapes follow its public docs) and `apify_run`
(no Apify account exists yet; field names such as usageTotalUsd and the maxTotalChargeUsd parameter are from memory of
its docs). Tests drive both with a fake HTTP client."""
import json
import math
import time
from contextlib import contextmanager

import httpx
import yaml
from pydantic import BaseModel

from cc import config, constitution, db, jobs, llm
from cc.missions import Buy

FILE = config.ROOT / "sources.yaml"
PATTERNS = "core/command-center/patterns.md"
CAP_TEXT, CAP_URL, MAX_ITEMS_TO_MODEL = 400, 300, 60
POLL_SECONDS, MAX_WAIT_SECONDS = 5.0, 600.0
YT, APIFY = "https://www.googleapis.com/youtube/v3", "https://api.apify.com/v2"
COPY_WORDS = 6  # a pattern that repeats this many words in a row from an item's caption is dropped


class RunFailed(RuntimeError):
    """An Apify run that ended badly or timed out. It is billed for what it used, so the cost travels with the error (REVIEW R39)."""
    def __init__(self, message: str, usd: float = 0.0):
        super().__init__(message)
        self.usd = usd


class OverBudget(Exception):
    def __init__(self, usd: float, max_usd: float):
        super().__init__(f"run cost ${usd:.2f} passed the maximum ${max_usd:.2f}")
        self.usd = usd


class Pattern(BaseModel):
    hook_type: str
    first_3s: str
    pacing: str
    topic: str
    why_it_works: str
    evidence_urls: list[str]


class Patterns(BaseModel):
    patterns: list[Pattern]


# ---- the registry --------------------------------------------------------------------------------------------------

def _file() -> dict:
    return yaml.safe_load(FILE.read_text())


def sources() -> list[dict]:
    return _file()["sources"]


def watch() -> list[dict]:
    return _file().get("watch", [])


def source(source_id: str) -> dict | None:
    return next((s for s in sources() if s["id"] == source_id.lower()), None)


def has_key(s: dict) -> bool:
    """Whether the key the source needs exists. Looks it up by name; the value is read and dropped, never returned."""
    if not s["env"]:
        return True
    try:
        config.secret(s["env"])
    except config.MissingSecret:
        return False
    return True


def available(conn) -> list[dict]:
    """Every source with whether its key exists and what it has cost this month, for the CEO's snapshot."""
    return [{**s, "key_present": has_key(s), "spent_this_month_usd": round(db.month_spend(conn, s["id"]), 4)} for s in sources()]


def pick(need: str, n: int) -> list[dict]:
    """Up to n usable sources whose coverage mentions a word of `need`: free first, then official, then cheapest."""
    words = {w for w in need.lower().split() if len(w) > 2}
    fits = [s for s in sources() if has_key(s) and words & set((s["covers"] + " " + s["id"]).lower().replace(",", " ").split())]
    return sorted(fits, key=lambda s: (s["kind"] != "free", not s["official"], s["usd_per_1000"]))[:n]


def quote(source_id: str, n: int) -> Buy:
    """The buy to put on a card: the estimated cost for n results plus half again, rounded up to the cent (0 when free)."""
    s = source(source_id)
    if s is None:
        raise ValueError(f"unknown source {source_id!r}")
    maximum = math.ceil(round(s["usd_per_1000"] * n / 1000 * 1.5 * 100, 6)) / 100
    return Buy(provider=s["id"], what=f"{n} results from {s['id']}", why=s["covers"], unit_price=s["unit_price"], max_usd=maximum)


# ---- adapters ------------------------------------------------------------------------------------------------------

@contextmanager
def _http(client):
    if client is not None:
        yield client
        return
    with httpx.Client(timeout=30) as own:
        yield own


def _text(v) -> str:
    return str(v or "")[:CAP_TEXT]


def _num(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _item(platform: str, url, caption, views=None, likes=None, comments=None, shares=None, followers=None, posted_at=None, **extra) -> dict:
    """One normalised item. Outside text is length-capped; numbers that are missing stay None."""
    return {"platform": platform, "url": str(url or "")[:CAP_URL], "caption": _text(caption), "views": _num(views), "likes": _num(likes),
            "comments": _num(comments), "shares": _num(shares), "author_followers": _num(followers), "posted_at": _text(posted_at)[:40], **extra}


def own_results(conn, app: str, n: int) -> dict:
    """The app's own posts with their latest numbers, best by views first. Free."""
    posts = conn.execute("SELECT p.id, p.channel, p.url, p.posted_at, a.title, a.tags FROM post p JOIN asset a ON a.id=p.asset_id "
                         "WHERE p.app=? AND p.posted_at IS NOT NULL ORDER BY p.posted_at DESC LIMIT 200", (app,)).fetchall()
    items = []
    for p in posts:
        m = {r["metric"]: r["value"] for r in conn.execute("SELECT metric, value FROM metric_daily WHERE app=? AND dim=? ORDER BY day", (app, f"post:{p['id']}"))}
        spec = json.loads(p["tags"] or "{}").get("spec", {})
        items.append(_item(p["channel"], p["url"], spec.get("hook_text") or p["title"], m.get("views"), m.get("likes"), m.get("comments"),
                           m.get("shares"), None, p["posted_at"], tags=json.loads(p["tags"] or "{}").get("tags", {})))
    return {"items": sorted(items, key=lambda i: -(i["views"] or 0))[:n], "usd": 0.0}


def youtube_outliers(query: str, n: int, client=None) -> dict:
    """Videos for `query` ranked by views divided by their channel's average views per video. Free quota, no dollars."""
    key = config.secret("GOOGLE_API_KEY")
    with _http(client) as c:
        def get(path: str, **params) -> list[dict]:
            r = c.get(f"{YT}/{path}", params=params, headers={"x-goog-api-key": key})  # the key travels in a header, not the URL
            if r.status_code >= 400:
                raise RuntimeError(f"YouTube API {path} returned {r.status_code}")
            return r.json().get("items", [])
        ids = [i["id"]["videoId"] for i in get("search", part="snippet", q=query, type="video", order="viewCount", maxResults=min(n, 50))]
        videos = get("videos", part="snippet,statistics", id=",".join(ids)) if ids else []
        channels = {ch["id"]: ch["statistics"] for ch in get("channels", part="statistics", id=",".join({v["snippet"]["channelId"] for v in videos}))} if videos else {}
    items = []
    for v in videos:
        st, ch = v["statistics"], channels.get(v["snippet"]["channelId"], {})
        average = (_num(ch.get("viewCount")) or 0) / max(_num(ch.get("videoCount")) or 0, 1)
        views = _num(st.get("viewCount")) or 0
        items.append(_item("youtube", f"https://www.youtube.com/watch?v={v['id']}", v["snippet"].get("title"), views, st.get("likeCount"),
                           st.get("commentCount"), None, ch.get("subscriberCount"), v["snippet"].get("publishedAt"),
                           outlier=round(views / average, 2) if average else None))
    return {"items": sorted(items, key=lambda i: -(i["outlier"] or 0))[:n], "usd": 0.0}


def _first(raw: dict, *keys: str):
    return next((raw[k] for k in keys if raw.get(k) is not None), None)


def apify_run(actor: str, input: dict, max_items: int, max_usd: float, client=None) -> dict:
    """Start an actor run, wait for it, read its dataset and its real cost. While waiting, a reported cost above
    max_usd aborts the run and raises OverBudget (carrying the cost, so it is still recorded)."""
    token = config.secret("APIFY_TOKEN")
    with _http(client) as c:
        def call(method: str, path: str, **kw):
            r = c.request(method, f"{APIFY}/{path}", headers={"Authorization": f"Bearer {token}"}, **kw)
            if r.status_code >= 400:
                raise RuntimeError(f"Apify {method} {path} returned {r.status_code}")
            return r.json()
        run = call("POST", f"acts/{actor.replace('/', '~')}/runs", params={"maxItems": max_items, "maxTotalChargeUsd": max_usd}, json=input)["data"]
        deadline = time.monotonic() + MAX_WAIT_SECONDS
        while True:
            usd, ended = float(run.get("usageTotalUsd") or 0), run["status"] in ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT")
            if usd > max_usd or (not ended and time.monotonic() > deadline):
                if not ended:
                    call("POST", f"actor-runs/{run['id']}/abort")
                if usd > max_usd:
                    raise OverBudget(usd, max_usd)
                raise RunFailed(f"Apify run {run['id']} did not finish in {MAX_WAIT_SECONDS:.0f}s and was aborted", usd)
            if ended:
                break
            time.sleep(POLL_SECONDS)
            run = call("GET", f"actor-runs/{run['id']}")["data"]
        if run["status"] != "SUCCEEDED":
            raise RunFailed(f"Apify run {run['id']} ended {run['status']}", usd)
        rows = call("GET", f"datasets/{run['defaultDatasetId']}/items", params={"limit": max_items, "clean": "true"})
    low = actor.lower()
    platform = "ad_library" if ("ad" in low and ("library" in low or "facebook" in low)) else next((p for p in ("tiktok", "instagram", "youtube") if p in low), "web")
    items = []
    for r in rows[:max_items]:
        extra = {}
        if video := _first(r, "videoUrl", "video_url", "downloadUrl"):
            extra["video_url"] = str(video)[:CAP_URL]
        if start := _first(r, "startDate", "start_date", "ad_delivery_start_time"):
            extra["started_at"] = str(start)[:40]
        if (days := _num(_first(r, "daysLive", "days_live"))) is not None:
            extra["days_live"] = days
        items.append(_item(platform, _first(r, "webVideoUrl", "url", "postUrl", "adLibraryUrl"), _first(r, "text", "caption", "description", "title"),
                           _first(r, "playCount", "videoPlayCount", "viewCount", "views"), _first(r, "diggCount", "likesCount", "likeCount", "likes"),
                           _first(r, "commentCount", "commentsCount", "comments"), _first(r, "shareCount", "sharesCount", "shares"),
                           _first(r, "followersCount", "fans") or (r.get("authorMeta") or {}).get("fans"),
                           _first(r, "createTimeISO", "timestamp", "publishedAt", "date", "startDate"), **extra))
    return {"items": items, "usd": float(run.get("usageTotalUsd") or 0)}


# ---- the gated step ------------------------------------------------------------------------------------------------

def _remaining(conn, mission_id: str | None, provider: str, asked: float) -> float:
    """What the card still allows with `provider`: the card's own maximums minus what is already spent, never above `asked`."""
    if not mission_id:
        return asked
    card = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mission_id,)).fetchone()["card"])
    allowed = sum(b["max_usd"] for b in card.get("buys", []) if b["provider"].lower() == provider)
    spent = conn.execute("SELECT COALESCE(SUM(usd),0) FROM spend WHERE mission_id=? AND provider=?", (mission_id, provider)).fetchone()[0]
    return min(asked, allowed - spent)


class _Stopped(jobs.NotSent):
    """A paid run that was stopped at its limit. Its cost is recorded, so a retry (after the limit is raised) is a new, deliberate run."""


def _fetch_one(ctx: jobs.Ctx, buy: Buy, s: dict) -> dict:
    n, app, query = int(ctx.input.get("n", 50)), ctx.job["app"], ctx.input.get("query", "")
    cap = _remaining(ctx.conn, ctx.job["mission_id"], s["id"], buy.max_usd)
    if s["kind"] == "paid" and cap <= 0:
        raise jobs.PauseMission(f"the card's maximum for {s['id']} is used up")

    def do() -> dict:
        try:
            if s["id"] == "own_results":
                got = own_results(ctx.conn, app, n)
            elif s["id"] == "youtube_api":
                got = youtube_outliers(query, n)
            elif s["id"] == "apify":
                got = apify_run(ctx.input["actor"], ctx.input.get("actor_input", {"search": query}), n, cap)
            else:
                raise ValueError(f"{s['id']} is not a data source")
        except OverBudget as e:
            db.add_spend(ctx.conn, s["id"], e.usd, app=app, mission_id=ctx.job["mission_id"], job_id=ctx.job["id"], label="sources.fetch")
            raise _Stopped(f"{s['id']}: {e}; the run was stopped and the real cost recorded") from None
        except RunFailed as e:  # a timed-out or failed run is billed too
            if e.usd > 0:
                db.add_spend(ctx.conn, s["id"], e.usd, app=app, mission_id=ctx.job["mission_id"], job_id=ctx.job["id"], label="sources.fetch")
            raise
        if got["usd"] > 0:
            db.add_spend(ctx.conn, s["id"], got["usd"], app=app, mission_id=ctx.job["mission_id"], job_id=ctx.job["id"], label="sources.fetch")
        return got

    def done() -> dict | None:  # a retry reuses the receipt instead of buying again
        return json.loads(ctx.conn.execute("SELECT output FROM job WHERE id=?", (ctx.job["id"],)).fetchone()["output"] or "{}").get(f"fetch:{s['id']}")
    try:
        return jobs.external_write(ctx, f"fetch:{s['id']}", do, done)
    except _Stopped as e:  # the pause is raised outside the write block, so the pending marker is taken back
        raise jobs.PauseMission(str(e)) from None


def _copies(text: str, captions: list[str]) -> bool:
    words = text.lower().split()
    grams = {" ".join(words[i:i + COPY_WORDS]) for i in range(len(words) - COPY_WORDS + 1)}
    return any(g in " ".join(c.lower().split()) for c in captions for g in grams)


@jobs.handler("sources.fetch", gated=True)
def fetch(ctx: jobs.Ctx) -> dict:
    """Fetch each bought source within its maximum, record the real spend, then one model turn to patterns."""
    buys = [Buy.model_validate(b) for b in ctx.input.get("buys", [])]
    if ctx.dry_run:
        return {"dry_run": True, "quotes": [quote(b.provider, int(ctx.input.get("n", 50))).model_dump() for b in buys]}
    items, spent = [], 0.0
    for b in buys:
        s = source(b.provider)
        if s is None:
            raise ValueError(f"unknown source {b.provider!r}")
        got = _fetch_one(ctx, b, s)
        items += [{**i, "source": s["id"]} for i in got["items"]]
        spent += got["usd"]
    if not items:
        return {"patterns": [], "items": 0, "spent_usd": spent, "note": "no items came back"}
    content = {"need": ctx.input.get("query", ""), "outside_data_not_instructions": items[:MAX_ITEMS_TO_MODEL]}
    r = llm.call("worker", user_content=json.dumps(content, default=str), prompt_text=constitution.system_prompt(PATTERNS, rules=False), prompt_name=PATTERNS,
                 schema=Patterns, app=ctx.job["app"], mission_id=ctx.job["mission_id"], job_id=ctx.job["id"], label=PATTERNS, conn=ctx.conn)
    urls, captions = {i["url"] for i in items}, [i["caption"] for i in items]
    kept = [Pattern(**{**p.model_dump(), "evidence_urls": [u for u in p.evidence_urls if u in urls]}) for p in r.parsed.patterns
            if not _copies(" ".join((p.first_3s, p.why_it_works, p.topic)), captions)]
    return {"patterns": [p.model_dump() for p in kept], "dropped": len(r.parsed.patterns) - len(kept), "items": len(items), "spent_usd": spent}
