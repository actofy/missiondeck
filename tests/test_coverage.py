"""A1 to A3: per-post codes, the replay week, and payer reconciliation. No provider is called."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from cc import billing, config, coverage, db, reels, workspaces

AS_OF = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
FIXTURE = Path(__file__).parent / "fixtures" / "replay_week"
PAID = {"event": "rc_initial_purchase_event", "environment": "production", "revenue": 9.99, "store": "app_store"}


def _rows():
    return json.loads((FIXTURE / "metric_daily.json").read_text())


def _stage(report, key):
    return next(s for s in report["stages"] if s["key"] == key)


def test_the_replay_week_picks_the_planted_step_and_leaves_out_what_cannot_be_used():
    expected = json.loads((FIXTURE / "expected.json").read_text())
    got = coverage.report(_rows(), AS_OF)
    reach, visits, installs = _stage(got, "reach"), _stage(got, "store_visits"), _stage(got, "installs")
    trial, opens = _stage(got, "trial_starts"), _stage(got, "first_opens")
    assert got["weakest"]["from"] == expected["weakest_from"] and got["weakest"]["to"] == expected["weakest_to"]
    assert reach["count"] == expected["reach"]["count"] and "stale" in reach["words"] and 999999 not in (reach["count"],)
    assert visits["trust"] == "linked" and visits["count"] == 400 and "per-post code" in visits["words"]
    assert installs["count"] == 8 and installs["trust"] == "reported_aggregate" and "suppressed" in installs["words"] and "still changing" in installs["words"]
    assert trial["disputed"] and not trial["for_decision"] and trial["count"] is None and "disagree" in trial["words"]
    assert opens["trust"] == "unknown" and opens["count"] is None
    assert all(s["trust"] in ("linked", "reported_aggregate", "estimated", "unknown") for s in got["stages"])


def test_first_payments_exclude_duplicate_test_internal_refunded_and_renewal():
    events = [
        {**PAID, "person_id": "p1"},
        {**PAID, "person_id": "p1"},
        {**PAID, "person_id": "p2", "environment": "sandbox"},
        {**PAID, "person_id": "p3", "internal": True},
        {**PAID, "person_id": "p4", "refunded": True},
        {**PAID, "person_id": "p5", "event": "rc_renewal_event"},
        {**PAID, "person_id": "p6"},
    ]
    got = billing.first_payments(events)
    assert got["first_payments"] == 2
    assert got["excluded"] == {"duplicate": 1, "test": 1, "internal": 1, "refunded": 1, "renewal": 1}


def test_today_shows_payers_separately_and_the_gate_words(conn):
    db.upsert_metric(conn, "demo", "2026-12-01", "revenuecat", "payers", 4)
    db.upsert_metric(conn, "demo", "2026-12-01", "revenuecat", "mrr", 40)
    db.upsert_metric(conn, "demo", "2026-12-01", "posthog", "first_purchases_confirmed_production", 3)
    from cc import api
    body = api.today(conn, "demo")
    payers = body["payers"]
    assert payers["payers"]["value"] == 4 and payers["payers"]["source"] == "revenuecat" and payers["payers"]["day"] == "2026-12-01"
    assert payers["mrr"]["value"] == 40 and payers["mrr"]["day"] == "2026-12-01"
    assert payers["first_payments"]["value"] == 3 and "renewal" in payers["first_payments"]["words"]
    assert payers["churn"]["value"] is None and payers["churn"]["trust"] == "unknown"
    assert body["gate"]["store_visits"]["have"] is None and "cannot be measured yet" in body["gate"]["words"]
    assert body["funnel"]["stages"]


def test_the_gate_passes_misses_extends_and_can_be_overridden(conn):
    now = AS_OF
    started = now - timedelta(days=40)
    common = dict(now=now, started=started, stored_result=None, override_reason=None)
    running = coverage.project_gate(posts=0, visits=None, installs=None, installs_suppressed=False, **common)
    assert running["result"] == "running" and running["store_visits"]["have"] is None
    extended = coverage.project_gate(posts=3, visits=100, installs=10, installs_suppressed=False, **common)
    assert extended["result"] == "extended"
    missed = coverage.project_gate(posts=10, visits=40, installs=10, installs_suppressed=False, **common)
    assert missed["result"] == "miss"
    passed = coverage.project_gate(posts=10, visits=100, installs=10, installs_suppressed=False, **common)
    assert passed["result"] == "pass"
    suppressed = coverage.project_gate(posts=10, visits=100, installs=None, installs_suppressed=True, **common)
    assert suppressed["result"] == "pass" and "store visits" in suppressed["words"]
    over = coverage.project_gate(posts=0, visits=None, installs=None, installs_suppressed=False, now=now, started=None,
                                 stored_result="overridden", override_reason="Owner named 1B to rehearse the engine.")
    assert over["result"] == "overridden" and "1B" in over["words"]


def test_booking_stores_the_link_code_and_a_saved_template_gains_one(conn, monkeypatch):
    cfg = yaml.safe_load((config.ROOT / "apps/demo.reels.yaml").read_text())
    conn.execute("INSERT INTO asset(id,app,kind,status,tags,created_at) VALUES('asset-1','demo','reel','checked','{}',?)", (db.iso(),))
    monkeypatch.setattr(reels, "_write_slate", lambda plan: None)
    monkeypatch.setattr(reels, "_commands", lambda cfg, plan: [])
    ctx = type("C", (), {"conn": conn, "job": {"app": "demo"}})()
    reels.commit(ctx, cfg, [{"asset": "asset-1", "when": AS_OF, "local": []}], ["youtube", "instagram"])
    rows = {r["channel"]: r["link_code"] for r in conn.execute("SELECT channel, link_code FROM post")}
    assert rows["youtube"] == reels.link_code("asset-1", "youtube") and rows["instagram"] is None
    assert len(rows["youtube"]) == 6

    body = {"links": {"youtube": {"app": "https://www.demo.ai/?ct=social-youtube-video&utm_campaign=video"},
                      "facebook": {"app": "https://www.demo.ai/?ct=social-facebook-video&utm_campaign=social-facebook-video"}}}
    workspaces.save(conn, "demo", "reels", body, note="old tokens")
    from cc import migrate
    migrate.ensure(conn)
    # The same transaction `cc migrate` uses: the save inside the migration has to commit with it.
    applied = migrate.apply(conn)
    assert next(a for a in applied if a["version"] == "0006")["lines"] == ["demo"]
    saved = workspaces.doc(conn, "demo", "reels")["body"]["links"]
    assert saved["youtube"]["app"].count("ct=yt-{code}") == 1 and "ct=fb-{code}" in saved["facebook"]["app"]
    assert migrate.apply(conn) == []
