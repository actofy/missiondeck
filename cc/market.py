"""Reel engine v2, steps A to C: sweep the market for short videos in our niche (free sources), keep the outliers, decode each kept video into
fixed fields (DNA), group DNA into patterns, let the owner tick patterns, and write opening lines for our books from an approved pattern.
Every step takes `conn, app` and is safe to run twice. Only YouTube's official API is read (free quota); the Apify sources stay locked.
The words spoken are not available from this source, so a decode sees the title, the description and the thumbnail only.
Never run live: the YouTube shapes follow its public docs and tests drive them with a fake HTTP client."""
import hashlib
import json
import re
import statistics
import subprocess
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from cc import checks, config, db, jobs, judge, llm, parts, reels, runstate, sources, youtube

DECODE_PROMPT = "projects/demo/command-center/market-decode.md"
WRITE_PROMPT = "projects/demo/command-center/market-openings.md"
PATTERNS_PROMPT = "projects/demo/command-center/market-patterns.md"
CHUNK = 120              # templates per grouping call
SEEN_KEY = "market.patterns.seen"  # ids of items that have been through the grouping
HOOK_TYPES = ("question", "tension", "contrast", "promise", "scene")  # the names `cc posts --label-hooks` uses (hook-type.md), so one vocabulary
RUN_KEY = "market.run"
BATCH = 50               # ids per videos.list / channels.list call
MIN_VIDEOS = 5           # a channel with fewer videos has no usual views
MAX_PICTURE_BYTES = 3_000_000
CAP_DESCRIPTION = 1000
QUOTA_REASONS = ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded")
DECISIONS = {"approve": "approved", "hold": "held", "reject": "rejected", "reset": "new"}


class Declined(Exception):
    """A refusal with a reason in plain words, for the owner to read."""


class SweepStopped(Exception): ...


class Dna(BaseModel):
    opening: str | None
    opening_from: Literal["title", "description", "picture"] | None
    on_screen: str | None
    visual: str | None
    hook_type: Literal["question", "tension", "contrast", "promise", "scene"]
    template: str | None
    format: str
    beats: list[str]
    proof: str | None
    ask: str | None
    ask_type: Literal["follow", "save", "comment", "share", "download", "other"] | None
    why: str | None
    basis: list[Literal["title", "description", "picture", "transcript"]]


class Openings(BaseModel):
    lines: list[str]


def mcfg(app: str) -> dict:
    return config.app_yaml(app, "market")


def configured(app: str) -> bool:
    return config.has_app_yaml(app, "market")


def phrases(cfg: dict) -> list[str]:
    """The phrases a full sweep searches: the settings' own `phrases`, else every phrase of the YouTube lanes (cc/market_lanes.py), in order."""
    if cfg.get("phrases"):
        return list(cfg["phrases"])
    return list(dict.fromkeys(q for lane in cfg.get("lanes") or [] if (lane.get("source") or "youtube") == "youtube" for q in lane.get("phrases") or []))


def item_id(platform: str, video_id: str) -> str:
    return "mi_" + hashlib.sha1(f"{platform}|{video_id}".encode()).hexdigest()[:10]


def blanks_only(template: str) -> str:
    """A template as it is compared: lower case, one space between words, every blank just `{}`."""
    return " ".join(re.sub(r"\{[^}]*\}", "{}", template.lower()).split()).strip(" \"'.!?…,;:")


def pattern_id(hook_type: str, fmt: str, template: str) -> str:
    return "mp_" + hashlib.sha1(f"{hook_type}|{fmt}|{blanks_only(template)}".encode()).hexdigest()[:10]


def own_count(conn, app: str) -> int:
    """Our own posted reels: the `own_results` source, counted for the source list only (never copied into market_item)."""
    return conn.execute("SELECT COUNT(*) FROM post p JOIN asset a ON a.id=p.asset_id WHERE p.app=? AND p.posted_at IS NOT NULL", (app,)).fetchone()[0]


def event(conn, app: str, title: str, text: str) -> None:
    conn.execute("INSERT INTO market_event(app,at,title,text) VALUES(?,?,?,?)", (app, db.iso(), title, text))


def _num(v) -> int | None:
    return sources._num(v)


# ---- sweep ------------------------------------------------------------------------------------------------------------

def _seconds(duration: str | None) -> float | None:
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration or "")
    return None if not m or not any(m.groups()) else int(m[1] or 0) * 3600 + int(m[2] or 0) * 60 + int(m[3] or 0)


def _reason(r) -> str:
    try:
        return r.json()["error"]["errors"][0]["reason"]
    except (ValueError, KeyError, IndexError, TypeError):
        return ""


def _why(r) -> str:
    """What a refused YouTube call means, in plain words. The key is in a header, never in a message."""
    reason = _reason(r)
    if reason in QUOTA_REASONS:
        return "YouTube's daily quota is used up. The sweep stopped and kept what was already stored."
    if reason in ("keyInvalid", "badRequest", "forbidden", "accessNotConfigured") or r.status_code in (400, 401):
        return f"YouTube refused the key ({reason or r.status_code}). The sweep stopped and kept what was already stored."
    return f"YouTube answered {r.status_code}. The sweep stopped and kept what was already stored."


class _Auth:
    """How one sweep signs its YouTube calls: the API key first. If YouTube refuses the key (its project may not have the YouTube API
    switched on) or there is none, the app's own YouTube sign-in (`cc youtube auth`, read-only scope) is used for the rest of the sweep.
    Neither value is ever put in a message."""

    def __init__(self, conn, key: str | None) -> None:
        self.conn, self.key, self.token, self.tried = conn, key, None, False

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {"x-goog-api-key": self.key or ""}

    def fall_back(self, c) -> bool:
        """Switch to the sign-in once. False when there is none or Google refuses it."""
        if self.tried or self.token or not youtube.token_path().is_file():
            return False
        self.tried = True
        try:
            self.token = youtube.access_token(self.conn, c)
        except youtube.NotSignedIn:
            return False
        return True


def _get(c, auth: _Auth, path: str, **params) -> dict:
    url = f"{sources.YT}/{path}"
    r = c.get(url, params=params, headers=auth.headers())
    if r.status_code in (400, 401, 403) and _reason(r) not in QUOTA_REASONS and auth.fall_back(c):
        r = c.get(url, params=params, headers=auth.headers())
    if r.status_code >= 400:
        raise SweepStopped(_why(r))
    return r.json()


def _batches(ids: list[str]):
    for i in range(0, len(ids), BATCH):
        yield ids[i:i + BATCH]


def _store(conn, app: str, v: dict, ch: dict, query: str, rank: int, of_n: int, started: str) -> None:
    """Insert or refresh one video. In one sweep a video found by two phrases keeps the phrase where it ranks higher."""
    sn, st, vid = v["snippet"], v.get("statistics", {}), v["id"]
    chs = ch.get("statistics", {})
    videos = _num(chs.get("videoCount")) or 0
    # Until a channel's recent uploads are read, the usual is its total views divided by its video count. A channel with fewer than 5 videos has none.
    usual = (_num(chs.get("viewCount")) or 0) / videos if videos >= MIN_VIDEOS else None
    thumbs = sn.get("thumbnails") or {}
    thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
    iid, now = item_id("youtube", vid), db.iso()
    old = conn.execute("SELECT query, rank, of_n, fetched_at FROM market_item WHERE id=?", (iid,)).fetchone()
    if old and old["fetched_at"] >= started and old["rank"] and old["of_n"] and old["rank"] / old["of_n"] <= rank / of_n:
        query, rank, of_n = old["query"], old["rank"], old["of_n"]
    row = dict(platform="youtube", kind="organic", url=f"https://www.youtube.com/shorts/{vid}", video_id=vid, account_id=sn.get("channelId"), account=sn.get("channelTitle"),
               account_url=f"https://www.youtube.com/channel/{sn.get('channelId')}", account_subs=None if chs.get("hiddenSubscriberCount") else _num(chs.get("subscriberCount")),
               account_usual_views=usual, title=sn.get("title"), caption=(sn.get("description") or "")[:CAP_DESCRIPTION], thumb=thumb, query=query,
               views=_num(st.get("viewCount")), likes=_num(st.get("likeCount")), comments=_num(st.get("commentCount")), posted_at=sn.get("publishedAt"),
               length_s=_seconds(v.get("contentDetails", {}).get("duration")), rank=rank, of_n=of_n, fetched_at=now)
    if old:
        conn.execute(f"UPDATE market_item SET {', '.join(f'{k}=?' for k in row)} WHERE id=?", (*row.values(), iid))
    else:
        row.update(id=iid, app=app, first_seen=now)
        conn.execute(f"INSERT INTO market_item({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))


def expire(conn, app: str) -> int:
    """YouTube's developer policy: stored API data is refreshed or deleted after 30 days. Items fetched longer ago lose the API fields
    (title, description, picture link, numbers); our own dna and pattern stay. Returns how many items were blanked."""
    cutoff = db.iso(db.utcnow() - timedelta(days=mcfg(app)["keep_days"]))
    return conn.execute("UPDATE market_item SET title=NULL, caption=NULL, thumb=NULL, views=NULL, likes=NULL, comments=NULL, account_subs=NULL, account_usual_views=NULL, "
                        "outlier=NULL, rank=NULL, of_n=NULL WHERE app=? AND fetched_at<? AND (title IS NOT NULL OR caption IS NOT NULL OR thumb IS NOT NULL OR views IS NOT NULL)",
                        (app, cutoff)).rowcount


def _median(values: list[float]) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if len(vals) < MIN_VIDEOS:
        return None
    mid = len(vals) // 2
    return float(vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2)


def refine_usual(conn, app: str, client, auth: _Auth, cfg: dict, channels: dict) -> int:
    """For a channel that has a video worth keeping, replace total-views-over-count with the median views of its recent uploads.
    A channel with no uploads playlist, or fewer than 5 recent counts, keeps the cruder number. Returns how many channels were updated."""
    floor = cfg["min_views"]
    worth = {r["account_id"] for r in conn.execute("SELECT account_id, views FROM market_item WHERE app=? AND platform='youtube' AND views>=?", (app, floor)) if r["account_id"]}
    updated = 0
    for cid in sorted(worth):
        ch = channels.get(cid) or {}
        playlist = ((ch.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
        if not playlist:
            continue
        ids = [i.get("contentDetails", {}).get("videoId") for i in _get(client, auth, "playlistItems", part="contentDetails", playlistId=playlist, maxResults=20).get("items", [])]
        ids = [i for i in ids if i]
        counts = []
        for b in _batches(ids):
            for v in _get(client, auth, "videos", part="statistics", id=",".join(b)).get("items", []):
                n = _num((v.get("statistics") or {}).get("viewCount"))
                if n is not None:
                    counts.append(n)
        usual = _median(counts)
        if usual is None:
            continue
        conn.execute("UPDATE market_item SET account_usual_views=? WHERE app=? AND account_id=?", (usual, app, cid))
        updated += 1
    return updated


def sweep(conn, app: str, client=None, only: list[str] | None = None) -> dict:
    """One search per phrase over YouTube, then the videos' and channels' numbers; videos over `max_length_s` are dropped. A quota or key
    error stops the sweep with a plain message and keeps what was stored. Free quota, no dollars. `only`: these phrases (one lane), not all."""
    cfg, started = mcfg(app), db.iso()
    cfg = {**cfg, "phrases": list(only) if only is not None else phrases(cfg)}
    expired = expire(conn, app)
    own, stored, found, stopped = own_count(conn, app), set(), 0, None
    key = _Auth(conn, config.secret_or_none("GOOGLE_API_KEY"))
    if not key.key and not youtube.token_path().is_file():
        stopped = "There is no YouTube key (GOOGLE_API_KEY) and no YouTube sign-in (cc youtube auth), so nothing was searched."
    else:
        after = db.iso(db.utcnow() - timedelta(days=cfg["published_within_days"]))
        channels: dict[str, dict] = {}
        with sources._http(client) as c:
            try:
                for query in cfg["phrases"]:
                    ids: list[str] = []
                    page = None
                    for _ in range(cfg["pages_per_phrase"]):
                        got = _get(c, key, "search", part="snippet", q=query, type="video", videoDuration="short", order="viewCount", publishedAfter=after,
                                   maxResults=BATCH, **({"relevanceLanguage": cfg["language"]} if cfg.get("language") else {}),
                                   **({"regionCode": cfg["region"]} if cfg.get("region") else {}), **({"pageToken": page} if page else {}))
                        ids += [i["id"]["videoId"] for i in got.get("items", []) if i.get("id", {}).get("videoId") and i["id"]["videoId"] not in ids]
                        page = got.get("nextPageToken")
                        if not page:
                            break
                    videos = [v for b in _batches(ids) for v in _get(c, key, "videos", part="statistics,contentDetails,snippet", id=",".join(b)).get("items", [])]
                    videos = [v for v in videos if (_seconds(v.get("contentDetails", {}).get("duration")) or 0) <= cfg["max_length_s"]]
                    need = sorted({v["snippet"]["channelId"] for v in videos} - set(channels))
                    for b in _batches(need):
                        channels.update({ch["id"]: ch for ch in _get(c, key, "channels", part="statistics,contentDetails", id=",".join(b)).get("items", [])})
                    videos.sort(key=lambda v: -(_num(v.get("statistics", {}).get("viewCount")) or 0))
                    for rank, v in enumerate(videos, 1):
                        _store(conn, app, v, channels.get(v["snippet"]["channelId"], {}), query, rank, len(videos), started)
                        found += 1
                        stored.add(v["id"])
            except SweepStopped as e:
                stopped = str(e)
            if not stopped:
                try:
                    refine_usual(conn, app, c, key, cfg, channels)
                except SweepStopped as e:
                    stopped = str(e)
    seen = found - len(stored)
    event(conn, app, "Sources checked", f"YouTube Shorts: {len(cfg['phrases'])} phrases{' (stopped early)' if stopped else ''}; our own reels: {own} counted; "
          "Instagram, TikTok and the Meta Ad Library are locked" + (f". {stopped}" if stopped else ""))
    event(conn, app, "Reels collected and deduplicated", f"{len(stored)} reels stored; {seen} turned up under more than one phrase" + (f"; {expired} older than {cfg['keep_days']} days blanked" if expired else ""))
    return {"phrases": len(cfg["phrases"]), "stored": len(stored), "duplicates": seen, "expired": expired, "own_results": own, "stopped": stopped}


# ---- gate -------------------------------------------------------------------------------------------------------------

def gate(conn, app: str) -> dict:
    """outlier = views over the account's usual views; kept = outlier at `gate_x` or more and views at `min_views` or more.
    Items whose numbers expired are left as they are."""
    cfg = mcfg(app)
    with db.tx(conn):
        conn.execute("UPDATE market_item SET outlier=CASE WHEN account_usual_views>0 THEN ROUND(views/account_usual_views,2) END WHERE app=? AND views IS NOT NULL", (app,))
        conn.execute("UPDATE market_item SET kept=CASE WHEN outlier>=? AND views>=? THEN 1 ELSE 0 END WHERE app=? AND views IS NOT NULL", (cfg["gate_x"], cfg["min_views"], app))
        # Our reels are in English: a title mostly in another script is not kept (the search asks for the language, but YouTube still returns others).
        other = [r["id"] for r in conn.execute("SELECT id, title FROM market_item WHERE app=? AND kept=1 AND COALESCE(title,'')!=''", (app,)) if not _latin(r["title"])] if cfg.get("language") else []
        conn.executemany("UPDATE market_item SET kept=0 WHERE id=?", [(i,) for i in other])
    total, kept = (conn.execute(f"SELECT COUNT(*) FROM market_item WHERE app=?{w}", (app,)).fetchone()[0] for w in ("", " AND kept=1"))
    event(conn, app, "Outlier gate applied", f"{kept} kept of {total}: at least {cfg['gate_x']:g} times the account's usual views and {cfg['min_views']:,} views"
          + (f"; {len(other)} in another language left out" if other else ""))
    return {"total": total, "kept": kept, "other_language": len(other)}


def _latin(title: str | None) -> bool:
    """True when at least four in five of a title's letters are Latin letters (a rough test for "in English")."""
    letters = [ch for ch in title or "" if ch.isalpha()]
    return bool(letters) and sum(ch.isascii() for ch in letters) / len(letters) >= 0.8


# ---- decode -----------------------------------------------------------------------------------------------------------

def _picture(c, url: str | None) -> tuple[str, bytes] | None:
    """The thumbnail as (media type, bytes), or None when it cannot be fetched (the decode then reads the text only)."""
    if not url:
        return None
    try:
        r = c.get(url)
        media = r.headers.get("content-type", "image/jpeg").split(";")[0].strip()
        if r.status_code >= 400 or not r.content or len(r.content) > MAX_PICTURE_BYTES or not media.startswith("image/"):
            return None
        return media, r.content
    except Exception:  # a thumbnail that will not load is not a reason to stop
        return None


def _has(row, name: str) -> bool:
    try:
        return bool(row[name])
    except (KeyError, IndexError):
        return False


def _clean(parsed: Dna, row, cfg: dict, has_picture: bool) -> dict:
    """The model's DNA made safe: words in the fixed lists, a template that copies nothing, a basis that names only what was really given."""
    dna = {k: (v.strip() or None if isinstance(v, str) else v) for k, v in parsed.model_dump().items()}
    if dna["format"] not in cfg["formats"]:
        dna["format"] = "other"
    if dna["template"] and sources._copies(dna["template"], [row["title"] or "", row["caption"] or "", row["transcript"] if _has(row, "transcript") else ""]):
        dna["template"] = None  # a template that repeats the source's wording is not a pattern
    spoken = _has(row, "transcript")
    dna["basis"] = [b for b in dict.fromkeys(dna["basis"]) if (b != "picture" or has_picture) and (b != "transcript" or spoken)]
    if not has_picture:
        dna["on_screen"] = dna["visual"] = None
        dna["opening_from"] = None if dna["opening_from"] == "picture" else dna["opening_from"]
    return dna


def decode(conn, app: str, max_usd: float | None = None, client=None, limit: int | None = None, http=None, queries: list[str] | None = None) -> dict:
    """Kept items without DNA, best outlier first, one model call each (the title, description, numbers and the thumbnail). Before each
    call the worst case is added to what this run has spent; it stops before that passes `max_usd`, and stops cleanly on the stop switch
    or the monthly cap. `queries`: only items found by these phrases (one lane)."""
    cfg = mcfg(app)
    dc, cap = cfg["decode"], float(mcfg(app)["decode"]["max_usd"] if max_usd is None else max_usd)
    only = f" AND query IN ({','.join('?' * len(queries))})" if queries is not None else ""
    rows = conn.execute(f"SELECT * FROM market_item WHERE app=? AND kept=1 AND dna IS NULL AND title IS NOT NULL{only} ORDER BY outlier DESC, views DESC LIMIT ?",
                        (app, *(queries or ()), min(dc["max_items"], limit or dc["max_items"]))).fetchall()
    spent, done, pictures, failed, stopped, why = 0.0, 0, 0, 0, None, None
    with sources._http(http) as c:
        for r in rows:
            image = _picture(c, r["thumb"])
            user = {"title": r["title"], "description": r["caption"], "transcript": r["transcript"] if _has(r, "transcript") else None, "length_s": r["length_s"], "views": r["views"],
                    "likes": r["likes"], "comments": r["comments"], "account_subs": r["account_subs"], "formats": cfg["formats"], "picture": image is not None}
            kw = dict(user_content=json.dumps(user), prompt_name=DECODE_PROMPT, schema=Dna, images=[image] if image else None, max_tokens=2000, app=app, label="market decode", conn=conn)
            try:
                worst = llm.call(dc["role"], dry_run=True, **kw).cost_usd
                if spent + worst > cap:
                    stopped, why = f"The run's maximum of ${cap:.2f} would be passed by the next call.", "max"
                    break
                res = llm.call(dc["role"], client=client, **kw)
            except llm.Stopped:
                stopped, why = "The stop switch is on.", "stop"
                break
            except llm.CapExceeded:
                stopped, why = "The monthly model budget is used up.", "cap"
                break
            except (llm.Refused, llm.Truncated, ValueError, RuntimeError):  # RuntimeError: the reply was not the fixed shape (llm wraps the parse error)
                failed += 1  # stays undecoded; the next run tries it again
                continue
            spent += res.cost_usd
            dna = _clean(res.parsed, r, cfg, image is not None)
            conn.execute("UPDATE market_item SET dna=?, decoded_at=? WHERE id=?", (json.dumps(dna, sort_keys=True), db.iso(), r["id"]))
            done += 1
            pictures += image is not None
    left = conn.execute("SELECT COUNT(*) FROM market_item WHERE app=? AND kept=1 AND dna IS NULL AND title IS NOT NULL", (app,)).fetchone()[0]
    if done or failed:
        event(conn, app, "Pictures and titles read", f"{done} reels read from title and description ({pictures} with their picture){f'; {failed} could not be read' if failed else ''}")
        event(conn, app, "Signals extracted", f"{done} decoded for ${spent:.2f}; {left} still to decode" + (f". {stopped}" if stopped else ""))
    return {"decoded": done, "pictures": pictures, "failed": failed, "left": left, "spent_usd": round(spent, 4), "stopped": stopped, "stop_kind": why}


# ---- patterns ---------------------------------------------------------------------------------------------------------

class Group(BaseModel):
    pattern_id: str | None
    template: str | None
    why: str | None
    items: list[str]


class Groups(BaseModel):
    groups: list[Group]


def _consolidate(conn, app: str, todo: list, pool: dict, known: dict, pc: dict, client) -> dict:
    """Send the templates not yet in a shared pattern, in chunks, one model call each, and apply the groups the model returns. Returns the
    item to pattern assignments, the ids the model saw, the spend and why it stopped (if it did). Code enforces what the prompt asks."""
    assigned: dict[str, str] = {}
    sent: set[str] = set()
    spent, stopped, why, now = 0.0, None, None, db.iso()
    for start in range(0, len(todo), CHUNK):
        chunk = todo[start:start + CHUNK]
        order = {r["id"]: n for n, r in enumerate(chunk)}
        user = {"existing_patterns": list(known.values()),
                "items": [{"id": r["id"], "template": pool[r["id"]]["dna"]["template"], "hook_type": pool[r["id"]]["dna"]["hook_type"], "format": pool[r["id"]]["dna"]["format"]} for r in chunk]}
        kw = dict(user_content=json.dumps(user), prompt_name=PATTERNS_PROMPT, schema=Groups, max_tokens=6000, app=app, label="market patterns", conn=conn)
        try:
            worst = llm.call(pc["role"], dry_run=True, **kw).cost_usd
            if spent + worst > pc["max_usd"]:
                stopped, why = f"The grouping maximum of ${pc['max_usd']:.2f} would be passed by the next call.", "max"
                break
            res = llm.call(pc["role"], client=client, **kw)
        except llm.Stopped:
            stopped, why = "The stop switch is on.", "stop"
            break
        except llm.CapExceeded:
            stopped, why = "The monthly model budget is used up.", "cap"
            break
        except (llm.Refused, llm.Truncated, ValueError, RuntimeError):
            continue  # this chunk stays ungrouped; the next run sends it again
        spent += res.cost_usd
        sent |= set(order)
        taken: set[str] = set()
        for g in res.parsed.groups:
            members = [i for i in dict.fromkeys(g.items) if i in order and i not in taken]  # ids the model invented or repeated are ignored
            if not members:
                continue
            members.sort(key=order.get)
            pid = g.pattern_id if g.pattern_id in known else None
            if pid is None:
                texts = [t for i in members for t in (pool[i]["title"], pool[i]["caption"]) if t]
                template = next((t for t in ((g.template or "").strip(), pool[members[0]]["dna"]["template"]) if t and not sources._copies(t, texts)), None)
                if template is None:
                    continue  # the members stay ungrouped
                hook = Counter(pool[i]["dna"]["hook_type"] for i in members).most_common(1)[0][0]
                fmt = Counter(pool[i]["dna"]["format"] for i in members).most_common(1)[0][0]
                pid = pattern_id(hook, fmt, template)
                if pid not in known:
                    conn.execute("INSERT OR IGNORE INTO market_pattern(id,app,hook_type,format,template,why,status,created_at,updated_at) VALUES(?,?,?,?,?,?,'new',?,?)",
                                 (pid, app, hook, fmt, template, (g.why or pool[members[0]]["dna"].get("why") or "").strip(), now, now))
                    known[pid] = {"id": pid, "template": template, "hook_type": hook}
            for i in members:
                assigned[i] = pid
            taken |= set(members)
    return {"assigned": assigned, "sent": sent, "spent": spent, "stopped": stopped, "why": why}


def patterns(conn, app: str, client=None, max_usd: float | None = None) -> dict:
    """Group the kept, decoded items into shared patterns. Templates are worded differently on every reel, so grouping by wording makes
    every pattern one reel: the ones not yet in a shared pattern go to the model in chunks of 120 (one call each, with the existing
    patterns so a pattern keeps its id and the owner's tick); it returns groups of item ids and code checks them. An item the model drops
    stays ungrouped until the next run. Items that are not kept lose their pattern; an empty new pattern is dropped. `max_usd` lowers the cap."""
    pc = mcfg(app)["patterns"]
    if max_usd is not None:
        pc = {**pc, "max_usd": min(float(pc["max_usd"]), float(max_usd))}
    rows = conn.execute("SELECT id, dna, title, caption, kept, pattern_id FROM market_item WHERE app=? AND dna IS NOT NULL ORDER BY outlier DESC, views DESC, id", (app,)).fetchall()
    pool = {r["id"]: {**dict(r), "dna": json.loads(r["dna"])} for r in rows if r["kept"] and json.loads(r["dna"]).get("template") and json.loads(r["dna"]).get("hook_type")}
    existing = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM market_pattern WHERE app=?", (app,))}
    members = Counter(p["pattern_id"] for p in pool.values())
    seen = set(json.loads(db.get_setting(conn, SEEN_KEY) or "[]"))
    # unassigned: no pattern, a pattern that is gone, or the lone reel of a new pattern that has not been through the grouping yet
    todo = [r for r in rows if r["id"] in pool and (r["pattern_id"] not in existing or (existing[r["pattern_id"]]["status"] == "new" and members[r["pattern_id"]] == 1 and r["id"] not in seen))]
    ids = {r["id"] for r in todo}
    # patterns the model may join: not a new one whose every member is being regrouped (it will be dropped if it ends empty)
    known = {pid: {"id": pid, "template": p["template"], "hook_type": p["hook_type"]} for pid, p in existing.items()
             if p["status"] != "new" or any(m["pattern_id"] == pid and i not in ids for i, m in pool.items())}
    out = _consolidate(conn, app, todo, pool, known, pc, client) if todo else {"assigned": {}, "sent": set(), "spent": 0.0, "stopped": None, "why": None}
    with db.tx(conn):
        for r in rows:
            if r["id"] not in pool and r["pattern_id"]:
                conn.execute("UPDATE market_item SET pattern_id=NULL WHERE id=?", (r["id"],))
        for iid, pid in out["assigned"].items():
            conn.execute("UPDATE market_item SET pattern_id=? WHERE id=?", (pid, iid))
        for iid in {r["id"] for r in todo} - set(out["assigned"]):  # still ungrouped: keep a pattern that exists, else none
            if pool[iid]["pattern_id"] not in existing:
                conn.execute("UPDATE market_item SET pattern_id=NULL WHERE id=?", (iid,))
        conn.execute("DELETE FROM market_pattern WHERE app=? AND status='new' AND id NOT IN (SELECT pattern_id FROM market_item WHERE pattern_id IS NOT NULL)", (app,))
        db.set_setting(conn, SEEN_KEY, json.dumps(sorted(seen | out["sent"])))
    n, new = (conn.execute(f"SELECT COUNT(*) FROM market_pattern WHERE app=?{w}", (app,)).fetchone()[0] for w in ("", " AND status='new'"))
    linked = conn.execute("SELECT COUNT(*) FROM market_item WHERE app=? AND pattern_id IS NOT NULL", (app,)).fetchone()[0]
    if todo or n:
        event(conn, app, "Pattern library refreshed", f"{n} patterns linked to {linked} source reels" + (f"; {len(out['assigned'])} grouped for ${out['spent']:.2f}" if todo else "")
              + (f". {out['stopped']}" if out["stopped"] else ""))
    if new:
        event(conn, app, "Your pick is needed", f"{new} patterns are waiting for your tick")
    return {"patterns": n, "new": new, "linked": linked, "grouped": len(out["assigned"]), "left": len(todo) - len(out["assigned"]), "spent_usd": round(out["spent"], 4),
            "stopped": out["stopped"], "stop_kind": out["why"]}


def decide(conn, app: str, pattern_id_: str, action: str) -> dict:
    """The owner's tick. It records the status and nothing else."""
    if action not in DECISIONS:
        raise Declined(f"Unknown choice {action!r}; use approve, hold, reject or reset.")
    status, now = DECISIONS[action], db.iso()
    if not conn.execute("SELECT 1 FROM market_pattern WHERE id=? AND app=?", (pattern_id_, app)).fetchone():
        raise Declined("There is no such pattern.")
    conn.execute("UPDATE market_pattern SET status=?, decided_at=?, updated_at=? WHERE id=?", (status, None if status == "new" else now, now, pattern_id_))
    return {"ok": True, "status": status}


# ---- write ------------------------------------------------------------------------------------------------------------

def write_openings(conn, app: str, pattern_id_: str, book: str, client=None, http=None) -> dict:
    """Opening lines for one book from an approved pattern: one model call, then lines that fail the claims scan, the banned words or the copy
    check (against the pattern's source titles and descriptions) are dropped. When the configured judge has passed its exam (`cc/judge.py`) the survivors
    are ranked by a knockout; otherwise the writer's order stands. The first `keep` are stored as opening parts. `judged` says which."""
    p = conn.execute("SELECT * FROM market_pattern WHERE id=? AND app=?", (pattern_id_, app)).fetchone()
    if p is None:
        raise Declined("There is no such pattern.")
    if p["status"] != "approved":
        raise Declined("Tick the pattern first: openings are only written for an approved pattern.")
    rc, wc = reels.rcfg(app), mcfg(app)["write"]
    slug = next((b["slug"] for b in rc["books"] if b["slug"][:3] == book or b["slug"] == book), None)
    if slug is None:
        raise Declined(f"Book {book} is not one of the finished films.")
    try:
        info = reels.book_info(rc, slug)
    except (OSError, ValueError, KeyError, StopIteration):
        raise Declined(f"The files for book {book} could not be read.") from None
    code, allowed = slug[:3], rc["allowed_claims"] + checks.facts_allowed(conn, app)
    brief = {"book": {"code": code, "title": parts.book_names(rc).get(code) or slug, "theme": info["theme"], "chapters": info["chapters"]},
             "pattern": {k: p[k] for k in ("hook_type", "format", "template", "why")}, "count": wc["lines"], "allowed_claims": allowed, "banned": rc["banned"]}
    res = llm.call(wc["role"], user_content=json.dumps(brief, default=str), prompt_name=WRITE_PROMPT, schema=Openings, max_tokens=2000, app=app,
                   label="market openings", client=client, conn=conn)
    seen = [t for r in conn.execute("SELECT title, caption FROM market_item WHERE app=? AND pattern_id=?", (app, pattern_id_)) for t in r if t]
    lines = [l.strip() for l in dict.fromkeys(res.parsed.lines) if l.strip() and not sources._copies(l, seen)
             and not any(w.lower() in l.lower() for w in rc["banned"])]
    work = config.ROOT / rc["render_dir"] / "market" / pattern_id_
    if lines and checks.claims_ok(lines, allowed, rc["claims_scan"], work):  # something was flagged: find which lines
        lines = [l for l in lines if not checks.claims_ok([l], allowed, rc["claims_scan"], work)]
    judged, usd = False, res.cost_usd
    if len(lines) > 1 and (exam := judge.passed(conn, app)):
        try:
            lines, extra = judge.rank(lines, exam["model"], conn=conn, http=http, client=client, app=app)
            judged, usd = True, usd + extra
        except (llm.Stopped, llm.CapExceeded, RuntimeError):
            pass  # the judge could not run: the writer's order stands
    kept, now, out = lines[:wc["keep"]], db.iso(), []
    with db.tx(conn):
        for text in kept:
            pid = parts.part_id("opening", parts.normal(text))
            tags = {"part": "opening", "text": text, "book": code, "source": "market pattern", "pattern": pattern_id_, "hook_type": p["hook_type"]}
            conn.execute("INSERT OR IGNORE INTO asset(id,app,kind,theme,title,path,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                         (pid, app, "part", None, text, None, json.dumps(tags, sort_keys=True), "stored", now))
            if conn.execute("SELECT json_extract(tags,'$.pattern') FROM asset WHERE id=?", (pid,)).fetchone()[0] == pattern_id_:
                out.append({"id": pid, "text": text})
    if not out:
        return {"ok": False, "reason": f"None of the {len(res.parsed.lines)} lines written passed the checks.", "openings": [], "usd": round(usd, 4), "judged": judged}
    return {"ok": True, "openings": out, "usd": round(usd, 4), "judged": judged}


# ---- one card from one pattern ----------------------------------------------------------------------------------------

OPEN_CARD = ("waiting", "approved", "running", "paused")   # a card in these states still holds its place
DEAD_CARD = ("rejected", "declined")                       # a card in these states used nothing up
CARD_TEMPLATE_CHARS = 70
PATTERN_CARD_VIDEOS = 7   # one "Make a card" click makes this many reels, one a day


def _plans(conn, app: str, statuses: tuple, negate: bool = False) -> list[tuple]:
    """(mission row, reels.write input) of the reels cards in (or, with `negate`, not in) these statuses."""
    q = f"SELECT id, title, status, card FROM mission WHERE app=? AND lane='reels' AND status {'NOT ' if negate else ''}IN ({','.join('?' * len(statuses))}) ORDER BY created_at, id"
    return [(m, next((s.get("input") or {} for s in json.loads(m["card"] or "{}").get("steps") or [] if s.get("type") == "reels.write"), {})) for m in conn.execute(q, (app, *statuses))]


def pattern_cards(conn, app: str) -> dict[str, list[dict]]:
    """Pattern id to the cards made from it that are still waiting, approved, running or paused. A card belongs to a pattern through the
    `pattern` tag of the opening part its plan uses."""
    tagged = {r["id"]: r["p"] for r in conn.execute("SELECT id, json_extract(tags,'$.pattern') AS p FROM asset WHERE app=? AND kind='part' AND json_extract(tags,'$.pattern') IS NOT NULL", (app,))}
    out: dict[str, list[dict]] = {}
    for m, inp in _plans(conn, app, OPEN_CARD):
        for pid in dict.fromkeys(tagged[v["opening"]["id"]] for v in inp.get("plan") or [] if v.get("opening", {}).get("id") in tagged):
            out.setdefault(pid, []).append({"id": m["id"], "title": m["title"], "status": m["status"], "book": ((inp.get("books") or [""])[0])[:3]})
    return out


def card_format(rc: dict, p) -> str | None:
    """Our format for a pattern's market format, matched as the Editing grid matches them; one that cannot draw an opening line falls back to
    text_hook, else to the first format that can. None when no format can."""
    from cc import editing, mix
    ok = mix.hook_formats(rc)
    return next((f for f in editing.MARKET_FORMATS.get(p["format"], ("other",)) if f in ok), "text_hook" if "text_hook" in ok else ok[0] if ok else None)


def _ending(conn, app: str, rc: dict) -> dict | None:
    """The stored ending with the best measured watch ratio on the judged channel, else the first stored one (fixed order: by id)."""
    row = conn.execute("SELECT a.id, a.title FROM asset a LEFT JOIN part_result r ON r.part_id=a.id AND r.channel=? WHERE a.app=? AND a.kind='part' AND json_extract(a.tags,'$.part')='ending' "
                       "ORDER BY (r.posts_with_views > 0 AND r.mean_watch_ratio IS NOT NULL) DESC, r.mean_watch_ratio DESC, a.id LIMIT 1", (rc["judged_channel"], app)).fetchone()
    return {"id": row["id"], "text": row["title"]} if row else None


def _openings(conn, app: str, pid: str, code: str) -> list[dict]:
    """The stored openings for this pattern and book that no live reels card's plan uses, newest first."""
    used = {v["opening"]["id"] for _, inp in _plans(conn, app, DEAD_CARD, negate=True) for v in inp.get("plan") or [] if v.get("opening")}
    return [{"id": r["id"], "text": r["title"]} for r in conn.execute(
        "SELECT id, title FROM asset WHERE app=? AND kind='part' AND json_extract(tags,'$.part')='opening' AND json_extract(tags,'$.pattern')=? AND json_extract(tags,'$.book')=? ORDER BY rowid DESC",
        (app, pid, code)) if r["id"] not in used]


def _books_by_rest(conn, app: str, rc: dict) -> list[str]:
    """The pool's books, the one posted longest ago first (as `editing._free_book` orders them; a book never posted comes first)."""
    last = {r["book"]: r["at"] for r in conn.execute("SELECT book, MAX(COALESCE(posted_at, scheduled_at)) AS at FROM post_result WHERE app=? AND book IS NOT NULL GROUP BY book", (app,))}
    return [b["slug"] for b in sorted(rc["books"], key=lambda b: last.get(b["slug"][:3]) or "")]


def _sequence(order: list[str], have: dict[str, int], n: int) -> list[str]:
    """The books in turn (b1 b2 b3 b4 b1 …) for up to n videos; a book with no opening left drops out of the turn."""
    left, seq = dict(have), []
    while len(seq) < n and any(left[b] for b in order):
        for b in order:
            if left[b] and len(seq) < n:
                seq.append(b)
                left[b] -= 1
    return seq


def _evidence(conn, app: str, pid: str) -> str:
    rows = conn.execute("SELECT account_id, outlier FROM market_item WHERE app=? AND pattern_id=?", (app, pid)).fetchall()
    accounts = len({r["account_id"] for r in rows if r["account_id"]})
    outliers = [r["outlier"] for r in rows if r["outlier"] is not None]
    mid = statistics.median(outliers) if outliers else None
    used = f"is used in {accounts} account{'s' if accounts != 1 else ''}" if accounts else "comes from our market sweep"
    return used + (f" whose reels ran {round(mid, 2):g}x their usual views" if mid else "")


NUMBER_WORDS = {2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven"}


def pattern_card(conn, app: str, pattern_id_: str, client=None, http=None) -> dict:
    """One click on a pattern: one reels card of PATTERN_CARD_VIDEOS videos, one a day, across the books in the pool (the book posted longest ago first, then
    in turn, so a book comes back only after the others). The click is the owner's tick (a new or held pattern becomes approved). Each video has its own
    opening, written from the pattern for its own book (stored ones that no card uses are reused first; one write call per book that lacks them); the ending
    is the one best stored ending for all of them; each book's chapter is its least-used one. Built and settled as `mix.make` does; the critic's score sits on
    the card and the owner decides. Answers {"ok": True, "id", "title", "videos", "openings", "usd", "critic"} or {"ok": False, "reason", "usd"}."""
    from cc import brain, mix
    no = lambda why, usd=0.0: {"ok": False, "reason": why, "usd": round(usd, 4)}  # noqa: E731
    p = conn.execute("SELECT * FROM market_pattern WHERE id=? AND app=?", (pattern_id_, app)).fetchone()
    if p is None:
        return no("There is no such pattern.")
    if p["status"] == "rejected":
        return no("You rejected this pattern. Undo that first.")
    rc = reels.rcfg(app)
    fmt = card_format(rc, p)
    if fmt is None:
        return no("None of our formats can draw an opening line without a purchase, so this pattern cannot be tried.")
    if pattern_cards(conn, app).get(pattern_id_):
        return no("A card from this pattern is already waiting, approved, running or paused. Decide that one first.")
    names, infos = parts.book_names(rc), {}
    for slug in _books_by_rest(conn, app, rc):
        try:
            if chapters := reels.book_info(rc, slug)["chapters"]:
                infos[slug] = chapters
        except (OSError, ValueError, KeyError, StopIteration):
            continue  # a book whose files cannot be read is left out
    if len(infos) < 2:
        return no("Fewer than two books have finished films that can be read, so there is nothing to spread seven reels over.")
    end = _ending(conn, app, rc)
    if end is None:
        return no("No closing line is stored yet. Add one under Parts first; a new one is never written here.")
    if block := mix.card_block(conn, app):  # the review would turn every card down: say so before anything is ticked or paid for
        return no(block["reason"])
    if p["status"] != "approved":
        decide(conn, app, pattern_id_, "approve")
    before = conn.execute("SELECT COALESCE(MAX(id), 0) FROM spend").fetchone()[0]
    spent = lambda: conn.execute("SELECT COALESCE(SUM(usd), 0) FROM spend WHERE id>? AND provider='anthropic'", (before,)).fetchone()[0]  # noqa: E731
    gap, order, tried, unused = config.cfg()["limits"]["same_book_gap_days"], list(infos), set(), {}
    while True:
        k = len(order)
        n = PATTERN_CARD_VIDEOS if k >= gap else min(k, PATTERN_CARD_VIDEOS)  # fewer books than the gap: each once, never a book twice inside the gap
        need = Counter(order[i % k] for i in range(n))
        for slug in order:
            unused.setdefault(slug, _openings(conn, app, pattern_id_, slug[:3]))
            if len(unused[slug]) < need[slug] and slug not in tried:
                tried.add(slug)
                try:
                    out = write_openings(conn, app, pattern_id_, slug[:3], client=client, http=http)
                except Declined:
                    continue
                fresh = [o for o in out.get("openings", []) if o["id"] in {u["id"] for u in _openings(conn, app, pattern_id_, slug[:3])}]
                unused[slug] = fresh + [u for u in unused[slug] if u not in fresh]
        gone = [b for b in order if not unused[b]]
        if not gone:
            break
        order = [b for b in order if b not in gone]
        if len(order) < 2:
            return no("Fewer than two books got an opening line that passed the checks, so no card was made.", spent())
    seq = _sequence(order, {b: len(unused[b]) for b in order}, n)
    made, planned, plan, texts = Counter(), Counter(), [], []
    for slug in order:
        for r in conn.execute("SELECT json_extract(tags,'$.spec.chapter') AS ch FROM asset WHERE app=? AND kind='reel' AND json_extract(tags,'$.spec.book')=?", (app, slug)):
            made[(slug, r["ch"])] += 1
    for slug in seq:
        ch = min(infos[slug], key=lambda c: (made[(slug, c)] + planned[(slug, c)], c))
        planned[(slug, ch)] += 1
        opening = unused[slug].pop(0)
        try:
            (entry,), _ = mix.videos(conn, app, book=slug, chapter=ch, openings=[opening["id"]], endings=[end["id"]], fmt=fmt, channels=rc["default_channels"])
        except ValueError as e:
            return no(str(e), spent())
        plan.append({**entry, "book": slug})
        texts.append(opening["text"])
    t, word = p["template"], NUMBER_WORDS.get(len(plan), str(len(plan)))
    who = [names.get(b[:3]) or b for b in dict.fromkeys(seq)]
    why = (f"The pattern “{t}” {_evidence(conn, app, pattern_id_)}. This tests it with {word.lower()} reels, one a day, on "
           f"{', '.join(who[:-1]) + ' and ' + who[-1] if len(who) > 1 else who[0]}.")
    title = f"{word} reels on the pattern “{t if len(t) <= CARD_TEMPLATE_CHARS else t[:CARD_TEMPLATE_CHARS - 1].rstrip() + '…'}”"
    try:
        card, _ = mix.build_plan(conn, app, plan, fmt, None, why, p["hook_type"] if p["hook_type"] in HOOK_TYPES else None, title)
        mid = mix.settle(conn, app, card.from_source("Market", pattern_id_, pattern=t, hook=p["hook_type"] or ""), client)
    except ValueError as e:
        return no(str(e), spent())
    conn.execute("UPDATE mission SET title=? WHERE id=?", (title, mid))
    return {"ok": True, "id": mid, "title": title, "videos": len(plan), "openings": texts, "usd": round(spent(), 4), "critic": brain.owner_critic(conn, mid)}


# ---- a free refresh of the app's numbers -----------------------------------------------------------------------------------

REFRESH_KEY = "collect.refresh"
REFRESH_STALE_S = 600   # a refresh that says "running" for longer than this died with its process


def refresh_state(conn) -> dict | None:
    """{"state": "running"|"idle", "started_at", "finished_at", "errors"}, None when it never ran. A run that started over ten minutes ago and never finished is idle."""
    raw = db.get_setting(conn, REFRESH_KEY)
    if not raw:
        return None
    s = json.loads(raw)
    if s.get("state") == "running" and not (s.get("started_at") or "") > db.iso(db.utcnow() - timedelta(seconds=REFRESH_STALE_S)):
        s = {**s, "state": "idle"}
    return s


def _plain_reason(error: str) -> str:
    head, sep, rest = (error or "").partition(": ")
    return (rest if sep and head.isidentifier() else error)[:140]


def _refresh(app: str, started: str) -> None:
    from cc import collect, constitution, state
    conn, errors = db.connect(), []
    try:
        try:
            for name, r in collect.run(conn, app, list(state.SOURCES)).items():
                if r.get("error"):
                    errors.append({"source": constitution.HEALTH_NAMES.get(f"source:{name}", name), "reason": _plain_reason(r["error"])})
        except Exception as e:  # noqa: BLE001  (the state must never stay "running")
            errors.append({"source": "the numbers", "reason": _plain_reason(config.redact(f"{type(e).__name__}: {e}"))})
        db.set_setting(conn, REFRESH_KEY, json.dumps({"state": "idle", "started_at": started, "finished_at": db.iso(), "errors": errors}))
    finally:
        conn.close()


def start_refresh(app: str) -> dict:
    """Pull the five number sources once (free) in a daemon thread and return at once; a second call while it runs starts nothing."""
    conn = db.connect()
    try:
        with db.tx(conn):
            if (cur := refresh_state(conn)) and cur["state"] == "running":
                return {"ok": True, "state": "running"}
            db.set_setting(conn, REFRESH_KEY, json.dumps({"state": "running", "started_at": (started := db.iso()), "finished_at": None, "errors": []}))
    finally:
        conn.close()
    threading.Thread(target=_refresh, args=(app, started), daemon=True, name="numbers-refresh").start()
    return {"ok": True, "state": "running"}


def status(conn, app: str) -> dict:
    """The totals `cc market status` prints: what is stored, what is left to decode, the pattern ticks and the last run."""
    n = lambda w="": conn.execute(f"SELECT COUNT(*) FROM market_item WHERE app=?{w}", (app,)).fetchone()[0]  # noqa: E731
    return {"captured": n(), "kept": n(" AND kept=1"), "decoded": n(" AND kept=1 AND dna IS NOT NULL"), "left_to_decode": n(" AND kept=1 AND dna IS NULL AND title IS NOT NULL"),
            "accounts": conn.execute("SELECT COUNT(DISTINCT account_id) FROM market_item WHERE app=?", (app,)).fetchone()[0],
            "patterns": {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) AS n FROM market_pattern WHERE app=? GROUP BY status", (app,))},
            "last_sweep": conn.execute("SELECT MAX(fetched_at) FROM market_item WHERE app=?", (app,)).fetchone()[0], "run": run_state(conn, app)}


# ---- a run ------------------------------------------------------------------------------------------------------------

def run_state(conn, app: str | None = None) -> dict:
    """This app's run. Other apps keep theirs. With no app, the only stored state."""
    return runstate.one(conn, RUN_KEY, app)


def _patch(conn, app: str, **fields) -> None:
    runstate.patch(conn, RUN_KEY, app, **fields)


running = runstate.running


def claim(conn, app: str) -> None:
    """Take the single flight: refuses while the stop switch is on or a run is going."""
    runstate.claim(conn, RUN_KEY, app, "sweep", Declined)


STEPS = {"sweep": sweep, "gate": gate, "decode": decode, "patterns": patterns}


def _after(conn, app: str):
    def on_step(step: str, out: dict):
        if step in ("decode", "patterns"):
            _patch(conn, app, spent_usd=round(sum(out[k]["spent_usd"] for k in ("decode", "patterns") if k in out), 4))
            if out[step]["stop_kind"] in ("stop", "cap"):
                return "stopped", out[step]["stopped"]
        elif step == "sweep" and out[step]["stopped"]:
            return None, out[step]["stopped"]
    return on_step


def run(app: str, claimed: bool = False) -> dict:
    """sweep, gate, decode, patterns, in order, on its own connection (it runs in a background thread). Records state, step and spend in the
    `market.run` setting; stops between steps when the stop switch goes on."""
    conn = db.connect()
    try:
        if not claimed:
            claim(conn, app)
        return runstate.run_steps(conn, RUN_KEY, app, STEPS, _after(conn, app))
    finally:
        conn.close()


def start_run(app: str) -> dict:
    """Claim the single flight, start the run in a daemon thread and return at once."""
    conn = db.connect()
    try:
        claim(conn, app)
    finally:
        conn.close()
    return runstate.start_thread("market-run", run, app)


# ---- paid pull (Instagram, TikTok, the ad library) ------------------------------------------------------------------

def _paid(app: str) -> dict:
    return mcfg(app).get("paid") or {}


def _price(usd_per_1000: float, n: int) -> float:
    return max(0.01, round(usd_per_1000 * n / 1000 + 0.005, 2))


PAID = ("instagram", "tiktok", "ad_library")


def pull_plan(app: str, only: str | None = None) -> list[dict]:
    """The three paid sources (or `only` one) and the maximum each run may spend. From the market config, not from a model."""
    cfg = _paid(app)
    n = int(cfg.get("items") or 40)
    out = []
    for name in PAID:
        if only and name != only:
            continue
        spec = cfg.get(name) or {}
        if not spec.get("actor"):
            continue
        out.append({"platform": name, "actor": spec["actor"], "n": n, "max_usd": _price(float(spec["usd_per_1000"]), n),
                    "unit": f"${spec['usd_per_1000']:.2f} per 1,000"})
    return out


SOURCE_WORDS = {"instagram": "Instagram", "tiktok": "TikTok", "ad_library": "ad-library"}


def pull_card(conn, app: str, only: str | None = None):
    """A waiting card that buys the three paid sources (or `only` one, for one lane). Nothing runs until the owner says yes."""
    from cc.missions import Buy, Card, Step
    plan = pull_plan(app, only)
    if not plan:
        raise ValueError(f"This app has no paid source {only!r} configured." if only else "This app has no paid sources configured.")
    buys = [Buy(provider="apify", what=f"{p['n']} {p['platform'].replace('_', ' ')} records", why=f"The actor {p['actor']}, {p['unit']}.",
                unit_price=p["unit"], max_usd=p["max_usd"]) for p in plan]
    total = round(sum(b.max_usd for b in buys), 2)
    words = [SOURCE_WORDS.get(p["platform"], p["platform"]) for p in plan]
    said = words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]
    return Card(result=f"Pull {said} records, at most ${total:.2f}", lane="system", theme="market_pull",
                why="Paid records for the market: reels and live ads, stored with their platform. Ads keep how many days they have been live. Spoken words, when the file comes back, are read on this Mac.",
                buys=buys, steps=[Step(type="market.ingest", input={"sources": plan})], lock_keys=[f"market:pull:{only}" if only else "market:pull"], cooldown_days=7,
                cites=[], checks=[])


def _days_live(started: str | None) -> int | None:
    if not started:
        return None
    try:
        d = datetime.fromisoformat(started.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return max(0, (db.utcnow() - d).days)


def whisper(video: Path) -> str:
    """Words spoken in a local video, from whisper-cli. An empty string when the tool or the file is missing. Tests replace this."""
    if not video.is_file():
        return ""
    out = video.with_suffix("")
    try:
        subprocess.run(["whisper-cli", "-f", str(video), "-otxt", "-of", str(out), "-np"], check=False, capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    text = Path(str(out) + ".txt")
    return text.read_text(errors="replace")[:4000].strip() if text.is_file() else ""


def store_paid(conn, app: str, platform: str, items: list[dict]) -> int:
    """Rows into market_item. Ads keep days live. A transcript already on the item is stored so a later decode can cite it."""
    now, n = db.iso(), 0
    kind = "ad" if platform == "ad_library" else "organic"
    for item in items:
        url = item.get("url") or ""
        vid = hashlib.sha1(url.encode()).hexdigest()[:12] if url else hashlib.sha1(repr(item.get("caption", "")).encode()).hexdigest()[:12]
        iid = item_id(platform, vid)
        days = item.get("days_live")
        if days is None and platform == "ad_library":
            days = _days_live(item.get("started_at") or item.get("posted_at"))
        spoken = (item.get("transcript") or "").strip()
        row = dict(platform=platform, kind=kind, url=url[:300], video_id=vid, account_id=item.get("account_id"), account=item.get("account"),
                   account_url=item.get("account_url"), account_subs=item.get("author_followers"), account_usual_views=item.get("account_usual_views"),
                   title=(item.get("caption") or "")[:180], caption=(item.get("caption") or "")[:CAP_DESCRIPTION], thumb=item.get("thumb"), query=item.get("query"),
                   views=item.get("views"), likes=item.get("likes"), comments=item.get("comments"), posted_at=item.get("posted_at") or item.get("started_at"),
                   length_s=item.get("length_s"), transcript=spoken or None, days_live=days, fetched_at=now)
        old = conn.execute("SELECT id FROM market_item WHERE id=?", (iid,)).fetchone()
        if old:
            conn.execute(f"UPDATE market_item SET {', '.join(f'{k}=?' for k in row)} WHERE id=?", (*row.values(), iid))
        else:
            row.update(id=iid, app=app, first_seen=now)
            conn.execute(f"INSERT INTO market_item({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
        n += 1
    return n


@jobs.handler("market.ingest", gated=True)
def ingest(ctx: jobs.Ctx) -> dict:
    """The priced card's step: one Apify run per source, then the rows. A video file is transcribed on this Mac. Dry run buys nothing."""
    if ctx.dry_run:
        return {"dry_run": True, "sources": [s["platform"] for s in ctx.input.get("sources") or []]}
    stored, spent = 0, 0.0
    for src in ctx.input.get("sources") or []:
        # One receipt per source (REVIEW R39): a retry never buys a finished source again, a failed run's cost is recorded, and the money of the
        # sources already bought is on record even when a later one fails.
        def do(src=src) -> dict:
            try:
                got = sources.apify_run(src["actor"], src.get("actor_input") or {"resultsLimit": src["n"]}, int(src["n"]), float(src["max_usd"]))
            except (sources.RunFailed, sources.OverBudget) as e:
                if e.usd > 0:
                    db.add_spend(ctx.conn, "apify", e.usd, app=ctx.job["app"], mission_id=ctx.job["mission_id"], job_id=ctx.job["id"], label=f"market.ingest:{src['platform']}")
                raise
            if got["usd"] > 0:
                db.add_spend(ctx.conn, "apify", got["usd"], app=ctx.job["app"], mission_id=ctx.job["mission_id"], job_id=ctx.job["id"], label=f"market.ingest:{src['platform']}")
            return got

        def done(src=src):
            return json.loads(ctx.conn.execute("SELECT output FROM job WHERE id=?", (ctx.job["id"],)).fetchone()["output"] or "{}").get(f"apify:{src['platform']}")
        got = jobs.external_write(ctx, f"apify:{src['platform']}", do, done)
        if got.get("stored") is not None:  # settled on an earlier try: its rows were stored then
            spent += got["usd"]
            continue
        spent += got["usd"]
        items = []
        for item in got["items"]:
            if item.get("video_url") and not item.get("transcript"):
                path = Path(item["video_url"])
                if path.is_file():
                    item = {**item, "transcript": whisper(path)}
            items.append(item)
        since = db.iso()
        n = store_paid(ctx.conn, ctx.job["app"], src["platform"], items)
        stored += n
        from cc import market_lanes  # the paid lanes' cards (late: market_lanes imports this module)
        market_lanes.paid_found(ctx.conn, ctx.job["app"], src["platform"], since, ctx.job["mission_id"], got["usd"])
        out = json.loads(ctx.conn.execute("SELECT output FROM job WHERE id=?", (ctx.job["id"],)).fetchone()["output"] or "{}")
        out[f"apify:{src['platform']}"] = {"usd": got["usd"], "stored": n}  # the receipt shrinks to what a retry needs: no rows to buy or store again
        jobs._set_output(ctx, out)
    event(ctx.conn, ctx.job["app"], "Paid records stored", f"{stored} records from the priced card, ${spent:.2f}")
    return {"stored": stored, "usd": round(spent, 4)}


def propose_pull(conn, app: str, client=None, only: str | None = None) -> dict:
    """Build the priced card, review it and score it. It waits for a yes. A missing Apify key is said in plain words."""
    from cc import mix
    try:
        card = pull_card(conn, app, only).from_source("Market" if only else "Settings", f"market_pull:{only}" if only else "market_pull")
        mid = mix.settle(conn, app, card, client)
    except ValueError as e:
        return {"ok": False, "reason": str(e)}
    title = conn.execute("SELECT title FROM mission WHERE id=?", (mid,)).fetchone()["title"]
    return {"ok": True, "id": mid, "title": title, "max_usd": round(sum(b.max_usd for b in card.buys), 2)}
