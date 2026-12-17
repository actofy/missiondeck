"""The `glimpse` and `list` formats: the film is a glimpse, not the video. Specs only (no render): segment counts and lengths, overlay timing, numbered lines."""
import json
import shutil
from pathlib import Path

import pytest
from test_reels import NOW, asset_rows, call, env, mission, reel, tags_of  # noqa: F401  (env is a fixture: the fake drive with two books)

from cc import config, jobs, mix, reels

BOOK = "014-x"
FPS = 24


def make_clean(env, book=BOOK, chapters=(1, 2, 3)):
    post = env.tmp / "stories" / book / "film/03-post"
    for n in chapters:
        shutil.copyfile(post / f"chapter-0{n}-v1.mp4", post / f"chapter-0{n}-v1-clean.mp4")


def spec_of(fmt, **kw):
    return {"book": BOOK, "chapter": 1, "format": fmt, "hook_text": "Why do smart people fail?", "on_screen_lines": ["First idea", "Second idea", "Third idea"],
            "ending_text": "Start free with a preview", **kw}


def build(env, spec):
    return reels._cut_spec(env.cfg, reels.book_info(env.cfg, spec["book"]), spec, env.tmp / "out.mp4")


def length(seg):
    return seg["b"] - seg["a"]


def test_glimpse_spec_is_fast_cuts_then_one_excerpt_with_the_title_and_the_closing_line(env):
    make_clean(env)
    cut = build(env, spec_of("glimpse"))
    cuts, excerpt = cut["segments"][:-1], cut["segments"][-1]
    assert len(cuts) == reels.CUT_N == 4 and cut["poster_secs"] == reels.GLIMPSE_POSTER_S == 0.5
    assert all(c["mute"] and c["master"].endswith("-clean.mp4") and c["a"] >= reels.MIN_CUT_AT for c in cuts)  # clean masters, never a film's first seconds
    assert len({(c["master"], c["a"]) for c in cuts}) == 4 and len({c["master"] for c in cuts}) >= 2  # spread-out moments, more than one film
    assert [round(length(c), 3) for c in cuts] == [1.125, 0.625, 0.625, 0.625]  # the poster covers the first cut's opening half second: 0.625 s each on screen
    opening = sum(length(c) for c in cuts)
    assert opening == pytest.approx(3.0) and not excerpt.get("mute") and 5.0 <= length(excerpt) <= 8.0 and excerpt["a"] % 3 == 0 and excerpt["b"] % 3 == 0  # whole cues
    assert cut["duration"] == pytest.approx(opening + length(excerpt)) and 8 <= cut["duration"] <= 14
    hook, title, ending = cut["overlays"]
    assert hook["text"].replace("\n", " ") == "Why do smart people fail?" and hook["size"] >= 80 and hook["start"] < 0.5 and 2.5 <= hook["end"] <= 3.0
    assert title["text"].replace("\n", " ") == "X" and title["y"] == "h*0.07"  # the book's title (fixture folder has no title: the slug's words)
    assert title["start"] >= opening and title["end"] <= cut["duration"]
    assert ending["text"] == "Start free with a preview" and ending["end"] <= cut["duration"] and cut["duration"] - ending["start"] <= 2.7
    assert not any(o["text"].startswith(("1.", "2.")) for o in cut["overlays"])  # a glimpse draws no numbered lines


def test_glimpse_without_the_closing_line_has_no_closing_overlay(env):
    make_clean(env)
    cut = build(env, {k: v for k, v in spec_of("glimpse").items() if k != "ending_text"})
    assert len(cut["overlays"]) == 2


def test_glimpse_title_is_the_books_own_title(env):
    make_clean(env)
    (env.tmp / "stories" / BOOK / "book.json").write_text(json.dumps({"title": "14. The Print Shop", "category": "Mind & Relationships"}))
    assert build(env, spec_of("glimpse"))["overlays"][1]["text"].replace("\n", " ") == "The Print Shop"


def test_glimpse_without_clean_masters_falls_back_to_the_poster_and_one_excerpt_and_draws_no_title(env):
    info = reels.book_info(env.cfg, BOOK)
    spec = spec_of("glimpse")
    cut = build(env, spec)
    assert not reels.lines_drawn(info, spec) and len(cut["segments"]) == 1 and cut["poster_secs"] == reels.POSTER_S
    assert not cut["segments"][0]["master"].endswith("-clean.mp4") and [o["text"] for o in cut["overlays"]][1:] == ["Start free with a preview"]
    make_clean(env, chapters=(2, 3))  # the excerpt's own chapter has none: still no title over burned-in captions
    assert not reels.lines_drawn(info, spec) and len(build(env, spec)["segments"]) == 1
    make_clean(env, chapters=(1,))
    assert reels.lines_drawn(info, spec) and len(build(env, spec)["segments"]) == 5


def test_glimpse_cuts_use_only_clean_chapters(env):
    make_clean(env, chapters=(1, 3))
    cut = build(env, spec_of("glimpse"))
    assert all("chapter-02" not in s["master"] for s in cut["segments"]) and len(cut["segments"]) == 5


def test_list_spec_is_an_opener_then_three_numbered_ideas_from_three_chapters_then_the_closing_line(env):
    make_clean(env)
    cut = build(env, spec_of("list"))
    opener, ideas = cut["segments"][0], cut["segments"][1:]
    assert cut["poster_secs"] == reels.LIST_POSTER_S and opener["mute"] and length(opener) == pytest.approx(2.5) and opener["a"] >= reels.MIN_CUT_AT
    assert len(ideas) == 3 and len({s["master"] for s in ideas}) == 3 and all(s["master"].endswith("-clean.mp4") and not s.get("mute") for s in ideas)
    assert all(4.0 <= length(s) <= 6.0 and s["a"] % 3 == 0 and s["b"] % 3 == 0 for s in ideas)  # whole cues
    assert cut["duration"] == pytest.approx(2.5 + sum(length(s) for s in ideas)) and 14 <= cut["duration"] <= 24
    hook, *numbered, ending = cut["overlays"]
    assert hook["start"] < 0.5 and hook["end"] == 2.3 and hook["size"] >= 80
    assert [o["text"].replace("\n", " ") for o in numbered] == ["1. First idea", "2. Second idea", "3. Third idea"] and all(o["size"] >= 60 for o in numbered)
    t = 2.5
    for o, s in zip(numbered, ideas):  # each numbered line sits inside its own excerpt
        assert t <= o["start"] < o["end"] <= t + length(s)
        t += length(s)
    assert ending["text"] == "Start free with a preview" and ending["start"] >= t - 2.6 - 0.01 and ending["end"] <= cut["duration"]


def test_list_is_refused_without_three_lines_three_chapters_or_clean_masters(env):
    make_clean(env)
    info = reels.book_info(env.cfg, BOOK)
    with pytest.raises(ValueError, match="three on-screen lines, this one has 2"):
        build(env, spec_of("list", on_screen_lines=["a", "b"]))
    assert reels.list_problem(info, spec_of("list", on_screen_lines=[])) == "a list reel needs three on-screen lines, this one has 0"
    assert reels.list_problem(info, spec_of("list")) is None and reels.list_problem(info, spec_of("promo", on_screen_lines=[])) is None
    short = {**info, "chapters": {1: "a", 2: "b"}}
    assert "three chapters" in reels.list_problem(short, spec_of("list"))
    shutil.rmtree(env.tmp / "stories" / BOOK / "film/03-post/chapter-02-v1-clean.mp4", ignore_errors=True)
    (env.tmp / "stories" / BOOK / "film/03-post/chapter-02-v1-clean.mp4").unlink()
    assert not reels.lines_drawn(info, spec_of("list"))
    with pytest.raises(ValueError, match="clean masters"):
        build(env, spec_of("list"))


def test_lines_drawn_follows_the_chapters_each_new_format_draws_from(env):
    info = reels.book_info(env.cfg, BOOK)
    assert not reels.lines_drawn(info, spec_of("list")) and not reels.lines_drawn(info, spec_of("glimpse"))
    make_clean(env, chapters=(1,))
    assert reels.lines_drawn(info, spec_of("glimpse")) and reels.lines_drawn(info, spec_of("text_hook")) and not reels.lines_drawn(info, spec_of("list"))
    make_clean(env, chapters=(2, 3))
    assert reels.lines_drawn(info, spec_of("list")) and reels._cut_chapters(info, spec_of("list")) == [1, 2, 3]
    assert reels._cut_chapters(info, spec_of("glimpse"))[0] == 1 and set(reels._cut_chapters(info, spec_of("glimpse"))) == {1, 2, 3}


def test_spoken_text_is_only_the_excerpts_with_sound(env):
    make_clean(env)
    g = reels.spoken_text(env.cfg, spec_of("glimpse"), env.tmp)
    ls = reels.spoken_text(env.cfg, spec_of("list"), env.tmp)
    assert g and len(g.split()) == 4 and len(ls.split()) >= 6  # cue words: "cue N" per 3-s cue
    assert reels.spoken_text(env.cfg, spec_of("list", on_screen_lines=["a"]), env.tmp) == ""


def test_the_vision_check_is_told_what_each_new_format_draws(conn, env, monkeypatch):
    seen = []
    monkeypatch.setattr(reels, "_frames", lambda video: [("image/jpeg", b"x")] * 4)
    monkeypatch.setattr(reels.llm, "call", lambda role, **kw: seen.append(json.loads(kw["user_content"])) or type("R", (), {"parsed": reels.Vision(ok=True, problems=[])})())
    for fmt in ("glimpse", "list"):
        reels._vision(conn, "demo", "m", Path("x.mp4"), spec_of(fmt, lines_drawn=True))
    reels._vision(conn, "demo", "m", Path("x.mp4"), spec_of("glimpse", lines_drawn=False))
    g, l, plain = (s["format_shows"] for s in seen)
    assert "fast cuts" in g and "title" in g and "closing line" in g and "numbered" in l and "three short excerpts" in l
    assert "fast cuts" not in plain and "burned-in captions" in plain and "title" not in plain
    assert all(s["opening_line"] == "Why do smart people fail?" for s in seen)


def written(conn, env, monkeypatch, fmt, lines):
    from test_reels import batch_llm
    batch_llm(monkeypatch, [reel(fmt=fmt, hook="A hook for the poster.", on_screen_lines=lines)])
    mid = mission(conn, per_day=1)
    key = f"{mid}:1:0:reels.write"
    return mid, key


def test_write_refuses_a_list_reel_with_fewer_than_three_lines_and_takes_one_with_three(conn, env, monkeypatch):
    mid, key = written(conn, env, monkeypatch, "list", ["One", "Two"])
    inp = {"books": ["014-x"], "formats": ["list"], "channels": ["instagram", "tiktok"], "per_day": 1}
    with pytest.raises(ValueError, match="three on-screen lines"):
        call(conn, reels.write, mid, inp, key=key)
    assert not asset_rows(conn)
    conn.execute("UPDATE mission SET status='done' WHERE status IN ('approved','running','paused')")  # the same work twice at once is refused
    mid, key = written(conn, env, monkeypatch, "list", ["One", "Two", "Three"])
    assert call(conn, reels.write, mid, inp, key=key)["written"] == 1


def test_render_holds_a_list_reel_whose_masters_are_not_clean_and_renders_the_rest(conn, env, monkeypatch):
    from test_reels import batch_llm
    batch_llm(monkeypatch, [reel(fmt="list", hook="List hook."), reel(book="018-y", fmt="glimpse", hook="Glimpse hook.")])
    make_clean(env, "018-y")
    env.cfg["formats"]["glimpse"].update(min_s=10, max_s=60)  # the fake renderer copies a 25 s sample
    mid = mission(conn, per_day=2)
    inp = {"books": ["014-x", "018-y"], "formats": ["list", "glimpse"], "channels": ["instagram", "tiktok"], "per_day": 2}
    call(conn, reels.write, mid, inp, key=f"{mid}:1:0:reels.write")
    call(conn, reels.render, mid, key=f"{mid}:1:1:reels.render")
    a = asset_rows(conn)
    lst, gl = tags_of(a[f"{mid}-d1-0"]), tags_of(a[f"{mid}-d1-1"])
    assert a[f"{mid}-d1-0"]["status"] == "held" and "clean masters" in lst["reasons"][0]
    assert a[f"{mid}-d1-1"]["status"] == "rendered" and gl["lines_drawn"] is True and gl["music"]
    spec = json.loads((Path(env.cfg["render_dir"]) / mid / f"{mid}-d1-1/spec.json").read_text())
    assert len(spec["segments"]) == 5 and spec["poster_secs"] == 0.5


def test_config_has_both_formats_with_ranges_the_specs_fit_and_glimpse_is_a_default(env):
    cfg = config.yaml.safe_load((config.ROOT / "apps/demo.reels.yaml").read_text()) if hasattr(config, "yaml") else __import__("yaml").safe_load((config.ROOT / "apps/demo.reels.yaml").read_text())
    assert {"glimpse", "list"} <= set(cfg["formats"]) and "glimpse" in cfg["default_formats"] and "list" not in cfg["default_formats"]
    make_clean(env)
    for fmt in ("glimpse", "list"):
        f = cfg["formats"][fmt]
        assert f["min_s"] <= build(env, spec_of(fmt))["duration"] <= f["max_s"]
        assert fmt in reels.FORMAT_SHOWS and reels.FORMAT_SHOWS[fmt]["hook"]


def test_the_mixer_offers_glimpse_but_not_list_and_the_old_formats_are_unchanged(env):
    assert mix.hook_formats(env.cfg) == ["promo", "text_hook", "glimpse"]
    assert "list" not in mix.hook_formats(env.cfg) and "list" in reels.FORMAT_SHOWS


def test_the_four_old_formats_build_exactly_as_before(env):
    make_clean(env)
    th, pr = build(env, spec_of("text_hook")), build(env, spec_of("promo"))
    assert th["poster_secs"] == pr["poster_secs"] == 2.5 and len(th["segments"]) == 1 and len(pr["segments"]) == 3
    assert length(th["segments"][0]) >= 18 and all(length(s) >= 7 for s in pr["segments"]) and not any(s.get("mute") for s in th["segments"] + pr["segments"])
    assert [o["text"].replace("\n", " ") for o in pr["overlays"]][1:4] == ["First idea", "Second idea", "Third idea"]
    assert reels._cut_chapters(reels.book_info(env.cfg, BOOK), spec_of("text_hook")) == [1] and reels._cut_chapters(reels.book_info(env.cfg, BOOK), spec_of("promo")) == [1, 2, 3]
    assert set(reels.FORMAT_SHOWS) >= {"clip", "promo", "text_hook", "motion"} and reels.FORMAT_SHOWS["clip"]["hook"] is False and reels.FORMAT_SHOWS["motion"]["hook"] is False
    assert "plain" not in reels.FORMAT_SHOWS["promo"] and "plain" not in reels.FORMAT_SHOWS["text_hook"]



def test_the_vision_check_is_told_the_poster_carries_the_title_and_the_hook_is_one_box(env):
    """The poster art has the book's title in large type and the hook is one boxed overlay below the middle (`_cut_spec`). Saying "the opening line
    in large type" made the vision check read title + hook box as stacked captions and hold a good text_hook reel."""
    hook = build(env, spec_of("text_hook"))["overlays"][0]
    assert hook["y"] == "h*0.55" and hook["start"] < 1  # the box the description names: below the middle, from the start
    for fmt in ("promo", "text_hook"):
        shows = reels.FORMAT_SHOWS[fmt]["shows"]
        assert "title in large type" in shows and "one boxed caption" in shows and "not stacked captions" in shows
        assert "opening line in large type" not in shows
