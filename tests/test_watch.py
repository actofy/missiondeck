"""The growth alarms (cc.watch), the critic's held cards, the restart-posting card, and the three ASO rules that look at impressions and money terms."""
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from cc import api, aso_brain, brain, config, db, missions, mix, restart, stores, watch
from cc.brain import Score, Verdicts
from cc.missions import Card, Publish, Step

TODAY = None


def days(conn, values, source="asc", metric="store_impressions", dim="", end=None):
    end = end or db.utcnow().date()
    for i, v in enumerate(reversed(values)):
        conn.execute("INSERT OR REPLACE INTO metric_daily(app,day,source,metric,dim,value,fetched_at) VALUES('demo',?,?,?,?,?,?)",
                     ((end - timedelta(days=i)).isoformat(), source, metric, dim, v, db.iso()))


def keys(conn):
    return {a["key"]: a for a in watch.checks(conn)}


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(watch, "_roots", lambda app: [])


def test_impressions_alarm_when_the_week_is_under_60_percent_of_the_28_days_before(conn):
    days(conn, [200] * 28 + [100] * 7)
    a = keys(conn)["impressions_down"]
    assert a["severity"] == "critical" and "100 over the 7 days" in a["text"] and "200 over the 28 days" in a["text"] and a["action"]["href"] == "/search"
    days(conn, [200] * 28 + [150] * 7)
    assert "impressions_down" not in keys(conn)


def test_impressions_need_enough_days_before_they_count(conn):
    days(conn, [200] * 5 + [10] * 7)
    assert "impressions_down" not in keys(conn)


def test_search_downloads_at_zero_for_7_days(conn, monkeypatch):
    end = db.utcnow().date()
    base = {(end - timedelta(days=i)).isoformat(): 1.0 for i in range(7, 30)}
    monkeypatch.setattr(watch, "search_downloads", lambda roots: {**base, **{(end - timedelta(days=i)).isoformat(): 0.0 for i in range(7)}})
    a = keys(conn)["search_downloads_zero"]
    assert a["severity"] == "critical" and "gave 23" in a["text"]
    monkeypatch.setattr(watch, "search_downloads", lambda roots: {**base, end.isoformat(): 1.0})
    assert "search_downloads_zero" not in keys(conn)
    monkeypatch.setattr(watch, "search_downloads", lambda roots: {(end - timedelta(days=20)).isoformat(): 0.0})
    assert "search_downloads_zero" not in keys(conn)  # old files are a source problem, not a zero


def post(conn, channel, hours_ago, status="posted"):
    at = db.iso(db.utcnow() - timedelta(hours=hours_ago))
    conn.execute("INSERT INTO post(id,app,channel,scheduled_at,posted_at,status) VALUES(?,?,?,?,?,?)", (f"p{channel}{hours_ago}", "demo", channel, at, at, status))


def test_no_post_for_48_hours_on_all_or_some_platforms(conn, monkeypatch):
    monkeypatch.setattr(watch, "_channels", lambda app: ["instagram", "tiktok"])
    a = keys(conn)["no_post"]
    assert a["severity"] == "critical" and "any platform" in a["title"] and a["action"]["op"] == "restart_posting"
    post(conn, "instagram", 5)
    a = keys(conn)["no_post"]
    assert a["severity"] == "warn" and "TikTok" in a["title"] and "Instagram" not in a["title"]
    post(conn, "tiktok", 47)
    assert "no_post" not in keys(conn)


def publishing_card(status="waiting"):
    c = Card(result="r", lane="reels", why="w", steps=[Step(type="reels.book", publishes=True)], publishes=[Publish(channel="instagram", count=1)])
    return missions.create(conn_, app="demo", lane="reels", title="posts", card=c.model_dump(), status=status)


def test_the_system_is_idle_only_when_the_planner_is_off_and_nothing_can_post(conn, monkeypatch):
    global conn_
    conn_ = conn
    monkeypatch.setattr(watch, "planner_on", lambda c: False)
    assert watch.posting(conn)["can_post"] is False and "system_idle" in keys(conn)
    publishing_card("waiting")
    assert watch.posting(conn)["can_post"] is True and "system_idle" not in keys(conn)
    conn.execute("UPDATE mission SET status='done'")
    assert watch.posting(conn)["can_post"] is False
    monkeypatch.setattr(watch, "planner_on", lambda c: True)
    assert watch.posting(conn)["can_post"] is True


def test_a_booked_post_means_something_can_post(conn, monkeypatch):
    monkeypatch.setattr(watch, "planner_on", lambda c: False)
    conn.execute("INSERT INTO post(id,app,channel,scheduled_at,status) VALUES('b','demo','instagram',?, 'scheduled')", (db.iso(db.utcnow() + timedelta(hours=5)),))
    assert watch.posting(conn)["can_post"] is True


def held_card(conn, title, by="model", score=5.0, days_ago=1):
    mid = publishing_card_for(conn, title)
    conn.execute("UPDATE mission SET status='rejected', critic=?, updated_at=? WHERE id=?",
                 (json.dumps({"by": by, "score": score if by == "model" else None, "reasons": ["Evidence is thin", "second"]}), db.iso(db.utcnow() - timedelta(days=days_ago)), mid))
    return mid


def publishing_card_for(conn, title):
    c = Card(result=title, lane="reels", why="w", steps=[Step(type="reels.book", publishes=True)], publishes=[Publish(channel="instagram", count=1)])
    return missions.create(conn, app="demo", lane="reels", title=title, card=c.model_dump(), status="waiting")


def test_held_lists_only_critic_scored_cards_of_this_week(conn):
    a = held_card(conn, "weak")
    held_card(conn, "by code", by="code")
    held_card(conn, "old", days_ago=9)
    out = brain.held(conn, "demo")
    assert [h["id"] for h in out] == [a] and out[0]["score"] == 5.0 and out[0]["pass_mark"] == 8.0 and out[0]["reasons"][0] == "Evidence is thin"
    assert keys(conn)["critic_held"]["title"] == "The critic held 1 card this week"


def test_send_it_to_me_anyway_moves_a_held_card_to_waiting_with_a_ledger_line_and_keeps_the_score(conn):
    mid = held_card(conn, "weak")
    out = brain.release_held(conn, mid)
    assert out["status"] == "waiting"
    row = conn.execute("SELECT status, critic FROM mission WHERE id=?", (mid,)).fetchone()
    assert row["status"] == "waiting" and json.loads(row["critic"])["score"] == 5.0 and json.loads(row["critic"])["released_by_owner"] is True
    assert any("although the critic held it" in r["text"] for r in conn.execute("SELECT text FROM run_event WHERE mission_id=?", (mid,)))
    assert brain.held(conn, "demo") == []
    with pytest.raises(ValueError, match="Only a card the critic held"):
        brain.release_held(conn, mid)
    with pytest.raises(ValueError, match="Only a card the critic held"):
        brain.release_held(conn, held_card(conn, "by code", by="code"))
    with pytest.raises(KeyError):
        brain.release_held(conn, "m_nope")


def test_today_carries_the_alarms_the_held_cards_and_the_posting_state(conn, monkeypatch):
    held_card(conn, "weak")
    monkeypatch.setattr(api.web if hasattr(api, "web") else watch, "funnel_bars", lambda *a: {"steps": [], "drop_summary": "", "fix": ""}, raising=False)
    v = api.watch_view(conn, "demo")
    assert {"alarms", "held", "posting", "restart"} <= set(v) and v["held"][0]["title"] == "weak" and v["restart"]["label"].startswith("Restart posting")
    assert "posting" in api.status(conn)


class Critic:
    def __init__(self):
        self.calls = []

    def __call__(self, role, name, content, schema, conn, **kw):
        self.calls.append(kw.get("dry_run"))
        return SimpleNamespace(cost_usd=0.38, parsed=Verdicts(scores=[Score(index=0, score=5, reasons=["thin"])]), trace_id=None)


def test_restart_posting_quotes_first_and_makes_the_card_only_with_the_price(conn, monkeypatch):
    fake = Critic()
    monkeypatch.setattr(brain, "_ask", fake)
    monkeypatch.setattr(brain, "snapshot", lambda c, a: {})
    monkeypatch.setattr(restart.constitution, "review", lambda *a, **k: [])
    monkeypatch.setattr(mix.constitution, "review", lambda *a, **k: [])
    q = restart.make(conn, "demo")
    assert q["quoted"] is True and q["max_usd"] == 0.38 and q["days"] == 7 and set(q["channels"]) == {"instagram", "tiktok", "youtube", "facebook"}
    assert conn.execute("SELECT COUNT(*) FROM mission").fetchone()[0] == 0 and fake.calls == [True]
    q = restart.make(conn, "demo", accept_usd=0.1)
    assert q["quoted"] is True and conn.execute("SELECT COUNT(*) FROM mission").fetchone()[0] == 0
    out = restart.make(conn, "demo", accept_usd=0.38)
    assert out["quoted"] is False and out["status"] == "waiting"
    row = conn.execute("SELECT status, template, card FROM mission WHERE id=?", (out["id"],)).fetchone()
    assert row["status"] == "waiting" and row["template"] == "reels.daily" and json.loads(row["card"])["days"] == 7


# ---- the ASO rules ---------------------------------------------------------------------------------------------------------

def by_rule(conn):
    return {s["rule"]: s for s in aso_brain.suggestions(conn, "demo")["suggestions"]}


def test_a_falling_impressions_trend_makes_a_suggestion(conn):
    days(conn, [200] * 28 + [140] * 7)
    s = by_rule(conn)["impressions_falling"]
    assert s["impact"] == "high" and "30%" in s["title"] and s["evidence"][0]["value"] == "140"
    days(conn, [200] * 35)
    assert "impressions_falling" not in by_rule(conn)


def test_a_page_whose_impressions_went_to_zero_gets_a_restore_suggestion_with_what_it_links_to_now(conn):
    stores.put(conn, "demo", "ios", "page", "p1", {"id": "p1", "name": "Visual Learning", "visible": True, "keywords": {"en-US": ["synopsis", "nonfiction"]}}, "api")
    days(conn, [200] * 40)
    days(conn, [300, 100, 50, 0, 0] + [0] * 14, dim="page:Visual Learning", end=db.utcnow().date())
    s = by_rule(conn)["page_impressions_zero"]
    assert s["title"] == "Restore the Visual Learning page's keywords" and s["template"] == "ios.cpp_keywords"
    assert s["evidence"][-1]["value"] == "synopsis, nonfiction" and s["params"]["pages"] == ["Visual Learning"]
    days(conn, [5], dim="page:Visual Learning")
    assert "page_impressions_zero" not in by_rule(conn)


def rank(conn, kw, pos):
    stores.put(conn, "demo", "ios", "rank", f"us:{kw}", {"keyword": kw, "country": "us", "position": pos, "previous": None, "at": db.iso()}, "public")


def test_a_lost_money_term_is_flagged_and_one_not_yet_read_is_not(conn):
    rank(conn, "visual learning", None)
    rank(conn, "video book summaries", 3)
    s = by_rule(conn)["lost_terms"]
    assert "1 money term" in s["title"] and "visual learning (#11, unranked)" in s["evidence"][0]["value"] and "video book summaries" not in s["evidence"][0]["value"]
    rank(conn, "visual learning", 40)
    assert "lost_terms" not in by_rule(conn)


def test_money_terms_come_first_among_the_tracked_terms(conn):
    terms = stores.rank_terms(conn, "demo")
    assert terms[:6] == ["video book summaries", "visual book summaries", "visual summaries", "visual learning", "book video summaries", "animated book summaries"]
    assert terms[6:11] == ["book summary", "book summaries", "atomic habits", "blinkist alternative", "learn from books"]
    stores.put(conn, "demo", "ios", "listing", "live:en-US", {"state": "live", "locale": "en-US", "keywords": ",".join(f"w{i}" for i in range(80))}, "api")
    terms = stores.rank_terms(conn, "demo")
    assert len(terms) == 40 and "learn from books" in terms and terms[0] == "video book summaries"


def test_a_failing_review_is_said_in_plain_words_instead_of_making_a_card(conn, monkeypatch):
    monkeypatch.setattr(brain, "_ask", Critic())
    monkeypatch.setattr(brain, "snapshot", lambda c, a: {})
    monkeypatch.setattr(restart.constitution, "review", lambda *a, **k: ["numbers too old"])
    with pytest.raises(ValueError, match="review turns it down: numbers too old"):
        restart.make(conn, "demo", accept_usd=5)
    assert conn.execute("SELECT COUNT(*) FROM mission").fetchone()[0] == 0
