"""Collectors: read-only pulls from outside systems into metric_daily. One source failing never stops the others.

  python -m cc.collect --app demo --days 30 [--source NAME]
"""
import argparse
import csv
import hashlib
import json
import logging
import sys
from collections import defaultdict
from collections.abc import Callable
from contextvars import ContextVar
from datetime import date, timedelta
from pathlib import Path

import httpx

from cc import billing, config, db

log = logging.getLogger(__name__)

TIMEOUT = 60
DAY = "toDate(toTimeZone(timestamp, 'UTC'))"   # days are UTC days, like the rest of the store
TODAY = "toDate(toTimeZone(now(), 'UTC'))"
# Real users only (cc/definitions.yaml): production build, minus the internal cohort. Count people, not events.
_project = ContextVar("posthog_workspace", default=None)
APP_EVENTS = {
    "installs": ("Application Installed",),
    "opens": ("Application Opened", "app_opened"),
    "paywall_impressions": ("paywall_impression",),
    "trial_starts": ("trial_started", "rc_trial_started_event"),
    "onboarding_completed": ("onboarding_completed",),
    "chapter1_started": ("chapter1_started",),
    "chapter1_completed": ("chapter1_completed",),
    "watch_started": ("watch_started",),
    "read_visually_started": ("read_visually_started",),
    "reading_session_completed": ("reading_session_completed",),
}
WEB_EVENTS = {"watch_page_view": "watch_page_view", "store_click": "store_click"}
RC_METRICS = {"active_subscriptions": "payers", "active_trials": "trials", "mrr": "mrr", "revenue": "revenue_28d",
              "new_customers": "new_customers_28d", "active_users": "active_users_28d"}
AI_DOMAINS = ("chatgpt.com", "chat.openai.com", "perplexity.ai", "gemini.google.com", "copilot.microsoft.com", "claude.ai")
SEARCH_DOMAINS = ("google.", "bing.", "duckduckgo.", "yahoo.", "baidu.", "ecosia.", "brave.", "yandex.")
SOCIAL_DOMAINS = ("facebook.", "instagram.", "t.co", "twitter.", "x.com", "youtube.", "reddit.", "pinterest.", "linkedin.", "tiktok.", "threads.")
ASC_REPORTS = ("Discovery and Engagement", "App Downloads")


def _request(method: str, url: str, **kw) -> dict:
    try:
        r = httpx.request(method, url, timeout=TIMEOUT, **kw)
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise RuntimeError(config.redact(f"{type(e).__name__}: {e}")) from None


def get(url: str, headers: dict | None = None) -> dict:
    return _request("GET", url, headers=headers)


def post(url: str, body: dict, headers: dict | None = None) -> dict:
    return _request("POST", url, json=body, headers=headers)


def _today():
    return db.utcnow().date()


def _since(days: int) -> str:
    return (_today() - timedelta(days=days - 1)).isoformat()


def scoped_hogql(app,sql):
    _posthog_cohort(app)
    token=_project.set(app)
    try:
        return _hogql(sql)
    finally:
        _project.reset(token)


def _hogql(sql: str) -> list[list]:
    """One read-only HogQL query. HogQL cuts results at 100 rows unless a LIMIT is given, so one is always added."""
    app=_project.get()
    read=(lambda name: config.app_secret(app,name)) if app else config.secret
    host, pid = read("POSTHOG_HOST").rstrip("/"), read("POSTHOG_PROJECT_ID")
    out = post(f"{host}/api/projects/{pid}/query/", {"query": {"kind": "HogQLQuery", "query": sql + " LIMIT 10000"}},
               {"Authorization": f"Bearer {read('POSTHOG_PERSONAL_API_KEY')}"})
    return out["results"]


def _put(conn, app: str, source: str, rows: dict[tuple[str, str, str], float]) -> int:
    """rows: (day, metric, dim) -> value."""
    for (day, metric, dim), value in rows.items():
        db.upsert_metric(conn, app, day, source, metric, value, dim)
    return len(rows)


def _zero_days(days: int, metrics, end=None) -> dict[tuple[str, str, str], float]:
    """A zero for every day and metric, so a quiet day is a real 0 and not a gap."""
    end = end or _today()
    return {((end - timedelta(days=i)).isoformat(), m, ""): 0.0 for i in range(days) for m in metrics}


def revenuecat(conn, app: str, days: int) -> int:
    headers = {"Authorization": f"Bearer {config.app_secret(app,'REVENUECAT_API_KEY')}"}
    projects = get("https://api.revenuecat.com/v2/projects", headers)["items"]
    pid = billing.project(config.apps().get(app) or {}, projects)
    overview = get(f"https://api.revenuecat.com/v2/projects/{pid}/metrics/overview", headers)
    return _put(conn, app, "revenuecat", {(_today().isoformat(), RC_METRICS[m["id"]], ""): float(m["value"])
                                          for m in overview["metrics"] if m["id"] in RC_METRICS and m.get("value") is not None})


def _event_case() -> tuple[str, str]:
    arms = ", ".join(f"event IN ({', '.join(repr(e) for e in evs)}), '{m}'" for m, evs in APP_EVENTS.items())
    return f"multiIf({arms}, '')", ", ".join(repr(e) for evs in APP_EVENTS.values() for e in evs)


def _posthog_cohort(app: str) -> int:
    spec = config.apps().get(app) or {}
    if str((spec.get("ids") or {}).get("posthog_project") or "") != config.app_secret(app,"POSTHOG_PROJECT_ID"):
        raise RuntimeError("PostHog connection does not match this workspace.")
    cohort = (spec.get("billing") or {}).get("posthog_internal_cohort")
    if type(cohort) is not int or cohort <= 0:
        raise RuntimeError("Internal PostHog cohort not configured.")
    return cohort


def billing_digest(rows):
    """Bind a verification to the precise provider aggregate replay, without keeping event or user IDs."""
    normalized = sorted((day, metric, dim, float(value)) for (day, metric, dim), value in rows.items())
    return hashlib.sha256(json.dumps(normalized, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def posthog_billing_rows(app: str, days: int, cutoff=None) -> dict:
    """Exactly the server-side billing series; safe to recompute without touching unrelated metrics."""
    cohort = _posthog_cohort(app)
    cutoff = cutoff or db.utcnow()
    end = cutoff.date()
    since = (end - timedelta(days=days - 1)).isoformat()
    # Server billing events have no mobile release_channel. Explicitly separate unmarked receipts from production.
    # Count one person per day even when two event names describe their first payment.
    paid = f"(event IN ('rc_initial_purchase_event', 'rc_trial_converted_event') AND {billing.RC_PAID})"
    tests = {
        "first_purchases": paid,
        "first_purchases_confirmed_production": f"{paid} AND {billing.RC_PRODUCTION}",
        "first_purchases_unverified_environment": f"{paid} AND NOT {billing.RC_PRODUCTION}",
        "billing_trial_starts": "event = 'rc_trial_started_event'",
        "trial_conversions": f"event = 'rc_trial_converted_event' AND {billing.RC_PAID}",
    }
    rows = _zero_days(days, tests, end)
    cols = ", ".join(f"uniqExactIf(person_id, {cond})" for cond in tests.values())
    for day, *counts in scoped_hogql(app,f"SELECT toString({DAY}), {cols} FROM events WHERE {billing.utc_window(days, cutoff)} "
                               f"AND event IN ('rc_initial_purchase_event', 'rc_trial_converted_event', 'rc_trial_started_event') "
                               f"AND person_id NOT IN COHORT {cohort} AND NOT {billing.RC_SANDBOX} GROUP BY 1"):
        if since <= day <= end.isoformat():
            for metric, count in zip(tests, counts, strict=True):
                rows[(day, metric, "")] = float(count)
    return rows


def posthog(conn, app: str, days: int) -> int:
    cohort = _posthog_cohort(app)
    real = f"properties.release_channel = 'production' AND person_id NOT IN COHORT {cohort}"
    since, start = _since(days), f"{TODAY} - INTERVAL {days - 1} DAY"
    case, names = _event_case()
    rows = _zero_days(days, APP_EVENTS)
    for d, m, n in scoped_hogql(app,f"SELECT toString({DAY}), {case}, count(DISTINCT person_id) FROM events "
                          f"WHERE {DAY} >= {start} AND event IN ({names}) AND {real} GROUP BY 1, 2"):
        if d >= since and m:
            rows[(d, m, "")] = float(n)
    rows.update(posthog_billing_rows(app, days))
    source = ("coalesce(nullIf(person.properties.initial_utm_source, ''), "
              "nullIf(person.properties.initial_install_source, ''), 'unknown')")
    platform = "multiIf(properties.$os IN ('iOS', 'iPadOS'), 'ios', properties.$os = 'Android', 'android', 'other')"
    split: dict[tuple[str, str, str], float] = defaultdict(float)
    for d, p, s, n in scoped_hogql(app,f"SELECT toString({DAY}), {platform}, {source}, count(DISTINCT person_id) FROM events "
                             f"WHERE {DAY} >= {start} AND event = 'Application Installed' AND {real} GROUP BY 1, 2, 3"):
        if d >= since:
            split[(d, "installs", f"platform:{p}")] += n
            split[(d, "installs", f"source:{s}")] += n
    rows.update(split)
    # Day-2 return: of people who installed on day D, those with any event on D+1 or D+2. Only fully elapsed days.
    for d, cohort, returned in scoped_hogql(app,
            "SELECT toString(inst), count(), countIf(arrayExists(x -> x > inst AND x <= inst + 2, days)) FROM ("
            f"SELECT person_id, minIf({DAY}, event = 'Application Installed') AS inst, "
            f"groupUniqArray({DAY}) AS days FROM events WHERE {DAY} >= {start} AND {real} GROUP BY person_id) "
            f"WHERE inst >= {start} AND inst <= {TODAY} - INTERVAL 3 DAY GROUP BY inst"):
        rows[(d, "day2_cohort", "")] = float(cohort)
        rows[(d, "day2_returned", "")] = float(returned)
    return _put(conn, app, "posthog", rows)


def ref_class(domain: str) -> str:
    d = (domain or "").lower()
    if not d or d == "$direct":
        return "direct"
    for cls, names in (("ai", AI_DOMAINS), ("search", SEARCH_DOMAINS), ("social", SOCIAL_DOMAINS)):
        if any(n in d for n in names):
            return cls
    return "other"


def posthog_web(conn, app: str, days: int) -> int:
    web=f"properties.$lib = 'web' AND person_id NOT IN COHORT {_posthog_cohort(app)}"
    since = _since(days)
    names = ", ".join(repr(e) for e in ("$pageview", *WEB_EVENTS))
    results = scoped_hogql(app,f"SELECT toString({DAY}), event, coalesce(properties.$referring_domain, ''), count(DISTINCT person_id) "
                     f"FROM events WHERE {DAY} >= {TODAY} - INTERVAL {days - 1} DAY AND event IN ({names}) AND {web} GROUP BY 1, 2, 3")
    if not results and not scoped_hogql(app,f"SELECT count() FROM events WHERE {web} AND timestamp >= now() - INTERVAL 90 DAY")[0][0]:
        raise RuntimeError("no web events in this PostHog project")
    rows = _zero_days(days, (*WEB_EVENTS.values(), "pageviews"))
    split: dict[tuple[str, str, str], float] = defaultdict(float)
    for d, event, domain, n in results:
        if d < since:
            continue
        if event == "$pageview":
            split[(d, "pageviews", f"ref:{ref_class(domain)}")] += n
            split[(d, "pageviews", "")] += n
        else:
            rows[(d, WEB_EVENTS[event], "")] += n
    rows.update(split)
    return _put(conn, app, "posthog_web", rows)


def _money(x) -> float:
    return float(x["amount"]) if isinstance(x, dict) else float(x or 0)


def parse_appleads(snapshot: dict) -> dict[tuple[str, str, str], float]:
    """Yesterday's numbers per ad group and in total. The account currency is whatever the snapshot's org says."""
    day = snapshot["windows"]["yesterday"]["end"]
    rows: dict[tuple[str, str, str], float] = defaultdict(float)
    for camp in snapshot["campaigns"]:
        for group in camp["ad_groups"]:
            m = (group.get("metrics") or {}).get("yesterday")
            if not m:
                continue
            for metric, value in (("impressions", m["impressions"]), ("taps", m["taps"]),
                                  ("installs", m["totalInstalls"]), ("spend", _money(m["localSpend"]))):
                rows[(day, metric, f"adgroup:{group['id']}")] = float(value)
                rows[(day, metric, "")] += float(value)
    return rows


def appleads(conn, app: str, days: int) -> int:
    """A fresh read-only Apple Ads read in the engine (cc/appleads_api.py), kept as appleads-latest.json under the data folder.
    If it cannot run, the newest snapshot kept (or the workspace's `sources.appleads_snapshot`) is parsed and its age shows in freshness."""
    from cc import appleads_api, stores
    cache = config.db_path().parent / "appleads"
    try:
        path = appleads_api.write(cache, appleads_api.snapshot(appleads_api.Client(appleads_api.creds())))
    except (stores.Missing, appleads_api.ApiError, httpx.HTTPError, RuntimeError, OSError) as e:
        log.warning("apple ads read failed: %s", config.redact(str(e))[:200])
        path = cache / "appleads-latest.json"
        if not path.is_file():
            snap = ((config.apps().get(app) or {}).get("sources") or {}).get("appleads_snapshot")
            if not snap:
                raise RuntimeError(f"Apple Ads could not be read and no snapshot is kept: {config.redact(str(e))[:160]}") from None
            path = Path(snap)
    return _put(conn, app, "appleads", parse_appleads(json.loads(path.read_text())))


def _asc_files(folder: str, roots: list[Path]) -> list[Path]:
    """Every file of one report, one per processing date (later roots override earlier ones)."""
    named: dict[str, Path] = {}
    for root in roots:
        for p in (root / folder).glob("*.csv"):
            named[p.name] = p
    return [named[n] for n in sorted(named)]


def parse_asc(files: list[Path], kind: str) -> dict[tuple[str, str, str], float]:
    """Newest file wins for each event date. kind 'discovery' or 'downloads'; page dims only where Page Title is a real page."""
    by_date: dict[str, list[dict]] = {}
    for p in files:  # sorted oldest to newest
        seen: dict[str, list[dict]] = defaultdict(list)
        for r in csv.DictReader(p.read_text().splitlines(), delimiter="\t"):
            seen[r["Date"]].append(r)
        by_date.update(seen)
    out: dict[tuple[str, str, str], float] = defaultdict(float)
    for day, rs in by_date.items():
        for r in rs:
            n = float(r["Counts"] or 0)
            if kind == "downloads":
                metric = "downloads" if r["Download Type"].lower() == "first-time download" else None
            else:
                metric = {"Impression": "store_impressions", "Page view": "page_views", "Tap": "taps"}.get(r["Event"])
            if not metric:
                continue
            out[(day, metric, "")] += n
            title = (r.get("Page Title") or "").strip()
            if title and title.lower() != "no page":  # "No page" is Apple's bucket for updates, not a product page
                out[(day, metric, f"page:{title}")] += n
            # R76: where an install came from. Apple's detailed download files carry Source Type and Campaign; keep both as dimensions.
            if kind == "downloads" and metric:
                if st := (r.get("Source Type") or "").strip():
                    out[(day, metric, f"source_type:{st}")] += n
                if camp := (r.get("Campaign") or "").strip():
                    out[(day, metric, f"campaign:{camp}")] += n
    return out


ASC_STALE_DAYS = 3


def asc(conn, app: str, days: int) -> int:
    from cc import asc_reports, stores
    spec = config.apps().get(app) or {}
    src = spec.get("sources") or {}
    fresh = config.db_path().parent / "asc"
    sid = str((spec.get("ids") or {}).get("app_store_id") or "")
    try:  # Apple keeps about 35 daily files; a short GET-only pull in the engine tops up the archive
        with stores.client() as http:
            asc_reports.download(http, sid, fresh, min(days, 10), ASC_REPORTS)
    except (stores.Missing, stores.Denied, RuntimeError, OSError, httpx.HTTPError) as e:
        log.warning("App Store Connect pull failed: %s", config.redact(str(e))[:200])  # archived files below still parse; their age shows in freshness
    roots = [*(Path(a) for a in src.get("asc_archives") or [] if Path(a).is_dir()), fresh]
    rows: dict[tuple[str, str, str], float] = {}
    for folder, kind in (("app-store-discovery-and-engagement-standard", "discovery"),
                         ("app-store-discovery-and-engagement-detailed", "discovery"),
                         ("app-downloads-standard", "downloads"), ("app-downloads-detailed", "downloads")):
        detailed = folder.endswith("detailed")
        for key, v in parse_asc(_asc_files(folder, roots), kind).items():
            if bool(key[2]) == detailed:  # totals from the standard report, per-page numbers from the detailed one
                rows[key] = v
    if not rows:
        raise RuntimeError("no App Store Connect report files found")
    newest = max(k[0] for k in rows)
    if (db.utcnow().date() - date.fromisoformat(newest)).days > ASC_STALE_DAYS:  # R32: a failed download must not read as a traffic drop
        raise RuntimeError(f"App Store Connect pull failed: the newest day is {newest}, over {ASC_STALE_DAYS} days old")
    return _put(conn, app, "asc", rows)


LOOKUP = "https://itunes.apple.com/lookup"


def parse_lookup(payload: dict) -> list[dict]:
    """Public iTunes lookup results as the facts we keep: name, version, rating count, screenshot count."""
    out = []
    for item in payload.get("results") or []:
        if "trackId" not in item:
            continue
        out.append({"id": str(item["trackId"]), "name": item.get("trackName") or "", "version": item.get("version") or "",
                    "rating_count": int(item.get("userRatingCount") or 0), "screenshot_count": len(item.get("screenshotUrls") or [])})
    return out


def competitors(conn, app: str, days: int, http: httpx.Client | None = None) -> int:
    """Dated facts for each App Store id in the app config. No key. A changed value closes the previous fact."""
    ids = [str(i) for i in (config.apps()[app].get("competitors") or [])]
    if not ids:
        return 0
    client, own = http or httpx.Client(timeout=TIMEOUT), http is None
    try:
        r = client.get(LOOKUP, params={"id": ",".join(ids)})
        r.raise_for_status()
        found = parse_lookup(r.json())
    finally:
        if own:
            client.close()
    when, n = db.iso(), 0
    for row in found:
        subject = f"competitor:{row['id']}"
        for pred in ("name", "version", "rating_count", "screenshot_count"):
            db.set_fact(conn, app, subject, pred, row[pred], when, "itunes")
            n += 1
    missing = set(ids) - {row["id"] for row in found}
    if missing:
        raise RuntimeError("Apple lookup returned no app for " + ", ".join(sorted(missing)))
    return n


REVIEW_THEMES = (
    ("crash", ("crash", "freeze", "bug", "error", "broken", "blank", "stuck", "won't open", "black screen")),
    ("paywall", ("price", "expensive", "paywall", "subscription", "trial", "charge", "cancel", "refund", "free")),
    ("audio", ("audio", "sound", "voice", "narration", "mute", "volume", "video", "play", "buffer")),
    ("onboarding", ("sign up", "login", "account", "onboarding", "register", "verify")),
    ("content", ("book", "summary", "summaries", "chapter", "topic", "library", "missing")),
)


def classify_review(text: str) -> str:
    low = (text or "").lower()
    for theme, words in REVIEW_THEMES:
        if any(w in low for w in words):
            return theme
    return "other"


def posthog_errors(conn, app: str, days: int) -> int:
    """Pull PostHog $exception events (+ optional Sentry issues) into metric_daily and structured error facts."""
    real=f"properties.release_channel = 'production' AND person_id NOT IN COHORT {_posthog_cohort(app)}"
    since, start = _since(days), f"{TODAY} - INTERVAL {days - 1} DAY"
    when = db.iso()
    rows = _zero_days(days, ("errors",))
    n_facts = 0
    for d, cnt in scoped_hogql(app,
        f"SELECT toString({DAY}), count() FROM events "
        f"WHERE {DAY} >= {start} AND event = '$exception' AND {real} GROUP BY 1"
    ):
        if d >= since:
            rows[(d, "errors", "")] = float(cnt)
    for exc_type, msg, screen, os_name, cnt, users in scoped_hogql(app,
        f"SELECT coalesce(properties.$exception_type, 'Error'), "
        f"coalesce(properties.$exception_message, properties.message, 'Unhandled exception'), "
        f"coalesce(properties.$screen_name, properties.$current_url, ''), "
        f"coalesce(properties.$os, ''), count(), count(DISTINCT person_id) "
        f"FROM events WHERE {DAY} >= {start} AND event = '$exception' AND {real} "
        f"GROUP BY 1, 2, 3, 4 ORDER BY 6 DESC, 5 DESC"
    )[:15]:
        sig = hashlib.sha1(f"{exc_type}:{msg}".encode()).hexdigest()[:12]
        db.set_fact(
            conn, app, f"error:posthog:{sig}", "summary",
            {"type": str(exc_type)[:80], "message": str(msg)[:220], "screen": str(screen)[:120],
             "platform": "web" if str(os_name).lower() in ("web", "") and str(screen).startswith("http") else "app",
             "count": int(cnt), "users": int(users), "source": "posthog"},
            when, "posthog_errors",
        )
        n_facts += 1
    # Optional Sentry REST pull when SENTRY_AUTH_TOKEN + SENTRY_ORG + SENTRY_PROJECT exist
    stoken = config.secret_or_none("SENTRY_AUTH_TOKEN")
    sorg = config.secret_or_none("SENTRY_ORG")
    sproj = config.secret_or_none("SENTRY_PROJECT")
    if stoken and sorg and sproj:
        data = get(f"https://sentry.io/api/0/projects/{sorg}/{sproj}/issues/?query=is:unresolved&statsPeriod=14d",
                   {"Authorization": f"Bearer {stoken}"})
        items = data if isinstance(data, list) else data.get("items") or []
        for iss in items[:10]:
            sid = str(iss.get("id") or iss.get("shortId") or "")
            if not sid:
                continue
            db.set_fact(
                conn, app, f"error:sentry:{sid}", "summary",
                {"type": str(iss.get("shortId") or "Sentry"), "message": str(iss.get("title") or "")[:220],
                 "screen": str(iss.get("culprit") or "")[:120], "platform": "app",
                 "count": int(iss.get("count") or 1), "users": int(iss.get("userCount") or 1), "source": "sentry"},
                when, "sentry",
            )
            n_facts += 1
    return _put(conn, app, "posthog_errors", rows) + n_facts


def parse_itunes_reviews(payload: dict) -> list[dict]:
    entries = (payload.get("feed") or {}).get("entry") or []
    if isinstance(entries, dict):
        entries = [entries]
    out = []
    for e in entries:
        rating_raw = (e.get("im:rating") or {}).get("label")
        if not rating_raw:
            continue
        title = ((e.get("title") or {}).get("label") or "").strip()
        body = ((e.get("content") or {}).get("label") or "").strip()
        rid = str(((e.get("id") or {}).get("label") or hashlib.sha1(f"{title}:{body}".encode()).hexdigest()[:12]))
        out.append({
            "id": rid,
            "rating": int(rating_raw),
            "title": title[:120],
            "body": body[:500],
            "author": ((e.get("author") or {}).get("name") or {}).get("label") or "",
            "version": (e.get("im:version") or {}).get("label") or "",
            "updated": ((e.get("updated") or {}).get("label") or "")[:10],
            "store": "ios",
            "theme": classify_review(f"{title} {body}"),
        })
    return out


def reviews(conn, app: str, days: int, http: httpx.Client | None = None) -> int:
    """Pull free public App Store customer reviews RSS into metric_daily and clustered review facts."""
    app_store_id = str(((config.apps().get(app) or {}).get("ids") or {}).get("app_store_id") or "")
    if not app_store_id:
        return 0
    client, own = http or httpx.Client(timeout=TIMEOUT), http is None
    try:
        r = client.get(f"https://itunes.apple.com/us/rss/customerreviews/id={app_store_id}/sortBy=mostRecent/json")
        r.raise_for_status()
        parsed = parse_itunes_reviews(r.json())
    finally:
        if own:
            client.close()
    when, today = db.iso(), _today().isoformat()
    for rev in parsed[:40]:
        db.set_fact(conn, app, f"review:ios:{rev['id']}", "entry", rev, when, "itunes_reviews")
    if not parsed:
        return 0
    avg = sum(x["rating"] for x in parsed) / len(parsed)
    neg = sum(1 for x in parsed if x["rating"] <= 3)
    rows = {
        (today, "rating_avg", ""): round(avg, 2),
        (today, "review_count", ""): float(len(parsed)),
        (today, "negative_reviews", ""): float(neg),
    }
    return _put(conn, app, "reviews", rows) + len(parsed[:40])


def experiments(conn, app: str, days: int) -> int:
    """Pull active PostHog experiments / feature flags and RevenueCat offerings into fact for the Product tab."""
    when, n = db.iso(), 0
    # 1. PostHog experiments & active feature flags
    host, pid, key = (config.secret_or_none("POSTHOG_HOST"), config.secret_or_none("POSTHOG_PROJECT_ID"),
                      config.secret_or_none("POSTHOG_PERSONAL_API_KEY"))
    if host and pid and key:
        hdr = {"Authorization": f"Bearer {key}"}
        base = host.rstrip("/")
        try:
            exps = get(f"{base}/api/projects/{pid}/experiments/?limit=30", hdr).get("results") or []
            for ex in exps:
                if ex.get("archived"):
                    continue
                variants = [v.get("key") for v in ((ex.get("parameters") or {}).get("feature_flag_variants") or []) if v.get("key")]
                status = "completed" if ex.get("end_date") else ("running" if ex.get("start_date") else "draft")
                db.set_fact(
                    conn, app, f"experiment:posthog:{ex['id']}", "summary",
                    {"name": ex.get("name") or f"Experiment {ex['id']}", "flag_key": ex.get("feature_flag_key") or "",
                     "status": status, "variants": variants, "source": "posthog"},
                    when, "experiments",
                )
                n += 1
        except RuntimeError:
            pass
        try:
            flags = get(f"{base}/api/projects/{pid}/feature_flags/?active=true&limit=30", hdr).get("results") or []
            for fl in flags:
                if fl.get("deleted") or not fl.get("active"):
                    continue
                groups = (fl.get("filters") or {}).get("groups") or []
                rollout = groups[0].get("rollout_percentage") if groups else None
                db.set_fact(
                    conn, app, f"experiment:flag:{fl['id']}", "summary",
                    {"name": fl.get("name") or fl.get("key") or f"Flag {fl['id']}", "flag_key": fl.get("key") or "",
                     "status": "active", "rollout_pct": rollout, "variants": [], "source": "posthog_flag"},
                    when, "experiments",
                )
                n += 1
        except RuntimeError:
            pass
    # 2. RevenueCat offerings / paywalls
    rc_key = config.secret_or_none("REVENUECAT_API_KEY")
    if rc_key:
        hdr = {"Authorization": f"Bearer {rc_key}"}
        try:
            projects = get("https://api.revenuecat.com/v2/projects", hdr).get("items") or []
            if projects:
                pid = billing.project(config.apps().get(app) or {}, projects)
                offs = get(f"https://api.revenuecat.com/v2/projects/{pid}/offerings", hdr).get("items") or []
                for off in offs[:20]:
                    db.set_fact(
                        conn, app, f"offering:rc:{off.get('id') or off.get('lookup_key')}", "summary",
                        {"name": off.get("display_name") or off.get("lookup_key") or "Offering",
                         "lookup_key": off.get("lookup_key") or "", "is_current": bool(off.get("is_current")),
                         "source": "revenuecat"},
                        when, "experiments",
                    )
                    n += 1
        except RuntimeError:
            pass
    return n


def parse_meta_insights(payload: dict) -> dict[tuple[str, str, str], float]:
    rows: dict[tuple[str, str, str], float] = defaultdict(float)
    for item in payload.get("data") or []:
        day = (item.get("date_start") or "")[:10]
        if not day:
            continue
        camp = (item.get("campaign_name") or "").strip()
        imp = float(item.get("impressions") or 0)
        clicks = float(item.get("clicks") or 0)
        spend = float(item.get("spend") or 0)
        installs = 0.0
        for act in item.get("actions") or []:
            if act.get("action_type") in ("mobile_app_install", "omni_app_install", "app_install"):
                installs += float(act.get("value") or 0)
        for metric, val in (("impressions", imp), ("clicks", clicks), ("spend", spend), ("installs", installs)):
            rows[(day, metric, "")] += val
            if camp:
                rows[(day, metric, f"campaign:{camp}")] += val
    return rows


def meta_ads(conn, app: str, days: int) -> int:
    """GET-only daily Meta Ads account + campaign insights via Graph API using existing META_ADS_TOKEN."""
    token = config.secret_or_none("META_ADS_TOKEN") or config.secret_or_none("META_ACCESS_TOKEN")
    acct = (config.secret_or_none("META_AD_ACCOUNT_ID") or "").strip()
    if not token or not acct:
        raise RuntimeError("META_ADS_TOKEN or META_AD_ACCOUNT_ID not set")
    ver = (config.secret_or_none("META_GRAPH_VERSION") or "v21.0").strip()
    acct_id = acct if acct.startswith("act_") else f"act_{acct}"
    since, until = _since(days), _today().isoformat()
    url = (
        f"https://graph.facebook.com/{ver}/{acct_id}/insights"
        f"?level=campaign&time_increment=1&fields=campaign_name,impressions,clicks,spend,actions"
        f"&time_range=%7B%22since%22%3A%22{since}%22%2C%22until%22%3A%22{until}%22%7D"
    )
    payload = get(url, {"Authorization": f"Bearer {token}"})
    return _put(conn, app, "meta_ads", parse_meta_insights(payload))


def search_console(conn, app: str, days: int) -> int:
    """Pull Google Search Console organic_clicks & impressions when GSC_SITE_URL + GSC_ACCESS_TOKEN are set."""
    site = (config.secret_or_none("GSC_SITE_URL") or "").strip()
    tok = (config.secret_or_none("GSC_ACCESS_TOKEN") or "").strip()
    if not site or not tok:
        raise RuntimeError("GSC_SITE_URL or GSC_ACCESS_TOKEN not set")
    from urllib.parse import quote, urlparse
    url = f"https://www.googleapis.com/webmasters/v3/sites/{quote(site, safe='')}/searchAnalytics/query"
    body = {"startDate": _since(days), "endDate": _today().isoformat(), "dimensions": ["date", "page"], "rowLimit": 500}
    data = post(url, body, {"Authorization": f"Bearer {tok}"})
    rows: dict[tuple[str, str, str], float] = defaultdict(float)
    for r in data.get("rows") or []:
        keys = r.get("keys") or []
        if len(keys) < 2:
            continue
        day, page_url = keys[0][:10], keys[1]
        path = urlparse(page_url).path or "/"
        clicks, imp = float(r.get("clicks") or 0), float(r.get("impressions") or 0)
        rows[(day, "organic_clicks", "")] += clicks
        rows[(day, "impressions", "")] += imp
        rows[(day, "organic_clicks", f"page:{path}")] += clicks
        rows[(day, "impressions", f"page:{path}")] += imp
    return _put(conn, app, "gsc", rows)


def stripe(conn, app: str, days: int) -> int:
    """Pull active Stripe subscriptions & web MRR when STRIPE_SECRET_KEY is configured (for Web2App unified MRR)."""
    key = config.secret_or_none("STRIPE_SECRET_KEY")
    if not key:
        raise RuntimeError("STRIPE_SECRET_KEY not set")
    hdr = {"Authorization": f"Bearer {key}"}
    data = get("https://api.stripe.com/v1/subscriptions?status=active&limit=100", hdr)
    subs = data.get("data") or []
    mrr = 0.0
    for s in subs:
        for item in ((s.get("items") or {}).get("data") or []):
            price = item.get("price") or {}
            amt = float(price.get("unit_amount") or 0) / 100.0
            qty = float(item.get("quantity") or 1)
            interval = (price.get("recurring") or {}).get("interval") or "month"
            count = max(1, int((price.get("recurring") or {}).get("interval_count") or 1))
            if interval == "year":
                mrr += (amt * qty) / (12.0 * count)
            elif interval == "week":
                mrr += (amt * qty) * (4.333 / count)
            else:
                mrr += (amt * qty) / count
    today = _today().isoformat()
    return _put(conn, app, "stripe", {(today, "mrr", ""): round(mrr, 2), (today, "payers", ""): float(len(subs))})


def cohorts(conn, app: str, days: int) -> int:
    """Pull D1, D2, D7, and D30 real-user retention cohorts + Web2App quiz funnel events from PostHog."""
    cohort=_posthog_cohort(app)
    real=f"properties.release_channel = 'production' AND person_id NOT IN COHORT {cohort}"
    web=f"properties.$lib = 'web' AND person_id NOT IN COHORT {cohort}"
    lookback = max(days, 35)
    start = f"{TODAY} - INTERVAL {lookback - 1} DAY"
    rows: dict[tuple[str, str, str], float] = {}
    for label, min_d, max_d, min_age in (("d1", 1, 1, 2), ("d2", 1, 2, 3), ("d7", 6, 8, 9), ("d30", 28, 32, 33)):
        for d, cohort_n, ret_n in scoped_hogql(app,
            f"SELECT toString(inst), count(), countIf(arrayExists(x -> x >= inst + {min_d} AND x <= inst + {max_d}, days)) FROM ("
            f"SELECT person_id, minIf({DAY}, event = 'Application Installed') AS inst, "
            f"groupUniqArray({DAY}) AS days FROM events WHERE {DAY} >= {start} AND {real} GROUP BY person_id) "
            f"WHERE inst >= {start} AND inst <= {TODAY} - INTERVAL {min_age} DAY GROUP BY inst"
        ):
            rows[(d, f"{label}_cohort", "")] = float(cohort_n)
            rows[(d, f"{label}_returned", "")] = float(ret_n)
    n = _put(conn, app, "cohorts", rows)
    # Also pull Web2App quiz funnel events if present in PostHog web events
    w_events = ("quiz_started", "quiz_completed", "checkout_started", "web_paid", "app_activated")
    w_names = ", ".join(repr(e) for e in w_events)
    w_rows: dict[tuple[str, str, str], float] = {}
    for d, ev, cnt in scoped_hogql(app,
        f"SELECT toString({DAY}), event, count(DISTINCT person_id) FROM events "
        f"WHERE {DAY} >= {TODAY} - INTERVAL {days - 1} DAY AND event IN ({w_names}) AND {web} GROUP BY 1, 2"
    ):
        w_rows[(d, ev, "")] = float(cnt)
    return n + _put(conn, app, "web2app", w_rows)


SOURCES: dict[str, Callable] = {
    "revenuecat": revenuecat, "stripe": stripe, "posthog": posthog, "posthog_web": posthog_web,
    "posthog_errors": posthog_errors, "cohorts": cohorts, "reviews": reviews, "experiments": experiments,
    "appleads": appleads, "meta_ads": meta_ads, "asc": asc, "competitors": competitors,
    "search_console": search_console,
}


def run(conn, app: str, sources: list[str] | None = None, days: int = 3) -> dict[str, dict]:
    result = {}
    for name in sources or SOURCES:
        try:
            result[name] = {"rows": SOURCES[name](conn, app, days), "error": None}
            db.set_setting(conn, f"collect.{name}.last_ok", db.iso())
        except Exception as e:  # one source failing never stops the others
            result[name] = {"rows": 0, "error": config.redact(f"{type(e).__name__}: {e}")}
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m cc.collect")
    ap.add_argument("--app", default="demo")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--source", action="append", choices=list(SOURCES))
    a = ap.parse_args(argv)
    conn = db.connect()
    db.init_db(conn)
    result = run(conn, a.app, a.source, a.days)
    print(json.dumps(result, indent=2))
    return 1 if any(r["error"] for r in result.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
