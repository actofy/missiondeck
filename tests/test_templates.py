import json

import pytest

from cc import api, constitution, db, reels, templates, web  # noqa: F401  (reels registers reels.daily; web registers the lanes)
from cc.missions import Buy
from cc.templates import Draft, build_card, catalog


def daily(**kw) -> Draft:
    return Draft(**{**dict(template="reels.daily", title="Reels", why="w", channels=["instagram", "tiktok"], per_day=3, days=2, theme="mind"), **kw})


def test_catalog_describes_every_template_for_the_model():
    by_id = {t["id"]: t for t in catalog()}
    assert {"decision", "reels.daily"} <= set(by_id)
    assert {"per_day", "channels", "formats", "buys"} <= set(by_id["reels.daily"]["draft_fields"])
    assert by_id["reels.daily"]["a_yes_covers"] and by_id["decision"]["what"]


def test_decision_card_has_a_question_and_no_steps(conn):
    c = build_card(conn, "demo", Draft(template="decision", title="Lower the bar?", why="w", question="Lower it?", theme="paid_ads"))
    assert c.steps == [] and c.question == "Lower it?" and c.lane == "decision" and constitution.is_decision(c)
    with pytest.raises(ValueError, match="needs a question"):
        build_card(conn, "demo", Draft(template="decision", title="t", why="w"))


def test_unknown_template_is_a_plain_reason(conn):
    with pytest.raises(ValueError, match="unknown template 'steps.freeform'"):
        build_card(conn, "demo", Draft(template="steps.freeform", title="t", why="w"))


def test_reels_daily_builds_the_six_steps_with_counts_checks_lock_and_target(conn):
    c = build_card(conn, "demo", daily())
    assert [s.type for s in c.steps] == ["reels.write", "reels.render", "reels.check", "reels.book", "reels.measure", "reels.result"]
    assert [s.publishes for s in c.steps] == [False, False, False, True, False, False]
    assert c.steps[3].input == {"channels": ["instagram", "tiktok"], "count": 3}
    assert c.steps[4].input["when"] == "end" and c.steps[5].input["when"] == "end"
    assert [(p.channel, p.count) for p in c.publishes] == [("instagram", 3), ("tiktok", 3)] and c.days == 2
    assert c.lock_keys == ["reels:instagram"] and c.target_metric == "reels.watch_ratio" and len(c.checks) >= 8
    assert c.baseline == 0.35 and c.success_at > c.baseline > c.kill_at and c.min_sample == 300 and c.decide_on
    assert c.steps[0].input["books"] and c.steps[0].input["formats"] == ["clip", "promo", "text_hook", "glimpse"]


def test_a_built_card_passes_the_code_review(conn):
    board = {"health": [], "gates": []}
    assert constitution.review(conn, "demo", build_card(conn, "demo", daily(cites=["m.installs"])), board, {"m.installs"}) == []


@pytest.mark.parametrize("kw,reason", [
    (dict(per_day=0), "per_day must be 1 to 3"),
    (dict(per_day=4), "per_day must be 1 to 3"),
    (dict(channels=["instagram", "youtube"], per_day=3), "per_day must be 1 to 2"),  # YouTube only has two slots before noon PT
    (dict(channels=["snapchat"]), "unknown channels"),
    (dict(books=["001-atomic-habits"]), "not eligible"),
    (dict(formats=["slideshow"]), "unknown format"),
    (dict(formats=["motion"]), "needs a quoted cartesia buy"),
    (dict(days=15), "less than or equal to 14"),
])
def test_drafts_that_cannot_be_valid_cards_say_why(conn, kw, reason):
    with pytest.raises(ValueError, match=reason):
        build_card(conn, "demo", daily(**kw))


def test_motion_is_allowed_only_with_a_cartesia_buy(conn):
    buy = Buy(provider="Cartesia", what="voice for 3 motion reels", why="narration", unit_price="$0.05 per reel", max_usd=0.2)
    c = build_card(conn, "demo", daily(formats=["motion"], buys=[buy]))
    assert c.buys[0].provider == "Cartesia" and c.steps[0].type == "sources.fetch" and c.steps[1].input["formats"] == ["motion"]


def add_post(conn, i, length, watch, channel="instagram", views=100, mission_id=None, day=None):
    """One posted item with its numbers, as `post_result` reads it (imported when mission_id is None)."""
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES(?,?,?,?,?,?)", (f"a{i}", "demo", "reel", mission_id, json.dumps({"length_s": length}), "live"))
    conn.execute("INSERT INTO post(id,app,asset_id,channel,platform_post_id,posted_at,status) VALUES(?,?,?,?,?,?,'posted')",
                 (f"p{i}", "demo", f"a{i}", channel, "1", day or f"2026-11-{10 + i % 9:02d}T10:00:00Z"))
    for metric, v in {"views": views, "avg_watch_time_ms": watch * length * 1000}.items():
        db.upsert_metric(conn, "demo", "2026-11-25", "meta", metric, v, f"post:p{i}")


def test_lines_come_from_the_accounts_own_posts_in_the_formats_length_range(conn):
    for i in range(12):
        add_post(conn, i, 30, 0.10 + 0.01 * i)  # 0.10 .. 0.21, inside 10-45 s
    for i in range(12, 30):
        add_post(conn, i, 60, 0.05)  # too long for text_hook
    add_post(conn, 40, 30, 0.9, views=0)  # no views: not counted
    add_post(conn, 41, 30, 0.9, channel="tiktok")  # not the judged channel
    c = build_card(conn, "demo", daily(formats=["text_hook"]))
    assert c.baseline == 0.155 and c.kill_at < c.baseline < c.success_at  # R85: lines are a bootstrap of the median of the planned reels, not the top quarter of single posts
    assert c.basis.startswith("own results: 12 Instagram posts of 10–45 s, 2026-11-10 to 2026-11-18, median 0.155, pass line") and "bootstrap of the median of" in c.basis
    assert c.success_at > c.baseline > c.kill_at


def test_app_made_posts_count_and_a_thin_range_widens_to_every_length(conn):
    for i in range(5):
        add_post(conn, i, 30, 0.2, mission_id="m1")
    for i in range(5, 10):
        add_post(conn, i, 80, 0.1)
    c = build_card(conn, "demo", daily(formats=["text_hook"]))  # 5 posts of 10-45 s: too few, so all 10
    assert c.basis.startswith("own results: 10 Instagram posts of any length, ") and c.baseline == 0.15 and c.success_at == 0.2


def test_fewer_than_eight_posts_keep_the_default_and_say_no_history(conn):
    for i in range(7):
        add_post(conn, i, 30, 0.2)
    c = build_card(conn, "demo", daily())
    assert (c.baseline, c.success_at, c.kill_at) == (0.35, 0.402, 0.245)
    assert c.basis == "no history yet: 7 Instagram posts with a watch ratio, 8 needed; the default baseline 0.35 applies"


def test_the_lines_rise_as_posts_win_and_nothing_is_stored(conn):
    for i in range(8):
        add_post(conn, i, 30, 0.1)
    before = build_card(conn, "demo", daily())
    for i in range(8, 16):
        add_post(conn, i, 30, 0.5)
    after = build_card(conn, "demo", daily())
    assert after.baseline > before.baseline and after.success_at > before.success_at
    assert conn.execute("SELECT COUNT(*) FROM fact WHERE predicate LIKE '%baseline%'").fetchone()[0] == 0


def test_a_number_set_by_hand_wins_and_is_named_in_the_basis(conn):
    c = build_card(conn, "demo", daily(baseline=0.4, kill_at=0.1))
    assert (c.baseline, c.kill_at) == (0.4, 0.1) and c.success_at == 0.402 and c.basis.endswith("; baseline, kill_at set by hand")


def test_the_target_is_a_gap_to_show_and_never_a_line(conn):
    for max_s, v in ((30, 0.5), (60, 0.4), (180, 0.3)):
        reels.set_target(conn, "demo", "watch_ratio", max_s, v, "a source")
    assert build_card(conn, "demo", daily(formats=["text_hook"])).target == 0.5  # 10-45 s: middle 27.5 s
    c = build_card(conn, "demo", daily(formats=["clip"]))  # 20-90 s: middle 55 s
    assert c.target == 0.4 and 0.4 not in (c.baseline, c.success_at, c.kill_at)
    assert build_card(conn, "demo", daily()).target == 0.4  # all three: 10-90 s, middle 50 s


def test_a_new_target_value_closes_the_old_row_and_keeps_its_source(conn, monkeypatch):
    reels.set_target(conn, "demo", "watch_ratio", 30, 0.5, "first")
    monkeypatch.setattr(db, "iso", lambda dt=None: "2999-01-01T00:00:00Z")
    reels.set_target(conn, "demo", "watch_ratio", 30, 0.6, "second")
    rows = conn.execute("SELECT subject, predicate, value, source, valid_to FROM fact ORDER BY id").fetchall()
    assert [(r["subject"], r["predicate"], r["value"], r["source"], r["valid_to"]) for r in rows] == [
        ("benchmark:watch_ratio", "max_s:30", "0.5", "first", "2999-01-01T00:00:00Z"), ("benchmark:watch_ratio", "max_s:30", "0.6", "second", None)]


def test_with_no_target_values_the_card_has_none_and_says_so(conn):
    c = build_card(conn, "demo", daily())
    assert c.target is None and "No outside target set yet." in api.kill_rule(c.model_dump())
    assert "The lines come from no history yet" in api.kill_rule(c.model_dump())


def test_the_card_and_the_result_show_the_target_and_the_gap():
    card = {"target_metric": "reels.watch_ratio", "success_at": 0.09, "kill_at": 0.04, "baseline": 0.06, "basis": "own results: 34 Instagram posts of 45–90 s", "target": 0.5}
    assert "own results: 34 Instagram posts of 45–90 s" in api.kill_rule(card) and "Outside target 0.5" in api.kill_rule(card)
    assert api.result_numbers({"watch_ratio": 0.2, "views": 500}, card)[-1] == "target 0.5, this result is 40% of it"
    assert api.result_numbers({"value": 0.15, "metric": "view_fraction", "views": 500}, {**card, "target": 0.3})[-1] == "target 0.3, this result is 50% of it"
    assert api.result_numbers({"watch_ratio": 0.2, "views": 500}, {**card, "target": None})[-1] == "no outside target set yet"
    assert not [n for n in api.result_numbers({"watch_ratio": 0.2, "views": 500}, {"target_metric": "reels.watch_ratio"}) if "target" in n]  # an older card: unchanged


def test_the_review_wants_the_basis_on_a_watch_card_and_accepts_the_one_the_builder_writes(conn):
    board, card = {"health": [], "gates": []}, build_card(conn, "demo", daily())
    assert constitution.review(conn, "demo", card, board, set()) == []
    assert any("basis" in r for r in constitution.review(conn, "demo", card.model_copy(update={"basis": None}), board, set()))


@pytest.fixture(autouse=True)
def watch_ratio_judging(monkeypatch):
    """These tests cover the watch-ratio lines; R86 judging on views is tested in test_measure.py."""
    from cc import reels
    monkeypatch.setattr(reels, "judge_on", lambda app: [])
