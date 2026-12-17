import random
import statistics
from datetime import timedelta

import pytest

from cc import config, constitution, db, measure, state
from cc.missions import Card, Publish, Step


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setitem(config.cfg(), "extra_env_files", [])
    monkeypatch.setattr(config, "drive_available", lambda: True)


def day(n):
    return (db.utcnow().date() - timedelta(days=n)).isoformat()


def put(conn, source, metric, per_day, days=28, dim="", start=1):
    for i in range(start, start + days):
        db.upsert_metric(conn, "demo", day(i), source, metric, per_day, dim)


def card(**kw):
    base = dict(result="r", lane="reels", why="w", steps=[Step(type="reels.write")], target_metric="reels.watch_ratio", baseline=0.35, min_sample=300,
                success_at=0.5, kill_at=0.25, decide_on=(db.utcnow().date() + timedelta(days=10)).isoformat(),
                publishes=[Publish(channel="youtube", count=1)], checks=["c"])
    base.update(kw)
    return Card(**base)


def test_a_metric_nobody_collects_is_refused_until_rows_exist(conn):
    c = card(target_metric="stores.play_installs_per_day", baseline=0, min_sample=100, success_at=1, kill_at=0)
    assert "cannot be judged" in " ".join(measure.admission(conn, "demo", c))
    put(conn, "play", "installs", 2, days=5)
    assert measure.uncollected(conn, "demo", "stores.play_installs_per_day") is None
    assert measure.uncollected(conn, "demo", "reels.watch_ratio") is None  # unknown metrics are not blocked


def test_constitution_rejects_it_with_the_reason(conn):
    c = card(target_metric="web.organic_clicks", lane="web", publishes=[])
    reasons = constitution.review(conn, "demo", c, {"health": [], "gates": []}, set())
    assert any("web.organic_clicks cannot be judged" in r for r in reasons)


def test_a_card_whose_sample_cannot_arrive_is_refused(conn):
    for i, v in enumerate((40, 90, 224, 120)):
        db.upsert_metric(conn, "demo", day(3), "meta", "views", v, f"post:p{i}")
    c = card(min_sample=300)  # 1 reel a day for 1 day at a median of about 105 views
    assert any("cannot arrive" in r for r in measure.admission(conn, "demo", c))
    many = card(min_sample=300, days=5, publishes=[Publish(channel="youtube", count=2)])
    assert not any("cannot arrive" in r for r in measure.admission(conn, "demo", many))


def test_product_card_sample_needs_installs_by_decide_on(conn):
    put(conn, "posthog", "installs", 1.5)
    c = card(target_metric="install_to_trial", lane="product", publishes=[], baseline=0.2, min_sample=80, success_at=0.4, kill_at=0.1,
             decide_on=(db.utcnow().date() + timedelta(days=14)).isoformat())
    assert any("cannot arrive" in r for r in measure.admission(conn, "demo", c))  # 1.5 a day x 14 days = 21 < 80 scaled to 14 of 28 days = 40


def test_silent_without_volume_numbers(conn):
    assert measure.admission(conn, "demo", card()) == []


def test_min_sample_scales_to_the_window():
    assert measure.scaled_min_sample(280, 7) == 70
    assert measure.scaled_min_sample(280, 28) == 280 and measure.scaled_min_sample(280, 60) == 280
    assert measure.scaled_min_sample(1, 3) == 1 and measure.scaled_min_sample(None, 3) is None


def test_pass_line_smaller_than_the_volume_can_show_is_refused(conn):
    put(conn, "posthog", "installs", 5)
    c = card(target_metric="install_to_trial", lane="product", publishes=[], baseline=0.1, min_sample=30, success_at=0.115, kill_at=0.05,
             decide_on=(db.utcnow().date() + timedelta(days=14)).isoformat())
    assert any("2x" in r for r in measure.admission(conn, "demo", c))


def test_no_data_is_never_zero():
    assert measure.shown(None) == "no data" and measure.shown(0, 0) == "no data" and measure.shown(0, 12) == "0" and measure.shown(0.5) == "0.5"


def test_bootstrap_lines_rarely_pass_without_lift_and_usually_with_50_percent():
    rng = random.Random(3)
    draw = lambda lift: max(0.02, rng.gauss(0.35, 0.08)) * lift  # noqa: E731
    hist = [draw(1) for _ in range(300)]
    n = 14
    lines = measure.bootstrap_lines(hist, n)
    rate = lambda lift: sum(statistics.median(draw(lift) for _ in range(n)) >= lines["success_at"] for _ in range(500)) / 500  # noqa: E731
    assert rate(1.0) <= 0.2 and rate(1.5) >= 0.8
    assert lines["kill_at"] < lines["baseline"] < lines["success_at"]


def test_funnel_steps_now_have_targets(conn):
    n = {x["key"]: x for x in state.scoreboard(conn, "demo")["numbers"]}
    assert all(n[k]["target"] is not None for k in ("tap_rate", "trial_to_paid", "day2_return", "install_to_trial"))


# ---- R31 locks, R32 stale pulls and days with data, R76 source dimensions -------------------------------------------

def test_a_lock_lasts_until_decide_on_and_is_released_on_close(conn):
    from cc import missions
    c = card(lock_keys=["k"], cooldown_days=14, decide_on=(db.utcnow().date() + timedelta(days=28)).isoformat())
    until = missions.lock_until(c)
    assert until > db.iso(db.utcnow() + timedelta(days=27))
    short = card(cooldown_days=14, decide_on=(db.utcnow().date() + timedelta(days=2)).isoformat())
    assert missions.lock_until(short) < db.iso(db.utcnow() + timedelta(days=15))
    mid = missions.create(conn, app="demo", lane="reels", title="t", card=c.model_dump(), status="running")
    missions.acquire_locks(conn, mid, ["k"], until)
    assert missions.locked(conn, ["k"]) == ["k"]
    missions.kill(conn, mid, "stopped")
    assert missions.locked(conn, ["k"]) == []


def test_asc_parse_keeps_source_type_and_campaign(tmp_path):
    from cc import collect
    f = tmp_path / "d.tsv"
    f.write_text("Date\tDownload Type\tSource Type\tCampaign\tPage Title\tCounts\n2026-12-01\tFirst-time download\tApp Store Search\t\tNo page\t3\n"
                 "2026-12-01\tFirst-time download\tWeb Referrer\tyt-w49\tNo page\t2\n")
    rows = collect.parse_asc([f], "downloads")
    assert rows[("2026-12-01", "downloads", "source_type:App Store Search")] == 3
    assert rows[("2026-12-01", "downloads", "campaign:yt-w49")] == 2 and rows[("2026-12-01", "downloads", "")] == 5


def test_a_stale_asc_download_fails_the_pull(conn, tmp_path, monkeypatch):
    from cc import collect
    old = tmp_path / "arch" / "app-store-discovery-and-engagement-standard"
    old.mkdir(parents=True)
    (old / "a.csv").write_text(f"Date\tEvent\tCounts\n{day(10)}\tImpression\t50\n")
    from cc import asc_reports
    monkeypatch.setattr(asc_reports, "download", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no network")))
    monkeypatch.setattr(config, "apps", lambda: {"demo": {"ids": {"app_store_id": "123456"}, "sources": {"asc_archives": [str(tmp_path / "arch")]}}})
    with pytest.raises(RuntimeError, match="over 3 days old"):
        collect.asc(conn, "demo", 10)
    assert conn.execute("SELECT COUNT(*) FROM metric_daily WHERE source='asc'").fetchone()[0] == 0


def test_a_rate_divides_by_days_with_data_and_needs_80_percent_coverage(conn):
    from cc import aso_lane
    since = day(10)
    for i in range(1, 9):  # 8 of 10 days
        db.upsert_metric(conn, "demo", day(i), "asc", "store_impressions", 100)
    v, n = aso_lane.value_now(conn, "demo", "stores.impressions_per_day", {}, since)
    assert v == 100 and n == 800  # not 80: days without data are not zero days
    v, n = aso_lane.value_now(conn, "demo", "stores.impressions_per_day", {}, day(20))
    assert (v, n) == (None, 0)  # 8 of 20 days: inconclusive


# ---- R29 go-live ---------------------------------------------------------------------------------------------------------

PR = "https://github.com/owner/site/pull/7"


def test_an_unmerged_pull_request_is_not_delivered(monkeypatch):
    monkeypatch.setattr(measure, "gh_pr", lambda url: {"state": "OPEN", "merged_at": None})
    r = measure.go_live(PR, db.iso())
    assert r["wait"] and "not merged" in r["why"] and r["started"] is None


def test_the_read_waits_until_28_days_after_the_merge(monkeypatch):
    merged = db.iso(db.utcnow() - timedelta(days=10))
    monkeypatch.setattr(measure, "gh_pr", lambda url: {"state": "MERGED", "merged_at": merged})
    r = measure.go_live(PR, db.iso(db.utcnow() - timedelta(days=40)))  # delivery was long ago; the merge was 10 days ago
    assert r["wait"] and r["wait"][:10] == (db.utcnow() + timedelta(days=18)).date().isoformat()
    old = db.iso(db.utcnow() - timedelta(days=30))
    monkeypatch.setattr(measure, "gh_pr", lambda url: {"state": "MERGED", "merged_at": old})
    assert measure.go_live(PR, old)["wait"] is None


def test_github_unreachable_waits_and_a_non_pr_reference_counts_from_delivery(monkeypatch):
    monkeypatch.setattr(measure, "gh_pr", lambda url: None)
    assert "could not be asked" in measure.go_live(PR, db.iso())["why"]
    assert measure.go_live("https://example.com/notes", db.iso())["wait"] is not None  # delivered now: wait 28 days
    assert measure.go_live("https://example.com/notes", db.iso(db.utcnow() - timedelta(days=40)))["wait"] is None


def test_a_closed_pull_request_ends_the_wait_and_a_files_link_is_the_same_pull_request(monkeypatch):
    seen = []
    monkeypatch.setattr(measure, "gh_pr", lambda url: seen.append(url) or {"state": "CLOSED", "merged_at": None})
    r = measure.go_live(PR + "/files", db.iso())
    assert r["closed"] == PR and r["wait"] is None and r["started"] is None and seen == [PR]  # the canonical link is asked about, not "counted as live"


REAL_GH_PR = measure.gh_pr  # the suite replaces measure.gh_pr for every test; this is the real wrapper, taken at import


def test_gh_pr_is_a_thin_wrapper_of_the_one_pull_request_reader(monkeypatch):
    from cc import merge_watch
    asked = []
    monkeypatch.setattr(merge_watch, "pr_state", lambda url, run=None: asked.append(url) or {"state": "MERGED", "merged_at": "2026-12-01T00:00:00Z", "merged": True, "head_oid": "x"})
    assert REAL_GH_PR(PR + "/files") == {"state": "MERGED", "merged_at": "2026-12-01T00:00:00Z"} and asked == [PR + "/files"]
    monkeypatch.setattr(merge_watch, "pr_state", lambda url, run=None: None)
    assert REAL_GH_PR(PR) is None


def test_run_later_requeues_without_spending_an_attempt(conn):
    from cc import jobs
    seen = []

    @jobs.handler("t.later")
    def later(ctx):
        seen.append(1)
        raise jobs.RunLater(db.iso(db.utcnow() + timedelta(days=3)), "not yet")

    jid = jobs.enqueue(conn, "t.later", {}, app="demo")
    jobs.run_due(conn)
    j = conn.execute("SELECT status, attempts, run_after FROM job WHERE id=?", (jid,)).fetchone()
    assert (j["status"], j["attempts"]) == ("queued", 0) and j["run_after"] > db.iso(db.utcnow() + timedelta(days=2))
    jobs.run_due(conn)
    assert len(seen) == 1


# ---- R27 a text card starts measuring when the live listing shows its text -------------------------------------------------

def test_a_store_text_card_waits_for_the_live_listing_and_counts_from_that_day(conn, monkeypatch):
    from types import SimpleNamespace
    from cc import aso_lane, jobs, stores
    monkeypatch.setattr(stores, "refresh", lambda *a, **k: {})
    mid = missions_card(conn)
    prop = {"summary": "s", "edits": [{"locale": "en-US", "field": "subtitle", "text": "Books as films"}], "replies": [], "steps": [], "cards": []}
    aso_lane._keep(conn, mid, "demo", "ios.metadata", prop, {"store": "ios"}, "pushed", pushed_at=db.iso())
    ctx = SimpleNamespace(conn=conn, job={"app": "demo", "mission_id": mid})
    cur = aso_lane.proposal(ctx)
    stores.put(conn, "demo", "ios", "listing", "editable:en-US", {"locale": "en-US", "state": "editable", "subtitle": "Books as films"}, "api")
    stores.put(conn, "demo", "ios", "listing", "live:en-US", {"locale": "en-US", "state": "live", "subtitle": "Old subtitle"}, "api")
    with pytest.raises(jobs.RunLater, match="does not show the new text"):  # pushed into 1.7.0 only: not live
        aso_lane.live_start(ctx, "ios.metadata", cur)
    assert "live_at" not in aso_lane.proposal(ctx)["tags"]
    stores.put(conn, "demo", "ios", "listing", "live:en-US", {"locale": "en-US", "state": "live", "subtitle": "Books as films"}, "api")
    live = aso_lane.live_start(ctx, "ios.metadata", cur)
    assert live[:10] == db.iso()[:10] and aso_lane.proposal(ctx)["tags"]["live_at"] == live
    with pytest.raises(jobs.RunLater, match="read at 28 days"):  # live today: the 28-day read is not due
        aso_lane.live_start(ctx, "ios.metadata", aso_lane.proposal(ctx), 28)


def missions_card(conn):
    from cc import missions
    return missions.create(conn, app="demo", lane="store", title="t", card=card(lane="store", target_metric="stores.impressions_per_day").model_dump(), status="running")


# ---- R24 slots on Resume, R26 one limits function ----------------------------------------------------------------------------

def _approved(conn, **kw):
    import json
    from cc import missions
    c = card(steps=[Step(type="write")], publishes=[], checks=[], lane="x", target_metric=None, **kw)
    mid = missions.propose(conn, app="demo", card=c)
    missions.decide(conn, mid, "yes", missions.card_sig(json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])))
    return mid


def test_resume_cannot_overfill_the_slots_and_the_pause_is_a_slot_wait(conn, monkeypatch):
    from cc import missions
    monkeypatch.setitem(config.cfg()["limits"], "running_missions", 1)
    a, b = _approved(conn), _approved(conn)
    missions.start(conn, a)
    missions.pause(conn, b, "preview")
    assert missions.resume(conn, b) == []  # a is running: b waits for a slot instead of running as a second card
    row = conn.execute("SELECT status, pause_reason FROM mission WHERE id=?", (b,)).fetchone()
    assert row["status"] == "paused" and missions.waits_for_slot(row["pause_reason"])


def test_the_engine_enforces_the_limit_settings_shows(conn, monkeypatch):
    from cc import missions, prefs
    monkeypatch.setitem(config.cfg()["limits"], "running_missions", 1)
    assert missions.limits_for(conn, "demo")["running_missions"] == 1
    prefs.set_(conn, "demo", "limits", {"running_missions": 3})
    assert missions.limits_for(conn, "demo")["running_missions"] == 3
    a, b = _approved(conn), _approved(conn)
    missions.start(conn, a)
    missions.start(conn, b)
    assert {conn.execute("SELECT status FROM mission WHERE id=?", (x,)).fetchone()[0] for x in (a, b)} == {"running"}


def test_store_writes_do_not_share_the_social_daily_cap(conn):
    from cc import jobs, missions
    c = card(lane="store", steps=[Step(type="store.push", input={"channels": ["app_store"], "count": 1}, publishes=True)], publishes=[Publish(channel="app_store", count=1)], target_metric=None)
    mid = missions.propose(conn, app="demo", card=c)
    conn.execute("UPDATE mission SET status='running', approved_sig=? WHERE id=?", (missions.card_sig(c.model_dump()), mid))
    for _ in range(3):  # three review replies already went out today, from other cards
        j = jobs.enqueue(conn, "store.push", {"channels": ["app_store"], "count": 1}, app="demo", mission_id=f"other{_}")
        conn.execute("UPDATE job SET status='done', updated_at=? WHERE id=?", (db.iso(), j))
    jid = jobs.enqueue(conn, "store.push", {"channels": ["app_store"], "count": 1}, app="demo", mission_id=mid)
    ok, why = missions.limits_ok(conn, conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone(), conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone())
    assert ok, why


def test_a_card_with_nothing_left_to_do_closes(conn):
    from datetime import date
    from cc import jobs, missions
    mid = _approved(conn)
    ids = missions.start(conn, mid)
    conn.execute("UPDATE job SET status='done', updated_at=? WHERE id=?", (db.iso(), ids[0]))
    missions.advance(conn, mid, date.today())
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "done"


def test_a_read_stores_when_it_was_meant_and_when_it_happened(conn):
    from cc import jobs
    intended = db.iso(db.utcnow() - timedelta(hours=40))
    job = {"type": "reels.measure", "run_after": intended, "input": '{"after_hours": 24}'}
    t = jobs.read_timing(job, db.utcnow())
    assert t["intended"] == intended and t["late_hours"] == pytest.approx(40, abs=0.1) and t["late"] is True  # a "24 h read" 40 h late
    on_time = jobs.read_timing({**job, "run_after": db.iso(db.utcnow() - timedelta(hours=3))}, db.utcnow())
    assert on_time["late"] is False
    assert jobs.read_timing({"type": "reels.write", "run_after": intended, "input": "{}"}, db.utcnow()) is None


# ---- R76 sources, R78 install row, R74 rank history ---------------------------------------------------------------------------

def test_install_sources_and_the_unknown_share(conn):
    for i in range(1, 4):
        db.upsert_metric(conn, "demo", day(i), "asc", "downloads", 10)
        db.upsert_metric(conn, "demo", day(i), "asc", "downloads", 4, "source_type:App Store Search")
        db.upsert_metric(conn, "demo", day(i), "asc", "downloads", 1, "source_type:Unavailable")
        db.upsert_metric(conn, "demo", day(i), "asc", "downloads", 2, "campaign:yt-w49")
    s = measure.install_sources(conn, "demo")
    assert s["downloads"] == 30 and s["by_campaign"] == {"yt-w49": 6} and s["unknown_share"] == pytest.approx((30 - 12) / 30, abs=0.001)
    assert any("no known source: 60%" in line for line in measure.weekly_digest_lines(conn, "demo"))


def test_the_three_way_install_row_says_no_data_not_zero(conn):
    for i in range(1, 8):
        db.upsert_metric(conn, "demo", day(i), "asc", "downloads", 1)
        db.upsert_metric(conn, "demo", day(i), "posthog", "installs", 2)
    db.upsert_metric(conn, "demo", day(1), "revenuecat", "new_customers_28d", 206)
    row = measure.install_row(conn, "demo")
    assert row["apple_first_downloads"] == 7 and row["posthog_installs"] == 14 and row["revenuecat_new_customers_per_week"] == 51.5 and row["spread"] == 7.4
    assert measure.install_row(conn, "other")["apple_first_downloads"] is None
    assert "Apple no data" in measure.weekly_digest_lines(conn, "other")[0]


# ---- R86 judged on views where the audience is -----------------------------------------------------------------------------------

def test_reels_are_judged_on_views_per_post_on_tiktok_and_youtube(conn):
    from cc import reels
    assert reels.judge_on("demo") == ["tiktok", "youtube"]
    lines = reels.views_lines(conn, "demo", 4)  # no history: the default, with a 2x pass line
    assert lines["baseline"] == 150 and lines["success_at"] == 300 and "2x" in lines["basis"]
    for i, v in enumerate([100, 150, 200, 120, 90, 300, 180, 160, 130, 110]):
        db.upsert_metric(conn, "demo", day(2), "meta", "views", v, f"post:p{i}")
        conn.execute("INSERT INTO post(id,app,asset_id,channel,status) VALUES(?,?,?,?,?)", (f"p{i}", "demo", f"a{i}", "tiktok", "posted"))
        conn.execute("INSERT OR IGNORE INTO asset(id,app,kind,tags,status) VALUES(?,?,?,?,?)", (f"a{i}", "demo", "reel", "{}", "ok"))
    again = reels.views_lines(conn, "demo", 4)
    assert "own results: 10 posts" in again["basis"] and again["kill_at"] < again["baseline"] < again["success_at"]
