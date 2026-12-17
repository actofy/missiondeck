import json

import pytest
from test_api import add_post, home, seed_posts  # noqa: F401  (home is a fixture)
from test_lanes import lenv  # noqa: F401  (a fixture: the fake drive with two books)
from test_reels import env  # noqa: F401

from cc import api, db, parts, reels

LIBRARY = {
    "hooks": [{"id": "h-commute", "kind": "hook", "line": "Shared hook", "book": "001 Atomic Habits", "voice": "Madison", "source": "x.mp4 (first 3 s)", "files": []},
              {"id": "h-new", "kind": "hook", "line": "Stuck in traffic? Watch a book instead", "book": "19 live books", "source": "y.mp4", "files": ["/tmp/y.mp4"]}],
    "bodies": [{"id": "b-film", "kind": "body", "line": "Film scene proof", "book": "001 Atomic Habits", "source": "z.mp4"}],
    "endcards": [{"id": "e-start", "kind": "endcard", "line": "Start free with a preview", "book": "", "source": "app end card"}],
}


@pytest.fixture
def library(tmp_path):
    p = tmp_path / "modules.json"
    p.write_text(json.dumps(LIBRARY))
    return p


@pytest.fixture
def seeded(conn, lenv, home):  # noqa: F811
    seed_posts(conn)
    for i in range(1, 7):  # six reels share one opening
        a = json.loads(conn.execute("SELECT tags FROM asset WHERE id=?", (f"a_p{i}",)).fetchone()[0])
        conn.execute("UPDATE asset SET tags=? WHERE id=?", (json.dumps({**a, "hook": "Shared hook!"}), f"a_p{i}"))
    return conn


def by_kind(conn):
    return {r[0]: r[1] for r in conn.execute("SELECT json_extract(tags,'$.part'), COUNT(*) FROM asset WHERE kind='part' GROUP BY 1")}


def test_part_ids_come_from_what_a_part_is():
    assert parts.part_id("opening", parts.normal("Shared hook!")) == parts.part_id("opening", parts.normal("  shared   HOOK ")) != parts.part_id("ending", "shared hook")
    assert parts.part_id("opening", "x").startswith("part_") and len(parts.part_id("opening", "x")) == 15


def test_a_dry_look_counts_and_writes_nothing(seeded, library):
    before = list(seeded.iterdump())
    out = parts.run(seeded, "demo", library, dry=True)
    assert out["stories"] == 7 and out["endings"] >= 1 and out["reels_linked"] == 14 and out["new"] == out["openings"] + out["stories"] + out["endings"]
    assert list(seeded.iterdump()) == before


def test_import_stores_openings_stories_endings_once_and_links_posted_reels(seeded, library):
    out = parts.run(seeded, "demo", library)
    counts = by_kind(seeded)
    # 6 reels share one opening, 5 more posted openings (p7-p9, long1, long2, tt1, tt2, gone1: 8) plus the library's two, one of which is the shared one
    assert counts["opening"] == 1 + 8 + 1 and counts["story"] == 6 + 1 and out["stories"] == counts["story"]
    shared = parts.part_id("opening", "shared hook")
    row = json.loads(seeded.execute("SELECT tags FROM asset WHERE id=?", (shared,)).fetchone()[0])
    assert row["source"] == "posted reel + ad library" and row["library_id"] == "h-commute" and row["book"] == "001" and row["hook_type"] == "question"
    linked = json.loads(seeded.execute("SELECT tags FROM asset WHERE id='a_p3'").fetchone()[0])
    assert linked["parts"] == [shared] and linked["hook_type"] == "question" and linked["format"] == "clip"  # no other tag moved
    assert "parts" not in json.loads(seeded.execute("SELECT tags FROM asset WHERE id='a_next1'").fetchone()[0])  # only posted reels link
    chapter = json.loads(seeded.execute("SELECT tags FROM asset WHERE kind='part' AND json_extract(tags,'$.chapter')=2 LIMIT 1").fetchone()[0])
    assert chapter["part"] == "story" and chapter["length_s"] > 0 and chapter["clean_master"] is False and chapter["source"] == "chapter film"


def test_the_endcard_and_the_allowed_claim_with_the_same_words_are_one_ending(seeded, library):
    parts.run(seeded, "demo", library)
    texts = [r[0].lower() for r in seeded.execute("SELECT title FROM asset WHERE kind='part' AND json_extract(tags,'$.part')='ending'")]
    assert texts.count("start free with a preview") == 1 and "link in bio" in texts


def test_running_the_import_twice_changes_nothing_the_second_time(seeded, library):
    parts.run(seeded, "demo", library)
    first = list(seeded.iterdump())
    again = parts.run(seeded, "demo", library)
    assert again["new"] == 0 and again["reels_linked"] == 0 and list(seeded.iterdump()) == first


def test_results_per_part_through_the_parts_list(seeded, library):
    parts.run(seeded, "demo", library)
    shared = parts.part_id("opening", "shared hook")
    r = seeded.execute("SELECT * FROM part_result WHERE part_id=? AND channel='instagram'", (shared,)).fetchone()
    assert (r["posts"], r["posts_with_views"], r["median_views"]) == (6, 6, 100) and abs(r["mean_watch_ratio"] - 0.35) < 1e-6 and r["last_used"]
    assert seeded.execute("SELECT COUNT(*) FROM part_result WHERE channel='tiktok' AND part_id=?", (shared,)).fetchone()[0] == 0


def test_the_parts_api_filters_flags_small_samples_and_names_books(seeded, library):
    parts.run(seeded, "demo", library)
    out = api.parts_view(seeded, "demo")
    assert out["channel"] == "instagram" and out["min_posts"] == 5 and out["counts"]["story"] == 7 and out["pass_line"]["pass"] is not None
    shared = next(p for p in out["parts"] if p["text"] == "Shared hook!")
    assert shared["enough"] and shared["posts"] == 6 and shared["median_views"] == 100 and shared["mean_watch_ratio"] == pytest.approx(0.35, abs=1e-4)
    single = next(p for p in out["parts"] if p["text"] == "hook p7")
    assert not single["enough"] and single["posts"] == 1
    story = next(p for p in out["parts"] if p["kind"] == "story" and p["book"] == "014")
    assert story["posts"] == 0 and story["median_views"] is None and story["chapter"] in (1, 2, 3)
    assert {b["code"] for b in out["books"]} >= {"001", "014"} and next(b for b in out["books"] if b["code"] == "014")["name"] == "The Book" and next(b for b in out["books"] if b["code"] == "001")["name"] == "Book 001"
    assert [p["kind"] for p in api.parts_view(seeded, "demo", kind="ending")["parts"]] == ["ending"] * out["counts"]["ending"]
    assert all(p["book"] == "014" for p in api.parts_view(seeded, "demo", book="014")["parts"])
    assert api.parts_view(seeded, "demo", channel="tiktok")["channel"] == "tiktok"


def test_the_parts_route_and_the_stream_know_parts(client_for_parts):
    c = client_for_parts
    assert c.get("/api/v1/parts").status_code == 200 and c.get("/api/v1/parts?kind=opening&book=001&channel=instagram").status_code == 200
    assert c.get("/api/v1/parts?kind=bogus").status_code == 422
    assert "parts" in api.fingerprint("demo")


@pytest.fixture
def client_for_parts(conn, lenv, home):  # noqa: F811
    from fastapi.testclient import TestClient

    from cc import config
    from cc.web import create_app
    return TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
