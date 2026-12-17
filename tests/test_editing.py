import json
import shutil
import subprocess
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_api import CARD, add_post, home  # noqa: F401  (home is a fixture)
from test_checks import make_video
from test_reels import call, env, mission  # noqa: F401  (env is a fixture: the fake drive with two books)

from cc import api, brain, checks, config, db, editing, llm, missions, mix, reels
from cc.brain import Score, Verdicts
from cc.web import create_app

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
NODES = ["results", "parts", "market", "gaps", "writer", "sheet", "maker", "checker", "rulebook", "booker", "poster", "measure", "ad_candidate"]


def leaves(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from leaves(v)
    elif isinstance(x, list):
        for v in x:
            yield from leaves(v)
    else:
        yield x


def say(rule="Keep the music under the voice.", applies="reels", check="sound", usd=0.001):
    return lambda *a, **k: SimpleNamespace(parsed=editing.RuleOut(text=rule, applies_to=applies, check=check), cost_usd=usd)


def item(conn, n, account, hook="promise", fmt="text on footage", pattern="mp_a", outlier=6.0):
    row = dict(id=f"mi_{n:010d}", app="demo", platform="youtube", kind="organic", url=f"https://y/{n}", account_id=account, account=account, title=f"T{n}", views=1000, outlier=outlier,
               kept=1, dna=json.dumps({"hook_type": hook, "format": fmt}), pattern_id=pattern, first_seen=db.iso(), fetched_at=db.iso(), decoded_at=db.iso())
    conn.execute(f"INSERT INTO market_item({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))


def pattern(conn, pid="mp_a", hook="promise", fmt="text on footage", status="approved"):
    conn.execute("INSERT INTO market_pattern(id,app,hook_type,format,template,why,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                 (pid, "demo", hook, fmt, "I {x} so you can", "w", status, db.iso(), db.iso()))


def retag(conn, post_id, **tags):
    aid = conn.execute("SELECT asset_id FROM post WHERE id=?", (post_id,)).fetchone()[0]
    cur = json.loads(conn.execute("SELECT tags FROM asset WHERE id=?", (aid,)).fetchone()[0])
    conn.execute("UPDATE asset SET tags=? WHERE id=?", (json.dumps({**cur, **tags}), aid))


def add_rule(conn, n, text, check, active=1, applies="reels"):
    conn.execute("INSERT INTO rule(id,app,n,text,applies_to,check_kind,active,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'{}',?,?)",
                 (f"rule_{n}", "demo", n, text, applies, check, active, db.iso(), db.iso()))


@pytest.fixture
def client(conn, env, home):
    return TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")


def headers(client):
    token = (config.db_path().parent / "web.token").read_text().strip()
    return {"X-CC-Token": token, "Origin": f"http://127.0.0.1:{config.cfg()['port']}"}


# ---- the view -------------------------------------------------------------------------------------------------------

def test_the_view_with_empty_tables_is_whole_and_holds_no_none_text(conn, env):
    v = editing.view(conn, "demo")
    assert v["app"] == "demo" and v["items"] == [] and v["rules"] == [] and v["matrix"]["cells"] == [] and v["inspector"] == [] and v["making"]["items"] == []
    assert v["totals"] == {"posts": 0, "measured": 0, "above_line": 0, "median_hold": None, "rules": 0, "gaps": 0, "last_pull": None}
    assert [n["id"] for n in v["graph"]["nodes"]] == NODES and v["graph"]["state"] == "idle" and [s["n"] for s in v["steps"]] == list(range(1, 11))
    assert {n["state"] for n in v["graph"]["nodes"]} <= {"live", "running", "done", "idle", "locked", "off"} and v["run"]["state"] == "idle"
    assert all(isinstance(n[k], str) for n in v["graph"]["nodes"] for k in ("title", "sub", "stat", "tool")) and all(isinstance(s["stat"], str) for s in v["steps"])
    assert v["pass_line"]["kind"] == "default baseline" and v["posting"]["limits"]["per_platform_per_day"] == 3
    assert [r["label"] for r in v["posting"]["reads"]] == ["24 hours", "72 hours", "7 days"] and v["matrix"]["note"]
    assert "None" not in [x for x in leaves(v) if isinstance(x, str)] and v["run"]["note"]


def test_the_view_with_posts_market_assets_and_rules_follows_the_contract(conn, env):
    for i in range(1, 4):  # three measured promise posts as text_hook: ours is covered there, not in glimpse
        add_post(conn, f"p{i}", ratio=0.3 + i / 10, hook_type="promise", book="014", when=db.iso(db.utcnow() - timedelta(days=10 - i)))
        retag(conn, f"p{i}", format="text_hook")
    add_post(conn, "q1", hook_type="scene", book="014", ratio=None)
    pattern(conn)
    for n, acct in enumerate(("c1", "c2", "c3", "c3"), 1):
        item(conn, n, acct)
    item(conn, 9, "c1", hook="question", fmt="talking head", pattern=None)
    conn.execute("INSERT INTO asset(id,app,kind,title,tags,status,created_at) VALUES('part_o','demo','part','An opening',?, 'stored',?)", (json.dumps({"part": "opening", "text": "An opening", "pattern": "mp_a"}), db.iso()))
    retag(conn, "p1", parts=["part_o"])
    conn.execute("INSERT INTO rule(id,app,n,text,applies_to,check_kind,active,source,created_at,updated_at) VALUES('rule_a','demo',1,'R','reels','words',1,?,?,?)",
                 (json.dumps({"asset_id": "a_p1", "post_id": None, "at_s": 1.0, "comment": "c"}), db.iso(), db.iso()))
    v = editing.view(conn, "demo")
    assert v["totals"]["posts"] == 4 and v["totals"]["measured"] == 3 and v["totals"]["rules"] == 1 and v["totals"]["last_pull"]
    first = next(i for i in v["items"] if i["id"] == "p1")
    assert first["book"] == "014" and first["thumb"] == "/api/v1/poster/014" and first["parts"] == {"opening": "An opening"} and first["pattern_id"] == "mp_a" and first["comments"] == 1
    assert first["format"] == "text_hook" and first["hold"] == 0.4 and next(i for i in v["items"] if i["id"] == "q1")["hold"] is None
    assert [i["posted_at"] for i in v["items"]] == sorted((i["posted_at"] for i in v["items"]), reverse=True)
    cells = {(c["hook_type"], c["format"]): c for c in v["matrix"]["cells"]}
    assert cells[("promise", "text_hook")]["ours"] == {"posts": 3, "median_hold": 0.5, "best_hold": 0.6} and cells[("promise", "text_hook")]["gap"] is False
    glimpse = cells[("promise", "glimpse")]
    assert glimpse["gap"] is True and glimpse["market"]["accounts"] == 3 and glimpse["market"]["reels"] == 4 and glimpse["market"]["pattern_ids"] == ["mp_a"]
    assert glimpse["why"] == "The market's outliers use this in 3 accounts; we have posted none."
    assert cells[("question", "other")]["gap"] is False and cells[("scene", "clip")]["ours"]["posts"] == 1 and v["totals"]["gaps"] == 1
    assert "text on footage" in v["matrix"]["note"] and [r["n"] for r in v["rules"]] == [1]


def test_a_cell_is_a_gap_only_with_three_accounts_and_fewer_than_three_posts(conn, env):
    pattern(conn)
    item(conn, 1, "c1")
    item(conn, 2, "c2")
    assert editing.view(conn, "demo")["totals"]["gaps"] == 0
    item(conn, 3, "c3")
    assert editing.view(conn, "demo")["totals"]["gaps"] == 2  # text_hook and glimpse
    for i in range(1, 3):
        add_post(conn, f"g{i}", hook_type="promise", book="014")
        retag(conn, f"g{i}", format="glimpse")
    cell = next(c for c in editing.view(conn, "demo")["matrix"]["cells"] if (c["hook_type"], c["format"]) == ("promise", "glimpse"))
    assert cell["gap"] is True and cell["why"].endswith("we have posted 2.")
    add_post(conn, "g3", hook_type="promise", book="014")
    retag(conn, "g3", format="glimpse")
    assert editing.view(conn, "demo")["totals"]["gaps"] == 1


def test_making_and_the_inspector_show_stored_checks_and_measures(conn, env):
    mid = mission(conn)
    conn.execute("UPDATE mission SET status='running' WHERE id=?", (mid,))
    spec = {"book": "014-x", "format": "glimpse", "hook_text": "H"}
    rows = [("a_w", "written", {}), ("a_r", "rendered", {}),
            ("a_ok", "checked", {"length_s": 10.9, "reasons": [], "checked_at": "2026-12-06T10:00:00Z", "measures": {"loudness_lufs": -14.1, "captions_outside": []}}),
            ("a_held", "held", {"length_s": 30, "reasons": ["length 30.0s outside 8 to 14s", "claim B1: ...free..."], "checked_at": "2026-12-06T11:00:00Z",
                                "measures": {"loudness_lufs": -30.0, "captions_outside": ["Too high"]}})]
    for aid, status, t in rows:
        conn.execute("INSERT INTO asset(id,app,kind,mission_id,title,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?)", (aid, "demo", "reel", mid, aid, json.dumps({"spec": spec, **t}), status, db.iso()))
    v = editing.view(conn, "demo")
    assert v["making"]["of"] == 4 and v["making"]["done"] == 1
    assert sorted((i["asset_id"], i["step"]) for i in v["making"]["items"]) == [("a_held", "held"), ("a_ok", "book"), ("a_r", "check"), ("a_w", "cut")]
    assert v["making"]["items"][0]["book"] == "014" and v["making"]["items"][0]["thumb"] == "/api/v1/poster/014"
    held, ok = v["inspector"][0], v["inspector"][1]
    assert (held["asset_id"], held["verdict"], ok["verdict"]) == ("a_held", "held", "ship")
    by = {c["name"]: c for c in ok["checks"]}
    assert by["Length"] == {"name": "Length", "value": "10.9 s", "ok": True, "note": "8 to 14 s for glimpse"}
    assert by["Loudness"]["value"] == "-14.1 LUFS" and by["Loudness"]["ok"] and by["Loudness"]["note"] == "measured, not a gate" and by["Captions"]["value"] == "inside the safe area"
    h = {c["name"]: c for c in held["checks"]}
    assert h["Length"]["ok"] is False and h["Claims"]["ok"] is False and h["Loudness"]["ok"] is False and h["Captions"]["ok"] is False and "Too high" in h["Captions"]["value"]
    assert v["steps"][7]["state"] == "running" and v["run"]["state"] == "running"


def test_posting_lists_booked_and_posted_slots_the_routes_and_the_reads(conn, env):
    add_post(conn, "n1", status="scheduled", when=db.iso(db.utcnow() + timedelta(days=1)), results=False, channel="youtube")
    add_post(conn, "d1", when=db.iso(db.utcnow() - timedelta(days=2)))  # two days old, read at once: its 24 h read is not done, its 72 h one is not due
    add_post(conn, "d2", when=db.iso(db.utcnow() - timedelta(days=9)), results=False)  # nine days old, never read: all three are due
    p = editing.view(conn, "demo")["posting"]
    assert [(s["status"], s["route"]) for s in p["slots"][:2]] == [("booked", "postiz"), ("posted", "postiz")]
    assert [(r["label"], r["due"] >= 1) for r in p["reads"]] == [("24 hours", True), ("72 hours", True), ("7 days", True)]


# ---- the poster route --------------------------------------------------------------------------------------------------

def test_the_poster_route_serves_one_three_digit_book_and_nothing_else(client, conn):
    r = client.get("/api/v1/poster/014")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and "max-age=86400" in r.headers["cache-control"] and r.content[:4] == b"\x89PNG"
    for bad in ("999", "01", "0141", "abc", "..%2F..%2Fetc%2Fpasswd", "014-x"):
        assert client.get(f"/api/v1/poster/{bad}").status_code == 404, bad
    assert client.get("/api/v1/poster/014?app=nope").status_code == 404
    assert client.post("/api/v1/poster/014").status_code == 405


def test_the_editing_route_answers_json_changes_nothing_and_the_fingerprint_moves(client, conn):
    before = list(conn.iterdump())
    r = client.get("/api/v1/editing")
    assert r.status_code == 200 and r.json()["app"] == "demo" and list(conn.iterdump()) == before
    base = api.fingerprint("demo")
    assert "editing" in base
    add_rule(conn, 1, "R", "words")
    assert api.fingerprint("demo")["editing"] != base["editing"]


# ---- the rulebook ------------------------------------------------------------------------------------------------------

def test_a_comment_becomes_a_numbered_active_rule_with_its_source(conn, env, monkeypatch):
    add_post(conn, "p1")
    seen = []
    monkeypatch.setattr(llm, "call", lambda *a, **k: (seen.append((a, k)), say()())[1])
    out = editing.comment(conn, "demo", post_id="p1", at_s=7.4, text="  music too   loud ")
    assert out["ok"] and out["usd"] == 0.001 and out["rule"]["n"] == 1 and out["rule"]["active"] and out["rule"]["check"] == "sound" and out["rule"]["applies_to"] == "reels"
    assert out["rule"]["id"].startswith("rule_") and len(out["rule"]["id"]) == 15
    assert out["rule"]["source"] == {"asset_id": "a_p1", "post_id": "p1", "at_s": 7.4, "comment": "music too loud"}
    (a, k), = seen
    assert a == ("parse",) and k["prompt_name"] == editing.PROMPT and k["schema"] is editing.RuleOut and json.loads(k["user_content"])["comment"] == "music too loud"
    monkeypatch.setattr(llm, "call", say("Never show a price on screen.", check="picture"))
    two = editing.comment(conn, "demo", asset_id="a_p1", at_s=1, text="no prices")
    assert two["rule"]["n"] == 2 and [r["n"] for r in editing.rules(conn, "demo")] == [2, 1]
    v = editing.view(conn, "demo")
    assert next(i for i in v["items"] if i["id"] == "p1")["comments"] == 2 and v["trace"][0]["title"] == "Rule 2 added"


@pytest.mark.parametrize("boom, reason", [(llm.CapExceeded("x"), "budget is used up"), (llm.Stopped("x"), "stop switch"), (RuntimeError("down"), "could not make a rule")])
def test_model_trouble_answers_in_words_and_stores_nothing(conn, env, monkeypatch, boom, reason):
    add_post(conn, "p1")
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(boom))
    out = editing.comment(conn, "demo", post_id="p1", at_s=1, text="too loud")
    assert out["ok"] is False and reason in out["reason"] and conn.execute("SELECT COUNT(*) FROM rule").fetchone()[0] == 0


def test_a_bad_comment_is_refused_before_any_model_call(conn, env, monkeypatch):
    monkeypatch.setattr(llm, "call", lambda *a, **k: pytest.fail("no model call"))
    assert editing.comment(conn, "demo", post_id="p1", at_s=1, text="  ")["ok"] is False
    assert editing.comment(conn, "demo", at_s=1, text="x")["ok"] is False
    assert editing.comment(conn, "demo", post_id="nope", at_s=1, text="x")["reason"] == "There is no such post."


def test_set_rule_switches_and_rewords(conn, env, monkeypatch):
    add_post(conn, "p1")
    monkeypatch.setattr(llm, "call", say())
    rid = editing.comment(conn, "demo", post_id="p1", at_s=1, text="loud")["rule"]["id"]
    assert editing.set_rule(conn, "demo", rid, active=False)["active"] is False
    assert editing.set_rule(conn, "demo", rid, text="  Music sits well under the voice. ")["text"] == "Music sits well under the voice."
    assert editing.set_rule(conn, "demo", rid, active=True)["active"] is True
    with pytest.raises(ValueError, match="no such rule"):
        editing.set_rule(conn, "demo", "rule_zzz", active=True)
    with pytest.raises(ValueError, match="one sentence"):
        editing.set_rule(conn, "demo", rid, text="no")


def test_word_rules_reach_the_writers_brief_and_all_rules_reach_the_picture_check(conn, env, monkeypatch):
    mid = mission(conn)
    inp = {"books": ["014-x"], "formats": ["promo"], "channels": ["instagram"], "per_day": 1}
    plain = call(conn, reels.write, mid, inp, dry=True)["brief"]
    assert "owner_rules" not in plain
    add_rule(conn, 1, "No question marks in the hook.", "words")
    add_rule(conn, 2, "Music stays under the voice.", "sound")
    add_rule(conn, 3, "Switched off.", "words", active=0)
    add_rule(conn, 4, "A page rule.", "words", applies="pages")
    brief = call(conn, reels.write, mid, inp, dry=True, key="k:1:0:again")["brief"]
    assert brief["owner_rules"] == [{"n": 1, "text": "No question marks in the hook."}] and {k: v for k, v in brief.items() if k != "owner_rules"} == plain
    sent = []
    monkeypatch.setattr(reels, "_frames", lambda video: [("image/jpeg", b"x")] * 4)
    monkeypatch.setattr(llm, "call", lambda role, **k: (sent.append(json.loads(k["user_content"])), SimpleNamespace(parsed=reels.Vision(ok=False, problems=["Owner rule 2 broken: a price shows"]), cost_usd=0))[1])
    assert reels._vision(conn, "demo", "m", None, {"book": "014-x", "format": "promo", "hook_text": "Hi"}) == ["Owner rule 2 broken: a price shows"]
    assert sent[0]["owner_rules"] == [{"n": 1, "text": "No question marks in the hook.", "check": "words"}, {"n": 2, "text": "Music stays under the voice.", "check": "sound"}]
    conn.execute("DELETE FROM rule")
    reels._vision(conn, "demo", "m", None, {"book": "014-x", "format": "promo", "hook_text": "Hi"})
    assert "owner_rules" not in sent[1]


# ---- measured values ---------------------------------------------------------------------------------------------------

@needs_ffmpeg
def test_loudness_reads_a_tone_and_says_none_for_silence_no_audio_and_a_missing_file(tmp_path):
    tone, silent = tmp_path / "tone.mp4", tmp_path / "silent.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=64x64:d=3", "-f", "lavfi", "-i", "sine=f=440:d=3", "-shortest", str(tone)], check=True)
    lufs = checks.loudness(tone)
    assert lufs is not None and -30 < lufs < -3
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=64x64:d=2", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-shortest", str(silent)], check=True)
    assert checks.loudness(silent) is None
    assert checks.loudness(make_video(tmp_path / "mute.mp4", 1, size="64x64", audio=False)) is None
    assert checks.loudness(tmp_path / "missing.mp4") is None


def test_caption_area_names_the_overlays_that_leave_the_safe_area():
    m = {"top": 0.10, "bottom": 0.18}
    spec = {"overlays": [{"text": "Inside the area", "y": "h*0.55", "size": 80}, {"text": "Too high up", "y": "h*0.07", "size": 48},
                         {"text": "Too\nlow down", "y": "h*0.8", "size": 48}, {"text": "A very long line that runs well past the sides of the frame", "y": "h*0.4", "size": 80},
                         {"text": "Odd", "y": "h*sin(t)", "size": 40}]}
    assert checks.caption_area(spec, m) == ["Too high up", "Too low down", "A very long line that runs well past the sides of the frame"]
    assert checks.caption_area({"overlays": []}, m) == [] and checks.caption_area({}, m) == []


def test_measures_are_stored_beside_the_reasons_never_as_one(conn, env, monkeypatch, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    (work / "spec.json").write_text(json.dumps({"overlays": [{"text": "Edge", "y": "h*0.02", "size": 48}]}))
    a = {"path": "x.mp4"}
    monkeypatch.setattr(checks, "loudness", lambda p: -14.1)
    assert reels._measures(env.cfg, a, work) == {"loudness_lufs": -14.1, "captions_outside": ["Edge"]}
    assert reels._measures(env.cfg, a, tmp_path / "none") == {"loudness_lufs": -14.1, "captions_outside": None}  # a clip has no cut spec


# ---- a card for a gap -------------------------------------------------------------------------------------------------

@pytest.fixture
def gap(conn, env, monkeypatch):
    board = {"app": "demo", "as_of": "2026-12-07", "numbers": [], "binding": {"key": "x", "why": "x"}, "gates": [], "health": []}
    monkeypatch.setattr(mix, "state", SimpleNamespace(scoreboard=lambda c, a: board, metric_ids=lambda c, a: set()))
    monkeypatch.setattr(brain, "snapshot", lambda c, a: {"app": a})
    pattern(conn)
    for n, acct in enumerate(("c1", "c2", "c3"), 1):
        item(conn, n, acct)
    asked = []

    def critic(score=9.0):
        def call_(role, **kw):
            asked.append(role)
            return SimpleNamespace(parsed=Verdicts(scores=[Score(index=0, score=score, reasons=["clear"])]), cost_usd=0.0)
        monkeypatch.setattr(llm, "call", call_)
    critic()
    return SimpleNamespace(asked=asked, critic=critic)


def test_a_gap_card_is_built_reviewed_scored_and_waits_for_the_owner(conn, env, gap):
    out = editing.gap_card(conn, "demo", "promise", "glimpse")
    assert out["ok"] and out["id"].startswith("m_") and out["title"] == "A promise reel in the glimpse format, to fill a gap the market shows" and gap.asked == ["critic"]
    m = conn.execute("SELECT * FROM mission WHERE id=?", (out["id"],)).fetchone()
    card = json.loads(m["card"])
    assert m["title"] == out["title"] and card["result"] != out["title"]
    write = next(s for s in card["steps"] if s["type"] == "reels.write")
    assert m["status"] == "waiting" and m["lane"] == "reels" and write["input"]["hook_type"] == "promise" and write["input"]["formats"] == ["glimpse"] and len(write["input"]["books"]) == 1
    assert "mp_a" in card["why"] and "3 accounts" in card["why"]
    brief = call(conn, reels.write, out["id"], write["input"], dry=True)["brief"]
    assert brief["hook_type"] == "promise"


def test_a_gap_card_is_refused_in_plain_words(conn, env, gap):
    assert "cannot make a motion reel" in editing.gap_card(conn, "demo", "promise", "motion")["reason"]
    assert "cannot make a clip reel" in editing.gap_card(conn, "demo", "promise", "clip")["reason"]
    assert "cannot make a short reel" in editing.gap_card(conn, "demo", "promise", "short")["reason"]
    assert "not a hook type" in editing.gap_card(conn, "demo", "boring", "glimpse")["reason"]
    assert "no stored pattern" in editing.gap_card(conn, "demo", "scene", "glimpse")["reason"]
    assert gap.asked == []
    assert editing.gap_card(conn, "demo", "promise", "glimpse")["ok"]
    conn.execute("UPDATE mission SET status='declined'")  # the lane has room again, but that book's card is gone: it is free again
    assert editing.gap_card(conn, "demo", "promise", "text_hook")["ok"]


def test_a_gap_card_is_refused_when_the_lane_is_full_and_waits_with_a_low_score(conn, env, gap):
    for i in range(config.cfg()["limits"]["cards_per_lane"]):
        missions.create(conn, app="demo", lane="reels", title=f"Waiting {i}", card=CARD)
    out = editing.gap_card(conn, "demo", "promise", "glimpse")
    assert out["ok"] is False and "No free slot" in out["reason"] and gap.asked == []
    conn.execute("DELETE FROM mission")
    gap.critic(score=3.0)
    low = editing.gap_card(conn, "demo", "promise", "glimpse")
    assert low["ok"] is True and conn.execute("SELECT status FROM mission").fetchone()[0] == "waiting"  # the owner asked: the score sits on the card
    assert json.loads(conn.execute("SELECT critic FROM mission").fetchone()[0])["asked_by_owner"] is True and json.loads(conn.execute("SELECT critic FROM mission").fetchone()[0])["score"] == 3.0


def test_no_book_is_free_when_each_posted_lately(conn, env, gap):
    add_post(conn, "x1", book="014", when=db.iso(db.utcnow() - timedelta(days=1)))
    add_post(conn, "x2", book="018", when=db.iso(db.utcnow() - timedelta(days=2)))
    assert "No book is free" in editing.gap_card(conn, "demo", "promise", "glimpse")["reason"]


# ---- the POST routes ---------------------------------------------------------------------------------------------------

def test_the_comment_route_needs_the_token_and_makes_a_rule(client, conn, monkeypatch):
    add_post(conn, "p1")
    body = {"app": "demo", "post_id": "p1", "at_s": 7.4, "text": "music too loud"}
    assert client.post("/api/editing/comment", json=body).status_code == 403
    monkeypatch.setattr(llm, "call", say())
    r = client.post("/api/editing/comment", json=body, headers=headers(client)).json()
    assert r["ok"] and r["rule"]["n"] == 1 and r["usd"] == 0.001
    assert client.get("/api/v1/editing").json()["rules"][0]["id"] == r["rule"]["id"]
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(llm.CapExceeded("cap")))
    again = client.post("/api/editing/comment", json=body, headers=headers(client))
    assert again.status_code == 200 and again.json()["ok"] is False and "budget" in again.json()["reason"]
    assert client.post("/api/editing/comment", json={**body, "app": "nope"}, headers=headers(client)).status_code == 404
    assert client.post("/api/editing/comment", json={**body, "at_s": -1}, headers=headers(client)).status_code == 422


def test_the_rule_route_switches_and_rewords(client, conn):
    add_rule(conn, 1, "A rule here.", "words")
    url = "/api/editing/rules/rule_1"
    assert client.post(url, json={"app": "demo", "active": False}).status_code == 403
    assert client.post(url, json={"app": "demo", "active": False}, headers=headers(client)).json()["rule"]["active"] is False
    assert client.post(url, json={"app": "demo", "text": "A better rule."}, headers=headers(client)).json()["rule"]["text"] == "A better rule."
    assert client.post("/api/editing/rules/rule_zz", json={"app": "demo", "active": True}, headers=headers(client)).json() == {"ok": False, "reason": "There is no such rule."}


def test_the_gap_route_makes_a_card_and_answers_200_on_refusal_and_model_trouble(client, conn, gap, monkeypatch):
    body = {"app": "demo", "hook_type": "promise", "format": "glimpse"}
    assert client.post("/api/editing/gap", json=body).status_code == 403
    r = client.post("/api/editing/gap", json=body, headers=headers(client))
    assert r.status_code == 200 and r.json()["ok"] and r.json()["id"].startswith("m_") and r.json()["critic"] == {"score": 9.0, "pass_mark": 8.0}
    bad = client.post("/api/editing/gap", json={**body, "format": "motion"}, headers=headers(client))
    assert bad.status_code == 200 and bad.json()["ok"] is False
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(llm.Stopped("stop")))
    stopped = client.post("/api/editing/gap", json={**body, "format": "text_hook"}, headers=headers(client))
    assert stopped.status_code == 200 and stopped.json()["ok"] is False and "stop switch" in stopped.json()["reason"]


def test_the_cli_lists_adds_and_switches_rules(conn, env, monkeypatch, capsys):
    from cc import cli
    add_post(conn, "p1")
    monkeypatch.setattr(llm, "call", say())
    monkeypatch.setattr(cli.db, "connect", lambda *a, **k: conn)
    assert cli.main(["rules", "--app", "demo", "add", "--text", "too loud", "--at", "3", "--post", "p1"]) == 0
    rid = json.loads(capsys.readouterr().out)["rule"]["id"]
    assert cli.main(["rules", "--app", "demo", "off", rid]) == 0
    assert json.loads(capsys.readouterr().out)["active"] is False
    assert cli.main(["rules", "--app", "demo", "list"]) == 0 and json.loads(capsys.readouterr().out)[0]["id"] == rid
    with pytest.raises(SystemExit):
        cli.main(["rules", "--app", "demo", "add", "--text", "x"])

