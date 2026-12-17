import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from cc import api, billing_review, collect, config, db, decision_work, jobs, missions, preflight, workflow


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(preflight, "check", lambda *a: {"ok": True, "items": []})


def start(conn, app, steps, completion=None, parent=None):
    raw = missions.Card(
        result="Verify this outcome",
        why="Exercise the approved workflow",
        lane="system",
        steps=steps,
        completion=completion,
    ).model_dump()
    mid = missions.create(conn, app=app, lane="system", title=raw["result"], card=raw, parent_id=parent)
    missions.decide(conn, mid, "yes", missions.card_sig(raw))
    missions.start(conn, mid)
    return mid


def task(conn, mid):
    return missions._get(conn, mid)


def run(conn):
    for _ in range(5):
        if not jobs.run_due(conn):
            break


@pytest.mark.parametrize("app", ["demo", "outreach", "new-workspace"])
def test_commit_then_pass_evidence_and_close_once(conn, monkeypatch, app):
    seen = []
    jobs.handler("demo.collect", gated=True)(lambda ctx: {"approved_count": 3})

    def verify(ctx):
        prior = ctx.previous_outputs("demo.collect")
        assert len(prior) == 1
        seen.append(prior[0])
        return {"accepted": prior[0]["output"]["approved_count"] == 3}

    jobs.handler("demo.verify", gated=True)(verify)
    c = {
        "checks": [
            {"kind": "output", "step": 1, "field": "accepted", "equals": True, "label": "Approved count confirmed"}
        ]
    }
    mid = start(conn, app, [{"type": "demo.collect"}, {"type": "demo.verify"}], c)
    run(conn)
    assert task(conn, mid)["status"] == "done"
    out = api.runs(conn, mid)["workflow"]
    assert out["checks"][0]["passed"] and out["inputs"][0]["event_id"] == seen[0]["event_id"]
    assert [(e["prior"], e["state"]) for e in out["transitions"] if e["entity"] == "card"] == [
        (None, "waiting"),
        ("waiting", "approved"),
        ("approved", "running"),
        ("running", "done"),
    ]
    assert [e["state"] for e in out["transitions"] if e["entity"] == "step"].count("done") == 2
    for _ in range(2):
        workflow.dispatch(conn)
    assert (
        conn.execute("SELECT count(*) FROM run_event WHERE mission_id=? AND kind='result'", (mid,)).fetchone()[0] == 1
    )


def test_failed_early_and_superseded_workers_cannot_close(conn):
    def broken(ctx):
        missions.finish(ctx.conn, ctx.job["mission_id"], {"summary": "Too soon."})
        raise RuntimeError("check failed")

    jobs.handler("demo.a", gated=True)(broken)
    jobs.handler("demo.b", gated=True)(lambda ctx: {"summary": "ended"})
    mid = start(conn, "outreach", [{"type": "demo.a"}, {"type": "demo.b"}])
    run(conn)
    assert not conn.execute("SELECT 1 FROM workflow_result").fetchone()
    assert task(conn, mid)["status"] == "running" and not missions.complete_result(conn, mid, {"summary": "bypass"})

    def early(ctx):
        missions.finish(ctx.conn, mid, {"summary": "Not the final result"})
        return {"working": True}

    jobs.handler("demo.a", gated=True)(early)
    conn.execute("UPDATE job SET run_after=? WHERE mission_id=?", (db.iso(), mid))
    jobs.run_due(conn, limit=1)
    assert task(conn, mid)["status"] == "running" and not conn.execute("SELECT 1 FROM workflow_result").fetchone()

    def lost(ctx):
        missions.finish(ctx.conn, mid, {"summary": "Stale claim"})
        ctx.conn.execute("UPDATE job SET worker='other-runner' WHERE id=?", (ctx.job["id"],))
        return {"passed": True}

    jobs.handler("demo.b", gated=True)(lost)
    jobs.run_due(conn)
    assert not conn.execute("SELECT 1 FROM workflow_result").fetchone()
    assert conn.execute("SELECT status FROM job WHERE type='demo.b'").fetchone()[0] == "running"


@pytest.mark.parametrize("fault", ["missing", "dry", "tamper", "other_app"])
def test_broken_prerequisite_never_hands_off(conn, fault):
    called = []
    jobs.handler("a", gated=True)(lambda ctx: {"ok": True})
    jobs.handler("b", gated=True)(lambda ctx: called.append(1))
    mid = start(conn, "new-workspace", [{"type": "a"}, {"type": "b"}])
    jobs.run_due(conn, limit=1)
    sql = {
        "missing": "DELETE FROM job",
        "dry": "UPDATE job SET dry_run=1",
        "tamper": 'UPDATE job SET input=\'{"scope":"elsewhere"}\'',
        "other_app": "UPDATE job SET app='demo'",
    }[fault]
    conn.execute(sql + " WHERE mission_id=? AND type='a'", (mid,))
    run(conn)
    assert not called and task(conn, mid)["status"] == "running"


def test_manual_result_available_only_after_delivery_and_bound_scope(conn):
    jobs.handler("check")(lambda ctx: {"inspected": 3})
    mid = start(conn, "outreach", [{"type": "check"}])
    with pytest.raises(ValueError):
        decision_work.record_review(conn, mid, "OK", "review-7")
    run(conn)
    assert task(conn, mid)["status"] == "running" and api.runs(conn, mid)["need"] == "review_evidence"
    assert decision_work.record_review(conn, mid, "Three configured sources verified.", "review-7")["status"] == "done"
    assert json.loads(task(conn, mid)["result"])["attestation"] == "operator"


def test_metric_window_excludes_stale_cross_app_and_partial_data(conn, monkeypatch):
    at = datetime(2026, 1, 4, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(db, "utcnow", lambda: at)
    jobs.handler("ship-report")(lambda ctx: {"generated": True})
    spec = {
        "checks": [
            {
                "kind": "metric",
                "source": "demo",
                "metric": "accepted",
                "minimum": 1,
                "label": "First eligible new report",
                "window_days": 7,
            }
        ]
    }
    mid = start(conn, "outreach", [{"type": "ship-report"}], spec)
    run(conn)
    db.upsert_metric(conn, "outreach", "2026-01-04", "demo", "accepted", 5)
    db.upsert_metric(conn, "outreach", "2026-01-05", "demo", "accepted", 1)
    at += timedelta(days=3)
    db.upsert_metric(conn, "demo", "2026-01-05", "demo", "accepted", 1)
    workflow.review_due(conn)
    assert task(conn, mid)["status"] == "running"
    db.upsert_metric(conn, "outreach", "2026-01-06", "demo", "accepted", 2)
    db.set_setting(conn, "stop", "1")
    workflow.review_due(conn)
    assert task(conn, mid)["status"] == "running"
    db.set_setting(conn, "stop", "0")
    workflow.review_due(conn)
    receipt = json.loads(task(conn, mid)["result"])["workflow_checks"][0]
    assert receipt["reference"].endswith("2026-01-06") and receipt["passed"]
    db.upsert_metric(conn, "outreach", "2026-01-06", "demo", "accepted", 0)
    assert api.runs(conn, mid)["workflow"]["checks"] == [receipt]


def test_no_fabricated_history_or_event_on_rollback(conn):
    with pytest.raises(RuntimeError), db.tx(conn):
        mid = start(conn, "outreach", [{"type": "check"}])
        raise RuntimeError()
    assert not conn.execute("SELECT 1 FROM workflow_event WHERE mission_id=?", (mid,)).fetchone()
    mid = start(conn, "outreach", [{"type": "check"}])
    old = task(conn, mid)["card_sig"]
    conn.execute("DELETE FROM workflow_event WHERE mission_id=?", (mid,))
    db.init_db(conn)
    assert task(conn, mid)["card_sig"] == old and api.runs(conn, mid)["workflow"]["transitions"] == []


def test_new_workspace_uses_its_own_billing_bindings_and_never_inherits_another(conn, monkeypatch):
    specs = {
        "new": {
            "billing": {
                "revenuecat_project_name": "Demo",
                "supabase_host": "demo.supabase.co",
                "posthog_internal_cohort": 32,
                "collector_repo": "audit",
            },
            "ids": {"posthog_project": 123},
            "credential_keys": {"POSTHOG_PROJECT_ID": "NEW_PROJECT"},
        },
        "blank": {},
    }
    monkeypatch.setattr(config, "apps", lambda: specs)
    monkeypatch.setattr(config, "secret", lambda n: {"NEW_PROJECT": "123", "POSTHOG_PROJECT_ID": "100001"}[n])
    assert (
        billing_review.available("new")
        and billing_review.collector_repo("new") == "audit"
        and collect._posthog_cohort("new") == 32
    )
    assert not billing_review.available("blank")
    with pytest.raises(RuntimeError):
        collect._posthog_cohort("blank")


def test_child_evidence_requires_its_own_workspace_parent_and_completed_work(conn):
    child_id = {}
    jobs.handler("spawn")(lambda ctx: {"child": child_id[ctx.job["mission_id"]]})
    jobs.handler("verify")(lambda ctx: {"accepted": True})
    children = {"checks": [{"kind": "child", "label": "Follow-up delivered", "step": 0, "field": "child"}]}
    done = {"checks": [{"kind": "output", "step": 0, "field": "accepted", "equals": True, "label": "Accepted"}]}
    for owner, linked in [("outreach", True), ("demo", True), ("outreach", False)]:
        mid = start(conn, "outreach", [{"type": "spawn"}], children)
        child_id[mid] = start(conn, owner, [{"type": "verify"}], done, parent=mid if linked else None)
        run(conn)
        workflow.dispatch(conn)
        assert task(conn, child_id[mid])["status"] == "done"
        assert (task(conn, mid)["status"] == "done") == bool(owner == "outreach" and linked)


def test_delivered_release_only_template_cannot_claim_its_own_production_acceptance(conn):
    jobs.handler("write")(
        lambda ctx: missions.finish(ctx.conn, ctx.job["mission_id"], {"summary": "All done"}) or {"ok": True}
    )
    mid = start(conn, "new-workspace", [{"type": "write"}], {"release": True})
    run(conn)
    assert api.runs(conn, mid)["workflow"]["state"] == "awaiting_release"
    with pytest.raises(ValueError):
        decision_work.record_review(conn, mid, "It worked", "review-7")
    assert task(conn, mid)["status"] == "running"


def test_observation_survives_concurrent_event_replay_and_rechecks_approval(conn, monkeypatch):
    at = datetime(2026, 1, 4, 15, tzinfo=timezone.utc)
    monkeypatch.setattr(db, "utcnow", lambda: at)
    jobs.handler("check")(lambda ctx: {"ok": True})
    mid = start(
        conn,
        "new-workspace",
        [{"type": "check"}],
        {
            "observe_hours": 12,
            "checks": [{"kind": "output", "step": 0, "field": "ok", "equals": True, "label": "Checked"}],
        },
    )
    run(conn)
    assert api.runs(conn, mid)["workflow"]["state"] == "observing"
    at += timedelta(hours=13)
    orig = task(conn, mid)["card"]
    conn.execute(
        "UPDATE mission SET card=? WHERE id=?", (json.dumps({**json.loads(orig), "why": "changed scope"}), mid)
    )
    assert not workflow.reconcile(conn, mid) and api.runs(conn, mid)["workflow"]["state"] == "scope_changed"
    conn.execute("UPDATE mission SET card=? WHERE id=?", (orig, mid))

    def replay(_):
        c = db.connect()
        try:
            workflow.dispatch(c)
            workflow.review_due(c)
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(replay, range(2)))
    assert task(conn, mid)["status"] == "done"
    assert (
        conn.execute(
            "SELECT count(*) FROM workflow_event WHERE mission_id=? AND entity='card' AND state='done'", (mid,)
        ).fetchone()[0]
        == 1
    )


def test_full_history_is_pageable_and_workspace_scoped(conn):
    from fastapi.testclient import TestClient
    from cc.web import create_app

    mid = start(conn, "outreach", [{"type": "report"}])
    for _ in range(33):
        conn.execute("UPDATE mission SET status='paused' WHERE id=?", (mid,))
        conn.execute("UPDATE mission SET status='running' WHERE id=?", (mid,))
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    path = f"/api/v1/runs/{mid}/workflow"
    first = client.get(path, params={"app": "outreach"}).json()
    assert len(first["transitions"]) == 60 and first["before"]
    second = client.get(path, params={"app": "outreach", "before": first["before"]}).json()
    assert second["before"] is None and max(e["id"] for e in second["transitions"]) < first["before"]
    assert second["transitions"][0]["state"] == "waiting"
    assert client.get(path, params={"app": "demo"}).status_code == 404


def test_any_template_can_send_scoped_findings_to_the_engineering_brief(conn):
    jobs.handler("reports.collect")(
        lambda ctx: {
            "handoff_summary": "Three reports are missing a date.",
            "private_rows": "Do not forward raw records.",
        }
    )

    def read(ctx):
        md = workflow.handoff_context(ctx, {})
        return {"accepted": "Three reports are missing a date." in md and "event " in md and "raw records" not in md}

    jobs.handler("reports.brief")(read)
    mid = start(
        conn,
        "another-workspace",
        [{"type": "reports.collect"}, {"type": "reports.brief"}],
        {
            "checks": [
                {
                    "kind": "output",
                    "step": 1,
                    "field": "accepted",
                    "equals": True,
                    "label": "Evidence reached the brief",
                }
            ]
        },
    )
    run(conn)
    assert task(conn, mid)["status"] == "done"


def test_new_workspace_search_panel_uses_its_own_brand_prompt_and_evidence(conn, monkeypatch):
    from types import SimpleNamespace
    from cc import aeo, llm
    from cc.templates import Draft

    monkeypatch.setattr(
        config,
        "apps",
        lambda: {"north": {"name": "North Reports", "aeo_questions": ["Which reporting tools support charts?"]}},
    )
    plan = aeo._card(
        conn, "north", Draft(template="aeo.panel", title="Review visibility", why="Inspect a real search signal")
    )
    raw = plan.model_dump()
    mid = missions.create(conn, app="north", lane=plan.lane, title=plan.result, card=raw)
    missions.decide(conn, mid, "yes", missions.card_sig(raw))
    missions.start(conn, mid)

    def search(role, **kwargs):
        payload = json.loads(kwargs["user_content"])
        assert (
            kwargs["prompt_name"] == aeo.PROMPT and kwargs["app"] == "north" and payload["product"] == "North Reports"
        )
        return SimpleNamespace(parsed=aeo.Answer(question=payload["question"], named=False, position=0, sources=[]))

    monkeypatch.setattr(llm, "call", search)
    jobs.handler("aeo.panel", gated=True)(aeo.panel)
    run(conn)
    assert task(conn, mid)["status"] == "done" and api.runs(conn, mid)["workflow"]["checks"][0]["passed"]
    assert (
        conn.execute(
            "SELECT value FROM metric_daily WHERE app='north' AND source='aeo' AND metric='mention_rate'"
        ).fetchone()[0]
        == 0
    )


def test_terminal_only_plan_obeys_its_scheduled_window(conn, monkeypatch):
    at = datetime(2026, 1, 5, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(db, "utcnow", lambda: at)
    jobs.handler("observe")(lambda ctx: {"ok": True})
    mid = start(
        conn,
        "third",
        [{"type": "observe", "input": {"when": "end", "after_hours": 24}}],
        {"checks": [{"kind": "output", "step": 0, "field": "ok", "equals": True, "label": "Observation recorded"}]},
    )
    ids = missions.start(conn, mid)
    assert len(ids) == 1 and not jobs.run_due(conn)
    at += timedelta(days=1)
    run(conn)
    assert task(conn, mid)["status"] == "done"
