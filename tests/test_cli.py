import fcntl
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from cc import brain, cli, collect, config, db, jobs, llm, missions, posts, registry, schedule

NOW = datetime(2026, 12, 3, 16, 0, 0, tzinfo=timezone.utc)   # 08:00 in Los Angeles
EARLY = datetime(2026, 12, 3, 10, 0, 0, tzinfo=timezone.utc)  # 02:00 in Los Angeles


WEEKLY_WORK = cli._weekly_work


def hours_ago(h):
    return db.iso(NOW - timedelta(hours=h))


@pytest.fixture
def calls(conn, monkeypatch):
    """Every stage function replaced by one that records its call. Nothing leaves the machine."""
    monkeypatch.setattr(db, "utcnow", lambda: NOW)
    monkeypatch.setattr(registry, "MODULES", ())
    monkeypatch.setattr(cli, "_weekly_work", lambda c, app, ids=None: None)  # the weekly tests below put the real one back
    monkeypatch.setitem(config.cfg(), "heartbeat_url", None)
    for source in cli.config.cfg()["collect_every_hours"]:
        db.set_setting(conn, f"collect.{source}.last_ok", hours_ago(0))  # nothing is due unless a test says so
    log = []
    monkeypatch.setattr(collect, "run", lambda c, app, sources, days: log.append(("collect", app, sources[0], days)) or {sources[0]: {"rows": 1, "error": None}})
    monkeypatch.setattr(posts, "collect_posts", lambda c, app, weeks=8: log.append(("posts", app)) or {"posts": 2, "errors": 0, "missing_secrets": [], "error_samples": []})
    monkeypatch.setattr(missions, "advance", lambda c, mid, today: log.append(("advance", mid, str(today))) or [])
    monkeypatch.setattr(jobs, "run_due", lambda c, **kw: log.append(("jobs", kw)) or [])
    monkeypatch.setattr(brain, "morning", lambda c, app, **kw: log.append(("morning", app, db.get_setting(c, "brain.last_morning"))) or {})
    monkeypatch.setattr(brain, "judge_due", lambda c, app: log.append(("judge", app)) or [])
    monkeypatch.setattr(brain, "brief_md", lambda c, app: f"# {app} brief")
    return log


def tick(dry_run=False):
    cli.tick_cmd(dry_run)


def tick_log():
    path = config.db_path().parent / "logs" / "tick.log"
    return path.read_text() if path.exists() else ""


def running_mission(conn):
    return missions.create(conn, app="demo", lane="reels", title="R", card={"result": "r", "lane": "reels", "why": "w", "cites": ["posthog.installs"], "steps": [{"type": "render"}]}, status="running")


def test_due_when_older_than_the_interval_or_never(conn):
    cfg = config.cfg()["collect_every_hours"]
    assert cli.due_sources(conn, NOW) == dict.fromkeys(cfg, 3)  # never pulled: read the minimum
    for s in cfg:
        db.set_setting(conn, f"collect.{s}.last_ok", db.iso(NOW - timedelta(hours=cfg[s] - 0.5)))
    assert cli.due_sources(conn, NOW) == {}
    db.set_setting(conn, "collect.posthog.last_ok", hours_ago(3))  # exactly its interval
    db.set_setting(conn, "collect.asc.last_ok", hours_ago(11.9))
    assert cli.due_sources(conn, NOW) == {"posthog": 3}


def test_a_machine_that_was_off_reads_further_back(conn):
    for s in config.cfg()["collect_every_hours"]:
        db.set_setting(conn, f"collect.{s}.last_ok", hours_ago(1))
    db.set_setting(conn, "collect.asc.last_ok", hours_ago(24 * 10 + 5))   # 10 whole days -> 12
    db.set_setting(conn, "collect.revenuecat.last_ok", hours_ago(7))      # due, but under a day -> the minimum of 3
    assert cli.due_sources(conn, NOW) == {"asc": 12, "revenuecat": 3}


def test_tick_pulls_only_what_is_due_and_records_posts_itself(conn, calls):
    db.set_setting(conn, "collect.revenuecat.last_ok", hours_ago(30))
    db.set_setting(conn, "collect.posts.last_ok", hours_ago(7))
    tick()
    assert ("collect", "demo", "revenuecat", 3) in calls and ("posts", "demo") in calls
    assert [c for c in calls if c[0] == "collect"] == [("collect", "demo", "revenuecat", 3)]
    assert db.get_setting(conn, "collect.posts.last_ok") == db.iso(NOW)


def test_tick_advances_running_missions_and_runs_due_jobs(conn, calls):
    mid = running_mission(conn)
    tick()
    assert ("advance", mid, "2026-12-03") in calls and ("jobs", {}) in calls
    assert [c[0] for c in calls].index("advance") < [c[0] for c in calls].index("jobs") < [c[0] for c in calls].index("morning")


def test_one_failing_stage_never_stops_the_next(conn, calls, monkeypatch):
    db.set_setting(conn, "collect.revenuecat.last_ok", hours_ago(30))
    db.set_setting(conn, "collect.posthog.last_ok", hours_ago(30))
    secret = config.secret("ANTHROPIC_API_KEY")
    mid = running_mission(conn)

    def boom(*a, **k):
        raise RuntimeError(f"failed with key {secret}")

    monkeypatch.setattr(collect, "run", lambda c, app, sources, days: boom() if sources[0] == "revenuecat" else {sources[0]: {"rows": 1, "error": None}})
    monkeypatch.setattr(missions, "advance", boom)
    monkeypatch.setattr(jobs, "run_due", boom)
    monkeypatch.setattr(brain, "morning", boom)
    tick()
    assert [c[0] for c in calls] == ["judge"]  # morning failed, then judge_due still ran
    log = tick_log()
    for stage in ("[collect demo revenuecat]", f"[mission {mid}]", "[jobs]", "[brain demo morning]"):
        assert stage in log, stage
    assert secret not in log and "[REDACTED]" in log
    assert (config.db_path().parent / "today.md").read_text() == "# demo brief\n"  # the last stage still ran


def test_a_source_that_reports_an_error_is_logged(conn, calls, monkeypatch):
    db.set_setting(conn, "collect.asc.last_ok", hours_ago(30))
    monkeypatch.setattr(collect, "run", lambda c, app, sources, days: {sources[0]: {"rows": 0, "error": "HTTPStatusError: 500"}})
    tick()
    assert "[collect demo asc] HTTPStatusError: 500" in tick_log()


def test_two_ticks_never_overlap(conn, calls):
    with (config.db_path().parent / "tick.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        tick()
    assert calls == [] and not (config.db_path().parent / "today.md").exists()
    tick()  # the lock was released when the first holder let go
    assert calls and (config.db_path().parent / "today.md").exists()


def test_the_morning_round_runs_once_a_local_day(conn, calls, monkeypatch):
    tick()
    assert ("morning", "demo", "2026-12-03") in calls  # the date was recorded before the call
    tick()
    assert [c for c in calls if c[0] == "morning"] == [("morning", "demo", "2026-12-03")]
    monkeypatch.setattr(db, "utcnow", lambda: NOW + timedelta(days=1))
    tick()
    assert len([c for c in calls if c[0] == "morning"]) == 2


def test_no_morning_round_before_brain_hour(conn, calls, monkeypatch):
    monkeypatch.setattr(db, "utcnow", lambda: EARLY)
    tick()
    assert not [c for c in calls if c[0] in ("morning", "judge")] and db.get_setting(conn, "brain.last_morning") is None


def test_a_crash_in_the_morning_round_cannot_repeat_the_paid_calls_today(conn, calls, monkeypatch):
    monkeypatch.setattr(brain, "morning", lambda c, app, **kw: (_ for _ in ()).throw(ValueError("x")))
    tick()
    tick()
    assert db.get_setting(conn, "brain.last_morning") == "2026-12-03" and [c for c in calls if c[0] == "judge"] == [("judge", "demo")]


@pytest.mark.parametrize("exc, words", [(llm.CapExceeded(), "budget is used up"), (llm.Stopped(), "stop switch"), (llm.PromptUnavailable(), "prompt could not be loaded")])
def test_model_stops_are_logged_plainly(conn, calls, monkeypatch, exc, words):
    monkeypatch.setattr(brain, "morning", lambda c, app, **kw: (_ for _ in ()).throw(exc))
    tick()
    assert words in tick_log() and "Traceback" not in tick_log()


def test_stop_switch_writes_today_and_nothing_else(conn, calls):
    db.set_setting(conn, "stop", "1")
    running_mission(conn)
    for source in config.cfg()["collect_every_hours"]:
        db.set_setting(conn, f"collect.{source}.last_ok", hours_ago(99))
    tick()
    assert calls == [] and (config.db_path().parent / "today.md").read_text() == "# demo brief\n"


def test_dry_run_changes_and_calls_nothing(conn, calls, capsys):
    db.set_setting(conn, "collect.asc.last_ok", hours_ago(30))
    running_mission(conn)
    assert {"market_item", "market_pattern", "market_event", "search_page", "search_answer", "search_event", "rule"} <= set(cli.TABLES)
    before = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in cli.TABLES}
    tick(dry_run=True)
    out = capsys.readouterr().out
    assert "nothing is written or called" in out and "would collect asc (3 days)" in out and "would advance 1 running mission(s)" in out
    assert "brain.morning" in out and "market.run" in out and "today.md: would be written" in out
    assert [c[0] for c in calls] == ["jobs"] and calls[0][1] == {"dry_run": True}  # the one read-only look at the queue
    assert before == {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in cli.TABLES}
    root = config.db_path().parent
    assert not (root / "logs").exists() and not (root / "tick.lock").exists() and not (root / "today.md").exists()


def test_dry_run_with_the_stop_switch_on(conn, calls, capsys):
    db.set_setting(conn, "stop", "1")
    tick(dry_run=True)
    assert "stop switch is ON" in capsys.readouterr().out and calls == []


def test_heartbeat_failure_is_logged_without_the_url(conn, calls, monkeypatch):
    monkeypatch.setitem(config.cfg(), "heartbeat_url", "https://hc.example/ping/SECRETTOKEN")
    monkeypatch.setattr(httpx, "get", lambda url, timeout: (_ for _ in ()).throw(httpx.ConnectError(f"cannot reach {url}")))
    tick()
    assert (db.get_setting(conn, "heartbeat.error") or "").startswith("ConnectError") and "SECRETTOKEN" not in tick_log()  # alerts.ping ends the tick


def test_handler_modules_missing_are_ignored_and_broken_ones_are_logged(conn, calls, monkeypatch):
    monkeypatch.setattr(registry, "MODULES", ("cc.not_built_yet",))
    tick()
    assert tick_log() == ""
    (config.ROOT / "cc" / "_broken_for_test.py").write_text("import not_a_real_module_xyz\n")
    try:
        monkeypatch.setattr(registry, "MODULES", ("cc._broken_for_test",))
        tick()
    finally:
        (config.ROOT / "cc" / "_broken_for_test.py").unlink()
    assert "[handlers] cc._broken_for_test: ModuleNotFoundError" in tick_log()


def test_stop_command_flips_the_switch(conn, capsys):
    cli.main(["stop", "on"])
    assert db.get_setting(conn, "stop") == "1" and "ON" in capsys.readouterr().out
    cli.main(["stop", "off"])
    assert db.get_setting(conn, "stop") == "0"


def test_collect_command_passes_app_days_and_source(conn, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(collect, "run", lambda c, app, sources, days: seen.append((app, sources, days)) or {"asc": {"rows": 2, "error": "boom"}})
    assert cli.main(["collect", "--app", "demo", "--days", "9", "--source", "asc"]) == 1
    assert seen == [("demo", ["asc"], 9)] and json.loads(capsys.readouterr().out)["demo"]["asc"]["rows"] == 2
    with pytest.raises(SystemExit):
        cli.main(["collect", "--app", "nope"])


def test_brain_judge_and_dry_run_cannot_be_combined(conn):
    with pytest.raises(SystemExit):
        cli.main(["brain", "--judge", "--dry-run"])


# ---- weekly work ----------------------------------------------------------------------------------------------------

def la(y, m, d, h):
    from zoneinfo import ZoneInfo
    return datetime(y, m, d, h, tzinfo=ZoneInfo("America/Los_Angeles"))


def weekly_due(conn, local):
    """This week's id when the weekly work is due at `local`, else None (the schedule's answer, as the tick reads it)."""
    return schedule.period_id({"kind": "weekly"}, local) if schedule.due(conn, "reels.score_tags", local) else None


def test_weekly_is_due_from_the_day_and_hour_once_per_week(conn):
    assert weekly_due(conn, la(2026, 11, 30, 6)) is None                      # Monday, before 07:00
    assert weekly_due(conn, la(2026, 11, 29, 20)) == "2026-W48"               # Sunday: still the week before
    assert weekly_due(conn, la(2026, 11, 30, 7)) == "2026-W49"
    assert weekly_due(conn, la(2026, 12, 3, 8)) == "2026-W49"                 # a machine that slept on Monday catches up
    db.set_setting(conn, "weekly.last_week", "2026-W49")
    assert weekly_due(conn, la(2026, 12, 3, 8)) is None
    assert weekly_due(conn, la(2026, 12, 7, 7)) == "2026-W50"


@pytest.fixture
def weekly(conn, calls, monkeypatch):
    from cc import ads, reels
    log = []
    monkeypatch.setattr(cli, "_weekly_work", WEEKLY_WORK)
    monkeypatch.setattr(reels, "score_tags", lambda c, app: log.append(("score_tags", app)) or {})
    monkeypatch.setattr(ads, "stage_winners", lambda c, app: log.append(("stage_winners", app)) or [])
    monkeypatch.setattr(cli, "_start_system_mission", lambda c, app, template, title, why: log.append((template, app)))
    return log


def test_the_weekly_work_runs_once_and_the_guard_is_written_before_it(conn, weekly, monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "_weekly_work", lambda c, app, ids=None: seen.append((app, db.get_setting(c, "weekly.last_week"))))
    tick()
    tick()
    assert seen == [("demo", "2026-W49")]


def test_each_piece_of_the_weekly_work_is_isolated(conn, weekly, monkeypatch):
    from cc import ads, reels
    monkeypatch.setattr(reels, "score_tags", lambda c, app: 1 / 0)
    monkeypatch.setattr(ads, "stage_winners", lambda c, app: (_ for _ in ()).throw(ValueError("no ads")))
    tick()
    assert weekly == [("retro.weekly", "demo"), ("scout.weekly", "demo")]
    assert "[weekly demo score_tags] ZeroDivisionError" in tick_log() and "[weekly demo stage_winners] ValueError: no ads" in tick_log()


def test_weekly_work_scores_tags_and_stages_ads_then_starts_both_system_missions(conn, weekly):
    tick()
    assert weekly == [("score_tags", "demo"), ("stage_winners", "demo"), ("retro.weekly", "demo"), ("scout.weekly", "demo")]


def test_serve_reload_passes_an_import_string(monkeypatch):
    import uvicorn
    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: seen.update(args=a, kw=k))
    cli.serve_cmd(reload=True)
    assert seen["args"] == ("cc.web:create_app",) and seen["kw"]["factory"] is True and seen["kw"]["reload"] is True
    assert seen["kw"]["reload_dirs"] == [str(config.ROOT / "cc")]


def test_restart_kicks_a_loaded_job_and_explains_when_it_is_not(monkeypatch, capsys):
    calls = []

    def run(cmd, capture_output=True, text=True):
        calls.append(cmd)
        if cmd[1] == "print":
            return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
    monkeypatch.setattr(cli.subprocess, "run", run)
    cli.restart_cmd()
    assert calls[0][:2] == ["launchctl", "print"] and calls[1][:3] == ["launchctl", "kickstart", "-k"]
    assert "restarted" in capsys.readouterr().out

    def missing(cmd, capture_output=True, text=True):
        return type("R", (), {"returncode": 1, "stdout": "", "stderr": "not found"})()
    monkeypatch.setattr(cli.subprocess, "run", missing)
    cli.restart_cmd()
    out = capsys.readouterr().out
    assert "not loaded" in out and "cc serve" in out


def test_the_system_missions_start_by_standing_rule_and_are_not_repeated_while_locked(conn, calls, monkeypatch):
    from cc import system  # noqa: F401  (registers the templates)
    cli._start_system_mission(conn, "demo", "retro.weekly", "Weekly review of the system", "why")
    cli._start_system_mission(conn, "demo", "retro.weekly", "Weekly review of the system", "why")  # lock still held
    rows = conn.execute("SELECT status, critic FROM mission WHERE lane='system'").fetchall()
    assert len(rows) == 1 and rows[0]["status"] == "running" and "standing rule" in rows[0]["critic"]


def test_targets_set_writes_one_current_fact_per_band_and_list_shows_it(conn, capsys, monkeypatch):
    monkeypatch.setattr(db, "connect", lambda: conn)
    cli.main(["targets", "list", "--app", "demo"])
    assert json.loads(capsys.readouterr().out) == {"demo": []}
    cli.main(["targets", "set", "--app", "demo", "--metric", "watch_ratio", "--max-s", "30", "--value", "0.7", "--source", "a source"])
    out = json.loads(capsys.readouterr().out)["demo"]
    assert [(t["metric"], t["max_s"], t["value"], t["source"]) for t in out] == [("watch_ratio", 30, 0.7, "a source")]
    with pytest.raises(SystemExit, match="needs --metric"):
        cli.main(["targets", "set", "--app", "demo", "--metric", "watch_ratio"])


def test_tick_starts_cards_waiting_for_a_slot_when_the_worker_is_off(conn, calls, monkeypatch):
    from cc import missions
    monkeypatch.setitem(config.cfg()["limits"], "running_missions", 1)
    seen = []
    monkeypatch.setattr(missions, "resume_waiting", lambda c: seen.append(1) or [])
    tick()
    assert seen == [1]
    seen.clear()
    db.set_setting(conn, "worker.heartbeat", db.iso())  # the worker is on: it does this itself
    tick()
    assert seen == []
