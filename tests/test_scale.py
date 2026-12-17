from cc import collect, config


def test_stripe_and_cohorts_collectors(conn, monkeypatch):
    today = collect._today().isoformat()
    monkeypatch.setattr(config, "secret_or_none", lambda name: "sk_test_123" if name == "STRIPE_SECRET_KEY" else None)
    monkeypatch.setattr(config, "secret", lambda name: "100001" if name=="POSTHOG_PROJECT_ID" else "test-" + name.lower())
    monkeypatch.setattr(collect, "get", lambda url, headers=None: {"data": [
        {"items": {"data": [{"quantity": 1, "price": {"unit_amount": 12000, "recurring": {"interval": "year", "interval_count": 1}}}]}},
        {"items": {"data": [{"quantity": 1, "price": {"unit_amount": 999, "recurring": {"interval": "month", "interval_count": 1}}}]}},
    ]})
    assert collect.stripe(conn, "demo", 3) == 2
    assert conn.execute("SELECT value FROM metric_daily WHERE app='demo' AND source='stripe' AND metric='mrr' ORDER BY day DESC").fetchone()[0] == 19.99

    monkeypatch.setattr(collect, "post", lambda url, body, headers=None: {
        "results": [[today, "quiz_started", 8]] if "quiz_started" in body["query"]["query"] else [[today, 20, 6]]
    })
    assert collect.cohorts(conn, "demo", 7) >= 9
