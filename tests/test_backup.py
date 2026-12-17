import sqlite3
from datetime import datetime, timedelta, timezone

from cc import backup, cli, config, db, schedule


def when(day=1, hour=3):
    return datetime(2026, 12, day, hour, 0, tzinfo=timezone.utc)


def test_a_copy_is_whole_and_checked(conn, tmp_path):
    db.set_setting(conn, "k", "v")
    p = backup.copy_db(conn, tmp_path / "copy.sqlite")
    c = sqlite3.connect(p)
    assert c.execute("SELECT value FROM setting WHERE key='k'").fetchone()[0] == "v" and c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert not list(tmp_path.glob("*.part"))


def test_run_writes_both_folders_and_records_the_time(conn, tmp_path):
    r = backup.run(conn, when())
    assert len(r["ok"]) == 2 and not r["failed"]
    for d in ("backup-a", "backup-b"):
        assert [p.name for p in (tmp_path / d).iterdir()] == ["cc-2026-12-01T0300Z.sqlite"]
    assert db.get_setting(conn, "backup.last_at") == "2026-12-01T03:00:00Z" and db.get_setting(conn, "backup.last_error") == ""
    assert backup.age_hours(conn, when(2, 3)) == 24


def test_it_keeps_the_newest_fourteen_and_touches_nothing_else(conn, tmp_path):
    for i in range(20):
        backup.run(conn, when(1) + timedelta(days=i))
    names = sorted(p.name for p in (tmp_path / "backup-a").iterdir())
    assert len(names) == 14 and names[0] == "cc-2026-12-07T0300Z.sqlite" and names[-1] == "cc-2026-12-20T0300Z.sqlite"
    (tmp_path / "backup-a" / "notes.txt").write_text("mine")
    backup.run(conn, when(21))
    assert (tmp_path / "backup-a" / "notes.txt").read_text() == "mine"


def test_one_folder_failing_is_recorded_and_the_other_still_works(conn, tmp_path, monkeypatch):
    cfg = config.cfg()
    monkeypatch.setitem(cfg, "backup", {"dirs": [str(tmp_path / "no" / "such" / "drive"), str(tmp_path / "ok")], "keep": 14})
    r = backup.run(conn, when())
    assert len(r["ok"]) == 1 and len(r["failed"]) == 1
    assert db.get_setting(conn, "backup.last_at") and "no/such/drive" in db.get_setting(conn, "backup.last_error")
    assert not (tmp_path / "no").exists()  # a missing mount point is never created


def test_every_folder_failing_keeps_the_old_time_and_says_why(conn, tmp_path, monkeypatch):
    backup.run(conn, when(1))
    monkeypatch.setitem(config.cfg(), "backup", {"dirs": [str(tmp_path / "x" / "y")], "keep": 14})
    r = backup.run(conn, when(5))
    assert not r["ok"] and db.get_setting(conn, "backup.last_at") == "2026-12-01T03:00:00Z" and db.get_setting(conn, "backup.last_error")


def test_the_daily_entry_is_on_runs_once_a_day_and_ignores_the_stop_switch(conn, tmp_path):
    st = schedule.get(conn, "backup.daily")
    assert st["enabled"] and st["every"] == {"kind": "daily", "hour": 3}
    local_3am = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)  # 04:00 in Los Angeles
    db.set_setting(conn, "stop", "1")
    cli._backup_if_due(conn, local_3am)
    assert len(list((tmp_path / "backup-a").iterdir())) == 1
    cli._backup_if_due(conn, local_3am + timedelta(hours=1))
    assert len(list((tmp_path / "backup-a").iterdir())) == 1  # not twice the same day
    v = schedule.job_view(conn, "demo", schedule.find("backup.daily"), local_3am)
    assert v["last_result"] == "Copied and checked." and v["last_run"]
    assert not v["uses_model"]


def test_the_tick_backs_up_even_with_the_stop_switch_on(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_write_today", lambda c: None)
    db.set_setting(conn, "stop", "1")
    cli._run_tick(conn, datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc))
    assert db.get_setting(conn, "backup.last_at")


def test_the_dead_man_ping_is_the_last_thing_a_tick_does_and_a_stuck_tick_is_stopped(conn, monkeypatch, tmp_path):
    import os
    import signal
    order = []
    monkeypatch.setitem(config.cfg(), "heartbeat_url", "http://x.invalid/ping")
    monkeypatch.setattr(cli.httpx, "get", lambda *a, **k: order.append("ping"))
    monkeypatch.setattr(cli, "due_sources", lambda *a: {})
    monkeypatch.setattr(cli, "_scheduled_runs", lambda *a: order.append("runs"))
    monkeypatch.setattr(cli, "_write_today", lambda *a: order.append("today"))
    monkeypatch.setattr(cli.registry, "load", lambda *a: {})
    cli._run_tick(conn, db.utcnow())
    assert order[-1] == "ping" and order.index("today") < order.index("ping")
    killed = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append((pid, sig)))
    with cli._tick_lock() as held:
        assert held
        text = (cli._data_dir() / "tick.lock").read_text().split()
        assert text[0] == str(os.getpid())
        (cli._data_dir() / "tick.lock").write_text(f"{os.getpid()} {int(__import__('time').time()) - 100 * 60}\n")
        import fcntl
        with open(cli._data_dir() / "tick.lock", "a+") as g:  # a second opener is a second process as far as flock is concerned
            with cli._tick_lock() as second:
                assert second is False
    assert killed and killed[0][1] == signal.SIGTERM


def test_a_folder_whose_copy_hangs_cannot_hold_the_run(conn, tmp_path, monkeypatch):
    import time
    fake = tmp_path / "slowcp"
    fake.write_text("#!/bin/sh\nsleep 30\n")
    fake.chmod(0o755)
    hung = tmp_path / "icloudish"
    hung.mkdir()
    monkeypatch.setattr(backup, "COPIER", str(fake))
    monkeypatch.setitem(config.cfg(), "backup", {"dirs": [str(tmp_path / "local"), str(hung)], "keep": 14, "copy_timeout_s": 1})
    t0 = time.time()
    r = backup.run(conn, when())
    assert time.time() - t0 < 6
    assert len(r["ok"]) == 1 and str(hung) in r["failed"] and "did not answer within 1 s" in r["failed"][str(hung)]
    assert db.get_setting(conn, "backup.last_at") and str(hung) in db.get_setting(conn, "backup.last_error")
    assert not list(hung.glob("*.part"))


def test_with_no_local_folder_it_still_copies_through_a_child(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "ICLOUD", tmp_path)
    monkeypatch.setitem(config.cfg(), "backup", {"dirs": [str(tmp_path / "one")], "keep": 14})
    (tmp_path / "one").mkdir()
    r = backup.run(conn, when())
    assert len(r["ok"]) == 1 and [p.name for p in (tmp_path / "one").iterdir()] == ["cc-2026-12-01T0300Z.sqlite"]
