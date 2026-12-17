"""App Store analytics and Apple Ads are read in the engine with its own keys: no outside folder, venv or script."""
import gzip
import json

import httpx
import pytest

from cc import appleads_api, asc_client, asc_reports, stores


def _asc(monkeypatch, routes):
    monkeypatch.setattr(stores, "asc_token", lambda *a: "tok")
    seen = []

    def handler(req: httpx.Request):
        seen.append((req.method, req.url.path, req.headers.get("authorization")))
        for key, body in routes.items():
            if key in str(req.url):
                return httpx.Response(200, content=body) if isinstance(body, bytes) else httpx.Response(200, json=body)
        return httpx.Response(404, json={"errors": [{"detail": "nope"}]})
    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_analytics_reports_are_downloaded_with_get_only(tmp_path, monkeypatch):
    http, seen = _asc(monkeypatch, {
        "apps/123456/analyticsReportRequests": {"data": [{"id": "rq1", "attributes": {}}]},
        "analyticsReportRequests/rq1/reports": {"data": [{"id": "r1", "attributes": {"name": "App Downloads Standard"}},
                                                         {"id": "r2", "attributes": {"name": "Crashes"}}]},
        "analyticsReports/r1/instances": {"data": [{"id": "i1", "attributes": {"processingDate": "2026-12-06"}}]},
        "analyticsReportInstances/i1/segments": {"data": [{"id": "s1", "attributes": {"url": "https://signed.example/seg1"}}]},
        "signed.example/seg1": gzip.compress(b"Date\tCounts\n2026-12-06\t4\n"),
    })
    monkeypatch.setitem(stores.scfg(), "asc_pause_s", 0)
    saved = asc_reports.download(http, "123456", tmp_path, 10, ("App Downloads",))
    assert saved == {"App Downloads Standard": 1}
    assert (tmp_path / "app-downloads-standard" / "2026-12-06__0.csv").read_text().startswith("Date\tCounts")
    assert {m for m, _, _ in seen} == {"GET"}
    assert [a for _, p, a in seen if p == "/seg1"] == [None]  # the signed link gets no token
    with pytest.raises(RuntimeError, match="App Store id"):
        asc_reports.download(http, "", tmp_path, 10, ())


def test_the_scripts_client_keeps_the_old_shape(monkeypatch):
    http, seen = _asc(monkeypatch, {"apps/1/appStoreVersions": {"data": [1]}})
    c = asc_client.AppStoreConnectClient(http=http)
    assert c.get("apps/1/appStoreVersions", limit=5) == {"data": [1]}
    assert seen[0][2] == "Bearer tok"
    with pytest.raises(asc_client.AppStoreConnectError, match=r"failed \(404\)"):
        c._request("POST", "apps/1/other", json_body={"x": 1})


def test_apple_ads_only_reads():
    c = appleads_api.Client({"APPLE_ADS_ORG_ID": "1"}, http=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))))
    c._token = "t"
    for method, path in (("PUT", "campaigns/1"), ("DELETE", "campaigns/1"), ("POST", "campaigns/1/adgroups")):
        with pytest.raises(appleads_api.ReadOnlyError):
            c.call(method, path)
    assert c.call("POST", "reports/campaigns", body={}) == {}


def test_apple_ads_snapshot_has_the_shape_the_collector_parses(tmp_path):
    from cc import collect

    def handler(req: httpx.Request):
        p = req.url.path.removeprefix("/api/v5/")
        if p == "acls":
            return httpx.Response(200, json={"data": [{"orgId": 1, "orgName": "Org", "currency": "USD"}]})
        if p == "campaigns":
            return httpx.Response(200, json={"data": [{"id": 7, "name": "C"}], "pagination": {"totalResults": 1}})
        if p == "campaigns/7/adgroups":
            return httpx.Response(200, json={"data": [{"id": 8, "name": "G"}], "pagination": {"totalResults": 1}})
        if p.startswith("reports/campaigns/7/adgroups"):
            total = {"impressions": 10, "taps": 2, "totalInstalls": 1, "localSpend": {"amount": "1.5", "currency": "USD"}}
            return httpx.Response(200, json={"data": {"reportingDataResponse": {"row": [{"metadata": {"adGroupId": 8}, "total": total}]}}})
        return httpx.Response(200, json={"data": [], "pagination": {"totalResults": 0}})
    c = appleads_api.Client({"APPLE_ADS_ORG_ID": "1"}, http=httpx.Client(transport=httpx.MockTransport(handler)))
    c._token = "t"
    import datetime as dt
    snap = appleads_api.snapshot(c, today=dt.date(2026, 12, 8))
    path = appleads_api.write(tmp_path, snap)
    rows = collect.parse_appleads(json.loads(path.read_text()))
    assert rows[("2026-12-07", "installs", "adgroup:8")] == 1 and rows[("2026-12-07", "spend", "")] == 1.5


def test_a_separate_analytics_key_is_used_when_saved(conn, monkeypatch):
    from cc import config
    used = []
    monkeypatch.setattr(stores, "asc_token", lambda prefix="ASC": used.append(prefix) or "tok")
    monkeypatch.setitem(stores.scfg(), "asc_pause_s", 0)
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": []})))
    with pytest.raises(RuntimeError, match="no matching"):
        asc_reports.download(http, "123456", __import__("pathlib").Path(config.data_dir()) / "asc", 1, ())
    env = config.env_file_path()
    env.write_text(env.read_text() + "ASC_REPORTS_KEY_ID=other\n")
    with pytest.raises(RuntimeError, match="no matching"):
        asc_reports.download(http, "123456", __import__("pathlib").Path(config.data_dir()) / "asc", 1, ())
    assert used == ["ASC", "ASC_REPORTS"]
