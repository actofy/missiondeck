import json
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from cc import alerts, collect, config, db, missions, product, web


def _seed_app_metrics(conn):
    today = db.utcnow().date()
    for i in range(1, 15):
        day = (today - timedelta(days=i)).isoformat()
        db.upsert_metric(conn, "demo", day, "posthog", "installs", 10.0)
        db.upsert_metric(conn, "demo", day, "posthog", "onboarding_completed", 4.0)
        db.upsert_metric(conn, "demo", day, "posthog", "paywall_impressions", 3.0)
        db.upsert_metric(conn, "demo", day, "posthog", "trial_starts", 1.0)
        db.upsert_metric(conn, "demo", day, "posthog", "first_purchases", 0.0)
        db.upsert_metric(conn, "demo", day, "revenuecat", "payers", 3.0)
        db.upsert_metric(conn, "demo", day, "revenuecat", "mrr", 24.99)
        db.upsert_metric(conn, "demo", day, "meta_ads", "impressions", 1000.0)
        db.upsert_metric(conn, "demo", day, "meta_ads", "clicks", 25.0)
        db.upsert_metric(conn, "demo", day, "meta_ads", "spend", 12.50)
        db.upsert_metric(conn, "demo", day, "meta_ads", "installs", 5.0)
        db.upsert_metric(conn, "demo", day, "meta_ads", "impressions", 1000.0, "campaign:Demo UGC")
        db.upsert_metric(conn, "demo", day, "meta_ads", "clicks", 25.0, "campaign:Demo UGC")
        db.upsert_metric(conn, "demo", day, "meta_ads", "spend", 12.50, "campaign:Demo UGC")
        db.upsert_metric(conn, "demo", day, "meta_ads", "installs", 5.0, "campaign:Demo UGC")


def test_detected_signals_and_free_quick_fix_with_cursor_prompt(conn, monkeypatch):
    _seed_app_metrics(conn)
    db.set_fact(
        conn, "demo", "error:posthog:abc123", "summary",
        {"type": "StateError", "message": "PaywallController disposed early", "screen": "PaywallScreen", "platform": "app", "count": 14, "users": 6, "source": "posthog"},
        db.iso(), "posthog_errors",
    )
    db.set_fact(
        conn, "demo", "review:ios:r1", "entry",
        {"id": "r1", "rating": 2, "title": "Audio stops", "body": "Sound cuts out on chapter 1", "theme": "audio", "store": "ios"},
        db.iso(), "itunes_reviews",
    )
    sigs = product.detected_signals(conn, "demo")
    ids = {s["id"] for s in sigs}
    assert "sig_purchase_tracking" in ids
    assert any(i.startswith("sig_err_") for i in ids)
    assert any(i.startswith("sig_review_") for i in ids)

    res = product.quick_fix(conn, "demo", signal_id="sig_purchase_tracking")
    assert res["ok"] and res["id"].startswith("m_")
    row = conn.execute("SELECT card FROM mission WHERE id=?", (res["id"],)).fetchone()
    card = json.loads(row["card"])
    assert card["template"] == "billing.reconcile" and card["engineering"] is None
    assert [s["type"] for s in card["steps"]] == ["decision.collect", "billing.evidence", "billing.assess"]
    assert "Supabase" in card["why"]
    assert card["intake"]["area"] == "Product" and card["intake"]["reference"] == "sig_purchase_tracking"
    assert card["theme"] == "sig_purchase_tracking"
    with pytest.raises(ValueError, match=f"already waiting \\({res['id']}\\)"):
        product.quick_fix(conn, "demo", signal_id="sig_purchase_tracking")
    conn.execute("UPDATE mission SET status='declined' WHERE id=?", (res["id"],))
    assert product.quick_fix(conn, "demo", signal_id="sig_purchase_tracking")["ok"]  # a finished or declined card does not block a new one


def test_mark_shipped_and_post_release_report(conn):
    _seed_app_metrics(conn)
    res = product.quick_fix(conn, "demo", title="Improve paywall copy", repo="app", verify_metric="install_to_trial")
    mid = res["id"]
    with pytest.raises(ValueError, match="active, unchanged approval"):
        product.mark_shipped(conn, mid, version="1.6.15")
    sig = conn.execute("SELECT card_sig FROM mission WHERE id=?", (mid,)).fetchone()[0]
    from cc import missions
    missions.decide(conn, mid, "yes", sig)
    missions.start(conn, mid)
    conn.execute("UPDATE job SET status='done' WHERE mission_id=?", (mid,))
    conn.execute("UPDATE mission SET status='running', pause_reason=NULL WHERE id=?", (mid,))
    sh = product.mark_shipped(conn, res["id"], version="1.6.15", checks="Flutter analyzer and unit tests passed", pr_url="https://github.com/demo/app/pull/88")
    assert sh["ok"] and sh["version"] == "1.6.15"
    rep = product.shipped_report(conn, "demo")
    assert len(rep) == 1 and rep[0]["version"] == "1.6.15" and "acceptance evidence" in rep[0]["verdict"]


def test_new_collectors_errors_reviews_experiments_meta_and_gsc(conn, monkeypatch):
    today = collect._today().isoformat()
    monkeypatch.setattr(config, "secret", lambda name: "100001" if name=="POSTHOG_PROJECT_ID" else "test-" + name.lower())
    monkeypatch.setattr(config, "secret_or_none", lambda name: {
        "POSTHOG_HOST": "https://us.posthog.com",
        "POSTHOG_PROJECT_ID": "100001",
        "POSTHOG_PERSONAL_API_KEY": "phx_test",
        "REVENUECAT_API_KEY": "rc_test",
        "META_ADS_TOKEN": "meta_test",
        "META_AD_ACCOUNT_ID": "123456",
        "GSC_SITE_URL": "https://www.demo.ai/",
        "GSC_ACCESS_TOKEN": "gsc_test",
    }.get(name))

    # 1. posthog_errors
    def fake_post(url, body, headers=None):
        if "searchAnalytics" in url:
            return {"rows": [{"keys": [today, "https://www.demo.ai/watch/atomic-habits"], "clicks": 12, "impressions": 240}]}
        sql = body["query"]["query"]
        if "GROUP BY 1, 2, 3, 4" in sql:
            return {"results": [["NullError", "Null check operator on null value", "HomeScreen", "iOS", 9, 4]]}
        return {"results": [[today, 9]]}

    monkeypatch.setattr(collect, "post", fake_post)
    assert collect.posthog_errors(conn, "demo", 3) >= 4
    assert product.health_signals_view(conn, "demo")["errors"][0]["users"] == 4

    # 2. reviews (free iTunes RSS)
    rss = {"feed": {"entry": [
        {"id": {"label": "rev1"}, "im:rating": {"label": "2"}, "title": {"label": "Paywall too early"},
         "content": {"label": "Subscription prompt showed before I could watch one chapter"},
         "author": {"name": {"label": "Alex"}}, "im:version": {"label": "1.6.9"}, "updated": {"label": "2026-12-03T10:00:00Z"}},
        {"id": {"label": "rev2"}, "im:rating": {"label": "5"}, "title": {"label": "Love visuals"},
         "content": {"label": "Great book summaries"}, "author": {"name": {"label": "Sam"}}, "im:version": {"label": "1.6.9"}, "updated": {"label": "2026-12-03T11:00:00Z"}},
    ]}}
    http = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=rss)))
    assert collect.reviews(conn, "demo", 3, http=http) >= 5
    hview = product.health_signals_view(conn, "demo")
    assert len(hview["negative_reviews"]) == 1 and hview["review_clusters"][0]["theme"] == "paywall"

    # 3. experiments + meta_ads
    def fake_get(url, headers=None):
        if "/experiments/" in url:
            return {"results": [{"id": 7, "name": "Onboarding v2", "feature_flag_key": "onboarding-v2", "start_date": "2026-12-01",
                                 "parameters": {"feature_flag_variants": [{"key": "control"}, {"key": "short"}]}}]}
        if "/feature_flags/" in url:
            return {"results": [{"id": 9, "name": "Visual preview", "key": "visual-preview", "active": True,
                                 "filters": {"groups": [{"rollout_percentage": 50}]}}]}
        if "revenuecat.com/v2/projects/" in url and "/offerings" in url:
            return {"items": [{"id": "ofr_1", "lookup_key": "default", "display_name": "Default Paywall", "is_current": True}]}
        if "revenuecat.com/v2/projects" in url:
            return {"items": [{"id": "proj_1", "name": "Demo: Book Video Summaries"}]}
        if "graph.facebook.com" in url:
            return {"data": [{"date_start": today, "campaign_name": "Demo UGC", "impressions": "500", "clicks": "15", "spend": "6.25",
                              "actions": [{"action_type": "mobile_app_install", "value": "3"}]}]}
        raise AssertionError(url)

    monkeypatch.setattr(collect, "get", fake_get)
    assert collect.experiments(conn, "demo", 3) == 3
    exps = product.experiments_view(conn, "demo")
    assert len(exps["posthog"]) == 2 and len(exps["revenuecat"]) == 1

    assert collect.meta_ads(conn, "demo", 3) == 8
    assert collect.search_console(conn, "demo", 3) == 4


def test_urgent_alerts_deduplicate(conn, monkeypatch):
    _seed_app_metrics(conn)
    sent_payloads = []
    monkeypatch.setattr(config, "secret_or_none", lambda name: "https://hooks.example.test/slack" if name == "SLACK_SHIP_WEBHOOK_URL" else None)
    http = httpx.Client(transport=httpx.MockTransport(lambda req: sent_payloads.append(json.loads(req.content.decode())) or httpx.Response(200, text="ok")))
    # Urgent alerts deduplicate on second tick
    t1 = alerts.tick_alerts(conn, "demo", dry_run=False, http=http)
    t2 = alerts.tick_alerts(conn, "demo", dry_run=False, http=http)
    assert t1["alerts"] >= 1 and t2["alerts"] == 0


def test_product_views_skip_malformed_fact_rows(conn):
    _seed_app_metrics(conn)
    db.set_fact(
        conn, "demo", "error:ok", "summary",
        {"type": "StateError", "message": "ok", "count": 3, "users": "6"},
        db.iso(), "t",
    )
    db.set_fact(
        conn, "demo", "review:ios:str", "entry",
        {"rating": "2", "title": "Crash", "body": "boom", "theme": "bug"},
        db.iso(), "t",
    )
    now = db.iso()
    conn.executemany(
        "INSERT INTO fact(app,subject,predicate,value,valid_from,valid_to,recorded_at,source) VALUES(?,?,?,?,?,NULL,?,?)",
        [
            ("demo", "error:bad", "summary", "{not-json", now, now, "t"),
            ("demo", "error:list", "summary", "[1,2]", now, now, "t"),
            ("demo", "review:bad", "entry", "nope", now, now, "t"),
            ("demo", "experiment:bad", "summary", "{", now, now, "t"),
            ("demo", "offering:bad", "summary", "[]", now, now, "t"),
            ("demo", "shipped:bad", "release", '{"shipped_at":"not-a-date"}', now, now, "t"),
        ],
    )
    conn.commit()
    health = product.health_signals_view(conn, "demo")
    assert [e["type"] for e in health["errors"]] == ["StateError"]
    assert health["negative_reviews"][0]["title"] == "Crash"
    assert health["review_clusters"][0]["theme"] == "bug"
    exps = product.experiments_view(conn, "demo")
    assert exps["posthog"] == [] and exps["revenuecat"] == []
    assert product.shipped_report(conn, "demo") == []
    sigs = product.detected_signals(conn, "demo")
    assert any(s["id"].startswith("sig_err_") and s["severity"] == "critical" for s in sigs)


def test_web_product_endpoints_csrf(tmp_path, monkeypatch):
    db_file = tmp_path / "cc.sqlite"
    monkeypatch.setitem(config.cfg(), "db_path", str(db_file))
    monkeypatch.setattr(config, "drive_available", lambda: True)
    monkeypatch.setattr(config, "secret_or_none", lambda name: None)

    app = web.create_app()
    token = (tmp_path / "web.token").read_text().strip()
    client = TestClient(app, base_url="http://127.0.0.1:3440")
    hdr = {"x-cc-token": token, "origin": "http://127.0.0.1:3440"}

    with db.connect() as conn:
        _seed_app_metrics(conn)

    # CSRF check
    assert client.post("/api/product/quick-fix", json={"app": "demo", "title": "Fix bug"}).status_code == 403

    # Create quick fix card via API
    r = client.post("/api/product/quick-fix", headers=hdr, json={"app": "demo", "title": "Fix an onboarding crash", "repo":"app"})
    assert r.status_code == 200 and r.json()["ok"]
    mid = r.json()["id"]

    # Mark shipped endpoint
    sr = client.post(f"/api/missions/{mid}/shipped", headers=hdr, json={"version": "1.6.15", "pr_url": "https://github.com/demo/app/pull/99"})
    assert sr.status_code == 409 and "approval" in sr.json()["detail"]
