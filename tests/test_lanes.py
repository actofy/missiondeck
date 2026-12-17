from workflow_fixtures import final_handler
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from test_checks import make_png
from test_reels import NOW, batch_llm, call, env, reel, running, tags_of  # noqa: F401  (env is a fixture)

from cc import checks, config, db, jobs, lanes, llm, measure, missions, reels, templates
from cc.lanes import LongBatch, LongForm, Mark, Pin, PinBatch, WebPage
from cc.templates import Draft

CUES = "WEBVTT\n\n" + "\n\n".join(f"00:{i * 10 // 60:02d}:{i * 10 % 60:02d}.000 --> 00:{(i * 10 + 9) // 60:02d}:{(i * 10 + 9) % 60:02d}.000\ncue {i} words" for i in range(12))
LINK = "https://www.demo.ai/watch/x?ct=social-youtube-video"


@pytest.fixture
def lenv(env, monkeypatch):  # noqa: F811
    """The reels fake drive plus a Read Visually pack, long chapter files and a fake website clone."""
    lc = yaml.safe_load((config.ROOT / "apps/demo.lanes.yaml").read_text())
    lc["active"] = ["reels", "youtube", "pins", "web"]
    lc["youtube"].update(min_s=10)
    clone = env.tmp / "web"
    (clone / "src/lib").mkdir(parents=True)
    (clone / "src/lib/geo-content.ts").write_text('export const geoIntentPages = [\n  {\n    slug: "existing-guide",\n  },\n];\n')
    lc["web"].update(clone=str(clone), data_dir=str(env.tmp / "webdata"), handoff_dir=str(env.tmp / "handoffs"))
    lc["pins"]["boards"]["mind"] = "psychology"
    monkeypatch.setattr(lanes, "lcfg", lambda app: lc)
    for slug in ("014-x", "018-y"):
        b = env.tmp / "stories" / slug
        (b / "read-visually/v1/images").mkdir(parents=True)
        cards = []
        for n in (1, 2, 3):
            make_png(b / f"read-visually/v1/images/0{n}.png", "red")
            cards.append({"order": n, "file": f"images/0{n}.png", "chip": "Chip", "headline": f"Headline {n}", "sub": "Sub", "explanation": "Words.", "action": {"text": "Do it."}})
        (b / "read-visually/v1/content.json").write_text(json.dumps({"book": "Book", "author": "A. Writer", "palette": {"accent": "#E2765A"}, "cards": cards}))
        (b / "book.json").write_text(json.dumps({"title": "14. The Book", "author": "A. Writer", "category": "Mind & Relationships"}))
        for n in (1, 2, 3):
            (b / f"film/03-post/chapter-0{n}-v1.vtt").write_text(CUES)
    env.lc = lc
    return env


def write_long(monkeypatch, **kw):
    v = dict(book="014-x", title="Work where people can see", description="What the chapter says.", tags=["franklin", "habits"],
             chapters=[Mark(start_s=s, label=f"Part {s}") for s in (0, 20, 40)])
    monkeypatch.setattr(llm, "call", lambda role, **k: SimpleNamespace(parsed=LongBatch(videos=[LongForm(**{**v, **kw})]), cost_usd=0.0))


def bare(conn, mid="m1", status="running") -> str:
    conn.execute("INSERT INTO mission(id,app,status) VALUES(?,?,?)", (mid, "demo", status))
    return mid


def asset_rows(conn, kind):
    return {r["id"]: r for r in conn.execute("SELECT * FROM asset WHERE kind=? ORDER BY id", (kind,))}


# ---- cards ------------------------------------------------------------------------------------------------------------

def test_every_lane_is_a_template_and_a_gated_handler(lenv):
    assert {"youtube.chapter", "pins.batch", "multiply.chapter", "seo.page", "aeo.page", "web.sitemap"} <= {t["id"] for t in templates.catalog()}
    for t in ("longform.write", "longform.check", "longform.book", "longform.measure", "longform.result", "pins.write", "pins.check", "pins.book", "pins.measure",
              "pins.result", "web.write", "web.handoff", "web.result", "multiply.result"):
        assert jobs._HANDLERS[t][1] is True


def test_youtube_card_posts_one_video_a_day_for_each_book_and_judges_on_view_fraction(conn, lenv):
    c = templates.build_card(conn, "demo", Draft(template="youtube.chapter", title="t", why="w", books=["014-x", "018-y"]))
    assert [s.type for s in c.steps] == ["longform.write", "longform.check", "longform.book", "longform.measure", "longform.result"]
    assert c.days == 2 and [(p.channel, p.count) for p in c.publishes] == [("youtube", 1)] and c.steps[2].publishes and c.steps[2].input == {"channels": ["youtube"], "count": 1}
    assert c.target_metric == "youtube.view_fraction" and c.success_at > c.baseline > c.kill_at and c.min_sample == 100 and c.checks and c.lock_keys == ["longform:youtube"]
    for bad, why in ((dict(books=[]), "at least one book"), (dict(books=["001-atomic-habits"]), "not eligible"), (dict(books=["014-x"], per_day=3), "per_day must be 1 to 2")):
        with pytest.raises(ValueError, match=why):
            templates.build_card(conn, "demo", Draft(template="youtube.chapter", title="t", why="w", **bad))


def test_pins_are_off_until_the_owner_lifts_the_pinterest_pause(conn, lenv, monkeypatch):
    lenv.lc["active"] = ["reels"]
    with pytest.raises(ValueError, match="Pinterest is paused"):
        templates.build_card(conn, "demo", Draft(template="pins.batch", title="t", why="w", books=["014-x"], per_day=1))
    assert yaml.safe_load((config.ROOT / "apps/demo.lanes.yaml").read_text())["active"] == ["reels", "youtube", "web"]  # the shipped default


def test_pins_card_needs_a_book_for_each_pin_of_a_day_and_enough_cards(conn, lenv):
    ok = templates.build_card(conn, "demo", Draft(template="pins.batch", title="t", why="w", books=["014-x", "018-y"], per_day=2, days=2))
    assert ok.publishes[0].channel == "pinterest" and ok.publishes[0].count == 2 and ok.days == 2 and ok.target_metric == "pins.save_rate"
    with pytest.raises(ValueError, match="a book for each pin"):
        templates.build_card(conn, "demo", Draft(template="pins.batch", title="t", why="w", books=["014-x"], per_day=2))
    with pytest.raises(ValueError, match="fewer than 4 Read Visually cards"):
        templates.build_card(conn, "demo", Draft(template="pins.batch", title="t", why="w", books=["014-x"], per_day=1, days=4))


# ---- youtube.chapter ---------------------------------------------------------------------------------------------------

LW = {"books": ["014-x"], "chapter": 1, "per_day": 1}


def test_longform_write_dresses_the_description_and_stores_one_asset(conn, lenv, monkeypatch):
    write_long(monkeypatch)
    mid = bare(conn)
    assert call(conn, lanes.long_write, mid, LW, dry=True)["brief"]["videos"][0]["chapter_starts_s"] == [0, 20, 40, 60, 80, 100]
    assert call(conn, lanes.long_write, mid, LW, key="m1:1:0:longform.write") == {"written": 1}
    a = asset_rows(conn, "longform")["m1-d1-0"]
    t, spec = tags_of(a), tags_of(a)["spec"]
    assert a["status"] == "written" and a["path"].endswith("chapter-01-v1.mp4") and t["length_s"] > 20 and len(t["sha"]) == 64
    assert "0:00 Part 0\n0:20 Part 20\n0:40 Part 40" in spec["description"] and checks.YT_LINK.search(spec["description"]) and spec["description"].endswith("Visuals and narration are AI-generated.")
    assert call(conn, lanes.long_write, mid, LW, key="again")["note"] == "nothing to write"


@pytest.mark.parametrize("chapters", [[(0, "a"), (20, "b")], [(5, "a"), (20, "b"), (40, "c")], [(0, "a"), (20, "b"), (33, "c")]])
def test_longform_write_refuses_chapters_it_cannot_use(conn, lenv, monkeypatch, chapters):
    write_long(monkeypatch, chapters=[Mark(start_s=s, label=l) for s, l in chapters])
    with pytest.raises(ValueError, match="chapters must be"):
        call(conn, lanes.long_write, bare(conn), LW)


def test_a_film_that_exists_only_as_a_url_pauses_and_downloads_nothing(conn, lenv, monkeypatch):
    write_long(monkeypatch)
    (lenv.tmp / "stories/014-x/film/03-post/chapter-01-v1.mp4").unlink()
    (lenv.tmp / "stories/014-x/film/03-post/published-ch01.json").write_text(json.dumps({"film": "chapter-01-v1.mp4", "title": "T", "playback_url": "https://cdn.example/ch1.mp4"}))
    with pytest.raises(jobs.PauseMission, match="no local master.*https://cdn.example/ch1.mp4.*Nothing is downloaded"):
        call(conn, lanes.long_write, bare(conn), LW)


def checked_long(conn, lenv, monkeypatch):
    write_long(monkeypatch)
    mid = bare(conn)
    call(conn, lanes.long_write, mid, LW, key="m1:1:0:longform.write")
    call(conn, lanes.long_check, mid, key="m1:1:1:longform.check")
    return mid


def test_longform_check_passes_and_holds_a_short_film_or_a_second_upload(conn, lenv, monkeypatch):
    mid = checked_long(conn, lenv, monkeypatch)
    assert asset_rows(conn, "longform")["m1-d1-0"]["status"] == "checked"
    lenv.lc["youtube"]["min_s"] = 61  # the 25 s sample is under a minute: a Short, not a long video
    conn.execute("UPDATE asset SET status='written'")
    with pytest.raises(jobs.PauseMission, match="no video passed"):
        call(conn, lanes.long_check, mid, key="k2")
    assert "length 25.0s outside 61 to 900s" in tags_of(asset_rows(conn, "longform")["m1-d1-0"])["reasons"][0]
    lenv.lc["youtube"]["min_s"] = 10
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES('old','demo','longform','m0',?,'posted')", (json.dumps({"spec": tags_of(asset_rows(conn, "longform")["m1-d1-0"])["spec"]}),))
    conn.execute("UPDATE asset SET status='written' WHERE id='m1-d1-0'")
    with pytest.raises(jobs.PauseMission):
        call(conn, lanes.long_check, mid, key="k3")
    assert "same cut as old" in tags_of(asset_rows(conn, "longform")["m1-d1-0"])["reasons"][0]


def test_longform_booking_dry_run_names_the_entry_and_a_real_run_books_once(conn, lenv, monkeypatch):
    mid = checked_long(conn, lenv, monkeypatch)
    lenv.ran.clear()
    out = call(conn, lanes.long_book, mid, {"channels": ["youtube"], "count": 1}, dry=True, key="d")
    e = out["would_write"][0]["entry"]
    assert e["when"] == "2026-12-07T09:00:00-05:00" and set(e["channels"]) == {"youtube"} and e["channels"]["youtube"]["title"] == "Work where people can see"
    assert e["channels"]["youtube"]["thumbnail"].endswith("/thumb.jpg") and e["channels"]["youtube"]["tags"] == ["franklin", "habits"] and out["would_run"][0][4:6] == ["--go", "--only"]
    assert not lenv.store.exists() and lenv.ran == []
    assert call(conn, lanes.long_book, mid, {"channels": ["youtube"], "count": 1}, key="r")["ids"] == ["m1-d1-0"]
    slate = json.loads(next(lenv.store.rglob("posts.json")).read_text())["posts"]
    assert [p["id"] for p in slate] == ["m1-d1-0"] and (lenv.store / slate[0]["media"][0]).exists()
    assert [r["channel"] for r in conn.execute("SELECT channel FROM post")] == ["youtube"] and asset_rows(conn, "longform")["m1-d1-0"]["status"] == "booked"
    assert len([c for c in lenv.ran if c[0] == "node"]) == 1


def test_a_long_video_waits_four_days_for_the_same_book_on_youtube(conn, lenv, monkeypatch):
    mid = checked_long(conn, lenv, monkeypatch)
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES('r','demo','reel','m0',?,'booked')", (json.dumps({"spec": {"book": "014-x"}}),))
    conn.execute("INSERT INTO post(id,app,asset_id,channel,scheduled_at,status) VALUES('cc:r:youtube','demo','r','youtube',?,'scheduled')", (db.iso(datetime(2026, 12, 7, 14, tzinfo=timezone.utc)),))
    out = call(conn, lanes.long_book, mid, {"channels": ["youtube"], "count": 1}, dry=True)
    assert out["would_write"][0]["entry"]["when"] == "2026-12-11T09:00:00-05:00"


# ---- pins.batch --------------------------------------------------------------------------------------------------------

def write_pins(monkeypatch, cards=((1, "014-x"), (1, "018-y"))):
    pins = [Pin(book=b, card=c, title=f"Pin for {b} card {c}", description="The idea, kept.") for c, b in cards]
    monkeypatch.setattr(llm, "call", lambda role, **k: SimpleNamespace(parsed=PinBatch(pins=pins), cost_usd=0.0))


PW = {"books": ["014-x", "018-y"], "per_day": 2}


def test_pins_write_picks_unpinned_cards_and_code_sets_board_link_and_ai_line(conn, lenv, monkeypatch):
    write_pins(monkeypatch)
    mid = bare(conn)
    assert [p["card"] for p in call(conn, lanes.pins_write, mid, PW, dry=True)["brief"]["pins"]] == [1, 1]
    assert call(conn, lanes.pins_write, mid, PW, key="m1:1:0:pins.write") == {"written": 2}
    a = asset_rows(conn, "pin")
    spec = tags_of(a["m1-d1-0"])["spec"]
    assert spec["board"] == "psychology" and spec["dominant_color"] == "#E2765A" and spec["description"].endswith("Visuals and narration are AI-generated.")
    assert spec["link"] == "https://www.demo.ai/watch/x?ct=social-pinterest-x-01&utm_source=pinterest&utm_medium=social&utm_campaign=pin&utm_content=x-01"
    assert a["m1-d1-0"]["path"].endswith("read-visually/v1/images/01.png") and tags_of(a["m1-d1-0"])["sha"]
    conn.execute("UPDATE asset SET status='booked'")
    write_pins(monkeypatch, ((2, "014-x"), (2, "018-y")))
    call(conn, lanes.pins_write, "m2" if bare(conn, "m2") else "", PW, key="m2:1:0:pins.write")
    assert {tags_of(r)["spec"]["chapter"] for i, r in asset_rows(conn, "pin").items() if i.startswith("m2")} == {2}  # the next unpinned card


def test_pins_write_refuses_pins_other_than_the_cards_asked_for(conn, lenv, monkeypatch):
    write_pins(monkeypatch, ((3, "014-x"), (1, "018-y")))
    with pytest.raises(ValueError, match="not the cards"):
        call(conn, lanes.pins_write, bare(conn), PW)


def test_pins_check_holds_bad_wording_and_a_card_pinned_before(conn, lenv, monkeypatch):
    write_pins(monkeypatch)
    mid = bare(conn)
    call(conn, lanes.pins_write, mid, PW, key="m1:1:0:pins.write")
    conn.execute("UPDATE asset SET tags=json_set(tags,'$.spec.description','A SCANHIT claim. Visuals and narration are AI-generated.') WHERE id='m1-d1-1'")
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES('old','demo','pin','m0',?,'posted')", (asset_rows(conn, "pin")["m1-d1-0"]["tags"],))
    with pytest.raises(jobs.PauseMission):
        call(conn, lanes.pins_check, mid, key="m1:1:1:pins.check")
    got = {i: tags_of(r)["reasons"] for i, r in asset_rows(conn, "pin").items() if i.startswith("m1")}
    assert "same cut as old" in got["m1-d1-0"][0] and "claim" in got["m1-d1-1"][0]


def test_pins_book_writes_an_image_pin_with_board_link_and_color_in_the_pinterest_slots(conn, lenv, monkeypatch):
    write_pins(monkeypatch)
    mid = bare(conn)
    call(conn, lanes.pins_write, mid, PW, key="m1:1:0:pins.write")
    call(conn, lanes.pins_check, mid, key="m1:1:1:pins.check")
    out = call(conn, lanes.pins_book, mid, {"channels": ["pinterest"], "count": 2}, dry=True, key="d")
    first, second = (w["entry"] for w in out["would_write"])
    assert first["when"] == "2026-12-07T09:05:00-05:00" and second["when"] == "2026-12-07T13:05:00-05:00"  # 3 hours apart, Pinterest's own slots
    assert first["channels"]["pinterest"].keys() == {"caption", "title", "link", "board", "dominant_color"} and first["media"][0].endswith("-d1-0.png")
    call(conn, lanes.pins_book, mid, {"channels": ["pinterest"], "count": 2}, key="r")
    assert [r["channel"] for r in conn.execute("SELECT channel FROM post")] == ["pinterest", "pinterest"]
    assert [c[3] for c in lenv.ran if c[0] == "node"] and len(json.loads(next(lenv.store.rglob("posts.json")).read_text())["posts"]) == 2


# ---- results -----------------------------------------------------------------------------------------------------------

def test_long_value_is_view_fraction_where_the_platform_gives_it_else_views():
    assert lanes._long_value([{"views": 150, "avg_watch_time_ms": 30000, "length_s": 100}, {"views": 50, "avg_watch_time_ms": 50000, "length_s": 100}]) == (pytest.approx(0.4), "view_fraction", 200)
    assert lanes._long_value([{"views": 150, "length_s": 100}]) == (150, "views", 150)
    assert lanes._pin_value([{"views": 100, "saves": 3, "clicks": 1}]) == (0.04, "save_rate", 100) and lanes._pin_value([]) == (0, "views", 0)


def lane_mission(conn, lenv, monkeypatch, kind, template, metric):
    d = {"youtube.chapter": dict(books=["014-x"]), "pins.batch": dict(books=["014-x"], per_day=1)}[template]
    card = templates.build_card(conn, "demo", Draft(template=template, title="t", why="w", **d))
    mid = missions.propose(conn, app="demo", card=card)
    conn.execute("UPDATE mission SET status='running' WHERE id=?", (mid,))
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES('a0','demo',?,?,?,'booked')", (kind, mid, json.dumps({"length_s": 100})))
    last = datetime(2026, 12, 8, 9, tzinfo=timezone.utc)
    conn.execute("INSERT INTO post(id,app,asset_id,channel,scheduled_at,status) VALUES('cc:a0:c','demo','a0','youtube',?,'scheduled')", (db.iso(last),))
    for name, v in metric.items():
        db.upsert_metric(conn, "demo", "2026-12-09", "postiz", name, v, "post:cc:a0:c")
    monkeypatch.setattr(reels, "_now", lambda: last + timedelta(days=8))
    return mid


def test_long_result_judges_on_the_view_fraction(conn, lenv, monkeypatch):
    mid = lane_mission(conn, lenv, monkeypatch, "longform", "youtube.chapter", {"views": 300, "avg_watch_time_ms": 60000})
    assert final_handler(call,conn, lanes.long_result, mid)["verdict"] == "scale"  # 0.6 against success 0.345, 300 views against 100
    assert json.loads(conn.execute("SELECT result FROM mission WHERE id=?", (mid,)).fetchone()[0])["metric"] == "view_fraction"


def test_long_result_without_a_duration_reports_views_and_stays_inconclusive(conn, lenv, monkeypatch):
    mid = lane_mission(conn, lenv, monkeypatch, "longform", "youtube.chapter", {"views": 300})
    assert call(conn, lanes.long_result, mid) == {"verdict": "inconclusive", "metric": "views", "value": 300, "views": 300}


def test_pins_result_reads_saves_per_view(conn, lenv, monkeypatch):
    mid = lane_mission(conn, lenv, monkeypatch, "pin", "pins.batch", {"views": 1000, "saves": 20})
    out = call(conn, lanes.pins_result, mid)
    assert out["metric"] == "save_rate" and out["value"] == 0.02 and out["verdict"] == "scale"  # 0.02 against success 0.0115


# ---- web pages ---------------------------------------------------------------------------------------------------------

def page(**kw) -> WebPage:
    return WebPage(**{**dict(title="T", metaTitle="MT", metaDescription="MD", headline="H", subheadline="S", answerSummary="The answer is yes.",
                             sections=[lanes.Section(heading="Why", body=["Because."], bullets=[])], faqs=[lanes.Faq(question=f"Q{i}?", answer="A.") for i in range(3)],
                             relatedSlugs=["existing-guide", "made-up"], sources=[lanes.Source(label="S", url="https://example.org/s", note="n")]), **kw})


WEB = {"kind": "seo", "slug": "growth-mindset", "topic": "Growth mindset", "queries": ["what is a growth mindset"], "book": "018-y"}


def test_page_templates_need_queries_and_make_one_write_one_handoff_and_a_result(conn, lenv):
    for t in ("seo.page", "aeo.page"):
        c = templates.build_card(conn, "demo", Draft(template=t, title="Growth mindset", why="w", keywords=["q"], books=["018-y"]))
        assert [s.type for s in c.steps] == ["web.write", "web.handoff", "web.result"] and c.steps[0].input["slug"] == "growth-mindset" and c.steps[0].input["kind"] == t[:3]
        assert [(p.channel, p.count) for p in c.publishes] == [("web", 1)] and c.target_metric == "web.organic_clicks" and not any(s.publishes for s in c.steps)
    with pytest.raises(ValueError, match="searches or questions"):
        templates.build_card(conn, "demo", Draft(template="seo.page", title="t", why="w"))


def test_web_write_stores_the_entry_with_dates_and_only_real_related_slugs(conn, lenv, monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "call", lambda role, **k: seen.append(k) or SimpleNamespace(parsed=page(), cost_usd=0.0))
    mid = bare(conn)
    assert call(conn, lanes.web_write, mid, WEB, dry=True)["brief"]["existing_slugs"] == ["existing-guide"] and seen == []
    out = call(conn, lanes.web_write, mid, WEB, key="w")
    entry = json.loads((lenv.tmp / "webdata/m1/growth-mindset.json").read_text())
    assert out["entry"].endswith("growth-mindset.json") and len(seen) == 1 and entry["slug"] == "growth-mindset" and entry["bookSlug"] == "y"
    assert entry["relatedSlugs"] == ["existing-guide"] and entry["datePublished"] == entry["dateModified"] == db.iso()[:10] and entry["faqs"][0]["question"] == "Q0?"
    assert call(conn, lanes.web_write, mid, WEB, key="w2")["note"] == "already written" and len(seen) == 1
    with pytest.raises(ValueError, match="already exists"):
        call(conn, lanes.web_write, mid, {**WEB, "slug": "existing-guide"}, key="w3")
    monkeypatch.setattr(llm, "call", lambda role, **k: SimpleNamespace(parsed=page(sources=[]), cost_usd=0.0))
    with pytest.raises(ValueError, match="three questions"):
        call(conn, lanes.web_write, mid, {**WEB, "slug": "other"}, key="w4")


def test_web_handoff_writes_the_brief_once_pauses_the_mission_and_lets_the_go_through(conn, lenv, monkeypatch):
    monkeypatch.setattr(llm, "call", lambda role, **k: SimpleNamespace(parsed=page(), cost_usd=0.0))
    mid = bare(conn)
    call(conn, lanes.web_write, mid, WEB, key="w")
    job = conn.execute("SELECT * FROM job WHERE type='x'").fetchone()
    hand = lenv.tmp / "handoffs/m1.md"
    assert call(conn, lanes.web_handoff, mid, {"task": "page", "slug": "growth-mindset"}, dry=True, key="d") == {"would_write": str(hand)} and not hand.exists()
    ctx = jobs.Ctx(conn, job, {"task": "page", "slug": "growth-mindset"}, False, config.cfg())
    with pytest.raises(jobs.PauseMission, match=f"needs a Claude session: {hand}"):
        lanes.web_handoff(ctx)
    text = hand.read_text()
    for needle in ("article/growth-mindset", "geoIntentPages", "npm run lint", "npx tsc --noEmit", "npm test", "npm run build", "check-content.mjs --report", "claims scan of the built site",
                   "gh pr create", "never the ops-hq copy", "growth-mindset.json", "stop at the open pull request"):
        assert needle.lower() in text.lower()
    assert lanes.web_handoff(ctx) == {"handoff": str(hand)}  # after the owner's go: done, no second pause


def test_a_refresh_writes_the_pages_facts_not_a_new_entry_and_the_brief_tells_the_session_what_to_add(conn, lenv, monkeypatch):
    from cc import search
    seen = []
    monkeypatch.setattr(llm, "call", lambda role, **k: seen.append(k))
    facts = {"kind": "refresh", "url": "https://www.demo.ai/learn/existing-guide", "title": "Existing guide", "question": "What is x?", "issues": ["No quotation", "No Article markup"],
             "counts": {"words": 900, "answer_first": False, "statistics": 0, "quotes": 0, "sources": 1, "schema": [], "updated": None},
             "engines": [{"engine": "claude", "asked": 2, "named": 0, "competitors": ["Blinkist"], "cited": ["g2.com"]}]}
    monkeypatch.setattr(search, "refresh_facts", lambda conn, app, slug, url: facts)
    mid = bare(conn)
    inp = {"kind": "refresh", "slug": "what-is-x", "url": facts["url"], "topic": "t", "queries": ["what is x", "x"], "book": None}
    assert call(conn, lanes.web_write, mid, inp, dry=True)["brief"]["issues"] == ["No quotation", "No Article markup"]
    call(conn, lanes.web_write, mid, inp, key="w")  # an existing slug is no refusal here
    assert json.loads((lenv.tmp / "webdata/m1/what-is-x.json").read_text())["queries"] == ["what is x", "x"] and seen == []
    with pytest.raises(jobs.PauseMission):
        call(conn, lanes.web_handoff, mid, {"task": "refresh", "slug": "what-is-x"}, key="h")
    text = (lenv.tmp / "handoffs/m1.md").read_text()
    for needle in ("article/refresh-existing-guide", "https://www.demo.ai/learn/existing-guide", "Existing guide", "No quotation; No Article markup", "named instead: Blinkist", "cited: g2.com",
                   "at least two statistics", "one quotation with a named source", "never invent", "dateModified", "Change nothing else", "npm run build", "gh pr create"):
        assert needle.lower() in text.lower()


def test_the_sitemap_card_goes_through_the_same_handoff(conn, lenv):
    c = templates.build_card(conn, "demo", Draft(template="web.sitemap", title="Sitemap", why="w"))
    assert [s.type for s in c.steps] == ["web.handoff", "web.result"]  # the agent is off by default (REVIEW R37)
    mid = bare(conn)
    with pytest.raises(jobs.PauseMission):
        call(conn, lanes.web_handoff, mid, {"task": "sitemap"}, key="s")
    text = (lenv.tmp / "handoffs/m1.md").read_text()
    assert "seo/sitemap-watch-pages" in text and "getAllWatchSlugs" in text and "src/app/sitemap.ts" in text and "npm run build" in text
    assert "Preserve intentional noindex exclusions" in text and "SCOPE_CONFLICT" in text and "missing today" not in text
    assert "never touch `scripts/`, `tests/`" not in text
    from cc import tplset
    tplset.save(conn, "web.sitemap", {"agent": True})  # the owner turns the agent on
    c = templates.build_card(conn, "demo", Draft(template="web.sitemap", title="Sitemap", why="w"))
    assert [s.type for s in c.steps] == ["web.handoff", "agent.code", "web.result"]
    mid = bare(conn, mid="m2")
    conn.execute("UPDATE mission SET card=? WHERE id=?", (c.model_dump_json(), mid))
    out = call(conn, lanes.web_handoff, mid, {"task": "sitemap"}, key="s2")
    automated = Path(out["handoff"]).read_text()
    assert "current task worktree" in automated and "draft PR" in automated
    assert "git switch" not in automated and "gh pr create" not in automated


def test_web_result_closes_the_mission_as_inconclusive_with_the_handoff(conn, lenv):
    mid = running(conn)
    with pytest.raises(jobs.PauseMission,match="pull request URL"):
        call(conn, lanes.web_result, mid)
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "running"
    old = db.iso(db.utcnow() - timedelta(days=29))  # R29: the result is read 28 days after delivery
    db.set_fact(conn,"demo",f"delivery:{mid}","web",{"reference":"https://github.com/owner/site/pull/7","at":old,"summary":"Checks passed"},old,"owner")
    final_handler(call,conn,lanes.web_result,mid,key="again")
    m = conn.execute("SELECT status, verdict, result FROM mission WHERE id=?", (mid,)).fetchone()
    assert (m["status"], m["verdict"]) == ("done", "inconclusive") and "delivery" in json.loads(m["result"])


def test_web_result_stops_at_a_look_when_the_pull_request_was_closed_without_a_merge(conn, lenv, monkeypatch):
    mid = running(conn)
    pr = "https://github.com/owner/site/pull/7"
    db.set_fact(conn, "demo", f"delivery:{mid}", "web", {"reference": pr + "/files", "at": db.iso(), "summary": "Checks passed"}, db.iso(), "owner")
    monkeypatch.setattr(measure, "gh_pr", lambda url: {"state": "CLOSED", "merged_at": None} if url == pr else None)
    with pytest.raises(jobs.PauseMission, match=f"^look: pull request closed without merge: {pr}$"):
        call(conn, lanes.web_result, mid)  # not RunLater: it would wait a day, forever, while the card said "Measuring"


def test_the_web_receipt_keeps_the_canonical_pull_request_link(conn, lenv):
    mid = running(conn)
    conn.execute("INSERT INTO job(id,mission_id,app,type,seq,input,status,error,created_at,updated_at) VALUES('jr',?,'demo','web.result',0,'{}','paused',?,?,?)", (mid, lanes.WEB_RECEIPT, db.iso(), db.iso()))
    missions.pause(conn, mid, lanes.WEB_RECEIPT)
    conn.execute("UPDATE mission SET card=?, approved_sig=? WHERE id=?", ("{}", missions.card_sig({}), mid))
    lanes.record_web_delivery(conn, mid, "Changed the sitemap; checks passed", "https://github.com/owner/site/pull/7/files?x=1")
    assert db.fact_at(conn, "demo", f"delivery:{mid}", "web")["reference"] == "https://github.com/owner/site/pull/7"


# ---- multiply.chapter --------------------------------------------------------------------------------------------------

def test_multiply_is_one_card_with_every_active_lanes_steps_and_per_channel_counts(conn, lenv):
    c = templates.build_card(conn, "demo", Draft(template="multiply.chapter", title="Chapter 2", why="w", books=["014-x"], theme="mind"))
    assert [s.type for s in c.steps] == ["reels.write", "reels.render", "reels.check", "reels.book", "longform.write", "longform.check", "longform.book", "pins.write", "pins.check",
                                         "pins.book", "web.write", "web.handoff", "reels.measure", "multiply.result"]
    assert c.steps[0].input["chapter"] == 2 and c.steps[0].input["formats"] == ["text_hook", "glimpse"] and c.steps[4].input["chapter"] == 2
    assert {p.channel: p.count for p in c.publishes} == {"instagram": 1, "tiktok": 1, "youtube": 2, "pinterest": 1, "web": 1}  # a reel and a long video on YouTube
    assert [s.type for s in c.steps if s.publishes] == ["reels.book", "longform.book", "pins.book"] and c.lock_keys == ["reels:tiktok", "longform:youtube", "pins:pinterest"]
    assert c.target_metric == "reels.views_per_post" and c.days == 1 and len(set(c.checks)) == len(c.checks)
    assert templates.build_card(conn, "demo", Draft(template="multiply.chapter", title="Chapter 1", why="w", books=["014-x"])).steps[0].input["formats"] == ["clip", "text_hook", "glimpse"]
    lenv.lc["active"] = ["reels", "web"]
    assert {p.channel for p in templates.build_card(conn, "demo", Draft(template="multiply.chapter", title="x", why="w", books=["014-x"])).publishes} == {"instagram", "tiktok", "youtube", "web"}
    for bad, why in ((dict(books=["014-x"], title="Chapter 9"), "no finished chapter 9"), (dict(books=[]), "at least one book")):
        with pytest.raises(ValueError, match=why):
            templates.build_card(conn, "demo", Draft(template="multiply.chapter", why="w", **{"title": "Chapter 1", **bad}))


def test_multiply_cards_chapter_limits_the_reels_the_model_may_write(conn, lenv, monkeypatch):
    batch_llm(monkeypatch, [reel(ch=1, fmt="text_hook", hook="Wrong chapter.")])
    mid = bare(conn)
    inp = {"books": ["014-x"], "formats": ["text_hook"], "channels": ["instagram", "tiktok"], "per_day": 1, "chapter": 2}
    with pytest.raises(ValueError, match="outside the brief"):
        call(conn, reels.write, mid, inp)
    batch_llm(monkeypatch, [reel(ch=2, fmt="text_hook", hook="Right chapter.")])
    assert call(conn, reels.write, mid, inp, key="k")["written"] == 1


def test_multiply_result_reports_every_lane_and_finishes_once(conn, lenv, monkeypatch):
    mid = lane_mission(conn, lenv, monkeypatch, "longform", "youtube.chapter", {"views": 400, "avg_watch_time_ms": 50000})
    out = final_handler(call,conn, lanes.multiply_result, mid)
    res = json.loads(conn.execute("SELECT result FROM mission WHERE id=?", (mid,)).fetchone()[0])
    assert out["verdict"] == "inconclusive" and res["lanes"]["youtube"] == {"value": 0.5, "metric": "view_fraction", "views": 400} and res["lanes"]["pins"]["views"] == 0
    assert res["lift"] is None and "cost_usd" in res


# ---- what the planner is shown ----------------------------------------------------------------------------------------

def test_planner_view_lists_active_lanes_and_eligible_books_only(conn, lenv):
    lenv.lc["active"] = ["reels", "youtube", "web"]
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES('r','demo','reel','m0',?,'posted')", (json.dumps({"spec": {"book": "014-x"}}),))
    conn.execute("INSERT INTO asset(id,app,kind,tags,status) VALUES('imp','demo','reel',?,'posted')", (json.dumps({"book": "014", "format": "clip"}),))  # imported style: 3-digit book
    for pid, asset, when in (("a", "r", "2026-12-01T14:00:00Z"), ("b", "imp", "2026-11-20T14:00:00Z"), ("c", "r", "2099-01-01T14:00:00Z"), ("d", "r", None)):
        conn.execute("INSERT INTO post(id,app,asset_id,channel,posted_at,status) VALUES(?,'demo',?,'youtube',?,'posted')", (pid, asset, when))
    (lenv.tmp / "stories/018-y/posters/3x4/x-poster-9x16-v2-3x4.png").unlink()  # no poster: not eligible, the same rule reels.book_info applies
    v = lanes.planner_view(conn, "demo")
    assert [l["id"] for l in v["lanes"]] == ["reels", "youtube", "web"] and "pins" in v["lanes_off"] and "/" not in v["lanes_off"]["pins"]
    yt = v["lanes"][1]
    assert yt["per_day"] == 1 and yt["per_day_max"] == 2 and yt["judged"] == "youtube.view_fraction" and v["lanes"][0]["per_day_max"] == 2
    assert v["books"] == [{"id": "014-x", "title": "The Book", "theme": "mind", "chapters": "1-3", "last_post": "2026-12-01"}]
    lenv.lc["active"] = ["reels"]
    assert [l["id"] for l in lanes.planner_view(conn, "demo")["lanes"]] == ["reels"]


def test_youtube_card_uses_own_youtube_history_else_its_default_and_says_so(conn, lenv):
    c = templates.build_card(conn, "demo", Draft(template="youtube.chapter", title="t", why="w", books=["014-x"]))
    assert (c.baseline, c.basis) == (0.3, "no history yet: 0 YouTube posts with a watch ratio, 8 needed; the default baseline 0.3 applies")
    for i in range(8):
        conn.execute("INSERT INTO asset(id,app,kind,tags,status) VALUES(?,?,?,?,?)", (f"y{i}", "demo", "longform", json.dumps({"length_s": 300}), "live"))
        conn.execute("INSERT INTO post(id,app,asset_id,channel,platform_post_id,posted_at,status) VALUES(?,?,?,?,?,?,'posted')", (f"yp{i}", "demo", f"y{i}", "youtube", "1", "2026-11-12T10:00:00Z"))
        db.upsert_metric(conn, "demo", "2026-11-25", "youtube", "views", 50, f"post:yp{i}")
        db.upsert_metric(conn, "demo", "2026-11-25", "youtube", "avg_watch_time_ms", (0.2 + 0.01 * i) * 300000, f"post:yp{i}")
    c = templates.build_card(conn, "demo", Draft(template="youtube.chapter", title="t", why="w", books=["014-x"]))
    assert c.basis == "own results: 8 YouTube posts of 10–900 s, 2026-11-12, median 0.235, top quarter 0.253" and c.baseline == 0.235 and c.target is None
