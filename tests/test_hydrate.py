import json
from pathlib import Path

import pytest

from cc import config, db, hydrate

FIXTURES = Path(__file__).parent / "fixtures" / "hydrate"


@pytest.fixture
def drive(monkeypatch):
    cfg = config.cfg()
    monkeypatch.setitem(cfg, "drive_root", str(FIXTURES))
    monkeypatch.setitem(cfg, "prompts_tools", str(FIXTURES))


def metric(conn, day, name, dim=""):
    r = conn.execute("SELECT value FROM metric_daily WHERE day=? AND metric=? AND dim=? AND source='history'", (day, name, dim)).fetchone()
    return r["value"] if r else None


def test_briefs_two_formats_and_latest_pulse_wins(conn, drive):
    out = hydrate.run(conn, "demo", "briefs")["briefs"]
    assert out["errors"] == 0
    assert (metric(conn, "2026-11-01", "mrr"), metric(conn, "2026-11-01", "payers"), metric(conn, "2026-11-01", "trials")) == (13, 2, 1)
    assert metric(conn, "2026-11-01", "installs_24h") == 1.3
    # 11-02: brief gives 27/3/2, the 09:00 pulse 28/3/2, the 18:00 pulse 29.5/4/1; its 7-day funnel line is ignored
    assert (metric(conn, "2026-11-02", "mrr"), metric(conn, "2026-11-02", "payers"), metric(conn, "2026-11-02", "trials")) == (29.5, 4, 1)
    assert (metric(conn, "2026-11-02", "installs_24h"), metric(conn, "2026-11-02", "opens_24h")) == (4, 5)
    assert (metric(conn, "2026-11-02", "paywall_24h"), metric(conn, "2026-11-02", "trial_starts_24h")) == (2, 1)


def test_posts_assets_receipts_meta_and_log(conn, drive):
    out = hydrate.run(conn, "demo", "posts")["posts"]
    assert out["errors"] == 0
    asset = conn.execute("SELECT * FROM asset WHERE id='a_s1118-001-trailer'").fetchone()
    assert asset["kind"] == "reel" and asset["title"] == "Ten days | Ikigai"
    tags = json.loads(asset["tags"])
    assert tags["book"] == "020" and tags["format"] == "trailer" and tags["length_s"] is None and tags["control"] is False and tags["hook"] == "Ten days to get out of bed." and tags["week"] == "2026-W47"
    posts = {r["channel"]: r for r in conn.execute("SELECT * FROM post")}
    assert set(posts) == {"tiktok", "youtube", "instagram"}  # the deleted receipt entry is ignored
    assert posts["tiktok"]["platform_post_id"] == "pz-tt"
    assert posts["instagram"]["platform_post_id"] == "18120625829276371"  # meta route replaces the Postiz id
    assert posts["instagram"]["url"] == "https://www.instagram.com/reel/AAA/"
    assert posts["youtube"]["url"] == "https://youtu.be/abc" and posts["youtube"]["status"] == "posted"
    assert metric(conn, "2026-11-18", "views", "post:s1118-001-trailer:youtube") == 120
    assert metric(conn, "2026-11-18", "installs", "post:s1118-001-trailer:youtube") == 3


def test_experiments_are_history_never_running(conn, drive):
    hydrate.run(conn, "demo", "experiments")
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM mission")}
    assert set(rows) == {"m_exp_EXP-01", "m_exp_EXP-15"}
    assert {r["id"]: r["status"] for r in rows.values()} == {"m_exp_EXP-01": "parked", "m_exp_EXP-15": "done"} and rows["m_exp_EXP-15"]["lesson"] == "Up 4 ranks"  # a planned one is parked, not done (REVIEW R93)
    card = json.loads(rows["m_exp_EXP-15"]["card"])
    assert (card["imported"], card["imported_status"], card["imported_from"]) == (True, "running", "EXP-15")
    assert rows["m_exp_EXP-01"]["lane"] == "aso" and json.loads(rows["m_exp_EXP-01"]["card"])["imported_status"] == "planned"


def test_rerun_corrects_rows_an_older_import_left_running(conn, drive):
    hydrate.run(conn, "demo", "experiments")
    conn.execute("UPDATE mission SET status='running', card='{}' WHERE id='m_exp_EXP-15'")
    assert hydrate.run(conn, "demo", "experiments")["experiments"]["imported"] == 1
    assert conn.execute("SELECT status FROM mission WHERE id='m_exp_EXP-15'").fetchone()[0] == "done"


def test_exp_13_gets_its_outcome_and_an_unfinished_experiment_is_parked(conn, tmp_path, monkeypatch):
    (tmp_path / "store/brain").mkdir(parents=True)
    src = FIXTURES / "store/brain/experiments.csv"
    (tmp_path / "store/brain/experiments.csv").write_text(src.read_text() + "EXP-13,aso,planned,Keyword set A,,,,x\n")
    monkeypatch.setitem(config.cfg(), "drive_root", str(tmp_path))
    monkeypatch.setitem(config.cfg(), "prompts_tools", str(tmp_path))
    hydrate.run(conn, "demo", "experiments")
    m = conn.execute("SELECT status, verdict, result, lesson FROM mission WHERE id='m_exp_EXP-13'").fetchone()
    assert (m["status"], m["verdict"]) == ("done", "kill") and "223" in m["result"] and "73" in m["result"] and m["lesson"]
    assert conn.execute("SELECT status FROM mission WHERE id='m_exp_EXP-01'").fetchone()[0] == "parked"


def test_pages_keywords_ad_groups_and_play(conn, drive):
    assert hydrate.run(conn, "demo", "pages")["pages"]["errors"] == 0
    fact = lambda s, p: db.fact_at(conn, "demo", s, p)
    asset = conn.execute("SELECT * FROM asset WHERE id='cpp_HABITS'").fetchone()
    assert (asset["kind"], asset["theme"], asset["status"]) == ("cpp", "habits", "approved")
    assert conn.execute("SELECT theme FROM asset WHERE id='cpp_MAIN'").fetchone()["theme"] is None
    assert (fact("cpp:HABITS", "state"), fact("cpp:HABITS", "version"), fact("cpp:HABITS", "slot_count")) == ("APPROVED", "5", 2)
    assert fact("cpp:HABITS", "deep_link") == "https://www.demo.app/open?book=1" and fact("cpp:HABITS", "name") == "Habits and Focus"
    assert fact("cpp:HABITS", "keywords:en-US") == ["habits", "focus"]  # newest version only, empty locales left out
    assert fact("cpp:HABITS", "keywords:en-GB") is None
    assert fact("cpp:HABITS", "keywords_unverified:en-GB") == ["atomic", "habits"]
    assert fact("cpp:HABITS", "keywords_unverified:en-US") is None
    assert fact("cpp:HABITS", "ad_groups")[0]["ad_group_id"] == 2153057640
    assert fact("cpp:VISUAL", "ad_groups") and fact("cpp:DEFAULT", "ad_groups")
    assert (fact("play_listing:habits-focus", "state"), fact("play_listing:habits-focus", "rollout")) == ("art uploaded, saved", "50%")
    assert fact("play_listing:habits-focus", "listing_id") == "483"


def test_pages_apple_list_adds_missing_pages_and_wins_on_state(conn, drive):
    hydrate.run(conn, "demo", "pages")
    fact = lambda s, p: db.fact_at(conn, "demo", s, p)
    assert (fact("cpp:V08-MONEY", "state"), fact("cpp:V08-MONEY", "name")) == ("WAITING_FOR_REVIEW", "V08-MONEY · Rich Dad on film")  # not in the manager file
    assert conn.execute("SELECT theme, status FROM asset WHERE id='cpp_V08-MONEY'").fetchone()[:] == ("money", "waiting_for_review")
    assert fact("cpp:MAIN", "state") == "APPROVED"  # the manager file still says waiting
    assert conn.execute("SELECT promo FROM (SELECT json_extract(tags, '$.promo') AS promo FROM asset WHERE id='cpp_HABITS')").fetchone()[0] == "p"
    assert conn.execute("SELECT COUNT(*) FROM asset WHERE kind='cpp'").fetchone()[0] == 3


def test_page_apple_no_longer_lists_is_marked(conn, drive):
    hydrate.run(conn, "demo", "pages")
    conn.execute("INSERT INTO asset(id,app,kind,title,status) VALUES('cpp_WALL','demo','cpp','CPP-WALL','waiting_for_review')")
    db.set_fact(conn, "demo", "cpp:WALL", "state", "WAITING_FOR_REVIEW", "2026-11-22T00:00:00Z", "test")
    hydrate.run(conn, "demo", "pages")
    assert db.fact_at(conn, "demo", "cpp:WALL", "state") == "NOT_LISTED"
    assert conn.execute("SELECT status FROM asset WHERE id='cpp_WALL'").fetchone()[0] == "not_listed"


def test_second_run_adds_nothing(conn, drive):
    hydrate.run(conn, "demo")
    before = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("metric_daily", "fact", "asset", "post", "mission")}
    stamp = conn.execute("SELECT MAX(fetched_at), MAX(recorded_at) FROM metric_daily, fact").fetchone()
    again = hydrate.run(conn, "demo")
    assert all(v["imported"] == 0 and v["errors"] == 0 for v in again.values())
    assert before == {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in before}
    assert tuple(conn.execute("SELECT MAX(fetched_at), MAX(recorded_at) FROM metric_daily, fact").fetchone()) == tuple(stamp)


def test_missing_drive_is_an_error_not_a_crash(conn, monkeypatch, tmp_path):
    monkeypatch.setitem(config.cfg(), "drive_root", str(tmp_path / "nope"))
    assert "error" in hydrate.run(conn, "demo")


def test_a_slate_post_the_app_booked_links_to_its_own_asset_without_a_duplicate(conn, drive):
    conn.execute("INSERT INTO asset(id,app,kind,status,created_at) VALUES('s1118-001-trailer','demo','reel','booked','2026-11-18T00:00:00Z')")
    hydrate.run(conn, "demo", "posts")
    assert conn.execute("SELECT COUNT(*) FROM asset WHERE id='a_s1118-001-trailer'").fetchone()[0] == 0
    assert {r["asset_id"] for r in conn.execute("SELECT asset_id FROM post")} == {"s1118-001-trailer"}
    hydrate.run(conn, "demo", "posts")  # a second run changes nothing
    assert conn.execute("SELECT COUNT(*) FROM asset WHERE kind='reel'").fetchone()[0] == 1


def test_book_number_comes_from_the_label_then_the_story_folder_then_the_post_id():
    assert hydrate._book({"labels": {"book": "020-ikigai"}}, "s1118-001-trailer") == "020"  # the 001 in that id is a sequence number
    assert hydrate._book({"labels": {"source": "stories/011-meditations/film/03-post/chapter-04.mp4"}}, "s1106-011-ch04") == "011"
    assert hydrate._book({}, "w43-sat-1300-024-carousel") == "024" and hydrate._book({}, "w42-fri-longform-003-rich-dad") == "003"
    assert hydrate._book({}, "w43-mon-0900-000-trailer-rv2") is None and hydrate._book({}, "w42-sat-1900-t02-short-hq") is None


def test_format_comes_from_the_words_in_the_post_id_and_media_folder():
    f = hydrate._format
    assert (f("s1114-s1r-06", None), f("w44-sun-1300-025-carousel", None), f("w41-sat-1300-001-pin", None), f("w42-fri-longform-003-rich-dad", None)) == ("short", "carousel", "pin", "longform")
    assert f("w46-sat-1300-017-ch01-reel", None) == "reel" and f("s1101-002-ch01", None) == "chapter" and f("w43-mon-0900-000-trailer-rv2", None) == "trailer"
    assert f("s1111-003-rich-dad", "x/0900-reel-003-rich-dad/a.mp4") == "reel" and f("s1104-011-ch03-yt", "x/1900-film-s1104-011-ch03-meditations/a.mp4") == "chapter"
    assert f("w42-sat-2100-001-freeweek", None) is None


def test_length_is_a_single_label_value_or_what_ffprobe_finds(tmp_path, monkeypatch):
    (tmp_path / "v.mp4").write_bytes(b"x")
    seen = []
    monkeypatch.setattr(hydrate.checks, "probe", lambda p: seen.append(p) or {"duration": 41.26})
    assert hydrate._length_s({"labels": {"length": "30s"}}, tmp_path, None) == 30 and not seen
    assert hydrate._length_s({"labels": {"length": "60-90s"}, "media": ["v.mp4"]}, tmp_path, None) == 41.3
    assert hydrate._length_s({"media": ["v.mp4"]}, tmp_path, 12.0) == 12.0 and len(seen) == 1  # already known: not probed again
    assert hydrate._length_s({"media": ["gone.mp4"]}, tmp_path, None) is None and hydrate._length_s({"media": ["v.png"]}, tmp_path, None) is None


def test_reimport_keeps_later_keys_but_drops_a_hook_type_whose_hook_changed(conn, drive):
    hydrate.run(conn, "demo", "posts")
    tags = json.loads(conn.execute("SELECT tags FROM asset WHERE id='a_s1118-001-trailer'").fetchone()["tags"])
    conn.execute("UPDATE asset SET tags=? WHERE id='a_s1118-001-trailer'", (json.dumps({**tags, "hook_type": "tension", "note": "mine"}, sort_keys=True),))
    conn.execute("INSERT INTO asset(id,app,kind,tags,status) VALUES('m-d1-0','demo','reel','{\"spec\": 1}','booked')")
    out = hydrate.run(conn, "demo", "posts")["posts"]
    kept = json.loads(conn.execute("SELECT tags FROM asset WHERE id='a_s1118-001-trailer'").fetchone()["tags"])
    assert out["imported"] == 0 and kept["hook_type"] == "tension" and kept["note"] == "mine"
    conn.execute("UPDATE asset SET tags=? WHERE id='a_s1118-001-trailer'", (json.dumps({**kept, "hook": "An older hook."}),))
    hydrate.run(conn, "demo", "posts")
    new = json.loads(conn.execute("SELECT tags FROM asset WHERE id='a_s1118-001-trailer'").fetchone()["tags"])
    assert "hook_type" not in new and new["hook"] == "Ten days to get out of bed." and new["note"] == "mine"
    assert conn.execute("SELECT tags FROM asset WHERE id='m-d1-0'").fetchone()["tags"] == '{"spec": 1}'
