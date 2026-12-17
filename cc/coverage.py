"""What Today can prove: a trust label on each funnel stage, the project gate, and the reconciled payer readings.

Every number is read from settings. A stage the sources do not support is Unknown, never zero.
A stale, disputed or immature number is shown in words and is not used to pick the weakest step.
"""
from datetime import datetime, timedelta, timezone

from cc import billing, config, db

# Metric sources written by the posts collector. Their schedule is collect_every_hours.posts.
POST_SOURCES = {"postiz", "meta", "youtube"}
# The order is the funnel order. A missing stage stays in the list so the screen can say so.
STAGES = (
    {"key": "reach", "label": "Reach", "reads": (("postiz", "views"), ("meta", "views")), "kind": "views"},
    {"key": "site_visits", "label": "Website", "reads": (("posthog_web", "pageviews"),), "kind": "aggregate"},
    {"key": "store_visits", "label": "Store visits", "reads": (("posthog_web", "store_click"),), "kind": "tagged"},
    {"key": "installs", "label": "Installs", "reads": (("asc", "downloads"),), "kind": "store"},
    {"key": "first_opens", "label": "First open", "reads": (("posthog", "opens"),), "kind": "aggregate"},
    {"key": "onboarding_completed", "label": "Onboarding", "reads": (("posthog", "onboarding_completed"),), "kind": "aggregate"},
    {"key": "paywall_shown", "label": "Paywall", "reads": (("posthog", "paywall_impressions"),), "kind": "aggregate"},
    {"key": "trial_starts", "label": "Trial", "reads": (("posthog", "trial_starts"), ("posthog", "billing_trial_starts")), "kind": "pair"},
    {"key": "first_payments", "label": "First payment", "reads": (("posthog", "first_purchases_confirmed_production"),), "kind": "aggregate"},
)


def settings() -> dict:
    """Starting values from section 13, overridden by config.yaml when the key is set."""
    c = config.cfg()
    gate, meas = c.get("gate") or {}, c.get("measurement") or {}
    return {
        "window_days": int(gate.get("window_days", 28)),
        "posts": int(gate.get("posts", 10)),
        "store_visits": int(gate.get("store_visits", 100)),
        "installs": int(gate.get("installs", 10)),
        "stale_after": int(meas.get("stale_after_intervals", 2)),
        "lag_days": int(meas.get("store_maturity_lag_days", 3)),
        "store_sources": list(meas.get("store_sources") or ["asc"]),
        "intervals": c.get("collect_every_hours") or {},
    }


def _whole(value):
    if value is None:
        return None
    number = float(value)
    return int(number) if number == int(number) else number


def _interval(source: str, s: dict) -> float | None:
    hours = s["intervals"].get(source)
    if hours is None and source in POST_SOURCES:
        hours = s["intervals"].get("posts")
    return None if hours is None else float(hours)


def _stale(source: str, fetched_at: str | None, as_of: datetime, s: dict) -> bool:
    if not fetched_at:
        return True
    hours = _interval(source, s)
    if hours is None:
        return False  # no schedule is set, so freshness is not judged and the number can still be used
    try:
        at = db.parse_iso(fetched_at)
    except ValueError:
        return True
    return (as_of - at) > timedelta(hours=s["stale_after"] * hours)


def _in_window(day: str, start: str, end: str) -> bool:
    return bool(day) and start <= day <= end


def _join(parts: list[str]) -> str:
    return " ".join(p.strip() for p in parts if p and p.strip())


def _stage(spec: dict, rows: list[dict], as_of: datetime, s: dict) -> dict:
    start = (as_of.date() - timedelta(days=s["window_days"] - 1)).isoformat()
    end = as_of.date().isoformat()
    mature_end = (as_of.date() - timedelta(days=s["lag_days"])).isoformat()
    notes, used = [], []
    present = []  # one total per fresh source, for a pair that must agree
    saw = stale_left = immature_left = suppressed = untagged = False
    for source, metric in spec["reads"]:
        mine = [r for r in rows if r.get("source") == source and r.get("metric") == metric and _in_window(r.get("day") or "", start, end)]
        if not mine:
            continue
        saw = True
        newest = max((r.get("fetched_at") or "" for r in mine), default="")
        if _stale(source, newest or None, as_of, s):
            stale_left = True
            notes.append(f"{source} {metric.replace('_', ' ')} is stale and was left out.")
            continue
        fresh = []
        for r in mine:
            dim = r.get("dim") or ""
            if dim.startswith("suppressed:"):
                suppressed = True
                continue
            if source in s["store_sources"] and (r.get("day") or "") > mature_end:
                immature_left = True
                continue
            if spec["kind"] == "tagged" and not dim.startswith("ct:"):
                untagged = True
                continue
            fresh.append(r)
        if spec["kind"] == "pair":
            if fresh:
                present.append((source, metric, sum(float(r.get("value") or 0) for r in fresh)))
        else:
            used.extend(fresh)
    disputed = spec["kind"] == "pair" and len(present) >= 2 and len({t for _, _, t in present}) > 1
    base = {"key": spec["key"], "label": spec["label"], "disputed": disputed}
    if spec["kind"] == "pair" and present and not disputed:
        if immature_left:
            notes.append("The latest store days are still changing and were left out.")
        return {**base, "trust": "reported_aggregate", "count": _whole(present[0][2]), "for_decision": True,
                "freshness": "fresh", "words": _join(notes)}
    if disputed:
        detail = " and ".join(f"{src} {met.replace('_', ' ')} ({_whole(t):g})" for src, met, t in present)
        return {**base, "trust": "unknown", "count": None, "for_decision": False, "freshness": "fresh",
                "words": _join(notes + [f"{detail} disagree, so this step is not used."])}
    if not used:
        if stale_left:
            words, freshness = _join(notes), "stale"
        elif spec["kind"] == "tagged":
            words, freshness = "The website has not sent a per-post code, so tagged store visits cannot be measured yet.", "missing"
        elif suppressed:
            words, freshness = "iOS campaign installs are suppressed, so that count is unknown.", "missing"
        else:
            words, freshness = "This source is missing.", "missing"
        return {**base, "trust": "unknown", "count": None, "for_decision": False, "freshness": freshness, "words": words}
    if immature_left:
        notes.append("The latest store days are still changing and were left out.")
    if suppressed:
        notes.append("iOS campaign installs are suppressed, so that count is unknown.")
    if untagged and spec["kind"] == "tagged":
        notes.append("Clicks without a per-post code are not counted as tagged store visits.")
    linked = spec["kind"] == "tagged" or (spec["kind"] == "views" and any((r.get("dim") or "").startswith("post:") for r in used))
    trust = "linked" if linked else "reported_aggregate"
    return {**base, "trust": trust, "count": _whole(sum(float(r.get("value") or 0) for r in used)), "for_decision": True,
            "freshness": "fresh", "words": _join(notes)}


def weakest(stages: list[dict]) -> dict | None:
    """The adjacent step with the largest drop in later payers. Stale, disputed, immature and unknown stages are already marked out."""
    best = None
    for i in range(len(stages) - 1):
        cur, nxt = stages[i], stages[i + 1]
        if not cur["for_decision"] or not nxt["for_decision"] or not cur["count"]:
            continue
        rate = nxt["count"] / cur["count"]
        down, prev = 1.0, nxt
        for j in range(i + 1, len(stages) - 1):
            a, b = stages[j], stages[j + 1]
            if a is not prev or not a["for_decision"] or not b["for_decision"] or not a["count"]:
                break
            down *= b["count"] / a["count"]
            prev = b
        gain = cur["count"] * (1 - rate) * down
        if best is None or gain > best["gain"]:
            best = {"from": cur["key"], "to": nxt["key"], "label": f"{cur['label']} to {nxt['label']}", "gain": round(gain, 4),
                    "words": f"The weakest measurable step is {cur['label']} to {nxt['label']}."}
    return best


def report(rows: list[dict], as_of: datetime, s: dict | None = None) -> dict:
    """Stages and the weakest step for one set of metric_daily rows. `as_of` is the clock the freshness and maturity rules use."""
    as_of = as_of.astimezone(timezone.utc)
    s = s or settings()
    stages = [_stage(spec, rows, as_of, s) for spec in STAGES]
    return {"stages": stages, "weakest": weakest(stages)}


def _gate_words(result: str, s: dict, *, installs_suppressed: bool) -> str:
    if result == "pass" and installs_suppressed:
        return "The gate passed on tagged posts and store visits. Reported installs are suppressed, so the gate is judged on store visits."
    if result == "pass":
        return "The gate passed."
    if result == "extended":
        return f"The window stays open until {s['posts']} tagged posts are published."
    if result == "miss":
        return "The window ended before the gate's marks."
    if result == "running" and installs_suppressed:
        return "The window is still open. Reported installs are suppressed, so the gate is judged on store visits."
    return "The window is still open."


def project_gate(*, posts: int, visits, installs, installs_suppressed: bool, now: datetime, started: datetime | None,
                 stored_result: str | None, override_reason: str | None, s: dict | None = None) -> dict:
    """Progress against the project gate. A visit or install count the website or the store has not sent is Unknown, and the gate says so."""
    s = s or settings()
    now = now.astimezone(timezone.utc)
    progress = {
        "posts": {"have": posts, "need": s["posts"]},
        "store_visits": {"have": visits, "need": s["store_visits"], "trust": "unknown" if visits is None else "linked"},
        "installs": {"have": installs, "need": s["installs"],
                     "trust": "unknown" if installs is None else "reported_aggregate", "suppressed": installs_suppressed},
        "started_at": db.iso(started) if started else None,
        "override_reason": override_reason,
    }
    if stored_result == "overridden":
        return {**progress, "result": "overridden", "words": override_reason or "The owner named the next phase anyway."}
    if visits is None:
        return {**progress, "result": "running",
                "words": "Tagged store visits cannot be measured yet. The website has not sent the per-post code."}
    installs_ok = True if installs_suppressed and installs is None else installs is not None and installs >= s["installs"]
    passed = posts >= s["posts"] and visits >= s["store_visits"] and installs_ok
    ended = bool(started) and now >= started + timedelta(days=s["window_days"])
    if passed:
        result = "pass"
    elif posts < s["posts"]:
        result = "extended"
    elif not ended:
        result = "running"
    else:
        result = "miss"
    return {**progress, "result": result, "words": _gate_words(result, s, installs_suppressed=installs_suppressed)}


def _reading(conn, app: str, source: str, metric: str, words: str, trust: str) -> dict:
    row = conn.execute("SELECT day, value FROM metric_daily WHERE app=? AND source=? AND metric=? AND dim='' ORDER BY day DESC LIMIT 1",
                       (app, source, metric)).fetchone()
    if row is None:
        return {"value": None, "source": source, "day": None, "trust": "unknown", "words": "No reading is stored."}
    return {"value": _whole(row["value"]), "source": source, "day": row["day"], "trust": trust, "words": words}


def payers(conn, app: str) -> dict:
    """Payers, first payments, churn and MRR, each with the source and the day of the reading. Churn is Unknown until a source stores it."""
    return {
        "payers": _reading(conn, app, "revenuecat", "payers", "", "reported_aggregate"),
        "first_payments": _reading(conn, app, "posthog", "first_purchases_confirmed_production", billing.FIRST_PAYMENT_NOTE, "reported_aggregate"),
        "churn": {"value": None, "source": None, "day": None, "trust": "unknown", "words": "Churn is not in the stored sources yet."},
        "mrr": _reading(conn, app, "revenuecat", "mrr", "", "reported_aggregate"),
    }


def _sum_dim(conn, app: str, source: str, metric: str, prefix: str, start: str | None, end: str | None) -> tuple[float, bool]:
    """(total inside the window, whether any row of this shape exists). No row at all means the source has not sent it."""
    rows = conn.execute("SELECT day, dim, value FROM metric_daily WHERE app=? AND source=? AND metric=? AND dim LIKE ?",
                        (app, source, metric, prefix + "%")).fetchall()
    if not rows:
        return 0.0, False
    total = 0.0
    for r in rows:
        if start and end and not _in_window(r["day"], start, end):
            continue
        total += float(r["value"] or 0)
    return total, True


def gate_for(conn, app: str, now: datetime | None = None) -> dict:
    now = (now or db.utcnow()).astimezone(timezone.utc)
    s = settings()
    posted = conn.execute("SELECT posted_at FROM post WHERE app=? AND link_code IS NOT NULL AND link_code != '' AND status='posted' AND posted_at IS NOT NULL",
                          (app,)).fetchall()
    stored_start = db.get_setting(conn, "gate.started_at")
    started = db.parse_iso(stored_start) if stored_start else None
    if started is None and posted:
        started = db.parse_iso(min(r["posted_at"] for r in posted))
    if started:
        start_day = started.date().isoformat()
        end_day = (started.date() + timedelta(days=s["window_days"] - 1)).isoformat()
        posts = sum(1 for r in posted if start_day <= r["posted_at"][:10] <= end_day)
    else:
        start_day = end_day = None
        posts = len(posted)
    visits, saw_visits = _sum_dim(conn, app, "posthog_web", "store_click", "ct:", start_day, end_day)
    installs, saw_installs = _sum_dim(conn, app, "asc", "downloads", "campaign:", start_day, end_day)
    suppressed = conn.execute("SELECT 1 FROM metric_daily WHERE app=? AND source='asc' AND metric='downloads' AND dim LIKE 'suppressed:%' LIMIT 1",
                              (app,)).fetchone() is not None
    return project_gate(posts=posts, visits=_whole(visits) if saw_visits else None, installs=_whole(installs) if saw_installs else None,
                        installs_suppressed=suppressed and not saw_installs, now=now, started=started,
                        stored_result=db.get_setting(conn, "gate.result"), override_reason=db.get_setting(conn, "gate.override_reason"), s=s)


def for_app(conn, app: str, now: datetime | None = None) -> dict:
    """The funnel, the gate and the payer readings for one workspace. Reads only."""
    now = now or db.utcnow()
    rows = [dict(r) for r in conn.execute("SELECT day, source, metric, dim, value, fetched_at FROM metric_daily WHERE app=?", (app,))]
    path = report(rows, now)
    return {**path, "gate": gate_for(conn, app, now), "payers": payers(conn, app)}
