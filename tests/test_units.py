"""Units, flows and the cards they make, tested at every size: one unit on its own, units joined into flows and parts, a whole flow rehearsed
into a real video, a card run through the real job queue, switching a card's template, editing a prompt, and the web routes.

Nothing here calls a paid provider or the live Langfuse: the writer, the judge, OpenAI pictures and Cartesia voice are fakes that make real
files, and ffmpeg renders for real so the poster-first and length checks run on an actual video."""
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient
from test_checks import make_png, make_video, scanner

from cc import (adapters, config, flows, images, jobs, llm, missions, pipelines, prompt_edit, recipes, reels, sources, templates, units)
from cc.flows import FlowSpec
from cc.reels import Post, Tags
from cc.templates import Draft
from cc.units import UNITS, Pick, Scene, ScriptBatch, ScriptReel

APP = "demo"
SCRIPT, JUDGE = "projects/demo/command-center/reel-still.md", "projects/demo/command-center/reel-judge.md"  # the workspace's own names
HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="needs ffmpeg")


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A fake drive (two books with a film, posters and chapters), a stub claims scanner, every source's key saved. ffmpeg is real."""
    cfg = yaml.safe_load((config.ROOT / "apps/demo.reels.yaml").read_text())
    stories, lib = tmp_path / "stories", tmp_path / "sounds"
    lib.mkdir()
    (tmp_path / "INDEX.csv").write_text("file,tags,kind\nsounds/bed.mp3,calm,music\n")
    (lib / "bed.mp3").write_bytes(b"x")
    sample = make_video(tmp_path / "sample.mp4", 40, size="270x480")  # long enough for three film moments after the first 8 s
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
            (b / f"film/03-post/chapter-0{n}-v1.vtt").write_text("WEBVTT\n\n" + "\n\n".join(
                f"00:00:{4 * i:02d}.000 --> 00:00:{4 * i + 4:02d}.000\ncue {i}" for i in range(10)))
    cfg.update(stories=str(stories), store_root=str(tmp_path / "store"), render_dir=str(tmp_path / "render"), claims_scan=scanner(tmp_path),
               music={"folder": str(lib), "index": str(tmp_path / "INDEX.csv")}, books=[{"slug": s, "music": "bed.mp3"} for s in ("014-x", "018-y")])
    monkeypatch.setattr(reels, "rcfg", lambda app: cfg)
    monkeypatch.setattr(sources, "has_key", lambda s: True)
    return SimpleNamespace(cfg=cfg, tmp=tmp_path)


BRIEF = {"book": "014-x", "chapter": 2, "hook": "tension", "angle": "Stop waiting to feel ready", "channels": ["instagram", "tiktok"]}
SHORT = [{"unit": "write_script", "params": {"scenes": 3}}, {"unit": "split_scenes"}, {"unit": "draw_picture"}, {"unit": "speak"},
         {"unit": "render_clip"}, {"unit": "stitch", "params": {"min_s": 5, "max_s": 40}}, {"unit": "check_reel"}]


def spec(steps, **kw) -> FlowSpec:
    return FlowSpec.model_validate({"name": kw.pop("name", "A flow"), "steps": [s if isinstance(s, dict) else {"unit": s} for s in steps], **kw})


def plan(steps, parts=lambda _: None, **kw) -> dict:
    return flows.plan(spec(steps, **kw), parts)


def still_draft(**kw) -> Draft:
    return Draft(**{**dict(template=recipes.STILL, title="Stop waiting to feel ready", why="Tension hooks lead the market this week.", theme="mind",
                           books=["014-x"], channels=["instagram", "tiktok"], per_day=1, days=1, hook_type="tension", params={"chapter": 2}), **kw})


def review_recipe(conn, name="Short review reels", steps=None) -> dict:
    """A template built from units: three scenes, a short reel allowed (so the real render stays quick), nothing booked."""
    steps = steps or [{"unit": "decode_source"}, {"unit": "write_script", "name": "Write it", "params": {"scenes": 3}}, *SHORT[1:]]
    return recipes.save(conn, APP, {"name": name, "note": "For tests", "steps": steps})


def types(card) -> list[str]:
    return [s["type"] for s in (card if isinstance(card, dict) else card.model_dump())["steps"]]


def card_of(conn, mid) -> dict:
    return json.loads(missions.get(conn, mid)["card"])


# ---- units: the contract ----------------------------------------------------------------------------------------------

def test_every_unit_has_a_contract_the_builder_can_show():
    shown = [u for u in UNITS.values() if not u.hidden]
    assert {u.name for u in shown} >= {"decode_source", "write_script", "split_scenes", "draw_picture", "pick_moment", "speak", "render_clip",
                                       "stitch", "check_reel"}
    for u in shown:
        c = u.contract(APP)
        assert c["label"] and c["what"] and c["makes"] in units.TYPES and all(r in units.TYPES for r in c["reads"])
        assert c["defaults"] == u.params().model_dump() and set(c["params"]) == set(c["defaults"])
        assert (c["capability"] is None) == (c["choices"] == [])
    assert UNITS["draw_picture"].per == "item" and UNITS["stitch"].per == "reel" and UNITS["draw_picture"].judge == "judge_picture"


def test_a_bad_unit_is_refused_when_it_is_registered():
    run = lambda c: None  # noqa: E731
    with pytest.raises(ValueError, match="registered twice"):
        units.register(units.Unit("stitch", "x", "x", ("clips",), "video", run))
    with pytest.raises(ValueError, match="unknown data"):
        units.register(units.Unit("t_bad_type", "x", "x", ("music",), "video", run))
    with pytest.raises(ValueError, match="unknown capability"):
        units.register(units.Unit("t_bad_cap", "x", "x", ("brief",), "script", run, capability="telepathy"))
    with pytest.raises(ValueError, match="only a text or vision unit"):
        units.register(units.Unit("t_bad_prompt", "x", "x", ("scene",), "visual", run, capability="image", prompt="p.md"))
    assert not {n for n in UNITS if n.startswith("t_bad")}


def test_model_slots_resolve_by_capability_and_refuse_in_plain_words():
    a, m = adapters.resolve("text", None)
    assert (a.provider, m) == ("anthropic", "claude-sonnet-5-5")
    a, m = adapters.resolve("text", {"provider": "openai"})
    assert (a.provider, m, a.source) == ("openai", "openai:gpt-5.4", "openai")
    with pytest.raises(ValueError, match="cartesia cannot do image"):
        adapters.resolve("image", {"provider": "cartesia"})
    with pytest.raises(ValueError, match="not a openai model for image"):
        adapters.resolve("image", {"provider": "openai", "model": "dall-e-1"})
    assert [c["provider"] for c in adapters.choices("text")] == ["anthropic", "openai"]


def test_cartesia_says_no_in_a_way_the_queue_understands(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "secret", lambda name: "test-key")

    def http(code, content=b"x" * 2000):
        return SimpleNamespace(post=lambda *a, **k: SimpleNamespace(status_code=code, content=content))
    with pytest.raises(adapters.Refused) as e:
        adapters.cartesia("hello", tmp_path / "v.mp3", adapters.DEFAULT_VOICE, http=http(401))
    assert e.value.not_billed and jobs._surely_not_sent(e.value)
    with pytest.raises(RuntimeError, match="HTTP 503") as e5:
        adapters.cartesia("hello", tmp_path / "v.mp3", adapters.DEFAULT_VOICE, http=http(503))
    assert not jobs._surely_not_sent(e5.value)  # it may have been made: the owner looks before it runs again
    with pytest.raises(RuntimeError, match="HTTP 408"):
        adapters.cartesia("hello", tmp_path / "v.mp3", adapters.DEFAULT_VOICE, http=http(408))
    with pytest.raises(RuntimeError, match="no audio"):
        adapters.cartesia("hello", tmp_path / "v.mp3", adapters.DEFAULT_VOICE, http=http(200, b""))
    assert adapters.cartesia("hello", tmp_path / "v.mp3", adapters.DEFAULT_VOICE, http=http(200)) == 0.01


def test_narration_asks_for_sonic_3_6_even_where_a_saved_step_still_names_sonic_2(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "secret", lambda name: "test-key")
    sent = []

    def post(url, **kw):
        sent.append((url, kw["headers"], kw["json"]))
        return SimpleNamespace(status_code=200, content=b"x" * 2000)
    monkeypatch.setattr(adapters.httpx, "post", post)
    rt = adapters.Rt(conn, APP, "live", tmp_path, accept_usd=1)
    adapters.ask(rt, "speech", {"provider": "cartesia", "model": "sonic-2"}, "k", text="hello", out=str(tmp_path / "unit.mp3"),
                 voice=adapters.DEFAULT_VOICE)
    [(url, headers, body)] = sent
    assert url == "https://api.cartesia.ai/tts/bytes"
    assert headers["Authorization"] == "Bearer test-key" and headers["Cartesia-Version"] == "2026-08-14" and "X-API-Key" not in headers
    assert body == {"model_id": "sonic-3.6", "transcript": "hello", "voice": adapters.DEFAULT_VOICE,
                    "output_format": {"container": "mp3", "bit_rate": 128000, "sample_rate": 44100}}
    assert adapters.choices("speech")[0]["models"] == ["sonic-3.6"]  # the old name is accepted, never offered
    with pytest.raises(ValueError, match="not a cartesia model for speech"):
        adapters.resolve("speech", {"model": "sonic-1"})


def market(conn):
    """A Market pattern with two decoded reels, and an unrelated decoded reel with another hook."""
    conn.execute("INSERT INTO market_pattern(id, app, hook_type, format, template, why, created_at) VALUES('mp_1', ?, 'tension', 'text_hook', "
                 "'reels.daily', 'tension hooks win', '2026-12-01')", (APP,))
    for iid, pid, views, hook in [("mi_a", "mp_1", 90000, "tension"), ("mi_b", "mp_1", 120000, "tension"), ("mi_c", None, 999999, "curiosity")]:
        dna = {"opening": f"open {iid}", "on_screen": "You are not lazy", "visual": "close-up", "hook_type": hook, "format": "text_hook",
               "beats": ["claim", "turn", "proof"], "proof": "a study", "ask": "follow", "ask_type": "follow", "why": "tension"}
        conn.execute("INSERT INTO market_item(id, app, platform, url, title, views, length_s, dna, pattern_id) VALUES(?,?,?,?,?,?,?,?,?)",
                     (iid, APP, "instagram", f"https://example.com/{iid}", iid, views, 18.0, json.dumps(dna), pid))


def test_decode_reads_the_market_pattern_without_a_model(conn, env):
    market(conn)
    out = units.source_reels(conn, APP, {"reference": "mp_1"}, "tension", 3)
    assert out["basis"] == "the card's market pattern" and [e["item"] for e in out["examples"]] == ["mi_b", "mi_a"]
    assert [e["item"] for e in units.source_reels(conn, APP, {"reference": "mi_c"}, None, 3)["examples"]] == ["mi_c"]
    by_hook = units.source_reels(conn, APP, {}, "curiosity", 3)
    assert [e["item"] for e in by_hook["examples"]] == ["mi_c"] and "curiosity" in by_hook["basis"]
    assert units.source_reels(conn, APP, {}, "awe", 3) == {"pattern": None, "examples": [], "basis": "none"}


def script_reel(scenes=3, **kw) -> ScriptReel:
    hook = "Stop waiting to feel ready."
    return ScriptReel(**{**dict(book="014-x", chapter=2, theme="mind", hook_text=hook,
                                scenes=[Scene(on_screen=f"Line {i}", narration=f"This is the narration of scene number {i}, said slowly.",
                                              image_prompt=f"A person at a desk at dawn, scene {i}") for i in range(1, scenes + 1)],
                                posts=[Post(channel="instagram", caption=f"{hook} Try it in Demo.", title=""),
                                       Post(channel="tiktok", caption=f"{hook} A chapter, as a film.", title=hook)],
                                tags=Tags(hook_type="tension", pacing="fast", topic="work", length_s=8)), **kw})


def test_the_writer_is_held_to_the_brief():
    brief, chapters = {"book": "014-x", "channels": ["instagram", "tiktok"]}, {1: "a", 2: "b"}
    units.check_script(script_reel(), brief, chapters, 3)
    for bad, says in [(script_reel(book="018-y"), "another book"), (script_reel(chapter=7), "chapter the book does not have"),
                      (script_reel(scenes=2), "3 to 3 scenes"), (script_reel(posts=[script_reel().posts[0]]), "no caption for tiktok"),
                      (script_reel(hook_text="x" * 121), "longer than 120"), (script_reel(hook_text="Not sorted: {unique opener}"), "blank was left unfilled")]:
        with pytest.raises(ValueError, match=says):
            units.check_script(bad, brief, chapters, 3)


def test_a_clip_reads_its_words_from_a_file_and_lasts_as_long_as_its_voice(tmp_path):
    p = units.ClipP().model_dump()
    scene = {"n": 1, "on_screen": "a", "narration": "four words said here"}
    cmd, dur = units.clip_command(scene, {"kind": "picture", "path": "/p.png"}, {"path": "/v.mp3", "seconds": 3.0}, p, tmp_path)
    line = " ".join(cmd)
    assert dur == 3.4 and "zoompan" in line and "textfile=" in line and "expansion=none" in line and "/v.mp3" in cmd
    film, dur2 = units.clip_command(scene, {"kind": "film", "path": "/f.mp4", "at": 12.5}, None, {**p, "words_on_screen": False}, tmp_path)
    assert film[film.index("-ss") + 1] == "12.500" and "tpad=stop_mode=clone" in " ".join(film) and "anullsrc" in " ".join(film)
    assert "drawtext" not in " ".join(film) and dur2 == 2.0  # no voice: the narration's easy pace, never under the shortest scene
    assert units.wrap("one two three four five six seven eight nine ten eleven twelve", 12, 2).count("\n") == 1


def test_the_font_falls_back_and_can_be_set(monkeypatch, tmp_path):
    f = tmp_path / "bold.ttf"
    f.write_bytes(b"x")
    monkeypatch.setenv("CC_FONT", str(f))
    assert units.font() == str(f)
    monkeypatch.setenv("CC_FONT", str(tmp_path / "missing.ttf"))
    monkeypatch.setattr(units, "FONTS", (str(tmp_path / "none.ttf"),))
    with pytest.raises(RuntimeError, match="CC_FONT"):
        units.font()


def test_a_book_missing_from_the_drive_is_named_not_a_max_error(conn, env):
    shutil.rmtree(Path(reels.rcfg("demo")["stories"]) / "018-y" / "posters")
    with pytest.raises(ValueError, match=r"The book 018-y has no poster or film at .*018-y\. Mount the books drive"):
        units.book("demo", "018-y")
    out = flows.try_unit(conn, "demo", "write_script", params={}, model=None, candidates=1, judge=None, inputs=None,
                         brief={"book": "018-y"}, mode="rehearse", accept_usd=0)
    assert "Mount the books drive" in out["error"]


# ---- units: tried on their own ------------------------------------------------------------------------------------------

@needs_ffmpeg
@pytest.mark.parametrize("name, check", [
    ("write_script", lambda o: o["book"] == "014-x" and o["chapter"] == 2 and len(o["scenes"]) == 5 and "AI-generated" in o["posts"][0]["caption"]),
    ("split_scenes", lambda o: [s["n"] for s in o] == [1, 2, 3, 4, 5]),
    ("draw_picture", lambda o: o["kind"] == "picture" and o["path"].endswith(".png")),
    ("pick_moment", lambda o: o["kind"] == "film" and o["at"] >= reels.MIN_CUT_AT),
    ("speak", lambda o: o["path"].endswith(".mp3") and o["seconds"] > 1),
    ("render_clip", lambda o: o["path"].endswith("clip.mp4") and o["voiced"]),
])
def test_each_unit_rehearses_on_example_inputs_for_free(conn, env, name, check):
    out = flows.try_unit(conn, APP, name, brief=BRIEF)
    assert "error" not in out, out.get("error")
    assert check(out["output"]), out["output"]
    assert out["spent"] == [] and out["mode"] == "rehearse"
    assert bool(out["files"]) == (name in ("draw_picture", "speak", "render_clip"))  # what it made, and the example inputs made for it
    assert out["trace"][-1]["unit"] == name and out["trace"][-1]["usd"] == 0


@needs_ffmpeg
def test_join_and_check_rehearse_into_a_real_reel(conn, env):
    joined = flows.try_unit(conn, APP, "stitch", params={"min_s": 5, "max_s": 60}, brief={**BRIEF})
    assert "error" not in joined, joined.get("error")
    v = joined["output"]
    assert v["reasons"] == [] and 5 <= v["length_s"] <= 60 and Path(v["path"]).is_file()
    checked = flows.try_unit(conn, APP, "check_reel", inputs={"video": {**v, "limits": [5, 60]}}, brief=BRIEF)
    assert "error" not in checked, checked.get("error")
    assert checked["output"]["passed"], checked["output"]["reasons"]


NO_BOOK = {"book": None, "topic": "the cost of waiting to feel ready", "hook": "promise", "angle": "A promise opening", "channels": ["instagram", "youtube"]}


@needs_ffmpeg
def test_a_reel_with_no_book_opens_on_its_own_first_scene_which_is_its_cover(conn, env):
    script = flows.try_unit(conn, APP, "write_script", brief=NO_BOOK)
    assert "error" not in script, script.get("error")
    assert script["output"]["book"] is None and script["output"]["chapter"] is None
    yt = next(p for p in script["output"]["posts"] if p["channel"] == "youtube")["caption"]
    token = yt.split("ct=", 1)[1].split("&", 1)[0]
    assert token.startswith("yt-") and len(token) <= 30 and "/watch/" not in yt and "Watch the full book" not in yt  # the app's own page, with a per-post code
    joined = flows.try_unit(conn, APP, "stitch", params={"min_s": 5, "max_s": 60}, brief=NO_BOOK)
    v = joined["output"]
    assert "error" not in joined and v["poster9"] is None and v["poster3"].endswith("cover-3x4.png") and Path(v["poster3"]).is_file()
    assert v["reasons"] == [] and "poster.mp4" not in (Path(v["path"]).parent / "clips.txt").read_text()
    checked = flows.try_unit(conn, APP, "check_reel", inputs={"video": {**v, "limits": [5, 60]}, "script": script["output"]}, brief=NO_BOOK)
    assert checked["output"]["passed"], checked["output"]["reasons"]
    Path(v["poster3"]).unlink()
    again = flows.try_unit(conn, APP, "check_reel", inputs={"video": {**v, "limits": [5, 60]}, "script": script["output"]}, brief=NO_BOOK)
    assert "the reel has no cover: its first scene could not be cut" in again["output"]["reasons"]


def test_the_writer_of_a_reel_with_no_book_gets_its_subject_and_names_no_book(conn, env):
    w = units.writer_brief(conn, APP, NO_BOOK, 5, None)
    assert w["book"] is None and w["topic"] == NO_BOOK["topic"] and "chapters" not in json.dumps(w)
    units.check_script(script_reel(book=None, chapter=None, posts=[Post(channel="instagram", caption="c", title=""), Post(channel="youtube", caption="c", title="t")]),
                       NO_BOOK, {}, 3)
    with pytest.raises(ValueError, match="no book, but the writer named one"):
        units.check_script(script_reel(), NO_BOOK, {}, 3)
    assert "a short vertical reel" in units.picture_prompt({"image_prompt": "A door ajar"}, None, "Painterly.")
    assert units.title_of(APP, NO_BOOK) == NO_BOOK["topic"] and units.prompt_of(APP, units.TOPIC_PROMPT).endswith("reel-topic.md")


def test_a_flagged_script_is_rewritten_once_with_the_reason_before_anything_is_bought(conn, env, monkeypatch):
    asks, flags = [], [["claim RET: ...to be proven right..."], []]
    monkeypatch.setattr(units, "script_claims", lambda *a, **k: flags.pop(0))
    call = SimpleNamespace(rt=SimpleNamespace(app=APP, conn=conn, mission_id=None, mode="live"), inp={"brief": NO_BOOK}, params={"scenes": 3},
                           work=Path(env.cfg["render_dir"]), ask=lambda **kw: asks.append(kw.get("payload", {}).get("rejected")) or ScriptBatch(reels=[
                               script_reel(book=None, chapter=None, posts=[Post(channel="instagram", caption="c", title=""), Post(channel="youtube", caption="c", title="t")])]))
    out = units._script(call)
    assert out["book"] is None and asks[0] is None and asks[1]["lines"] == ["claim RET: ...to be proven right..."]
    flags[:] = [["x"], ["x"]]
    with pytest.raises(ValueError, match="flagged by the claims scan twice"):
        units._script(call)


def test_a_dry_try_shows_the_exact_request_and_its_worst_cost(conn, env):
    pic = flows.try_unit(conn, APP, "draw_picture", params={"quality": "medium"}, mode="dry",
                         inputs={"scene": {"n": 1, "image_prompt": "A lighthouse at dusk", "narration": "x", "on_screen": "y"}}, brief=BRIEF)
    w = pic["would"]
    assert (w["capability"], w["provider"], w["model"]) == ("image", "openai", "gpt-image-2.6-sunburst")
    assert "A lighthouse at dusk" in w["request"]["prompt"] and w["request"]["quality"] == "medium" and w["worst_usd"] > 0
    text = flows.try_unit(conn, APP, "write_script", model={"provider": "openai", "model": "openai:gpt-5.4-mini"}, mode="dry", brief=BRIEF)
    assert text["would"]["request"]["prompt"] == SCRIPT and text["would"]["provider"] == "openai" and text["worst_usd"] > 0
    claude = flows.try_unit(conn, APP, "write_script", mode="dry", brief=BRIEF)
    assert claude["would"]["provider"] == "anthropic" and claude["worst_usd"] == 0  # inside the Claude limit, not a buy


def test_a_live_try_needs_its_worst_cost_accepted_and_records_what_it_spent(conn, env, fakes):
    scene = {"scene": {"n": 1, "image_prompt": "A lighthouse at dusk", "narration": "x", "on_screen": "y"}}
    with pytest.raises(ValueError, match="Accept that amount"):
        flows.try_unit(conn, APP, "draw_picture", inputs=scene, brief=BRIEF, mode="live")
    out = flows.try_unit(conn, APP, "draw_picture", inputs=scene, brief=BRIEF, mode="live", accept_usd=0.5)
    assert out["output"]["path"].endswith("picture-1.png") and out["spent"] == [{"provider": "openai", "usd": 0.01, "what": "picture, scene 1"}]
    assert fakes.pictures[0]["max_usd"] == 0.5
    with pytest.raises(KeyError):
        flows.try_unit(conn, APP, "judge_picture")  # the judge is called by the runner, not tried alone
    with pytest.raises(ValueError, match="Extra inputs"):
        flows.try_unit(conn, APP, "speak", params={"speed": 2})


# ---- flows: units joined, checked by code ------------------------------------------------------------------------------

def test_the_presets_plan_and_repeat_scene_units_for_each_scene():
    p = flows.plan(flows.preset("images_voice"))
    by = {s["unit"]: s for s in p["steps"]}
    assert [s["unit"] for s in p["steps"]] == flows.PRESETS["images_voice"][3] and p["book"]
    assert by["draw_picture"]["for_each"] == "scenes" and by["draw_picture"]["out"] == "visuals"
    assert by["render_clip"]["for_each"] == "scenes" and by["render_clip"]["uses"] == ["voice"]
    assert by["write_script"]["model"] == {"provider": "anthropic", "model": "claude-sonnet-5-5", "source": None}
    assert by["stitch"]["for_each"] is None and by["stitch"]["out"] == "video"
    assert "pick_moment" in [s["unit"] for s in flows.plan(flows.preset("film_voice"))["steps"]]
    assert not flows.plan(flows.preset("images_silent"))["book"]


@pytest.mark.parametrize("steps, says", [
    (["nope"], "there is no unit 'nope'"),
    (["judge_picture"], "there is no unit 'judge_picture'"),
    (["draw_picture"], "needs scenes"),
    (["write_script", "draw_picture"], "needs scenes (the script's scenes in order), which no step before it makes. Put Split into scenes before it"),
    (["write_script", "split_scenes", "draw_picture", "pick_moment"], "visuals is already made by step 3"),
    (["write_script", "split_scenes", "draw_picture", "render_clip"], "never makes a video"),
    (["write_script", "split_scenes", "draw_picture", "render_clip", "stitch"], "Nothing is checked"),
    (["write_script", {"unit": "stitch", "for_each": "scenes"}], "cannot repeat for each item"),
    (["write_script", "split_scenes", {"unit": "draw_picture", "for_each": "script"}], "script is not a list"),
])
def test_plan_refuses_a_flow_that_cannot_run_in_plain_words(steps, says):
    with pytest.raises(ValueError) as e:
        plan(steps)
    assert says in str(e.value)


def test_plan_checks_each_steps_params_model_and_candidates():
    base = ["write_script", "split_scenes", "draw_picture", "speak", "render_clip", "stitch", "check_reel"]

    def with_(unit, **kw):
        return [{"unit": u, **(kw if u == unit else {})} for u in base]
    with pytest.raises(ValueError, match=r"Step 1 \(Write the film as text\): scenes"):
        plan(with_("write_script", params={"scenes": 20}))
    with pytest.raises(ValueError, match=r"Step 3 \(Draw the picture\): quality"):
        plan(with_("draw_picture", params={"quality": "ultra"}))
    with pytest.raises(ValueError, match="voice_id"):
        plan(with_("speak", params={"voice_id": "not-a-voice"}))
    with pytest.raises(ValueError, match="shortest reel must be shorter"):
        plan(with_("stitch", params={"min_s": 30, "max_s": 20}))
    with pytest.raises(ValueError, match="cartesia cannot do text"):
        plan(with_("write_script", model={"provider": "cartesia"}))
    with pytest.raises(ValueError, match="is code and calls no model"):
        plan(with_("split_scenes", model={"provider": "anthropic"}))
    with pytest.raises(ValueError, match="only a unit with a judge"):
        plan(with_("speak", candidates=2))
    with pytest.raises(ValueError, match="a judge needs 2 to 4"):
        plan(with_("draw_picture", judge={"provider": "anthropic"}))
    ok = plan(with_("draw_picture", candidates=3, model={"provider": "openai", "model": "gpt-image-2.5-flare"}, judge={"model": "claude-opus-5-5"}))
    pic = ok["steps"][2]
    assert pic["candidates"] == 3 and pic["model"]["model"] == "gpt-image-2.5-flare" and pic["judge"]["model"] == "claude-opus-5-5"


def scene_clip_part() -> dict:
    p = flows.plan(flows.preset("scene_clip"))
    return {**p, "id": "scene-clip", "version": 1, "name": "Scene clip"}


def test_a_part_names_its_inputs_and_is_used_as_one_step_for_each_scene():
    part = scene_clip_part()
    assert part["kind"] == "part" and part["inputs"] == ["scene", "brief"] and part["makes"] == "clip"
    p = plan(["write_script", "split_scenes", "part:scene-clip", "stitch", "check_reel"], parts=lambda pid: part if pid == "scene-clip" else None)
    step = p["steps"][2]
    assert step["for_each"] == "scenes" and step["out"] == "clips" and [s["unit"] for s in step["part"]["steps"]] == ["draw_picture", "speak", "render_clip"]
    with pytest.raises(ValueError, match="no part 'other'"):
        plan(["write_script", "split_scenes", "part:other", "stitch", "check_reel"])
    with pytest.raises(ValueError, match="cannot hold another part"):
        plan(["part:scene-clip"], kind="part")
    with pytest.raises(ValueError, match="settings live in its own steps"):
        plan(["write_script", "split_scenes", {"unit": "part:scene-clip", "params": {"x": 1}}, "stitch", "check_reel"], parts=lambda _: part)
    with pytest.raises(ValueError, match="does not book"):
        plan(["draw_picture"], kind="part", book=True)


def test_the_quote_counts_every_paid_call_at_its_worst():
    p = flows.plan(flows.preset("images_voice"))
    q = flows.quote(p, 2)
    each = adapters.ADAPTERS[("image", "openai")].worst("gpt-image-2", {"quality": "low"})
    assert q["openai"]["calls"] == 10 and q["openai"]["usd"] == pytest.approx(10 * each, abs=1e-3)
    assert q["cartesia"] == {"calls": 10, "usd": pytest.approx(10 * adapters.SPEECH_WORST), "what": ["10 x Say the narration (sonic-3.6)"]}
    assert "anthropic" not in q and None not in q  # Claude stays inside the card's Claude limit
    three = plan([{"unit": "write_script", "params": {"scenes": 4}, "model": {"provider": "openai"}}, "split_scenes",
                  {"unit": "draw_picture", "candidates": 3}, "render_clip", "stitch", "check_reel"])
    q3 = flows.quote(three, 1)
    assert q3["openai"]["calls"] == 1 + 12 and "cartesia" not in q3  # the script, and 4 scenes x 3 candidates


# ---- flows: rehearsed end to end, for $0 --------------------------------------------------------------------------------

@needs_ffmpeg
def test_a_whole_flow_rehearses_into_a_real_checked_reel(conn, env):
    out = flows.rehearse_flow(conn, APP, plan(SHORT), BRIEF)
    assert "error" not in out, out.get("error")
    assert out["checked"]["passed"], out["checked"]["reasons"]
    assert out["video"] == "6-stitch/reel.mp4" and len(out["art"]["clips"]) == 3
    root = flows.tries_dir(APP) / out["id"]
    assert flows.try_file(APP, out["id"], out["video"]) == (root / out["video"]).resolve()
    assert [t["unit"] for t in out["trace"]].count("draw_picture") == 3 and all(t.get("usd", 0) == 0 for t in out["trace"])
    with pytest.raises(KeyError):
        flows.try_file(APP, out["id"], "../../../etc/passwd")
    with pytest.raises(KeyError):
        flows.try_file(APP, "../x", "reel.mp4")


@needs_ffmpeg
def test_a_flow_using_a_part_and_the_part_alone_both_rehearse(conn, env):
    part = scene_clip_part()
    p = plan([{"unit": "write_script", "params": {"scenes": 3}}, "split_scenes", "part:scene-clip", {"unit": "stitch", "params": {"min_s": 5}},
              "check_reel"], parts=lambda _: part)
    out = flows.rehearse_flow(conn, APP, p, BRIEF)
    assert "error" not in out, out.get("error")
    assert out["checked"]["passed"] and len(out["art"]["clips"]) == 3
    alone = flows.rehearse_flow(conn, APP, part, BRIEF)
    assert "error" not in alone, alone.get("error")
    assert alone["art"]["clip"]["path"].endswith("clip.mp4")


def test_a_repeated_step_redoes_only_the_items_that_failed(tmp_path):
    calls = []

    def flaky(c):
        calls.append(c.index)
        if c.index == 1 and calls.count(1) == 1:
            raise RuntimeError("the second one failed once")
        return {"kind": "picture", "path": f"/p/{c.index}.png"}
    units.register(units.Unit("t_flaky", "Flaky", "x", ("scene",), "visual", flaky))
    try:
        st = plan(["write_script", "split_scenes", "t_flaky", "render_clip", "stitch", "check_reel"])["steps"][2]
        store = flows.MemoryStore({"scenes": [{"n": 1}, {"n": 2}, {"n": 3}]})
        run = flows.Run(adapters.Rt(None, APP, "rehearse", tmp_path), store)
        with pytest.raises(RuntimeError):
            flows.run_step(run, st, store.art, "k", tmp_path)
        assert calls == [0, 1]
        out = flows.run_step(run, st, store.art, "k", tmp_path)
        assert calls == [0, 1, 1, 2] and [v["path"] for v in out] == ["/p/0.png", "/p/1.png", "/p/2.png"]
        assert run.trace[1]["error"] == "the second one failed once"
    finally:
        UNITS.pop("t_flaky")


# ---- the store, the catalog -------------------------------------------------------------------------------------------

def test_save_versions_list_and_archive_flows_and_parts(conn, env):
    r = review_recipe(conn)
    assert (r["id"], r["version"], r["family"], r["kind"]) == ("short-review-reels", 1, "reels", "reel")
    again = recipes.save(conn, APP, {"name": "Short review reels", "note": "v2", "steps": SHORT}, r["id"])
    assert again["version"] == 2 and len(recipes.versions(conn, APP, r["id"])) == 2
    part = recipes.save(conn, APP, {"name": "Scene clip", "kind": "part", "steps": [{"unit": u} for u in flows.PART_PRESETS["scene_clip"][2]]})
    assert part["family"] == "part" and recipes.listing(conn, APP) == [recipes.get(conn, APP, r["id"])]
    uses = recipes.save(conn, APP, {"name": "Reels from scene clips", "book": True, "steps": [
        {"unit": "write_script", "params": {"scenes": 3}}, {"unit": "split_scenes"}, {"unit": "part:scene-clip"}, {"unit": "stitch"}, {"unit": "check_reel"}]})
    with pytest.raises(ValueError, match="used by Reels from scene clips"):
        recipes.archive(conn, APP, "scene-clip")
    recipes.archive(conn, APP, uses["id"])
    assert recipes.archive(conn, APP, "scene-clip")["archived"]
    with pytest.raises(ValueError, match="cannot become a part"):
        recipes.save(conn, APP, {"name": "Short review reels", "kind": "part", "steps": [{"unit": "speak"}]}, r["id"])
    with pytest.raises(ValueError, match="already called"):
        recipes.save(conn, APP, {"name": "short review reels", "steps": SHORT})
    with pytest.raises(KeyError):
        recipes.save(conn, APP, {"name": "Whatever", "steps": SHORT}, "nope")


def test_save_refuses_before_writing_anything(conn):
    with pytest.raises(ValueError, match="needs script"):
        recipes.save(conn, APP, {"name": "Broken", "steps": [{"unit": "split_scenes"}]})
    with pytest.raises(ValueError, match="steps"):
        recipes.save(conn, APP, {"name": "Empty", "steps": []})
    with pytest.raises(ValueError, match="Extra inputs"):
        recipes.save(conn, APP, {"name": "Odd", "steps": SHORT, "budget": 4})
    assert not conn.execute("SELECT 1 FROM recipe").fetchone()


def test_units_can_be_renamed_per_workspace_and_back(conn):
    assert recipes.rename_unit(conn, APP, "speak", "Narrate", "Cartesia, calm voice")["label"] == "Narrate"
    assert recipes.labels(conn, APP)["speak"] == "Narrate"
    assert recipes.rename_unit(conn, APP, "speak", "")["label"] == "Say the narration"
    with pytest.raises(KeyError):
        recipes.rename_unit(conn, APP, "judge_picture", "x")


def test_the_catalog_lists_units_models_presets_and_parts(conn, env):
    cat = recipes.catalog(conn, APP)
    assert {u["name"] for u in cat["units"]} == {n for n, u in UNITS.items() if not u.hidden}
    pic = next(u for u in cat["units"] if u["name"] == "draw_picture")
    assert pic["type"] == "unit.draw_picture" and pic["capability"] == "image" and pic["choices"][0]["provider"] == "openai"
    assert pic["params"]["quality"]["enum"] == ["low", "medium", "high"] and pic["defaults"]["size"] == "1024x1536"
    assert cat["models"]["text"][1]["provider"] == "openai" and "scene_clip" in cat["presets"] and cat["lists"]["scenes"] == "scene"
    checked = recipes.check(conn, APP, {"name": "Draft", "steps": SHORT})
    assert checked["ok"] and {c["source"] for c in checked["calls"]} == {None, "openai", "cartesia"} and checked["quote_one"]["openai"]["calls"] == 3
    assert recipes.check(conn, APP, {"name": "Draft", "steps": [{"unit": "speak"}]})["problem"].startswith("Step 1")


# ---- the card ---------------------------------------------------------------------------------------------------------

def test_the_still_template_makes_a_signed_card_with_one_buy_per_source(conn, env):
    card = templates.build_card(conn, APP, still_draft(per_day=1, days=2))
    assert types(card) == [*(f"unit.{u}" for u in flows.PRESETS["images_voice"][3]), "reels.book", "reels.measure", "reels.result"]
    buys = {b.provider: b for b in card.buys}
    assert set(buys) == {"openai", "cartesia"} and buys["cartesia"].max_usd == round(2 * 5 * adapters.SPEECH_WORST, 2)
    draw = next(s.input["step"] for s in card.steps if s.input.get("step", {}).get("unit") == "draw_picture")
    assert draw["model"]["model"] == "gpt-image-2.6-sunburst" and draw["params"]["quality"] == "medium"  # the workspace's `pictures`
    env.cfg.pop("pictures")
    plain = templates.build_card(conn, APP, still_draft(per_day=1, days=2))
    draw = next(s.input["step"] for s in plain.steps if s.input.get("step", {}).get("unit") == "draw_picture")
    assert {b.provider for b in plain.buys} == {"openai", "cartesia"} and draw["params"].get("quality", "low") == "low"  # else the capability's first
    assert buys["openai"].max_usd > {b.provider: b for b in plain.buys}["openai"].max_usd  # medium pictures are quoted higher than low
    first = card.steps[0].input
    assert first["recipe"]["name"] == "Images + voice" and first["brief"]["chapter"] == 2 and first["step"]["unit"] == "decode_source"
    assert card.checks == units.CHECK_NAMES and card.lock_keys


def test_a_template_built_from_units_makes_its_own_card_and_an_edit_never_changes_it(conn, env):
    r = review_recipe(conn)
    card = templates.build_card(conn, APP, still_draft(template=recipes.CUSTOM, params={"recipe": r["id"], "chapter": 2}))
    assert types(card) == [f"unit.{s['unit']}" for s in r["steps"]] and not card.publishes and not card.lock_keys
    assert card.steps[1].input["name"] == "Write it" and card.steps[1].input["step"]["params"] == {"scenes": 3}
    recipes.save(conn, APP, {"name": r["name"], "steps": SHORT}, r["id"])
    assert card.steps[1].input["step"]["params"] == {"scenes": 3}  # the card keeps what it was made with
    with pytest.raises(ValueError, match="no reel template"):
        templates.build_card(conn, APP, still_draft(template=recipes.CUSTOM, params={"recipe": "nope"}))


def daily_card(conn, **kw) -> str:
    d = Draft(**{**dict(template="reels.daily", title="A tension text_hook reel", why="w", channels=["instagram", "tiktok"], per_day=1, theme="mind",
                        books=["014-x"], formats=["text_hook"], hook_type="tension"), **kw})
    d = d.from_source("market", "mp_1", book="014-x", hook="tension", format="text_hook")
    return missions.propose(conn, app=APP, card=templates.build_card(conn, APP, d))


def test_a_waiting_card_switches_template_in_place_and_needs_a_new_yes(conn, env):
    mid = daily_card(conn)
    before = missions.get(conn, mid)
    brief, dropped = pipelines.brief_of(card_of(conn, mid))
    out = pipelines.rebuild(conn, APP, mid, to=recipes.STILL)
    assert out == {"id": mid, "replaced": False, "key": recipes.STILL, "brief": brief.model_dump(), "dropped": []}
    after, card = missions.get(conn, mid), card_of(conn, mid)
    assert after["status"] == "waiting" and after["template"] == recipes.STILL and after["card_sig"] != before["card_sig"]
    assert card["intake"]["reference"] == "mp_1" and card["steps"][0]["input"]["brief"]["hook"] == "tension"
    with pytest.raises(ValueError):
        missions.decide(conn, mid, "yes", before["card_sig"])


def test_the_brief_can_change_and_carries_into_the_new_card(conn, env):
    mid = daily_card(conn)
    pipelines.rebuild(conn, APP, mid, to=recipes.STILL)
    out = pipelines.rebuild(conn, APP, mid, changes={"chapter": 3, "angle": "Do the hard part first", "per_day": 2})
    assert out["brief"]["chapter"] == 3 and card_of(conn, mid)["steps"][0]["input"]["brief"]["angle"] == "Do the hard part first"
    with pytest.raises(ValueError, match="per_day"):
        pipelines.rebuild(conn, APP, mid, changes={"per_day": 9})
    with pytest.raises(ValueError, match="Nothing changed"):
        pipelines.rebuild(conn, APP, mid, changes={"chapter": 3})


def test_a_card_is_made_again_when_the_settings_it_was_made_from_change(conn, env):
    """A card keeps the plan it was made with; made again with no other change, it takes the workspace's settings as they are now."""
    mid = daily_card(conn)
    pipelines.rebuild(conn, APP, mid, to=recipes.STILL)
    draw = lambda: next(s["input"]["step"] for s in card_of(conn, mid)["steps"] if s["input"].get("step", {}).get("unit") == "draw_picture")
    assert draw()["model"]["model"] == "gpt-image-2.6-sunburst"
    with pytest.raises(ValueError, match="Nothing changed"):
        pipelines.rebuild(conn, APP, mid)
    env.cfg["pictures"] = {**env.cfg["pictures"], "model": "gpt-image-2.6-flare"}
    out = pipelines.rebuild(conn, APP, mid)
    assert out["replaced"] is False and draw()["model"]["model"] == "gpt-image-2.6-flare"


def test_a_replaced_card_keeps_the_channel_it_measures_on(conn, env):
    """An approved card that is made again closes as replaced: its own lock must not push the new card onto a channel another card is measuring."""
    from cc import db
    mid = daily_card(conn, channels=["instagram", "tiktok", "youtube"])
    pipelines.rebuild(conn, APP, mid, to=recipes.STILL)
    until = db.iso(db.utcnow() + timedelta(days=9))
    other = missions.create(conn, app=APP, lane="reels", title="another card measuring TikTok", card=card_of(conn, mid), status="running")
    missions.acquire_locks(conn, other, ["reels:tiktok"], until)
    out = pipelines.rebuild(conn, APP, mid)  # made again now that TikTok is taken: it moves to YouTube, the next channel where the audience is
    assert card_of(conn, mid)["lock_keys"] == ["reels:youtube"] and out["replaced"] is False
    conn.execute("UPDATE mission SET status='paused' WHERE id=?", (mid,))
    missions.acquire_locks(conn, mid, ["reels:youtube"], until)
    out = pipelines.rebuild(conn, APP, mid, changes={"angle": "Start before you feel ready"})
    assert out["replaced"] and card_of(conn, out["id"])["lock_keys"] == ["reels:youtube"]


def test_a_paused_card_is_replaced_and_switching_is_refused_when_it_cannot(conn, env):
    mid = daily_card(conn)
    conn.execute("UPDATE mission SET status='paused' WHERE id=?", (mid,))
    out = pipelines.rebuild(conn, APP, mid, to=recipes.STILL)
    assert out["replaced"] and missions.get(conn, mid)["decline_reason"] == "tweaked" and missions.get(conn, out["id"])["parent_id"] == mid
    other = daily_card(conn, title="Another")
    conn.execute("UPDATE mission SET status='running' WHERE id=?", (other,))
    with pytest.raises(ValueError, match="running now"):
        pipelines.rebuild(conn, APP, other, to=recipes.STILL)


def test_a_card_moves_to_a_template_built_from_units_and_back(conn, env):
    r = review_recipe(conn)
    mid = daily_card(conn)
    out = pipelines.rebuild(conn, APP, mid, to=f"recipe:{r['id']}")
    card = card_of(conn, mid)
    assert out["key"] == f"recipe:{r['id']}" and card["template"] == recipes.CUSTOM and pipelines.key_of(card) == f"recipe:{r['id']}"
    assert pipelines.rebuild(conn, APP, mid, to="reels.daily")["key"] == "reels.daily"


def test_a_missing_provider_key_stops_the_switch(conn, env, monkeypatch):
    monkeypatch.setattr(sources, "has_key", lambda s: s["id"] != "openai")
    mid = daily_card(conn)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        pipelines.rebuild(conn, APP, mid, to=recipes.STILL)
    assert missions.get(conn, mid)["template"] == "reels.daily"


def test_families_draw_each_template_as_its_units(conn, env):
    r = review_recipe(conn)
    recipes.rename_unit(conn, APP, "speak", "Narrate")
    fam = pipelines.families(conn, APP)[0]
    by = {m["key"]: m for m in fam["members"]}
    assert {"reels.daily", recipes.STILL, "studio.reel", f"recipe:{r['id']}"} <= set(by)
    still = by[recipes.STILL]["flow"]
    assert [s["type"] for s in still][:3] == ["unit.decode_source", "unit.write_script", "unit.split_scenes"] and still[-1]["type"] == "reels.result"
    script = next(s for s in still if s["unit"] == "write_script")
    assert script["prompt"] == SCRIPT and script["provider"] == "Anthropic Claude (claude-sonnet-5-5)" and script["block"]
    assert next(s for s in still if s["unit"] == "speak")["label"] == "Narrate"
    assert next(s for s in still if s["unit"] == "draw_picture")["for_each"] == "scenes"
    own = by[f"recipe:{r['id']}"]
    assert own["own"] and next(s for s in own["flow"] if s["unit"] == "write_script")["label"] == "Write it"
    assert next(s for s in own["flow"] if s["unit"] == "stitch")["settings"]["min_s"] == 5


# ---- the card, run through the real job queue ----------------------------------------------------------------------------

@pytest.fixture
def fakes(monkeypatch):
    """The writer and the judge (llm.call), OpenAI pictures and Cartesia voice, as fakes that record what they were sent and make real files."""
    got = SimpleNamespace(llm=[], pictures=[], voice=[], reels=[script_reel()], pick=1)

    def call(role, **kw):
        got.llm.append(kw)
        if kw["prompt_name"] == JUDGE:
            return SimpleNamespace(parsed=Pick(pick=got.pick, why="clearest subject"), cost_usd=0.0)
        return SimpleNamespace(parsed=ScriptBatch(reels=got.reels), cost_usd=0.0)

    def generate(conn, prompt, png, **kw):
        got.pictures.append({"prompt": prompt, **kw})
        Path(png).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=1024x1536", "-frames:v", "1", str(png)], check=True)
        return {"path": str(png), "cost_usd": 0.01, "model": "gpt-image-fake"}

    def cartesia(text, out, voice_id, model="sonic-3.6", http=None):
        got.voice.append({"text": text, "voice_id": voice_id})
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=2.5", str(out)], check=True)
        return 0.01

    monkeypatch.setattr(llm, "call", call)
    monkeypatch.setattr(images, "generate", generate)
    monkeypatch.setattr(adapters, "cartesia", cartesia)
    got.cartesia = cartesia
    return got


def start(conn, card) -> str:
    mid = missions.propose(conn, app=APP, card=card)
    missions.decide(conn, mid, "yes", missions.card_sig(card.model_dump()))
    missions.start(conn, mid)
    return mid


def run_all(conn, mid, most=14, now=None) -> list[tuple[str, str]]:
    for _ in range(most):
        if not jobs.run_due(conn, now=now, limit=1):
            break
    return [(r["type"], r["status"]) for r in conn.execute("SELECT type, status FROM job WHERE mission_id=? ORDER BY seq", (mid,))]


@needs_ffmpeg
def test_a_card_runs_its_units_from_brief_to_a_checked_reel(conn, env, fakes):
    """Decode, script, scenes, pictures, voice, scene clips, join (real ffmpeg), check: through the real queue, the paid calls faked."""
    market(conn)
    r = review_recipe(conn)
    d = still_draft(template=recipes.CUSTOM, params={"recipe": r["id"], "chapter": 2}).from_source("market", "mp_1", book="014-x", hook="tension")
    card = templates.build_card(conn, APP, d)
    mid = start(conn, card)
    ran = run_all(conn, mid)
    assert ran == [(f"unit.{s['unit']}", "done") for s in r["steps"]], ran

    sent = json.loads(fakes.llm[0]["user_content"])
    assert fakes.llm[0]["prompt_name"] == SCRIPT and sent["scenes"] == 3 and sent["reel"] == {"n": 1, "of": 1}
    assert sent["source"]["basis"] == "the card's market pattern" and len(sent["source"]["examples"]) == 2
    assert len(fakes.pictures) == 3 and all("No text" in p["prompt"] for p in fakes.pictures)
    assert fakes.pictures[0]["max_usd"] == pytest.approx(next(b.max_usd for b in card.buys if b.provider == "openai"))
    assert len(fakes.voice) == 3 and "scene number 2" in fakes.voice[1]["text"]

    a = conn.execute("SELECT * FROM asset WHERE mission_id=?", (mid,)).fetchone()
    tags = json.loads(a["tags"])
    assert a["status"] == "checked", tags.get("reasons")
    assert Path(a["path"]).is_file() and 5 <= tags["length_s"] <= 40 and len(tags["visuals"]) == 3 and len(tags["voice"]) == 3
    assert tags["spec"]["hook_text"] == "Stop waiting to feel ready." and "Demo" in tags["spec"]["posts"][0]["caption"]
    assert set(tags["art"]) == {"brief", "source", "script", "scenes", "visuals", "voices", "clips", "video"} and len(tags["items"]) == 9
    spent = {r["provider"]: round(r["s"], 2) for r in conn.execute("SELECT provider, SUM(usd) s FROM spend WHERE mission_id=? GROUP BY provider", (mid,))}
    assert spent.get("cartesia") == 0.03

    io = pipelines.step_io(conn, APP, mid)
    assert io["key"] == f"recipe:{r['id']}" and io["template_name"] == "Short review reels" and io["brief"]["book"] == "014-x"
    steps = {s["unit"]: s for s in io["steps"]}
    assert steps["write_script"]["label"] == "Write it" and steps["write_script"]["prompt"] == SCRIPT
    assert steps["speak"]["runs"][0]["spend"] == {"cartesia": 0.03} and steps["speak"]["for_each"] == "scenes"
    assert steps["stitch"]["settings"]["min_s"] == 5 and steps["decode_source"]["planned_input"]["brief"]["hook"] == "tension"
    assert io["assets"][0]["status"] == "checked" and len(io["assets"][0]["scenes"]) == 3 and io["assets"][0]["pictures"] == 3


@needs_ffmpeg
def test_candidates_are_judged_and_the_judges_pick_is_kept(conn, env, fakes):
    r = review_recipe(conn, "Judged", [{"unit": "write_script", "params": {"scenes": 3}}, {"unit": "split_scenes"},
                                       {"unit": "draw_picture", "candidates": 2}, {"unit": "render_clip", "params": {"words_on_screen": False}},
                                       {"unit": "stitch", "params": {"min_s": 5}}, {"unit": "check_reel"}])
    card = templates.build_card(conn, APP, still_draft(template=recipes.CUSTOM, params={"recipe": r["id"]}))
    assert next(b for b in card.buys if b.provider == "openai").what.startswith("6 x Draw the picture")
    mid = start(conn, card)
    assert all(s == "done" for _, s in run_all(conn, mid))
    art = json.loads(conn.execute("SELECT tags FROM asset WHERE mission_id=?", (mid,)).fetchone()["tags"])["art"]
    assert len(fakes.pictures) == 6 and sum(1 for c in fakes.llm if c["prompt_name"] == JUDGE) == 3
    v = art["visuals"][0]
    assert v["path"].endswith("picture-2.png") and v["picked"]["why"] == "clearest subject" and len(v["candidates"]) == 2
    judged = next(c for c in fakes.llm if c["prompt_name"] == JUDGE)
    assert len(judged["images"]) == 2 and json.loads(judged["user_content"])["candidates"] == 2


@needs_ffmpeg
def test_a_film_reel_survives_a_refused_voice_and_redoes_only_what_failed(conn, env, fakes, monkeypatch):
    r = review_recipe(conn, "Film reels", [{"unit": "write_script", "params": {"scenes": 3}}, {"unit": "split_scenes"}, {"unit": "speak"},
                                           {"unit": "pick_moment"}, {"unit": "render_clip"}, {"unit": "stitch", "params": {"min_s": 5}}, {"unit": "check_reel"}])
    mid = start(conn, templates.build_card(conn, APP, still_draft(template=recipes.CUSTOM, params={"recipe": r["id"]})))
    seen = []

    def once_refused(text, out, voice_id, model="sonic-3.6", http=None):
        seen.append(text)
        if len(seen) == 2:
            raise adapters.Refused("Cartesia refused the voice: HTTP 422")
        return fakes.cartesia(text, out, voice_id)
    monkeypatch.setattr(adapters, "cartesia", once_refused)
    for _ in range(3):
        jobs.run_due(conn, limit=1)  # script, scenes, voice: the second scene refused
    voice = conn.execute("SELECT status, error, output FROM job WHERE mission_id=? AND type='unit.speak'", (mid,)).fetchone()
    assert voice["status"] == "queued" and "HTTP 422" in voice["error"]
    assert not (json.loads(voice["output"] or "{}").get("_pending") or {})  # nothing left waiting for a look
    assert run_all(conn, mid, now=datetime.now(timezone.utc) + timedelta(hours=1))[-1] == ("unit.check_reel", "done")
    assert len(seen) == 4  # scene 1 once, scene 2 refused then made, scene 3 once
    a = conn.execute("SELECT * FROM asset WHERE mission_id=?", (mid,)).fetchone()
    tags = json.loads(a["tags"])
    ats = [v["at"] for v in tags["visuals"]]
    assert [v["kind"] for v in tags["visuals"]] == ["film"] * 3 and ats == sorted(ats) and len(set(ats)) == 3 and ats[0] >= reels.MIN_CUT_AT
    assert a["status"] == "checked", tags.get("reasons")


def test_the_voice_pauses_when_the_quote_is_spent(conn, env, fakes):
    r = review_recipe(conn)
    mid = start(conn, templates.build_card(conn, APP, still_draft(template=recipes.CUSTOM, params={"recipe": r["id"]})))
    conn.execute("INSERT INTO spend(app, mission_id, provider, usd, at) VALUES(?,?,?,?,?)", (APP, mid, "cartesia", 0.5, "2026-12-07T00:00:00Z"))
    conn.execute("INSERT INTO spend(app, mission_id, provider, usd, at) VALUES(?,?,?,?,?)", (APP, mid, "openai", 0.5, "2026-12-07T00:00:00Z"))
    for _ in range(4):  # decode, script, scenes, pictures
        jobs.run_due(conn, limit=1)
    assert missions.get(conn, mid)["status"] == "paused" and not fakes.pictures


def test_a_dry_run_says_what_a_step_would_do_and_calls_nothing(conn, env, fakes):
    r = review_recipe(conn)
    mid = start(conn, templates.build_card(conn, APP, still_draft(template=recipes.CUSTOM, params={"recipe": r["id"]})))
    step = card_of(conn, mid)["steps"][3]
    jid = jobs.enqueue(conn, step["type"], step["input"], app=APP, mission_id=mid, idem_key=f"{mid}:1:9:dry", dry_run=True)
    row = conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone()
    out = recipes.run_card_step(jobs.Ctx(conn, row, json.loads(row["input"]), True, config.cfg()))
    assert out["would_run"] == "Draw the picture" and out["for_each"] == "scenes" and out["paid_calls"][0]["source"] == "openai"
    assert not fakes.pictures and not conn.execute("SELECT 1 FROM asset WHERE mission_id=?", (mid,)).fetchone()


# ---- editing a prompt ---------------------------------------------------------------------------------------------------

class FakeLangfuse:
    def __init__(self):
        self.sent = []

    def request(self, method, path, body):
        self.sent.append((method, path, body))
        return {"version": 7}


def test_a_prompt_edit_becomes_a_new_production_version(conn, monkeypatch):
    lf = FakeLangfuse()
    monkeypatch.setattr(llm, "_lf", lambda: (lf, None))
    monkeypatch.setattr(config, "drive_available", lambda: True)
    body = "You write short vertical reels about a book. " * 4
    out = prompt_edit.save(conn, APP, SCRIPT, body, "Tighter hooks")
    assert out["version"] == 7 and out["source"] == "Langfuse"
    method, path, sent = lf.sent[0]
    assert (method, path) == ("POST", "/api/public/v2/prompts") and sent["name"] == SCRIPT and sent["labels"] == ["production"]
    assert prompt_edit.save(conn, APP, JUDGE, "Pick the best picture of the scene for a vertical reel. " * 2)["version"] == 7


def test_a_prompt_edit_is_refused_in_plain_words(conn, monkeypatch):
    lf = FakeLangfuse()
    monkeypatch.setattr(llm, "_lf", lambda: (lf, None))
    monkeypatch.setattr(config, "drive_available", lambda: True)
    with pytest.raises(KeyError):
        prompt_edit.save(conn, APP, "projects/other/not-ours.md", "x" * 100)
    with pytest.raises(ValueError, match="40 to"):
        prompt_edit.save(conn, APP, SCRIPT, "too short")
    with pytest.raises(ValueError, match="key or token"):
        prompt_edit.save(conn, APP, SCRIPT, "Use this key please: sk-ant-api03-" + "a" * 40 + " and write reels about books.")
    current, _, _ = llm.resolve_prompt(SCRIPT)
    with pytest.raises(ValueError, match="Nothing changed"):
        prompt_edit.save(conn, APP, SCRIPT, current)
    monkeypatch.setattr(config, "drive_available", lambda: False)
    with pytest.raises(prompt_edit.Unavailable, match="not mounted"):
        prompt_edit.save(conn, APP, SCRIPT, "A new wording for the reel writer, long enough to be a prompt. " * 2)
    assert not lf.sent


# ---- the web routes ------------------------------------------------------------------------------------------------------

@pytest.fixture
def web(conn, tmp_path, monkeypatch, env):
    from cc.web import create_app
    monkeypatch.setitem(config.cfg(), "drive_root", str(tmp_path / "drive"))
    (tmp_path / "drive" / "store").mkdir(parents=True)
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    token = (config.db_path().parent / "web.token").read_text().strip()
    return client, {"X-CC-Token": token, "Origin": f"http://127.0.0.1:{config.cfg()['port']}"}


def test_the_routes_list_save_rename_and_switch(conn, web):
    client, h = web
    cat = client.get("/api/v1/units", params={"app": APP}).json()
    assert "draw_picture" in {u["name"] for u in cat["units"]} and cat["recipes"] == []
    bad = client.post("/api/recipes", json={"app": APP, "recipe": {"name": "Broken", "steps": [{"unit": "speak"}]}}, headers=h)
    assert bad.status_code == 409 and "needs scenes" in bad.json()["detail"]
    assert client.post("/api/recipes", json={"app": APP, "recipe": {"name": "No auth", "steps": []}}).status_code in (401, 403)
    made = client.post("/api/recipes", json={"app": APP, "recipe": {"name": "Pictures and voice", "steps": SHORT}}, headers=h)
    assert made.status_code == 200, made.text
    rid = made.json()["recipe"]["id"]
    assert client.get(f"/api/v1/recipes/{rid}", params={"app": APP}).json()["recipe"]["version"] == 1
    assert client.post("/api/recipes/nope", json={"app": APP, "recipe": {"name": "Whatever", "steps": SHORT}}, headers=h).status_code == 404
    named = client.post("/api/units/speak/name", json={"app": APP, "name": "Narrate"}, headers=h)
    assert named.json()["unit"]["label"] == "Narrate"
    assert client.post("/api/units/nope/name", json={"app": APP, "name": "x"}, headers=h).json()["detail"] == "No such unit"
    checked = client.post("/api/flows/check", json={"app": APP, "flow": {"name": "Draft", "steps": [{"unit": "speak"}]}}, headers=h).json()
    assert not checked["ok"] and "needs scenes" in checked["problem"]

    mid = daily_card(conn)
    moved = client.post(f"/api/missions/{mid}/template", json={"app": APP, "to": f"recipe:{rid}"}, headers=h)
    assert moved.status_code == 200 and moved.json()["key"] == f"recipe:{rid}"
    io = client.get(f"/api/v1/missions/{mid}/io", params={"app": APP}).json()
    assert io["steps"][2]["label"] == "Draw the picture" and io["steps"][3]["label"] == "Narrate" and io["steps"][2]["for_each"] == "scenes"
    assert client.get("/api/v1/missions/m_nope/io", params={"app": APP}).status_code == 404


@needs_ffmpeg
def test_the_routes_try_a_unit_and_rehearse_a_flow(conn, web):
    client, h = web
    tried = client.post("/api/units/draw_picture/try", json={"app": APP, "brief": BRIEF}, headers=h)
    assert tried.status_code == 200, tried.text
    t = tried.json()["try"]
    pic = next(f["path"] for f in t["files"] if f["path"].startswith("run/"))
    got = client.get(f"/media/try/{APP}/{t['id']}/{pic}")
    assert got.status_code == 200 and got.headers["content-type"] == "image/png"
    assert client.get(f"/media/try/{APP}/{t['id']}/..%2F..%2Fweb.token").status_code == 404
    assert client.post("/api/units/nope/try", json={"app": APP}, headers=h).status_code == 404
    live = client.post("/api/units/draw_picture/try", json={"app": APP, "brief": BRIEF, "mode": "live"}, headers=h)
    assert live.status_code == 409 and "Accept that amount" in live.json()["detail"]
    reh = client.post("/api/flows/rehearse", json={"app": APP, "flow": {"name": "Draft", "steps": SHORT}, "brief": BRIEF}, headers=h)
    assert reh.status_code == 200, reh.text
    r = reh.json()["rehearsal"]
    assert r["checked"]["passed"] and client.get(f"/media/try/{APP}/{r['id']}/{r['video']}").headers["content-type"] == "video/mp4"
    assert client.post("/api/flows/rehearse", json={"app": APP, "recipe": "nope"}, headers=h).status_code == 404
