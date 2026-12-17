"""Phase 3, growth that compounds: weekly and season cards, ratings, parking, the lifecycle template, the reels pool (REVIEW R73-R94)."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from cc import brain, checks, config, db, editing, growth, missions, reels, registry, state, stores, templates
from cc.missions import Card, Step

registry.load()
MON = datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc)  # a Monday
EN = {"state": "editable", "version": "1.7.0", "locale": "en-US", "name": "Demo", "subtitle": "Learn", "keywords": "habits,money", "promotional_text": "Hi", "description": "d", "whats_new": "n"}


@pytest.fixture
def world(conn, monkeypatch):
    stores.put(conn, "demo", "ios", "listing", "editable:en-US", EN, "api")
    stores.put(conn, "demo", "ios", "listing", "live:en-US", {**EN, "state": "live", "version": "1.6.9"}, "api")
    for i in range(1, 29):
        d = (MON.date() - timedelta(days=i)).isoformat()
        for m, v in (("store_impressions", 70), ("page_views", 100), ("downloads", 10)):
            db.upsert_metric(conn, "demo", d, "asc", m, v, "")
    monkeypatch.setattr(db, "utcnow", lambda: MON)
    monkeypatch.setattr(checks, "claims_ok", lambda texts, allowed, scanner, workdir: [])
    monkeypatch.setattr(state, "scoreboard", lambda conn, app: {"health": [], "gates": [], "numbers": []})
    monkeypatch.setattr(state, "metric_ids", lambda conn, app: set())
    monkeypatch.setattr(config, "store_apps", lambda: ["demo"])
    return conn


def waiting(conn, like="weekly:%"):
    return conn.execute("SELECT * FROM mission WHERE theme LIKE ? AND status='waiting'", (like,)).fetchall()


# ---- R74: one App Store card every Monday, pre-registered over four weeks ----------------------------------------------------

def test_a_monday_makes_one_app_store_card_with_its_lines_written_down_and_waits_for_the_owner(world):
    mid = growth.appstore_weekly(world, "demo", MON)
    m = world.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()
    card = json.loads(m["card"])
    assert m["status"] == "waiting" and m["lane"] == "store" and m["theme"] == "weekly:appstore:2026-W50" and card["template"] == "ios.metadata"
    assert "Pre-registered before anything runs" in card["why"] and "impressions" in card["why"] and card["target_metric"] == "stores.impressions_per_day"
    assert [s["input"].get("after_hours") for s in card["steps"][3:]] == [168, 672, 673]  # a 28-day window
    assert world.execute("SELECT COUNT(*) FROM job WHERE mission_id=?", (mid,)).fetchone()[0] == 0  # nothing runs before his yes
    assert growth.appstore_weekly(world, "demo", MON) is None  # once a week


def test_a_kind_that_cannot_be_built_gives_way_to_the_next_with_a_plain_note(world):
    world.execute("DELETE FROM metric_daily")  # no impressions to set a baseline from
    mid = growth.appstore_weekly(world, "demo", MON)
    assert json.loads(world.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()[0])["template"] == "ios.cpp_keywords"
    assert "Read the stores first" in db.get_setting(world, "growth.note.appstore.ios.metadata")


def test_cards_do_not_pile_up_when_the_lane_is_full(world):
    growth.appstore_weekly(world, "demo", MON)
    growth.appstore_weekly(world, "demo", MON + timedelta(days=7))
    assert growth.appstore_weekly(world, "demo", MON + timedelta(days=14)) is None
    assert len(waiting(world)) == 2


# ---- R73, R87: the standing reels card and the pool -----------------------------------------------------------------------

def test_the_reels_pool_lists_17_books_and_four_books_allow_one_reel_a_day(world):
    cfg = reels.rcfg("demo")
    assert len(cfg["books"]) == 4 and len(cfg["waiting_books"]) == 13 and len(cfg["books"]) + len(cfg["waiting_books"]) >= 17
    assert growth.daily_cap("demo", world) == 1


def test_twelve_ready_books_allow_the_hard_limit_of_three_a_day(world, monkeypatch):
    real = reels.rcfg("demo")
    monkeypatch.setattr(reels, "rcfg", lambda app: {**real, "books": [{"slug": f"b{i}"} for i in range(17)]})
    assert growth.daily_cap("demo", world) == 3  # 17 books // 4-day gap = 4, capped at 3


def test_a_monday_makes_one_standing_reels_card_for_seven_days_one_a_day(world):
    mid = growth.reels_weekly(world, "demo", MON)
    m = world.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()
    card = json.loads(m["card"])
    assert m["status"] == "waiting" and card["template"] == "reels.daily" and card["days"] == 7
    assert [s["input"]["per_day"] for s in card["steps"] if s["type"] == "reels.write"] == [1] and all(p["count"] == 1 for p in card["publishes"])
    assert growth.reels_weekly(world, "demo", MON) is None


# ---- R80: seasons from the tick ---------------------------------------------------------------------------------------------

def test_a_season_card_and_an_event_card_appear_14_days_before_and_skip_the_question_cap(world):
    for i in range(3):  # the decision slots (3) are full
        missions.propose(world, app="demo", card=Card(result=f"q{i}", lane="decision", why="w", steps=[], question="?"))
    made = growth.season_cards(world, "demo", MON)  # New Year starts 12-15: 8 days away
    cards = world.execute("SELECT title, theme, status, template FROM mission WHERE theme LIKE 'season:%' OR theme LIKE 'event:%' ORDER BY theme").fetchall()
    assert len(made) == 2 and {c["status"] for c in cards} == {"waiting"} and {c["template"] for c in cards} == {"store.event", None}
    assert growth.season_cards(world, "demo", MON) == []  # not twice
    ev = [c for c in cards if c["theme"].startswith("event:")][0]
    q = json.loads(world.execute("SELECT card FROM mission WHERE theme=?", (ev["theme"],)).fetchone()[0])
    assert "you make and submit the event in App Store Connect yourself" in q["question"] and not q["steps"]


def test_no_season_card_before_the_14_days(world):
    assert growth.season_cards(world, "demo", MON - timedelta(days=10)) == []  # 12-15 is 18 days from 11-27


def test_the_event_template_builds_from_params(world):
    card = templates.build_card(world, "demo", templates.Draft(template="store.event", title="t", why="w", params={"name": "Summer", "start": "2027-06-01", "end": "2027-06-30"}))
    assert card.lane == "decision" and "Summer" in card.question
    with pytest.raises(ValueError, match="name, start and end"):
        templates.build_card(world, "demo", templates.Draft(template="store.event", title="t", why="w"))


# ---- R91: rating history and the rating ask --------------------------------------------------------------------------------

def test_the_daily_rating_count_goes_to_metric_daily_and_a_second_read_the_same_day_rewrites_it(world):
    stores.put(world, "demo", "ios", "lookup", "US", {"country": "US", "rating": 4.0, "rating_count": 1}, "itunes")
    stores.put(world, "demo", "ios", "lookup", "CA", {"country": "CA", "rating": 5.0, "rating_count": 4}, "itunes")
    assert growth.record_ratings(world, "demo", "2026-12-07") == 2
    stores.put(world, "demo", "ios", "lookup", "US", {"country": "US", "rating": 4.0, "rating_count": 2}, "itunes")
    growth.record_ratings(world, "demo", "2026-12-07")
    rows = dict(world.execute("SELECT dim, value FROM metric_daily WHERE metric='rating_count' AND day='2026-12-07'").fetchall())
    assert rows == {"ios:US": 2.0, "ios:CA": 4.0}
    growth.record_ratings(world, "demo", "2026-12-08")
    assert world.execute("SELECT COUNT(*) FROM metric_daily WHERE metric='rating_count' AND dim='ios:US'").fetchone()[0] == 2  # one row a day: a history


def test_the_rating_ask_is_one_question_asked_once(world):
    mid = growth.rating_ask(world, "demo")
    c = json.loads(world.execute("SELECT card, status FROM mission WHERE id=?", (mid,)).fetchone()["card"])
    assert "chapter 1" in c["question"] and c["on_yes"]["subject"] == "product:rating_ask"
    assert growth.rating_ask(world, "demo") is None


# ---- R92: the lifecycle template -----------------------------------------------------------------------------------------------

def test_the_lifecycle_card_carries_the_day_two_cohort_read_and_a_day_two_measurement(world):
    for i in range(1, 29):
        d = (MON.date() - timedelta(days=i)).isoformat()
        db.upsert_metric(world, "demo", d, "posthog", "day2_cohort", 10, "")
        db.upsert_metric(world, "demo", d, "posthog", "day2_returned", 1, "")
    assert growth.day2_read(world, "demo")["rate"] == pytest.approx(0.1)
    card = templates.build_card(world, "demo", templates.Draft(template="lifecycle.day2", title="Bring new people back by day 2", why="Day-2 return is low."))
    assert card.template == "lifecycle.day2" and "10.0%" in card.why and "280 installs" in card.why
    assert (card.target_metric, card.baseline, card.success_at) == ("day2_return", 0.1, 0.125) and card.steps[0].type == "product.handoff"


# ---- R94: market and judge stay parked -----------------------------------------------------------------------------------------

def test_market_and_judge_stay_parked_until_reels_post_daily_and_an_install_ties_to_a_post(world):
    assert "0 of the last 7 days" in growth.market_parked(world, "demo")
    for i in range(7):
        world.execute("INSERT INTO post(id,app,channel,status,posted_at) VALUES(?,?,?,?,?)", (f"p{i}", "demo", "instagram", "posted", (MON - timedelta(days=i)).isoformat()))
    assert "no install is tied" in growth.market_parked(world, "demo")
    db.upsert_metric(world, "demo", "2026-12-01", "history", "installs", 2, "post:s1:instagram")
    assert growth.market_parked(world, "demo") is None


# ---- R82: the store-page review card has a measurement the review accepts ----------------------------------------------------

def test_the_store_page_review_card_is_no_longer_rejected_for_a_missing_measurement(world):
    from cc import constitution
    card = templates.build_card(world, "demo", templates.Draft(template="store_pages.review", title="t", why="w"))
    assert card.target_metric == "pages.conversion" and card.decide_on and card.success_at and card.kill_at is not None
    assert not [r for r in constitution.review(world, "demo", card, {"health": [], "gates": []}, set()) if "measurement" in r]


# ---- R75, R89: held cards and the rulebook -----------------------------------------------------------------------------------

def test_a_held_card_is_shown_and_sent_on_only_to_wait_for_his_yes(world):
    c = Card(result="weak", lane="reels", why="w", steps=[Step(type="reels.book")])
    mid = missions.propose(world, app="demo", card=c, critic={"by": "model", "score": 5.0, "reasons": ["thin"]}, status="rejected")
    assert [h["id"] for h in brain.held(world, "demo")] == [mid]
    brain.release_held(world, mid)
    assert world.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "waiting"
    assert world.execute("SELECT COUNT(*) FROM job WHERE mission_id=?", (mid,)).fetchone()[0] == 0


def test_the_reels_rulebook_does_not_list_the_planners_rules(world):
    growth._add_rule(world, "demo", "rule_x", "A lesson for the planner.", {})
    world.execute("INSERT INTO rule(id,app,n,text,applies_to,check_kind,active,source,created_at,updated_at) VALUES('r2','demo',9,'Keep hooks short.','reels','words',1,'{}','t','t')")
    assert [r["text"] for r in editing.rules(world, "demo")] == ["Keep hooks short."]
    assert growth.planner_rules(world, "demo") == ["A lesson for the planner."]


def test_the_tick_work_runs_each_piece_alone_and_proposes_only_for_the_owner(world):
    out = growth.tick(world, MON)
    assert out["cards"] and all(world.execute("SELECT status FROM mission WHERE id=?", (c,)).fetchone()[0] == "waiting" for c in out["cards"])
    assert world.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 0 and world.execute("SELECT COUNT(*) FROM spend").fetchone()[0] == 0


def test_a_parked_market_job_is_logged_and_does_not_run(world, monkeypatch):
    from cc import cli, market, schedule
    ran = []
    monkeypatch.setattr(market, "configured", lambda app: True)
    monkeypatch.setattr(market, "run", lambda app: ran.append(app))
    monkeypatch.setattr(schedule, "due", lambda conn, id_, now: id_ == "market.run")
    monkeypatch.setattr(schedule, "mark", lambda *a, **k: None)
    cli._scheduled_runs(world, MON)
    assert ran == []
