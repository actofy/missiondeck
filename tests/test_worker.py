import fcntl

from cc import cli, db, jobs, missions, phase, worker


def approved_mission(conn, step="w_ok"):
    card = {"result": "r", "lane": "reels", "why": "w", "steps": [{"type": step}]}
    mid = missions.create(conn, app="demo", lane="reels", title="t", card=card)
    missions.decide(conn, mid, "yes", missions.card_sig(card))
    missions.start(conn, mid)
    return mid


def test_loop_beats_and_runs_one_job_at_a_time(conn):
    jobs.handler("w_ok", gated=True)(lambda ctx: {"n": 1})
    mid = approved_mission(conn)
    jobs.enqueue(conn, "w_ok", {}, app="demo", mission_id=mid, idem_key="second")
    done = worker.loop_once(conn)
    assert len(done) == 1 and done[0]["status"] == "done"
    assert db.get_setting(conn, "worker.heartbeat") and db.get_setting(conn, "worker.job") == ""
    assert len(worker.loop_once(conn)) == 1


def test_stop_switch_beats_but_runs_nothing(conn):
    jobs.handler("w_ok", gated=True)(lambda ctx: {})
    approved_mission(conn)
    db.set_setting(conn, "stop", "1")
    assert worker.loop_once(conn) == []
    assert db.get_setting(conn, "worker.heartbeat")
    assert conn.execute("SELECT status FROM job").fetchone()[0] == "queued"


def test_tick_skips_jobs_while_the_worker_is_on(conn, monkeypatch):
    ran = []
    jobs.handler("w_ok", gated=True)(lambda ctx: ran.append(1))
    approved_mission(conn)
    monkeypatch.setattr(cli, "due_sources", lambda *a: {})
    monkeypatch.setattr(cli, "_scheduled_runs", lambda *a: None)
    monkeypatch.setattr(cli, "_write_today", lambda *a: None)
    monkeypatch.setattr(cli.registry, "load", lambda *a: None)
    monkeypatch.setattr(cli.schedule, "due", lambda *a: False)
    monkeypatch.setattr(cli.config, "apps", lambda: {})
    db.set_setting(conn, "worker.heartbeat", db.iso())
    cli._run_tick(conn, db.utcnow())
    assert ran == []
    db.set_setting(conn, "worker.heartbeat", "")
    cli._run_tick(conn, db.utcnow())
    assert ran == [1]


def test_second_worker_does_not_start(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_data_dir", lambda: tmp_path)
    with (tmp_path / "worker.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        worker.run()
    assert "another worker" in capsys.readouterr().out


def test_long_job_in_the_worker_keeps_the_worker_beat_fresh(conn, monkeypatch):
    """A job that outlasts the tick's 30 s window must not make the worker look off."""
    import time
    monkeypatch.setattr(jobs, "BEAT_EVERY", 0.05)
    monkeypatch.setattr(jobs, "WHO", "worker")
    seen = []

    def slow(ctx):
        db.set_setting(ctx.conn, "worker.heartbeat", "2000-01-01T00:00:00Z")  # as if the loop beat long ago
        time.sleep(0.4)
        seen.append(db.get_setting(ctx.conn, "worker.heartbeat"))

    jobs.handler("w_slow", gated=True)(slow)
    approved_mission(conn, "w_slow")
    jobs.run_due(conn)
    assert seen and seen[0] > "2001"
    assert phase.worker_state(conn)["on"] is True
