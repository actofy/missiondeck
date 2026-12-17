"""Can this card be measured at all? Pure rules over stored numbers, no model, no network.

Phase 1a (R83 R84 R85 R77): refuse a card whose metric nobody collects, or whose sample cannot arrive by its decide-on date;
scale the minimum sample to the window; show "no data" and never 0; pass and stop lines from a bootstrap of our own history.
"""
import math
import random
import statistics
from datetime import date, datetime, timedelta

from cc import db, links

RECENT_DAYS = 35
RATE_DAYS = 28
BASE_WINDOW = 28          # min_sample figures are written for a 28-day read; a shorter window scales them down
MIN_POSTS_FOR_RATE = 3    # fewer posts than this and a views rate is a guess: the rule stays silent
MIN_DAYS_FOR_RATE = 7
# A target metric that needs a collector. Each is (source, metric) rows in metric_daily; a card on it is refused until such rows exist.
NEEDS_ROWS: dict[str, tuple[str, str]] = {
    "stores.play_installs_per_day": ("play", "installs"),
    "web.organic_clicks": ("search_console", "clicks"),
    "youtube.watch_time": ("youtube", "watch_time"),
    "youtube.estimated_minutes_watched": ("youtube", "watch_time"),
    "stores.impressions_per_day": ("asc", "store_impressions"),
    "stores.conversion": ("asc", "page_views"),
}
COVERAGE = 0.8           # a read needs rows for at least this share of its window's days
NO_DATA = "no data"


def shown(value, sample: int | float | None = None) -> str:
    """A number for a screen. A value that was never read is "no data", never 0."""
    if value is None or (sample is not None and sample <= 0 and not value):
        return NO_DATA
    return f"{value:g}" if isinstance(value, (int, float)) else str(value)


def _since(days: int) -> str:
    return (db.utcnow().date() - timedelta(days=days)).isoformat()


def has_rows(conn, app: str, source: str, metric: str, days: int = RECENT_DAYS) -> bool:
    return conn.execute("SELECT 1 FROM metric_daily WHERE app=? AND source=? AND metric=? AND day>=? LIMIT 1", (app, source, metric, _since(days))).fetchone() is not None


def uncollected(conn, app: str, metric: str | None) -> str | None:
    """Why this metric cannot be judged (nothing collects it, or it has no rows lately); None when it can."""
    need = NEEDS_ROWS.get(metric or "")
    if need is None or has_rows(conn, app, *need):
        return None
    return f"{metric} cannot be judged: no {need[0]} {need[1]} rows in the last {RECENT_DAYS} days (nothing collects it yet); it would read as no data, so the card could only end inconclusive"


def scaled_min_sample(min_sample: int | None, window_days: int | None, base: int = BASE_WINDOW) -> int | None:
    """A minimum sample written for a 28-day read, scaled down to a shorter window (at least 1)."""
    if min_sample is None or not window_days or window_days >= base:
        return min_sample
    return max(1, math.ceil(min_sample * window_days / base))


def window_days(card, today: date | None = None) -> int | None:
    """Days from today to the card's decide-on date, counting a posting run's own length; None without a date."""
    try:
        end = date.fromisoformat((card.decide_on or "")[:10])
    except ValueError:
        return None
    return max(0, (end - (today or db.utcnow().date())).days)


def _posts_planned(card) -> int:
    n = sum(p.count for p in card.publishes) * max(1, card.days)
    return n


def _per_post_views(conn, app: str) -> list[float]:
    rows = conn.execute("SELECT MAX(value) v FROM metric_daily WHERE app=? AND dim LIKE 'post:%' AND metric='views' AND day>=? GROUP BY dim", (app, _since(90))).fetchall()
    return [r["v"] for r in rows]


def _per_day(conn, app: str, source: str, metric: str) -> tuple[float | None, int]:
    """(average a day over the last 28 days, days that have a row); None when fewer than a week has data."""
    r = conn.execute("SELECT SUM(value) s, COUNT(DISTINCT day) n FROM metric_daily WHERE app=? AND source=? AND metric=? AND dim='' AND day>=?", (app, source, metric, _since(RATE_DAYS))).fetchone()
    n = r["n"] or 0
    return ((r["s"] or 0) / n if n >= MIN_DAYS_FOR_RATE else None), n


def expected_sample(conn, app: str, card) -> float | None:
    """How big a sample this card can reach by its decide-on date, from the volume we have really seen; None when we cannot say."""
    metric = card.target_metric or ""
    if metric == "reels.views_per_post":  # its sample is posts, and the plan says how many will be made
        return float(_posts_planned(card))
    if metric.startswith(("reels.", "youtube.", "pins.")):
        views = _per_post_views(conn, app)
        if len(views) < MIN_POSTS_FOR_RATE:
            return None
        return statistics.median(views) * _posts_planned(card)
    days = window_days(card)
    if days is None:
        return None
    if metric.startswith("stores."):
        rate, _ = _per_day(conn, app, "asc", "page_views" if metric == "stores.conversion" else "store_impressions")
    else:
        rate, _ = _per_day(conn, app, "posthog", "installs")
    return None if rate is None else rate * days


def min_detectable_lift(baseline: float, n: float) -> float | None:
    """The smallest relative lift of a rate (0 < baseline < 1) that n samples can show (about 80% power): 2.8 x its standard error."""
    if not 0 < baseline < 1 or n <= 0:
        return None
    return 2.8 * math.sqrt(baseline * (1 - baseline) / n) / baseline


def admission(conn, app: str, card) -> list[str]:
    """Reasons to refuse a card that cannot be measured. Empty means measurable. Silent when we have no volume numbers to judge by."""
    if card.target_metric is None:
        return []
    out = []
    if why := uncollected(conn, app, card.target_metric):
        out.append(why)
    need = scaled_min_sample(card.min_sample, window_days(card))
    got = expected_sample(conn, app, card)
    if need and got is not None and got < need:
        out.append(f"its minimum sample ({need}) cannot arrive by {card.decide_on}: at the volume we have seen it reaches about {got:.0f}. Lengthen the window, post more, or pick a metric with more volume")
    elif got is not None and card.baseline and card.success_at and card.success_at > card.baseline:
        mde = min_detectable_lift(card.baseline, got)
        lift = card.success_at / card.baseline - 1
        if mde is not None and lift < mde:
            out.append(f"its pass line is +{lift:.0%} but about {got:.0f} samples can only show +{mde:.0%}; set the pass line near 2x the baseline")
    return out


def bootstrap_lines(history: list[float], n: int, *, pass_q: float = 0.9, stop_q: float = 0.1, iters: int = 2000, seed: int = 7) -> dict:
    """Pass and stop lines for the median of n new posts, from our own history: resample n posts from it many times and take the
    pass_q and stop_q quantiles of the medians. With no real lift a card passes about (1 - pass_q) of the time (R85)."""
    if len(history) < 2 or n < 1:
        raise ValueError("a bootstrap needs at least 2 past posts and 1 planned post")
    rng = random.Random(seed)
    meds = sorted(statistics.median(rng.choices(history, k=n)) for _ in range(iters))
    q = lambda p: meds[min(len(meds) - 1, int(p * len(meds)))]  # noqa: E731
    return {"baseline": round(statistics.median(history), 4), "success_at": round(q(pass_q), 4), "kill_at": round(q(stop_q), 4)}


# ---- go-live: when a change really started (R29, R30) ----------------------------------------------------------------

MEASURE_AFTER_DELIVERY_DAYS = 28


def gh_pr(url: str) -> dict | None:
    """What GitHub says about a pull request, read-only: {"state", "merged_at"}; None when gh cannot answer. A thin wrapper of
    `merge_watch.pr_state` (the one reader). Tests replace this; nothing here can merge, comment or push."""
    from cc import merge_watch
    st = merge_watch.pr_state(url)
    return None if st is None else {"state": st["state"], "merged_at": st["merged_at"]}


def go_live(reference: str | None, delivered_at: str, today: datetime | None = None) -> dict:
    """When the 28-day read of a delivered change may run. {"wait": ISO time or None, "why", "started"}.
    A pull request that is not merged is not delivered: wait a day and ask again. One closed without a merge never will be: `closed` carries its link
    and the caller stops the card. A merged one counts from the merge."""
    now = today or db.utcnow()
    url = links.canonical_pr(reference)
    started = delivered_at
    if url:
        pr = gh_pr(url)
        if pr is None:
            return {"wait": db.iso(now + timedelta(hours=6)), "why": "GitHub could not be asked about the pull request; trying again in 6 hours", "started": None}
        if pr["state"] == "CLOSED":
            return {"wait": None, "closed": url, "why": f"the pull request was closed without a merge: {url}", "started": None}
        if pr["state"] != "MERGED":
            return {"wait": db.iso(now + timedelta(days=1)), "why": f"the pull request is {str(pr['state']).lower()}, not merged: the change is not live, so nothing is measured", "started": None}
        started = pr["merged_at"] or delivered_at
    try:
        due = datetime.fromisoformat(started.replace("Z", "+00:00")) + timedelta(days=MEASURE_AFTER_DELIVERY_DAYS)
    except ValueError:
        return {"wait": None, "why": "", "started": started}
    if due.tzinfo is None:
        due = due.replace(tzinfo=now.tzinfo)
    if now < due:
        return {"wait": db.iso(due), "why": f"live since {started[:10]}; the result is read at {due.date().isoformat()} (28 days)", "started": started}
    return {"wait": None, "why": "", "started": started}


# ---- attribution and installs (R76, R78) -----------------------------------------------------------

def _sum(conn, app: str, source: str, metric: str, dim: str, since: str, until: str) -> float | None:
    r = conn.execute("SELECT SUM(value) s, COUNT(*) n FROM metric_daily WHERE app=? AND source=? AND metric=? AND dim=? AND day>? AND day<=?", (app, source, metric, dim, since, until)).fetchone()
    return r["s"] if r["n"] else None


def install_row(conn, app: str, week_end: str | None = None, days: int = 7) -> dict:
    """R78: the same week's installs from the three places that count them, side by side. A place with no rows is None ("no data"), never 0.
    Apple counts first-time downloads, PostHog counts installs the app reported, RevenueCat's new customers are a 28-day total (shown as such).
    `spread` is the biggest over the smallest of the places that have data."""
    end = week_end or (db.utcnow().date() - timedelta(days=1)).isoformat()  # the last complete day
    since = (date.fromisoformat(end) - timedelta(days=days)).isoformat()
    apple, posthog = _sum(conn, app, "asc", "downloads", "", since, end), _sum(conn, app, "posthog", "installs", "", since, end)
    rc = conn.execute("SELECT value FROM metric_daily WHERE app=? AND source='revenuecat' AND metric='new_customers_28d' AND dim='' AND day<=? ORDER BY day DESC LIMIT 1", (app, end)).fetchone()
    per_week_rc = None if rc is None else round(rc["value"] * days / 28, 1)
    have = [v for v in (apple, posthog, per_week_rc) if v]
    return {"week_end": end, "days": days, "apple_first_downloads": apple, "posthog_installs": posthog, "revenuecat_new_customers_per_week": per_week_rc,
            "revenuecat_28d_total": None if rc is None else rc["value"], "spread": round(max(have) / min(have), 1) if len(have) >= 2 else None}


def install_sources(conn, app: str, days: int = 7, end: str | None = None) -> dict:
    """R76: Apple first-time downloads by Source Type and by campaign link code, from the dimensions the collector now keeps.
    `unknown_share` counts downloads Apple labels "Unavailable" and those with no Source Type at all; None when there are no downloads."""
    end = end or (db.utcnow().date() - timedelta(days=1)).isoformat()  # the last complete day
    since = (date.fromisoformat(end) - timedelta(days=days)).isoformat()
    rows = conn.execute("SELECT dim, SUM(value) v FROM metric_daily WHERE app=? AND source='asc' AND metric='downloads' AND day>? AND day<=? AND (dim='' OR dim LIKE 'source_type:%' OR dim LIKE 'campaign:%') GROUP BY dim",
                        (app, since, end)).fetchall()
    total = next((r["v"] for r in rows if r["dim"] == ""), None)
    by_type = {r["dim"].split(":", 1)[1]: r["v"] for r in rows if r["dim"].startswith("source_type:")}
    by_campaign = {r["dim"].split(":", 1)[1]: r["v"] for r in rows if r["dim"].startswith("campaign:")}
    unknown = None
    if total:
        known = sum(v for k, v in by_type.items() if k.lower() != "unavailable")
        unknown = round(max(0.0, total - known) / total, 3)
    return {"downloads": total, "by_source_type": by_type, "by_campaign": by_campaign, "unknown_share": unknown}


def weekly_digest_lines(conn, app: str) -> list[str]:
    """The lines the weekly digest carries for attribution and installs. The digest (cc/alerts.py) adds these; this module only words them."""
    src, row = install_sources(conn, app), install_row(conn, app)
    share = NO_DATA if src["unknown_share"] is None else f"{src['unknown_share']:.0%}"
    show = lambda v: NO_DATA if v is None else f"{v:g}"  # noqa: E731
    return [f"Installs this week: Apple {show(row['apple_first_downloads'])}, PostHog {show(row['posthog_installs'])}, RevenueCat {show(row['revenuecat_new_customers_per_week'])}"
            + (f" (the largest is {row['spread']}x the smallest)" if row["spread"] else ""),
            f"Installs with no known source: {share} of Apple's first-time downloads"]
