"""Per-post results for posts already in the post table. GET only. One cumulative row per post per day in metric_daily
(source postiz or meta, dim post:<post id>), so the daily rows draw the growth curve.
    python -m cc.posts --app demo --weeks 8"""
import argparse
import json
import sys
import time
from datetime import datetime, timedelta

import httpx

from cc import config, db, youtube

POSTIZ_DEFAULT_URL = "https://api.postiz.com/public/v1"
GONE_DAYS = 7  # a post the platform reports deleted (`posts.gone.<id>`), or has no numbers for (`posts.empty.<id>`), is not asked again for this many days
POSTIZ_LABELS = {"views": "views", "impressions": "views", "likes": "likes", "reactions": "likes",
                 "comments": "comments", "shares": "shares", "saves": "saves", "outbound clicks": "clicks",
                 "pin clicks": "pin_clicks", "average view duration": "avg_watch_time_ms", "avg view duration": "avg_watch_time_ms"}
# YouTube's average view duration, when Postiz sends it, is in seconds. Instagram's own field is already milliseconds.
_SECONDS = {"avg_watch_time_ms"}
IG_NAMES = {"ig_reels_avg_watch_time": "avg_watch_time_ms", "saved": "saved"}
FB_NAMES = {"fb_reels_total_plays": "views", "total_video_views": "views",  # the second is a regular Page video (not a Reel)
             "post_video_avg_time_watched": "avg_watch_time_ms"}


class NoNumbers(ValueError):
    """The platform answered but has no number we read for this post (an empty Postiz reply, or Instagram refusing every metric)."""


def _postiz(http: httpx.Client, base: str, key: str, post_id: str, days: int = 7) -> dict[str, float]:
    """`date` is required by Postiz: how many days back to read. It must reach back to the post, or the reply is empty."""
    for _ in range(2):
        r = http.get(f"{base}/analytics/post/{post_id}", params={"date": days}, headers={"Authorization": key})
        if r.status_code != 429:
            break
        time.sleep(min(int(r.headers.get("retry-after") or 5), 5))  # a rate limit waits briefly; the next run carries on
    r.raise_for_status()
    out: dict[str, float] = {}
    for item in r.json() or []:
        metric, points = POSTIZ_LABELS.get(str(item.get("label", "")).lower()), item.get("data") or []
        if metric and points:
            value = float(points[-1]["total"])
            if metric in _SECONDS:
                value *= 1000  # seconds -> milliseconds, matching the Instagram field
            out.setdefault(metric, value)  # the first label wins (Impressions can appear twice)
    if not out:
        raise NoNumbers("reply has no number we read; labels: " + (", ".join(str(i.get("label")) for i in r.json() or [])[:100] or "none"))
    return out


def _graph_error(e: httpx.HTTPStatusError) -> str:
    """Meta's own error text (it never holds the token), not the exception's, which carries the request URL."""
    try:
        return str(e.response.json()["error"]["message"])[:150]
    except (ValueError, KeyError, TypeError):
        return f"HTTP {e.response.status_code}"


class _Graph:
    def __init__(self, http: httpx.Client, version: str, token: str):
        self.http, self.base, self.token = http, f"https://graph.facebook.com/{version}/", token

    def get(self, path: str, token: str | None = None, **params) -> dict:
        r = self.http.get(self.base + path, params={**params, "access_token": token or self.token})
        r.raise_for_status()
        return r.json()

    def post(self, path: str, token: str | None = None, **kw) -> dict:
        r = self.http.post(self.base + path, params={"access_token": token or self.token}, **kw)
        r.raise_for_status()
        return r.json()

    def instagram(self, media_id: str) -> dict[str, float]:
        out: dict[str, float] = {}
        why = ""
        for metrics in ("views,reach,ig_reels_avg_watch_time,saved,shares", "views,reach", "reach"):
            try:
                data = self.get(f"{media_id}/insights", metric=metrics).get("data", [])
            except httpx.HTTPStatusError as e:
                why = _graph_error(e)
                continue  # some media types refuse some metrics; try the smaller set
            for i in data:
                out[IG_NAMES.get(i["name"], i["name"])] = float((i.get("values") or [{}])[0].get("value") or 0)
            break
        else:
            raise NoNumbers("Instagram refused every insights metric: " + why)
        try:
            counts = self.get(media_id, fields="like_count,comments_count")
            out.update(likes=float(counts.get("like_count") or 0), comments=float(counts.get("comments_count") or 0))
        except httpx.HTTPStatusError:
            pass
        return out

    def facebook(self, video_id: str, page_token: str) -> dict[str, float]:
        out: dict[str, float] = {}
        data = self.get(f"{video_id}/video_insights", token=page_token).get("data", [])
        for i in data:
            value = (i.get("values") or [{}])[0].get("value")
            if i["name"] in FB_NAMES and isinstance(value, (int, float)):
                out[FB_NAMES[i["name"]]] = float(value)
            elif i["name"] == "post_video_likes_by_reaction_type" and isinstance(value, dict):
                out["likes"] = float(sum(value.values()))
            elif i["name"] == "post_video_social_actions" and isinstance(value, dict):
                out["comments"], out["shares"] = float(value.get("COMMENT", 0)), float(value.get("SHARE", 0))
        if not out:
            raise NoNumbers("reply has no number we read; names: " + (", ".join(str(i.get("name")) for i in data)[:100] or "none"))
        return out


def collect_posts(conn, app: str, weeks: int = 8, http: httpx.Client | None = None, pause: float = 0.5,
                  budget_s: float = 120.0) -> dict:
    """Read live numbers for posts from the last `weeks` weeks, least recently read first. Stops after `budget_s`
    seconds (the next run continues). A post the platform reports gone (404/410) is skipped for GONE_DAYS."""
    now, started = db.utcnow(), time.monotonic()
    rows = conn.execute(
        "SELECT p.id, p.channel, p.platform_post_id, p.url, COALESCE(p.posted_at, p.scheduled_at) AS at FROM post p WHERE p.app=? AND p.platform_post_id IS NOT NULL "
        "AND COALESCE(p.posted_at, p.scheduled_at) BETWEEN ? AND ? "
        "AND NOT EXISTS (SELECT 1 FROM setting s WHERE s.key IN ('posts.gone.'||p.id, 'posts.empty.'||p.id) AND s.value>?) "
        "ORDER BY COALESCE((SELECT MAX(m.fetched_at) FROM metric_daily m WHERE m.app=p.app AND m.dim='post:'||p.id), '') ASC",
        (app, db.iso(now - timedelta(weeks=weeks)), db.iso(now), db.iso(now - timedelta(days=GONE_DAYS))[:10])).fetchall()
    out = {"posts": len(rows), "written": 0, "errors": 0, "by_source": {"postiz": 0, "meta": 0, "youtube": 0}, "missing_secrets": [], "error_samples": []}

    def secret(name: str, default: str | None = None) -> str | None:
        try:
            return config.secret(name)
        except config.MissingSecret:
            if default is None and name not in out["missing_secrets"]:
                out["missing_secrets"].append(name)
            return default

    def fail(post_id: str, why: str) -> None:
        out["errors"] += 1
        sample = f"{post_id.rpartition(':')[2]}: {why}"  # one sample per channel and reason
        if len(out["error_samples"]) < 10 and sample not in out["error_samples"]:
            out["error_samples"].append(sample)

    client = http or httpx.Client(timeout=30)
    key, base = secret("POSTIZ_API_KEY"), (secret("POSTIZ_API_URL", POSTIZ_DEFAULT_URL) or "").rstrip("/")
    token, page_id = secret("META_ACCESS_TOKEN"), secret("META_PAGE_ID")
    version = secret("META_GRAPH_VERSION", "v25.0") or "v25.0"
    graph = _Graph(client, version if version.startswith("v") else "v" + version, token) if token else None
    page_token, yt_token, today = None, None, db.iso()[:10]
    for row in rows:
        if time.monotonic() - started > budget_s:
            out["stopped"] = f"time budget of {budget_s:.0f}s reached; the rest is read on the next run"
            break
        meta = row["platform_post_id"].isdigit() and row["channel"] in ("instagram", "facebook")
        yt = row["channel"] == "youtube" and youtube.is_local_id(row["url"], row["platform_post_id"])  # a Postiz YouTube id is never read as a video id
        source = "youtube" if yt else "meta" if meta else "postiz"
        try:
            if yt:
                try:
                    yt_token = yt_token or youtube.access_token(conn, client)
                except youtube.NotSignedIn as e:
                    fail(row["id"], str(e))
                    continue
                numbers = youtube.analytics(client, yt_token, row["platform_post_id"], row["at"][:10], today)
                if not numbers:
                    raise NoNumbers("YouTube Analytics has no numbers for this video yet")
            elif (graph is None) if meta else (key is None):
                fail(row["id"], "missing secret for " + source)
                continue
            elif not meta:
                numbers = _postiz(client, base, key, row["platform_post_id"], max(7, (now - datetime.fromisoformat(row["at"])).days + 2))
            elif row["channel"] == "instagram":
                numbers = graph.instagram(row["platform_post_id"])
            elif page_id:
                page_token = page_token or graph.get(page_id, fields="access_token")["access_token"]
                numbers = graph.facebook(row["platform_post_id"], page_token)
            else:
                fail(row["id"], "missing secret for meta page")
                continue
            for metric, value in numbers.items():
                db.upsert_metric(conn, app, today, source, metric, value, f"post:{row['id']}")
                out["written"] += 1
            out["by_source"][source] += bool(numbers)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError) as e:  # RuntimeError: YouTube's own error text
            status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else None
            if status in (404, 410):  # deleted on the platform: not retried for GONE_DAYS
                db.set_setting(conn, f"posts.gone.{row['id']}", today)
            elif isinstance(e, NoNumbers):  # without this, posts that never answer sort first on every run and starve the rest
                db.set_setting(conn, f"posts.empty.{row['id']}", today)
            fail(row["id"], f"HTTP {status}" if status else str(e) if isinstance(e, (ValueError, RuntimeError)) else type(e).__name__)
        time.sleep(pause)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m cc.posts")
    ap.add_argument("--app", required=True)
    ap.add_argument("--weeks", type=int, default=8)
    args = ap.parse_args()
    with db.connect() as conn:
        db.init_db(conn)
        result = collect_posts(conn, args.app, args.weeks)
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
