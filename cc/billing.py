"""Read-only billing evidence for one explicitly bound app. Customer identifiers never leave the provider join."""
import json
import re
import sqlite3
from datetime import timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from cc import config, db

RC = "https://api.revenuecat.com/v2/projects"
MAX_CANDIDATES = 25
RC_EVENTS = ("rc_initial_purchase_event", "rc_trial_converted_event", "rc_trial_started_event", "rc_renewal_event")
CLIENT_EVENTS = ("purchase_completed", "purchase_success", "trial_started")
# A RevenueCat integration does not normally send a mobile release_channel or a receipt environment.
# Unknown environment events remain observable, but cannot serve as confirmed production evidence.
RC_ENV = ("lower(coalesce(nullIf(toString(properties.environment), ''), "
          "nullIf(toString(properties.rc_environment), ''), 'unknown'))")
RC_SANDBOX = (f"({RC_ENV} IN ('sandbox', 'test', 'development', 'staging') "
              "OR lower(coalesce(toString(properties.is_sandbox), '')) IN ('true', '1') "
              "OR lower(coalesce(toString(properties.store), '')) IN ('test_store', 'promotional'))")
RC_PRODUCTION = f"({RC_ENV} = 'production' AND NOT {RC_SANDBOX})"
RC_PAID = "toFloat(properties.revenue) > 0"
FIRST_PAYMENT_NOTE = "Duplicate, test, internal, refunded and renewal events are excluded."
_TEST_ENV = {"sandbox", "test", "development", "staging"}
_TEST_STORE = {"test_store", "promotional"}
_RENEWAL = {"renewal", "rc_renewal_event"}
_REFUND = {"refund", "refunded", "rc_cancellation_event"}


def _money(event: dict) -> float:
    try:
        return float(event.get("revenue") if event.get("revenue") is not None else event.get("price") or 0)
    except (TypeError, ValueError):
        return 0.0


def first_payment_exclusion(event: dict, seen: set[str]) -> str | None:
    """Why this event is not a first payment, or None when it counts. The same person counted twice is a duplicate."""
    kind = str(event.get("kind") or event.get("event") or "").lower()
    if kind in _RENEWAL or event.get("renewal") is True:
        return "renewal"
    if event.get("refunded") is True or kind in _REFUND or _money(event) < 0:
        return "refunded"
    if event.get("internal") is True or kind == "internal":
        return "internal"
    env = str(event.get("environment") or "").lower()
    store = str(event.get("store") or "").lower()
    sandbox = event.get("is_sandbox")
    if kind == "test" or env in _TEST_ENV or store in _TEST_STORE or sandbox in (True, "true", "1", 1):
        return "test"
    key = str(event.get("id") or event.get("person_id") or "")
    if not key or key in seen:
        return "duplicate"
    return None


def first_payments(events: list[dict]) -> dict:
    """Count first payments. Duplicate, test, internal, refunded and renewal events stay out, and each excluded kind is counted on its own."""
    seen: set[str] = set()
    excluded = {k: 0 for k in ("duplicate", "test", "internal", "refunded", "renewal")}
    kept = 0
    for event in events:
        reason = first_payment_exclusion(event, seen)
        if reason:
            excluded[reason] += 1
            continue
        seen.add(str(event.get("id") or event.get("person_id")))
        kept += 1
    return {"first_payments": kept, "excluded": excluded, "note": FIRST_PAYMENT_NOTE}


def utc_window(days, cutoff):
    """A single cutoff for the independent event audit and fresh collector, including across UTC midnight."""
    stop = cutoff.astimezone(timezone.utc).replace(microsecond=0)
    start = stop.date() - timedelta(days=days - 1)
    return (f"timestamp >= toDateTime('{start} 00:00:00', 'UTC') AND "
            f"timestamp < toDateTime('{stop:%Y-%m-%d %H:%M:%S}', 'UTC')")


class SourceError(RuntimeError):
    """Only safe messages may reach run histories."""


def project(spec, projects):
    wanted = (spec.get("billing") or {}).get("revenuecat_project_name")
    matches = [p for p in projects if wanted and p.get("name") == wanted]
    if len(matches) != 1 or not re.fullmatch(r"proj[a-zA-Z0-9_]+", matches[0].get("id", "")):
        raise SourceError("No unique RevenueCat project matches this workspace's billing settings.")
    return matches[0]["id"]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # a bound provider's service credential must never follow a redirect


def _get(url, headers, params=None):
    # urllib has no default per-request logger. No URLs, response bodies or provider errors with IDs reach the trace.
    try:
        request = Request(url + ("?" + urlencode(params) if params else ""), headers=headers)
        with build_opener(_NoRedirect).open(request, timeout=12) as r:
            return json.load(r)
    except HTTPError as exc:
        raise SourceError(f"Provider returned HTTP {exc.code}.") from None
    except (OSError, URLError, ValueError):
        raise SourceError("Provider read unavailable.") from None


def _supabase(spec):
    b = spec.get("billing") or {}
    host, rel = b.get("supabase_host", ""), b.get("supabase_env_file")
    repo = ((spec.get("product") or {}).get("repos") or {}).get("app", {}).get("path")
    if not re.fullmatch(r"[a-z0-9]+\.supabase\.co", host) or not repo or not rel:
        raise SourceError("No Supabase production project bound to this workspace.")
    root = Path(repo).resolve()
    path = (root / rel).resolve()
    if not path.is_relative_to(root):
        raise SourceError("Supabase configuration is outside the app repository.")
    pairs = {}
    try:
        for line in path.read_text().splitlines():
            key, _, value = line.partition("=")
            if key in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"):
                pairs[key] = value.strip().strip("'\042")
    except OSError:
        raise SourceError("Cannot read this app's Supabase connection.") from None
    if pairs.get("SUPABASE_URL", "").rstrip("/") != f"https://{host}" or not pairs.get("SUPABASE_SERVICE_ROLE_KEY"):
        raise SourceError("Supabase service credential or production project binding is unavailable.")
    key = pairs["SUPABASE_SERVICE_ROLE_KEY"]
    return f"https://{host}/rest/v1", {"apikey": key, "Authorization": "Bearer " + key}


def _join(spec, rc_url, rc_headers, active):
    sb, headers = _supabase(spec)
    rows = _get(sb + "/subscriptions", headers, {"select": "user_id", "status": "eq.active",
                "or": f"(expiry_date.gt.{db.iso()},expiry_date.is.null)", "limit": MAX_CANDIDATES + 1})
    if not isinstance(rows, list) or len(rows) > MAX_CANDIDATES:
        raise SourceError("Candidate limit exceeded or malformed Supabase response; use an aggregate reconciliation.")
    # One record per active subscription, irrespective of how many aliases refer to the same purchase.
    seen, accounts, truncated, unknown_category = {}, set(), False, False
    for row in rows:
        try:
            uid = str(UUID(str(row.get("user_id"))))
        except (AttributeError, TypeError, ValueError):
            unknown_category = True
            continue
        result = _get(f"{rc_url}/customers/{uid}/subscriptions", rc_headers, {"environment": "production", "limit": 100})
        truncated |= bool(result.get("next_page"))
        qualifying = [s for s in result["items"] if s.get("environment") == "production"
                      and s.get("status") in ("active", "in_grace_period") and s.get("gives_access") is True
                      and s.get("ownership") == "purchased" and s.get("store") not in ("promotional", "test_store")
                      and float((s.get("total_revenue_in_usd") or {}).get("gross") or 0) > 0]
        if not qualifying:
            continue
        internal = _get(sb + "/rpc/is_internal_user", headers, {"p_user_id": uid})
        # The subscriptions foreign key ties the user to auth.users. The RPC checks the app's domain and internal roster.
        for sub in qualifying:
            sid = sub.get("id")
            if not sid or type(internal) is not bool or (sid in seen and seen[sid] != (uid, internal)):
                unknown_category = True
                if sid:
                    seen[sid] = (None, None)
                continue
            seen[sid] = (uid, internal)
            accounts.add(uid)
    internal_n = sum(v is True for _, v in seen.values())
    external_n = sum(v is False for _, v in seen.values())
    return {"status": "ok", "source": "Supabase subscriptions, is_internal_user and RevenueCat production subscriptions",
            "candidate_accounts": len(rows), "matched_accounts": len(accounts), "external_paid_subscriptions": external_n,
            "internal_paid_subscriptions": internal_n, "unclassified_active_subscriptions": max(0, active - internal_n - external_n),
            "complete": not (truncated or unknown_category) and internal_n + external_n == active}


def _posthog(app, spec, days, cutoff):
    from cc import collect
    expected = (spec.get("ids") or {}).get("posthog_project")
    if not expected or str(expected) != str(config.app_secret(app,"POSTHOG_PROJECT_ID")):
        raise SourceError("PostHog connection does not match this workspace.")
    cohort = (spec.get("billing") or {}).get("posthog_internal_cohort")
    if type(cohort) is not int or cohort <= 0:
        raise SourceError("Internal PostHog cohort not configured.")
    events = (*RC_EVENTS, *CLIENT_EVENTS)
    names = ", ".join(map(repr, events))
    fields = ("events", "people", "internal_events", "mobile_production_events", "positive_revenue_events",
              "confirmed_production_events", "known_test_events", "unknown_environment_events", "paid_events_excluded_by_mobile_filter",
              "eligible_paid_people")
    query = (f"SELECT event, count(), uniqExact(person_id), countIf(person_id IN COHORT {cohort}), "
             f"countIf(properties.release_channel = 'production'), countIf({RC_PAID}), "
             f"countIf({RC_PRODUCTION}), countIf({RC_SANDBOX}), countIf(NOT {RC_PRODUCTION} AND NOT {RC_SANDBOX}), "
             f"countIf({RC_PAID} AND NOT {RC_SANDBOX} AND person_id NOT IN COHORT {cohort} "
             f"AND coalesce(toString(properties.release_channel),'') != 'production'), "
             f"uniqExactIf(person_id, {RC_PAID} AND NOT {RC_SANDBOX} AND person_id NOT IN COHORT {cohort}) FROM events "
             f"WHERE {utc_window(days, cutoff)} AND event IN ({names}) GROUP BY event")
    counts = {name: dict.fromkeys(fields, 0) for name in events}
    for name, *values in collect.scoped_hogql(app,query):
        if name in counts:
            counts[name] = dict(zip(fields, map(int, values), strict=True))
    return {"status": "ok", "events": {k: counts[k] for k in RC_EVENTS}}, {
        "status": "ok", "source": "PostHog client checkout events; trials and purchases can both trigger checkout success",
        "events": {k: counts[k] for k in CLIENT_EVENTS}}


def _independent_paid_days(app, days, cutoff):
    """Query the union of paid event types directly, deduplicated by person within each UTC day."""
    from cc import collect
    cohort = collect._posthog_cohort(app)
    query = (f"SELECT toString(toDate(toTimeZone(timestamp, 'UTC'))), uniqExact(person_id) FROM events WHERE "
             f"{utc_window(days, cutoff)} AND event IN ('rc_initial_purchase_event', 'rc_trial_converted_event') "
             f"AND {RC_PAID} AND NOT {RC_SANDBOX} AND person_id NOT IN COHORT {cohort} GROUP BY 1")
    counts = {(cutoff.date() - timedelta(days=i)).isoformat(): 0 for i in range(days)}
    seen = set()
    for day, count in collect.scoped_hogql(app,query):
        if day not in counts or day in seen or type(count) is not int or count < 0:
            raise SourceError("Independent daily PostHog audit returned invalid date coverage or counts.")
        seen.add(day)
        counts[day] = count
    return counts


def _stored_coverage(conn, app, days, cutoff):
    """Compare the independent provider reading, fresh executable collector and stored daily series separately."""
    from cc import collect
    # Read the independent baseline first. An event ingested during these reads can increase the later
    # collector result, which is never treated as authority to repair omitted events.
    baseline = _independent_paid_days(app, days, cutoff)
    expected = collect.posthog_billing_rows(app, days, cutoff)
    paid = {day: n for (day, metric, dim), n in expected.items() if metric == "first_purchases" and dim == ""}
    if paid.keys() != baseline.keys() or any(type(n) not in (int,float) or n < 0 or n != int(n) for n in paid.values()):
        raise SourceError("Fresh collector returned incomplete date coverage.")
    delta = [{"day":day, "posthog":n, "collector":int(paid[day])} for day,n in sorted(baseline.items()) if n != paid[day]]
    surplus = sum(d["collector"] > d["posthog"] for d in delta)
    short_completed = [d for d in delta if d["collector"] < d["posthog"] and d["day"] < cutoff.date().isoformat()]
    # A surplus on another day may indicate a bucket shift. Current-day-only gaps are provisional.
    # Neither authorizes an omission repair, even if the net total differs.
    audit = {"matches":not delta, "days_compared":len(baseline), "events_before":db.iso(cutoff),
             "posthog_person_days":sum(baseline.values()), "collector_person_days":int(sum(paid.values())),
             "days_with_surplus":surplus, "completed_days_with_shortfall":len(short_completed),
             "omission_confirmed":bool(short_completed) and not surplus, "differences":delta[:10],
             "different_days":len(delta), "first_completed_shortfall":next(iter(short_completed), None)}
    series = sorted({m for _, m, _ in expected})
    selected = conn.execute("SELECT day,metric,dim,value FROM metric_daily WHERE app=? AND source='posthog' AND dim='' "
                            f"AND metric IN ({','.join('?' for _ in series)}) AND day BETWEEN ? AND ?",
                            (app, *series, min(day for day, _, _ in expected), max(day for day, _, _ in expected)))
    actual = {(day, metric, dim): value for day, metric, dim, value in selected}
    return {"status": "ok", "matches": expected == actual, "independent_audit":audit, "replay_digest":collect.billing_digest(expected),
            "expected_rows": len(expected), "stored_rows": len(actual),
            "different_or_missing_rows": sum(v != actual.get(k) for k, v in expected.items()),
            "expected_totals": {m: int(sum(v for (_, metric, _), v in expected.items() if metric == m)) for m in series}}


def billing_evidence(conn, app, days=90):
    """Gather minimized provider evidence. No persistence, provider writes, user listings or model calls."""
    days = min(365, max(1, int(days)))
    cutoff = db.utcnow().astimezone(timezone.utc).replace(microsecond=0)
    spec = config.apps().get(app) or {}
    def error(exc):
        return {"status": "unavailable", "reason": str(exc) if isinstance(exc, SourceError) else "Provider read unavailable."}
    rc = sb = ph = client = {"status": "unavailable"}
    base = None
    try:
        if not (spec.get("billing") or {}).get("revenuecat_project_name"):
            raise SourceError("No RevenueCat project bound to this workspace.")
        headers = {"Authorization": "Bearer " + config.app_secret(app,"REVENUECAT_API_KEY")}
        base = RC + "/" + project(spec, _get(RC, headers)["items"])
        overview = _get(base + "/metrics/overview", headers, {"currency": "USD"})
        ms = {m["id"]: m["value"] for m in overview["metrics"]}
        rc = {"status": "ok", "source": "RevenueCat project overview", "active_paid_subscriptions": int(ms["active_subscriptions"]),
              "active_trials": ms.get("active_trials"), "mrr_usd": ms.get("mrr"), "gross_revenue_28d_usd": ms.get("revenue")}
    except (SourceError, config.MissingSecret, KeyError, ValueError, TypeError) as exc:
        rc = error(exc)
    try:
        if not base or rc["status"] != "ok":
            raise SourceError("Cannot confirm Supabase accounts without a scoped RevenueCat overview.")
        sb = _join(spec, base, headers, rc["active_paid_subscriptions"])
    except (SourceError, KeyError, TypeError, ValueError) as exc:
        sb = error(exc)
    try:
        ph, client = _posthog(app, spec, days, cutoff)
    except (RuntimeError, config.MissingSecret, TypeError, ValueError, KeyError) as exc:
        ph = client = error(exc)
    complete = bool(sb.get("complete"))
    suppressed = sum(ph.get("events", {}).get(k, {}).get("paid_events_excluded_by_mobile_filter", 0) for k in RC_EVENTS[:2])
    tracking_complete = ph["status"] == "ok" and suppressed > 0
    coverage = None
    defect = None
    if conn is not None and ph["status"] == "ok":
        try:
            coverage = _stored_coverage(conn, app, days, cutoff)
            audit = coverage["independent_audit"]
            if audit["omission_confirmed"]:
                example = audit["first_completed_shortfall"]
                defect = (f"On {example['day']} UTC, PostHog counted {example['posthog']} eligible paying people "
                          f"across initial purchases and trial conversions. The fresh collector counted {example['collector']}. "
                          f"It undercounted on {audit['completed_days_with_shortfall']} completed UTC day(s), "
                          f"with no daily surplus in the same {days}-day window ending {db.iso(cutoff)}.")
            tracking_complete = coverage["matches"] and audit["matches"] and audit["posthog_person_days"] > 0
        except (RuntimeError, config.MissingSecret, KeyError, ValueError, TypeError, OverflowError, sqlite3.Error) as exc:
            coverage = error(exc)
            tracking_complete = False
        ph["local_collection"] = coverage
    summary = (f"RevenueCat reports {rc['active_paid_subscriptions']} active paid subscriptions. " if rc["status"] == "ok" else "RevenueCat overview unavailable. ")
    if sb["status"] == "ok":
        summary += (f"Supabase and RevenueCat confirmed {sb['external_paid_subscriptions']} subscriptions outside the internal-account rule "
                    f"and {sb['internal_paid_subscriptions']} internal. ")
    if not complete:
        summary += "Current payer classification is incomplete. "
    if ph["status"] == "ok":
        summary += f"The former mobile filter excluded {suppressed} positive-revenue initial purchases or trial conversions in {days} days."
    if defect:
        summary += " " + defect
        tracking_complete = True  # the question whether a repair is needed is now answered
    elif coverage and (coverage.get("independent_audit") or {}).get("matches") is False:
        summary += " The fresh collector disagrees with the independent UTC-day purchase audit. The difference needs review."
    elif coverage and coverage.get("matches"):
        summary += f" All {coverage['stored_rows']} local billing measurements match the corrected daily provider query."
    steps = []
    if not complete:
        steps.append(sb.get("reason", "Check unmatched active production receipts and their Supabase account linkage."))
    repair = {}
    if defect:
        # Keep the verified diagnostic when a workspace is missing the repo binding. The card can
        # stage a separately reviewable repair once that binding and the coding budget become available.
        from cc.billing_scope import TAG
        repair["repair"] = {"confirmed": True, "condition":"zero" if audit["collector_person_days"] == 0 else "partial",
                            "code": TAG, "repo": (spec.get("billing") or {}).get("collector_repo"), "title": "Fix omitted paid events in the PostHog collector",
                            "evidence": defect, "check": "Replay the same UTC window. Count an eligible paid person once per day "
                            "and exclude test receipts, internal accounts and zero-revenue events in regression tests."}
        if repair["repair"]["repo"] in (spec.get("product", {}).get("repos") or {}):
            steps.append("Review the Command Center collector repair before approving code changes.")
        else:
            steps.append("Bind the Command Center collector repository to this workspace before proposing a repair.")
    elif coverage and (coverage.get("independent_audit") or {}).get("matches") is False:
        steps.append("Review the daily collector differences, UTC buckets and current-day ingestion. A settled omission has not been established.")
    elif coverage and coverage.get("matches") is False:
        steps.append(f"Refresh the five local billing series for {days} days; {coverage['different_or_missing_rows']} measurements differ or are missing.")
    elif not tracking_complete:
        steps.append("Verify RevenueCat delivery and event names for a known production receipt before diagnosing app instrumentation.")
    return {**repair, "repair_required": bool(defect), "period_days": days, "checked_at": db.iso(), "events_before": db.iso(cutoff),
            "revenuecat": rc, "posthog": ph, "client": client, "supabase": sb,
            "classification_complete": complete, "tracking_complete": tracking_complete, "summary": summary.strip(), "next": steps,
            "limitations": ["Active subscriptions are a snapshot. The event counts cover a period and may include expired subscribers.",
                            "Unmarked RevenueCat integration events show delivery but do not prove a production receipt.",
                            "External means outside this app's configured Supabase internal-account rule; undisclosed test accounts may exist.",
                            "No customer identifiers, profile fields, transaction identifiers or model calls are included in this evidence."]}


def main(argv=None):
    import argparse
    from cc import collect
    ap = argparse.ArgumentParser(description="Review scoped billing providers or recompute only local billing metrics.")
    ap.add_argument("--app", required=True)
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--backfill", action="store_true", help="Update only the five local PostHog billing series.")
    args = ap.parse_args(argv)
    if not 1 <= args.days <= 365:
        ap.error("--days must be between 1 and 365")
    if args.backfill:
        rows = collect.posthog_billing_rows(args.app, args.days)
        conn = db.connect()
        try:
            with db.tx(conn):
                count = collect._put(conn, args.app, "posthog", rows)
            print(json.dumps({"app": args.app, "days": args.days, "rows": count, "series": sorted({k[1] for k in rows})}))
        finally:
            conn.close()
        return 0
    evidence = billing_evidence(None, args.app, args.days)
    print(json.dumps(evidence, indent=2))
    return 0 if all(evidence[source]["status"] == "ok" for source in ("revenuecat", "posthog", "supabase")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
