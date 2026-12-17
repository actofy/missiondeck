"""A free scheduled read is marked done only after it succeeds (REVIEW R14)."""
from datetime import datetime, timedelta, timezone

from cc import cli, config, db, market, schedule, stores


def _setup(monkeypatch, results):
    calls = []
    monkeypatch.setattr(stores, "configured", lambda app: True)
    monkeypatch.setattr(market, "configured", lambda app: False)
    monkeypatch.setattr(cli.search, "configured", lambda app: False)
    monkeypatch.setattr(cli.outreach, "configured", lambda app: False)
    monkeypatch.setattr(config, "apps", lambda: ["demo"])

    def refresh(app, sync=False):
        calls.append(app)
        r = results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(stores, "start_refresh", refresh)
    return calls


def test_a_failed_free_read_is_not_marked_and_is_retried_once_after_30_minutes(conn, monkeypatch):
    calls = _setup(monkeypatch, [{"ok": False, "state": "stopped"}, {"ok": False, "state": "stopped"}])
    now = datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc)
    assert schedule.due(conn, "stores.refresh", now)
    cli._scheduled_runs(conn, now)
    assert calls == ["demo"] and schedule.due(conn, "stores.refresh", now)        # failed: not marked, still due
    cli._scheduled_runs(conn, now + timedelta(minutes=15))
    assert calls == ["demo"]                                                       # the retry is not due yet
    cli._scheduled_runs(conn, now + timedelta(minutes=31))
    assert calls == ["demo", "demo"] and not schedule.due(conn, "stores.refresh", now + timedelta(minutes=32))  # failed twice: given up for this period


def test_a_successful_free_read_is_marked_and_a_raise_counts_as_a_failure(conn, monkeypatch):
    calls = _setup(monkeypatch, [RuntimeError("down"), {"ok": True, "state": "done"}])
    now = datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc)
    cli._scheduled_runs(conn, now)
    assert schedule.due(conn, "stores.refresh", now)
    cli._scheduled_runs(conn, now + timedelta(minutes=31))
    assert len(calls) == 2 and not schedule.due(conn, "stores.refresh", now + timedelta(minutes=32))
