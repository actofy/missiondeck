import base64
import json
import shutil
import subprocess

import httpx
import pytest

from cc import cli, config, covers, db, openai_api, pricing, reels, units

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="the words on a cover are set with ffmpeg")

PRICES = {"image": {"gpt-image-2": [5.0, 8.0, 30.0]}, "worst_output_tokens": {"low": 1000, "medium": 3000, "high": 8000}}


def picture(path, colour="0xE9D8B4"):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s=1024x1536", "-frames:v", "1", str(path)], check=True)
    return path


def size_of(path) -> str:
    return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path)],
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def shelf(conn, tmp_path, monkeypatch):
    """Two books of one category on a shelf, the workspace's own cover settings with this machine's typeface, and an allowed, priced picture model."""
    stories = tmp_path / "stories"
    for slug, title, author in (("002-5-am-club", "2. The 5 AM Club", "Robin Sharma"), ("005-deep-work", "5. Deep Work", "Cal Newport")):
        (stories / slug).mkdir(parents=True)
        (stories / slug / "book.json").write_text(json.dumps({"title": title, "author": author, "category": "Habits & Mindset"}))
    monkeypatch.setattr(reels, "rcfg", lambda app: {"stories": str(stories), "pictures": {"model": "gpt-image-2", "quality": "medium"}})
    cfg = {**config.app_yaml("demo", "covers"), "dir": str(tmp_path / "covers"), "fonts": dict.fromkeys(("label", "title", "author"), units.font())}
    monkeypatch.setattr(covers, "ccfg", lambda app: cfg)
    c = config.cfg()
    monkeypatch.setitem(c, "caps_monthly_usd", {"anthropic": 60, "openai": 5})
    monkeypatch.setitem(pricing.RATES, "openai", {**pricing.RATES["openai"], **PRICES})
    with open(c["env_file"], "a") as f:
        f.write("OPENAI_API_KEY=sk-proj-test-0123456789abcdef\n")
    monkeypatch.setattr(openai_api, "allowed_models", lambda client=None, refresh=False: ["gpt-image-2"])
    return cfg


def model(tmp_path, seen):
    png = picture(tmp_path / "model.png").read_bytes()

    def handler(r):
        seen.append(json.loads(r.content))
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png).decode()}],
                                         "usage": {"input_tokens": 100, "input_tokens_details": {"text_tokens": 100, "image_tokens": 0}, "output_tokens": 272}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def nothing():
    return httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("paid call")))


def spent(conn) -> float:
    return conn.execute("SELECT COALESCE(SUM(usd), 0) FROM spend").fetchone()[0]


SUN, DESK = "a rising sun over low hills", "a tidy wooden desk with one lamp"


def test_a_title_is_set_as_large_as_fits_and_a_long_one_wraps_smaller(shelf):
    big, one = covers.fit(shelf, "Grit")
    small, many = covers.fit(shelf, "The Subtle Art of Not Giving a Damn About Anything at All Today")
    assert one == ["Grit"] and big == max(shelf["title"]["sizes"])
    assert small < big and 1 < len(many) <= shelf["title"]["max_lines"] and " ".join(many).startswith("The Subtle Art")
    room = shelf["canvas"]["width"] - 2 * shelf["words"]["side"]
    assert all(covers._at(covers._ink(shelf["fonts"]["title"], line)[1], small) <= room for line in many)
    assert covers._rows(shelf, small, len(many))["author"] <= shelf["words"]["end"]  # the author stays above the picture's subject
    with pytest.raises(ValueError, match="does not fit"):
        covers.fit(shelf, " ".join(["Extraordinarily"] * 40))
    wide = {"The": 300, "Psychology": 700, "of": 150, "Money": 400}  # widths at the largest size; a space is 50
    measure = lambda scale: lambda s: round(scale * (sum(wide[w] for w in s.split()) + 50 * s.count(" ")))
    assert covers._wrap(list(wide), measure(1.0), 912) == ["The", "Psychology", "of Money"] and covers._stub(["The", "Psychology", "of Money"])
    assert covers._wrap(list(wide), measure(0.8), 912) == ["The Psychology", "of Money"]  # one size down: no word left alone, and balanced
    assert not covers._stub(["Tao Te", "Ching"]) and not covers._stub(["Grit"])
    assert covers._wrap("The 5 AM Club".split(), lambda s: 100 * len(s), 800) == ["The 5 AM", "Club"]  # not "The 5 / AM Club": a number keeps its word


def test_the_ink_is_dark_on_a_light_picture_and_light_on_a_dark_one(shelf, tmp_path):
    light, dark = covers.read_ink(shelf, picture(tmp_path / "l.png")), covers.read_ink(shelf, picture(tmp_path / "d.png", "0x14202B"))
    assert light["ink"] == shelf["ink"]["dark"] and dark["ink"] == shelf["ink"]["light"]
    assert min(light["contrast"], dark["contrast"]) >= shelf["min_contrast"] and light["spread"] <= shelf["quiet"]


def test_something_beside_the_words_is_noted_for_the_person_who_approves(shelf, tmp_path):
    busy = tmp_path / "busy.png"  # a dark block that comes in from the left edge, level with the title
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xE9D8B4:s=1024x1536", "-vf", "drawbox=x=0:y=300:w=160:h=200:color=0x203040:t=fill",
                    "-frames:v", "1", str(busy)], check=True)
    made = covers.compose(shelf, busy, tmp_path / "out" / "c.png", label="Habits & Mindset", lines=["Deep Work"], size=152, author="Cal Newport")
    assert made["notes"] == ["something in the picture comes into the band the words sit in"]
    low = tmp_path / "low.png"  # in a plain look, a subject that runs on under the 3:4 crop
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xE9D8B4:s=1024x1536", "-vf", "drawbox=x=300:y=900:w=400:h=560:color=0x203040:t=fill",
                    "-frames:v", "1", str(low)], check=True)
    words = dict(label="Habits & Mindset", lines=["Deep Work"], size=152, author="Cal Newport")
    assert covers.compose(shelf, low, tmp_path / "out" / "p.png", **words, plain=True)["notes"] == ["the 3:4 crop cuts the bottom of the subject"]
    assert covers.compose(shelf, low, tmp_path / "out" / "g.png", **words)["notes"] == []  # a look with ground under its subject is not judged this way


def test_every_book_has_its_own_symbol_drawn_in_a_look_that_rotates(conn, shelf, tmp_path):
    seen = []
    covers.keep_symbols(shelf, {"002-5-am-club": SUN, "005-deep-work": DESK}, "model")
    first, second = covers.batch(conn, "demo", ["002-5-am-club", "005-deep-work"], client=model(tmp_path, seen))
    names = [look["name"] for look in shelf["looks"]]
    assert len(names) >= 3 and (first["look"], second["look"]) == (names[2 % len(names)], names[5 % len(names)])
    assert covers.look_for(shelf, covers.book("demo", "002-5-am-club"))["name"] != covers.look_for(shelf, {**covers.book("demo", "002-5-am-club"), "number": 3})["name"]
    assert len(seen) == 2 and first["art"] != second["art"] and SUN in seen[0]["prompt"] and DESK in seen[1]["prompt"]  # a picture each, never shared
    assert all(s["model"] == "gpt-image-2" and s["size"] == "1024x1536" and s["quality"] == "medium" for s in seen)
    assert not any(w in s["prompt"] for s in seen for w in ("5 AM", "Sharma", "Deep Work", "Newport", "{"))  # the model never draws the words
    assert " ".join(first["title_lines"]) == "The 5 AM Club" and first["notes"] == [] and first["ink"] == shelf["ink"]["dark"]
    assert size_of(first["cover"]) == "1152,2048" and size_of(first["crop_3x4"]) == "1152,1536"
    assert first["cover"].endswith("002-5-am-club/5-am-club-cover-v1.png") and first["art"].endswith("002-5-am-club/5-am-club-cover-art-v1.png")
    assert 0 < first["cost_usd"] <= shelf["max_usd_per_picture"] and spent(conn) == pytest.approx(first["cost_usd"] + second["cost_usd"])


def test_a_remake_is_a_new_version_and_the_owners_symbol_is_kept(conn, shelf, tmp_path):
    seen = []
    with pytest.raises(ValueError, match="no symbol yet"):
        covers.make(conn, "demo", "002-5-am-club", client=nothing())
    one = covers.make(conn, "demo", "002-5-am-club", symbol="a twin-bell alarm clock", client=model(tmp_path, seen))
    cover = (tmp_path / "covers/002-5-am-club/5-am-club-cover-v1.png").read_bytes()
    assert covers.symbols(shelf)["002-5-am-club"]["symbol"] == "a twin-bell alarm clock" and covers.symbols(shelf)["002-5-am-club"]["by"] == "owner"
    again = covers.make(conn, "demo", "002-5-am-club", art=tmp_path / "model.png", client=nothing())  # the words on a finished picture: free
    third = covers.make(conn, "demo", "002-5-am-club", client=model(tmp_path, seen))  # the kept symbol, drawn again
    assert (one["version"], again["version"], third["version"]) == (1, 2, 3) and again["cost_usd"] == 0 and again["symbol"] is None
    assert len(seen) == 2 and "a twin-bell alarm clock" in seen[1]["prompt"] and one["look"] == third["look"]
    assert (tmp_path / "covers/002-5-am-club/5-am-club-cover-v1.png").read_bytes() == cover


def test_the_symbol_writer_sees_the_title_and_nothing_of_the_story(conn, shelf, monkeypatch, tmp_path):
    asked = []
    (tmp_path / "stories/002-5-am-club/read-visually/v1").mkdir(parents=True)
    (tmp_path / "stories/002-5-am-club/read-visually/v1/content.json").write_text(json.dumps({"cards": [{"chip": "Rule", "headline": "The billionaire and the artist"}]}))

    def call(role, **kw):
        asked.append(kw)
        books = [b["book"] for b in json.loads(kw["user_content"])["books"]]
        return type("R", (), {"parsed": covers.Symbols(symbols=[covers.Symbol(book=b, symbol=SUN if b.startswith("002") else DESK) for b in books][:1 if len(asked) > 1 else 9])})()
    monkeypatch.setattr(covers.llm, "call", call)
    covers.keep_symbols(shelf, {"001-atomic-habits": "a small green sprout"}, "owner")
    assert covers.write_symbols(conn, "demo", ["002-5-am-club", "005-deep-work"]) == {"002-5-am-club": SUN, "005-deep-work": DESK}
    brief = json.loads(asked[0]["user_content"])
    assert brief["books"][0] == {"book": "002-5-am-club", "title": "The 5 AM Club", "author": "Robin Sharma", "category": "Habits & Mindset"}
    assert brief["taken"] == ["a small green sprout"] and "billionaire" not in asked[0]["user_content"] and asked[0]["prompt_name"] == config.prompt_name("demo", "cover-symbol")
    assert {k: v["by"] for k, v in covers.symbols(shelf).items()} == {"001-atomic-habits": "owner", "002-5-am-club": "model", "005-deep-work": "model"}
    with pytest.raises(ValueError, match="not for the books"):
        covers.write_symbols(conn, "demo", ["002-5-am-club", "005-deep-work"])


def test_a_rehearsal_calls_nothing_writes_nothing_and_says_the_most_it_could_cost(conn, shelf, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(covers.llm, "call", lambda *a, **k: pytest.fail("paid call"))
    out = covers.batch(conn, "demo", ["002-5-am-club", "005-deep-work", "999-not-a-book"], dry_run=True, client=nothing())
    assert out[0]["would_write"].endswith("5-am-club-cover-v1.png") and out[0]["symbol"] is None and 0 < out[0]["cost_usd"] <= shelf["max_usd_per_picture"]
    assert out[1]["cost_usd"] == pytest.approx(out[0]["cost_usd"], rel=0.01) and "book.json" in out[2]["error"]
    assert not (tmp_path / "covers").exists() and spent(conn) == 0
    assert cli.main(["covers", "--app", "demo", "make", "all"]) == 0  # no --yes: the command only rehearses
    said = json.loads(capsys.readouterr().out)
    assert said["would_make"] == 2 and said["symbols_still_to_write"] == 2 and said["most_it_could_cost_usd"] == pytest.approx(2 * out[0]["cost_usd"], rel=0.01)
    assert cli.main(["covers", "--app", "demo", "symbols", "all"]) == 0
    assert json.loads(capsys.readouterr().out)["missing"] == ["002-5-am-club", "005-deep-work"] and not (tmp_path / "covers").exists() and spent(conn) == 0


def test_a_symbol_that_asks_for_words_or_a_title_that_cannot_be_set_costs_nothing(conn, shelf, tmp_path):
    (tmp_path / "stories/005-deep-work/book.json").write_text(json.dumps({"title": " ".join(["Extraordinarily"] * 40), "author": "A", "category": "Habits & Mindset"}))
    covers.keep_symbols(shelf, {"002-5-am-club": 'a poster that says "Own your morning"', "005-deep-work": DESK}, "model")
    out = covers.batch(conn, "demo", ["002-5-am-club", "005-deep-work"], client=nothing())
    assert "title is set by code" in out[0]["error"] and "does not fit" in out[1]["error"] and spent(conn) == 0
    assert not list((tmp_path / "covers").glob("*/*"))


def test_the_cap_and_the_stop_switch_stop_the_whole_batch(conn, shelf, tmp_path):
    covers.keep_symbols(shelf, {"002-5-am-club": SUN}, "model")
    shelf["max_usd_per_picture"] = 0.0001
    with pytest.raises(openai_api.RunMax):
        covers.batch(conn, "demo", ["002-5-am-club"], client=nothing())
    shelf["max_usd_per_picture"] = 0.15
    db.set_setting(conn, "stop", "1")
    with pytest.raises(Exception, match="(?i)stop"):
        covers.batch(conn, "demo", ["002-5-am-club"], client=nothing())
    assert spent(conn) == 0 and not list((tmp_path / "covers").glob("*/*"))


def test_the_workspace_settings_are_complete():
    cfg, categories = config.app_yaml("demo", "covers"), set(config.app_yaml("demo", "reels")["theme_by_category"])
    assert categories <= set(cfg["palettes"]) and all(len(o) >= 3 and all(p["palette"] and p["sky"] and p["ground"] for p in o) for o in cfg["palettes"].values())
    assert len(cfg["looks"]) >= 3 and len({look["name"] for look in cfg["looks"]}) == len(cfg["looks"])  # neighbours on the shelf differ
    assert all("{ground}" in look["style"] for look in cfg["looks"] if look.get("plain")) and any(look.get("plain") for look in cfg["looks"])
    assert all("{subject}" in look["style"] and "{palette}" in look["style"] and look["above"] for look in cfg["looks"]) and "{above}" in cfg["frame"]
    info = {"slug": "007-x", "number": 7, "category": "Habits & Mindset"}
    assert all("{" not in covers.picture_prompt(cfg, {**look, **cfg["palettes"]["Habits & Mindset"][0]}, "a brass key") for look in cfg["looks"]) and covers.look_for(cfg, info)
    assert (config.ROOT / "prompts-draft" / config.prompt_name("demo", cfg["prompt"])).is_file()  # the symbol writer's prompt exists
    assert cfg["canvas"]["width"] * 16 == cfg["canvas"]["height"] * 9 and cfg["crop"]["height"] * 3 == cfg["canvas"]["width"] * 4
    top = (cfg["canvas"]["height"] - cfg["crop"]["height"]) // 2
    assert top <= cfg["words"]["top"] < cfg["words"]["end"] <= top + cfg["crop"]["height"]  # the words sit inside the 3:4 crop
