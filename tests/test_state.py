from datetime import timedelta

import pytest

from cc import config, db, state


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setitem(config.cfg(), "extra_env_files", [])
    monkeypatch.setattr(config, "drive_available", lambda: True)


def day(n):
    return (state._today() - timedelta(days=n)).isoformat()


def put(conn, source, metric, per_day, days=28, dim="", start=1):
    for i in range(start, start + days):
        db.upsert_metric(conn, "demo", day(i), source, metric, per_day, dim)


def number(board, key):
    return next(n for n in board["numbers"] if n["key"] == key)


def funnel_data(conn, installs=2, trials=0.5, purchases=0.0):
    put(conn, "posthog", "installs", installs)
    put(conn, "posthog", "trial_starts", trials)
    put(conn, "posthog", "first_purchases", purchases + 1)  # direct purchases do not count as trial conversions
    put(conn, "posthog", "trial_conversions", purchases)
    put(conn, "posthog", "billing_trial_starts", trials)


def test_rates_over_trailing_28_days_with_sample(conn):
    funnel_data(conn, installs=2, trials=0.5, purchases=0.25)
    put(conn, "asc", "store_impressions", 100)
    put(conn, "asc", "page_views", 4)
    b = state.scoreboard(conn, "demo")
    assert number(b, "install_to_trial")["value"] == 25.0 and number(b, "install_to_trial")["sample"] == 56
    assert number(b, "trial_to_paid")["value"] == 50.0 and number(b, "trial_to_paid")["sample"] == 14
    assert number(b, "tap_rate")["value"] == 4.0 and number(b, "tap_rate")["sample"] == 2800
    assert number(b, "installs_per_day")["value"] == 2.0 and number(b, "installs_per_day")["fresh"] is True
    assert number(b, "install_to_trial")["target"] == 3 and number(b, "payers")["target"] == 42


def test_day2_return_from_its_two_metrics(conn):
    put(conn, "posthog", "day2_cohort", 4, start=4)
    put(conn, "posthog", "day2_returned", 1, start=4)
    n = number(state.scoreboard(conn, "demo"), "day2_return")
    assert n["value"] == 25.0 and n["sample"] == 4 * 28


def test_changes_versus_a_week_and_four_weeks_earlier(conn):
    put(conn, "posthog", "installs", 1, days=28, start=1)      # weeks ending 7 and 28 days ago
    put(conn, "posthog", "installs", 3, days=7, start=1)
    put(conn, "revenuecat", "payers", 2, days=1, start=8)
    put(conn, "revenuecat", "payers", 5, days=1, start=1)
    b = state.scoreboard(conn, "demo")
    assert number(b, "installs_per_day")["value"] == 3.0 and number(b, "installs_per_day")["d7"] == 2.0
    assert number(b, "payers")["value"] == 5.0 and number(b, "payers")["d7"] == 3.0 and number(b, "payers")["d28"] is None


def test_stale_and_empty_numbers(conn):
    put(conn, "asc", "store_impressions", 50, days=5, start=6)
    b = state.scoreboard(conn, "demo")
    assert number(b, "store_impressions")["fresh"] is False
    assert number(b, "mrr")["value"] is None and number(b, "mrr")["fresh"] is False


def test_binding_is_first_measured_step_under_target(conn):
    funnel_data(conn, installs=2, trials=0.02)                  # 1% install-to-trial on 56 installs
    b = state.scoreboard(conn, "demo")["binding"]
    assert b["key"] == "install_to_trial" and "56 samples" in b["why"]


def test_binding_stays_at_top_when_sample_is_too_small(conn):
    put(conn, "posthog", "installs", 0.5, days=28)              # 14 installs, below the minimum of 30
    put(conn, "posthog", "trial_starts", 0, days=28)
    b = state.scoreboard(conn, "demo")["binding"]
    assert b["key"] == "installs_per_day" and "14 of the 30 samples" in b["why"]


def test_binding_with_everything_on_target_points_to_volume(conn):
    funnel_data(conn, installs=2, trials=0.5)
    assert state.scoreboard(conn, "demo")["binding"]["key"] == "installs_per_day"


def test_gate_eta_from_trailing_rate(conn):
    put(conn, "posthog", "trial_starts", 0.5, days=28)         # 14 over the last 28 days, 0.5 a day
    g = state.scoreboard(conn, "demo")["gates"][0]
    assert (g["key"], g["have"], g["need"], g["open"], g["eta_days"]) == ("paid_ads", 14, 50, False, 72)


def test_gate_eta_none_without_rate_and_open_when_met(conn):
    assert state.scoreboard(conn, "demo")["gates"][0]["eta_days"] is None
    put(conn, "posthog", "trial_starts", 1, days=60)
    g = state.scoreboard(conn, "demo")["gates"][0]
    assert g["open"] is True and g["eta_days"] == 0


def test_health_sources_drive_and_reconciliation(conn, monkeypatch):
    put(conn, "revenuecat", "payers", 9, days=1)
    put(conn, "posthog", "first_purchases", 0, days=3)
    db.set_setting(conn, "collect.posthog.last_ok", "2026-12-03T00:00:00Z")
    h = {x["key"]: x for x in state.scoreboard(conn, "demo")["health"]}
    assert h["source:posthog"]["ok"] is True and "last ok 2026-12-03T00:00:00Z" in h["source:posthog"]["detail"]
    assert h["source:asc"]["ok"] is False and "never" in h["source:asc"]["detail"]
    assert h["drive"]["ok"] is True
    assert h["reconcile"]["ok"] is False and "payers 9.0" in h["reconcile"]["detail"] and "purchases in 90 days 0" in h["reconcile"]["detail"]
    monkeypatch.setattr(config, "drive_available", lambda: False)
    assert {x["key"]: x for x in state.scoreboard(conn, "demo")["health"]}["drive"]["ok"] is False


def test_payer_health_never_treats_small_zero_as_reconciled_or_a_missing_series_as_zero(conn):
    put(conn, "revenuecat", "payers", 2, days=1)
    def health():
        return next(row for row in state.scoreboard(conn, "demo")["health"] if row["key"] == "reconcile")
    assert health()["status"] == "missing" and "90 days unknown" in health()["detail"]
    put(conn, "posthog", "first_purchases", 0, days=1)
    assert health()["status"] == "review" and not health()["ok"]
    put(conn, "posthog", "first_purchases", 15, days=1)
    assert health()["status"] == "observed" and "do not establish payer identity" in health()["detail"]


def test_metric_ids_series_and_funnel(conn):
    put(conn, "posthog", "installs", 2, days=3)
    put(conn, "posthog", "installs", 1, days=3, dim="platform:ios")
    put(conn, "posthog", "installs", 1, days=3, dim="source:google")
    put(conn, "posthog", "onboarding_completed", 1, days=3)
    put(conn, "posthog", "old", 1, days=1, start=50)
    ids = state.metric_ids(conn, "demo")
    assert {"posthog.installs", "posthog.installs|platform:ios", "posthog.onboarding_completed"} <= ids
    assert "posthog.old" not in ids
    assert state.series(conn, "demo", "posthog.installs", days=4) == [(day(3), 2), (day(2), 2), (day(1), 2)]
    f = state.funnel(conn, "demo")
    assert [s["count"] for s in f["steps"][:2]] == [6, 3] and f["steps"][1]["rate_from_prev"] == 0.5
    assert f["steps"][0]["rate_from_prev"] is None and f["steps"][2]["rate_from_prev"] == 0.0
    assert f["by"] == {"platform": {"ios": 3}, "source": {"google": 3}}
    assert [x["share_of_installs"] for x in f["steps"][:3]] == [1.0, 0.5, 0.0]


def test_funnel_share_of_installs_stays_sane_when_a_step_skips_the_one_before(conn):
    put(conn, "posthog", "installs", 1, days=10)
    put(conn, "posthog", "chapter1_completed", 0.1, days=10)
    put(conn, "posthog", "paywall_impressions", 0.4, days=10)
    steps = {s["key"]: s for s in state.funnel(conn, "demo")["steps"]}
    assert steps["paywall_impressions"]["rate_from_prev"] == pytest.approx(4.0)  # the confusing number, kept in the data
    assert steps["paywall_impressions"]["share_of_installs"] == pytest.approx(0.4)
    assert state.funnel(conn, "other")["steps"][0]["share_of_installs"] is None


def test_health_rows_carry_the_raw_times_for_the_screen(conn):
    db.set_setting(conn, "collect.asc.last_ok", "2026-12-03T00:00:00Z")
    h = {x["key"]: x for x in state.scoreboard(conn, "demo")["health"]}
    assert (h["source:asc"]["last_ok"], h["source:asc"]["newest"]) == ("2026-12-03T00:00:00Z", None)


def _post(conn, pid, days_ago):
    at = db.iso(db.utcnow() - timedelta(days=days_ago))
    conn.execute("INSERT INTO post(id,app,asset_id,channel,platform_post_id,scheduled_at,posted_at,status) VALUES(?,?,?,?,?,?,?,'posted')",
                 (pid, "demo", None, "instagram", "x" + pid, at, at))


def test_post_results_is_red_only_for_posts_three_to_fourteen_days_old(conn):
    _post(conn, "old1", 40)
    _post(conn, "old2", 20)
    _post(conn, "fresh", 1)  # too young to have numbers
    row = {x["key"]: x for x in state.scoreboard(conn, "demo")["health"]}["post_results"]
    assert row["ok"] is True and "2 older than 14 days are backlog" in row["detail"]
    _post(conn, "due", 5)
    row = {x["key"]: x for x in state.scoreboard(conn, "demo")["health"]}["post_results"]
    assert row["ok"] is False and row["detail"].startswith("1 posts from 3 to 14 days ago")
    from cc import checks
    assert len(checks.results_missing(conn, "demo")) == 3  # the report still lists all of them
