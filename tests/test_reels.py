from workflow_fixtures import final_handler
import copy
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from test_checks import ET, HARD, make_png, make_video, scanner

from cc import checks, config, db, hydrate, jobs, llm, missions, posts, reels, templates
from cc.checks import Booked
from cc.reels import Post, Reel, ReelBatch, Tags

NOW = datetime(2026, 12, 7, 13, 0, tzinfo=timezone.utc)  # Monday 08:00 ET


def reel(book="014-x", ch=1, fmt="promo", hook="Work hard where people can see.", **kw) -> Reel:
    return Reel(**{**dict(book=book, chapter=ch, format=fmt, theme="mind", hook_text=hook, on_screen_lines=["Line one", "Line two", "Line three"],
                          posts=[Post(channel="instagram", caption=f"{hook} Try it in Demo.", title=""), Post(channel="tiktok", caption=f"{hook} A chapter, as a film.", title=hook)],
                          tags=Tags(hook_type="tension", pacing="fast", topic="work", length_s=20)), **kw})


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A fake drive: two books with films and posters, a store with a week slate, a music library, a stub claims scanner."""
    cfg = yaml.safe_load((config.ROOT / "apps/demo.reels.yaml").read_text())
    stories, store, lib = tmp_path / "stories", tmp_path / "store", tmp_path / "sounds"
    lib.mkdir()
    (tmp_path / "INDEX.csv").write_text("file,tags,kind\nsounds/bed.mp3,calm,music\n")
    (lib / "bed.mp3").write_bytes(b"x")
    sample = make_video(tmp_path / "sample.mp4", 25)
    for slug in ("014-x", "018-y"):
        b = stories / slug
        (b / "posters/3x4").mkdir(parents=True)
        make_png(b / "posters/3x4/x-poster-9x16-v2-3x4.png")
        make_png(b / "posters/x-poster-9x16-v2.png")
        (b / "film/03-post").mkdir(parents=True)
        (b / "book.json").write_text(json.dumps({"category": "Mind & Relationships"}))
        for n in (1, 2, 3):
            (b / f"film/03-post/published-ch0{n}.json").write_text(json.dumps({"film": f"chapter-0{n}-v1.mp4", "title": f"Chapter {n} title"}))
            shutil.copyfile(sample, b / f"film/03-post/chapter-0{n}-v1.mp4")
            (b / f"film/03-post/chapter-0{n}-v1.vtt").write_text("WEBVTT\n\n" + "\n\n".join(f"00:00:{3 * i:02d}.000 --> 00:00:{3 * i + 3:02d}.000\ncue {i}" for i in range(8)))
    (tmp_path / "tools").mkdir()
    cfg.update(stories=str(stories), store_root=str(store), render_dir=str(tmp_path / "render"), claims_scan=scanner(tmp_path),
               music={"folder": str(lib), "index": str(tmp_path / "INDEX.csv")}, books=[{"slug": s, "music": "bed.mp3"} for s in ("014-x", "018-y")])
    cfg["tools"]["motion"] = str(tmp_path / "tools" / "motion_short.py")
    monkeypatch.setattr(reels, "rcfg", lambda app: cfg)
    monkeypatch.setattr(reels, "_now", lambda: NOW)
    ran: list[list[str]] = []

    def fake_run(cmd, cwd=None, timeout=None):
        """Stands in for the renderers, ffmpeg and node: records the command and makes the file it would make."""
        ran.append(cmd)
        if cmd[0] == "node":
            week, ids = Path(cmd[3]), cmd[-1].split(",")
            f = week / "receipt.json"
            got = json.loads(f.read_text()) if f.exists() else {"uploads": {}, "posts": {}}
            got["posts"].update({i: {"channels": ["tiktok"]} for i in ids})
            f.write_text(json.dumps(got))
        elif cmd[0] == "ffmpeg":
            Path(cmd[-1]).parent.mkdir(parents=True, exist_ok=True)
            Path(cmd[-1]).write_bytes(b"jpg")
        elif "motion_short.py" in str(cmd[1]):
            if len(cmd) > 2 and cmd[2] == "voice":
                data = json.loads(Path(cmd[3]).read_text())
                audio = Path(data["project"]) / "assets" / "audio"
                audio.mkdir(parents=True, exist_ok=True)
                (audio / "vo.words.json").write_text(json.dumps({"text": "hello there"}))
            return ""
        elif cmd[0] == "npx":
            dest = Path(cmd[cmd.index("--output") + 1])
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(sample, dest)
            return ""
        elif cmd[1].endswith("chapter_reel.py"):
            Path(cmd[3], "clip").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(sample, Path(cmd[3]) / "chapter-1-reel.mp4")
            (Path(cmd[3]) / "captions.ass").write_text("Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,A quiet line\n")
        else:
            shutil.copyfile(sample, json.loads(Path(cmd[2]).read_text())["out"])
        return ""
    monkeypatch.setattr(reels, "_run", fake_run)
    return SimpleNamespace(cfg=cfg, ran=ran, store=store, tmp=tmp_path)



def batch_llm(monkeypatch, reels_: list[Reel]):
    calls = []

    def call(role, **kw):
        calls.append((role, kw))
        if kw.get("prompt_name") == reels.VISION_PROMPT:
            return SimpleNamespace(parsed=reels.Vision(ok=True, problems=[]), cost_usd=0.0)
        return SimpleNamespace(parsed=ReelBatch(reels=copy.deepcopy(reels_)), cost_usd=0.0)
    monkeypatch.setattr(llm, "call", call)
    return calls


def mission(conn, per_day=2, **kw) -> str:
    d = templates.Draft(template="reels.daily", title="r", why="w", channels=["instagram", "tiktok"], per_day=per_day, theme="mind", **kw)
    card = templates.build_card(conn, "demo", d)
    mid = missions.propose(conn, app="demo", card=card)
    missions.decide(conn, mid, "yes", missions.card_sig(card.model_dump()))
    missions.start(conn, mid)
    return mid


def asset_rows(conn):
    return {r["id"]: r for r in conn.execute("SELECT * FROM asset ORDER BY id")}


def tags_of(row) -> dict:
    return json.loads(row["tags"])


def call(conn, handler, mid, input=None, dry=False, key=None):
    jid = jobs.enqueue(conn, "x", input or {}, app="demo", mission_id=mid, idem_key=key or f"{mid}:1:9:{handler.__name__}", dry_run=dry)
    return handler(jobs.Ctx(conn, conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone(), input or {}, dry, config.cfg()))


# ---- write ------------------------------------------------------------------------------------------------------------

def test_write_stores_one_asset_per_reel_and_dresses_captions(conn, env, monkeypatch):
    calls = batch_llm(monkeypatch, [reel(), reel(book="018-y", fmt="text_hook", hook="Stop trying to look talented.")])
    mid = mission(conn)
    jobs.run_due(conn, limit=1)
    a = asset_rows(conn)
    assert list(a) == [f"{mid}-d1-0", f"{mid}-d1-1"] and {r["status"] for r in a.values()} == {"written"} and a[f"{mid}-d1-0"]["kind"] == "reel"
    spec = tags_of(a[f"{mid}-d1-0"])["spec"]
    assert reels.captions(spec)["instagram"].endswith("Visuals and narration are AI-generated.")  # code added the AI line
    role, kw = calls[0]
    brief = json.loads(kw["user_content"])
    assert role == "worker" and kw["prompt_name"] == reels.PROMPT and kw["schema"] is ReelBatch
    assert brief["count"] == 2 and {b["slug"] for b in brief["books"]} == {"014-x", "018-y"} and brief["allowed_claims"] and brief["mix"]["new"] == 2
    assert brief["books"][0]["chapters"] == {"1": "Chapter 1 title", "2": "Chapter 2 title", "3": "Chapter 3 title"}


def test_a_channel_with_a_link_gets_its_own_tagged_link_instead_of_link_in_bio(env):
    cfg, ai, aid = env.cfg, env.cfg["ai_line"], "asset-1"
    fb_code, yt_code = reels.link_code(aid, "facebook"), reels.link_code(aid, "youtube")
    fb = reels.dress_caption(cfg, "facebook", "Three Stoic ideas. Start free with a preview. Link in bio. #philosophy", None, aid)
    assert "bio" not in fb.lower() and fb.endswith("\n\nTry Demo: " + reels.link_for(cfg, "facebook", None, aid))
    assert f"ct=fb-{fb_code}" in fb and "utm_source=facebook" in fb and "utm_campaign=social-facebook-video" in fb
    assert fb.startswith(f"Three Stoic ideas. Start free with a preview. #philosophy {ai}")
    assert len(f"fb-{fb_code}") <= 30 and reels.link_code(aid, "facebook") == fb_code  # a retry keeps the code; the token fits Apple's limit
    assert "link" not in reels.dress_caption(cfg, "facebook", "Start free, link in the bio.", None, aid).split("\n\n")[0].lower()
    book = reels.dress_caption(cfg, "youtube", "One idea.", "mindset", aid)
    assert book.endswith(f"Watch the full book in the Demo app: https://www.demo.ai/watch/mindset?ct=yt-{yt_code}&utm_source=youtube&utm_medium=social&utm_campaign=video")
    assert reels.dress_caption(cfg, "youtube", book, "mindset", aid) == book  # dressing twice adds nothing
    ig = reels.dress_caption(cfg, "instagram", "Start free with a preview, link in bio.")
    assert ig == f"Start free with a preview, link in bio. {ai}"  # no clickable link on Instagram: the bio stays the way in
    assert not any(checks.caption_ok(ch, t, None if ch != "youtube" else "A title", ai, cfg["domains"], cfg["banned"]) for ch, t in (("facebook", fb), ("youtube", book)))
    assert reels.no_book_gap(cfg, ["instagram", "facebook"]) is None
    cfg["links"]["facebook"].pop("app")
    assert reels.no_book_gap(cfg, ["instagram", "facebook"]) == "A reel with no book links to the app: set `links.facebook.app` in the workspace's reels settings first."


def test_write_is_resumable_and_dry_run_calls_nothing(conn, env, monkeypatch):
    calls = batch_llm(monkeypatch, [reel(), reel(book="018-y", hook="Another.")])
    mid = mission(conn)
    out = call(conn, reels.write, mid, {"books": ["014-x"], "formats": ["promo"], "channels": ["instagram", "tiktok"], "per_day": 2}, dry=True)
    assert out["would_call"] == reels.PROMPT and calls == [] and asset_rows(conn) == {}
    jobs.run_due(conn, limit=1)
    assert len(calls) == 1 and len(asset_rows(conn)) == 2
    assert call(conn, reels.write, mid, {"books": ["014-x", "018-y"], "formats": ["promo"], "channels": ["instagram"], "per_day": 2}, key="again:1:0:w")["note"]
    assert len(calls) == 1  # the day already has its reels: no second call


def test_write_refuses_a_reel_outside_the_brief(conn, env, monkeypatch):
    batch_llm(monkeypatch, [reel(book="999-nope")])
    mid = mission(conn, per_day=1)
    with pytest.raises(ValueError, match="outside the brief"):
        call(conn, reels.write, mid, {"books": ["014-x"], "formats": ["promo"], "channels": ["instagram", "tiktok"], "per_day": 1})


# ---- render -----------------------------------------------------------------------------------------------------------

def test_render_runs_the_right_tool_per_format_and_builds_the_cut_specs(conn, env, monkeypatch):
    batch_llm(monkeypatch, [reel(fmt="clip", ch=3, hook="Clip hook."), reel(fmt="promo", hook="Promo hook."),
                            reel(book="018-y", fmt="text_hook", hook="Text hook for the poster.")])
    mid = mission(conn, per_day=3)
    jobs.run_due(conn, limit=2)
    a = asset_rows(conn)
    assert {r["status"] for r in a.values()} == {"rendered"}
    clip, promo, hook = (tags_of(a[f"{mid}-d1-{i}"]) for i in range(3))
    assert clip["spec"]["chapter"] == 1  # the chapter reel tool makes chapter 1
    tools = [(Path(c[1]).name, c[2] if len(c) > 2 else None) for c in env.ran if c[0] == "python3"]
    assert [t[0] for t in tools] == ["chapter_reel.py", "promo_cut.py", "promo_cut.py"]
    stage = Path(env.cfg["render_dir"]) / mid / f"{mid}-d1-0/book"
    assert (stage / "film/03-post/chapter-01.mp4").is_symlink() and json.loads((stage / "film/03-post/published.json").read_text()) == {"title": "Chapter 1 title"}
    spec = json.loads((Path(env.cfg["render_dir"]) / mid / f"{mid}-d1-2/spec.json").read_text())
    assert spec["poster"].endswith("x-poster-9x16-v2.png") and spec["poster_secs"] == 2.5 and spec["music"]["file"] == str(Path(env.cfg["music"]["folder"]) / "bed.mp3")
    assert len(spec["segments"]) == 1 and spec["duration"] == spec["segments"][0]["b"] - spec["segments"][0]["a"] and spec["segments"][0]["a"] % 3 == 0  # whole cues
    assert spec["overlays"][0]["text"].replace("\n", " ") == "Text hook for the poster." and spec["overlays"][0]["size"] >= 80
    promo_spec = json.loads((Path(env.cfg["render_dir"]) / mid / f"{mid}-d1-1/spec.json").read_text())
    assert len(promo_spec["segments"]) == 3 and len({s["master"] for s in promo_spec["segments"]}) == 3  # three different chapters
    assert all(t["length_s"] > 20 and len(t["sha"]) == 64 for t in (clip, promo, hook)) and a[f"{mid}-d1-1"]["path"].endswith(f"{mid}-d1-1.mp4")


def test_render_holds_a_file_that_fails_ffprobe_and_dry_run_only_reports(conn, env, monkeypatch):
    batch_llm(monkeypatch, [reel(hook="Short hook.")])
    mid = mission(conn, per_day=1)
    call(conn, reels.write, mid, {"books": ["014-x"], "formats": ["promo"], "channels": ["instagram", "tiktok"], "per_day": 1}, key=f"{mid}:1:0:reels.write")
    out = call(conn, reels.render, mid, dry=True, key=f"{mid}:1:1:reels.render")
    assert out["rendered"][0]["would_run"][1].endswith("promo_cut.py") and not env.ran and next(iter(asset_rows(conn).values()))["status"] == "written"
    env.cfg["formats"]["promo"].update(min_s=60, max_s=90)  # the sample is 25 s: out of range
    call(conn, reels.render, mid, key=f"{mid}:1:2:reels.render")
    row = next(iter(asset_rows(conn).values()))
    assert row["status"] == "held" and "length" in tags_of(row)["reasons"][0]


# ---- check ------------------------------------------------------------------------------------------------------------

def test_check_passes_good_reels_and_holds_the_failing_one_with_its_reasons(conn, env, monkeypatch):
    batch_llm(monkeypatch, [reel(hook="A good hook."), reel(book="018-y", hook="Bad SCANHIT claim.")])
    mid = mission(conn)
    jobs.run_due(conn, limit=3)
    a = asset_rows(conn)
    assert a[f"{mid}-d1-0"]["status"] == "checked" and a[f"{mid}-d1-1"]["status"] == "held"
    assert "claim" in tags_of(a[f"{mid}-d1-1"])["reasons"][0] and tags_of(a[f"{mid}-d1-0"])["reasons"] == []


def test_check_pauses_the_mission_when_every_reel_is_held(conn, env, monkeypatch):
    batch_llm(monkeypatch, [reel(hook="SCANHIT one."), reel(book="018-y", hook="SCANHIT two.")])
    mid = mission(conn)
    jobs.run_due(conn, limit=3)
    m = conn.execute("SELECT status, pause_reason FROM mission WHERE id=?", (mid,)).fetchone()
    assert m["status"] == "paused" and m["pause_reason"].startswith("no reel passed its checks")


def test_check_holds_a_cut_that_was_posted_before(conn, env, monkeypatch):
    batch_llm(monkeypatch, [reel(hook="Same hook.")])
    mid = mission(conn, per_day=1)
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES('old','demo','reel','m0',?,'posted')",
                 (json.dumps({"spec": reel(hook="Same hook.").model_dump(), "sha": "zzz"}),))
    jobs.run_due(conn, limit=3)
    row = asset_rows(conn)[f"{mid}-d1-0"]
    assert row["status"] == "held" and "same cut as old" in tags_of(row)["reasons"][0]


def test_a_retry_checks_the_held_reels_again_so_a_fixed_one_can_pass(conn, env, monkeypatch):
    batch_llm(monkeypatch, [reel(hook="A good hook."), reel(book="018-y", hook="Bad SCANHIT claim.")])
    mid = mission(conn)
    jobs.run_due(conn, limit=3)
    held = f"{mid}-d1-1"
    assert asset_rows(conn)[held]["status"] == "held"
    monkeypatch.setattr(reels, "_check_asset", lambda *a, **k: [])  # the fault is fixed
    out = call(conn, reels.check, mid, key=f"{mid}:1:9:retry")
    assert held in out["passed"] and asset_rows(conn)[held]["status"] == "checked"


# ---- slots and booking -----------------------------------------------------------------------------------------------

def test_pick_slot_takes_the_next_free_slot_against_the_existing_slate(env):
    cfg, tt = env.cfg, ["instagram", "tiktok"]
    booked = [Booked(datetime(2026, 12, 7, 9, tzinfo=ET), "instagram", "019"), Booked(datetime(2026, 12, 7, 13, tzinfo=ET), "tiktok", "018")]
    assert reels.pick_slot([], cfg, tt, "014-x", HARD, NOW) == datetime(2026, 12, 7, 9, tzinfo=ET)
    assert reels.pick_slot(booked, cfg, tt, "014-x", HARD, NOW) == datetime(2026, 12, 7, 19, tzinfo=ET)  # 09:00 and 13:00 are taken
    assert reels.pick_slot([*booked, Booked(datetime(2026, 12, 7, 19, tzinfo=ET), "tiktok", "014")], cfg, tt, "014-x", HARD, NOW) \
        == datetime(2026, 12, 11, 19, tzinfo=ET)  # the same book waits four days
    both = [*booked, Booked(datetime(2026, 12, 7, 9, tzinfo=ET), "tiktok", "019")]
    assert reels.pick_slot(both, cfg, ["youtube", "tiktok"], "014-x", HARD, NOW) == datetime(2026, 12, 8, 9, tzinfo=ET)  # no 19:00 for YouTube (after noon PT)
    with pytest.raises(jobs.PauseMission):
        reels.pick_slot([Booked(datetime(2026, 12, 7, 9, tzinfo=ET) + timedelta(days=d, hours=h), "instagram", "x") for d in range(16) for h in (0, 4, 10)],
                        cfg, ["instagram"], "014-x", HARD, NOW)


def checked_mission(conn, env, monkeypatch, n=2):
    batch_llm(monkeypatch, [reel(hook="First hook."), reel(book="018-y", fmt="text_hook", hook="Second hook.")][:n])
    mid = mission(conn, per_day=n)
    jobs.run_due(conn, limit=3)
    assert {r["status"] for r in asset_rows(conn).values()} == {"checked"}
    return mid


def week_file(env) -> Path:
    return env.store / "growth/social/posts/2026/2026-W50/posts.json"


def test_booking_dry_run_writes_nothing_and_names_what_it_would_write_and_run(conn, env, monkeypatch):
    mid = checked_mission(conn, env, monkeypatch)
    env.ran.clear()
    book = conn.execute("SELECT * FROM job WHERE type='reels.book'").fetchone()
    out = reels.book(jobs.Ctx(conn, book, json.loads(book["input"]), True, config.cfg()))
    assert [w["entry"]["when"] for w in out["would_write"]] == ["2026-12-07T09:00:00-05:00", "2026-12-07T13:00:00-05:00"]
    cmd = out["would_run"][0]
    assert cmd[0] == "node" and cmd[2:4] == ["schedule", str(env.store / "growth/social/posts/2026/2026-W50")] and cmd[4:6] == ["--go", "--only"]
    assert cmd[-1] == f"{mid}-d1-0,{mid}-d1-1"
    assert not env.store.exists() and env.ran == [] and conn.execute("SELECT COUNT(*) FROM post").fetchone()[0] == 0


def test_booking_appends_to_the_slate_copies_media_creates_posts_and_verifies_the_receipt(conn, env, monkeypatch):
    mid = checked_mission(conn, env, monkeypatch)
    wk = week_file(env)
    wk.parent.mkdir(parents=True)
    existing = {"posts": [{"id": "s1207-001-reel", "when": "2026-12-08T09:00:00-05:00", "media": ["m.mp4"], "labels": {"book": "019-win"},
                           "channels": {"instagram": {"caption": "c", "route": "meta"}, "tiktok": {"caption": "c", "title": "t"}}}]}
    wk.write_text(json.dumps(existing))
    missions.resume(conn, mid)
    jobs.run_due(conn, limit=1)
    slate = json.loads(wk.read_text())["posts"]
    assert slate[0] == existing["posts"][0] and [p["id"] for p in slate[1:]] == [f"{mid}-d1-0", f"{mid}-d1-1"]  # the first post is untouched
    e = slate[1]
    assert e["when"] == "2026-12-07T09:00:00-05:00" and e["channels"]["instagram"]["route"] == "meta" and "route" not in e["channels"]["tiktok"]
    assert e["labels"]["book"] == "014-x" and e["media"][0].startswith("growth/social/posts/2026/2026-W50/2026-12-07-mon/0900-reel-") and e["cover"].endswith("cover-3x4.jpg")
    slot = env.store / Path(e["media"][0]).parent
    assert (slot / f"{mid}-d1-0.mp4").exists() and (slot / "cover-3x4.jpg").exists() and (slot / "thumb.jpg").exists()
    assert [r["channel"] for r in conn.execute("SELECT channel FROM post WHERE asset_id=?", (f"{mid}-d1-0",))] == ["instagram", "tiktok"]
    assert {r["status"] for r in asset_rows(conn).values()} == {"booked"}
    node = [c for c in env.ran if c[0] == "node"]
    assert len(node) == 1 and node[0][-1] == f"{mid}-d1-0,{mid}-d1-1" and node[0][5] == "--only"
    out = json.loads(conn.execute("SELECT output FROM job WHERE type='reels.book'").fetchone()["output"])
    assert out["booked"] == 2 and "schedule:2026-W50" in out


def test_booking_twice_neither_duplicates_posts_nor_reruns_the_scheduler(conn, env, monkeypatch):
    mid = checked_mission(conn, env, monkeypatch)
    missions.resume(conn, mid)
    jobs.run_due(conn, limit=1)
    conn.execute("UPDATE asset SET status='checked'")  # a crash after booking, before the status was saved
    job = conn.execute("SELECT * FROM job WHERE type='reels.book'").fetchone()
    reels.book(jobs.Ctx(conn, job, json.loads(job["input"]), False, config.cfg()))
    assert len(json.loads(week_file(env).read_text())["posts"]) == 2
    assert len([c for c in env.ran if c[0] == "node"]) == 1  # the receipt already has both ids
    assert conn.execute("SELECT COUNT(*) FROM post").fetchone()[0] == 4


def test_booking_counts_what_the_post_table_already_holds(conn, env, monkeypatch):
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES('a0','demo','reel','m0',?,'posted')", (json.dumps({"spec": {"book": "014-x"}}),))
    conn.execute("INSERT INTO post(id,app,asset_id,channel,scheduled_at,status) VALUES('x:instagram','demo','a0','instagram',?,'scheduled')", (db.iso(datetime(2026, 12, 7, 14, tzinfo=timezone.utc)),))
    booked = reels._booked(conn, "demo", env.cfg, NOW)
    assert booked == [Booked(datetime(2026, 12, 7, 14, tzinfo=timezone.utc), "instagram", "014")]


# ---- scoring ----------------------------------------------------------------------------------------------------------

def add_reel(conn, i, hook_type="question", watch=0.5, views=200, fmt="promo", mission_id="m1", channel="instagram", length=20, control=False):
    spec = reel(fmt=fmt, hook=f"Hook {i}").model_dump()
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES(?,?,?,?,?,?)",
                 (f"a{i}", "demo", "reel", mission_id, json.dumps({"spec": spec, "tags": {**spec["tags"], "hook_type": hook_type, **({"control": True} if control else {})}, "length_s": length}), "booked"))
    conn.execute("INSERT INTO post(id,app,asset_id,channel,status) VALUES(?,?,?,?,'posted')", (f"cc:a{i}:{channel}", "demo", f"a{i}", channel))
    for metric, v in (("views", views), ("avg_watch_time_ms", watch * length * 1000), ("shares", views * 0.02), ("saved", views * 0.03)):
        db.upsert_metric(conn, "demo", "2026-12-08", "meta", metric, v, f"post:cc:a{i}:{channel}")


@pytest.fixture
def m1(conn):
    conn.execute("INSERT INTO mission(id,app,status) VALUES('m1','demo','running')")


def test_mission_result_is_the_median_watch_ratio_on_the_judged_channel(conn, m1):
    for i, w in enumerate((0.3, 0.5, 0.9)):
        add_reel(conn, i, watch=w, views=200)
    add_reel(conn, 9, watch=0.99, views=5000, channel="tiktok")  # another channel does not count
    add_reel(conn, 8, watch=0.1, views=5000, mission_id="other")
    value, sample = reels.mission_result(conn, "m1")
    assert value == pytest.approx(0.5) and sample == 600


def test_mission_result_is_none_below_the_views_floor(conn, m1):
    assert reels.mission_result(conn, "m1") == (None, 0)
    add_reel(conn, 0, views=100)
    assert reels.mission_result(conn, "m1") == (None, 100)


def test_tags_are_scored_only_with_enough_posts_and_views(conn):
    for i in range(5):
        add_reel(conn, i, "question", watch=0.8, views=200)
    for i in range(5, 9):
        add_reel(conn, i, "tension", watch=0.2, views=200)  # four posts: not enough
    add_reel(conn, 9, "scene", watch=0.2, views=200)
    out = reels.score_tags(conn, "demo")
    assert set(out["hook_type"]) == {"question"} and out["hook_type"]["question"]["lift"] > 1 and out["hook_type"]["question"]["posts"] == 5
    assert out["format"]["promo"]["posts"] == 10  # all ten share a format
    assert db.fact_at(conn, "demo", "tag:hook_type", "score")["question"]["watch"] == out["hook_type"]["question"]["watch"]
    assert reels.score_tags(conn, "demo", min_posts=5, min_views=100000) == {}  # views floor holds
    assert reels.score_tags(conn, "demo", min_posts=1, min_views=100)["hook_type"].keys() == {"question", "tension", "scene"}


def test_shrinking_pulls_a_small_sample_toward_the_account_mean(conn):
    for i in range(5):
        add_reel(conn, i, "question", watch=1.0)
    for i in range(5, 15):
        add_reel(conn, i, "tension", watch=0.2)
    s = reels.score_tags(conn, "demo")["hook_type"]
    assert 0.2 < s["tension"]["watch"] < s["question"]["watch"] < 1.0


def test_winners_beat_both_the_floor_and_the_accounts_own_90th_percentile(conn):
    assert reels.winners(conn, "demo") == []
    for i, w in enumerate((0.2, 0.3, 0.4, 0.5, 0.5, 0.5, 0.5, 0.6, 0.7, 0.95)):
        add_reel(conn, i, watch=w)
    assert reels.winners(conn, "demo") == ["a9"]  # 0.95 beats the floor (0.45) and the p90 (0.7)
    for i in range(10):  # now every reel is under the absolute floor: nobody wins, whatever the percentile says
        db.upsert_metric(conn, "demo", "2026-12-08", "meta", "avg_watch_time_ms", 0.3 * 20 * 1000, f"post:cc:a{i}:instagram")
    assert reels.winners(conn, "demo") == []


def test_next_mix_is_seventy_percent_winners_when_there_are_winners(conn):
    assert reels.next_mix(conn, "demo", 10) == {"winning_tags": {}, "from_winning": 0, "new": 10}
    for i in range(5):
        add_reel(conn, i, "question", watch=0.9)
    for i in range(5, 12):
        add_reel(conn, i, "tension", watch=0.2)
    reels.score_tags(conn, "demo")
    mix = reels.next_mix(conn, "demo", 10)
    assert mix["winning_tags"]["hook_type"] == ["question"] and (mix["from_winning"], mix["new"]) == (7, 3)


# ---- measure and result -----------------------------------------------------------------------------------------------

def running(conn):
    mid = mission(conn)
    conn.execute("UPDATE mission SET status='running', pause_reason=NULL")
    return mid


def test_measure_collects_and_rechecks_at_72_hours_and_7_days_then_stops(conn, env, monkeypatch):
    mid = running(conn)
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES('a0','demo','reel',?,'{}','booked')", (mid,))
    last = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)
    conn.execute("INSERT INTO post(id,app,asset_id,channel,scheduled_at,status) VALUES('cc:a0:instagram','demo','a0','instagram',?,'scheduled')", (db.iso(last),))
    seen = []
    monkeypatch.setattr(hydrate, "run", lambda conn, app, only=None: seen.append(("hydrate", only)))
    monkeypatch.setattr(posts, "collect_posts", lambda conn, app: seen.append("collect") or {"posts": 1, "written": 3, "errors": 0})
    monkeypatch.setattr(reels, "_now", lambda: last + timedelta(hours=24))
    assert call(conn, reels.measure, mid, {"stage": 0, "after_hours": 24})["stage"] == 0
    nxt = conn.execute("SELECT * FROM job WHERE idem_key=?", (f"{mid}:end:measure1",)).fetchone()
    assert json.loads(nxt["input"])["stage"] == 1 and nxt["run_after"] == db.iso(last + timedelta(hours=72))
    monkeypatch.setattr(reels, "_now", lambda: last + timedelta(hours=72))
    call(conn, reels.measure, mid, {"stage": 1}, key="s1")
    assert conn.execute("SELECT run_after FROM job WHERE idem_key=?", (f"{mid}:end:measure2",)).fetchone()[0] == db.iso(last + timedelta(hours=168))
    monkeypatch.setattr(reels, "_now", lambda: last + timedelta(hours=168))
    call(conn, reels.measure, mid, {"stage": 2}, key="s2")
    assert conn.execute("SELECT COUNT(*) FROM job WHERE idem_key LIKE ?", (f"{mid}:end:measure%",)).fetchone()[0] == 2  # nothing after day 7
    assert seen.count("collect") == 3 and ("hydrate", "posts") in seen


def test_measure_copies_platform_ids_from_the_hydrated_post_rows(conn, env, monkeypatch):
    mid = running(conn)
    conn.execute("INSERT INTO post(id,app,channel,platform_post_id,status) VALUES('a0:instagram','demo','instagram','1799','posted')")
    conn.execute("INSERT INTO post(id,app,asset_id,channel,status) VALUES('cc:a0:instagram','demo','a0','instagram','scheduled')")
    monkeypatch.setattr(hydrate, "run", lambda *a, **k: None)
    monkeypatch.setattr(posts, "collect_posts", lambda conn, app: {"posts": 0, "written": 0, "errors": 0})
    call(conn, reels.measure, mid, {"stage": 2})
    assert conn.execute("SELECT platform_post_id FROM post WHERE id='cc:a0:instagram'").fetchone()[0] == "1799"


BOOKED = datetime(2026, 12, 8, 6, 38, tzinfo=timezone.utc)  # the last day's steps finish here (the booking)
POST_AT = datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc)  # the slot the post was booked for, more than a day later


def booked_ahead(conn, monkeypatch) -> str:
    """A reels card whose day is done at BOOKED with one post booked for POST_AT. The clock is fixed: nothing here reads the real time."""
    monkeypatch.setattr(db, "utcnow", lambda: BOOKED)
    monkeypatch.setattr(reels, "_now", lambda: BOOKED)
    mid = running(conn)
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES('a0','demo','reel',?,'{}','booked')", (mid,))
    conn.execute("INSERT INTO post(id,app,asset_id,channel,scheduled_at,status) VALUES('cc:a0:instagram','demo','a0','instagram',?,'scheduled')", (db.iso(POST_AT),))
    conn.execute("UPDATE job SET status='done' WHERE mission_id=?", (mid,))
    return mid


def test_the_end_steps_of_a_card_booked_ahead_are_queued_from_the_post_time_not_the_booking(conn, env, monkeypatch):
    mid = booked_ahead(conn, monkeypatch)
    assert json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()[0])["days"] == 1
    assert len(missions.advance(conn, mid, BOOKED.date())) == 2
    at = {r["type"]: db.parse_iso(r["run_after"]) for r in conn.execute("SELECT type, run_after FROM job WHERE idem_key LIKE ?", (f"{mid}:end:%",))}
    assert at["reels.measure"] == POST_AT + timedelta(hours=24), "the first read is 24 hours after the post, not after the booking"
    assert at["reels.measure"] > POST_AT, "no read before the post is out"
    assert at["reels.result"] == POST_AT + timedelta(hours=169) and at["reels.result"] > POST_AT + timedelta(hours=reels.STAGES[-1]), "the result comes after the last read"
    import cc.lanes  # noqa: F401  the other lanes that book a post for a later slot register the same clock
    for step in ("longform.measure", "longform.result", "pins.measure", "pins.result", "multiply.result"):
        assert missions._end_from(conn, mid, step, 0) == POST_AT
    assert missions._end_from(conn, mid, "web.result", 0) == BOOKED  # every other end step still counts from when the last day finished


def test_the_end_steps_of_a_card_with_no_post_still_count_from_when_its_last_day_finished(conn, env, monkeypatch):
    mid = booked_ahead(conn, monkeypatch)
    conn.execute("DELETE FROM post")
    missions.advance(conn, mid, BOOKED.date())
    at = {r["type"]: db.parse_iso(r["run_after"]) for r in conn.execute("SELECT type, run_after FROM job WHERE idem_key LIKE ?", (f"{mid}:end:%",))}
    assert at == {"reels.measure": BOOKED + timedelta(hours=24), "reels.result": BOOKED + timedelta(hours=169)}


def test_a_read_that_comes_up_before_its_hour_goes_back_to_wait_for_it(conn, env, monkeypatch):
    """A row queued from the booking (cards made before the fix) or a post moved later: the read never runs before the post is 24 hours old."""
    mid = booked_ahead(conn, monkeypatch)
    seen = []
    monkeypatch.setattr(hydrate, "run", lambda *a, **k: None)
    monkeypatch.setattr(posts, "collect_posts", lambda conn, app: seen.append("collect") or {"posts": 1, "written": 1, "errors": 0})
    monkeypatch.setattr(reels, "_now", lambda: BOOKED + timedelta(hours=24))  # 24 hours after the booking, 7 hours before the post
    with pytest.raises(jobs.RunLater) as later:
        call(conn, reels.measure, mid, {"stage": 0, "after_hours": 24})
    assert later.value.at == db.iso(POST_AT + timedelta(hours=24)) and seen == []
    assert conn.execute("SELECT COUNT(*) FROM job WHERE idem_key=?", (f"{mid}:end:measure1",)).fetchone()[0] == 0  # the next read is not queued by a read that did not happen
    monkeypatch.setattr(reels, "_now", lambda: POST_AT + timedelta(hours=24))
    assert call(conn, reels.measure, mid, {"stage": 0, "after_hours": 24}, key="due")["stage"] == 0 and seen == ["collect"]


def test_the_result_waits_for_a_read_that_has_not_run_and_writes_no_verdict_before_it(conn, env, monkeypatch):
    mid = booked_ahead(conn, monkeypatch)
    add_reel(conn, 1, watch=0.8, views=200, mission_id=mid)
    last_read = POST_AT + timedelta(hours=reels.STAGES[-1])
    jobs.enqueue(conn, "reels.measure", {"stage": 2}, app="demo", mission_id=mid, run_after=db.iso(last_read), idem_key=f"{mid}:end:measure2")
    monkeypatch.setattr(reels, "_now", lambda: last_read)  # the result is due (the last post is a week old) and the last read has not run
    with pytest.raises(jobs.RunLater) as later:
        call(conn, reels.result, mid, {})
    assert later.value.at == db.iso(last_read + reels.RESULT_AFTER_READ)
    assert conn.execute("SELECT status, verdict FROM mission WHERE id=?", (mid,)).fetchone()[:] == ("running", None)
    monkeypatch.setattr(reels, "_now", lambda: last_read + reels.RESULT_AFTER_READ)
    out = final_handler(call, conn, reels.result, mid, {}, key="after")  # marks the read done, as the runner would have
    assert "verdict" in out and conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "done"


def test_result_finishes_the_mission_with_numbers_per_reel_and_tag_cost_and_held(conn, env, monkeypatch):
    monkeypatch.setattr(reels, "judge_on", lambda app: [])  # the old watch-ratio judging (R86 judges on views where config sets judge_on)
    mid = running(conn)
    for i, (hook_type, w) in enumerate((("question", 0.9), ("tension", 0.7), ("question", 0.8))):
        add_reel(conn, i, hook_type, watch=w, views=200, mission_id=mid)
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status) VALUES('h','demo','reel',?,?,'held')", (mid, json.dumps({"reasons": ["claim TRI"]})))
    db.add_spend(conn, "anthropic", 0.25, mission_id=mid)
    last = datetime(2026, 12, 8, 9, tzinfo=timezone.utc)
    conn.execute("INSERT INTO post(id,app,asset_id,channel,scheduled_at,status) VALUES('cc:late','demo','a0','tiktok',?,'scheduled')", (db.iso(last),))
    monkeypatch.setattr(reels, "_now", lambda: last + timedelta(days=3))
    out = call(conn, reels.result, mid, {})
    assert "waiting_until" in out and conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "running"
    assert conn.execute("SELECT COUNT(*) FROM job WHERE idem_key=?", (f"{mid}:end:result-wait1",)).fetchone()[0] == 1
    monkeypatch.setattr(reels, "_now", lambda: last + timedelta(days=7, minutes=1))
    out = final_handler(call,conn, reels.result, mid, {}, key="again")
    m = conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()
    res = json.loads(m["result"])
    assert out["watch_ratio"] == pytest.approx(0.8) and m["status"] == "done" and m["verdict"] == "scale"  # 0.8 vs success_at 0.402
    assert res["views"] == 600 and len(res["reels"]) == 3 and res["tags"]["hook_type"]["question"] == pytest.approx(0.85)
    assert res["cost_usd"] == 0.25 and res["held"] == [{"asset": "h", "reasons": ["claim TRI"]}]
    assert res["lift"] is None and res["learned"]["reels"] == 3 and res["control"] == {"watch_ratio": None, "reels": 0}


def test_result_is_inconclusive_below_the_views_floor(conn, env, monkeypatch):
    mid = running(conn)
    add_reel(conn, 0, views=50, mission_id=mid)
    conn.execute("INSERT INTO post(id,app,asset_id,channel,scheduled_at,status) VALUES('cc:late','demo','a0','tiktok',?,'scheduled')", (db.iso(NOW - timedelta(days=9)),))
    out = final_handler(call,conn, reels.result, mid, {})
    assert out["verdict"] == "inconclusive" and conn.execute("SELECT verdict, status FROM mission WHERE id=?", (mid,)).fetchone()[:] == ("inconclusive", "done")


def test_every_handler_is_registered_and_gated():
    for t in ("reels.write", "reels.render", "reels.check", "reels.book", "reels.measure", "reels.result", "reels.pull"):
        assert jobs._HANDLERS[t][1] is True


# ---- structured output, the baseline rule and bought data ---------------------------------------------------------------

def test_the_batch_schema_has_no_free_form_dicts():
    schema = json.dumps(ReelBatch.model_json_schema())
    assert "captions" not in schema and '"additionalProperties": {' not in schema and '"posts"' in schema


def test_one_reel_in_five_across_a_mission_is_a_control_and_none_under_five():
    assert [reels._controls(n, d, day) for n, d, day in ((1, 1, 1), (2, 2, 1), (3, 2, 1), (3, 2, 2), (5, 1, 1), (10, 1, 1), (4, 3, 2), (4, 3, 3))] == [0, 0, 0, 1, 1, 2, 1, 1]


def test_a_control_reel_is_a_clip_written_from_a_brief_with_no_learned_pattern(conn, env, monkeypatch):
    calls = batch_llm(monkeypatch, [reel(fmt="clip", hook="First."), reel(book="018-y", fmt="clip", hook="Second."), reel(fmt="clip", ch=1, hook="Third.")])
    mid = mission(conn, per_day=3, days=2)
    inp = {"books": ["014-x", "018-y"], "formats": ["promo", "clip"], "channels": ["instagram", "tiktok"], "per_day": 3, "days": 2}
    assert call(conn, reels.write, mid, inp, key=f"{mid}:1:0:reels.write") == {"written": 3, "controls": 0} and len(calls) == 1
    assert call(conn, reels.write, mid, inp, key=f"{mid}:2:0:reels.write") == {"written": 3, "controls": 1} and len(calls) == 3
    learned, control = (json.loads(c[1]["user_content"]) for c in calls[1:])
    assert learned["count"] == 2 and {"mix", "lessons"} <= learned.keys() and control["count"] == 1 and control["formats"] == ["clip"] and not {"mix", "lessons", "patterns"} & control.keys()
    day2 = {i: tags_of(r) for i, r in asset_rows(conn).items() if i.startswith(f"{mid}-d2")}
    assert [t["tags"].get("control") for t in day2.values()] == [None, None, True] and day2[f"{mid}-d2-2"]["spec"]["format"] == "clip"


def test_a_control_that_is_not_a_clip_is_refused(conn, env, monkeypatch):
    batch_llm(monkeypatch, [reel(fmt="promo")])
    mid = mission(conn, per_day=3, days=2)
    with pytest.raises(ValueError, match="outside the brief"):
        call(conn, reels.write, mid, {"books": ["014-x"], "formats": ["promo"], "channels": ["instagram", "tiktok"], "per_day": 3, "days": 2}, key=f"{mid}:2:0:reels.write")


def test_the_result_reports_learned_reels_and_the_control_apart_with_the_lift(conn, m1):
    for i, w in enumerate((0.6, 0.6, 0.6, 0.6)):
        add_reel(conn, i, watch=w)
    add_reel(conn, 9, watch=0.4, control=True)
    value, sample = reels.mission_result(conn, "m1")
    assert value == pytest.approx(0.6) and sample == 1000  # the control does not move the learned median
    out = reels.lift(reels._rows(conn, "demo", "m1"))
    assert out["learned"] == {"watch_ratio": pytest.approx(0.6), "reels": 4} and out["control"] == {"watch_ratio": pytest.approx(0.4), "reels": 1} and out["lift"] == 1.5
    assert reels.lift([])["lift"] is None


def test_a_card_with_buys_starts_with_sources_fetch_and_the_write_step_gets_what_it_fetched(conn, env, monkeypatch):
    from cc.missions import Buy
    buy = Buy(provider="apify", what="trend data", why="patterns", unit_price="$0.003", max_usd=0.6)
    card = templates.build_card(conn, "demo", templates.Draft(template="reels.daily", title="r", why="w", channels=["instagram", "tiktok"], per_day=1, theme="mind", buys=[buy]))
    assert [s.type for s in card.steps][:2] == ["sources.fetch", "reels.write"] and card.steps[0].input == {"buys": [buy.model_dump()]}
    batch_llm(monkeypatch, [reel()])
    mid = mission(conn, per_day=1)
    inp = {"books": ["014-x"], "formats": ["promo"], "channels": ["instagram", "tiktok"], "per_day": 1}
    assert "patterns" not in call(conn, reels.write, mid, inp, dry=True, key=f"{mid}:1:1:a")["brief"]
    jobs.enqueue(conn, "sources.fetch", {}, app="demo", mission_id=mid, idem_key=f"{mid}:1:0:sources.fetch")
    conn.execute("UPDATE job SET status='done', output=? WHERE type='sources.fetch'", (json.dumps({"patterns": [{"hook": "a question"}]}),))
    assert call(conn, reels.write, mid, inp, dry=True, key=f"{mid}:1:1:b")["brief"]["patterns"] == [{"hook": "a question"}]


def test_clip_length_cap_is_90_and_stops_on_a_whole_cue(tmp_path):
    cfg = yaml.safe_load((config.ROOT / "apps/demo.reels.yaml").read_text())
    themes = yaml.safe_load((config.ROOT / "apps/demo.yaml").read_text())["themes"]
    assert cfg["formats"]["clip"]["max_s"] == 90
    assert set(cfg["theme_by_category"].values()) <= set(themes)
    assert cfg["theme_by_category"]["Philosophy & Wisdom"] == "stoic"
    assert cfg["theme_by_category"]["Money & Investing"] == "money"
    assert cfg["theme_by_category"]["True Stories"] == "visual"
    vtt = tmp_path / "c.vtt"
    vtt.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:30.000\na\n\n00:00:30.000 --> 00:01:20.000\nb\n\n00:01:20.000 --> 00:02:00.000\nc\n")
    assert reels.cap_at(vtt, 90) == 80
    assert reels.cap_at(vtt, 20) is None


def test_a_failed_vision_check_names_the_problem(conn, env, monkeypatch):
    video = env.tmp / "sample.mp4"

    def see(role, **kw):
        assert kw["images"] and kw["images"][0][0] == "image/jpeg" and kw["schema"] is reels.Vision
        return SimpleNamespace(parsed=reels.Vision(ok=False, problems=["the title is cut off"]), cost_usd=0)
    monkeypatch.setattr(llm, "call", see)
    assert reels._vision(conn, "demo", "m", video, {"book": "014-x", "hook_text": "Hi"}) == ["the title is cut off"]


def test_spoken_caption_track_is_scanned(env, tmp_path):
    work = tmp_path / "reel"
    (work / "clip").mkdir(parents=True)
    (work / "clip" / "captions.ass").write_text("Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,SCANHIT this line\n")
    text = reels.spoken_text(env.cfg, {"format": "clip"}, work)
    assert "SCANHIT" in reels.checks.claims_ok([text], [], env.cfg["claims_scan"], tmp_path / "claims")[0]


def test_pull_deletes_one_post_and_dry_run_does_not(conn, monkeypatch):
    import httpx
    conn.execute("INSERT INTO post(id,app,channel,platform_post_id,status) VALUES('p1','demo','tiktok','pz-1','posted')")
    conn.execute("INSERT INTO post(id,app,channel,platform_post_id,status) VALUES('p2','demo','tiktok',NULL,'posted')")
    with pytest.raises(ValueError, match="scheduler id"):
        templates.build_card(conn, "demo", templates.Draft(template="reels.pull", title="Pull", why="wrong book", post_id="p2"))
    card = templates.build_card(conn, "demo", templates.Draft(template="reels.pull", title="Pull", why="wrong book", post_id="p1"))
    mid = missions.propose(conn, app="demo", card=card)
    out = call(conn, reels.pull, mid, {"post_id": "p1"}, dry=True)
    assert out["would_delete"].endswith("/posts/pz-1") and out["channel"] == "tiktok"
    assert conn.execute("SELECT status FROM post WHERE id='p1'").fetchone()[0] == "posted"
    monkeypatch.setattr(config, "secret", lambda name: "pz-key" if name == "POSTIZ_API_KEY" else (_ for _ in ()).throw(config.MissingSecret(name)))

    def delete(url, headers=None, timeout=None):
        assert headers["Authorization"] == "pz-key" and url.endswith("/posts/pz-1")
        return httpx.Response(200)
    monkeypatch.setattr(httpx, "delete", delete)
    assert call(conn, reels.pull, mid, {"post_id": "p1"}, key=f"{mid}:1:8:pull")["deleted"] == "p1"
    assert conn.execute("SELECT status FROM post WHERE id='p1'").fetchone()[0] == "deleted"


def test_motion_records_the_voice_cost_and_holds_without_a_config(conn, env):
    from cc.missions import Buy
    with pytest.raises(ValueError, match="cartesia"):
        templates.build_card(conn, "demo", templates.Draft(template="reels.daily", title="m", why="w", formats=["motion"], per_day=1, channels=["instagram"]))
    buy = Buy(provider="cartesia", what="a voice", why="the reel speaks", unit_price="about $0.05 a reel", max_usd=5)
    card = templates.build_card(conn, "demo", templates.Draft(template="reels.daily", title="m", why="w", formats=["motion"], per_day=1, channels=["instagram"], buys=[buy]))
    mid = missions.propose(conn, app="demo", card=card)
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,title,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?)",
                 (f"{mid}-d1-0", "demo", "reel", mid, "m", json.dumps({"spec": reel(fmt="motion").model_dump()}), "written", db.iso()))
    held = call(conn, reels.render, mid, key=f"{mid}:1:1:reels.render")
    assert held["rendered"][0]["status"] == "held"
    assert "no motion config" in tags_of(asset_rows(conn)[f"{mid}-d1-0"])["reasons"][0]
    folder = env.tmp / "tools" / "configs" / "shorts"
    folder.mkdir(parents=True)
    (folder / "014-x.json").write_text(json.dumps({"book": "014-x", "beats": [{"vo": "Hello from the book."}]}))
    conn.execute("UPDATE asset SET status='written' WHERE id=?", (f"{mid}-d1-0",))
    out = call(conn, reels.render, mid, key=f"{mid}:1:2:reels.render")
    assert out["rendered"][0]["status"] == "rendered"
    spent = conn.execute("SELECT usd FROM spend WHERE provider='cartesia'").fetchone()["usd"]
    assert spent > 0
    cheap = templates.build_card(conn, "demo", templates.Draft(
        template="reels.daily", title="m2", why="w", formats=["motion"], per_day=1, channels=["instagram"],
        buys=[Buy(provider="cartesia", what="a voice", why="the reel speaks", unit_price="about $0.05 a reel", max_usd=0.001)]))
    mid2 = missions.propose(conn, app="demo", card=cheap)
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,title,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?)",
                 (f"{mid2}-d1-0", "demo", "reel", mid2, "m", json.dumps({"spec": reel(fmt="motion").model_dump()}), "written", db.iso()))
    with pytest.raises(jobs.PauseMission, match="cartesia"):
        call(conn, reels.render, mid2, key=f"{mid2}:1:1:reels.render")


# ---- local routes -------------------------------------------------------------------------------------------------------

def local_publishers(monkeypatch):
    sent = []

    def fake(conn, spec, media, when, store):
        sent.append((spec["caption"], Path(media).name, when))
        return {"video_id": f"v{len(sent)}", "permalink": None, "when": when.isoformat()}
    monkeypatch.setattr(reels, "PUBLISHERS", {"tiktok": fake})
    return sent


def test_a_local_channel_is_left_out_of_the_slate_and_posted_once_with_a_receipt(conn, env, monkeypatch):
    env.cfg["routes"] = {"tiktok": "local"}
    sent = local_publishers(monkeypatch)
    mid = checked_mission(conn, env, monkeypatch)
    missions.resume(conn, mid)
    jobs.run_due(conn, limit=1)
    slate = json.loads(week_file(env).read_text())["posts"]
    assert [list(e["channels"]) for e in slate] == [["instagram"], ["instagram"]]
    assert len([c for c in env.ran if c[0] == "node"]) == 1  # Postiz still gets the instagram entries
    receipt = json.loads((week_file(env).parent / reels.LOCAL_RECEIPT).read_text())
    assert set(receipt) == {f"{mid}-d1-0:tiktok", f"{mid}-d1-1:tiktok"} and len(sent) == 2 and sent[0][1].endswith(".mp4")
    assert conn.execute("SELECT COUNT(*) FROM post WHERE channel='tiktok'").fetchone()[0] == 2
    conn.execute("UPDATE asset SET status='checked'")
    job = conn.execute("SELECT * FROM job WHERE type='reels.book'").fetchone()
    reels.book(jobs.Ctx(conn, job, json.loads(job["input"]), False, config.cfg()))
    assert len(sent) == 2  # the receipt already holds both


def test_when_every_channel_is_local_postiz_is_not_run_and_dry_run_names_the_local_posts(conn, env, monkeypatch):
    env.cfg["routes"] = {"tiktok": "local", "instagram": "local"}
    monkeypatch.setattr(reels, "PUBLISHERS", {"tiktok": lambda *a: {"video_id": "1"}, "instagram": lambda *a: {"video_id": "2"}})
    mid = checked_mission(conn, env, monkeypatch)
    book = conn.execute("SELECT * FROM job WHERE type='reels.book'").fetchone()
    out = reels.book(jobs.Ctx(conn, book, json.loads(book["input"]), True, config.cfg()))
    assert out["would_run"] == [] and out["would_publish_local"] == [f"{mid}-d1-0:instagram", f"{mid}-d1-0:tiktok", f"{mid}-d1-1:instagram", f"{mid}-d1-1:tiktok"]
    missions.resume(conn, mid)
    jobs.run_due(conn, limit=1)
    assert not week_file(env).exists() and [c for c in env.ran if c[0] == "node"] == []


def test_the_clip_render_starts_from_the_clean_master_when_one_exists(conn, env, monkeypatch):
    post = Path(env.cfg["stories"]) / "014-x/film/03-post"
    shutil.copyfile(post / "chapter-01-v1.mp4", post / "chapter-01-v1-clean.mp4")
    batch_llm(monkeypatch, [reel(fmt="clip", hook="Clip hook.")])
    mid = mission(conn, per_day=1)
    jobs.run_due(conn, limit=2)
    stage = Path(env.cfg["render_dir"]) / mid / f"{mid}-d1-0/book/film/03-post"
    assert (stage / "chapter-01.mp4").resolve().name == "chapter-01-v1-clean.mp4"
    assert (stage / "chapter-01.vtt").resolve().name == "chapter-01-v1.vtt"  # no clean cue file here: the published one has the same timing


def test_the_vision_check_is_told_the_format_and_gets_the_hook_only_where_it_is_drawn(conn, env, monkeypatch):
    seen = []

    def see(role, **kw):
        seen.append(json.loads(kw["user_content"]))
        return SimpleNamespace(parsed=reels.Vision(ok=True, problems=[]), cost_usd=0)
    monkeypatch.setattr(llm, "call", see)
    video = env.tmp / "sample.mp4"
    for fmt in ("clip", "promo"):
        assert reels._vision(conn, "demo", "m", video, {"book": "014-x", "format": fmt, "hook_text": "Hi"}) == []
    assert seen[0]["opening_line"] is None and "no hook text" in seen[0]["format_shows"]
    assert seen[1]["opening_line"] == "Hi" and seen[1]["format"] == "promo"


def test_a_mission_with_no_post_waits_under_its_own_keys_then_closes_inconclusive_and_frees_its_lock(conn, env):
    mid = running(conn)
    conn.execute("INSERT OR REPLACE INTO mission_lock(lock_key,mission_id,until) VALUES('reels:instagram',?,'2099-01-01T00:00:00Z')", (mid,))
    inp = {}
    for n in range(1, reels.RESULT_WAITS + 1):
        out = call(conn, reels.result, mid, inp, key=f"{mid}:end:t{n}")
        assert "waiting_until" in out
        nxt = conn.execute("SELECT input FROM job WHERE idem_key=?", (f"{mid}:end:result-wait{n}",)).fetchone()
        assert nxt is not None, "each wait gets its own key"
        inp = json.loads(nxt["input"])
    out = final_handler(call,conn, reels.result, mid, inp, key=f"{mid}:end:last")
    m = conn.execute("SELECT status, verdict, result FROM mission WHERE id=?", (mid,)).fetchone()
    assert out["closed"] == "inconclusive" and (m["status"], m["verdict"]) == ("done", "inconclusive") and "no post" in json.loads(m["result"])["reason"]
    assert conn.execute("SELECT COUNT(*) FROM mission_lock WHERE mission_id=?", (mid,)).fetchone()[0] == 0
