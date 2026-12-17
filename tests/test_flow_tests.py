"""Testing a whole template from the Templates tab: every step shown as it starts, as each item finishes and as it ends, with the source decode
and the booking as stand-ins, on stand-ins for $0 or live for the capabilities the owner picks, in the background, one at a time.

Nothing here calls a paid provider: live calls go to the fakes in test_units.py, which make real files; ffmpeg renders for real."""
import threading
import time

import pytest
from test_units import APP, BRIEF, SHORT, env, fakes, needs_ffmpeg, plan, review_recipe, web  # noqa: F401  (fixtures)

from cc import adapters, db, flows, recipes

VOICE = "11111111-2222-3333-4444-555555555555"


def rows_of(t: dict) -> dict:
    return {r["key"]: r for r in t["rows"]}


def finish(tid: str, most: float = 60) -> dict:
    """Wait for a background test to end and answer its last state."""
    entry = flows._TESTS.get(tid)
    if entry:
        entry[1].join(most)
    return flows.test_state(APP, tid)


@needs_ffmpeg
def test_a_test_shows_every_step_with_the_source_and_the_booking_as_stand_ins(conn, env):
    p = plan(["decode_source", *SHORT], book=True)
    t, root = flows.new_test(conn, APP, p, BRIEF, name="Short reels")
    assert t["state"] == "running" and [r["state"] for r in t["rows"]] == ["waiting"] * 10  # the brief, eight steps and booking
    flows.run_test(conn, APP, t, p, root)
    got = flows.test_state(APP, t["id"])
    assert got["state"] == "done", got["error"]
    r = rows_of(got)
    assert [x["key"] for x in got["rows"]] == ["input", *[f"step-{n}" for n in range(1, 9)], "book"]
    assert all(x["state"] == "done" for x in got["rows"])
    assert r["input"]["runs"] == "mock" and r["input"]["out"]["brief"]["book"] == "014-x"
    decode = r["step-1"]
    assert decode["runs"] == "mock" and decode["out"]["mock"] and "stand-in" in decode["out"]["basis"]
    script = r["step-2"]
    assert script["runs"] == "stand-in" and script["caps"] == ["text"] and len(script["out"]["scenes"]) == 3
    assert r["step-3"]["runs"] == "code" and len(r["step-3"]["out"]) == 3
    pics, voices, clips = r["step-4"], r["step-5"], r["step-6"]
    assert pics["items"] == {"done": 3, "of": 3} and [m["path"] for m in pics["media"]] == [f"4-draw_picture/{i}/picture-1.png" for i in (1, 2, 3)]
    assert all("scene" in m["text"].lower() for m in pics["media"])  # each picture with the description it was drawn from
    assert [m["text"] for m in voices["media"]] == [s["narration"] for s in script["out"]["scenes"]]  # each narration with its words
    assert [m["path"] for m in clips["media"]] == [f"6-render_clip/{i}/clip.mp4" for i in (1, 2, 3)]
    assert r["step-7"]["media"] == [{"path": "7-stitch/reel.mp4", "item": None}] and got["video"] == "7-stitch/reel.mp4"
    assert r["step-8"]["out"] == {"passed": True, "reasons": []} and got["checked"]["passed"]
    book = r["book"]
    assert book["runs"] == "mock" and [b["channel"] for b in book["out"]["would_book"]] == ["instagram", "tiktok"]
    assert "nothing was booked or posted" in book["out"]["note"] and all(b["caption"] for b in book["out"]["would_book"])
    assert all(x.get("ms") is not None for x in got["rows"][1:-1]) and got["spent_usd"] == 0 and got["trace"]
    assert conn.execute("SELECT COUNT(*) FROM mission").fetchone()[0] == 0  # a test makes no card, books nothing
    assert flows.try_file(APP, t["id"], voices["media"][0]["path"]).suffix == ".mp3"


@needs_ffmpeg
def test_a_live_test_calls_only_the_chosen_providers_and_stays_inside_the_accepted_amount(conn, env, fakes):
    p = plan(SHORT)
    with pytest.raises(ValueError, match=r"up to \$0.06. Accept that amount"):
        flows.new_test(conn, APP, p, BRIEF, mode="live", live=["speech"])
    with pytest.raises(ValueError, match="not something a step asks"):
        flows.new_test(conn, APP, p, BRIEF, mode="live", live=["telepathy"], accept_usd=1)
    with pytest.raises(ValueError, match="at least one step to run live"):
        flows.new_test(conn, APP, plan(["write_script", "split_scenes", "pick_moment", "render_clip", "stitch", "check_reel"]), BRIEF, mode="live", live=["speech"], accept_usd=1)
    db.set_setting(conn, "stop", "1")
    with pytest.raises(ValueError, match="stop switch is on"):
        flows.new_test(conn, APP, p, BRIEF, mode="live", live=["speech"], accept_usd=1)
    flows.new_test(conn, APP, p, BRIEF)  # a test on stand-ins costs nothing, so the switch does not stop it
    db.set_setting(conn, "stop", "0")

    t, root = flows.new_test(conn, APP, p, BRIEF, mode="live", live=["speech"], accept_usd=0.06)
    assert t["worst_usd"] == pytest.approx(0.06) and t["live"] == ["speech"]
    flows.run_test(conn, APP, t, p, root)
    got = flows.test_state(APP, t["id"])
    assert got["state"] == "done", got["error"]
    r = rows_of(got)
    assert (r["step-1"]["runs"], r["step-3"]["runs"], r["step-4"]["runs"], r["step-2"]["runs"]) == ("stand-in", "stand-in", "live", "code")
    assert len(fakes.voice) == 3 and fakes.pictures == [] and fakes.llm == []  # only the voice was called
    assert r["step-4"]["usd"] == pytest.approx(0.03) and got["spent_usd"] == pytest.approx(0.03)
    assert all(e.get("stand_in") for e in got["trace"] if e["unit"] in ("draw_picture", "write_script"))
    assert not any(e.get("stand_in") for e in got["trace"] if e["unit"] == "speak")


@needs_ffmpeg
def test_a_failing_step_ends_the_test_there_with_its_reason(conn, env, monkeypatch):
    p = plan(SHORT)
    monkeypatch.setattr(adapters, "rehearse_speech", lambda **kw: (_ for _ in ()).throw(RuntimeError("the voice broke")))
    t, root = flows.new_test(conn, APP, p, BRIEF)
    flows.run_test(conn, APP, t, p, root)
    got = flows.test_state(APP, t["id"])
    r = rows_of(got)
    assert got["state"] == "stopped" and "the voice broke" in got["error"]
    assert r["step-3"]["state"] == "done" and r["step-4"]["state"] == "error" and "the voice broke" in r["step-4"]["error"]
    assert [r[f"step-{n}"]["state"] for n in (5, 6, 7)] == ["skipped"] * 3


@needs_ffmpeg
def test_a_test_runs_in_the_background_one_at_a_time_and_stops_when_asked(conn, env, monkeypatch):
    gate, said = threading.Event(), adapters.rehearse_speech

    def slow(**kw):
        gate.wait(20)
        return said(**kw)
    monkeypatch.setattr(adapters, "rehearse_speech", slow)
    first = flows.start_test(conn, APP, plan(SHORT), BRIEF, name="Short")
    tid = first["id"]
    assert first["state"] == "running" and first["name"] == "Short"
    with pytest.raises(ValueError, match="already running"):
        flows.start_test(conn, APP, plan(SHORT), BRIEF)
    for _ in range(200):
        if rows_of(flows.test_state(APP, tid))["step-4"]["state"] == "running":
            break
        time.sleep(0.05)
    now = flows.test_state(APP, tid)
    assert now["state"] == "running" and rows_of(now)["step-3"]["state"] == "done" and rows_of(now)["step-4"]["items"] == {"done": 0, "of": 3}
    assert flows.clean_tries(APP, keep=0) >= 0 and (flows.tries_dir(APP) / tid).is_dir()  # a running test is never cleaned away
    flows.stop_test(APP, tid)
    gate.set()
    got = finish(tid)
    r = rows_of(got)
    assert got["state"] == "stopped" and "as you asked" in got["error"]
    assert r["step-4"]["state"] == "stopped" and r["step-4"]["items"]["done"] == 1 and len(r["step-4"]["media"]) == 1
    assert r["step-5"]["state"] == "skipped" and tid not in flows._TESTS


def test_a_test_left_running_by_a_restart_says_so(conn, env):
    t, _ = flows.new_test(conn, APP, plan(SHORT), BRIEF)
    got = flows.test_state(APP, t["id"])  # written as running, but no thread of this engine runs it
    assert got["state"] == "stopped" and "restart" in got["error"] and {r["state"] for r in got["rows"]} == {"skipped"}
    for bad in ("../x", "20261208-000000-flow-abcdef", "20261208-000000-test-abcdef"):
        with pytest.raises(KeyError):
            flows.test_state(APP, bad)


def test_the_built_in_template_is_tested_with_the_workspace_settings(conn, env):
    env.cfg.update(voice_id=VOICE, pictures={"provider": "openai", "model": "gpt-image-2.5-flare", "quality": "medium", "candidates": 1})
    p = flows.plan(recipes.still_spec(APP))
    steps = {s["unit"]: s for s in p["steps"]}
    assert steps["speak"]["params"]["voice_id"] == VOICE and steps["draw_picture"]["params"]["quality"] == "medium"
    assert steps["draw_picture"]["model"]["model"] == "gpt-image-2.5-flare" and p["book"]


@needs_ffmpeg
def test_the_routes_start_read_and_stop_a_test(conn, web):
    client, h = web
    started = client.post("/api/flows/test", json={"app": APP, "flow": {"name": "Draft", "book": True, "steps": SHORT}, "brief": BRIEF}, headers=h)
    assert started.status_code == 200, started.text
    t = started.json()["test"]
    assert t["state"] == "running" and t["name"] == "Draft" and t["rows"][-1]["key"] == "book"
    finish(t["id"])
    read = client.get(f"/api/v1/flows/tests/{t['id']}", params={"app": APP})
    assert read.status_code == 200 and read.json()["state"] == "done", read.json().get("error")
    voice = rows_of(read.json())["step-4"]["media"][0]["path"]
    assert client.get(f"/media/try/{APP}/{t['id']}/{voice}").headers["content-type"] == "audio/mpeg"
    assert client.post(f"/api/flows/tests/{t['id']}/stop", json={"app": APP}, headers=h).json()["test"]["state"] == "done"
    assert client.get("/api/v1/flows/tests/20261208-000000-test-abcdef", params={"app": APP}).status_code == 404
    assert client.post("/api/flows/tests/nope/stop", json={"app": APP}, headers=h).status_code == 404
    assert client.post("/api/flows/test", json={"app": APP, "flow": {"name": "Draft", "steps": SHORT}}).status_code in (401, 403)

    live = client.post("/api/flows/test", json={"app": APP, "builtin": "reels.still", "mode": "live", "live": ["image", "speech"]}, headers=h)
    assert live.status_code == 409 and "Accept that amount" in live.json()["detail"]
    assert client.post("/api/flows/test", json={"app": APP, "builtin": "reels.other"}, headers=h).status_code == 422
    assert client.post("/api/flows/test", json={"app": APP, "recipe": "nope"}, headers=h).status_code == 404

    quote = client.post("/api/flows/check", json={"app": APP, "builtin": "reels.still"}, headers=h).json()
    assert quote["ok"] and {c["capability"] for c in quote["calls"]} >= {"text", "image", "speech"} and quote["quote_one"]["cartesia"]["calls"] == 5
    saved = review_recipe(conn)
    mine = client.post("/api/flows/check", json={"app": APP, "recipe": saved["id"]}, headers=h).json()
    assert mine["ok"] and [s["unit"] for s in mine["plan"]["steps"]][:2] == ["decode_source", "write_script"]
    tested = client.post("/api/flows/test", json={"app": APP, "recipe": saved["id"]}, headers=h)
    assert tested.status_code == 200 and tested.json()["test"]["name"] == saved["name"]
    done = finish(tested.json()["test"]["id"])
    assert done["state"] == "done", [(r["key"], r.get("unit"), r.get("error")) for r in done["rows"] if r["state"] != "done"]
    assert rows_of(done)["step-1"]["runs"] == "mock" and "book" not in rows_of(done)  # a review-only template books nothing, so no booking row
