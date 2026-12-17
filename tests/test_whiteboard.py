"""The Whiteboard: every posting step has one agent, each agent says what it is doing, and every side panel reads cleanly."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from test_api import CARD, add_post, home  # noqa: F401  (home is a fixture)
from test_lanes import bare, lenv  # noqa: F401  (a fixture: the fake drive with two books)
from test_reels import env  # noqa: F401  (lenv builds on it)

from cc import config, db, jobs, missions, whiteboard
from cc.web import create_app


def job(conn, kind, status, mission_id=None, **cols):
    jid = jobs.enqueue(conn, kind, {}, app="demo", mission_id=mission_id)
    sets = {"status": status, **cols}
    conn.execute(f"UPDATE job SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), jid))
    return jid


def agent(view, aid):
    return next(a for a in view["agents"] if a["id"] == aid)


def test_every_step_has_one_agent_in_one_stage_and_one_role():
    ids = [a[0] for a in whiteboard.AGENTS]
    assert len(ids) == len(set(ids))
    types = [t for a in whiteboard.AGENTS for t in a[4]]
    assert len(types) == len(set(types)), "a step type belongs to two agents"
    assert {a[2] for a in whiteboard.AGENTS} == {s for s, _ in whiteboard.STAGES}
    assert {a[3] for a in whiteboard.AGENTS} == {r for r, _ in whiteboard.ROLES}
    assert whiteboard.agent_of("unit.draw_picture") == "draw" and whiteboard.agent_of("reels.book") == "book"
    assert whiteboard.agent_of("billing.assess") is None and whiteboard.agent_of("") is None


def test_an_empty_workspace_reads_every_panel(conn, lenv, home):
    v = whiteboard.view(conn, "demo")
    assert len(v["agents"]) == len(whiteboard.AGENTS) and {a["state"] for a in v["agents"]} == {"idle"}
    assert [s["n"] for s in v["stages"]] == [1, 2, 3, 4, 5, 6]
    assert sum(len(s["agents"]) for s in v["stages"]) == len(whiteboard.AGENTS)
    assert {k: p for k, p in v["panels"].items() if p is None} == {}, "a panel failed to read"
    assert v["today"]["posts_out"] == 0 and len(v["panels"]["calendar"]["days"]) == 35 and len(v["panels"]["tokens"]) == 24


def test_each_agent_says_what_it_is_doing(conn, lenv, home):
    now = db.utcnow()
    mid = missions.create(conn, app="demo", lane="reels", title="A question reel", card=CARD, status="running")
    run = job(conn, "unit.draw_picture", "running", mid, locked_at=db.iso(now - timedelta(seconds=90)), heartbeat_at=db.iso(now - timedelta(seconds=3)))
    conn.execute("INSERT INTO run_event(mission_id,job_id,at,kind,step,text) VALUES(?,?,?,?,?,?)", (mid, run, db.iso(now), "tool", "unit.draw_picture", "drawing scene 3 of 5"))
    conn.execute("INSERT INTO spend(at,provider,app,mission_id,job_id,label,usd) VALUES(?,?,?,?,?,?,?)", (db.iso(now), "openai", "demo", mid, run, "image", 0.04))
    job(conn, "unit.stitch", "running", mid, locked_at=db.iso(now - timedelta(minutes=10)), heartbeat_at=db.iso(now - timedelta(seconds=jobs.STALL_AFTER + 5)))
    job(conn, "unit.check_reel", "paused", mid, error="the claim in scene 2 has no source")
    job(conn, "unit.speak", "queued", mid)
    job(conn, "reels.book", "queued", mid, run_after=db.iso(now + timedelta(hours=3)))
    job(conn, "unit.write_script", "done", mid, updated_at=db.iso(now - timedelta(hours=1)))
    job(conn, "unit.split_scenes", "done", mid, updated_at=db.iso(now - timedelta(days=3)))
    job(conn, "billing.assess", "running", mid)  # not a posting step: no agent
    v = whiteboard.view(conn, "demo", now)
    draw = agent(v, "draw")
    assert draw["state"] == "working" and draw["working"][0]["title"] == "A question reel"
    assert draw["working"][0]["line"]["text"] == "drawing scene 3 of 5" and draw["working"][0]["heartbeat_s"] == 3
    assert draw["spent_24h_usd"] == 0.04 and draw["cards"][0]["mission_id"] == mid
    assert agent(v, "stitch")["state"] == "stuck"
    check = agent(v, "check_reel")
    assert check["state"] == "needs_you" and check["held"]["why"] == "the claim in scene 2 has no source"
    assert agent(v, "speak")["state"] == "queued" and agent(v, "speak")["queued"] == 1
    assert agent(v, "book")["state"] == "idle" and agent(v, "book")["later"] == 1
    assert agent(v, "write_script")["state"] == "done" and agent(v, "write_script")["last"]["title"] == "A question reel"
    assert agent(v, "split_scenes")["state"] == "idle", "a step older than the window is not today's work"
    assert (v["panels"]["lanes"]["short"], v["panels"]["lanes"]["long"]) == (2, 0) and v["panels"]["render_farm"]["pictures"]["running"] == 1
    assert v["panels"]["signal_log"][0]["agent"] == "draw" and v["today"]["scripts_written"] == 1


def test_the_side_panels_count_what_the_engine_keeps(conn, lenv, home):
    add_post(conn, "p1", when=db.iso(db.utcnow() - timedelta(days=1)), views=250)
    v = whiteboard.view(conn, "demo")
    assert v["panels"]["reels"] == {"reels": 1, "posted": 1, "posts": 1, "measured": 1}
    assert sum(d["posts"] for d in v["panels"]["calendar"]["days"]) == 1 and sum(d["views"] or 0 for d in v["panels"]["views"]) == 250
    assert v["today"]["posts_out"] == 1 and len(v["panels"]["views"]) == 14 and len(v["panels"]["tokens"]) == 24


def test_installs_count_each_person_once(conn, lenv, home):
    """A source stores its total and the same installs split by platform or campaign: only the total counts, and Apple's downloads win
    over PostHog first opens for a day Apple has reported. Days past Apple's last report fall back to first opens."""
    today = db.utcnow().date()
    d = lambda n: (today - timedelta(days=n)).isoformat()  # noqa: E731
    for day in (d(3), d(2), d(0)):
        db.upsert_metric(conn, "demo", day, "posthog", "installs", 1)
        db.upsert_metric(conn, "demo", day, "posthog", "installs", 1, dim="platform:android")
        db.upsert_metric(conn, "demo", day, "posthog", "installs", 1, dim="source:demo.app")
    db.upsert_metric(conn, "demo", d(3), "asc", "downloads", 4)
    db.upsert_metric(conn, "demo", d(1), "asc", "downloads", 2)
    db.upsert_metric(conn, "demo", d(1), "appleads", "installs", 0, dim="adgroup:1")
    by = {x["day"]: x for x in whiteboard.view(conn, "demo")["panels"]["installs"]}
    assert len(by) == 14
    assert by[d(3)] == {"day": d(3), "installs": 4, "downloads": 4, "first_opens": 1, "source": "asc"}
    assert by[d(2)]["installs"] == 0 and by[d(2)]["source"] == "asc"  # Apple reported later days and left this one out: no downloads
    assert by[d(0)] == {"day": d(0), "installs": 1, "downloads": None, "first_opens": 1, "source": "posthog"}
    part = client_part(conn, "installs", d(3))
    assert part["stats"][0] == {"label": "App Store downloads", "value": 4}


def client_part(conn, kind, key):
    return whiteboard.PARTS[kind](conn, "demo", key, db.utcnow())


def test_one_reel_posted_to_four_channels_is_one_reel_out(conn, lenv, home):
    when = db.iso(db.utcnow() - timedelta(days=1))
    add_post(conn, "p_ig", when=when, views=10)
    for ch in ("tiktok", "youtube", "facebook"):
        conn.execute("INSERT INTO post(id,app,asset_id,channel,scheduled_at,posted_at,status) VALUES(?,?,?,?,?,?,?)", (f"p_{ch}", "demo", "a_p_ig", ch, when, when, "posted"))
        if ch != "facebook":
            db.upsert_metric(conn, "demo", when[:10], "meta", "views", 10, f"post:p_{ch}")
    r = whiteboard.view(conn, "demo")["panels"]["reels"]
    assert r["posted"] == 1 and r["posts"] == 4 and r["measured"] == 3


def test_a_card_reads_its_steps_and_lines_in_its_own_workspace_only(conn, lenv, home):
    mid = missions.create(conn, app="demo", lane="reels", title="Reel", card=CARD, status="running")
    run = job(conn, "unit.speak", "running", mid)
    conn.execute("INSERT INTO run_event(mission_id,job_id,at,kind,step,text) VALUES(?,?,?,?,?,?)", (mid, run, db.iso(), "tool", "unit.speak", "speaking"))
    page = whiteboard.card_view(conn, "demo", mid)
    assert page["steps"] == [{"step": "unit.speak", "agent": "speak", "status": "running", "at": page["steps"][0]["at"]}]
    assert page["lines"][0]["text"] == "speaking" and page["lines"][0]["agent"] == "speak"
    assert whiteboard.card_view(conn, "other", mid) is None


@pytest.fixture
def client(conn, lenv, home):
    return TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")


def test_the_routes_answer_and_change_nothing(client, conn):
    mid = missions.create(conn, app="demo", lane="reels", title="Reel", card=CARD, status="running")
    before = list(conn.iterdump())
    r = client.get("/api/v1/whiteboard?app=demo")
    assert r.status_code == 200 and len(r.json()["agents"]) == len(whiteboard.AGENTS)
    assert client.get(f"/api/v1/whiteboard/card/{mid}").status_code == 200
    assert client.get("/api/v1/whiteboard/card/nope").status_code == 404
    assert client.post("/api/v1/whiteboard").status_code == 405
    assert list(conn.iterdump()) == before


def test_a_paused_step_says_what_would_let_it_go_on():
    from cc import states
    assert whiteboard.pause_kind(states.hold_error(states.make("ask", "reels.book")), None) == "approval"
    assert whiteboard.pause_kind(None, states.make("preview")) == "approval"
    assert whiteboard.pause_kind(None, states.make("stop")) == "stop"
    assert whiteboard.pause_kind(None, states.MONTH_CAP + "$20 is used up") == "cap"
    assert whiteboard.pause_kind(None, "instagram: daily limit of 3 posts reached") == "cap"
    assert whiteboard.pause_kind(None, "the spend with apify would pass the card's maximum") == "cap"
    assert whiteboard.pause_kind("the claim in scene 2 has no source", None) == "check"


def test_held_and_failed_are_their_own_states(conn, lenv, home):
    from cc import states
    now = db.utcnow()
    mid = missions.create(conn, app="demo", lane="reels", title="Reel", card=CARD, status="running")
    job(conn, "unit.speak", "paused", mid, error=states.MONTH_CAP + "$20 is used up")
    job(conn, "unit.stitch", "failed", mid, updated_at=db.iso(now - timedelta(hours=1)))
    job(conn, "unit.draw_picture", "failed", mid, updated_at=db.iso(now - timedelta(hours=2)))
    job(conn, "unit.draw_picture", "done", mid, updated_at=db.iso(now - timedelta(hours=1)))
    v = whiteboard.view(conn, "demo", now)
    speak = agent(v, "speak")
    assert speak["state"] == "held" and speak["held"]["kind"] == "cap" and speak["paused"] == 0
    assert agent(v, "stitch")["state"] == "failed"
    assert agent(v, "draw")["state"] == "done", "a later success outranks an earlier failure"
    states_order = ["stuck", "needs_you", "held", "working", "queued", "failed", "done", "idle"]
    assert all(a["state"] in states_order for a in v["agents"])


def test_a_post_is_confirming_until_the_read_and_unconfirmed_after_a_day():
    now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    assert whiteboard.post_state("posted", now - timedelta(days=3), now) == "posted"
    assert whiteboard.post_state("deleted", now, now) == "removed"
    assert whiteboard.post_state("scheduled", now + timedelta(hours=1), now) == "scheduled"
    assert whiteboard.post_state("scheduled", now - timedelta(hours=25), now) == "confirming"
    assert whiteboard.post_state("scheduled", now - timedelta(hours=whiteboard.UNCONFIRMED_H), now) == "unconfirmed"


def test_the_calendar_and_the_day_use_the_settings_clock(conn, lenv, home, monkeypatch):
    monkeypatch.setattr(whiteboard, "_zone", lambda: ZoneInfo("America/Los_Angeles"))
    now = datetime(2026, 12, 10, 20, tzinfo=timezone.utc)  # 12:00 in Los Angeles
    late = datetime(2026, 12, 9, 6, 30, tzinfo=timezone.utc)  # 22:30 on the 8th in Los Angeles, the 9th in UTC
    add_post(conn, "p1", when=db.iso(late), views=400)
    add_post(conn, "p2", when=db.iso(now - timedelta(hours=1)), results=False)
    add_post(conn, "p3", when=db.iso(now + timedelta(days=2)), status="scheduled", results=False)
    add_post(conn, "p4", when=db.iso(now - timedelta(days=2)), status="scheduled", results=False)
    v = whiteboard.view(conn, "demo", now)
    cal = {c["day"]: c for c in v["panels"]["calendar"]["days"]}
    assert v["panels"]["calendar"]["today"] == "2026-12-10" and v["panels"]["calendar"]["timezone"] == "America/Los_Angeles"
    assert cal["2026-12-08"]["posted"] == 1 and cal["2026-12-08"]["measured"] == 1 and cal["2026-12-09"]["posts"] == 0
    assert cal["2026-12-12"]["scheduled"] == 1 and cal["2026-12-08"]["unconfirmed"] == 1
    views = {d["day"]: d for d in v["panels"]["views"]}
    assert views["2026-12-08"]["views"] == 400 and views["2026-12-10"] == {"day": "2026-12-10", "posts": 1, "measured": 0, "views": None}
    day = whiteboard.day_view(conn, "demo", "2026-12-08", now)
    assert sorted(p["state"] for p in day["posts"]) == ["posted", "unconfirmed"] and day["total"] == 2
    assert whiteboard.day_view(conn, "demo", "2026-12-09", now)["total"] == 0


def test_the_day_route_answers_and_refuses_a_bad_day(client):
    assert client.get("/api/v1/whiteboard/day/2026-12-08").status_code == 200
    assert client.get("/api/v1/whiteboard/day/yesterday").status_code == 422
    assert client.get("/api/v1/whiteboard/day/2026-13-40").status_code == 422


def test_a_booked_post_and_its_receipt_are_one_post(conn, lenv, home, monkeypatch):
    monkeypatch.setattr(whiteboard, "_zone", lambda: ZoneInfo("America/Los_Angeles"))
    now = datetime(2026, 12, 10, 20, tzinfo=timezone.utc)
    when = db.iso(now - timedelta(days=2))
    add_post(conn, "r1", when=when, status="scheduled", results=False)  # the receipt's row
    conn.execute("INSERT INTO post(id, app, asset_id, channel, scheduled_at, status) SELECT 'cc:'||id, app, asset_id, channel, scheduled_at, status FROM post WHERE id LIKE 'r1%'")
    v = whiteboard.view(conn, "demo", now)
    cell = next(c for c in v["panels"]["calendar"]["days"] if c["day"] == "2026-12-08")
    assert cell["posts"] == 1 and cell["unconfirmed"] == 1, "the booking row and the receipt row are the same post"
    day = whiteboard.day_view(conn, "demo", "2026-12-08", now)
    assert day["total"] == 1 and not day["posts"][0]["post_id"].startswith("cc:"), "the receipt's row is the one shown"


def test_one_paused_card_needs_you_at_its_first_paused_step_only(conn, lenv, home):
    mid = missions.create(conn, app="demo", lane="reels", title="Reel", card=CARD, status="running")
    job(conn, "reels.check", "paused", mid, error="no reel passed its checks", seq=2)
    job(conn, "reels.book", "paused", mid, error="waiting for preview", seq=3)
    v = whiteboard.view(conn, "demo")
    check, book = agent(v, "check_reel"), agent(v, "book")
    assert check["state"] == "needs_you" and check["held"]["why"] == "no reel passed its checks"
    assert book["state"] != "needs_you" and book["paused"] == 0 and book["later"] == 1, "the later step waits behind the first"
    assert book["cards"][0]["state"] == "behind"


def test_the_board_counts_only_its_own_cards_as_needing_you(conn, lenv, home, monkeypatch):
    from cc import inbox
    mid = missions.create(conn, app="demo", lane="reels", title="Reel", card={**CARD, "steps": [{"type": "reels.write"}, {"type": "reels.book"}]}, status="running")
    other = missions.create(conn, app="demo", lane="decision", title="A decision", card={**CARD, "steps": []}, status="running")
    turn = [{"id": i, "title": t, "need": "answer", "verb": "Answer", "why": None, "days_waiting": 0, "step": None, "app": "demo", "created_at": db.iso(), "max_usd": 0}
            for i, t in ((mid, "Reel"), (other, "A decision"))]
    monkeypatch.setattr(inbox, "your_turn", lambda conn, app=None, now=None: turn)
    n = whiteboard.view(conn, "demo")["needs_you"]
    assert n["count"] == 1 and n["items"][0]["id"] == mid and n["other_lanes"] == 1


# ---- full control: every part has a panel, posts can be confirmed, keys saved and tested ------------------------------------

def test_every_part_of_the_board_answers_its_panel(client, conn):
    from test_api import mkt_headers  # noqa: F401
    add_post(conn, "c1", when=db.iso(db.utcnow() - timedelta(days=2)))
    hour = db.iso()[:13]
    for kind, key in (("engine", None), ("market", None), ("spend", None), ("spend", hour), ("parts", None), ("channel", "instagram"), ("memory", None),
                      ("reels", None), ("lane", "short"), ("lane", "long"), ("installs", db.iso()[:10]), ("decoded", db.iso()[:10]), ("provider", "anthropic")):
        r = client.get(f"/api/v1/whiteboard/part/{kind}?app=demo" + (f"&key={key}" if key else ""))
        assert r.status_code == 200, (kind, key, r.text)
        page = r.json()
        assert page["kind"] == kind and page["title"] and isinstance(page["stats"], list) and isinstance(page["sections"], list)
        assert all("empty" in sec and isinstance(sec["rows"], list) for sec in page["sections"]), kind
    assert client.get("/api/v1/whiteboard/part/nope?app=demo").status_code == 404
    assert client.get("/api/v1/whiteboard/part/channel?app=demo&key=myspace").status_code == 404
    assert client.get("/api/v1/whiteboard/part/spend?app=demo&key=yesterday").status_code == 422
    assert client.get("/api/v1/whiteboard/part/installs?app=demo&key=2026-13-40").status_code == 422
    assert client.get("/api/v1/whiteboard/source/revenuecat?app=demo").status_code == 200
    assert client.get("/api/v1/whiteboard/source/nope?app=demo").status_code == 404


def test_a_channel_panel_counts_a_booked_post_once(conn, lenv, home):
    add_post(conn, "b1", when=db.iso(db.utcnow() - timedelta(days=2)), status="scheduled", results=False)
    conn.execute("INSERT INTO post(id, app, asset_id, channel, scheduled_at, status) SELECT 'cc:'||id, app, asset_id, channel, scheduled_at, status FROM post WHERE id='b1'")
    page = whiteboard.part_view(conn, "demo", "channel", "instagram")
    rows = [r for sec in page["sections"] for r in sec["rows"]]
    assert len(rows) == 1 and rows[0]["state"] == "unconfirmed"


def test_a_failed_post_is_its_own_state():
    now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    assert whiteboard.post_state("failed", now - timedelta(hours=1), now) == "failed"


def test_confirm_now_queues_one_free_read_at_a_time(client, conn):
    from test_api import mkt_headers
    url = "/api/whiteboard/posts/confirm"
    assert client.post(url, json={"app": "demo"}).status_code == 403, "no token, nothing queued"
    r = client.post(url, json={"app": "demo"}, headers=mkt_headers(client))
    assert r.status_code == 200 and r.json()["state"] == "running" and r.json()["job"]
    again = client.post(url, json={"app": "demo"}, headers=mkt_headers(client)).json()
    assert again["state"] == "running" and "job" not in again, "a second press while one is queued adds nothing"
    n = conn.execute("SELECT COUNT(*) FROM job WHERE type='button.posts_confirm' AND app='demo'").fetchone()[0]
    assert n == 1


def test_a_key_saved_on_the_board_is_read_and_never_sent_back(client, conn, tmp_path, monkeypatch):
    from test_api import mkt_headers
    from cc import boardkeys
    secret = "sk-test-0123456789abcdef"
    r = client.post("/api/keys/APOLLO_API_KEY", json={"value": secret}, headers=mkt_headers(client))
    assert r.status_code == 200 and r.json()["ok"] and r.json()["origin"] == "board" and r.json()["saved_at"]
    assert secret not in r.text
    assert config.secret_or_none("APOLLO_API_KEY") == secret, "the engine reads the board's key file"
    p = config.board_keys_path()
    assert p.is_file() and (p.stat().st_mode & 0o777) == 0o600
    src = client.get("/api/v1/whiteboard/source/apollo?app=demo")
    assert secret not in src.text and src.json()["key"]["origin"] == "board"
    t = client.post("/api/keys/APOLLO_API_KEY/test", headers=mkt_headers(client)).json()
    assert t["state"] == "no_test" and secret not in json_dumps(t)
    gone = client.post("/api/keys/APOLLO_API_KEY/remove", headers=mkt_headers(client)).json()
    assert gone["origin"] == "none" and config.secret_or_none("APOLLO_API_KEY") is None
    assert boardkeys.origin("APOLLO_API_KEY")["can_save"]


def test_a_key_is_refused_when_env_sets_it_it_is_a_file_or_not_a_key(client, conn):
    from test_api import mkt_headers
    h = mkt_headers(client)
    env = client.post("/api/keys/ANTHROPIC_API_KEY", json={"value": "sk-another-0123456789"}, headers=h).json()
    assert not env["ok"] and ".env" in env["reason"], "a name .env sets is changed there"
    assert not client.post("/api/keys/ASC_KEY_PATH", json={"value": "/tmp/some/file.p8"}, headers=h).json()["ok"]
    assert not client.post("/api/keys/NOT_OURS_KEY", json={"value": "sk-0123456789abcdef"}, headers=h).json()["ok"]
    assert not client.post("/api/keys/APOLLO_API_KEY", json={"value": "has a space 0123"}, headers=h).json()["ok"]
    assert client.post("/api/keys/APOLLO_API_KEY", json={"value": "short"}, headers=h).status_code == 422
    assert client.post("/api/keys/APOLLO_API_KEY", json={"value": "sk-0123456789abcdef"}).status_code == 403
    assert not config.board_keys_path().exists()


def test_a_key_test_says_works_refused_or_unreachable_without_the_key(conn, monkeypatch):
    import httpx
    from cc import boardkeys
    secret = "sk-live-abcdef0123456789"
    monkeypatch.setattr(config, "secret_or_none", lambda name: secret if name == "OPENAI_API_KEY" else None)

    def client_for(status, body=None, boom=False):
        def handler(request):
            if boom:
                raise httpx.ConnectError("down")
            return httpx.Response(status, json=body or {})
        return httpx.Client(transport=httpx.MockTransport(handler))
    ok = boardkeys.test("OPENAI_API_KEY", client_for(200, {"data": [{}, {}, {}]}))
    assert ok["state"] == "ok" and "3 models" in ok["note"]
    assert boardkeys.test("OPENAI_API_KEY", client_for(401))["state"] == "refused"
    assert boardkeys.test("OPENAI_API_KEY", client_for(500))["state"] == "unreachable"
    assert boardkeys.test("OPENAI_API_KEY", client_for(0, boom=True))["state"] == "unreachable"
    assert boardkeys.test("APOLLO_API_KEY")["state"] == "missing"


def json_dumps(o):
    import json
    return json.dumps(o)


def test_a_provider_panel_names_where_its_key_comes_from(conn, lenv, home):
    page = whiteboard.part_view(conn, "demo", "provider", "anthropic")
    assert page["key"] == "anthropic" and page["key_info"]["name"] == "ANTHROPIC_API_KEY" and page["key_info"]["origin"] == "env"
    tool = whiteboard.part_view(conn, "demo", "provider", "postiz")
    assert tool["cap_usd"] is None and tool["key_info"]["name"] == "POSTIZ_API_KEY"
    assert whiteboard.part_view(conn, "demo", "provider", "nope") is None


# ---- a whiteboard per lane: Search, App Store and CPP ------------------------------------------------------------------------

@pytest.fixture
def lanes_on(monkeypatch):
    """Every lane set up for demo, whatever the test app's yaml says."""
    from cc import cpp_studio, search, stores
    monkeypatch.setattr(search, "configured", lambda app: True)
    monkeypatch.setattr(stores, "configured", lambda app: True)
    monkeypatch.setattr(cpp_studio, "studio_app", lambda: "demo")


def test_every_registered_step_sits_on_one_board_or_on_the_off_board_list():
    import subprocess
    import sys
    # Every module imported in a fresh process, so every handler is registered (some register only on import, and the test run resets the registry).
    code = "import importlib, pkgutil, cc\nfrom cc import jobs\nfor m in pkgutil.iter_modules(cc.__path__): importlib.import_module('cc.' + m.name)\nprint('\\n'.join(jobs.types()))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=config.ROOT, timeout=120)
    assert out.returncode == 0, out.stderr[-500:]
    types = set(out.stdout.split())
    on_boards = [t for b in whiteboard.BOARDS.values() for a in b["agents"] for t in a[4]]
    assert len(on_boards) == len(set(on_boards)), "a step type is on two boards"
    assert not set(on_boards) & set(whiteboard.OFF_BOARD), "a step type is on a board and on the off-board list"
    assert sorted(t for t in types if t not in whiteboard.BOARD_OF and t not in whiteboard.OFF_BOARD) == [], "a new step type joins a board or OFF_BOARD"
    assert sorted(t for t in [*on_boards, *whiteboard.OFF_BOARD] if t not in types) == [], "a board names a step that has no handler"
    ids = [a[0] for b in whiteboard.BOARDS.values() for a in b["agents"]]
    assert len(ids) == len(set(ids))
    for b in whiteboard.BOARDS.values():
        assert len(b["stages"]) == 6 and {a[2] for a in b["agents"]} == {s for s, _ in b["stages"]} and {a[3] for a in b["agents"]} <= {r for r, _ in b["roles"]}


def test_a_workspace_shows_only_the_boards_it_has_set_up(conn, lenv, home, monkeypatch):
    from cc import cpp_studio, search, stores
    monkeypatch.setattr(search, "configured", lambda app: False)
    monkeypatch.setattr(stores, "configured", lambda app: False)
    monkeypatch.setattr(cpp_studio, "studio_app", lambda: "someone_else")
    assert whiteboard.available("demo") == ["posting"]
    assert whiteboard.view(conn, "demo", board="search") is None and whiteboard.view(conn, "demo", board="nope") is None
    monkeypatch.setattr(search, "configured", lambda app: True)
    assert whiteboard.available("demo") == ["posting", "search"]
    assert [b["id"] for b in whiteboard.view(conn, "demo")["boards"]] == ["posting", "search"]


def test_each_lane_board_reads_cleanly_in_an_empty_workspace(conn, lenv, home, lanes_on):
    for board in ("search", "store", "cpp"):
        v = whiteboard.view(conn, "demo", board=board)
        assert v["board"]["id"] == board and len(v["agents"]) == len(whiteboard.BOARDS[board]["agents"])
        assert [s["n"] for s in v["stages"]] == [1, 2, 3, 4, 5, 6]
        assert {k for k in ("needs_you", "inputs", "context", "outlet", "status", "pauses", "rails", "boards") if v.get(k) is None} == set(), f"{board}: a part failed to read"
        assert {k for k, p in v["panels"].items() if p is None} == set()
        assert {a["state"] for a in v["agents"]} <= {"idle", "done"}, f"{board}: an empty workspace has nothing working"
        assert all(p["kind"] in ("rows", "log", "stats") for side in v["rails"].values() for p in side)
        tabs = {b["id"]: b for b in v["boards"]}
        assert set(tabs) == {"posting", "search", "store", "cpp"} and tabs[board]["working"] == 0 and tabs[board]["needs_you"] == 0


def test_a_step_counts_on_its_own_board_only(conn, lenv, home, lanes_on, monkeypatch):
    from cc import inbox
    now = db.utcnow()
    web = missions.create(conn, app="demo", lane="seo", title="A comparison page", card={**CARD, "steps": [{"type": "web.write"}, {"type": "web.handoff"}]}, status="running")
    job(conn, "web.write", "running", web, locked_at=db.iso(now - timedelta(seconds=30)), heartbeat_at=db.iso(now))
    job(conn, "web.handoff", "paused", web, seq=1, error="the brief waits for your yes")
    reel = missions.create(conn, app="demo", lane="reels", title="A reel", card={**CARD, "steps": [{"type": "reels.write"}]}, status="running")
    turn = [{"id": i, "title": t, "need": "answer", "verb": "Approve", "why": None, "days_waiting": 0, "step": None, "app": "demo", "created_at": db.iso(), "max_usd": 0}
            for i, t in ((web, "A comparison page"), (reel, "A reel"))]
    monkeypatch.setattr(inbox, "your_turn", lambda conn, app=None, now=None: turn)
    s = whiteboard.view(conn, "demo", now, board="search")
    assert agent(s, "search_write")["state"] == "working" and agent(s, "search_write")["working"][0]["title"] == "A comparison page"
    assert agent(s, "search_handoff")["state"] == "needs_you"
    assert s["needs_you"]["count"] == 1 and s["needs_you"]["items"][0]["id"] == web and s["needs_you"]["other_lanes"] == 1
    assert s["running_cards"] == 1 and [r["mission_id"] for r in s["rails"]["right"][-1]["rows"]] == [web]
    assert all(l["step"] in whiteboard.board_types("search") for l in s["panels"]["edit_log"])
    p = whiteboard.view(conn, "demo", now)
    assert all(a["state"] == "idle" for a in p["agents"]) and p["needs_you"]["items"][0]["id"] == reel and p["running_cards"] == 0
    tabs = {b["id"]: b for b in p["boards"]}
    assert (tabs["search"]["working"], tabs["search"]["needs_you"], tabs["posting"]["needs_you"], tabs["store"]["needs_you"]) == (1, 1, 1, 0)


def test_the_search_loop_lights_the_phase_it_is_in(conn, lenv, home, lanes_on):
    from cc import runstate, search
    runstate.patch(conn, search.RUN_KEY, "demo", state="running", step="panel", started_at=db.iso())
    v = whiteboard.view(conn, "demo", board="search")
    assert agent(v, "search_ask")["state"] == "working" and agent(v, "search_ask")["phase"] is True
    assert agent(v, "search_pages")["state"] == "idle" and agent(v, "search_loop")["state"] == "working"
    assert v["engine_line"] == "> running step panel" and {b["id"]: b for b in v["boards"]}["search"]["working"] == 2  # the loop and its phase


def test_a_quiet_board_says_so_and_a_busy_one_never_does(conn, lenv, home, lanes_on):
    now = db.utcnow()
    tabs = {b["id"]: b for b in whiteboard.view(conn, "demo", now)["boards"]}
    assert tabs["store"]["quiet"] is True and tabs["store"]["last_at"] is None
    job(conn, "aso.write", "queued", None)
    tabs = {b["id"]: b for b in whiteboard.view(conn, "demo", now)["boards"]}
    assert tabs["store"]["quiet"] is False


def test_the_board_route_answers_a_lane_and_refuses_an_unknown_one(client, conn, lanes_on):
    before = list(conn.iterdump())
    r = client.get("/api/v1/whiteboard?app=demo&board=search")
    assert r.status_code == 200 and r.json()["board"]["id"] == "search"
    assert client.get("/api/v1/whiteboard?app=demo&board=cpp").json()["board"]["title"] == "CPP"
    assert client.get("/api/v1/whiteboard?app=demo&board=nope").status_code == 404
    assert client.get("/api/v1/whiteboard?app=demo").json()["board"]["id"] == "posting"
    assert list(conn.iterdump()) == before
