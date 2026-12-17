"""Runner safety and alerts (stream P2): ceilings, no double runs, button runs as jobs, provisional spend, missing handlers, alarms.
The two rehearsals the review ran (`r16_hang`, `r7_stall`) are kept here, scaled down and made to come out the safe way."""
import json
import sys
import threading
import time
import types
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest

from cc import alerts, buttons, config, db, jobs, llm, worker

T0 = db.utcnow()


@pytest.fixture(autouse=True)
def restore_jobs(monkeypatch):
    monkeypatch.setattr(jobs, "BEAT_EVERY", jobs.BEAT_EVERY)
    monkeypatch.setattr(jobs, "STALL_AFTER", jobs.STALL_AFTER)
    monkeypatch.setattr(jobs, "WHO", "tick")
    monkeypatch.setattr(jobs, "EXIT_ON_CEILING", False)
    jobs.STOPPING.clear()
    yield
    jobs.STOPPING.clear()


def row(conn, jid):
    return conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone()


# ---- R7 / r16_hang: a hung step fails at its ceiling and stops looking alive ------------------------------------------------------------

def test_a_hung_step_fails_at_its_ceiling_and_the_worker_stops_beating(conn, monkeypatch):
    monkeypatch.setattr(jobs, "BEAT_EVERY", 0.2)
    monkeypatch.setattr(jobs, "WHO", "worker")
    monkeypatch.setitem(config.cfg(), "job_ceilings_min", {"rehearse.hang": 1 / 60})  # 1 second stands for 20 minutes

    @jobs.handler("rehearse.hang")
    def hang(ctx):
        time.sleep(3.2)  # a subprocess with no timeout that never returns, scaled down
        return {}

    jid = jobs.enqueue(conn, "rehearse.hang", {}, app="demo")
    t = threading.Thread(target=lambda: jobs.run_due(db.connect(), limit=1))
    t.start()
    time.sleep(2.0)  # past the ceiling, handler still hung
    other = db.connect()
    j = row(other, jid)
    assert j["status"] in ("queued", "failed") and j["worker"] is None and "ran past its" in j["error"]  # the watchdog acted at the ceiling
    beat = db.get_setting(other, "worker.heartbeat")
    time.sleep(0.8)
    assert db.get_setting(other, "worker.heartbeat") == beat  # nothing beats for the hung step any more
    t.join()
    assert row(other, jid)["status"] in ("queued", "failed")  # its late finish did nothing


def test_ceilings_have_longer_values_for_renders_and_the_agent(conn):
    assert jobs.ceiling_s("reels.render") > jobs.ceiling_s("reels.check") and jobs.ceiling_s("agent.code") > jobs.ceiling_s("reels.render")
    assert jobs.ceiling_s("anything.else") == jobs.DEFAULT_CEILING_MIN * 60


def test_the_watchdog_acts_on_age_whatever_the_beat_says(conn):
    jid = jobs.enqueue(conn, "x", {}, app="demo")
    old = db.iso(T0 - timedelta(minutes=25))
    conn.execute("UPDATE job SET status='running', locked_at=?, heartbeat_at=?, worker=? WHERE id=?", (old, db.iso(T0), "tick:1:a", jid))
    assert jobs.watchdog(conn, T0)[0]["id"] == jid and "20-minute limit" in row(conn, jid)["error"]


# ---- R3 / r7_stall: one outside write, not two --------------------------------------------------------------------------------------------

def test_a_stalled_step_whose_process_is_alive_is_not_run_a_second_time(conn, monkeypatch):
    """r7_stall as the reviewers wrote it: the Mac sleeps, no beat arrives, the tick wakes and runs the queue. Before: two writes. Now: one."""
    monkeypatch.setattr(jobs, "BEAT_EVERY", 3600)
    writes, calls = [], {"n": 0}

    @jobs.handler("rehearse.post")
    def post(ctx):
        calls["n"] += 1
        me = calls["n"]
        if me == 1:
            conn.execute("UPDATE job SET heartbeat_at=?, locked_at=? WHERE id=?", (db.iso(db.utcnow() - timedelta(minutes=5)),) * 2 + (ctx.job["id"],))
            ran = jobs.run_due(db.connect(), limit=3)  # the tick on wake
            assert ran == []
            writes.append("post by run 1")
            return {"summary": "posted"}
        return jobs.external_write(ctx, "post", lambda: writes.append(f"post by run {me}") or {"ok": me}, lambda: None if not writes else {"post": writes[0]})

    jid = jobs.enqueue(conn, "rehearse.post", {}, app="demo")
    assert [(r["type"], r["status"]) for r in jobs.run_due(conn, limit=1)] == [("rehearse.post", "done")]
    assert calls["n"] == 1 and writes == ["post by run 1"] and row(conn, jid)["status"] == "done"


def test_a_pending_marker_with_no_receipt_pauses_and_never_repeats_the_write(conn):
    writes = []

    @jobs.handler("rehearse.write")
    def write(ctx):
        def do():
            writes.append(1)
            raise TimeoutError("the answer never came")  # it may have gone out
        return jobs.external_write(ctx, "post:x", do, lambda: None)

    jid = jobs.enqueue(conn, "rehearse.write", {}, app="demo")
    assert jobs.run_due(conn, limit=1)[0]["status"] == "queued"  # an ordinary error: it will try again
    out = json.loads(row(conn, jid)["output"])
    assert "post:x" in out["_pending"] and "post:x" not in out
    conn.execute("UPDATE job SET run_after=? WHERE id=?", (db.iso(T0 - timedelta(minutes=1)), jid))
    r = jobs.run_due(conn, limit=1)[0]
    assert r["status"] == "paused" and r["error"].startswith("look:") and writes == [1]  # the second run did not write
    assert jobs.pending_writes(json.loads(row(conn, jid)["output"])) == ["post:x"]
    assert jobs.clear_pending(conn, jid) == ["post:x"] and jobs.pending_writes(json.loads(row(conn, jid)["output"])) == []  # the owner looked


def test_an_error_that_proves_nothing_was_sent_takes_the_marker_back(conn):
    @jobs.handler("rehearse.local")
    def local(ctx):
        def do():
            raise jobs.NotSent("bad input")
        return jobs.external_write(ctx, "k", do, lambda: None)

    jid = jobs.enqueue(conn, "rehearse.local", {}, app="demo")
    jobs.run_due(conn, limit=1)
    assert jobs.pending_writes(json.loads(row(conn, jid)["output"])) == []


def test_a_receipt_is_stored_and_the_marker_cleared(conn):
    @jobs.handler("rehearse.ok")
    def ok(ctx):
        return {"r": jobs.external_write(ctx, "k", lambda: {"id": 7}, lambda: None)}

    jid = jobs.enqueue(conn, "rehearse.ok", {}, app="demo")
    jobs.run_due(conn, limit=1)
    out = json.loads(row(conn, jid)["output"])
    assert out["k"] == {"id": 7} and not out.get("_pending")


def test_a_dead_process_with_a_pending_write_pauses_instead_of_running_again(conn):
    jid = jobs.enqueue(conn, "rehearse.write", {}, app="demo")
    conn.execute("UPDATE job SET status='running', locked_at=?, heartbeat_at=?, worker='worker:999999:z', output=? WHERE id=?",
                 (db.iso(T0 - timedelta(minutes=10)), db.iso(T0 - timedelta(minutes=10)), json.dumps({"_pending": {"post:x": "then"}}), jid))
    assert jobs.watchdog(conn, T0)[0]["status"] == "paused" and row(conn, jid)["error"].startswith(jobs.LOOK_STOPPED)


def test_publishing_and_agent_steps_pause_when_they_stall(conn):
    for kind in ("agent.code", "store.push", "reels.book", "agent.anything"):
        jid = jobs.enqueue(conn, kind, {}, app="demo", idem_key=kind)
        conn.execute("UPDATE job SET status='running', locked_at=?, worker='worker:999999:z' WHERE id=?", (db.iso(T0 - timedelta(minutes=10)), jid))
        assert jobs.watchdog(conn, T0)[0]["status"] == "paused", kind
        assert row(conn, jid)["attempts"] == 0 and row(conn, jid)["error"].startswith("look: stopped mid-step; check before retrying")


# ---- R3: a stop requeues without a try -----------------------------------------------------------------------------------------------------

def test_interrupt_requeues_without_using_a_try_or_pauses_a_publishing_step(conn):
    a = jobs.enqueue(conn, "reels.render", {}, app="demo", idem_key="a")
    b = jobs.enqueue(conn, "store.push", {}, app="demo", idem_key="b")
    conn.execute("UPDATE job SET status='running', attempts=1, worker='worker:1:t', locked_at=?, heartbeat_at=?", (db.iso(), db.iso()))
    assert jobs.interrupt(conn, a, "worker:1:t") == "queued" and (row(conn, a)["attempts"], row(conn, a)["worker"]) == (1, None)
    assert jobs.interrupt(conn, b) == "paused" and row(conn, b)["error"] == "look: stopped mid-step; check before retrying"
    assert jobs.interrupt(conn, a) is None  # no longer running


def test_sigterm_shutdown_gives_the_step_a_grace_then_marks_it_interrupted(conn, monkeypatch):
    stopped, left = [], []
    monkeypatch.setattr(worker, "stop_agents", lambda log=None: stopped.append(1))
    gate = threading.Event()

    @jobs.handler("rehearse.long")
    def long(ctx):
        gate.wait(5)
        return {}

    jid = jobs.enqueue(conn, "rehearse.long", {}, app="demo")
    t = threading.Thread(target=lambda: jobs.run_due(db.connect(), limit=1))
    t.start()
    for _ in range(50):
        if jobs._ACTIVE:
            break
        time.sleep(0.02)
    worker.shutdown(grace=0.3, exit_fn=lambda code: left.append(code))
    assert jobs.STOPPING.is_set() and left == [0] and stopped == [1]
    assert row(conn, jid)["status"] == "queued" and row(conn, jid)["attempts"] == 0  # back in the queue, no try used
    gate.set()
    t.join()
    assert row(conn, jid)["status"] == "queued"  # the late finish did nothing
    # and a stopping worker claims nothing more
    assert jobs.run_due(conn) == []


def test_stop_agents_calls_stop_all_when_it_exists_and_is_quiet_when_it_does_not(monkeypatch):
    from cc import agent
    monkeypatch.delattr(agent, "stop_all", raising=False)
    worker.stop_agents()
    seen = []
    monkeypatch.setattr(agent, "stop_all", lambda record=False: seen.append(record), raising=False)
    worker.stop_agents()
    assert seen == [True]


# ---- missing handler -------------------------------------------------------------------------------------------------------------------------

def test_a_step_with_no_handler_waits_for_a_day_then_fails(conn):
    jid = jobs.enqueue(conn, "nobody.home", {}, app="demo")
    assert jobs.run_due(conn)[0]["status"] == "queued"
    j = row(conn, jid)
    assert j["error"] == "handler not loaded" and j["attempts"] == 0 and j["run_after"] > db.iso()
    later = db.utcnow() + timedelta(hours=25)
    conn.execute("UPDATE job SET run_after=? WHERE id=?", (db.iso(), jid))
    r = jobs.run_due(conn, now=later)[0]
    assert r["status"] == "failed" and "24 hours" in r["error"]


def test_the_handler_loading_later_runs_the_waiting_step(conn):
    jid = jobs.enqueue(conn, "late.one", {}, app="demo")
    jobs.run_due(conn)
    jobs.handler("late.one")(lambda ctx: {"summary": "ok"})
    conn.execute("UPDATE job SET run_after=? WHERE id=?", (db.iso(), jid))
    assert jobs.run_due(conn)[0]["status"] == "done"


# ---- button runs are jobs ---------------------------------------------------------------------------------------------------------------------

def test_button_runs_are_worker_jobs_that_run_the_same_code(conn, monkeypatch):
    from cc import market, search, stores
    ran = []
    monkeypatch.setattr(search, "run", lambda app, claimed=False: ran.append(("search", app, claimed)) or {"state": "idle"})
    monkeypatch.setattr(market, "run", lambda app, claimed=False: ran.append(("market", app, claimed)) or {"state": "idle"})
    monkeypatch.setattr(market, "_refresh", lambda app, started: ran.append(("numbers", app)))
    monkeypatch.setattr(stores, "refresh", lambda c, app: ran.append(("stores", app)) or {"play": {"state": "ok", "reason": ""}})
    started = [buttons.start_search("demo"), buttons.start_market("demo"), buttons.start_numbers("demo"), buttons.start_stores_refresh("demo")]
    assert all(s["ok"] and s["job"].startswith("j_") for s in started)
    assert ran == []  # nothing ran in the web process
    for k in [k for k in jobs._HANDLERS if k.startswith("button.")]:
        del jobs._HANDLERS[k]  # the worker has not loaded cc.buttons: the first job of that kind loads it
    done = jobs.run_due(conn)
    assert sorted(r["status"] for r in done) == ["done"] * 4
    assert sorted(r[0] for r in ran) == ["market", "numbers", "search", "stores"] and ("search", "demo", True) in ran
    assert json.loads(db.get_setting(conn, "stores.run.refresh.demo"))["state"] == "done"


def test_a_second_search_click_is_refused_while_the_first_job_is_queued(conn):
    from cc import search
    buttons.start_search("demo")
    with pytest.raises(search.Declined):
        buttons.start_search("demo")


# ---- provisional spend --------------------------------------------------------------------------------------------------------------------------

def _client(seen, text="hi", boom=None):
    def create(**kw):
        seen.append(conn_rows())
        if boom:
            raise boom
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], model="claude-haiku-5-5", stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=500, cache_read_input_tokens=0, cache_creation_input_tokens=0))
    api = SimpleNamespace(create=create, parse=create)
    return SimpleNamespace(messages=api, beta=SimpleNamespace(messages=api))


_CONN = []


def conn_rows():
    return [dict(r) for r in _CONN[0].execute("SELECT usd, detail FROM spend")]


def test_a_spend_row_at_the_worst_case_exists_during_the_call_and_is_settled_after(conn):
    _CONN[:] = [conn]
    seen = []
    llm.call("parse", user_content="hi", prompt_text="be brief", conn=conn, client=_client(seen), max_tokens=2000)
    assert len(seen[0]) == 1 and '"provisional":true' in seen[0][0]["detail"] and seen[0][0]["usd"] > 0  # held at the worst case during the call
    rows = [dict(r) for r in conn.execute("SELECT usd, detail FROM spend")]
    assert len(rows) == 1 and "provisional" not in rows[0]["detail"] and 0 < rows[0]["usd"] < seen[0][0]["usd"]  # replaced by the real cost


def test_a_failed_call_the_api_declined_leaves_no_charge_but_an_unknown_failure_keeps_the_hold(conn):
    _CONN[:] = [conn]
    class BadRequestError(Exception):
        pass
    with pytest.raises(RuntimeError):
        llm.call("parse", user_content="hi", prompt_text="x", conn=conn, client=_client([], boom=BadRequestError("no")), max_tokens=100)
    assert db.month_spend(conn, "anthropic") == 0
    with pytest.raises(RuntimeError):
        llm.call("parse", user_content="hi", prompt_text="x", conn=conn, client=_client([], boom=ConnectionResetError("cut off")), max_tokens=100)
    assert db.month_spend(conn, "anthropic") > 0  # the call may have been billed: held at the worst case until someone looks


def test_provisional_rows_count_against_the_cap(conn, monkeypatch):
    monkeypatch.setitem(config.cfg()["caps_monthly_usd"], "anthropic", 1)
    conn.execute("INSERT INTO spend(at,provider,usd,detail) VALUES(?,?,?,?)", (db.iso(), "anthropic", 0.99999, '{"provisional":true}'))
    with pytest.raises(llm.CapExceeded):
        llm.call("parse", user_content="hi", prompt_text="x", conn=conn, client=SimpleNamespace(), max_tokens=100000)


# ---- alerts ------------------------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def phone(monkeypatch):
    """Both webhooks set; every post goes to a fake transport that records the message."""
    monkeypatch.setattr(config, "secret_or_none", lambda k: {"SLACK_SHIP_WEBHOOK_URL": "https://slack.test/h", "DISCORD_ALERT_WEBHOOK_URL": "https://discord.test/h"}.get(k))
    sent = []

    def handle(req):
        sent.append((str(req.url), json.loads(req.content) if req.content else {"ping": str(req.url)}))
        return httpx.Response(200)
    return SimpleNamespace(sent=sent, http=httpx.Client(transport=httpx.MockTransport(handle)))


def texts(phone):
    return " | ".join(str(b.get("text") or b.get("content")) for _, b in phone.sent)


def fresh_backup(conn):
    db.set_setting(conn, "backup.last_at", db.iso())


def test_worker_silent_over_five_minutes_rings_the_phone(conn, phone):
    fresh_backup(conn)
    db.set_setting(conn, "worker.last_beat", db.iso(T0 - timedelta(minutes=6)))
    res = alerts.tick_end(conn, http=phone.http, now=T0)
    assert res["sent"] and "worker has been silent" in texts(phone) and {u for u, _ in phone.sent} == {"https://slack.test/h", "https://discord.test/h"}
    db.set_setting(conn, "worker.last_beat", db.iso(T0 - timedelta(minutes=2)))
    assert alerts.silence_alarms(conn, "tick", T0) == []


def test_tick_silent_over_forty_minutes_is_raised_by_the_worker(conn, phone):
    fresh_backup(conn)
    assert alerts.silence_alarms(conn, "worker", T0) == []  # first look: the clock starts
    db.set_setting(conn, "tick.last_at", db.iso(T0 - timedelta(minutes=41)))
    assert [a["key"] for a in alerts.silence_alarms(conn, "worker", T0)] == ["tick_silent"]
    assert alerts.worker_beat(conn, http=phone.http, now=T0)["sent"] and "tick has been silent" in texts(phone)
    db.set_setting(conn, "tick.last_at", db.iso(T0 - timedelta(minutes=39)))
    assert alerts.silence_alarms(conn, "worker", T0) == []


def test_a_failed_or_stalled_step_rings_the_phone(conn, phone):
    fresh_backup(conn)
    f = jobs.enqueue(conn, "reels.render", {}, app="demo", idem_key="f")
    s = jobs.enqueue(conn, "reels.check", {}, app="demo", idem_key="s")
    conn.execute("UPDATE job SET status='failed', error='boom', updated_at=? WHERE id=?", (db.iso(T0), f))
    conn.execute("UPDATE job SET status='running', locked_at=?, heartbeat_at=? WHERE id=?", (db.iso(T0 - timedelta(minutes=9)),) * 2 + (s,))
    keys = {a["key"] for a in alerts.step_alarms(conn, T0)}
    assert keys == {f"step_failed:{f}", f"step_stalled:{s}"}
    alerts.tick_end(conn, http=phone.http, now=T0)
    assert "A step failed: reels.render" in texts(phone) and "stopped answering: reels.check" in texts(phone)


def test_low_disk_rings_the_phone(conn, phone, monkeypatch):
    fresh_backup(conn)
    assert alerts.disk_alarm(free_gb=40) == [] and alerts.disk_alarm(free_gb=9.9)[0]["key"] == "disk_low"
    monkeypatch.setattr(alerts.shutil, "disk_usage", lambda p: SimpleNamespace(free=int(3e9)))
    alerts.tick_end(conn, http=phone.http, now=T0)
    assert "3.0 GB of disk" in texts(phone)


def test_a_backup_older_than_36_hours_rings_the_phone(conn, phone):
    db.set_setting(conn, "backup.last_at", db.iso(T0 - timedelta(hours=35)))
    assert alerts.backup_alarm(conn, T0) == []
    db.set_setting(conn, "backup.last_at", db.iso(T0 - timedelta(hours=37)))
    db.set_setting(conn, "backup.last_error", "disk full")
    alerts.tick_end(conn, http=phone.http, now=T0)
    assert "backup is 37 hours old" in texts(phone) and "disk full" in texts(phone)
    assert alerts.backup_alarm(db.connect(), T0)[0]["key"] == "backup_old"
    conn.execute("DELETE FROM setting WHERE key='backup.last_at'")
    assert "ever been recorded" in alerts.backup_alarm(conn, T0)[0]["text"]


def test_growth_alarms_come_from_watch_when_it_exists_and_nothing_when_it_does_not(conn, phone, monkeypatch):
    fresh_backup(conn)
    monkeypatch.setitem(sys.modules, "cc.watch", None)  # not built yet: the import fails
    assert alerts.growth_alarms(conn) == []
    fake = types.ModuleType("cc.watch")
    fake.checks = lambda c: [{"key": "impressions_down", "severity": "critical", "title": "App Store impressions are falling", "text": "7-day average is 40% of before.", "action": {"label": "Open Stores", "op": "x"}}]
    monkeypatch.setitem(sys.modules, "cc.watch", fake)
    monkeypatch.setattr("cc.watch", fake, raising=False)
    alerts.tick_end(conn, http=phone.http, now=T0)
    assert "App Store impressions are falling" in texts(phone) and "Open Stores" in texts(phone)
    fake.checks = lambda c: 1 / 0  # a broken check must not silence the rest
    assert alerts.growth_alarms(conn) == []


def test_one_alert_per_key_per_24_hours(conn, phone):
    db.set_setting(conn, "backup.last_at", db.iso(T0 - timedelta(hours=40)))
    alerts.tick_end(conn, http=phone.http, now=T0)
    n = len(phone.sent)
    assert n == 2
    alerts.tick_end(conn, http=phone.http, now=T0 + timedelta(hours=23))
    assert len(phone.sent) == n  # the same key, still within the day
    alerts.tick_end(conn, http=phone.http, now=T0 + timedelta(hours=25))
    assert len(phone.sent) == 2 * n


def test_no_alarm_goes_out_while_the_stop_switch_is_on_for_silence(conn):
    db.set_setting(conn, "stop", "1")
    db.set_setting(conn, "worker.last_beat", db.iso(T0 - timedelta(hours=3)))
    assert alerts.silence_alarms(conn, "tick", T0) == []


def test_unsettled_provisional_spend_is_an_alarm(conn):
    conn.execute("INSERT INTO spend(at,provider,usd,detail) VALUES(?,?,?,?)", (db.iso(T0 - timedelta(hours=3)), "anthropic", 1.0, '{"provisional":true}'))
    assert [a["key"] for a in alerts.spend_alarm(conn, T0)] == ["spend_unsettled"]


def test_the_dead_man_ping_goes_to_the_url_when_set_and_always_into_settings(conn, monkeypatch):
    hits = []
    http = httpx.Client(transport=httpx.MockTransport(lambda r: hits.append(str(r.url)) or httpx.Response(200)))
    assert alerts.ping(conn, "tick", http=http, now=T0) is False and hits == []  # no URL: settings only
    assert db.get_setting(conn, "heartbeat.tick.at") == db.iso(T0)
    monkeypatch.setitem(config.cfg(), "heartbeat_url", "https://hc.example/ping/TOKEN")
    assert alerts.ping(conn, "worker", http=http, now=T0) is True
    assert alerts.ping(conn, "tick", ok=False, http=http, now=T0) is True
    assert hits == ["https://hc.example/ping/TOKEN", "https://hc.example/ping/TOKEN/fail"]
    down = httpx.Client(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(httpx.ConnectError("no route to TOKEN"))))
    assert alerts.ping(conn, "tick", http=down, now=T0) is False and "TOKEN" not in db.get_setting(conn, "heartbeat.error")


def test_the_worker_pings_every_five_minutes_not_every_pass(conn, phone, monkeypatch):
    fresh_backup(conn)
    monkeypatch.setitem(config.cfg(), "heartbeat_url", "https://hc.example/ping/T")
    assert alerts.worker_beat(conn, http=phone.http, now=T0) is not None
    assert alerts.worker_beat(conn, http=phone.http, now=T0 + timedelta(minutes=2)) is None
    assert alerts.worker_beat(conn, http=phone.http, now=T0 + timedelta(minutes=6)) is not None


def test_tick_alerts_runs_the_tick_end_once_per_tick(conn, phone):
    fresh_backup(conn)
    alerts.tick_alerts(conn, "demo", http=phone.http)
    first = db.get_setting(conn, "heartbeat.tick.at")
    assert first and db.get_setting(conn, "tick.last_at")
    db.set_setting(conn, "heartbeat.tick.at", "marker")
    alerts.tick_alerts(conn, "demo", http=phone.http)  # the second app of the same tick
    assert db.get_setting(conn, "heartbeat.tick.at") == "marker"
