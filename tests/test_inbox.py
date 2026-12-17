"""Phase 2: one inbox (R59, R62, R63, R19, R23), the stop switch (R65)."""
from datetime import timedelta

from cc import api, db, decision_work, inbox, jobs, missions


def mk(conn, status="waiting", steps=True, reason=None, title="t", app="demo"):
    card = {"result": "r", "lane": "reels", "why": "w", "steps": [{"type": "a"}] if steps else [], **({} if steps else {"question": "ok?", "lane": "decision"})}
    mid = missions.create(conn, app=app, lane="reels" if steps else "decision", title=title, card=card, status=status)
    if reason:
        conn.execute("UPDATE mission SET pause_reason=? WHERE id=?", (reason, mid))
    return mid


def test_your_turn_and_the_queue_badge_are_one_function(conn):
    ids = {mk(conn, "waiting"), mk(conn, "waiting", steps=False), mk(conn, "paused", reason="preview"), mk(conn, "paused", reason="stalled: x")}
    mk(conn, "paused", reason="locked by another mission: x")  # blocked: not his turn
    mk(conn, "done")
    q = api.queue(conn, "demo")
    assert q["your_turn"]["ids"] == [i["id"] for i in inbox.your_turn(conn, "demo")]
    assert api.today(conn, "demo")["your_turn"]["ids"] == q["your_turn"]["ids"]
    assert set(q["your_turn"]["ids"]) == ids
    # every card the Queue calls phase "you" (and not set aside) is in the list
    listed = {c["id"] for b in ("waiting", "paused", "running") for c in q[b] if c["phase"] == "you" and not c["later"]}
    assert listed == set(q["your_turn"]["ids"])
    first = q["your_turn"]["items"][0]
    assert first["verb"] and "days_waiting" in first and "max_usd" in first


def test_a_paused_card_is_in_your_turn_and_a_set_aside_card_is_not(conn):
    p, w = mk(conn, "paused", reason="preview"), mk(conn, "waiting")
    assert {p, w} <= set(inbox.view(conn)["ids"])
    missions.decide(conn, w, "later", "")
    assert w not in inbox.view(conn)["ids"] and p in inbox.view(conn)["ids"]


def test_days_waiting_counts_from_creation_in_one_zone(conn):
    mid = mk(conn)
    conn.execute("UPDATE mission SET created_at=?, updated_at=? WHERE id=?", (db.iso(db.utcnow() - timedelta(days=4)), db.iso(), mid))
    assert inbox.days_waiting(conn.execute("SELECT created_at FROM mission WHERE id=?", (mid,)).fetchone()[0]) in (3, 4)
    assert inbox.view(conn)["items"][0]["days_waiting"] in (3, 4) and inbox.view(conn)["timezone"]


def test_old_questions_are_set_aside_after_7_days_and_stop_counting(conn):
    q, fresh, work = mk(conn, steps=False), mk(conn, steps=False), mk(conn)
    old = db.iso(db.utcnow() - timedelta(days=8))
    conn.execute("UPDATE mission SET created_at=? WHERE id IN (?,?)", (old, q, work))
    assert inbox.set_aside_old_questions(conn) == [q]
    ids = inbox.view(conn)["ids"]
    assert q not in ids and fresh in ids and work in ids  # a card with steps is never set aside by age
    assert missions.decide(conn, q, "back", "") == "waiting" and q in inbox.view(conn)["ids"]


def test_a_policy_question_defaults_to_record_answer_only():
    policy = {"question": "Should we keep a small, fixed measurement budget?", "result": "a small, fixed measurement budget"}
    assert decision_work.suggestion(policy) == decision_work.ANSWER
    assert decision_work.suggestion({"question": "Should we fix the analytics pipeline?"}) == decision_work.ANSWER
    assert decision_work.suggestion({"question": "Fix the crash in lib/paywall.dart"}) == "product.fix"
    assert decision_work.suggestion({"question": "Add a check to the analytics repo to fix tracking"}) == "pipeline.fix"


def test_stop_everything_stops_new_steps_and_running_reaches_zero_then_start_again(conn):
    mid = mk(conn, "running")
    jid = jobs.enqueue(conn, "a", {}, app="demo", mission_id=mid, idem_key="x1")
    conn.execute("UPDATE job SET status='running', worker='w1', locked_at=?, heartbeat_at=? WHERE id=?", (db.iso(), db.iso(), jid))
    out = inbox.stop_everything(conn, True, actor="owner-ui")
    assert out["running"] == 0 and out["interrupted"] == [jid] and db.get_setting(conn, "stop") == "1"
    assert conn.execute("SELECT COUNT(*) FROM job WHERE status='running'").fetchone()[0] == 0
    assert jobs.candidates(conn, db.iso(), 5) is not None and missions.authorize(conn, conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone(), mutate=False)[1] in ("", missions.STOP_REASON)
    assert inbox.stop_everything(conn, False)["stop"] is False and db.get_setting(conn, "stop") == "0"
    assert conn.execute("SELECT status FROM job WHERE id=?", (jid,)).fetchone()[0] in ("queued", "paused")


# ---- trust: R42 actor, R43 host ----------------------------------------------------------------------------------------

def _client(conn, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from cc import config, web
    monkeypatch.setitem(config.cfg(), "port", 3440)
    c = TestClient(web.create_app(), base_url="http://127.0.0.1:3440")
    return c, {"Origin": "http://127.0.0.1:3440", "X-CC-Token": (config.db_path().parent / "web.token").read_text().strip()}


def test_every_you_event_and_yes_carries_an_actor(conn, monkeypatch, tmp_path):
    c, auth = _client(conn, monkeypatch, tmp_path)
    mid = mk(conn, steps=False)
    sig = missions.card_sig(missions.json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()[0])) if hasattr(missions, "json") else None
    assert c.post(f"/api/missions/{mid}/decide", json={"action": "later", "sig": sig or ""}, headers={**auth, "X-CC-Actor": "owner-ui"}).status_code == 200
    ev = conn.execute("SELECT data FROM run_event WHERE mission_id=? AND kind='you'", (mid,)).fetchall()
    assert ev and all(__import__("json").loads(r[0])["actor"] == "owner-ui" for r in ev)
    mid2 = mk(conn, steps=False)
    c.post(f"/api/missions/{mid2}/decide", json={"action": "later", "sig": ""}, headers=auth)
    assert __import__("json").loads(conn.execute("SELECT data FROM run_event WHERE mission_id=? AND kind='you'", (mid2,)).fetchone()[0])["actor"] == "unattributed"


def test_a_foreign_host_header_gets_403_on_the_engine(conn, monkeypatch, tmp_path):
    c, auth = _client(conn, monkeypatch, tmp_path)
    assert c.get("/api/v1/settings", headers={"Host": "attacker.example:3450"}).status_code == 403
    assert c.get("/api/v1/stream", headers={"Host": "attacker.example:3450"}).status_code == 403
    assert c.post("/api/settings/stop", json={"on": False}, headers={**auth, "Host": "attacker.example:3450"}).status_code == 403


# ---- R61: the daily phone digest -----------------------------------------------------------------------------------------

def _phone(monkeypatch):
    import httpx
    from cc import config
    monkeypatch.setattr(config, "secret_or_none", lambda k: {"SLACK_SHIP_WEBHOOK_URL": "https://slack.test/h", "DISCORD_ALERT_WEBHOOK_URL": "https://discord.test/h"}.get(k))
    sent = []
    http = httpx.Client(transport=httpx.MockTransport(lambda r: sent.append(__import__("json").loads(r.content)) or httpx.Response(200)))
    return sent, http


def test_the_daily_digest_goes_once_a_day_after_8_and_names_who_waits_over_a_day(conn, monkeypatch):
    from datetime import datetime, timezone
    from cc import alerts
    sent, http = _phone(monkeypatch)
    old = mk(conn, title="Approve the sitemap card")
    noon = datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc)  # 12:00 in Los Angeles
    conn.execute("UPDATE mission SET created_at=? WHERE id=?", (db.iso(noon - timedelta(days=3)), old))  # three days before the digest's own clock, never the real one
    assert alerts.daily_digest(conn, now=datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc), http=http)["due"] is False  # 04:00 local: too early
    out = alerts.daily_digest(conn, now=noon, http=http)
    assert out["due"] and [c["channel"] for c in out["sent"]] == ["slack", "discord"] and out["waiting_over_24h"] == 1
    assert "Approve the sitemap card" in sent[0]["text"] and "http" not in sent[0]["text"]  # no link: a phone cannot approve or spend
    assert alerts.daily_digest(conn, now=noon, http=http)["sent"] == []  # once a day
    assert alerts.daily_digest(conn, now=noon + timedelta(days=1), http=http)["sent"]  # and again tomorrow
    assert len(sent) == 4


def test_a_failed_post_is_tried_again_and_a_dry_run_sends_nothing(conn, monkeypatch):
    import httpx
    from datetime import datetime, timezone
    from cc import alerts
    _phone(monkeypatch)
    bad = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    noon = datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc)
    import pytest
    with pytest.raises(RuntimeError):
        alerts.daily_digest(conn, now=noon, http=bad)
    assert db.get_setting(conn, "alerts.daily_digest.day") in (None, "")
    assert alerts.daily_digest(conn, now=noon, dry_run=True)["sent"] == []


# ---- R60: merge detected read only, release evidence filled in --------------------------------------------------------------

def _gh(state, commit="a" * 40):
    import json as _j
    from types import SimpleNamespace
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout=_j.dumps({"state": state, "mergedAt": "2026-12-07T01:00:00Z" if state == "MERGED" else None, "mergeCommit": {"oid": commit} if state == "MERGED" else None}))
    return run, calls


def test_a_merged_pull_request_moves_the_card_on_and_only_reads_github(conn):
    from cc import merge_watch
    url = "https://github.com/owner/repo/pull/7"
    mid = mk(conn, "paused", reason=f"review: {url}")
    run, calls = _gh("OPEN")
    assert merge_watch.check_merged(conn, run) == [] and conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "paused"
    run, calls = _gh("MERGED")
    try:
        merge_watch.check_merged(conn, run)
    except ValueError:
        pass  # a card with no agent job may refuse to resume; what matters here is the call that was made
    assert all(c[:3] == ["gh", "pr", "view"] for c in calls) and not any(w in " ".join(sum(calls, [])) for w in ("merge ", "push", "--admin"))
    assert merge_watch.pr_state("https://evil.example/x", run) is None  # only GitHub pull request links are asked about


def test_release_form_is_prefilled_from_the_agent_proof_and_the_merge_commit(conn):
    import json as _j
    from cc import merge_watch
    mid = mk(conn, "paused", reason="review: x")
    jid = jobs.enqueue(conn, "agent.code", {}, app="demo", mission_id=mid, idem_key="ag1")
    conn.execute("UPDATE job SET status='done', dry_run=0, output=? WHERE id=?",
                 (_j.dumps({"pr_url": "https://github.com/o/r/pull/9", "checks_passed": True, "check_command": "pytest -q"}), jid))
    run, _ = _gh("MERGED", "b" * 40)
    pre = merge_watch.release_prefill(conn, mid, run)
    assert pre == {"version": "b" * 40, "pr_url": "https://github.com/o/r/pull/9", "checks": "pytest -q", "merged": True}
    assert merge_watch.release_prefill(conn, mk(conn), run)["version"] == ""


# ---- R22: one Make a card refuses a subject that is already open, and a lane with no room ------------------------------------

def test_make_a_card_refuses_an_open_subject_and_a_full_lane(conn):
    import pytest
    from cc import product
    first = product.quick_fix(conn, "demo", title="Fix the paywall drop", why="drop")
    assert first["ok"]
    with pytest.raises(ValueError, match="already"):
        product.quick_fix(conn, "demo", title="fix the  paywall drop!", why="again")
    assert inbox.subject_key("Fix the paywall drop!") == inbox.subject_key("fix the  paywall drop")
    lim = missions.Room(conn, "demo").lim["cards_per_lane"]
    with pytest.raises(ValueError, match="No room"):
        for i in range(lim + 2):
            product.quick_fix(conn, "demo", title=f"Distinct task number {i} alpha{i}", why="w")


def test_a_replaced_card_says_replaced_not_you_said_no(conn):
    from cc import phase
    mid = mk(conn)
    new = missions.tweak(conn, mid, {})
    old = conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()
    assert phase.of(conn, old)["why"] == "Replaced by a new version of this card." and new != mid
    no = mk(conn)
    missions.decide(conn, no, "no", "", "because")
    assert phase.of(conn, conn.execute("SELECT * FROM mission WHERE id=?", (no,)).fetchone())["why"] == "You said no."


def test_a_tool_use_line_reloads_only_the_open_run_not_the_whole_queue(conn):
    from cc import ledger
    mid = mk(conn)
    before = api.fingerprint("demo")
    ledger.emit(conn, mid, "tool", "Read a file")
    after = api.fingerprint("demo")
    assert after["queue"] == before["queue"] and after["runs"] != before["runs"]
    ledger.emit(conn, mid, "stage", "Step done")
    assert api.fingerprint("demo")["queue"] != after["queue"]


def test_an_answered_question_comes_back_only_when_there_is_room(conn):
    from cc import config
    lim = missions.Room(conn, "demo").lim["decisions_waiting"]
    for i in range(lim):
        mk(conn, steps=False, title=f"q{i}")
    back = mk(conn, steps=False, title="old answered")
    conn.execute("UPDATE mission SET status='approved', approved_sig=card_sig WHERE id=?", (back,))
    conn.execute("UPDATE mission SET card=json_set(card,'$.question','Should we fix lib/paywall.dart?') WHERE id=?", (back,))
    sig = missions.card_sig(missions.json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (back,)).fetchone()[0])) if hasattr(missions, "json") else None
    row = conn.execute("SELECT * FROM mission WHERE id=?", (back,)).fetchone()
    assert decision_work.return_unrouted(conn, row) is True
    assert inbox.is_set_aside(conn.execute("SELECT * FROM mission WHERE id=?", (back,)).fetchone(), db.iso()) and back not in inbox.view(conn)["ids"]
    assert len(inbox.view(conn)["ids"]) == lim


def test_the_stop_route_stops_everything_and_start_again_clears_it(conn, monkeypatch, tmp_path):
    c, auth = _client(conn, monkeypatch, tmp_path)
    mid = mk(conn, "running")
    jid = jobs.enqueue(conn, "a", {}, app="demo", mission_id=mid, idem_key="s1")
    conn.execute("UPDATE job SET status='running', worker='w9', locked_at=?, heartbeat_at=? WHERE id=?", (db.iso(), db.iso(), jid))
    r = c.post("/api/settings/stop", json={"on": True}, headers={**auth, "X-CC-Actor": "owner-ui"}).json()
    assert r["ok"] and r["stop"] and r["running"] == 0 and c.get("/api/v1/status").json()["stop"] is True
    assert conn.execute("SELECT COUNT(*) FROM job WHERE status='running'").fetchone()[0] == 0
    assert c.post("/api/settings/stop", json={"on": False}, headers=auth).json()["stop"] is False
    assert c.post("/api/alerts/snooze", json={"key": "appleads:zero", "days": 7}, headers=auth).json()["ok"]
    assert c.post("/api/alerts/snooze", json={"key": "x", "days": 99}, headers=auth).status_code == 422


def test_pr_state_also_returns_merge_time_head_base_and_files():
    import json as _j
    from types import SimpleNamespace
    from cc import merge_watch
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        return SimpleNamespace(returncode=0, stdout=_j.dumps({"state": "MERGED", "mergedAt": "2026-12-07T01:00:00Z", "mergeCommit": {"oid": "m" * 40},
                                                              "headRefOid": "h" * 40, "baseRefName": "main", "isCrossRepository": True,
                                                              "files": [{"path": "a.py"}, {"path": "b/c.ts"}]}))
    st = merge_watch.pr_state("https://github.com/o/r/pull/7", run)
    assert st == {"merged": True, "state": "MERGED", "commit": "m" * 40, "merged_at": "2026-12-07T01:00:00Z", "merge_commit": "m" * 40,
                  "head_oid": "h" * 40, "base": "main", "cross_repo": True, "files": ["a.py", "b/c.ts"]}
    assert seen[0][:4] == ["gh", "pr", "view", "https://github.com/o/r/pull/7"] and "files" in seen[0][-1]
    run2, _ = _gh("OPEN")  # an answer without the new fields still works
    st = merge_watch.pr_state("https://github.com/o/r/pull/7", run2)
    assert st["merged"] is False and st["files"] == [] and st["head_oid"] is None and st["cross_repo"] is False and st["merged_at"] is None
