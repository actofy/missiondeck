"""Keep the initial dashboard reads bounded as the number of posts and templates grows."""
from cc import ads, api, checks, connections, state, tplset


def test_missing_post_results_use_post_dimension_index(conn):
    sql = []
    conn.set_trace_callback(sql.append)
    try:
        checks.results_missing(conn, "demo")
    finally:
        conn.set_trace_callback(None)
    plan = conn.execute("EXPLAIN QUERY PLAN " + next(q for q in sql if q.startswith("SELECT p.id, p.posted_at")))
    assert any("ix_metric_app_dim_source" in row["detail"] and "dim=?" in row["detail"] for row in plan)


def test_ads_gate_does_not_compute_unrelated_scoreboard(conn, monkeypatch):
    expected = next(g for g in state.gates(conn,"demo") if g["key"] == "paid_ads")
    monkeypatch.setattr(state,"scoreboard",lambda *a: (_ for _ in ()).throw(AssertionError("full scoreboard")))
    assert ads.summary(conn,"demo")["gate"] == expected


def test_template_listing_discovers_models_once_per_request(conn, monkeypatch):
    from cc import registry
    registry.load()
    seen = []
    monkeypatch.setattr(connections,"listing",lambda *_: [])
    monkeypatch.setattr(tplset,"model_choices",lambda *_: seen.append("probe") or [])
    rows = api.templates_view(conn, "demo")
    assert len(rows) > 1 and seen == ["probe"]
    assert all(r["model_choices"] == [] for r in rows)
