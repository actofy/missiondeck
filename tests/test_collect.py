import json
from pathlib import Path

import httpx
import pytest

from cc import collect, config, db

FIX = Path(__file__).parent / "fixtures" / "data"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setitem(config.cfg(), "extra_env_files", [])
    monkeypatch.setattr(config, "secret", lambda name: "100001" if name == "POSTHOG_PROJECT_ID" else "test-" + name.lower())


def metrics(conn, source):
    rows = conn.execute("SELECT day, metric, dim, value FROM metric_daily WHERE source=?", (source,)).fetchall()
    return {(r["day"], r["metric"], r["dim"]): r["value"] for r in rows}


def count(conn):
    return conn.execute("SELECT COUNT(*) FROM metric_daily").fetchone()[0]


def test_revenuecat_maps_overview_names(conn, monkeypatch):
    fix = json.loads((FIX / "revenuecat_overview.json").read_text())
    seen = []
    monkeypatch.setattr(collect, "get", lambda url, headers=None: seen.append((url, headers)) or fix)
    assert collect.revenuecat(conn, "demo", 3) == 6
    today = collect._today().isoformat()
    m = metrics(conn, "revenuecat")
    assert m[(today, "payers", "")] == 3 and m[(today, "trials", "")] == 2 and m[(today, "mrr", "")] == 17.24
    assert m[(today, "revenue_28d", "")] == 20.5 and (today, "churn", "") not in m
    assert seen[0][1]["Authorization"] == "Bearer test-revenuecat_api_key"


def fake_posthog(today):
    d = lambda n: (today - collect.timedelta(days=n)).isoformat()  # noqa: E731

    def post(url, body, headers=None):
        sql = body["query"]["query"]
        assert sql.endswith("LIMIT 10000") and "COHORT 100001" in sql and "production" in sql
        if "uniqExactIf" in sql:
            assert "release_channel" not in sql and "rc_trial_converted_event" in sql
            assert "sandbox" in sql and "properties.revenue" in sql
            rows = [[d(1), 5, 1, 4, 6, 2]]
        elif "arrayExists" in sql:
            rows = [[d(5), 10, 3]]
        elif "'ios'" in sql:
            rows = [[d(1), "ios", "google", 2], [d(1), "android", "unknown", 1]]
        else:
            rows = [[d(1), "installs", 3], [d(1), "trial_starts", 1], [d(400), "installs", 9], [d(1), "", 5]]
        return {"results": rows}
    return post


def test_posthog_rows_dims_and_idempotency(conn, monkeypatch):
    today = collect._today()
    monkeypatch.setattr(collect, "post", fake_posthog(today))
    n = collect.posthog(conn, "demo", 3)
    m = metrics(conn, "posthog")
    day = (today - collect.timedelta(days=1)).isoformat()
    assert m[(day, "installs", "")] == 3 and m[(day, "trial_starts", "")] == 1
    assert m[(day, "first_purchases", "")] == 5 and m[(day, "trial_conversions", "")] == 2
    assert m[(day, "first_purchases_unverified_environment", "")] == 4 and m[(day, "billing_trial_starts", "")] == 6
    assert m[(day, "installs", "platform:ios")] == 2 and m[(day, "installs", "source:google")] == 2
    assert m[((today - collect.timedelta(days=5)).isoformat(), "day2_returned", "")] == 3
    assert m[(today.isoformat(), "opens", "")] == 0          # quiet days are zeros, not gaps
    assert not any(k[0] < (today - collect.timedelta(days=2)).isoformat() and k[1] == "installs" for k in m)
    before = count(conn)
    assert collect.posthog(conn, "demo", 3) == n and count(conn) == before


def test_ref_class():
    assert [collect.ref_class(x) for x in ("", "$direct", "www.google.com", "chatgpt.com", "gemini.google.com", "l.instagram.com", "example.org")] == \
        ["direct", "direct", "search", "ai", "ai", "social", "other"]


def test_posthog_web_splits_referrers_and_reports_missing_events(conn, monkeypatch):
    day = collect._today().isoformat()
    rows = [[day, "$pageview", "chatgpt.com", 2], [day, "$pageview", "", 5], [day, "watch_page_view", "", 4]]
    monkeypatch.setattr(collect, "post", lambda url, body, headers=None: {"results": rows})
    collect.posthog_web(conn, "demo", 2)
    m = metrics(conn, "posthog_web")
    assert m[(day, "pageviews", "ref:ai")] == 2 and m[(day, "pageviews", "ref:direct")] == 5 and m[(day, "pageviews", "")] == 7
    assert m[(day, "watch_page_view", "")] == 4
    monkeypatch.setattr(collect, "post", lambda url, body, headers=None: {"results": [] if "$pageview" in body["query"]["query"] else [[0]]})
    with pytest.raises(RuntimeError, match="no web events"):
        collect.posthog_web(conn, "demo", 2)


def test_parse_appleads_per_group_and_total():
    rows = collect.parse_appleads(json.loads((FIX / "appleads_snapshot.json").read_text()))
    assert rows[("2026-11-16", "impressions", "adgroup:11")] == 100
    assert rows[("2026-11-16", "spend", "")] == 4.75 and rows[("2026-11-16", "installs", "")] == 2
    assert not any(k[2] == "adgroup:21" for k in rows)


def test_parse_asc_newest_file_wins_per_day_and_splits_pages():
    files = [FIX / "discovery_2026-11-02.tsv", FIX / "discovery_2026-11-03.tsv"]
    rows = collect.parse_asc(files, "discovery")
    assert rows[("2026-11-01", "store_impressions", "")] == 12      # the later file restates 11-01
    assert rows[("2026-11-01", "store_impressions", "page:Visual Learning")] == 12
    assert ("2026-11-01", "page_views", "") not in rows
    assert rows[("2026-11-02", "taps", "")] == 2
    down = collect.parse_asc([FIX / "downloads_2026-11-02.tsv"], "downloads")
    assert down == {("2026-11-01", "downloads", ""): 3}  # "No page" is not a product page


def test_parse_asc_keeps_custom_page_views_and_first_downloads(tmp_path):
    discovery = tmp_path / "discovery.tsv"
    discovery.write_text("Date\tEvent\tPage Title\tCounts\n2026-12-01\tPage view\tCPP-STOIC · Philosophy & Stoicism\t4\n"
                         "2026-12-01\tPage view\tDefault product page\t9\n2026-12-01\tImpression\tCPP-STOIC · Philosophy & Stoicism\t20\n")
    downloads = tmp_path / "downloads.tsv"
    downloads.write_text("Date\tDownload Type\tPage Title\tCounts\n2026-12-01\tFirst-time download\tCPP-STOIC · Philosophy & Stoicism\t2\n"
                         "2026-12-01\tFirst-time download\tNo page\t8\n2026-12-01\tAuto-update\tCPP-STOIC · Philosophy & Stoicism\t5\n")
    rows = collect.parse_asc([discovery], "discovery")
    assert rows[("2026-12-01", "page_views", "page:CPP-STOIC · Philosophy & Stoicism")] == 4
    assert rows[("2026-12-01", "page_views", "page:Default product page")] == 9
    assert rows[("2026-12-01", "store_impressions", "page:CPP-STOIC · Philosophy & Stoicism")] == 20
    down = collect.parse_asc([downloads], "downloads")
    assert down[("2026-12-01", "downloads", "")] == 10  # the total keeps every first-time download, including ones with no page
    assert down[("2026-12-01", "downloads", "page:CPP-STOIC · Philosophy & Stoicism")] == 2
    assert not any("No page" in k[2] for k in down)


def test_competitors_store_dated_facts_and_a_change_closes_the_old_one(conn, monkeypatch):
    monkeypatch.setattr(config, "apps", lambda: {"demo": {"competitors": ["568839295"]}})
    body = {"results": [{"trackId": 568839295, "trackName": "Blinkist", "version": "1.0", "userRatingCount": 10,
                         "screenshotUrls": ["a", "b"]}]}

    def lookup(conn, app, days, http=None):
        return collect.competitors(conn, app, days, http=httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=body))))
    assert lookup(conn, "demo", 1) == 4
    assert db.fact_at(conn, "demo", "competitor:568839295", "rating_count") == 10
    assert db.fact_at(conn, "demo", "competitor:568839295", "screenshot_count") == 2
    body["results"][0]["version"] = "2.0"
    lookup(conn, "demo", 1)
    assert db.fact_at(conn, "demo", "competitor:568839295", "version") == "2.0"
    from cc import brain
    watch = brain.competitor_watch(conn, "demo")
    assert watch[0]["changed"] == [{"field": "version", "was": "1.0", "now": "2.0"}]


def test_run_isolates_failures_and_records_last_ok(conn, monkeypatch):
    def boom(conn, app, days):
        raise RuntimeError("token sk-ant-test-0123456789abcdef rejected")
    monkeypatch.setitem(collect.SOURCES, "boom", boom)
    monkeypatch.setitem(collect.SOURCES, "fine", lambda conn, app, days: 4)
    out = collect.run(conn, "demo", ["boom", "fine"], 3)
    assert out["fine"] == {"rows": 4, "error": None}
    assert out["boom"]["rows"] == 0 and "sk-ant" not in out["boom"]["error"] and "rejected" in out["boom"]["error"]
    assert db.get_setting(conn, "collect.fine.last_ok") and db.get_setting(conn, "collect.boom.last_ok") is None


def test_app_store_sources_do_not_need_the_drive_and_name_the_missing_key(conn, monkeypatch, tmp_path):
    """They are read in the engine: with no drive and no keys, each fails with an error string that names what is missing."""
    monkeypatch.setattr(config, "drive_available", lambda: False)
    monkeypatch.setattr(config, "apps", lambda: {"demo": {"ids": {"app_store_id": "123456"}, "sources": {}}})
    out = collect.run(conn, "demo", ["appleads", "asc"], 3)
    assert "Apple Ads could not be read" in out["appleads"]["error"] and "APPLE_ADS_CLIENT_ID" in out["appleads"]["error"]
    assert "no App Store Connect report files" in out["asc"]["error"]
    assert "drive" not in out["asc"]["error"] and "drive" not in out["appleads"]["error"]
