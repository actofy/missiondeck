"""The scoreboard, from stored numbers only. Plain code, no model.

  python -m cc.state --app demo      (prints the scoreboard as JSON)
"""
import argparse
import json
import math
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import yaml

from cc import checks, config, db

MIN_SAMPLE = 30          # smallest denominator a rate is trusted on
FRESH_DAYS = 2
RATE_DAYS = 28
RECENT = 35              # metric_ids looks this far back
# key -> how it is computed. snap: latest stored value. avg: daily average over 7 days. ratio: sum(num) / sum(den) over 28 days.
NUMBERS: dict[str, tuple] = {
    "mrr": ("snap", "revenuecat.mrr"),
    "payers": ("snap", "revenuecat.payers"),
    "trials": ("snap", "revenuecat.trials"),
    "installs_per_day": ("avg", "posthog.installs"),
    "store_impressions": ("avg", "asc.store_impressions"),
    "page_views": ("avg", "asc.page_views"),
    "downloads": ("avg", "asc.downloads"),
    "tap_rate": ("ratio", "asc.page_views", "asc.store_impressions"),
    "install_to_trial": ("ratio", "posthog.trial_starts", "posthog.installs"),
    "trial_to_paid": ("ratio", "posthog.trial_conversions", "posthog.billing_trial_starts"),
    "day2_return": ("ratio", "posthog.day2_returned", "posthog.day2_cohort"),
}
FUNNEL_WALK = ("tap_rate", "installs_per_day", "install_to_trial", "trial_to_paid", "day2_return")
FUNNEL_STEPS = (("installs", "Installed"), ("onboarding_completed", "Finished onboarding"), ("chapter1_started", "Started chapter 1"),
                ("chapter1_completed", "Finished chapter 1"), ("paywall_impressions", "Saw the paywall"),
                ("trial_starts", "Started a trial"), ("first_purchases", "Paid events observed"))
SOURCES = ("revenuecat", "posthog", "posthog_web", "appleads", "asc")


@lru_cache(maxsize=1)
def definitions() -> dict:
    return yaml.safe_load((Path(__file__).parent / "definitions.yaml").read_text())


def _today() -> date:
    return db.utcnow().date()


def _daily(conn, app: str, metric_id: str, dim: str = "") -> dict[str, float]:
    source, metric = metric_id.split(".", 1)
    rows = conn.execute("SELECT day, value FROM metric_daily WHERE app=? AND source=? AND metric=? AND dim=?",
                        (app, source, metric, dim)).fetchall()
    return {r["day"]: r["value"] for r in rows}


def _window(vals: dict[str, float], end: date, n: int) -> list[float]:
    days = {(end - timedelta(days=i)).isoformat() for i in range(n)}
    return [v for d, v in vals.items() if d in days]


def _value_at(conn, app: str, spec: tuple, end: date) -> tuple[float | None, float | None]:
    """(value, sample) for one number as of `end`. None when the stored data cannot support it."""
    kind = spec[0]
    if kind == "snap":
        vals = _daily(conn, app, spec[1])
        days = [d for d in vals if d <= end.isoformat()]
        return (vals[max(days)], None) if days else (None, None)
    if kind == "avg":
        w = _window(_daily(conn, app, spec[1]), end, 7)
        return (sum(w) / 7, sum(w)) if w else (None, None)
    num, den = (_window(_daily(conn, app, m), end, RATE_DAYS) for m in spec[1:])
    return (sum(num) / sum(den) * 100, sum(den)) if num and sum(den) else (None, None)


def _anchor(conn, app: str, spec: tuple) -> date | None:
    """Last day a number can be judged on: its newest stored day, never today (a partial day)."""
    vals = _daily(conn, app, spec[-1] if spec[0] == "ratio" else spec[1])
    if not vals:
        return None
    return min(date.fromisoformat(max(vals)), _today() - timedelta(days=1)) if spec[0] != "snap" else date.fromisoformat(max(vals))


def _newest(conn, app: str, source: str) -> str | None:
    return conn.execute("SELECT MAX(day) FROM metric_daily WHERE app=? AND source=?", (app, source)).fetchone()[0]


def _fresh(conn, app: str, source: str) -> bool:
    newest = _newest(conn, app, source)
    return bool(newest) and (_today() - date.fromisoformat(newest)).days <= FRESH_DAYS


def _change(now: float | None, then: float | None) -> float | None:
    return None if now is None or then is None else round(now - then, 4)


def _numbers(conn, app: str) -> list[dict]:
    out = []
    for key, spec in NUMBERS.items():
        d = definitions()["metrics"][key]
        end = _anchor(conn, app, spec)
        value, sample = _value_at(conn, app, spec, end) if end else (None, None)
        back = {n: _value_at(conn, app, spec, end - timedelta(days=n))[0] if end else None for n in (7, 28)}
        out.append({"key": key, "label": d["label"], "value": None if value is None else round(value, 4), "unit": d["unit"],
                    "day": end.isoformat() if end else None, "d7": _change(value, back[7]), "d28": _change(value, back[28]),
                    "fresh": _fresh(conn, app, d["source"]), "source": d["source"], "target": d.get("target"),
                    "sample": None if sample is None else round(sample, 4)})
    return out


def _binding(numbers: list[dict]) -> dict:
    """First funnel step that is under its target and has enough sample; unmeasurable steps are named and the top stays binding."""
    by_key = {n["key"]: n for n in numbers}
    unmeasured = []
    for key in FUNNEL_WALK:
        n = by_key[key]
        if n["target"] is None:
            continue
        if n["value"] is None or (n["unit"] == "pct" and (n["sample"] or 0) < MIN_SAMPLE):
            unmeasured.append(f"{n['label']} has {int(n['sample'] or 0)} of the {MIN_SAMPLE} samples needed")
        elif n["value"] < n["target"]:
            return {"key": key, "why": f"{n['label']} is {n['value']:.1f} against a target of {n['target']} on {int(n['sample'])} samples"}
    why = "every measured step meets its target, so volume at the top of the funnel is the limit"
    if unmeasured:
        why = "; ".join(unmeasured) + "; staying at the top of the funnel (volume)"
    return {"key": "installs_per_day", "why": why}


def gates(conn, app: str) -> list[dict]:
    trials = _daily(conn, app, "posthog.trial_starts")
    today = _today()
    have = sum(_window(trials, today, 90))
    rate = sum(_window(trials, today - timedelta(days=1), RATE_DAYS)) / RATE_DAYS
    out = []
    for key, g in definitions()["gates"].items():
        need = g["need"]
        out.append({"key": key, "label": g["label"], "have": have, "need": need, "open": have >= need,
                    "eta_days": 0 if have >= need else math.ceil((need - have) / rate) if rate else None})
    return out


def _health(conn, app: str, numbers: list[dict]) -> list[dict]:
    out = []
    for source in SOURCES:
        newest, last_ok = _newest(conn, app, source), db.get_setting(conn, f"collect.{source}.last_ok")
        out.append({"key": f"source:{source}", "ok": _fresh(conn, app, source), "newest": newest, "last_ok": last_ok,
                    "detail": f"newest day {newest or 'none'}, last ok {last_ok or 'never'}"})
    out.append({"key": "drive", "ok": config.drive_available(), "detail": "external drive mounted" if config.drive_available() else "drive not mounted"})
    recent = checks.results_missing(conn, app, checks.RESULTS_GRACE_DAYS, checks.RESULTS_BACKLOG_DAYS)
    backlog = len(checks.results_missing(conn, app)) - len(recent)
    note = f"; {backlog} older than {checks.RESULTS_BACKLOG_DAYS} days are backlog and do not count" if backlog else ""
    out.append({"key": "post_results", "ok": not recent,
                "detail": (f"{len(recent)} posts from {checks.RESULTS_GRACE_DAYS} to {checks.RESULTS_BACKLOG_DAYS} days ago have no results" if recent
                           else "every post from the last two weeks has results or is marked gone") + note})
    try:
        from cc import reels, youtube
        row = youtube.health(conn, reels.rcfg(app).get("routes", {}).get("youtube") == "local")
    except OSError:
        row = None  # an app without a reels file
    if row:
        out.append(row)
    payers = next(n["value"] for n in numbers if n["key"] == "payers")
    samples = _window(_daily(conn, app, "posthog.first_purchases"), _today(), 90)
    purchases = sum(samples) if samples else None
    # A current subscription snapshot and a count of purchase events over time cannot establish identity or equality.
    status = ("missing" if purchases is None or payers is None else
              "review" if payers > 0 and purchases == 0 else "observed")
    detail = (f"RevenueCat current payers {payers if payers is not None else 'unknown'}. "
              f"PostHog first purchases in 90 days {format(purchases, 'g') if purchases is not None else 'unknown'}. ")
    out.append({"key": "reconcile", "ok": status == "observed", "status": status, "detail": detail + {
        "missing": "One or both readings are unavailable.",
        "review": "Review event coverage. Existing subscriptions may predate this window.",
        "observed": "These readings cover different periods and do not establish payer identity.",
    }[status]})
    return out


def scoreboard(conn, app: str) -> dict:
    numbers = _numbers(conn, app)
    return {"app": app, "as_of": db.iso(), "numbers": numbers, "binding": _binding(numbers),
            "gates": gates(conn, app), "health": _health(conn, app, numbers)}


def metric_ids(conn, app: str) -> set[str]:
    """Every id a card may cite: each stored series with data in the last 35 days ("source.metric", "source.metric|dim"),
    plus the names the snapshot shows the model: scoreboard numbers that have a value, gates and funnel steps."""
    since = (_today() - timedelta(days=RECENT)).isoformat()
    rows = conn.execute("SELECT DISTINCT source, metric, dim FROM metric_daily WHERE app=? AND day>=?", (app, since)).fetchall()
    stored = {f"{r['source']}.{r['metric']}" + (f"|{r['dim']}" if r["dim"] else "") for r in rows}
    board = scoreboard(conn, app)
    shown = {n["key"] for n in board["numbers"] if n["value"] is not None} | {g["key"] for g in board["gates"]}
    return stored | shown | {m for m, _ in FUNNEL_STEPS}


def funnel(conn, app: str, days: int = 28) -> dict:
    end = _today()
    counts = [sum(_window(_daily(conn, app, f"posthog.{m}"), end, days)) for m, _ in FUNNEL_STEPS]
    steps = [{"key": m, "label": label, "count": c, "rate_from_prev": (c / counts[i - 1] if i and counts[i - 1] else None),
              "share_of_installs": c / counts[0] if counts[0] else None}
             for i, ((m, label), c) in enumerate(zip(FUNNEL_STEPS, counts))]
    rows = conn.execute("SELECT dim, SUM(value) AS n FROM metric_daily WHERE app=? AND source='posthog' AND metric='installs' "
                        "AND dim!='' AND day>? GROUP BY dim", (app, (end - timedelta(days=days)).isoformat())).fetchall()
    by: dict[str, dict] = {"platform": {}, "source": {}}
    for r in rows:
        kind, value = r["dim"].split(":", 1)
        by[kind][value] = r["n"]
    return {"steps": steps, "by": by}


def series(conn, app: str, key: str, days: int = 90, dim: str = "") -> list[tuple[str, float]]:
    """Daily values of one stored metric ("source.metric"), oldest first."""
    since = (_today() - timedelta(days=days - 1)).isoformat()
    return sorted((d, v) for d, v in _daily(conn, app, key, dim).items() if d >= since)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m cc.state")
    ap.add_argument("--app", default="demo")
    conn = db.connect()
    db.init_db(conn)
    print(json.dumps(scoreboard(conn, ap.parse_args(argv).app), indent=2))


if __name__ == "__main__":
    main()
