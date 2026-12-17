"""The sources the architecture lists under Read today. State, last fetch and age come from stored rows.

A missing key is named. The key's value is never read into the answer.
"""
from datetime import datetime, timezone

from cc import config, db

# slug, metric source in metric_daily, collection interval, env name or None, scheduled
READ_TODAY = (
    ("revenuecat", "revenuecat", 6, "REVENUECAT_API_KEY", True),
    ("purchases", "posthog", 3, "POSTHOG_PERSONAL_API_KEY", True),
    ("stripe", None, None, None, False),
    ("posthog-app", "posthog", 3, "POSTHOG_PERSONAL_API_KEY", True),
    ("experiments", "experiments", 12, None, True),
    ("posthog-web", "posthog_web", 6, "POSTHOG_PERSONAL_API_KEY", True),
    ("sentry", None, None, None, False),
    ("asc-reports", "asc", 12, "ASC_KEY_PATH", True),
    ("asc-api", "asc", 12, "ASC_KEY_ID", True),
    ("play-api", None, 12, "PLAY_JSON_KEY_PATH", True),
    ("itunes-public", None, 24, None, True),
    ("apple-ads", "appleads", 12, "APPLE_ADS_CLIENT_ID", True),
    ("meta-ads", "meta_ads", 12, "META_ADS_TOKEN", True),
    ("post-results", "meta", 6, "META_ACCESS_TOKEN", True),
    ("youtube-market", None, 24, "GOOGLE_API_KEY", True),
    ("site-pages", None, 24, None, True),
    ("ai-answers", None, 24, "ANTHROPIC_API_KEY", True),
    ("search-console", None, None, None, False),
    ("agent-fetch", None, None, "ANTHROPIC_API_KEY", True),
    ("gmail", None, None, None, True),
    ("apollo", None, None, "APOLLO_API_KEY", True),
    ("linear", None, None, "LINEAR_API_KEY", True),
    ("repos", None, None, None, True),
)


# Sources that keep no collect.<metric>.last_ok: their newest stored row dates the last fetch instead.
STORED = {
    "play-api": "SELECT MAX(fetched_at) FROM store_snapshot WHERE app=? AND store='android' AND source='api'",
    "itunes-public": "SELECT MAX(fetched_at) FROM store_snapshot WHERE app=? AND store='ios' AND source='public'",
    "youtube-market": "SELECT MAX(fetched_at) FROM market_item WHERE app=? AND platform='youtube'",
    "site-pages": "SELECT MAX(fetched_at) FROM search_page WHERE app=?",
    "ai-answers": "SELECT MAX(at) FROM search_answer WHERE app=?",
    "agent-fetch": "SELECT MAX(fetched_at) FROM store_snapshot WHERE app=? AND source='agent'",
}
ON_DEMAND = {"gmail", "linear", "repos"}  # read when their lane asks (outreach, product); nothing stored dates a fetch


def _stored(conn, slug: str, app: str) -> str | None:
    try:
        return conn.execute(STORED[slug], (app,)).fetchone()[0] if slug in STORED else None
    except Exception:  # noqa: BLE001 - a table a workspace never made means nothing is stored
        return None


def _present(name: str | None) -> bool | None:
    if not name:
        return None
    return bool(config.secret_or_none(name))


def _hours(now: datetime, stamp: str | None) -> float | None:
    if not stamp:
        return None
    try:
        at = db.parse_iso(stamp)
    except ValueError:
        return None
    return round((now - at).total_seconds() / 3600, 1)


def view(conn, app: str, now: datetime | None = None) -> dict:
    now = (now or db.utcnow()).astimezone(timezone.utc)
    rows = []
    for slug, metric, every, key, scheduled in READ_TODAY:
        present = _present(key)
        last_ok = db.get_setting(conn, f"collect.{metric}.last_ok") if metric else _stored(conn, slug, app)
        newest = None
        if metric:
            newest = conn.execute("SELECT MAX(day) FROM metric_daily WHERE app=? AND source=?", (app, metric)).fetchone()[0]
        age = _hours(now, last_ok)
        if key and present is False:
            state, words = "missing", f"Missing key {key}."
        elif not scheduled:
            state, words = "idle", "A collector exists and is not scheduled."
        elif last_ok is None and newest is None and slug in ON_DEMAND:
            state, words = "idle", "Read when its lane asks for it. No fetch time is kept."
        elif last_ok is None and newest is None:
            state, words = "missing", "No fetch has been stored."
        elif every and age is not None and age > every * 2:
            state, words = "stale", f"Last fetch was {age:g} hours ago. Stale after {every * 2:g}."
        else:
            state, words = "live", "Fetched inside its schedule." if last_ok else "Stored numbers are present. No fetch time is recorded."
        rows.append({"slug": slug, "state": state, "last_fetch": last_ok, "newest_day": newest, "age_hours": age,
                     "missing_key": key if present is False else None, "words": words})
    return {"app": app, "sources": rows}
