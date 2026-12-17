import json
from datetime import timedelta

import pytest
from test_reels import add_reel  # noqa: F401
from test_reels import m1  # noqa: F401  (fixture)

from cc import ads, db, missions, state, templates
from cc.templates import Draft


def winners(conn, n=2):
    """n reels well above the floor and the account's 90th percentile, in themes with a store page."""
    for i in range(10):
        add_reel(conn, i, watch=0.3, views=200)
    for i in range(10, 10 + n):
        add_reel(conn, i, watch=0.9, views=200)
        conn.execute("UPDATE asset SET theme=? WHERE id=?", ("mind" if i == 10 else "habits", f"a{i}"))
    conn.execute("UPDATE asset SET title='A hook' WHERE kind='reel'")
    db.set_fact(conn, "demo", "cpp:MIND", "state", "READY_FOR_SALE", db.iso(), "t")
    db.set_fact(conn, "demo", "cpp:MIND", "name", "CPP-MIND", db.iso(), "t")
    db.set_fact(conn, "demo", "cpp:V08-MIND", "state", "IN_REVIEW", db.iso(), "t")


def test_stage_winners_creates_one_paused_draft_per_winning_reel_once(conn, m1):
    winners(conn)
    assert ads.stage_winners(conn, "demo") == ["ad_a10", "ad_a11"]
    row = conn.execute("SELECT * FROM asset WHERE id='ad_a10'").fetchone()
    t = json.loads(row["tags"])
    assert (row["kind"], row["status"], row["theme"]) == ("ad_draft", "staged", "mind")
    assert t["source_reel"] == "a10" and t["tracking_name"] == "a10" and t["utm_content"] == "a10" and t["ct"] == "meta-a10"
    assert t["store_page"] == {"key": "MIND", "name": "CPP-MIND", "state": "READY_FOR_SALE"}  # the older page, not the one still in review
    assert json.loads(conn.execute("SELECT tags FROM asset WHERE id='ad_a11'").fetchone()["tags"])["store_page"] is None  # no page facts for HABITS here
    assert ads.stage_winners(conn, "demo") == []  # already staged


def test_nothing_is_staged_without_winners(conn, m1):
    assert ads.stage_winners(conn, "demo") == []


def test_the_decision_card_lists_the_drafts_and_a_yes_only_records_the_intent(conn, m1):
    winners(conn)
    card = templates.build_card(conn, "demo", Draft(template="ads.stage", title="Launch the winning reels as ads?", why="Two reels beat the floor.", cites=[]))
    assert card.lane == "decision" and card.steps == [] and card.theme == "paid_ads"
    assert "ad_a10" in card.question and "utm_content a10" in card.question and "ct meta-a10" in card.question and "Ads Manager" in card.question and "50 trial starts" in card.question
    assert "closed" in card.question and "Nothing is published or switched on" in card.question
    assert card.on_yes == {"subject": "ads:launch", "predicate": "wanted", "value": ["ad_a10", "ad_a11"]}
    mid = missions.propose(conn, app="demo", card=card)
    assert missions.decide(conn, mid, "yes", missions.card_sig(card.model_dump())) == "approved"
    assert db.fact_at(conn, "demo", "ads:launch", "wanted") == ["ad_a10", "ad_a11"]
    assert conn.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 0


def test_no_card_without_staged_drafts(conn, m1):
    with pytest.raises(ValueError, match="no ad drafts are staged"):
        templates.build_card(conn, "demo", Draft(template="ads.stage", title="t", why="w"))


def test_summary_gives_drafts_the_gate_and_seven_day_numbers_per_ad_group(conn, m1, monkeypatch):
    winners(conn, 1)
    ads.stage_winners(conn, "demo")
    today = state._today()
    for days_ago, v in ((0, 10.0), (3, 5.0), (9, 100.0)):  # the ninth day back is outside the week
        db.upsert_metric(conn, "demo", (today - timedelta(days=days_ago)).isoformat(), "appleads", "spend", v, "adgroup:2153057640")
    db.upsert_metric(conn, "demo", today.isoformat(), "appleads", "installs", 2, "adgroup:2153057640")
    db.upsert_metric(conn, "demo", today.isoformat(), "appleads", "spend", 99, "")  # the total row is not an ad group
    out = ads.summary(conn, "demo")
    assert [d["id"] for d in out["staged"]] == ["ad_a10"] and out["gate"]["key"] == "paid_ads" and out["gate"]["open"] is False
    assert out["ad_groups"] == [{"ad_group_id": "2153057640", "name": "INTL Habits - Exact", "spend": 15.0, "installs": 2.0}]
