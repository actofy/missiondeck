"""Market → Queue (cc/market_make.py): one card, one new Images + voice reel with no book (a subject, pictures and narration of its own), from a
gap cell, a pattern or a decoded market reel; the day it may first post and the channels it posts on travel with the card to the booking, and the
card's sheet says where and when it posts."""
import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from test_api import home  # noqa: F401  (a fixture)
from test_editing import client, gap, headers, item, pattern  # noqa: F401  (client and gap are fixtures)
from test_reels import NOW, env  # noqa: F401  (env is a fixture: the fake drive with two books)

from cc import api, db, market_make, missions, reels, sources
from cc.templates import Draft

DAY = (NOW.date() + timedelta(days=1)).isoformat()


class Clock(datetime):
    """market_make's clock held at NOW, the same moment `env` gives reels: its "is that day in the past?" never reads the real date."""

    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


@pytest.fixture
def mm(conn, env, gap, monkeypatch):
    monkeypatch.setattr(market_make, "datetime", Clock)
    monkeypatch.setattr(market_make, "tomorrow", lambda: DAY)
    monkeypatch.setattr(sources, "has_key", lambda src: True)  # the review asks for each paid provider's key; this test has none
    return gap


def cards(conn):
    return conn.execute("SELECT * FROM mission ORDER BY created_at").fetchall()


def steps(conn, mid):
    return {s["type"]: s for s in json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])["steps"]}


# ---- the source ---------------------------------------------------------------------------------------------------------------

def test_a_gap_cell_is_made_from_its_strongest_pattern(conn, mm):
    pattern(conn, "mp_b")
    item(conn, 7, "c4", pattern="mp_b")  # one account against mp_a's three
    src = market_make.source(conn, "demo", "gap", "promise:text_hook")
    assert src["reference"] == "mp_a" and src["hook"] == "promise" and src["format"] == "text_hook" and src["label"] == "Promise in text hook"
    assert "4 accounts" in src["why"] and "we have posted none" in src["why"]
    conn.execute("UPDATE market_pattern SET status='new' WHERE id='mp_a'")
    conn.execute("UPDATE market_pattern SET status='approved' WHERE id='mp_b'")
    assert market_make.source(conn, "demo", "gap", "promise:text_hook")["reference"] == "mp_b"  # the owner's tick outranks the count
    conn.execute("UPDATE market_pattern SET status='rejected' WHERE id='mp_b'")
    assert market_make.source(conn, "demo", "gap", "promise:text_hook")["reference"] == "mp_a"


def test_a_pattern_and_a_decoded_market_reel_are_sources_too(conn, mm):
    assert market_make.source(conn, "demo", "pattern", "mp_a")["format"] == "text_hook"
    reel = market_make.source(conn, "demo", "reel", "mi_0000000001")
    assert reel["reference"] == "mi_0000000001" and reel["hook"] == "promise" and reel["pattern"] is None and "not reused" in reel["why"]


@pytest.mark.parametrize("kind,ref,words", [
    ("gap", "boring:text_hook", "not a hook type"), ("gap", "scene:glimpse", "no stored pattern"), ("pattern", "mp_zzzzzzzzzz", "no such pattern"),
    ("reel", "mi_9999999999", "not decoded yet"), ("film", "x", "make a reel from one of"),
])
def test_a_source_that_cannot_be_made_is_refused_in_plain_words(conn, mm, kind, ref, words):
    out = market_make.preview(conn, "demo", kind, ref)
    assert out["ok"] is False and words in out["reason"]


# ---- the preview ---------------------------------------------------------------------------------------------------------------

def test_the_preview_prices_the_card_and_stores_nothing(conn, mm):
    out = market_make.preview(conn, "demo", "gap", "promise:text_hook")
    assert out["ok"] and out["template"] == "Images + voice" and out["post_from"] == DAY and out["book"] is None
    assert out["topic"].startswith("One big idea of the kind our audience follows (Big Ideas & Science, ") and "T1" not in out["topic"]
    assert out["channels"] == reels.rcfg("demo")["default_channels"] and out["all_channels"] == list(reels.rcfg("demo")["channels"])
    assert out["pictures"] == {"provider": "openai", "model": "gpt-image-2.6-sunburst"}
    assert {b["provider"] for b in out["buys"]} >= {"openai", "cartesia"} and out["max_usd"] == round(sum(b["max_usd"] for b in out["buys"]), 2)
    assert out["first_slot"] and datetime.fromisoformat(out["first_slot"]).astimezone(ZoneInfo(reels.rcfg("demo")["timezone"])).date().isoformat() >= DAY
    assert cards(conn) == [] and mm.asked == []


def test_the_preview_refuses_a_past_day_a_bad_day_and_unknown_channels(conn, mm):
    assert "in the past" in market_make.preview(conn, "demo", "gap", "promise:text_hook", post_from="2020-01-01")["reason"]
    assert "YYYY-MM-DD" in market_make.preview(conn, "demo", "gap", "promise:text_hook", post_from="tomorrow")["reason"]
    assert "unknown channels: myspace" == market_make.preview(conn, "demo", "gap", "promise:text_hook", channels=["myspace"])["reason"]


# ---- the card ----------------------------------------------------------------------------------------------------------------

def test_the_card_waits_with_its_channels_its_first_day_and_new_pictures_for_every_scene(conn, mm):
    later = (NOW.date() + timedelta(days=3)).isoformat()
    out = market_make.make(conn, "demo", "gap", "promise:text_hook", channels=["tiktok", "youtube"], post_from=later)
    assert out["ok"] and out["channels"] == ["tiktok", "youtube"] and out["post_from"] == later and mm.asked == ["critic"]
    m = conn.execute("SELECT * FROM mission WHERE id=?", (out["id"],)).fetchone()
    assert m["status"] == "waiting" and m["lane"] == "reels" and m["title"] == out["title"] == "A new promise reel in the text hook format, with a subject, pictures and narration of its own"
    card = json.loads(m["card"])
    brief = card["steps"][0]["input"]["brief"]
    assert brief["book"] is None and brief["chapter"] is None and brief["topic"].startswith("One big idea") and "blanks filled" in brief["angle"]
    assert "its own first scene as the first frame and the cover" in card["checks"] and "book poster as the first frame" not in card["checks"]
    assert card["intake"]["area"] == "Market" and card["intake"]["reference"] == "mp_a" and card["intake"]["facts"]["way"] == "gap"
    s = steps(conn, out["id"])
    assert s["reels.book"]["input"]["post_from"] == later and s["reels.book"]["input"]["channels"] == ["tiktok", "youtube"]
    draw = s["unit.draw_picture"]["input"]["step"]
    assert draw["model"] == {"provider": "openai", "model": "gpt-image-2.6-sunburst", "source": "openai"} and s["unit.draw_picture"]["input"]["brief"]["post_from"] == later
    assert reels.post_from(s["reels.book"]["input"]) == date.fromisoformat(later)
    assert out["first_slot"] >= later


def test_a_card_is_made_from_a_pattern_and_from_a_market_reel(conn, mm):
    a = market_make.make(conn, "demo", "pattern", "mp_a")
    assert a["ok"] and a["post_from"] == DAY
    conn.execute("UPDATE mission SET status='declined'")
    b = market_make.make(conn, "demo", "reel", "mi_0000000002")
    assert b["ok"] and json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (b["id"],)).fetchone()[0])["intake"]["reference"] == "mi_0000000002"


def test_no_card_without_the_apps_link_for_a_reel_with_no_book(conn, mm, env):
    env.cfg["links"]["youtube"].pop("app")
    out = market_make.make(conn, "demo", "gap", "promise:text_hook")
    assert out["ok"] is False and "links.youtube.app" in out["reason"] and cards(conn) == []


def test_the_brief_of_a_reel_with_no_book_reads_back_and_keeps_its_template(conn, mm):
    from cc import pipelines
    out = market_make.make(conn, "demo", "gap", "promise:text_hook")
    card = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (out["id"],)).fetchone()[0])
    b, _ = pipelines.brief_of(card)
    assert b.book is None and b.topic.startswith("One big idea") and b.post_from == DAY
    with pytest.raises(ValueError, match="no book"):
        pipelines._daily(b, "t", "w")
    again = pipelines._units_draft("reels.still")(b, "t", "w")
    assert again.books == [] and again.params["no_book"] is True and again.params["topic"] == b.topic


def test_a_full_lane_makes_no_card(conn, mm):
    from test_api import CARD
    for i in range(3):
        missions.create(conn, app="demo", lane="reels", title=f"Waiting {i}", card=CARD)
    out = market_make.make(conn, "demo", "gap", "promise:text_hook")
    assert out["ok"] is False and "No free slot" in out["reason"] and mm.asked == []


# ---- booking from the chosen day --------------------------------------------------------------------------------------------

def test_the_slot_is_never_on_a_day_before_the_first_day(env):
    cfg, hard = reels.rcfg("demo"), {"posts_per_platform_per_day": 3, "min_hours_between_posts": 3, "same_book_gap_days": 4}
    first = reels.pick_slot([], cfg, ["instagram", "tiktok"], "014-x", hard, NOW)
    assert first.date() == NOW.date()  # 09:00 ET is an hour off, so 13:00 the same day
    later = reels.pick_slot([], cfg, ["instagram", "tiktok"], "014-x", hard, NOW, not_before=NOW.date() + timedelta(days=2))
    assert later.date() == NOW.date() + timedelta(days=2) and later.strftime("%H:%M") == "09:00"


def test_post_from_reads_the_step_or_its_brief_and_ignores_rubbish():
    assert reels.post_from({"post_from": "2026-12-08"}) == date(2026, 12, 8)
    assert reels.post_from({"brief": {"post_from": "2026-12-09"}}) == date(2026, 12, 9)
    assert reels.post_from({"post_from": "soon"}) is None and reels.post_from({}) is None


def test_the_first_slot_books_nothing_and_is_none_when_the_horizon_is_full(conn, env, monkeypatch):
    when = reels.first_slot(conn, "demo", ["tiktok"], "014-x", NOW.date() + timedelta(days=1))
    assert when and when.date() == NOW.date() + timedelta(days=1) and conn.execute("SELECT COUNT(*) FROM post").fetchone()[0] == 0
    assert reels.first_slot(conn, "demo", ["tiktok"], "014-x", NOW.date() + timedelta(days=40)) is None


def test_instagram_goes_through_meta_unless_the_routes_send_it_through_postiz():
    a = {"id": "a1", "tags": json.dumps({"spec": {"book": "014-x", "format": "text_hook", "posts": [{"channel": "instagram", "caption": "c", "title": None}]}})}
    when = datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc)
    meta = reels._entry({}, a, when, "rel", ["instagram"], "m_1")
    postiz = reels._entry({"routes": {"instagram": "postiz"}}, a, when, "rel", ["instagram"], "m_1")
    assert meta["channels"]["instagram"]["route"] == "meta" and "route" not in postiz["channels"]["instagram"]


def test_a_card_is_judged_on_the_next_channel_when_another_card_holds_the_first(conn, env):
    cfg = reels.rcfg("demo")
    d = Draft(template="reels.still", title="t", why="w", channels=["tiktok", "youtube"], theme="mind")
    assert reels.judging(conn, "demo", cfg, ["tiktok", "youtube"], (10, 45), d, 1)["judged"] == "tiktok"
    conn.execute("INSERT INTO mission_lock(lock_key, mission_id, until) VALUES('reels:tiktok','m_other',?)", (db.iso(db.utcnow() + timedelta(days=7)),))
    assert reels.judging(conn, "demo", cfg, ["tiktok", "youtube"], (10, 45), d, 1)["judged"] == "youtube"


# ---- the sheet and the route ------------------------------------------------------------------------------------------------

def test_the_cards_sheet_says_where_and_when_it_posts(conn, mm):
    out = market_make.make(conn, "demo", "gap", "promise:text_hook", channels=["tiktok", "youtube"])
    sheet = next(c for c in api.queue(conn, "demo")["waiting"] if c["id"] == out["id"])["sheet"]
    assert sheet["posting"]["channels"] == ["tiktok", "youtube"] and sheet["posting"]["post_from"] == DAY and sheet["posting"]["when"] == out["first_slot"]


def test_the_route_previews_then_makes(client, conn, mm):
    h = headers(client)
    body = {"app": "demo", "kind": "gap", "ref": "promise:text_hook", "preview": True}
    p = client.post("/api/market/make", json=body, headers=h).json()
    assert p["ok"] and p["source"]["reference"] == "mp_a" and cards(conn) == []
    made = client.post("/api/market/make", json={**body, "preview": False, "channels": ["tiktok"]}, headers=h).json()
    assert made["ok"] and made["channels"] == ["tiktok"] and made["critic"] is not None and len(cards(conn)) == 1
    assert client.post("/api/market/make", json={**body, "ref": "promise text"}, headers=h).status_code == 422
    assert client.post("/api/market/make", json={**body, "post_from": "8 Dec"}, headers=h).status_code == 422
