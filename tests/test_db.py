from cc import db


def test_metric_upsert_is_idempotent(conn):
    db.upsert_metric(conn, "demo", "2026-12-01", "posthog", "installs", 5)
    db.upsert_metric(conn, "demo", "2026-12-01", "posthog", "installs", 7)
    rows = conn.execute("SELECT value FROM metric_daily").fetchall()
    assert [r["value"] for r in rows] == [7]


def test_init_db_is_idempotent_and_versioned(conn):
    db.init_db(conn)
    assert db.get_setting(conn, "schema_version") == db.SCHEMA_VERSION


def test_fact_validity_windows(conn):
    db.set_fact(conn, "demo", "cpp:MAIN", "keyword", "habit", "2026-11-01T00:00:00Z", "t")
    db.set_fact(conn, "demo", "cpp:MAIN", "keyword", "habit", "2026-11-05T00:00:00Z", "t")  # same value: no-op
    db.set_fact(conn, "demo", "cpp:MAIN", "keyword", "money", "2026-11-10T00:00:00Z", "t")
    assert conn.execute("SELECT COUNT(*) FROM fact").fetchone()[0] == 2
    at = lambda t: db.fact_at(conn, "demo", "cpp:MAIN", "keyword", t)
    assert at("2026-10-31T00:00:00Z") is None
    assert at("2026-11-09T23:59:59Z") == "habit"
    assert at("2026-11-10T00:00:00Z") == "money"
    assert db.fact_at(conn, "demo", "cpp:MAIN", "keyword") == "money"


def test_spend_by_month(conn):
    db.add_spend(conn, "anthropic", 1.5)
    db.add_spend(conn, "anthropic", 0.25)
    db.add_spend(conn, "apify", 9)
    assert db.month_spend(conn, "anthropic") == 1.75
    assert db.month_spend(conn, "anthropic", "1999-01") == 0


def test_parse_iso_takes_the_stored_formats_as_utc():
    from datetime import datetime, timezone
    want = datetime(2026, 12, 7, 1, 2, 3, tzinfo=timezone.utc)
    for s in ("2026-12-07T01:02:03Z", "2026-12-07T01:02:03+00:00", "2026-12-07T01:02:03", "2026-12-07T01:02:03.000Z", "2026-12-07T02:02:03+01:00"):
        d = db.parse_iso(s)
        assert d == want and d.utcoffset().total_seconds() == 0
    assert db.parse_iso(db.iso(want)) == want
    for bad in ("", "nope", None, "2026-13-40T00:00:00Z"):
        try:
            db.parse_iso(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_age_s():
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 12, 7, 1, 0, 0, tzinfo=timezone.utc)
    assert db.age_s("2026-12-07T00:59:00Z", now) == 60.0
    assert db.age_s("2026-12-07T01:00:30Z", now) == -30.0
    assert db.age_s(None, now) is None and db.age_s("", now) is None and db.age_s("garbage", now) is None
    assert 0 <= db.age_s(db.iso(db.utcnow() - timedelta(seconds=5))) < 10
