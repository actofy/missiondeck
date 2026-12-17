import json
from datetime import datetime, timedelta, timezone

from cc import db, jobs, ledger, missions

T0 = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def row(conn, job_id):
    return conn.execute("SELECT * FROM job WHERE id=?", (job_id,)).fetchone()


def test_enqueue_is_idempotent(conn):
    a = jobs.enqueue(conn, "t", {}, app="demo", idem_key="k")
    assert jobs.enqueue(conn, "t", {}, app="demo", idem_key="k") == a
    assert conn.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 1


def test_retry_backoff_then_failed_at_max(conn):
    @jobs.handler("boom")
    def boom(ctx):
        raise RuntimeError("nope")

    jid = jobs.enqueue(conn, "boom", {}, app="demo", run_after=db.iso(T0))
    now = T0
    for attempt, minutes in ((1, 2), (2, 4)):
        jobs.run_due(conn, now=now)
        j = row(conn, jid)
        assert (j["status"], j["attempts"]) == ("queued", attempt)
        assert j["run_after"] == db.iso(now + timedelta(minutes=minutes))
        assert jobs.run_due(conn, now=now) == []  # not due until the backoff passes
        now += timedelta(minutes=minutes)
    jobs.run_due(conn, now=now)
    j = row(conn, jid)
    assert (j["status"], j["attempts"]) == ("failed", 3) and "nope" in j["error"]


def test_stale_lock_is_requeued_and_runs(conn):
    jobs.handler("ok")(lambda ctx: {"n": 1})
    jid = jobs.enqueue(conn, "ok", {}, app="demo", run_after=db.iso(T0))
    conn.execute("UPDATE job SET status='running', locked_at=? WHERE id=?", (db.iso(T0 - timedelta(minutes=31)), jid))
    jobs.run_due(conn, now=T0)
    j = row(conn, jid)
    assert j["status"] == "done" and json.loads(j["output"]) == {"n": 1}


def test_fresh_lock_is_left_alone(conn):
    jobs.handler("ok")(lambda ctx: {})
    jid = jobs.enqueue(conn, "ok", {}, app="demo", run_after=db.iso(T0))
    conn.execute("UPDATE job SET status='running', locked_at=? WHERE id=?", (db.iso(T0 - timedelta(seconds=60)), jid))
    assert jobs.run_due(conn, now=T0) == [] and row(conn, jid)["status"] == "running"


def _mission(conn, status="approved"):
    card = {"result": "r", "steps": [{"type": "gated_step"}]}
    mid = missions.create(conn, app="demo", lane="reels", title="t", card=card)
    return mid, card


def test_gated_job_paused_without_approval(conn):
    ran = []
    jobs.handler("gated_step", gated=True)(lambda ctx: ran.append(1))
    mid, card = _mission(conn)
    jid = jobs.enqueue(conn, "gated_step", {}, app="demo", mission_id=mid, run_after=db.iso(T0))
    jobs.run_due(conn, now=T0)
    assert row(conn, jid)["status"] == "paused" and not ran


def test_gated_job_runs_after_yes_but_not_after_card_edit(conn):
    ran = []
    jobs.handler("gated_step", gated=True)(lambda ctx: ran.append(1))
    mid, card = _mission(conn)
    missions.decide(conn, mid, "yes", missions.card_sig(card))
    ok = jobs.enqueue(conn, "gated_step", {}, app="demo", mission_id=mid, run_after=db.iso(T0), idem_key="a")
    jobs.run_due(conn, now=T0)
    assert row(conn, ok)["status"] == "done" and ran == [1]

    card["steps"].append({"type": "extra"})  # the card changes after the yes
    conn.execute("UPDATE mission SET card=? WHERE id=?", (missions.canonical(card), mid))
    bad = jobs.enqueue(conn, "gated_step", {}, app="demo", mission_id=mid, run_after=db.iso(T0), idem_key="b")
    jobs.run_due(conn, now=T0)
    j = row(conn, bad)
    assert j["status"] == "paused" and "changed" in j["error"] and ran == [1]


def test_decide_yes_needs_the_current_sig(conn):
    mid, card = _mission(conn)
    try:
        missions.decide(conn, mid, "yes", "stale")
    except ValueError:
        pass
    else:
        raise AssertionError("a wrong sig must not approve")
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "waiting"


def test_step_not_on_card_is_refused(conn):
    mid, card = _mission(conn)
    missions.decide(conn, mid, "yes", missions.card_sig(card))
    jid = jobs.enqueue(conn, "other", {}, app="demo", mission_id=mid)
    assert missions.authorize(conn, row(conn, jid))[0] is False


def test_pause_mission_pauses_job_and_mission(conn):
    def h(ctx):
        raise jobs.PauseMission("price went up")
    jobs.handler("p")(h)
    mid, _ = _mission(conn)
    jid = jobs.enqueue(conn, "p", {}, app="demo", mission_id=mid, run_after=db.iso(T0))
    jobs.run_due(conn, now=T0)
    assert row(conn, jid)["status"] == "paused"
    m = conn.execute("SELECT status, pause_reason FROM mission WHERE id=?", (mid,)).fetchone()
    assert tuple(m) == ("paused", "price went up")


def test_external_write_does_not_repeat_a_verified_write(conn):
    world, calls = {}, []

    def h(ctx):
        def do():
            calls.append(1)
            world["post"] = {"id": "p1"}
            return world["post"]
        return {"receipt": jobs.external_write(ctx, "post:ig", do, lambda: world.get("post"))}

    jobs.handler("w")(h)
    j1 = jobs.enqueue(conn, "w", {}, app="demo", run_after=db.iso(T0), idem_key="1")
    j2 = jobs.enqueue(conn, "w", {}, app="demo", run_after=db.iso(T0), idem_key="2")
    jobs.run_due(conn, now=T0)
    assert calls == [1]  # the second job's verify() found the first write
    assert json.loads(row(conn, j1)["output"])["post:ig"] == {"id": "p1"}
    assert json.loads(row(conn, j2)["output"])["receipt"] == {"id": "p1"}


def test_external_write_dry_run_calls_nothing(conn):
    def h(ctx):
        return {"r": jobs.external_write(ctx, "k", lambda: 1 / 0, lambda: 1 / 0)}
    jobs.handler("d")(h)
    jid = jobs.enqueue(conn, "d", {}, app="demo", run_after=db.iso(T0), dry_run=True)
    jobs.run_due(conn, now=T0)
    assert json.loads(row(conn, jid)["output"]) == {"r": {"dry_run": True, "would": "k"}}


def test_tick_dry_run_changes_nothing(conn):
    jobs.handler("ok")(lambda ctx: {})
    jid = jobs.enqueue(conn, "ok", {}, app="demo", run_after=db.iso(T0))
    assert jobs.run_due(conn, now=T0, dry_run=True)[0]["status"] == "would_run"
    assert row(conn, jid)["status"] == "queued"


def test_a_gated_job_stays_queued_while_stop_is_on_and_runs_once_it_is_off(conn):
    ran = []
    jobs.handler("gated_step", gated=True)(lambda ctx: ran.append(1))
    mid, card = _mission(conn)
    missions.decide(conn, mid, "yes", missions.card_sig(card))
    jid = jobs.enqueue(conn, "gated_step", {}, app="demo", mission_id=mid, run_after=db.iso(T0))
    db.set_setting(conn, "stop", "1")
    assert jobs.run_due(conn, now=T0) == [] and not ran
    assert row(conn, jid)["status"] == "queued"
    assert jobs.run_due(conn, now=T0, dry_run=True)[0]["status"] == "would_pause"
    db.set_setting(conn, "stop", "0")
    jobs.run_due(conn, now=T0)
    assert row(conn, jid)["status"] == "done" and ran == [1]


# ---- heartbeat, watchdog, run lines ------------------------------------------------------------------------------

def _mission_job(conn, type_="hb", **cols):
    card = {"result": "r", "steps": [{"type": type_}]}
    mid = missions.create(conn, app="demo", lane="reels", title="t", card=card)
    jid = jobs.enqueue(conn, type_, {}, app="demo", mission_id=mid, run_after=db.iso(T0))
    for k, v in cols.items():
        conn.execute(f"UPDATE job SET {k}=? WHERE id=?", (v, jid))
    return mid, jid


def test_claim_sets_worker_and_heartbeat_and_a_thread_beats(conn, monkeypatch):
    import time
    monkeypatch.setattr(jobs, "BEAT_EVERY", 0.05)
    seen = {}

    @jobs.handler("hb")
    def hb(ctx):
        seen["at_claim"] = ctx.conn.execute("SELECT heartbeat_at, worker FROM job WHERE id=?", (ctx.job["id"],)).fetchone()
        time.sleep(0.4)
        seen["later"] = ctx.conn.execute("SELECT heartbeat_at FROM job WHERE id=?", (ctx.job["id"],)).fetchone()[0]

    mid, jid = _mission_job(conn)
    jobs.run_due(conn, now=T0)
    assert seen["at_claim"]["heartbeat_at"] == db.iso(T0) and seen["at_claim"]["worker"].startswith("tick:")
    assert seen["later"] > db.iso(T0)
    assert [e["kind"] for e in ledger.events(conn, mid)] == ["lease", "stage", "done"]


def test_watchdog_requeues_then_fails_and_pauses(conn):
    jobs.handler("hb")(lambda ctx: {"summary": "all good"})
    mid, jid = _mission_job(conn, status="running", locked_at=db.iso(T0 - timedelta(minutes=10)), heartbeat_at=None)
    assert jobs.watchdog(conn, now=T0)[0]["status"] == "queued"
    j = row(conn, jid)
    assert (j["status"], j["attempts"]) == ("queued", 1)
    conn.execute("UPDATE job SET status='running', attempts=2, heartbeat_at=? WHERE id=?", (db.iso(T0 - timedelta(seconds=121)), jid))
    jobs.watchdog(conn, now=T0)
    assert row(conn, jid)["status"] == "failed"
    m = conn.execute("SELECT status, pause_reason FROM mission WHERE id=?", (mid,)).fetchone()
    assert m["status"] == "paused" and m["pause_reason"] == "stalled: hb stopped answering 3 times"
    assert [e["kind"] for e in ledger.events(conn, mid)].count("stall") == 2


def test_fresh_heartbeat_is_never_stalled_before_the_ceiling(conn):
    mid, jid = _mission_job(conn, status="running", locked_at=db.iso(T0 - timedelta(minutes=10)), heartbeat_at=db.iso(T0 - timedelta(seconds=30)))
    assert jobs.watchdog(conn, now=T0) == [] and row(conn, jid)["status"] == "running"
    conn.execute("UPDATE job SET locked_at=? WHERE id=?", (db.iso(T0 - timedelta(hours=2)), jid))  # the same fresh beat, but two hours in: past the ceiling
    assert jobs.watchdog(conn, now=T0)[0]["status"] == "queued"


def test_error_line_says_when_it_retries_and_redacts(conn):
    @jobs.handler("hb")
    def hb(ctx):
        raise RuntimeError("bad sk-ant-test-0123456789abcdef")

    mid, jid = _mission_job(conn)
    jobs.run_due(conn, now=T0)
    e = [x for x in ledger.events(conn, mid) if x["kind"] == "error"][0]
    assert "Retry in 2 min" in e["text"] and "0123456789abcdef" not in e["text"]


def test_handler_emit_adds_a_line_and_beats(conn):
    @jobs.handler("hb")
    def hb(ctx):
        ctx.emit("note", "halfway", cost=0.01)

    mid, jid = _mission_job(conn)
    jobs.run_due(conn, now=T0)
    n = [e for e in ledger.events(conn, mid) if e["kind"] == "note"][0]
    assert n["text"] == "halfway" and n["cost_usd"] == 0.01 and n["step"] == "hb"


def _ctx(conn, jid):
    return jobs.Ctx(conn=conn, job=row(conn, jid), input={}, dry_run=False, config={})


def test_ctx_saved_and_save_merge_into_the_job_output(conn):
    jid = jobs.enqueue(conn, "t", {}, app="demo")
    ctx = _ctx(conn, jid)
    assert ctx.saved() == {}
    ctx.save(a=1)
    ctx.save(b={"x": 2}, a=3)
    assert ctx.saved() == {"a": 3, "b": {"x": 2}} and json.loads(row(conn, jid)["output"]) == {"a": 3, "b": {"x": 2}}


def test_output_is_public_and_tolerant(conn):
    assert jobs._output is jobs.output
    jid = jobs.enqueue(conn, "t", {}, app="demo")
    assert jobs.output(conn, jid) == {} and jobs.output(conn, "missing") == {}
    conn.execute("UPDATE job SET output='{\"k\": 1}' WHERE id=?", (jid,))
    assert jobs.output(conn, jid) == {"k": 1}
    conn.execute("UPDATE job SET output='not json' WHERE id=?", (jid,))
    assert jobs.output(conn, jid) == {}


def test_held_finds_the_paused_job_with_the_pause_reason(conn):
    mid = missions.create(conn, app="demo", lane="reels", title="t", card={"result": "r", "lane": "reels", "why": "w", "steps": [{"type": "a"}]})
    a = jobs.enqueue(conn, "a", {}, app="demo", mission_id=mid, seq=1)
    b = jobs.enqueue(conn, "b", {}, app="demo", mission_id=mid, seq=2)
    c = jobs.enqueue(conn, "b", {}, app="demo", mission_id=mid, seq=3)
    other = jobs.enqueue(conn, "a", {}, app="demo", mission_id=mid, seq=4)
    for j, err, st in ((a, "waiting for preview", "paused"), (b, "waiting for preview", "paused"), (c, "waiting for preview", "paused"), (other, "x", "paused")):
        conn.execute("UPDATE job SET status=?, error=? WHERE id=?", (st, err, j))
    assert jobs.held(conn, mid, "waiting for preview")["id"] == a
    assert jobs.held(conn, mid, "waiting for preview", "b")["id"] == b
    assert jobs.held(conn, mid, "waiting for preview", last=True)["id"] == c
    assert jobs.held(conn, mid, "nothing") is None and jobs.held(conn, "m_none", "x") is None
    conn.execute("UPDATE job SET status='queued' WHERE id=?", (a,))
    assert jobs.held(conn, mid, "waiting for preview")["id"] == b
