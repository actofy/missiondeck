from workflow_fixtures import delivered
import json
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from cc import api, brain, config, db, llm, missions
from cc.web import create_app

CARD = {"result": "3 reels", "lane": "reels", "why": "Reels bring installs", "cites": ["posthog.installs"], "steps": [{"type": "render"}],
        "buys": [{"provider": "apify", "what": "trend data", "why": "free sources are thin", "unit_price": "$0.003 a result", "max_usd": 0.6}],
        "publishes": [{"channel": "instagram", "count": 3}], "days": 2, "checks": ["claims are true"], "lock_keys": ["lane:reels"]}
POST_CARD = {**CARD, "steps": [{"type": "render"}, {"type": "post", "publishes": True}]}
DECISION = {"result": "Smaller sample", "lane": "decision", "why": "The gate is a year away", "steps": [], "question": "Lower the trial sample to 20?"}
READS = ("/api/v1/status", "/api/v1/queue", "/api/v1/today", "/api/v1/flow")


def port():
    return config.cfg()["port"]


@pytest.fixture
def web(conn, tmp_path, monkeypatch):
    monkeypatch.setitem(config.cfg(), "drive_root", str(tmp_path / "drive"))
    (tmp_path / "drive" / "store").mkdir(parents=True)
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{port()}")
    return client, (config.db_path().parent / "web.token").read_text().strip()


def auth(token, **extra):
    return {"X-CC-Token": token, "Origin": f"http://127.0.0.1:{port()}", **extra}


def seed(conn, tmp_path):
    waiting = missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    missions.create(conn, app="demo", lane="decision", title="Gate", card=DECISION)
    later = missions.create(conn, app="demo", lane="reels", title="Later one", card={**CARD, "days": 3})
    missions.decide(conn, later, "later", "")
    preview = missions.create(conn, app="demo", lane="reels", title="Preview", card=POST_CARD, status="paused")
    conn.execute("UPDATE mission SET pause_reason='preview' WHERE id=?", (preview,))
    (tmp_path / "drive" / "store" / "reel.mp4").write_bytes(b"0123456789" * 100)
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,title,path,tags,status,created_at) VALUES('a_prev','demo','reel',?,'Draft reel','reel.mp4','{}','draft',?)", (preview, db.iso()))
    other = missions.create(conn, app="demo", lane="reels", title="Locked", card=CARD, status="paused")
    conn.execute("UPDATE mission SET pause_reason='locked by another mission: lane:reels' WHERE id=?", (other,))
    running = missions.create(conn, app="demo", lane="reels", title="Running", card=CARD, status="running")
    done = missions.create(conn, app="demo", lane="reels", title="Done", card=CARD, status="running")
    delivered(conn,done)
    missions.judge(conn, done, 4.0, 40)
    missions.set_lesson(conn, done, "Hooks with a question win")
    killed = missions.create(conn, app="demo", lane="reels", title="Killed", card=CARD, status="running")
    missions.kill(conn, killed, "too costly")
    db.add_spend(conn, "apify", 0.2, app="demo", mission_id=running, label="trends")
    db.add_spend(conn, "anthropic", 0.05, app="demo", label="ceo")
    missions.acquire_locks(conn, running, ["lane:reels"], db.iso(db.utcnow().replace(year=2099)))
    for i, day in enumerate((db.utcnow().date() - timedelta(days=n)).isoformat() for n in (3, 2, 1)):
        for source, metric, v in (("revenuecat", "payers", 10 + i), ("revenuecat", "mrr", 90 + i), ("posthog", "installs", 4 + i), ("asc", "store_impressions", 300 + i),
                                  ("appleads", "spend", 1.5), ("appleads", "installs", 2), ("posthog", "trial_starts", 1)):
            db.upsert_metric(conn, "demo", day, source, metric, v)
        db.upsert_metric(conn, "demo", day, "appleads", "spend", 1.0, "adgroup:111")
        db.upsert_metric(conn, "demo", day, "appleads", "installs", 1.0, "adgroup:111")
        db.upsert_metric(conn, "demo", day, "posthog", "installs", 2, "platform:ios")
    conn.execute("INSERT INTO asset(id,app,kind,theme,title,path,tags,status,created_at) VALUES('a_r1','demo','reel','stoic','Stoic reel','x.mp4',?,'live',?)", (json.dumps({"variant": "hook-scene"}), db.iso()))
    conn.execute("INSERT INTO post(id,app,asset_id,channel,url,status) VALUES('r1:instagram','demo','a_r1','instagram','https://example.com/r1','posted')")
    for m, v in (("views", 110), ("avg_watch_time_ms", 8000), ("shares", 3), ("saved", 2)):
        db.upsert_metric(conn, "demo", db.iso()[:10], "meta", m, v, "post:r1:instagram")
    db.set_fact(conn, "demo", "cpp:HABITS", "state", "WAITING_FOR_REVIEW", db.iso(), "t")
    db.set_fact(conn, "demo", "cpp:HABITS", "version", 3, db.iso(), "t")
    db.set_fact(conn, "demo", "cpp:HABITS", "keywords:en-US", ["habits", "focus"], db.iso(), "t")
    db.set_fact(conn, "demo", "cpp:HABITS", "keywords_unverified:en-GB", ["atomic"], db.iso(), "t")
    db.set_fact(conn, "demo", "cpp:HABITS", "ad_groups", [{"ad_group": "INTL Habits", "ad_group_id": 111, "ad": "x", "campaign": "c"}], db.iso(), "t")
    db.set_fact(conn, "demo", "play_listing:habits-focus", "rollout", "50%", db.iso(), "t")
    return waiting


def test_token_file_is_private(web):
    assert (config.db_path().parent / "web.token").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("path", READS)
def test_reads_work_with_an_empty_database(web, path):
    assert web[0].get(path).status_code == 200


def test_reads_work_with_seeded_data(web, conn, tmp_path):
    client, token = web
    seed(conn, tmp_path)
    for path in READS:
        assert client.get(path).status_code == 200, path
    queue = client.get("/api/v1/queue").json()
    text = json.dumps(queue)
    for want in ("Lower the trial sample to 20?", "locked by another mission", "Hooks with a question win"):
        assert want in text, want
    assert queue["your_turn"]["count"] == 3 and len(queue["running"]) == 1
    assert client.get("/api/v1/today?app=nope").status_code == 404



def test_every_post_needs_the_token(web, conn, tmp_path):
    client, token = web
    mid = seed(conn, tmp_path)
    for url, body in ((f"/api/missions/{mid}/decide", {"action": "no", "sig": "x"}), (f"/api/missions/{mid}/resume", {}), (f"/api/missions/{mid}/stop", {}),
                      (f"/api/missions/{mid}/tweak", {"days": 1}), ("/api/settings/stop", {"on": True}), ("/api/command", {"app": "demo", "text": "hi"})):
        assert client.post(url, json=body).status_code == 403, url
        assert client.post(url, json=body, headers={"X-CC-Token": "wrong"}).status_code == 403, url
        assert client.post(url, json=body, headers=auth(token, Origin="http://evil.example")).status_code == 403, url
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "waiting"
    assert db.get_setting(conn, "stop") is None


def test_foreign_host_is_refused(web):
    client, token = web
    assert client.get("/api/v1/status", headers={"Host": "evil.example"}).status_code == 403
    assert client.post("/api/settings/stop", json={"on": True}, headers=auth(token, Host="evil.example")).status_code == 403


def test_pin_route_pins_and_unpins_a_card_in_its_workspace(web, conn):
    client, token = web
    mid = missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    assert client.post(f"/api/missions/{mid}/pin", json={"app": "demo"}).status_code == 403
    r = client.post(f"/api/missions/{mid}/pin", json={"app": "demo", "on": True}, headers=auth(token))
    assert r.status_code == 200 and r.json()["pinned_at"]
    card = next(c for c in client.get("/api/v1/queue?app=demo").json()["waiting"] if c["id"] == mid)
    assert card["pinned_at"] == r.json()["pinned_at"]
    assert client.post(f"/api/missions/{mid}/pin", json={"app": "other"}, headers=auth(token)).status_code == 404
    assert client.post(f"/api/missions/{mid}/pin", json={"app": "demo", "on": "yes"}, headers=auth(token)).status_code == 422
    assert client.post(f"/api/missions/{mid}/pin", json={"app": "demo", "on": False}, headers=auth(token)).json()["pinned_at"] is None
    assert conn.execute("SELECT pinned_at FROM mission WHERE id=?", (mid,)).fetchone()[0] is None


def test_yes_starts_the_mission(web, conn):
    client, token = web
    mid = missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    r = client.post(f"/api/missions/{mid}/decide", json={"action": "yes", "sig": missions.card_sig(CARD)}, headers=auth(token))
    assert r.status_code == 200 and r.json()["status"] == "running"
    assert conn.execute("SELECT COUNT(*) FROM job WHERE mission_id=?", (mid,)).fetchone()[0] == 1
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "running"


def test_yes_on_a_publishing_card_pauses_for_preview_and_says_why(web, conn):
    client, token = web
    mid = missions.create(conn, app="demo", lane="reels", title="Reels", card=POST_CARD)
    r = client.post(f"/api/missions/{mid}/decide", json={"action": "yes", "sig": missions.card_sig(POST_CARD)}, headers=auth(token)).json()
    assert r["status"] == "paused" and r["reason"] == "preview"
    assert client.post(f"/api/missions/{mid}/resume", headers=auth(token)).status_code == 409  # the first run is still going
    conn.execute("UPDATE job SET status='done' WHERE mission_id=? AND status='queued'", (mid,))
    assert client.post(f"/api/missions/{mid}/resume", headers=auth(token)).json()["status"] == "running"


def test_decide_with_stale_sig_or_unknown_mission(web, conn):
    client, token = web
    mid = missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    assert client.post(f"/api/missions/{mid}/decide", json={"action": "yes", "sig": "old"}, headers=auth(token)).status_code == 409
    assert client.post("/api/missions/nope/decide", json={"action": "yes", "sig": "x"}, headers=auth(token)).status_code == 404


def test_tweak_makes_a_new_waiting_card_and_declines_the_old(web, conn):
    client, token = web
    mid = missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    r = client.post(f"/api/missions/{mid}/tweak", json={"days": 4, "per_day": 2, "channels": "instagram, tiktok", "buy_max": [0.3], "show_me_first": True}, headers=auth(token))
    assert r.status_code == 200
    new = conn.execute("SELECT * FROM mission WHERE id=?", (r.json()["new_id"],)).fetchone()
    card = json.loads(new["card"])
    assert new["status"] == "waiting" and new["parent_id"] == mid and new["approved_sig"] is None
    assert card["days"] == 4 and card["buys"][0]["max_usd"] == 0.3 and card["show_me_first"] is True
    assert card["publishes"] == [{"channel": "instagram", "count": 2}, {"channel": "tiktok", "count": 2}]
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "declined"
    assert client.post(f"/api/missions/{mid}/tweak", json={"days": 2}, headers=auth(token)).status_code == 409


def test_tweak_refuses_a_value_the_card_does_not_allow(web, conn):
    client, token = web
    mid = missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    assert client.post(f"/api/missions/{mid}/tweak", json={"days": 99}, headers=auth(token)).status_code == 422
    assert client.post(f"/api/missions/{mid}/tweak", json={"buy_max": [1, 2]}, headers=auth(token)).status_code in (409, 422)
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "waiting"


def test_stop_kills_a_running_mission_only(web, conn):
    client, token = web
    run = missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD, status="running")
    wait = missions.create(conn, app="demo", lane="reels", title="Reels", card=CARD)
    assert client.post(f"/api/missions/{run}/stop", json={"reason": "not working"}, headers=auth(token)).json()["status"] == "killed"
    assert json.loads(conn.execute("SELECT result FROM mission WHERE id=?", (run,)).fetchone()[0]) == {"killed": "not working"}
    assert client.post(f"/api/missions/{wait}/stop", headers=auth(token)).status_code == 409


def test_stop_switch_flips_the_setting_and_the_status_says_so(web, conn):
    client, token = web
    assert client.post("/api/settings/stop", json={"on": True}, headers=auth(token)).json()["stop"] is True
    assert db.get_setting(conn, "stop") == "1" and client.get("/api/v1/status").json()["stop"] is True
    client.post("/api/settings/stop", json={"on": False}, headers=auth(token))
    assert db.get_setting(conn, "stop") == "0"


def test_command_shows_cards_or_the_plain_reason(web, conn, monkeypatch):
    client, token = web
    mid = missions.create(conn, app="demo", lane="reels", title="From the bar", card=CARD)
    monkeypatch.setattr(brain, "command", lambda c, app, text: {"proposed": [mid], "rejected": []})
    r = client.post("/api/command", json={"app": "demo", "text": "more reels"}, headers=auth(token)).json()
    assert r["ok"] and r["cards"] == [{"id": mid, "title": "From the bar"}]
    for exc, words in ((llm.CapExceeded(), "budget"), (llm.Stopped(), "stop switch"), (llm.PromptUnavailable(), "prompt")):
        monkeypatch.setattr(brain, "command", lambda c, a, t, e=exc: (_ for _ in ()).throw(e))
        r = client.post("/api/command", json={"app": "demo", "text": "x"}, headers=auth(token)).json()
        assert not r["ok"] and words in r["reason"]
    monkeypatch.setattr(brain, "command", lambda c, a, t: {"proposed": [], "rejected": [1], "stopped": "the queue is full"})
    assert client.post("/api/command", json={"app": "demo", "text": "x"}, headers=auth(token)).json()["reason"] == "the queue is full"
    assert client.post("/api/command", json={"app": "nope", "text": "x"}, headers=auth(token)).status_code == 404


def test_media_serves_only_inside_the_allowed_folders(web, conn, tmp_path):
    client, token = web
    (tmp_path / "drive" / "store" / "ok.mp4").write_bytes(b"0123456789")
    (tmp_path / "secret.txt").write_text("nope")
    for aid, path in (("ok", "ok.mp4"), ("abs_in", str(tmp_path / "drive" / "store" / "ok.mp4")), ("hosts", "/etc/hosts"), ("up", "../../secret.txt"),
                      ("outside", str(tmp_path / "secret.txt")), ("url", "https://example.com/a.mp4"), ("missing", "gone.mp4")):
        conn.execute("INSERT INTO asset(id,app,kind,path) VALUES(?,?,?,?)", (aid, "demo", "reel", path))
    assert client.get("/media/ok").content == b"0123456789"
    assert client.get("/media/abs_in").status_code == 200
    assert client.get("/media/ok", headers={"Range": "bytes=2-4"}).status_code == 206
    for aid in ("hosts", "up", "outside", "url", "missing", "unknown"):
        assert client.get(f"/media/{aid}").status_code == 404, aid


def test_no_read_leaks_the_token_or_a_secret(web, conn, tmp_path):
    client, token = web
    seed(conn, tmp_path)
    secrets = [v for v in config._env_pairs().values() if len(v) >= 6]
    assert secrets
    for path in READS:
        text = client.get(path).text
        assert all(s not in text for s in secrets), path
        assert token not in text, path


def test_ago_in_plain_words(monkeypatch):
    from datetime import datetime, timezone
    from cc import api
    monkeypatch.setattr(db, "utcnow", lambda: datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc))
    assert [api.ago(x) for x in (None, "2026-12-03T11:59:40Z", "2026-12-03T11:48:00Z", "2026-12-03T11:00:00Z", "2026-12-03T09:00:00Z", "2026-12-02T03:00:00Z", "2026-12-02T23:00:00Z", "2026-12-01T20:00:00Z", "2026-11-20T08:00:00Z")] == [
        "never", "just now", "12 minutes ago", "1 hour ago", "3 hours ago", "yesterday", "13 hours ago", "Dec 1", "Nov 20"]


def test_health_rows_read_as_sentences(monkeypatch):
    from cc import api as web
    ok = {"key": "source:revenuecat", "ok": True, "newest": "2026-12-03", "last_ok": db.iso(db.utcnow() - timedelta(minutes=12)), "detail": "x"}
    assert web.health_line(ok) == "Revenue numbers: fresh, updated 12 minutes ago"
    old = {**ok, "key": "source:asc", "ok": False, "last_ok": None, "newest": "2026-11-28"}
    assert web.health_line(old) == "App Store numbers: out of date, never updated; newest data from Nov 28"
    assert web.health_line({"key": "drive", "ok": False, "detail": "drive not mounted"}) == "External drive: Problem"



def test_imported_experiments_are_history_not_work(web, conn):
    client, _ = web
    card = {"result": "Old test", "steps": [], "imported": True, "imported_status": "running"}
    conn.execute("INSERT INTO mission(id,app,lane,title,status,card,card_sig,lesson,created_at,updated_at) VALUES('m_exp_1','demo','aso','Old title test','done',?,'s','Up 4 ranks',?,?)",
                 (json.dumps(card), db.iso(), db.iso()))
    assert "Old title test" not in json.dumps(client.get("/api/v1/queue").json())



def test_a_mission_waiting_for_a_claude_session_shows_its_file(web, conn, tmp_path):
    client, _ = web
    note = config.ROOT / "data" / "handoffs" / "t_note.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("# Do the thing\nStep one\n")
    try:
        mid = missions.create(conn, app="demo", lane="reels", title="Paused", card=CARD, status="paused")
        conn.execute("UPDATE mission SET pause_reason=? WHERE id=?", (f"needs a Claude session: {note}", mid))
        paused = next(m for m in client.get("/api/v1/queue").json()["paused"] if m["id"] == mid)
        assert api.handoff(f"needs a Claude session: {note}")["lines"].splitlines()[1] == "Step one"
    finally:
        note.unlink()
    assert paused["need"] == "handoff" and paused["handoff_path"] == str(note)


def test_result_card_shows_numbers_cost_lesson_and_lift_without_raw_floats(web, conn):
    client, _ = web
    result = {"watch_ratio": 0.4312345, "views": 900, "learned": {"watch_ratio": 0.45, "reels": 4}, "control": {"watch_ratio": 0.36, "reels": 1}, "lift": 1.25, "next": "more question hooks"}
    mid = missions.create(conn, app="demo", lane="reels", title="Done", card=CARD, status="done")
    conn.execute("UPDATE mission SET verdict='scale', lesson='Questions win.', result=? WHERE id=?", (json.dumps(result), mid))
    done = next(m for m in client.get("/api/v1/queue").json()["results"] if m["id"] == mid)
    text = " ".join(done["numbers"])
    for want in ("43.1% of each reel was watched", "lift of 1.25 times", "36.0% for plain control"):
        assert want in text, want
    assert done["verdict"] == "scale" and done["lesson"] == "Questions win." and done["next_step"] == "more question hooks" and "0.4312345" not in text



def test_a_crash_is_a_plain_answer_that_leaks_nothing(conn, monkeypatch, tmp_path):
    from cc import api
    monkeypatch.setitem(config.cfg(), "drive_root", str(tmp_path / "drive"))
    (tmp_path / "drive" / "store").mkdir(parents=True)
    monkeypatch.setattr(api, "status", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("token secret leak")))
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{port()}", raise_server_exceptions=False)
    r = client.get("/api/v1/status")
    assert r.status_code == 500 and "Something went wrong" in r.text and "secret leak" not in r.text


def test_funnel_names_the_biggest_drop(web, conn):
    from cc import api
    for i in (1, 2):
        d = (db.utcnow().date() - timedelta(days=i)).isoformat()
        db.upsert_metric(conn, "demo", d, "asc", "store_impressions", 100)
        db.upsert_metric(conn, "demo", d, "asc", "page_views", 10)
        db.upsert_metric(conn, "demo", d, "posthog", "installs", 5)
    bars = api.funnel_bars(conn, "demo")
    assert [s["label"] for s in bars["steps"][:2]] == ["Store impressions", "Page views"] and bars["steps"][1]["step_pct"] == 10.0
    assert " to " in bars["drop_summary"] and "Propose one card" in bars["fix"]
    funnel = web[0].get("/api/v1/today").json()["funnel"]
    assert funnel["drop"] == bars["drop_summary"] and any(s["drop"] for s in funnel["steps"])


def test_alerts_group_many_zero_impression_ad_groups_and_flag_payer_gap(web, conn):
    client, _ = web
    day = (db.utcnow().date() - timedelta(days=1)).isoformat()
    db.upsert_metric(conn, "demo", day, "revenuecat", "payers", 2)
    for idx in range(5):
        db.upsert_metric(conn, "demo", day, "appleads", "impressions", 0, f"adgroup:{idx}")
    texts = [a["text"] for a in client.get("/api/v1/today").json()["alerts"]]
    assert "All 5 Apple Ads groups had no impressions in the last 7 days." in texts
    assert any("PostHog first purchases in 90 days unknown" in t for t in texts)



def test_ideas_are_listed_and_promote_makes_a_card(web, conn, monkeypatch):
    client, token = web
    mid = missions.create(conn, app="demo", lane="youtube", title="Post chapter 2 as a video", status="idea",
                          card={"result": "x", "why": "Chapter 2 holds 41% of viewers (youtube.view_fraction).", "draft": {}})
    assert "Post chapter 2 as a video" in json.dumps(client.get("/api/v1/ideas").json())
    assert client.post(f"/api/ideas/{mid}/promote").status_code == 403  # the same token guard as every other write
    monkeypatch.setattr(brain, "promote", lambda c, app, m: m)
    assert client.post(f"/api/ideas/{mid}/promote", headers=auth(token)).json() == {"ok": True, "status": "waiting", "critic": {"score": None, "pass_mark": 8.0}}
    monkeypatch.setattr(brain, "promote", lambda c, app, m: (_ for _ in ()).throw(ValueError("No free slot, so it stays an idea.")))
    r = client.post(f"/api/ideas/{mid}/promote", headers=auth(token))
    assert r.status_code == 409 and "stays an idea" in r.json()["detail"]
    monkeypatch.setattr(brain, "promote", lambda c, app, m: (_ for _ in ()).throw(llm.CapExceeded()))
    assert "budget" in client.post(f"/api/ideas/{mid}/promote", headers=auth(token)).json()["detail"]
    assert client.post("/api/ideas/m_nope/promote", headers=auth(token)).status_code == 404


def test_the_old_pages_are_gone_and_the_api_stays(conn):
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{port()}", follow_redirects=False)
    for path in ("/", "/queue", "/apps/demo", "/apps/demo/metric/installs_per_day", "/static/app.js", "/api/pulse"):
        assert client.get(path).status_code == 404, path
    assert client.get("/api/v1/today").status_code == 200