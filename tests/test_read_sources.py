"""A4: every Read-today source has a state. A missing key is named. Its value is never returned."""
import json
from datetime import datetime, timezone

from cc import config, db, read_sources
from cc.engine.spec import allocate, check_spec


def test_a_missing_key_is_named_and_its_value_is_never_returned(conn, monkeypatch):
    monkeypatch.setattr(config, "secret_or_none", lambda name: "super-secret-value" if name == "REVENUECAT_API_KEY" else None)
    db.set_setting(conn, "collect.revenuecat.last_ok", "2026-12-09T12:00:00Z")
    db.upsert_metric(conn, "demo", "2026-12-09", "revenuecat", "payers", 4)
    now = datetime(2026, 12, 9, 13, tzinfo=timezone.utc)
    body = read_sources.view(conn, "demo", now)
    text = json.dumps(body)
    assert "super-secret-value" not in text
    by = {row["slug"]: row for row in body["sources"]}
    assert by["revenuecat"]["state"] == "live" and by["revenuecat"]["missing_key"] is None
    assert by["apollo"]["state"] == "missing" and by["apollo"]["missing_key"] == "APOLLO_API_KEY"
    assert by["stripe"]["state"] == "idle"
    assert set(by) == {row[0] for row in read_sources.READ_TODAY}


def test_a_source_past_twice_its_interval_is_stale(conn, monkeypatch):
    monkeypatch.setattr(config, "secret_or_none", lambda name: "x")
    db.set_setting(conn, "collect.revenuecat.last_ok", "2026-12-01T00:00:00Z")
    row = next(r for r in read_sources.view(conn, "demo", datetime(2026, 12, 9, tzinfo=timezone.utc))["sources"] if r["slug"] == "revenuecat")
    assert row["state"] == "stale" and row["age_hours"] > 12


def test_a_flow_spec_and_the_allocation_prior():
    check_spec({"schema_version": 1, "shape": "watch", "stages": ["collect", "learn"]})
    try:
        check_spec({"schema_version": 1, "shape": "other", "stages": ["collect"]})
    except ValueError:
        pass
    else:
        raise AssertionError("a bad shape was accepted")
    early = allocate([{"id": "a", "posts": 3, "successes": 1}])
    assert early["mode"] == "fixed" and early["control"] == 0.2
    later = allocate([{"id": "a", "posts": 10, "successes": 8}, {"id": "b", "posts": 10, "successes": 2}])
    assert later["mode"] == "prior" and later["variants"]["a"] > later["variants"]["b"]


def test_a_source_without_a_fetch_stamp_is_dated_by_what_it_stored(conn, monkeypatch):
    """The store, market and search reads keep no collect.*.last_ok: their newest stored row dates them. Gmail, Linear and repos are read on demand."""
    monkeypatch.setattr(config, "secret_or_none", lambda name: "x")
    conn.execute("INSERT INTO store_snapshot(app, store, kind, key, value, source, fetched_at) VALUES('demo','ios','listing','title','x','public','2026-12-09T10:00:00Z')")
    by = {r["slug"]: r for r in read_sources.view(conn, "demo", datetime(2026, 12, 9, 13, tzinfo=timezone.utc))["sources"]}
    assert by["itunes-public"]["state"] == "live" and by["itunes-public"]["last_fetch"] == "2026-12-09T10:00:00Z"
    assert by["play-api"]["state"] == "missing"
    assert by["gmail"]["state"] == "idle" and by["linear"]["state"] == "idle"

