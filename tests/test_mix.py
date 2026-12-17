import json
import shutil
import sys
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_reels import NOW, asset_rows, env, reel, tags_of  # noqa: F401  (env is a fixture: the fake drive with two books)

import cc
from cc import api, brain, config, db, jobs, llm, missions, mix, parts, reels
from cc.brain import Score, Verdicts
from cc.checks import Booked
from cc.reels import ReelBatch
from cc.web import create_app

BOARD = {"app": "demo", "as_of": "2026-12-07", "numbers": [], "binding": {"key": "x", "why": "x"}, "gates": [], "health": []}
BOOK = "014-x"
FOR_MIX = dict(book=BOOK, chapter=1, fmt="text_hook", channels=["instagram", "tiktok"])


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    st = SimpleNamespace(scoreboard=lambda conn, app: BOARD, metric_ids=lambda conn, app: set(), funnel=lambda conn, app, days=28: {})
    monkeypatch.setitem(sys.modules, "cc.state", st)
    monkeypatch.setattr(cc, "state", st, raising=False)
    monkeypatch.setattr(mix, "state", st)
    monkeypatch.setattr(brain, "snapshot", lambda conn, app: {"app": app})
    monkeypatch.setattr(reels, "_now", lambda: NOW)


def part(conn, kind, text, **tags):
    pid = parts.part_id(kind, text)
    conn.execute("INSERT INTO asset(id,app,kind,title,tags,status,created_at) VALUES(?,?,?,?,?,?,?)",
                 (pid, "demo", "part", text, json.dumps({"part": kind, "text": text, **tags}), "stored", db.iso()))
    return pid


@pytest.fixture
def stored(conn):
    ids = SimpleNamespace(
        openings=[part(conn, "opening", t, book="014") for t in ("A question that stops you.", "A scene from the print shop.", "A promise about work.")],
        endings=[part(conn, "ending", "Start free with a preview"), part(conn, "ending", "Link in bio")],
        story=part(conn, "story", "Chapter 1: Chapter 1 title", book="014", chapter=1))
    conn.execute("UPDATE asset SET id=? WHERE id=?", (parts.part_id("story", "014:ch1"), ids.story))
    ids.story = parts.part_id("story", "014:ch1")
    return ids


def choose(ids, o=3, e=2, **kw):
    return {**FOR_MIX, "openings": ids.openings[:o], "endings": ids.endings[:e], **kw}


def counts(conn):
    return [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("mission", "asset", "job", "spend", "post", "setting")]


def reel_rows(conn):
    return {k: v for k, v in asset_rows(conn).items() if v["kind"] == "reel"}


def critic(monkeypatch, score=9.0, writer=None):
    calls = []

    def call(role, **kw):
        calls.append((role, kw))
        if role == "critic":
            return SimpleNamespace(parsed=Verdicts(scores=[Score(index=0, score=score, reasons=["clear test"])]), cost_usd=0.0)
        if kw.get("prompt_name") == reels.VISION_PROMPT:
            return SimpleNamespace(parsed=reels.Vision(ok=True, problems=[]), cost_usd=0.0)
        return SimpleNamespace(parsed=ReelBatch(reels=writer(json.loads(kw["user_content"]))), cost_usd=0.0)
    monkeypatch.setattr(llm, "call", call)
    return calls


# ---- the plan --------------------------------------------------------------------------------------------------------

def test_every_opening_meets_every_ending_and_each_video_records_its_part_ids(conn, env, stored):
    plan, ctx = mix.videos(conn, "demo", **choose(stored))
    assert len(plan) == 6 and ctx["title"] == "Chapter 1 title"
    assert [(v["opening"]["id"], v["ending"]["id"]) for v in plan] == [(o, e) for o in stored.openings for e in stored.endings]
    assert plan[0]["parts"] == [stored.openings[0], stored.story, stored.endings[0]] and plan[0]["opening"]["text"] == "A question that stops you."
    assert len({tuple(v["parts"]) for v in plan}) == 6


@pytest.mark.parametrize("change, message", [
    ({"book": "018-nope"}, "not in the reels pool"), ({"chapter": 9}, "no chapter 9"), ({"fmt": "clip"}, "draws the opening line"), ({"fmt": "motion"}, "draws the opening line"),
    ({"channels": ["myspace"]}, "unknown channels"), ({"openings": []}, "choose 1 to 6"), ({"endings": ["part_0000000000"]}, "not a stored ending"),
    ({"openings": ["dup", "dup"]}, "choose 1 to 6")])
def test_a_bad_choice_says_why(conn, env, stored, change, message):
    with pytest.raises(ValueError, match=message):
        mix.videos(conn, "demo", **{**choose(stored), **change})


def test_an_ending_cannot_stand_in_for_an_opening(conn, env, stored):
    with pytest.raises(ValueError, match="not a stored opening"):
        mix.videos(conn, "demo", **choose(stored, openings=[stored.endings[0]]))


# ---- the honest schedule ---------------------------------------------------------------------------------------------

def test_one_book_posts_once_per_gap_so_a_big_mix_takes_weeks_and_the_card_pauses_at_the_lane_window(conn, env):
    hard = config.cfg()["limits"]
    s = mix.schedule(conn, "demo", env.cfg, 6, 1, ["instagram", "tiktok"], BOOK, "The Book")
    gaps = [(b - a) for a, b in zip(s["whens"], s["whens"][1:])]
    assert all(g >= timedelta(days=hard["same_book_gap_days"]) for g in gaps) and s["span_days"] >= 5 * hard["same_book_gap_days"]
    assert s["last"] == s["whens"][-1] and "once every 4 days" in s["reason"] and "spread over" in s["reason"]
    assert s["pauses_after"] is not None and "pauses after video" in s["reason"]
    assert 0 < s["fits_in_14_days"] < 6
    small = mix.schedule(conn, "demo", env.cfg, 3, 1, ["instagram", "tiktok"], BOOK, "The Book")
    assert small["pauses_after"] is None and small["fits_in_14_days"] == 3
    one = mix.schedule(conn, "demo", env.cfg, 1, 1, ["instagram"], BOOK, "The Book")
    assert one["reason"].startswith("One video")


def test_the_schedule_counts_what_is_already_booked_and_other_books_only_keep_their_hours(conn, env, monkeypatch):
    first = mix.schedule(conn, "demo", env.cfg, 2, 1, ["instagram"], BOOK, "The Book")["whens"][0]
    monkeypatch.setattr(reels, "_booked", lambda *a: [Booked(first, "instagram", "014")])
    later = mix.schedule(conn, "demo", env.cfg, 2, 1, ["instagram"], BOOK, "The Book")
    assert later["whens"][0] >= first + timedelta(days=4) and "already booked" in later["reason"]
    monkeypatch.setattr(reels, "_booked", lambda *a: [Booked(first, "instagram", "018")])
    assert mix.schedule(conn, "demo", env.cfg, 2, 1, ["instagram"], BOOK, "The Book")["whens"][0] < first + timedelta(days=1)  # only the hours rule applies


# ---- preview changes nothing -----------------------------------------------------------------------------------------

def test_preview_lists_the_videos_the_schedule_the_suggestion_and_the_cost_and_writes_nothing(conn, env, stored, monkeypatch):
    monkeypatch.setattr(llm, "_send", lambda *a, **k: pytest.fail("a model was called"))
    before = counts(conn)
    p = mix.preview(conn, "demo", **choose(stored))
    assert counts(conn) == before
    assert (p["openings"], p["endings"], len(p["videos"]), p["chapter_title"]) == (3, 2, 6, "Chapter 1 title") and p["formats"] == ["promo", "text_hook", "glimpse"]
    assert p["videos"][0]["opening"]["text"] == "A question that stops you." and p["videos"][0]["when"] < p["videos"][5]["when"]
    s = p["schedule"]
    assert s["last"] == p["videos"][5]["when"] and not s["within_14_days"] and 0 < s["suggestion"]["videos"] <= s["fits_in_14_days"]
    assert s["suggestion"]["openings"] <= 3 and s["suggestion"]["endings"] <= 2
    assert p["card"]["days"] == 6 and p["card"]["per_day"] == 1 and p["card"]["review"] == [] and p["card"]["no_free_slot"] is None
    assert p["cost"]["worst_case_usd"] > 0
    small = mix.preview(conn, "demo", **choose(stored, o=1, e=2))["schedule"]
    assert small["within_14_days"] and small["suggestion"] is None


def test_preview_says_when_the_review_or_the_queue_would_stop_the_card(conn, env, stored):
    for i in range(2):
        missions.propose(conn, app="demo", card=reels_card(conn, i))
    p = mix.preview(conn, "demo", **choose(stored))
    assert "reels lane already has 2" in p["card"]["no_free_slot"]


def reels_card(conn, i):
    from cc.missions import Card, Step
    return Card(result=f"filler {i}", lane="reels", why="w", steps=[Step(type="x")])


# ---- making the card -------------------------------------------------------------------------------------------------

def test_make_builds_the_card_with_the_fixed_plan_reviews_and_scores_it(conn, env, stored, monkeypatch):
    calls = critic(monkeypatch, 9.0)
    mid = mix.make(conn, "demo", **choose(stored))
    row = conn.execute("SELECT status, lane, critic, card FROM mission WHERE id=?", (mid,)).fetchone()
    card = json.loads(row["card"])
    assert (row["status"], row["lane"], json.loads(row["critic"])["score"]) == ("waiting", "reels", 9.0) and [c[0] for c in calls] == ["critic"]
    write = card["steps"][0]
    assert write["type"] == "reels.write" and write["input"]["formats"] == ["text_hook"] and len(write["input"]["plan"]) == 6
    assert write["input"]["plan"][0]["ending"] == {"id": stored.endings[0], "text": "Start free with a preview"}
    assert [s["type"] for s in card["steps"]] == ["reels.write", "reels.render", "reels.check", "reels.book", "reels.measure", "reels.result"]
    assert card["checks"] == reels.CHECK_NAMES and card["lock_keys"] == ["reels:tiktok"] and card["decide_on"] > db.iso()[:10]
    assert card["publishes"] == [{"channel": "instagram", "count": 1}, {"channel": "tiktok", "count": 1}] and card["days"] == 6 and card["template"] == "reels.daily"


def test_make_takes_a_slot_and_says_so_when_none_is_free(conn, env, stored, monkeypatch):
    calls = critic(monkeypatch)
    for i in range(2):
        missions.propose(conn, app="demo", card=reels_card(conn, i))
    before = counts(conn)
    with pytest.raises(ValueError, match="No free slot, so no card was made.*reels lane already has 2"):
        mix.make(conn, "demo", **choose(stored))
    assert counts(conn) == before and calls == []


def test_make_keeps_a_card_the_review_or_the_critic_turned_down_as_rejected(conn, env, stored, monkeypatch):
    critic(monkeypatch, 5.0)
    low = mix.make(conn, "demo", **choose(stored))  # a low score does not hold back a card the owner asked for
    assert conn.execute("SELECT status FROM mission WHERE id=?", (low,)).fetchone()[0] == "waiting" and json.loads(conn.execute("SELECT critic FROM mission WHERE id=?", (low,)).fetchone()[0])["asked_by_owner"]
    conn.execute("DELETE FROM mission")
    BOARD["health"] = [{"key": "asc", "ok": False, "detail": ""}]
    try:
        with pytest.raises(ValueError, match="review turned it down.*health check is failing"):
            mix.make(conn, "demo", **choose(stored, o=1))
    finally:
        BOARD["health"] = []
    assert [r["status"] for r in conn.execute("SELECT status FROM mission ORDER BY created_at")] == ["rejected"]


def test_a_mix_too_big_for_one_card_is_refused(conn, env, stored):
    many = [part(conn, "opening", f"Opening {i}", book="014") for i in range(6)]
    ends = [part(conn, "ending", f"Ending {i}") for i in range(6)]
    plan, _ = mix.videos(conn, "demo", **{**FOR_MIX, "openings": many, "endings": ends, "channels": ["instagram"]})
    assert len(plan) == 36
    with pytest.raises(ValueError, match="too many for one card: at most 28"):
        mix.videos(conn, "demo", **{**FOR_MIX, "openings": many, "endings": ends, "channels": ["instagram", "youtube"]})


# ---- the reels lane runs it ------------------------------------------------------------------------------------------

def run_mix(conn, stored, monkeypatch, writer, **kw):
    critic(monkeypatch, 9.0, writer)
    mid = mix.make(conn, "demo", **choose(stored, **kw))
    missions.decide(conn, mid, "yes", missions.card_sig(json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])))
    missions.start(conn, mid)
    return mid


def test_the_writer_writes_only_what_is_left_and_the_stored_wording_is_used_exactly(conn, env, stored, monkeypatch):
    seen = []

    def writer(brief):
        seen.append(brief)
        return [reel(hook=f"The model's own hook {i}", chapter=2, book="018-y", fmt="promo") for i in range(brief["count"])]
    mid = run_mix(conn, stored, monkeypatch, writer, o=2, e=2)
    jobs.run_due(conn, limit=1)
    a = reel_rows(conn)
    row = tags_of(a[f"{mid}-d1-0"])
    assert list(a) == [f"{mid}-d1-0"] and seen[0]["count"] == 1 and seen[0]["fixed"] == [{"chapter": 1, "opening": "A question that stops you.", "ending": "Start free with a preview"}]
    assert seen[0]["books"][0]["slug"] == BOOK and len(seen[0]["books"]) == 1 and list(seen[0]["books"][0]["chapters"]) == ["1"]
    spec = row["spec"]
    assert (spec["hook_text"], spec["book"], spec["chapter"], spec["format"], spec["ending_text"]) == ("A question that stops you.", BOOK, 1, "text_hook", "Start free with a preview")
    assert row["parts"] == [stored.openings[0], stored.story, stored.endings[0]] and spec["on_screen_lines"] == ["Line one", "Line two", "Line three"]
    assert all("start free with a preview" in p["caption"].lower() and p["caption"].endswith("Visuals and narration are AI-generated.") for p in spec["posts"])
    assert "control" not in row["tags"]
    jobs.run_due(conn, limit=1)  # nothing more is due until the next day: the second video is written on day 2
    assert len(reel_rows(conn)) == 1


def test_each_day_writes_its_own_slice_and_the_last_day_may_be_short(conn, env, stored, monkeypatch):
    writer = lambda brief: [reel() for _ in range(brief["count"])]
    mid = run_mix(conn, stored, monkeypatch, writer, o=1, e=2)
    plan = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])["steps"][0]["input"]
    assert plan["per_day"] == 1 and plan["days"] == 2
    for day, ending in ((1, "Start free with a preview"), (2, "Link in bio")):
        jid = jobs.enqueue(conn, "reels.write", plan, app="demo", mission_id=mid, idem_key=f"{mid}:{day}:9:w")
        reels.write(jobs.Ctx(conn, conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone(), plan, False, config.cfg()))
        assert tags_of(reel_rows(conn)[f"{mid}-d{day}-0"])["spec"]["ending_text"] == ending


def test_a_writer_that_returns_too_few_reels_stops_the_card_instead_of_guessing(conn, env, stored, monkeypatch):
    mid = run_mix(conn, stored, monkeypatch, lambda brief: [])
    with pytest.raises(ValueError, match="0 reels for 1 planned"):
        reels.write(jobs.Ctx(conn, {"mission_id": mid, "app": "demo", "idem_key": f"{mid}:1:0:w"}, {**json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])["steps"][0]["input"]}, False, config.cfg()))


def test_the_ending_is_drawn_in_the_video_and_makes_the_cut_different_from_its_sibling(conn, env, stored):
    spec = {"book": BOOK, "chapter": 1, "format": "text_hook", "hook_text": "Same opening", "on_screen_lines": ["a", "b"], "ending_text": "Link in bio"}
    cut = reels._cut_spec(env.cfg, reels.book_info(env.cfg, BOOK), spec, env.tmp / "out.mp4")
    last = cut["overlays"][-1]
    assert last["text"] == "Link in bio" and last["end"] <= cut["duration"] and last["start"] > cut["overlays"][0]["end"]
    plain = reels._cut_spec(env.cfg, reels.book_info(env.cfg, BOOK), {k: v for k, v in spec.items() if k != "ending_text"}, env.tmp / "out.mp4")
    assert len(plain["overlays"]) == len(cut["overlays"]) - 1
    from cc import checks
    assert checks.cut_key(spec) != checks.cut_key({**spec, "ending_text": "Start free with a preview"}) and checks.cut_key(plain_spec := {k: v for k, v in spec.items() if k != "ending_text"}) == checks.cut_key(plain_spec)


def test_a_posted_mix_video_shows_up_in_each_parts_results(conn, env, stored):
    conn.execute("INSERT INTO asset(id,app,kind,tags,status,created_at) VALUES('a1','demo','reel',?,'booked',?)",
                 (json.dumps({"spec": {"book": BOOK, "hook_text": "x", "format": "text_hook"}, "parts": [stored.openings[0], stored.story, stored.endings[1]]}), db.iso()))
    conn.execute("INSERT INTO post(id,app,asset_id,channel,scheduled_at,posted_at,status) VALUES('p1','demo','a1','instagram',?,?,'posted')", (db.iso(), db.iso()))
    db.upsert_metric(conn, "demo", db.iso()[:10], "meta", "views", 90, "post:p1")
    got = {r["part_id"]: r["median_views"] for r in conn.execute("SELECT part_id, median_views FROM part_result WHERE channel='instagram'")}
    assert got == {stored.openings[0]: 90, stored.story: 90, stored.endings[1]: 90}


# ---- routes ----------------------------------------------------------------------------------------------------------

@pytest.fixture
def web(conn, env, stored, monkeypatch):
    port = config.cfg()["port"]
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{port}")
    return client, (config.db_path().parent / "web.token").read_text().strip(), {"X-CC-Token": (config.db_path().parent / "web.token").read_text().strip(), "Origin": f"http://127.0.0.1:{port}"}


def query(ids, **kw):
    return {"book": BOOK, "chapter": 1, "openings": ",".join(ids.openings), "endings": ",".join(ids.endings), "format": "text_hook", "channels": "instagram,tiktok", **kw}


def test_the_preview_is_a_get_that_changes_nothing_and_needs_no_token(web, conn, stored):
    client, token, headers = web
    before = counts(conn)
    r = client.get("/api/v1/mix/preview", params=query(stored))
    assert r.status_code == 200 and len(r.json()["videos"]) == 6 and r.json()["cost"]["worst_case_usd"] > 0 and counts(conn) == before
    assert client.post("/api/v1/mix/preview", params=query(stored), headers=headers).status_code == 405
    assert token not in r.text


@pytest.mark.parametrize("change", [{"book": "../x"}, {"chapter": 0}, {"openings": "part_xyz"}, {"endings": ",".join(["part_0123456789"] * 7)}, {"format": "Clip!"}, {"channels": "a b"}])
def test_the_preview_refuses_a_malformed_query(web, stored, change):
    assert web[0].get("/api/v1/mix/preview", params=query(stored, **change)).status_code == 422


def test_the_preview_explains_a_bad_choice_in_words(web, stored):
    r = web[0].get("/api/v1/mix/preview", params=query(stored, format="clip"))
    assert r.status_code == 409 and "draws the opening line" in r.json()["detail"]


def body(ids, **kw):
    return {"app": "demo", "book": BOOK, "chapter": 1, "openings": ids.openings, "endings": ids.endings, "format": "text_hook", "channels": ["instagram", "tiktok"], **kw}


def test_making_a_mix_needs_the_engines_token_and_host(web, conn, stored, monkeypatch):
    client, token, headers = web
    critic(monkeypatch)
    before = counts(conn)
    assert client.post("/api/mix", json=body(stored)).status_code == 403
    assert client.post("/api/mix", json=body(stored), headers={"X-CC-Token": "wrong"}).status_code == 403
    assert client.post("/api/mix", json=body(stored), headers={**headers, "Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/mix", json=body(stored), headers={**headers, "Host": "evil.example"}).status_code == 403
    assert counts(conn) == before
    r = client.post("/api/mix", json=body(stored), headers=headers)
    assert r.status_code == 200 and r.json()["ok"] and r.json()["status"] == "waiting" and counts(conn)[0] == before[0] + 1
    assert conn.execute("SELECT status FROM mission WHERE id=?", (r.json()["id"],)).fetchone()[0] == "waiting"


@pytest.mark.parametrize("change", [{"book": "x"}, {"chapter": 100}, {"openings": []}, {"openings": ["part_zzzzzzzzzz"]}, {"endings": ["part_0123456789"] * 7}, {"format": "A"}, {"app": "nope"}])
def test_making_a_mix_validates_the_body(web, stored, change):
    client, _, headers = web
    assert client.post("/api/mix", json=body(stored, **change), headers=headers).status_code in (404, 422)


def test_making_a_mix_reports_a_full_queue_and_a_low_score_like_promote(web, conn, stored, monkeypatch):
    client, _, headers = web
    critic(monkeypatch, 4.0)
    r = client.post("/api/mix", json=body(stored), headers=headers)
    assert r.status_code == 200 and r.json()["critic"] == {"score": 4.0, "pass_mark": 8.0} and r.json()["status"] == "waiting"
    conn.execute("DELETE FROM mission")
    for i in range(2):
        missions.propose(conn, app="demo", card=reels_card(conn, i))
    r = client.post("/api/mix", json=body(stored), headers=headers)
    assert r.status_code == 409 and r.json()["detail"].startswith("No free slot")


# ---- one text layer, and no repeated ending --------------------------------------------------------------------------

def make_clean(env, book=BOOK):
    post = env.tmp / "stories" / book / "film/03-post"
    for n in (1, 2, 3):
        shutil.copyfile(post / f"chapter-0{n}-v1.mp4", post / f"chapter-0{n}-v1-clean.mp4")


def test_promo_and_text_hook_start_from_the_clean_master_and_draw_their_own_lines(conn, env):
    make_clean(env)
    info = reels.book_info(env.cfg, BOOK)
    for fmt in ("text_hook", "promo"):
        spec = {"book": BOOK, "chapter": 1, "format": fmt, "hook_text": "Opening", "on_screen_lines": ["a", "b", "c"], "ending_text": "Link in bio"}
        cut = reels._cut_spec(env.cfg, info, spec, env.tmp / "out.mp4")
        assert all(s["master"].endswith("-clean.mp4") for s in cut["segments"]) and reels.lines_drawn(info, spec)
        assert {"a", "b", "c"} <= {o["text"] for o in cut["overlays"]} and cut["overlays"][-1]["text"] == "Link in bio"


def test_without_a_clean_master_no_lines_go_over_the_burned_in_captions_and_the_render_says_so(conn, env, stored, monkeypatch):
    info = reels.book_info(env.cfg, BOOK)
    spec = {"book": BOOK, "chapter": 1, "format": "text_hook", "hook_text": "Opening", "on_screen_lines": ["a", "b", "c"], "ending_text": "Link in bio"}
    cut = reels._cut_spec(env.cfg, info, spec, env.tmp / "out.mp4")
    assert not reels.lines_drawn(info, spec) and [o["text"] for o in cut["overlays"]] == ["Opening", "Link in bio"] and not cut["segments"][0]["master"].endswith("-clean.mp4")
    writer = lambda brief: [reel() for _ in range(brief["count"])]
    mid = run_mix(conn, stored, monkeypatch, writer, o=1, e=1)
    jobs.run_due(conn, limit=1)
    monkeypatch.setattr(reels, "_run", lambda cmd, cwd=None: shutil.copyfile(env.tmp / "sample.mp4", json.loads(open(cmd[2]).read())["out"]) and "")
    out = reels.render(jobs.Ctx(conn, conn.execute("SELECT * FROM job WHERE mission_id=? AND type='reels.render'", (mid,)).fetchone(), {}, False, config.cfg()))
    assert "no clean master" in out["rendered"][0]["note"] and tags_of(reel_rows(conn)[f"{mid}-d1-0"])["lines_drawn"] is False


def test_the_vision_check_is_told_what_the_format_really_draws(conn, env, monkeypatch):
    seen = []
    monkeypatch.setattr(reels, "_frames", lambda video: [("image/jpeg", b"x")] * 4)
    monkeypatch.setattr(llm, "call", lambda role, **kw: seen.append(json.loads(kw["user_content"])["format_shows"]) or SimpleNamespace(parsed=reels.Vision(ok=True, problems=[])))
    spec = {"book": BOOK, "format": "text_hook", "hook_text": "x", "ending_text": "Link in bio"}
    reels._vision(conn, "demo", "m", None, {**spec, "lines_drawn": True})
    reels._vision(conn, "demo", "m", None, {**spec, "lines_drawn": False})
    assert "no other captions" in seen[0] and "on-screen lines at the top" in seen[0] and "closing line “Link in bio”" in seen[0]
    assert "burned-in captions" in seen[1] and "on-screen lines" not in seen[1]


def test_an_ending_the_caption_already_has_is_not_added_again(conn, env, stored, monkeypatch):
    def writer(brief):
        r = reel()
        r.posts[0].caption = "A chapter about work. START  free with a preview!"
        r.posts[1].caption = "A chapter about work. Link in bio."
        return [r]
    mid = run_mix(conn, stored, monkeypatch, writer, o=1, e=1)
    jobs.run_due(conn, limit=1)
    caps = reels.captions(tags_of(reel_rows(conn)[f"{mid}-d1-0"])["spec"])
    assert caps["instagram"].count("preview") == 1 and caps["tiktok"].lower().count("start free with a preview") == 1 and caps["instagram"].startswith("A chapter about work. START  free")


def test_the_vision_check_is_given_the_approved_phrases_the_claims_scan_uses(conn, env, monkeypatch):
    seen = []
    monkeypatch.setattr(reels, "_frames", lambda video: [("image/jpeg", b"x")] * 4)
    monkeypatch.setattr(llm, "call", lambda role, **kw: seen.append(json.loads(kw["user_content"])) or SimpleNamespace(parsed=reels.Vision(ok=True, problems=[])))
    db.set_fact(conn, "demo", "claim", "ships in every language", True, db.iso(), "owner")
    spec = {"book": BOOK, "format": "text_hook", "hook_text": "x", "ending_text": "Start free with a preview"}
    assert reels._vision(conn, "demo", "m", None, spec) == []
    assert seen[0]["approved_phrases"] == ["start free with a preview", "link in bio", "ships in every language"]
    env.cfg["allowed_claims"] = []
    conn.execute("UPDATE fact SET valid_to=? WHERE subject='claim'", (db.iso(),))
    reels._vision(conn, "demo", "m", None, spec)
    assert "approved_phrases" not in seen[1]


# ---- the sheet and the pipeline of a mix card --------------------------------------------------------------------------

def test_a_waiting_mix_card_has_a_sheet_of_its_own_film_cut_and_no_pipeline(conn, env, stored, monkeypatch):
    critic(monkeypatch, 9.0)
    mix.make(conn, "demo", **choose(stored, o=1, e=2))
    card = api.queue(conn, "demo")["waiting"][0]
    sheet = card["sheet"]
    assert card["pipeline"] is None and sheet["source"] is None and sheet["made"]["note"] is None and sheet["made"]["route"] == "own_film"
    assert (sheet["ours"]["format"], sheet["ours"]["chapter"], sheet["ours"]["seconds"], sheet["ours"]["opening"], sheet["ours"]["closing"]) == ("text_hook", None, "10 to 45", "A question that stops you.", "Start free with a preview")
    assert [(v["n"], v["chapter"], v["chapter_title"], v["opening"]) for v in sheet["ours"]["videos"]] == [(1, 1, "Chapter 1 title", "A question that stops you."), (2, 1, "Chapter 1 title", "A question that stops you.")]
    assert sheet["ours"]["videos"][0]["when"] == sheet["posting"]["when"] and sheet["ours"]["videos"][1]["when"] > sheet["ours"]["videos"][0]["when"]
    assert sheet["posting"]["channels"] == ["instagram", "tiktok"] and sheet["posting"]["when"].endswith("Z") and sheet["music"] == "Bed, from our own library"


@pytest.mark.parametrize("fmt, clean, ats, said", [
    ("glimpse", True, ["0 to 3 s", "3 s on", "last 2.6 to 0.4 s", "throughout"], ["4 fast cuts", "5 to 8 s", "book's title near the top"]),
    ("glimpse", False, ["0 to 3 s", "2.5 s on", "last 2.6 to 0.4 s", "throughout"], ["published film", "5 to 8 s", "captions of its own"]),
    ("promo", True, ["0 to 3 s", "2.5 s on", "last 2.6 to 0.4 s", "throughout"], ["3 excerpts of 7 s or a little more", "chapters 1, 2, 3", "of each excerpt"]),
    ("text_hook", False, ["0 to 3 s", "2.5 s to the end", "last 2.6 to 0.4 s", "throughout"], ["18 s or a little more", "captions of its own"])])
def test_the_beats_follow_what_each_format_really_draws(conn, env, stored, monkeypatch, fmt, clean, ats, said):
    critic(monkeypatch, 9.0)
    monkeypatch.setattr(reels, "lines_drawn", lambda info, spec: clean)  # whether the book's films have clean masters
    mix.make(conn, "demo", **choose(stored, o=1, e=1, fmt=fmt))
    ours = api.queue(conn, "demo")["waiting"][0]["sheet"]["ours"]
    assert ours["format"] == fmt and [b["at"] for b in ours["beats"]] == ats
    text = " ".join(b["what"] for b in ours["beats"])
    assert all(x in text for x in said), text


def test_a_started_card_shows_its_steps_and_each_reel_in_its_own_stage(conn, env, stored, monkeypatch):
    mid = run_mix(conn, stored, monkeypatch, lambda brief: [reel() for _ in range(brief["count"])], o=1, e=2)
    jobs.run_due(conn, limit=1)  # the write step, day 1 of 2
    running = api.queue(conn, "demo")["paused"][0]  # the lane's first card waits for a look at its first video: paused, not stuck
    steps = running["pipeline"]["steps"]
    assert [s["type"] for s in steps] == [s["type"] for s in running["steps"]] and steps[0]["state"] == "done" and steps[0]["note"] == "day 1 of 2, 1 written" and steps[0]["at"]
    assert [s["state"] for s in steps[1:4]] == ["waiting"] * 3 and steps[3]["note"] == "day 1 of 2, waiting for preview" and [s["state"] for s in steps[4:]] == ["todo", "todo"]
    (one,) = running["pipeline"]["reels"]
    assert (one["id"], one["hook"], one["book"], one["format"], one["stage"], one["poster"], one["checks"], one["booked"], one["posts"]) == (f"{mid}-d1-0", "A question that stops you.", "014", "text_hook", "written", False, [], [], [])
    conn.execute("UPDATE asset SET status='checked' WHERE id=?", (f"{mid}-d1-0",))
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,title,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?)",
                 (f"{mid}-d1-1", "demo", "reel", mid, "Second", json.dumps({"spec": {"book": BOOK, "format": "text_hook", "hook_text": "Second"}}), "rendered", db.iso()))
    got = {r["id"]: r for r in api.queue(conn, "demo")["paused"][0]["pipeline"]["reels"]}
    assert [got[k]["stage"] for k in sorted(got)] == ["checked", "made"] and got[f"{mid}-d1-0"]["checks"][0]["name"] == "Length"
    conn.execute("INSERT INTO post(id,app,asset_id,channel,status,scheduled_at) VALUES('p1','demo',?,?,?,?)", (f"{mid}-d1-0", "instagram", "scheduled", "2026-12-09T13:00:00Z"))
    first = api.queue(conn, "demo")["paused"][0]["pipeline"]["reels"][0]
    assert first["stage"] == "booked" and first["booked"] == [{"channel": "instagram", "when": "2026-12-09T13:00:00Z"}]
    conn.execute("UPDATE post SET status='posted', url='https://example.com/p1', posted_at='2026-12-09T13:00:00Z' WHERE id='p1'")
    first = api.queue(conn, "demo")["paused"][0]["pipeline"]["reels"][0]
    assert first["stage"] == "posted" and first["posts"] == [{"channel": "instagram", "url": "https://example.com/p1", "views": None, "watch_ratio": None}]


def test_a_failed_step_says_why_in_a_few_plain_words_without_a_stack_trace(conn, env, stored, monkeypatch):
    mid = run_mix(conn, stored, monkeypatch, lambda brief: [], o=1, e=1)
    conn.execute("UPDATE job SET status='failed', error=? WHERE mission_id=? AND seq=0", ("ValueError: the writer returned 0 reels for 1 planned videos\nTraceback (most recent call last):\n  File x", mid))
    conn.execute("UPDATE job SET status='running' WHERE mission_id=? AND seq=1", (mid,))
    steps = api.queue(conn, "demo")["paused"][0]["pipeline"]["steps"]
    assert (steps[0]["state"], steps[0]["note"]) == ("failed", "the writer returned 0 reels for 1 planned videos") and steps[1]["state"] == "running"
    assert api._pipeline(conn, {"id": mid, "status": "rejected", "card": {}}) is None
