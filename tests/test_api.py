from workflow_fixtures import delivered
import asyncio
import json
import socket
import threading
import time
from datetime import timedelta

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from test_lanes import bare, lenv  # noqa: F401  (a fixture: the fake drive with two books)
from test_reels import env  # noqa: F401  (lenv builds on it)

from cc import api, config, db, jobs, llm, market, missions, reels
from cc.web import create_app

CARD = {"result": "3 reels", "lane": "reels", "why": "Reels bring installs", "cites": ["posthog.installs"], "steps": [{"type": "render"}, {"type": "post", "publishes": True}],
        "buys": [{"provider": "apify", "what": "trend data", "why": "free", "unit_price": "$0.003 a result", "max_usd": 0.6}],
        "publishes": [{"channel": "instagram", "count": 3}], "days": 2, "checks": ["claims are true"], "lock_keys": ["lane:reels"],
        "baseline": 0.1, "success_at": 0.2, "kill_at": 0.05, "target": 0.45, "basis": "own results", "target_metric": "reels.watch_ratio"}
DECISION = {"result": "Smaller sample", "lane": "decision", "why": "Gate is far", "steps": [], "question": "Lower the sample to 20?"}


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The data folder (the test database's): the timer counts as on while today.md there was written by a recent tick."""
    return tmp_path


def add_post(conn, pid, channel="instagram", length=30, views=100, ratio=0.5, hook_type="question", status="posted", when=None, results=True, book="001"):
    when = when or db.iso(db.utcnow() - timedelta(days=10))
    tags = {"book": book, "format": "clip", "length_s": length, "hook": f"hook {pid}", "hook_type": hook_type}
    conn.execute("INSERT INTO asset(id,app,kind,title,tags,status,created_at) VALUES(?,?,?,?,?,?,?)", (f"a_{pid}", "demo", "reel", f"title {pid}", json.dumps(tags), "live", when))
    conn.execute("INSERT INTO post(id,app,asset_id,channel,platform_post_id,url,scheduled_at,posted_at,status) VALUES(?,?,?,?,?,?,?,?,?)",
                 (pid, "demo", f"a_{pid}", channel, "x" + pid, f"https://example.com/{pid}", when, when if status == "posted" else None, status))
    if results:
        db.upsert_metric(conn, "demo", when[:10], "meta", "views", views, f"post:{pid}")
        if ratio is not None:
            db.upsert_metric(conn, "demo", when[:10], "meta", "avg_watch_time_ms", ratio * length * 1000, f"post:{pid}")


def seed_posts(conn):
    for i in range(1, 10):  # nine 30-second Instagram reels, watch ratios 0.1 to 0.9
        add_post(conn, f"p{i}", ratio=i / 10, hook_type="question" if i <= 5 else "scene" if i <= 8 else "promise", when=db.iso(db.utcnow() - timedelta(days=20 - i)))
    add_post(conn, "long1", length=60, ratio=0.05, views=50)
    add_post(conn, "long2", length=60, ratio=0.07, views=50)
    add_post(conn, "tt1", channel="tiktok", ratio=None, views=300)
    add_post(conn, "tt2", channel="tiktok", ratio=None, views=100)
    add_post(conn, "gone1", channel="facebook", results=False)  # posted ten days ago, no numbers
    add_post(conn, "next1", channel="youtube", status="scheduled", when=db.iso(db.utcnow() + timedelta(days=1)), results=False)
    reels.set_target(conn, "demo", "watch_ratio", 60, 0.45, "a benchmark page")


def test_status_reads_the_switch_the_timer_the_spend_and_the_running_missions(conn, home):
    s = api.status(conn)
    assert s == {"stop": False, "timer": {"installed": False, "last_tick": None},
                 "spend": {"month": db.iso()[:7], "spent_usd": 0, "cap_usd": 60},
                 "spend_by_provider": {"anthropic": {"name": "Anthropic", "month_usd": 0, "cap_usd": 60}, "openai": {"name": "OpenAI", "month_usd": 0, "cap_usd": 0, "models_allowed": None}},
                 "missions": {"running": 0, "limit": config.cfg()["limits"]["running_missions"]},
                 "worker": {"on": False, "heartbeat_s": None, "job_id": None}, "posting": {"can_post": True, "why": "the planner round is on"}, "user_id": "me",
                 "apps": [{"app_id": "demo", "user_id": "me", "kind": "store", "name": "Demo"}, {"app_id": "outreach", "user_id": "me", "kind": "outreach", "name": "Outreach"}]}
    (home / "today.md").write_text("tick ran")
    missions.create(conn, app="demo", lane="reels", title="Run", card=CARD, status="running")
    db.add_spend(conn, "anthropic", 1.25, app="demo")
    db.add_spend(conn, "apify", 9, app="demo")
    db.set_setting(conn, "stop", "1")
    s = api.status(conn)
    assert s["stop"] and s["timer"]["installed"] and s["timer"]["last_tick"].endswith("Z") and s["spend"]["spent_usd"] == 1.25 and s["missions"]["running"] == 1


def test_flow_stages_come_from_the_stored_numbers(conn, lenv, home):
    seed_posts(conn)
    lenv.lc["active"] = ["reels", "youtube", "web"]
    conn.execute("INSERT INTO asset(id,app,kind,status,created_at) VALUES('r1','demo','reel','rendered',?),('r2','demo','reel','checked',?),('r3','demo','reel','held',?)", (db.iso(),) * 3)
    f = api.flow(conn, "demo")
    make, check, post, measure, learn, ad = f["stages"]
    assert [s["key"] for s in f["stages"]] == ["make", "check", "post", "measure", "learn", "ad_candidate"]
    assert (make["count"], make["detail"]["reels_per_day"], make["detail"]["books_needed"]) == (2, 0.5, 12) and "0.5 reels a day under the 4-day" in make["fact"]
    assert (check["count"], check["detail"]) == (1, {"checked": 1, "held": 1})
    assert (post["count"], post["detail"]["posted"], post["detail"]["next_channel"]) == (1, 14, "youtube")
    assert (measure["count"], measure["unit"], measure["detail"]["no_results"]) == (13, "of 15 posts have views", 1) and "1 posts" in measure["fact"]
    assert (learn["count"], learn["unit"]) == (11, "Instagram posts scored") and learn["fact"] == "No lesson yet: no mission has finished"
    assert ad["count"] == 0 and ad["detail"]["gate_open"] is False and "locked" in ad["fact"]
    assert f["next_up"]["channel"] == "youtube" and f["next_up"]["title"] == "hook next1" and f["next_up"]["timezone"] == "America/New_York"


def test_flow_pass_line_best_openings_and_platforms(conn, lenv, home):
    lenv.lc["active"] = ["reels", "youtube", "web"]
    seed_posts(conn)
    f = api.flow(conn, "demo")
    line = f["pass_line"]
    assert (line["channel"], line["min_s"], line["max_s"], line["posts"], line["own_history"], line["any_length"]) == ("instagram", 8, 90, 11, True, False)  # 8 s: the shortest default format is now `glimpse`
    assert (line["median"], line["pass"], line["stop"]) == (0.4, 0.65, 0.28) and line["first_day"] < line["last_day"] and "median 0.4" in line["basis"]
    assert line["target"] == {"value": 0.45, "source": "a benchmark page", "max_s": 60}
    best = f["best"]
    assert [(t["hook"], t["views"], t["watch_ratio"], t["length_s"]) for t in best["top"]] == [("hook p9", 100, 0.9, 30), ("hook p8", 100, 0.8, 30), ("hook p7", 100, 0.7, 30)]
    assert best["median_watch_ratio"] == {"under_short": 0.5, "from_short": 0.06}
    assert [(o["hook_type"], o["posts"], o["enough"]) for o in f["openings"]["rows"]] == [("question", 7, True), ("scene", 3, False), ("promise", 1, False)]
    assert f["openings"]["rows"][0]["mean_watch_ratio"] == 0.2314 and f["openings"]["min_posts"] == 5
    plat = {p["channel"]: p for p in f["platforms"]["channels"]}
    assert [p["channel"] for p in f["platforms"]["channels"]][:2] == ["tiktok", "instagram"] and plat["tiktok"]["median_views"] == 200
    assert (plat["instagram"]["posts"], plat["instagram"]["with_views"], plat["instagram"]["watch_known"], plat["tiktok"]["watch_known"]) == (11, 11, True, False)
    assert plat["facebook"]["with_views"] == 0 and plat["facebook"]["median_views"] is None and "pins" in f["platforms"]["lanes_off"]


def test_flow_without_history_says_the_default_applies_and_no_target(conn, lenv, home):
    f = api.flow(conn, "demo")
    assert f["pass_line"]["own_history"] is False and f["pass_line"]["target"] is None and f["pass_line"]["median"] == 0.35 and "no history yet" in f["pass_line"]["basis"]
    assert f["next_up"] is None and f["best"]["top"] == [] and f["best"]["median_watch_ratio"] == {"under_short": None, "from_short": None}
    assert f["stages"][3]["count"] == 0 and f["openings"]["rows"] == []


def test_flow_waiting_and_blockers(conn, lenv, home):
    seed_posts(conn)
    for i in range(4):
        missions.create(conn, app="demo", lane="decision", title=f"Q{i}", card=DECISION)
    missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    missions.create(conn, app="demo", lane="reels", title="An idea", card={"result": "x", "why": "w", "idea": True}, status="idea")
    f = api.flow(conn, "demo")
    assert f["waiting"]["decisions"] == {"waiting": 4, "limit": 3, "free": 0} and f["waiting"]["cards"] == 1 and f["waiting"]["ideas"] == 1
    assert f["waiting"]["slots"]["cards_free_by_lane"]["reels"] == 1 and f["waiting"]["slots"]["decisions_free"] == 0
    assert [b["key"] for b in f["blockers"]] == ["few_books", "timer_off", "no_results"]
    assert f["blockers"][0]["text"] == "Only 2 books in the pool, so about 0.5 reels a day. 3 a day needs about 12."
    (home / "today.md").write_text("tick ran")
    db.set_setting(conn, "stop", "1")
    assert [b["key"] for b in api.flow(conn, "demo")["blockers"]] == ["stop_switch", "few_books", "no_results"]


def test_queue_cards_carry_what_a_card_screen_needs_and_a_signature_the_decide_route_accepts(conn):
    mid = missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    conn.execute("UPDATE mission SET critic=? WHERE id=?", (json.dumps({"by": "model", "score": 8.0, "reasons": ["grounded"]}), mid))
    missions.create(conn, app="demo", lane="decision", title="Gate", card=DECISION)
    run = missions.create(conn, app="demo", lane="reels", title="Running", card=CARD, status="running")
    missions.create(conn, app="demo", lane="reels", title="Paused", card=CARD, status="paused")
    db.add_spend(conn, "apify", 0.2, app="demo", mission_id=run)
    q = api.queue(conn, "demo")
    assert [c["title"] for c in q["waiting"]] == ["Reels", "Gate"] and [c["title"] for c in q["running"]] == ["Running"] and [c["title"] for c in q["paused"]] == ["Paused"]
    c = q["waiting"][0]
    assert (c["why"], c["basis"], c["target"], c["lines"]["pass"], c["lines"]["stop"], c["lines"]["baseline"]) == ("Reels bring installs", "own results", 0.45, 0.2, 0.05, 0.1)
    assert c["costs"]["max_usd"] == 0.6 and c["costs"]["buys"][0]["provider"] == "apify" and c["steps"][1] == {"type": "post", "publishes": True}
    assert c["critic"] == {"by": "model", "score": 8.0, "reasons": ["grounded"], "pass_mark": 8.0, "asked_by_owner": False} and q["waiting"][1]["question"] == "Lower the sample to 20?"
    assert q["running"][0]["costs"]["spent_usd"] == 0.2 and q["running"][0]["day"] == 0 and c["day"] is None
    assert missions.decide(conn, mid, "yes", c["signature"]) == "approved"
    assert api.queue(conn, "demo")["waiting"][0]["title"] == "Gate"


def test_queue_results_carry_verdict_numbers_cost_and_lesson_and_cards_carry_their_rule_and_locks(conn):
    done = missions.create(conn, app="demo", lane="reels", title="Done", card=CARD, status="running")
    delivered(conn,done)
    missions.finish(conn, done, {"watch_ratio": 0.2, "views": 300}, verdict="scale")
    conn.execute("UPDATE mission SET lesson='short wins' WHERE id=?", (done,))
    db.add_spend(conn, "apify", 0.3, app="demo", mission_id=done)
    old = missions.create(conn, app="demo", lane="reels", title="Old", card={**CARD, "imported": True}, status="running")
    delivered(conn,old)
    missions.finish(conn, old, {}, verdict=None)
    waiting = missions.create(conn, app="demo", lane="reels", title="W", card={**CARD, "show_me_first": True})
    q = api.queue(conn, "demo")
    assert [r["title"] for r in q["results"]] == ["Done"]
    r = q["results"][0]
    assert (r["verdict"], r["lesson"], r["cost_usd"]) == ("scale", "short wins", 0.3) and "20.0%" in r["numbers"][0] and "300" in r["numbers"][0]
    w = q["waiting"][0]
    assert w["id"] == waiting and w["locks"] == {"keys": ["lane:reels"], "cooldown_days": 14} and w["show_me_first"] is True and "own results" in w["kill_rule"]


def test_ideas_are_grouped_by_lane_with_their_free_slots(conn, lenv):
    for i in range(2):
        missions.create(conn, app="demo", lane="reels", title=f"Idea {i}", theme="mind", card={"result": "x", "why": f"because {i}", "idea": True}, status="idea")
    old = missions.create(conn, app="demo", lane="youtube", title="Old", card={"result": "x", "why": "w", "idea": True}, status="idea")
    conn.execute("UPDATE mission SET created_at=? WHERE id=?", (db.iso(db.utcnow() - timedelta(days=30)), old))
    out = api.ideas_view(conn, "demo")
    by = {l["lane"]: l for l in out["lanes"]}
    assert out["stored"] == 2 and out["free_total"] == 18 and out["per_lane_limit"] == 3
    assert by["reels"]["free"] == 1 and [i["why"] for i in by["reels"]["ideas"]] == ["because 1", "because 0"] and by["youtube"] == {"lane": "youtube", "free": 3, "ideas": []}
    assert by["reels"]["ideas"][0]["expires_at"] > by["reels"]["ideas"][0]["created_at"]


def test_posts_newest_first_filtered_and_capped(conn, monkeypatch):
    seed_posts(conn)
    everything = api.posts(conn, "demo")
    assert everything["total"] == 15 and everything["posts"][0]["post_id"] == "next1"
    ids = [p["post_id"] for p in everything["posts"]]
    assert ids.index("p9") < ids.index("p1")
    row = next(p for p in everything["posts"] if p["post_id"] == "p9")
    assert (row["views"], row["watch_ratio"], row["book"], row["length_s"], row["control"], row["hook_type"]) == (100, 0.9, "001", 30, False, "promise")
    assert [p["channel"] for p in api.posts(conn, "demo", channel="tiktok")["posts"]] == ["tiktok", "tiktok"]
    assert api.posts(conn, "demo", weeks=1)["total"] == 1  # only the scheduled one is newer than a week
    monkeypatch.setattr(api, "POSTS_CAP", 3)
    capped = api.posts(conn, "demo")
    assert len(capped["posts"]) == 3 and capped["total"] == 15 and capped["cap"] == 3


def test_settings_show_limits_lanes_routes_formats_scoring_and_targets_and_no_secret(conn, lenv):
    lenv.lc["active"] = ["reels", "youtube", "web"]
    reels.set_target(conn, "demo", "watch_ratio", 60, 0.45, "a benchmark page")
    s = api.settings(conn, "demo")
    assert s["limits"]["running_missions"] == 3 and s["lanes"]["active"] == lenv.lc["active"] and "pins" in s["lanes"]["off"]
    assert s["channels"]["youtube"] == {"slots": ["09:00", "13:00"], "route": "postiz"} and s["formats"]["motion"] == {"min_s": 10, "max_s": 60, "needs_buy": "cartesia"}
    assert s["scoring"]["tag_min_posts"] == 5 and s["targets"][0]["value"] == 0.45 and s["judged_channel"] == "instagram"
    assert s["mix"]["formats"] == ["promo", "text_hook", "glimpse"] and s["mix"]["max_picks"] == 6 and s["mix"]["within_days"] == 14
    assert [b["slug"] for b in s["mix"]["books"]] == ["014-x", "018-y"] and s["mix"]["books"][0]["chapters"][0] == {"n": 1, "title": "Chapter 1 title"}
    from conftest import SECRET
    assert SECRET not in json.dumps(s)


# ---- the routes -----------------------------------------------------------------------------------------------------

@pytest.fixture
def client(conn, lenv, home):
    return TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")


def dump(conn) -> list[str]:
    return list(conn.iterdump())


def test_every_v1_route_answers_json_and_changes_nothing(client, conn):
    seed_posts(conn)
    missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    before = dump(conn)
    for path in ("status", "ai-usage", "flow", "queue", "ideas", "posts", "parts", "product", "settings", "market", "patterns", "studio", "editing", "search", "schedules"):
        for query in ("", "?app=demo"):
            r = client.get(f"/api/v1/{path}{query}")
            assert r.status_code == 200 and r.headers["content-type"].startswith("application/json"), path
    assert client.get("/api/v1/flow").json() == client.get("/api/v1/flow?app=demo").json()
    assert client.get("/api/v1/posts?weeks=4&channel=instagram").json()["total"] == 11
    assert dump(conn) == before


def test_v1_refuses_unknown_apps_bad_hosts_bad_weeks_and_anything_but_get(client):
    assert client.get("/api/v1/flow?app=nope").status_code == 404
    assert client.get("/api/v1/posts?weeks=0").status_code == 422
    assert client.get("/api/v1/status", headers={"Host": "evil.example"}).status_code == 403
    for path in ("status", "ai-usage", "flow", "queue", "ideas", "posts", "settings", "stream", "market", "patterns", "studio", "editing", "search", "schedules"):
        for method in ("post", "put", "delete"):
            assert getattr(client, method)(f"/api/v1/{path}").status_code == 405, (method, path)


def test_v1_responses_hold_no_secret(client, conn):
    from conftest import SECRET
    seed_posts(conn)
    for path in ("status", "ai-usage", "flow", "queue", "ideas", "posts", "parts", "product", "settings"):
        assert SECRET not in client.get(f"/api/v1/{path}").text


# ---- the stream -----------------------------------------------------------------------------------------------------

def run(coro):
    return asyncio.run(coro)


async def take(gen, n):
    out = []
    async for chunk in gen:
        out.append(chunk)
        if len(out) == n:
            break
    await gen.aclose()
    return out


def fake_fingerprints(monkeypatch, *states):
    it = iter(states)
    monkeypatch.setattr(api, "fingerprint", lambda app: next(it))


def test_stream_sends_changed_only_when_something_moved_and_names_the_endpoints(monkeypatch):
    a, b = {"flow": (1,), "queue": (1,)}, {"flow": (1,), "queue": (2,)}
    fake_fingerprints(monkeypatch, a, a, b, b)
    out = run(take(api.stream("demo", 0.001, 1000), 2))
    assert out == [": connected\n\n", 'event: changed\ndata: {"endpoints": ["queue"]}\n\n']


def test_stream_sends_a_heartbeat_comment_when_quiet(monkeypatch):
    a = {"flow": (1,)}
    fake_fingerprints(monkeypatch, a, a, a)
    assert run(take(api.stream("demo", 0.001, 0), 2)) == [": connected\n\n", ": heartbeat\n\n"]


def test_fingerprint_moves_with_what_each_screen_shows(conn, home):
    base = api.fingerprint("demo")
    assert set(base) == {"status", "ai-usage", "flow", "queue", "ideas", "product", "posts", "parts", "board", "settings", "today", "ads", "market", "patterns", "studio", "editing", "search", "schedules", "runs", "templates", "connections", "outreach", "stores", "whiteboard"}
    missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    moved = api.fingerprint("demo")
    assert [k for k in base if base[k] != moved[k]] == ["whiteboard", "ai-usage", "flow", "queue", "runs", "templates", "ideas", "product", "board", "today"]
    db.set_setting(conn, "stop", "1")
    assert {k for k in moved if moved[k] != api.fingerprint("demo")[k]} == {"status", "flow", "queue", "board", "whiteboard"}
    add_post(conn, "p1")
    assert {k for k in base if api.fingerprint("demo")[k] != moved[k]} >= {"flow", "posts", "parts", "board"}


def test_the_stream_stops_polling_when_the_client_goes_away(conn, lenv, home, monkeypatch):
    """A real server on a free port: read the opening comment and a change, hang up, and the stream must stop checking the database."""
    monkeypatch.setattr(api, "STREAM_EVERY_S", 0.05)
    monkeypatch.setattr(api, "HEARTBEAT_S", 0.2)
    checks = []
    real = api.fingerprint
    monkeypatch.setattr(api, "fingerprint", lambda app: checks.append(1) or real(app))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.time() + 10
        while not server.started and time.time() < deadline:
            time.sleep(0.02)
        seen = []
        with httpx.stream("GET", f"http://127.0.0.1:{port}/api/v1/stream", headers={"Host": f"127.0.0.1:{config.cfg()['port']}"}, timeout=10) as r:
            assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
            for line in r.iter_lines():
                if line:
                    seen.append(line)
                if line == ": heartbeat" and not any(x.startswith("event:") for x in seen):
                    missions.create(conn, app="demo", lane="reels", title="New card", card=CARD)
                if any(x.startswith("data:") for x in seen):
                    break
        assert seen[0] == ": connected" and "event: changed" in seen and json.loads(next(x for x in seen if x.startswith("data:"))[5:])["endpoints"] == ["whiteboard", "ai-usage", "flow", "queue", "runs", "templates", "ideas", "product", "board", "today"]
        time.sleep(0.3)  # the server notices the closed connection
        settled = len(checks)
        time.sleep(0.5)
        assert len(checks) == settled
    finally:
        server.should_exit = True
        thread.join(10)
    assert not thread.is_alive()


def add_reel(conn, aid, status, tags=None, mission=None, created="2026-11-30T10:00:00Z"):
    spec = {"book": "014-x", "chapter": 1, "format": "text_hook", "hook_text": f"hook {aid}"}
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,title,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?)",
                 (aid, "demo", "reel", mission, f"title {aid}", json.dumps({"spec": spec, **(tags or {})}), status, created))


def add_part(conn, pid, kind, text):
    conn.execute("INSERT INTO asset(id,app,kind,title,tags,status,created_at) VALUES(?,?,?,?,?,?,?)", (pid, "demo", "part", text, json.dumps({"part": kind, "text": text}), "stored", db.iso()))


def add_post_row(conn, pid, asset, channel, status, when):
    conn.execute("INSERT INTO post(id,app,asset_id,channel,scheduled_at,posted_at,status) VALUES(?,?,?,?,?,?,?)", (pid, "demo", asset, channel, when, when if status == "posted" else None, status))


def test_board_puts_each_video_in_the_column_its_state_says(conn, lenv, home):
    add_part(conn, "part_o", "opening", "He made skis"), add_part(conn, "part_e", "ending", "Link in bio"), add_part(conn, "part_s", "story", "Chapter 1")
    add_reel(conn, "w1", "written")
    add_reel(conn, "r1", "rendered", {"length_s": 31.234})
    add_reel(conn, "c1", "checked", {"parts": ["part_o", "part_e"]})
    add_reel(conn, "h1", "held", {"reasons": ["caption too long", "no poster first"]}, created="2026-12-01T10:00:00Z")
    bare(conn, "m_paused", "paused")
    conn.execute("UPDATE mission SET pause_reason='preview' WHERE id='m_paused'")
    add_reel(conn, "w2", "written", mission="m_paused")
    add_reel(conn, "b1", "booked")
    add_post_row(conn, "cc:b1:youtube", "b1", "youtube", "scheduled", "2026-12-20T14:00:00Z")
    add_post_row(conn, "cc:b1:tiktok", "b1", "tiktok", "scheduled", "2026-12-20T14:00:00Z")
    add_reel(conn, "p1", "booked", {"parts": ["part_o"]})
    add_post_row(conn, "cc:p1:youtube", "p1", "youtube", "posted", "2026-12-02T14:00:00Z")
    add_post_row(conn, "cc:p1:tiktok", "p1", "tiktok", "posted", "2026-12-02T14:00:00Z")
    db.upsert_metric(conn, "demo", "2026-12-03", "meta", "views", 80, "post:cc:p1:youtube")
    db.upsert_metric(conn, "demo", "2026-12-03", "meta", "avg_watch_time_ms", 10000, "post:cc:p1:youtube")
    conn.execute("UPDATE asset SET tags=json_set(tags,'$.length_s',20) WHERE id='p1'")
    conn.execute("INSERT INTO asset(id,app,kind,title,tags,status,created_at) VALUES('ad_x','demo','ad_draft','Winner','{\"tracking_name\":\"p1\",\"source_reel\":\"p1\"}','staged',?)", (db.iso(),))
    b = api.board(conn, "demo")
    assert b["parts"] == {"opening": 1, "story": 1, "ending": 1} and b["cap"] == 12
    assert [b[k]["total"] for k in ("written", "stitched", "checked", "complete", "posted", "measured", "ad_candidate")] == [2, 1, 2, 1, 2, 1, 1]
    assert b["stitched"]["items"][0]["length_s"] == 31.2
    written = {i["id"]: i for i in b["written"]["items"]}
    assert written["w1"]["reason"] is None and written["w2"]["reason"] == "Waiting for you to look at it and resume the card"
    held, passed = b["checked"]["items"][0], b["checked"]["items"][1]  # newest first
    assert (held["id"], held["held"], held["reason"]) == ("h1", True, "caption too long; no poster first")
    assert passed["id"] == "c1" and not passed["held"] and passed["reason"] is None and [p["text"] for p in passed["parts"]] == ["He made skis", "Link in bio"]
    assert (passed["book"], passed["book_name"], passed["format"], passed["line"]) == ("014", "The Book", "text_hook", "hook c1")
    done = b["complete"]["items"][0]
    assert done["id"] == "b1" and [c["channel_name"] for c in done["channels"]] == ["TikTok", "YouTube"] and done["at"] == "2026-12-20T14:00:00Z"
    measured = b["measured"]["items"][0]
    assert (measured["channel"], measured["views"], measured["watch_ratio"], measured["parts"][0]["kind"]) == ("youtube", 80, 0.5, "opening")
    assert {i["channel"] for i in b["posted"]["items"]} == {"youtube", "tiktok"}
    assert b["ad_candidate"]["items"][0]["line"] == "Winner" and b["ad_candidate"]["gate_open"] is False


def test_board_shows_only_the_newest_twelve_but_counts_them_all(conn, lenv, home):
    for i in range(15):
        add_reel(conn, f"w{i:02d}", "written", created=f"2026-11-{i + 1:02d}T10:00:00Z")
    col = api.board(conn, "demo")["written"]
    assert col["total"] == 15 and len(col["items"]) == 12 and col["items"][0]["id"] == "w14"


def test_an_empty_board_has_empty_columns(conn, lenv, home):
    b = api.board(conn, "demo")
    assert [b[k]["total"] for k in ("written", "stitched", "checked", "complete", "posted", "measured", "ad_candidate")] == [0] * 7 and b["parts"] == {"opening": 0, "story": 0, "ending": 0}


def test_board_route_and_the_stream_know_about_it(client):
    assert client.get("/api/v1/board").json()["written"] == {"total": 0, "items": []}
    assert "board" in api.fingerprint("demo")


def test_product_route_shows_stored_findings_cards_and_nothing_private_and_writes_nothing(client, conn):
    now = db.iso()
    db.set_fact(conn, "demo", "error:e1", "summary", {"type": "StateError", "message": "Bad state", "users": 7, "count": 12}, now, "test")
    db.set_fact(conn, "demo", "review:r1", "entry", {"rating": 2, "title": "Crashes", "body": "It crashes on open", "theme": "crash"}, now, "test")
    db.set_fact(conn, "demo", "experiment:x1", "summary", {"name": "Paywall copy", "flag_key": "pw", "status": "running", "rollout_pct": 50}, now, "test")
    db.set_fact(conn, "demo", "shipped:m_aaaaaaaaaa", "release", {"mission_id": "m_aaaaaaaaaa", "title": "Fix it", "version": "1.2.3", "shipped_at": now, "verify_metric": "install_to_trial", "baseline": 1.0}, now, "owner")
    missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    r = client.get("/api/v1/product")
    assert r.status_code == 200
    body = r.json()
    assert body["app"] == "demo"
    assert {"signals", "health", "experiments", "shipped", "linear", "repos", "kinds", "cards"} <= set(body)
    ids = [s["id"] for s in body["signals"]]
    assert any(i.startswith("sig_err_") for i in ids) and any(i.startswith("sig_review_") for i in ids)
    assert body["health"]["errors"][0]["users"] == 7 and body["health"]["reviews"][0]["rating"] == 2
    assert body["experiments"]["posthog"][0]["name"] == "Paywall copy"
    assert body["shipped"][0]["version"] == "1.2.3"
    assert set(body["linear"]) == {"ready", "project", "state"} and all("path" not in x for x in body["repos"])
    assert body["cards"] == []  # the reels card is not an engineering card
    before = dump(conn)
    assert "None" not in json.dumps(client.get("/api/v1/product").json()).replace("null", "")  # absent values are JSON null, never the text None
    assert dump(conn) == before
    assert client.get("/api/v1/product?app=nope").status_code == 404


def test_product_route_lists_engineering_cards_waiting_or_running(client, conn):
    from cc import product
    made = product.quick_fix(conn, "demo", title="Fix the thing")
    cards = client.get("/api/v1/product").json()["cards"]
    assert [c["id"] for c in cards] == [made["id"]] and cards[0]["status"] == "waiting"


def test_product_route_groups_product_and_pipeline_missions(client, conn):
    card = {**CARD, "lane": "product"}
    w = missions.create(conn, app="demo", lane="product", title="Fix paywall", card={**card, "why": "drop"})
    missions.create(conn, app="demo", lane="pipeline", title="Fix tracking", card=card, status="running")
    missions.create(conn, app="demo", lane="reels", title="Not product", card=CARD)
    missions.create(conn, app="demo", lane="product", title="An idea", card={"result": "x", "why": "w", "idea": True}, status="idea")
    for i in range(12):
        m = missions.create(conn, app="demo", lane="product", title=f"Done {i}", card=card, status="running")
        delivered(conn,m)
        missions.finish(conn, m, {}, verdict="scale")
    before = dump(conn)
    groups = client.get("/api/v1/product").json()["missions"]
    assert dump(conn) == before
    assert set(groups) == {"waiting", "running", "ideas", "done"} and [m["title"] for m in groups["waiting"]] == ["Fix paywall"]
    assert groups["waiting"][0] == {"id": w, "lane": "product", "title": "Fix paywall", "status": "waiting", "why": "drop", "result": "3 reels", "created_at": groups["waiting"][0]["created_at"]}
    assert [m["title"] for m in groups["running"]] == ["Fix tracking"] and [m["title"] for m in groups["ideas"]] == ["An idea"]
    assert len(groups["done"]) == 10 and all(m["lane"] == "product" for m in groups["done"])


# ---- the market screens -----------------------------------------------------------------------------------------------

def mkt_item(conn, n, account="c1", **kw):
    row = dict(id=f"mi_{n:010d}", app="demo", platform="youtube", kind="organic", url=f"https://y/{n}", video_id=f"x{n}", account_id=account, account=f"Channel {account}", account_url=f"https://y/{account}",
               account_subs=1000, account_usual_views=20000.0, title=f"Title {n}", caption="About", thumb=f"https://img.test/{n}.jpg", query="book summary", views=100000, likes=5, comments=1,
               posted_at=db.iso(db.utcnow() - timedelta(days=10)), length_s=30.0, outlier=5.0, rank=n, of_n=10, kept=1, first_seen=db.iso(), fetched_at=db.iso())
    row.update(kw)
    conn.execute(f"INSERT INTO market_item({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))


def texts(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from texts(v)
    elif isinstance(x, list):
        for v in x:
            yield from texts(v)
    elif isinstance(x, str):
        yield x


def test_market_and_patterns_views_with_empty_tables(conn, lenv, home):
    m, p = api.market_view(conn, "demo"), api.patterns_view(conn, "demo")
    assert m["totals"] == {"captured": 0, "kept": 0, "decoded": 0, "accounts": 0, "patterns": 0, "approved": 0, "median_age_days": None, "gate_x": 3.0, "last_sweep": None}
    assert m["decoding"] == {"done": 0, "of": 0, "running": False} and m["run"] == {"state": "idle", "started_at": None, "spent_usd": 0.0, "max_usd": 5.0}
    assert m["items"] == m["accounts"] == m["trace"] == [] and m["graph"]["state"] == "idle"
    assert [s["id"] for s in m["sources"]] == ["own_results", "youtube", "instagram", "tiktok", "ad_library"]
    assert [n["id"] for n in m["graph"]["nodes"]] == ["own_results", "youtube", "instagram", "tiktok", "ad_library", "collector", "gate", "vision", "extractor", "library", "scorer", "approval", "writer", "judge", "maker", "queue"]
    assert p["counts"] == {"new": 0, "approved": 0, "held": 0, "rejected": 0} and p["patterns"] == [] and p["books"][0]["code"] == "014"
    for view in (m, p):
        assert "None" not in set(texts(view)) and not any("None" in t for t in texts(view))


def test_market_view_follows_the_contract(conn, lenv, home, monkeypatch):
    monkeypatch.setattr(api.config, "secret_or_none", lambda name: "x" if name == "GOOGLE_API_KEY" else None)
    d = lambda hook, tpl, **kw: json.dumps({"opening": "Open", "opening_from": "title", "on_screen": None, "visual": None, "hook_type": hook, "template": tpl, "format": "text on footage",  # noqa: E731
                                            "beats": [], "proof": None, "ask": None, "ask_type": None, "why": "Because.", "basis": ["title"], **kw})
    for n, acct in ((1, "c1"), (2, "c2"), (3, "c3")):  # three accounts use one pattern
        mkt_item(conn, n, acct, outlier=3.0 + n, dna=d("promise", "I {x} so you don't have to"), pattern_id="mp_strong")
    mkt_item(conn, 4, "c1", dna=d("scene", "A {y}"), pattern_id="mp_single", outlier=9.0)
    mkt_item(conn, 5, "c4", kept=0, outlier=1.2, views=500)
    mkt_item(conn, 6, "c4", kept=1, outlier=3.4, views=50000)  # kept, not decoded
    for pid, hook in (("mp_strong", "promise"), ("mp_single", "scene")):
        conn.execute("INSERT INTO market_pattern(id,app,hook_type,format,template,why,status,created_at,updated_at) VALUES(?,?,?,?,?,?,'new',?,?)",
                     (pid, "demo", hook, "text on footage", "T " + pid, "why", db.iso(), db.iso()))
    conn.execute("INSERT INTO market_event(app,at,title,text) VALUES('demo',?,?,?)", (db.iso(), "Pattern library refreshed", "2 patterns linked"))
    m = api.market_view(conn, "demo")
    assert (m["totals"]["captured"], m["totals"]["kept"], m["totals"]["decoded"], m["totals"]["accounts"], m["totals"]["patterns"], m["totals"]["median_age_days"]) == (6, 5, 4, 4, 2, 10)
    assert m["decoding"] == {"done": 4, "of": 5, "running": False}
    by = {i["id"]: i for i in m["items"]}
    strong = by["mi_0000000001"]
    assert strong["verdict"] == "strong" and by["mi_0000000004"]["verdict"] == "study" and by["mi_0000000006"]["verdict"] == "study" and by["mi_0000000005"]["verdict"] == "ordinary"
    assert set(strong) == {"id", "platform", "kind", "url", "account", "title", "thumb", "query", "views", "likes", "comments", "posted_at", "age_days", "length_s", "views_per_day", "outlier",
                           "rank", "of", "top_pct", "kept", "verdict", "pattern_id", "dna"}
    assert (strong["age_days"], strong["views_per_day"], strong["top_pct"], strong["length_s"], strong["kept"]) == (10, 10000, 0.1, 30, True) and strong["dna"]["hook_type"] == "promise"
    assert by["mi_0000000006"]["dna"] is None
    assert [s["state"] for s in m["sources"]] == ["live", "live", "locked", "locked", "locked"] and m["sources"][1]["items"] == 6 and m["sources"][2]["note"] == "Needs an Apify key and a priced card"
    a = {x["account"]: x for x in m["accounts"]}["Channel c1"]
    assert (a["items"], a["kept"], a["subs"], a["median_outlier"], len(a["thumbs"])) == (2, 2, 1000, 6.5, 2) and [x["kept"] for x in m["accounts"]] == sorted((x["kept"] for x in m["accounts"]), reverse=True)
    nodes = {n["id"]: n for n in m["graph"]["nodes"]}
    assert nodes["youtube"]["state"] == "live" and nodes["instagram"]["state"] == "locked" and nodes["judge"]["state"] == "off" and nodes["judge"]["stat"] == "not examined yet"
    assert (nodes["gate"]["stat"], nodes["extractor"]["stat"], nodes["library"]["stat"], nodes["approval"]["stat"]) == ("5 kept of 6", "4 decoded", "2 patterns", "2 waiting for you")
    assert {n["kind"] for n in nodes.values()} == {"source", "rule", "agent", "store", "person"} and len(m["graph"]["links"]) == 16
    assert {(l["from"], l["to"]) for l in m["graph"]["links"]} >= {("youtube", "collector"), ("collector", "gate"), ("gate", "vision"), ("extractor", "library"), ("approval", "writer"), ("maker", "queue")}
    assert m["trace"] == [{"at": m["trace"][0]["at"], "title": "Pattern library refreshed", "text": "2 patterns linked"}]
    p = api.patterns_view(conn, "demo")
    assert [x["id"] for x in p["patterns"]] == ["mp_strong", "mp_single"]  # one account only: last, however large its outlier
    top = p["patterns"][0]
    assert (top["reels"], top["accounts"], top["median_outlier"], top["score"], top["status"], top["ours"], top["decided_at"]) == (3, 3, 5.0, 7.9, "new", None, None)
    assert p["patterns"][1]["score"] == 0.0 and top["examples"][0]["outlier"] == 6.0 and top["examples"][0]["opening"] == "Open" and len(top["examples"]) == 3
    assert set(top["examples"][0]) == {"id", "title", "account", "thumb", "url", "outlier", "views", "opening"} and p["counts"]["new"] == 2


def test_the_views_read_and_write_nothing(client, conn):
    mkt_item(conn, 1)
    before = dump(conn)
    for path in ("market", "patterns"):
        assert client.get(f"/api/v1/{path}").status_code == 200
    assert dump(conn) == before
    assert client.get("/api/v1/market?app=nope").status_code == 404


def test_the_market_fingerprints_move_with_items_ticks_events_and_the_run(conn, home):
    base = api.fingerprint("demo")
    mkt_item(conn, 1)
    one = api.fingerprint("demo")
    assert {k for k in base if base[k] != one[k]} - {"editing"} in ({"market", "patterns"}, {"market"})  # the Editing map reads kept market reels too
    conn.execute("INSERT INTO market_event(app,at,title,text) VALUES('demo',?,'x','y')", (db.iso(),))
    assert api.fingerprint("demo")["market"] != one["market"] and api.fingerprint("demo")["patterns"] == one["patterns"]
    conn.execute("INSERT INTO market_pattern(id,app,hook_type,format,template,status,created_at,updated_at) VALUES('mp_a','demo','promise','list','T','new','2026-12-05T00:00:00Z','2026-12-05T00:00:00Z')")
    two = api.fingerprint("demo")
    assert two["patterns"] != one["patterns"]
    conn.execute("UPDATE market_pattern SET status='approved'")
    assert api.fingerprint("demo")["patterns"] != two["patterns"] and api.fingerprint("demo")["market"] != two["market"]
    three = api.fingerprint("demo")
    db.set_setting(conn, "market.run", '{"demo":{"state":"running"}}')
    assert api.fingerprint("demo")["market"] != three["market"]
    conn.execute("INSERT INTO asset(id,app,kind,title,tags,status) VALUES('part_x','demo','part','Line','{\"part\":\"opening\",\"text\":\"Line\",\"pattern\":\"mp_a\"}','stored')")
    assert api.fingerprint("demo")["patterns"] != three["patterns"]


def mkt_headers(client):
    token = (config.db_path().parent / "web.token").read_text().strip()
    return {"X-CC-Token": token, "Origin": f"http://127.0.0.1:{config.cfg()['port']}"}


def test_market_posts_need_the_token_and_decide_records_the_tick(client, conn):
    conn.execute("INSERT INTO market_pattern(id,app,hook_type,format,template,status,created_at,updated_at) VALUES('mp_a','demo','promise','list','T','new','2026-12-05T00:00:00Z','2026-12-05T00:00:00Z')")
    url = "/api/market/patterns/mp_a/decide"
    assert client.post(url, json={"app": "demo", "action": "approve"}).status_code == 403
    assert client.post(url, json={"app": "demo", "action": "approve"}, headers={**mkt_headers(client), "X-CC-Token": "wrong"}).status_code == 403
    r = client.post(url, json={"app": "demo", "action": "approve"}, headers=mkt_headers(client))
    assert r.json() == {"ok": True, "status": "approved"} and api.patterns_view(conn, "demo")["counts"]["approved"] == 1
    assert client.post(url, json={"app": "demo", "action": "maybe"}, headers=mkt_headers(client)).json()["reason"].startswith("Unknown choice")
    assert client.post("/api/market/patterns/mp_zzz/decide", json={"app": "demo", "action": "hold"}, headers=mkt_headers(client)).json() == {"ok": False, "reason": "There is no such pattern."}
    assert client.post(url, json={"app": "nope", "action": "hold"}, headers=mkt_headers(client)).status_code == 404


# ---- the search screen ----------------------------------------------------------------------------------------------------

def test_search_view_route_answers_the_contract_and_the_fingerprint_moves_with_its_tables(client, conn):
    v = client.get("/api/v1/search").json()
    assert v["app"] == "demo" and v["totals"]["questions"] == 25 and len(v["steps"]) == 8 and client.get("/api/v1/search?app=nope").status_code == 404
    base = api.fingerprint("demo")["search"]
    conn.execute("INSERT INTO search_event(app,at,title,text) VALUES('demo',?,'x','y')", (db.iso(),))
    assert api.fingerprint("demo")["search"] != base
    base = api.fingerprint("demo")["search"]
    missions.create(conn, app="demo", lane="aeo", title="Page", card={"steps": []})
    assert api.fingerprint("demo")["search"] != base
    base = api.fingerprint("demo")["search"]
    missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    assert api.fingerprint("demo")["search"] == base  # a reels card is not the search screen's business


def test_search_run_starts_in_the_background_and_refuses_a_second_or_the_stop_switch(client, conn, monkeypatch):
    from cc import search
    started = []
    monkeypatch.setattr(search, "run", lambda app, claimed=False: started.append((app, claimed)))
    assert client.post("/api/search/run", json={"app": "demo"}).status_code == 403
    r = client.post("/api/search/run", json={"app": "demo"}, headers=mkt_headers(client)).json()
    assert r["ok"] is True and r["state"] == "running" and r["job"].startswith("j_") and started == []  # a worker job, not a thread in the web process
    assert [j["type"] for j in conn.execute("SELECT type FROM job")] == ["button.search_run"]
    assert client.post("/api/search/run", json={"app": "demo"}, headers=mkt_headers(client)).json() == {"ok": False, "reason": "A run is already going."}
    assert client.get("/api/v1/search").json()["run"]["state"] == "running"
    db.set_setting(conn, "search.run", "{}")
    db.set_setting(conn, "stop", "1")
    assert "stop switch" in client.post("/api/search/run", json={"app": "demo"}, headers=mkt_headers(client)).json()["reason"]


def test_search_card_makes_a_card_and_answers_plainly_when_it_cannot(client, conn, monkeypatch):
    from types import SimpleNamespace

    from cc import brain, db, llm, search
    db.upsert_metric(conn, "demo", db.iso()[:10], "search_console", "clicks", 1.0, "q:seed")  # R83: a site card needs a Search Console pull on file
    monkeypatch.setattr(search, "state", SimpleNamespace(scoreboard=lambda c, app: {"gates": [], "health": [], "numbers": []}, metric_ids=lambda c, app: set()))
    monkeypatch.setattr(brain, "snapshot", lambda c, app: {"app": app})
    q = search.questions("demo")[7]  # blinkist alternatives
    url, body = f"/api/search/questions/{q['id']}/card", {"app": "demo", "kind": "page"}
    assert client.post(url, json=body).status_code == 403
    assert client.post(url, json=body, headers=mkt_headers(client)).json() == {"ok": False, "reason": "Ask the engines first: no answer is stored for this question yet."}
    assert client.post("/api/search/questions/q_nope/card", json=body, headers=mkt_headers(client)).json() == {"ok": False, "reason": "There is no such question."}
    conn.execute("INSERT INTO search_answer(app,run_id,engine,question_id,repeat,at,named,cited_us,names,cited,answer,usd) VALUES('demo','sr_1','claude',?,1,?,0,0,'[\"Blinkist\"]','[]','A.',0)", (q["id"], db.iso()))
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(llm.CapExceeded("cap")))
    assert client.post(url, json=body, headers=mkt_headers(client)).json() == {"ok": False, "reason": "The monthly model budget is used up, so no card was made."}
    monkeypatch.setattr(llm, "call", lambda role, **k: SimpleNamespace(parsed=brain.Verdicts(scores=[brain.Score(index=0, score=9, reasons=["ok"])]), cost_usd=0.0))
    r = client.post(url, json=body, headers=mkt_headers(client)).json()
    assert r["ok"] and r["id"].startswith("m_") and r["title"].startswith("One AEO page") and client.get("/api/v1/search").json()["questions"][7]["card_id"] == r["id"]
    brief = next(c["brief"] for c in api.queue(conn, "demo")["waiting"] if c["id"] == r["id"])
    assert brief["source"]["area"] == "Search" and brief["source"]["reference"] == q["id"]
    assert brief["source"]["facts"]["answer_runs"] == "sr_1" and brief["source"]["facts"]["question"] == q["text"]
    assert "already waiting" in client.post(url, json=body, headers=mkt_headers(client)).json()["reason"]


def test_search_propose_answers_with_the_cards_the_held_picks_and_the_spend(client, conn, monkeypatch):
    from types import SimpleNamespace

    from cc import llm, search
    url = "/api/search/propose"
    assert client.post(url, json={"app": "demo"}).status_code == 403
    assert "no gap to plan from" in client.post(url, json={"app": "demo"}, headers=mkt_headers(client)).json()["reason"]
    conn.execute("INSERT INTO search_answer(app,run_id,engine,question_id,repeat,at,named,cited_us,names,cited,answer,usd) VALUES('demo','sr_1','claude',?,1,?,0,0,'[]','[]','A.',0)", (search.questions("demo")[0]["id"], db.iso()))
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(llm.Stopped("stop")))
    assert client.post(url, json={"app": "demo"}, headers=mkt_headers(client)).json() == {"ok": False, "reason": "The stop switch is on, so no card plan was made."}
    monkeypatch.setattr(llm, "call", lambda *a, **k: SimpleNamespace(parsed=search.Picks(picks=[search.Pick(question_id="q_invented", kind="page", reason="r")]), cost_usd=0.0))
    assert client.post(url, json={"app": "demo"}, headers=mkt_headers(client)).json() == {"ok": True, "cards": [], "held": [{"title": "q_invented", "reason": "The planner picked a question that is not a gap here."}], "usd": 0.0}


def test_market_run_starts_in_the_background_and_refuses_a_second_or_the_stop_switch(client, conn, monkeypatch):
    from cc import market
    started = []
    monkeypatch.setattr(market, "run", lambda app, claimed=False: started.append((app, claimed)))
    assert client.post("/api/market/run", json={"app": "demo"}).status_code == 403
    r = client.post("/api/market/run", json={"app": "demo"}, headers=mkt_headers(client)).json()
    assert r["ok"] is True and r["state"] == "running" and r["job"].startswith("j_")
    assert [j["type"] for j in conn.execute("SELECT type FROM job")] == ["button.market_run"]
    assert client.post("/api/market/run", json={"app": "demo"}, headers=mkt_headers(client)).json() == {"ok": False, "reason": "A run is already going."}
    assert api.market_view(conn, "demo")["run"]["state"] == "running"
    db.set_setting(conn, "market.run", "{}")
    db.set_setting(conn, "stop", "1")
    assert "stop switch" in client.post("/api/market/run", json={"app": "demo"}, headers=mkt_headers(client)).json()["reason"]


def test_market_write_stores_openings_and_answers_plainly_on_trouble(client, conn, monkeypatch):
    from cc import llm, market
    conn.execute("INSERT INTO market_pattern(id,app,hook_type,format,template,why,status,created_at,updated_at) VALUES('mp_a','demo','promise','list','I {x} so you can','w','new','2026-12-05T00:00:00Z','2026-12-05T00:00:00Z')")
    url, body = "/api/market/patterns/mp_a/write", {"app": "demo", "book": "014"}
    assert client.post(url, json=body).status_code == 403
    assert client.post(url, json=body, headers=mkt_headers(client)).json() == {"ok": False, "reason": "Tick the pattern first: openings are only written for an approved pattern."}
    market.decide(conn, "demo", "mp_a", "approve")
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(llm.CapExceeded("cap")))
    assert client.post(url, json=body, headers=mkt_headers(client)).json() == {"ok": False, "reason": "The monthly model budget is used up, so no opening lines was made."}
    from types import SimpleNamespace
    monkeypatch.setattr(llm, "call", lambda *a, **k: SimpleNamespace(parsed=market.Openings(lines=["Franklin kept a ledger of his flaws", "Thirteen virtues and one page", "A week, one habit, one line", "Extra line"]), cost_usd=0.01))
    r = client.post(url, json=body, headers=mkt_headers(client)).json()
    assert r["ok"] and [o["text"] for o in r["openings"]] == ["Franklin kept a ledger of his flaws", "Thirteen virtues and one page", "A week, one habit, one line"] and r["usd"] == 0.01
    assert [p["id"] for p in client.get("/api/v1/parts?kind=opening").json()["parts"]] == [o["id"] for o in r["openings"]] or {o["id"] for o in r["openings"]} <= {p["id"] for p in client.get("/api/v1/parts").json()["parts"]}
    assert [o["text"] for o in client.get("/api/v1/patterns").json()["patterns"][0]["openings"]] == [o["text"] for o in r["openings"]]


# ---- the judge in the views, the YouTube source, the studio -------------------------------------------------------------------

@pytest.fixture
def no_token(monkeypatch, tmp_path):
    monkeypatch.setattr("cc.youtube.token_path", lambda: tmp_path / "no-youtube-token.json")
    monkeypatch.setattr(api.config, "secret_or_none", lambda name: None)


EXAM = {"at": "2026-12-05T10:00:00Z", "model": "local:gemma4:31b", "pairs": 150, "consistent": 0.8, "correct": 0.63, "correct_when_consistent": 0.7, "baseline_shorter": 0.5, "unreadable": 0,
        "seconds": 60.0, "usd": 0.0, "pass_at": 0.6, "min_pairs": 100, "stopped": None, "passed": True}


def test_the_judge_in_the_patterns_and_market_views(conn, lenv, home, no_token):
    off = api.patterns_view(conn, "demo")["judge"]
    assert off == {"model": "local:gemma4:31b", "state": "off", "exam": None}
    node = lambda: {n["id"]: n for n in api.market_view(conn, "demo")["graph"]["nodes"]}["judge"]  # noqa: E731
    assert (node()["state"], node()["stat"]) == ("off", "not examined yet")
    db.set_setting(conn, "judge.exam.local:gemma4:31b", json.dumps({**EXAM, "correct": 0.42, "passed": False}))
    assert (node()["state"], node()["stat"]) == ("off", "right 42% of the time when steady (80% of 150 pairs), needs 60%") and api.patterns_view(conn, "demo")["judge"]["state"] == "off"
    db.set_setting(conn, "judge.exam.local:gemma4:31b", json.dumps({**EXAM, "consistent": 0.63, "correct": 0.9, "passed": False}))
    assert node()["stat"] == "changes its answer with the order too often (63% steady, needs 70%)"
    db.set_setting(conn, "judge.exam.local:gemma4:31b", json.dumps({**EXAM, "pairs": 40, "passed": False}))
    assert node()["stat"] == "right 63% of the time when steady (80% of 40 pairs), needs 100 pairs"
    db.set_setting(conn, "judge.exam.local:gemma4:31b", json.dumps(EXAM))
    j = api.patterns_view(conn, "demo")["judge"]
    assert j["state"] == "on" and j["exam"] == {k: EXAM[k] for k in ("at", "model", "pairs", "consistent", "correct", "baseline_shorter", "pass_at", "passed")}
    assert (node()["state"], node()["stat"], node()["tool"]) == ("live", "right 63% of the time when steady (80% of 150 pairs)", "local:gemma4:31b")


def test_youtube_is_live_with_the_key_or_the_sign_in_and_the_note_names_both_ways(conn, lenv, home, no_token, tmp_path, monkeypatch):
    yt = lambda: api.market_view(conn, "demo")["sources"][1]  # noqa: E731
    assert yt()["state"] == "locked" and "GOOGLE_API_KEY" in yt()["note"] and "cc youtube auth" in yt()["note"]
    (tmp_path / "token.json").write_text("{}")
    monkeypatch.setattr("cc.youtube.token_path", lambda: tmp_path / "token.json")
    assert (yt()["state"], yt()["note"]) == ("live", None)
    monkeypatch.setattr("cc.youtube.token_path", lambda: tmp_path / "none.json")
    monkeypatch.setattr(api.config, "secret_or_none", lambda name: "x" if name == "GOOGLE_API_KEY" else None)
    assert yt()["state"] == "live"


def test_studio_view_lists_engines_angles_channels_open_cards_and_key_names_only(conn, lenv, home, monkeypatch):
    from cc import studio
    monkeypatch.setattr(studio.sources, "has_key", lambda s: s["id"] in ("cartesia",))
    for status, template in (("waiting", "studio.reel"), ("running", "studio.reel"), ("done", "studio.reel"), ("waiting", "reels.daily")):
        missions.create(conn, app="demo", lane="reels", title=f"{status} {template}", card={**CARD, "template": template}, status=status)
    v = api.studio_view(conn, "demo")
    assert set(v) == {"app", "engines", "archetypes", "channels", "cards", "propose"} and v["propose"] == {"max_count": 3}
    by = {e["id"]: e for e in v["engines"]}
    assert list(by) == ["hybrid_local", "veo_hybrid", "arcads_ugc", "heygen_ugc", "creatify_ugc"]
    assert set(by["hybrid_local"]) == {"id", "label", "what", "price", "usd_per_reel", "ready", "missing_keys"}
    assert (by["hybrid_local"]["label"], by["hybrid_local"]["price"], by["hybrid_local"]["usd_per_reel"], by["hybrid_local"]["ready"], by["hybrid_local"]["missing_keys"]) == ("Hybrid Studio", "About $0.05\u2013$0.08 a reel", 0.05, True, [])
    assert by["arcads_ugc"]["ready"] is False and by["arcads_ugc"]["missing_keys"] and by["arcads_ugc"]["price"] == "About $2.00 a reel" and by["veo_hybrid"]["missing_keys"]
    assert v["archetypes"][0] == {"id": "auto", "label": "Auto \u2014 Brain picks highest-converting angle"} and {c["id"] for c in v["channels"]} >= {"instagram", "tiktok"}
    assert [c["title"] for c in v["cards"]] == ["running studio.reel", "waiting studio.reel"] or sorted(c["status"] for c in v["cards"]) == ["running", "waiting"]
    assert set(v["cards"][0]) == {"id", "title", "status", "created_at"}


def test_studio_route_is_read_only_and_the_propose_answers_have_the_documented_shapes(client, conn, monkeypatch):
    from cc import studio
    monkeypatch.setattr(studio.sources, "has_key", lambda s: True)
    before = dump(conn)
    assert client.get("/api/v1/studio").status_code == 200 and client.get("/api/v1/studio?app=nope").status_code == 404 and dump(conn) == before
    from conftest import SECRET
    assert SECRET not in client.get("/api/v1/studio").text
    hdr = mkt_headers(client)
    quote = client.post("/api/studio/propose", json={"app": "demo", "engine": "hybrid_local", "channels": ["instagram"], "count": 1}, headers=hdr).json()
    assert list(quote) == ["ok", "confirm", "worst_case_usd", "cards", "prompt_source", "prompt_version", "reason"] and quote["ok"] and quote["confirm"] is False and quote["cards"] == []
    bad = client.post("/api/studio/propose", json={"app": "demo", "engine": "nope"}, headers=hdr).json()
    assert bad == {"ok": False, "confirm": False, "cards": [], "reason": "Unknown video engine 'nope'."}


# ---- schedules ----------------------------------------------------------------------------------------------------------

def test_schedules_route_answers_the_contract_and_the_fingerprint_moves_with_a_change(client, conn):
    v = client.get("/api/v1/schedules").json()
    assert v["app"] == "demo" and v["changes"] == [] and v["timer"]["every_minutes"] == 15 and client.get("/api/v1/schedules?app=nope").status_code == 404
    assert [j["id"] for j in v["jobs"]][:2] == ["brain.morning", "brain.judge"] and next(j for j in v["jobs"] if j["id"] == "market.run")["enabled"] is False
    base = api.fingerprint("demo")["schedules"]
    assert client.post("/api/schedules/market.run", json={"app": "demo", "enabled": True}, headers=mkt_headers(client)).json()["ok"] is True
    assert api.fingerprint("demo")["schedules"] != base


def test_schedules_post_needs_the_token_changes_only_when_a_job_runs_and_refuses_in_plain_words(client, conn):
    url = "/api/schedules/brain.morning"
    body = {"app": "demo", "every": {"kind": "daily", "hour": 9}}
    assert client.post(url, json=body).status_code == 403
    assert client.post(url, json=body, headers={**mkt_headers(client), "X-CC-Token": "wrong"}).status_code == 403
    before = {r[0]: r[1] for r in conn.execute("SELECT key, value FROM setting")}
    r = client.post(url, json=body, headers=mkt_headers(client)).json()
    assert r["ok"] is True and r["job"]["id"] == "brain.morning" and r["job"]["every"] == {"kind": "daily", "hour": 9} and r["job"]["changed_at"] and r["job"]["default"]["every"]["hour"] == 6
    after = {r[0]: r[1] for r in conn.execute("SELECT key, value FROM setting")}
    assert {k for k in after if after[k] != before.get(k)} <= {"schedule.brain.morning", "schedule.brain.morning.last", "schedule.changes"} and "schedule.brain.morning" in after      # nothing else: no cap, limit, switch or model
    assert client.get("/api/v1/schedules").json()["changes"][0]["to"] == "daily at 09:00"
    off = client.post(url, json={"app": "demo", "enabled": False}, headers=mkt_headers(client)).json()
    assert off["job"]["enabled"] is False and off["job"]["next_due"] is None
    assert client.post(url, json={"app": "demo", "reset": True}, headers=mkt_headers(client)).json()["job"]["changed_at"] is None
    for bad, words in (({"app": "demo", "every": {"kind": "daily", "hour": 24}}, "0 to 23"), ({"app": "demo"}, "Nothing was changed"), ({"app": "demo", "reset": True, "enabled": True}, "on its own"),
                       ({"app": "demo", "every": {"kind": "monthly", "day_of_month": 29, "hour": 1}}, "1 to 28")):
        out = client.post(url, json=bad, headers=mkt_headers(client)).json()
        assert out["ok"] is False and words in out["reason"]
    assert client.post("/api/schedules/nope", json={"app": "demo", "enabled": True}, headers=mkt_headers(client)).json() == {"ok": False, "reason": "There is no such schedule."}
    assert client.post("/api/schedules/collect.asc", json={"app": "demo", "every": {"kind": "daily", "hour": 1}}, headers=mkt_headers(client)).json()["ok"] is False
    assert client.post(url, json={"app": "nope", "enabled": True}, headers=mkt_headers(client)).status_code == 404
    assert client.post(url, json={"app": "demo", "enabled": "yes"}, headers=mkt_headers(client)).status_code == 422


# ---- a card's own pipeline, one card from a pattern -------------------------------------------------------------------------

def test_the_queue_fingerprint_moves_when_a_job_an_asset_or_a_post_changes(conn, home):
    seen = [api.fingerprint("demo")["queue"]]
    jid = jobs.enqueue(conn, "reels.write", {}, app="demo")
    seen.append(api.fingerprint("demo")["queue"])
    conn.execute("UPDATE job SET status='done', updated_at='2099-01-01T00:00:00Z' WHERE id=?", (jid,))
    seen.append(api.fingerprint("demo")["queue"])
    conn.execute("INSERT INTO asset(id,app,kind,status,created_at) VALUES('r1','demo','reel','written',?)", (db.iso(),))
    seen.append(api.fingerprint("demo")["queue"])
    conn.execute("UPDATE asset SET status='rendered' WHERE id='r1'")
    seen.append(api.fingerprint("demo")["queue"])
    conn.execute("INSERT INTO post(id,app,asset_id,channel,status,scheduled_at) VALUES('p1','demo','r1','instagram','scheduled',?)", (db.iso(),))
    seen.append(api.fingerprint("demo")["queue"])
    assert len(set(seen)) == len(seen) and api.fingerprint("demo")["queue"] == seen[-1]


def test_the_pattern_card_route_needs_the_token_and_answers_ok_declined_and_model_trouble(client, conn, monkeypatch):
    url, body = "/api/market/patterns/mp_a/card", {"app": "demo", "book": "014"}
    made = []
    monkeypatch.setattr(market, "pattern_card", lambda c, app, pid: made.append((app, pid)) or {"ok": True, "id": "m_1", "title": "T", "opening": "O", "usd": 0.01})
    assert client.post(url, json=body).status_code == 403 and made == []
    assert client.post(url, json=body, headers=mkt_headers(client)).json() == {"ok": True, "id": "m_1", "title": "T", "opening": "O", "usd": 0.01} and made == [("demo", "mp_a")]  # a stray book in the body is ignored
    assert client.post(url, json={"app": "nope", "book": "014"}, headers=mkt_headers(client)).status_code == 404
    monkeypatch.setattr(market, "pattern_card", lambda *a: {"ok": False, "reason": "You rejected this pattern. Undo that first.", "usd": 0})
    assert client.post(url, json=body, headers=mkt_headers(client)).json()["reason"] == "You rejected this pattern. Undo that first."
    monkeypatch.setattr(market, "pattern_card", lambda *a: (_ for _ in ()).throw(market.Declined("Tick the pattern first.")))
    assert client.post(url, json=body, headers=mkt_headers(client)).json() == {"ok": False, "reason": "Tick the pattern first."}
    monkeypatch.setattr(market, "pattern_card", lambda *a: (_ for _ in ()).throw(llm.CapExceeded("cap")))
    assert client.post(url, json=body, headers=mkt_headers(client)).json() == {"ok": False, "reason": "The monthly model budget is used up, so no reels card was made."}


def test_the_numbers_refresh_route_needs_the_token_and_answers_at_once(client, conn, monkeypatch):
    assert client.post("/api/numbers/refresh", json={"app": "demo"}).status_code == 403 and not conn.execute("SELECT 1 FROM job").fetchall()
    r = client.post("/api/numbers/refresh", json={"app": "demo"}, headers=mkt_headers(client)).json()
    assert r["ok"] is True and r["state"] == "running" and [j["type"] for j in conn.execute("SELECT type FROM job")] == ["button.numbers_refresh"]
    assert client.post("/api/numbers/refresh", json={"app": "demo"}, headers=mkt_headers(client)).json() == {"ok": True, "state": "running"}  # a second click adds nothing
    assert client.post("/api/numbers/refresh", json={"app": "nope"}, headers=mkt_headers(client)).status_code == 404


def test_queue_cards_carry_phase_and_runs_route(client, conn):
    from cc import ledger
    mid = missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    ledger.emit(conn, mid, "note", "hello")
    q = client.get("/api/v1/queue").json()
    c = q["waiting"][0]
    assert (c["phase"], c["need"], c["step"], c["heartbeat_s"], c["handoff_path"], c["spent_usd"]) == ("you", "yes", None, None, None, 0)
    assert c["now"]["kind"] == "note" and c["phase_why"] and q["worker"] == {"on": False, "heartbeat_s": None, "job_id": None}
    r = client.get(f"/api/v1/runs/{mid}").json()
    assert r["brief"] == c["brief"]
    assert set(r) == {"brief", "workflow", "source_question", "billing_followup", "verification", "billing_report", "cursor_handoff", "billing_recovery", "investigation", "parent_id", "answer_only", "app", "outcome", "prompt_uses", "mission_id", "title", "lane", "template", "template_key", "template_name", "template_inferred", "template_version", "phase", "need", "phase_why", "heartbeat_s", "worker", "steps", "events", "spent_usd", "max_usd"}
    assert [s["state"] for s in r["steps"]] == ["todo"] * len(CARD["steps"]) and r["events"][0]["text"] == "hello"
    assert client.get(f"/api/v1/runs/{mid}?after={r['events'][0]['id']}").json()["events"] == []
    assert client.get("/api/v1/runs/m_nope").status_code == 404


def test_stream_fingerprint_has_runs_and_queue_moves_on_a_new_line(conn, lenv, home):
    from cc import ledger
    a = api.fingerprint("demo")
    assert "runs" in a
    ledger.emit(conn, "m1", "stage", "x")
    b = api.fingerprint("demo")
    assert a["runs"] != b["runs"] and a["queue"] != b["queue"]


def test_fingerprint_moves_when_a_template_is_saved_or_the_env_file_changes(conn, home):
    from cc import tplset
    base = api.fingerprint("demo")
    tplset.save(conn, "reels.daily", {"retries": 2})
    assert [k for k in base if base[k] != api.fingerprint("demo")[k]] == ["templates"]
    env = config.env_file_path()
    env.write_text(env.read_text() + "\n# touched\n")
    import os
    os.utime(env, (1, 1))
    moved = api.fingerprint("demo")
    assert {"queue", "connections"} <= {k for k in base if base[k] != moved[k]}
