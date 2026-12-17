"""Coding investigations stay on the approved step across the queue, runner and manual handoffs."""
import json

import pytest
from fastapi.testclient import TestClient

from cc import api, coding_findings as findings, config, db, jobs, missions, product, web


def started(conn, step, inputs=None):
    card = {"result": "Scoped PR", "lane": "product", "why": "Exercise the approved coding task", "steps": [{"type": step, "input": inputs or {}}]}
    mid = missions.create(conn, app="demo", lane="product", title="A coding change", card=card)
    missions.decide(conn, mid, "yes", missions.card_sig(card))
    jid, = missions.start(conn, mid)
    return mid, jid


def current(conn, mid):
    return findings.view(conn, missions._get(conn, mid))


def attempt(conn, mid):
    step = current(conn, mid)
    return (mid, "demo", step["job_id"], step["recorded_at"])


def job(conn, jid):
    return conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone()


@pytest.mark.parametrize("label", ["ALREADY_SATISFIED", "MISSING_EVIDENCE", "SCOPE_CONFLICT"])
def test_runner_keeps_finding_and_scoped_retry(conn, label):
    seen = []
    @jobs.handler("demo.code", gated=True)
    def implement(ctx):
        seen.append((ctx.input, ctx.retry_context))
        if len(seen) == 1:
            raise findings.NoCodeChange(f"{label}: See the repository policy.\nchecked tests and sk-ant-test-0123456789abcdef")
        return {"pr": 123}

    mid, jid = started(conn, "demo.code", {"file": "src/index"})
    jobs.run_due(conn)
    row = current(conn, mid)
    assert row["category"] == label.lower() and row["reason"] == "See the repository policy."
    assert "[REDACTED]" in row["body"] and "sk-ant-" not in str(row)
    assert job(conn, jid)["attempts"] == 0 and jobs.run_due(conn) == []
    with pytest.raises(ValueError, match="new evidence"):
        missions.resume(conn, mid)
    args = attempt(conn, mid)
    other = jobs.enqueue(conn, "unrelated", {}, app="demo", mission_id=mid)
    conn.execute("UPDATE job SET status='paused', error='other hold' WHERE id=?", (other,))
    note = "The approved brief references the policy change in commit abc123."
    assert findings.retry(conn, *args, note) == "running"
    assert job(conn, other)["status"] == "paused"
    with pytest.raises(ValueError, match="changed"):
        findings.retry(conn, *args, note)
    jobs.run_due(conn)
    assert seen[1][0] == seen[0][0] and not seen[0][1]
    assert all(x in seen[1][1] for x in (note, row["body"]))
    assert job(conn, jid)["status"] == "done"
    receipt = json.loads(job(conn, jid)["output"])
    assert receipt["pr"] == 123 and receipt["finding_history"][0]["new_evidence"] == note


@pytest.mark.parametrize("step", ["web.handoff", "pages.build", "product.handoff"])
def test_retry_restores_manual_handoff_until_owner_completes_it(conn, step, tmp_path, monkeypatch):
    path = tmp_path / "brief.md"
    mid, jid = started(conn, step)
    if step == "product.handoff":
        monkeypatch.setattr(config, "ROOT", tmp_path)
        jobs.handler(step, gated=True)(product.handoff_job)
    else:
        @jobs.handler(step, gated=True)
        def handoff(ctx):
            if path.exists():
                return {"path": str(path)}
            path.write_text("approved scope")
            raise jobs.PauseMission(findings.HANDOFF + str(path))
    jobs.run_due(conn)
    initial = attempt(conn, mid)
    state = job(conn, jid)["status"]
    assert state == ("done" if step == "product.handoff" else "paused")
    findings.report_handoff(conn, *initial, "MISSING_EVIDENCE: No reproduction steps.")
    args = attempt(conn, mid)
    assert api.queue(conn, "demo")["paused"][0]["coding"]["reason"] == "No reproduction steps."
    assert findings.retry(conn, *args, "See regression case 42.") == "paused"
    assert job(conn, jid)["status"] == state and jobs.run_due(conn) == []
    view = current(conn, mid)
    assert view["mode"] == "handoff" and "See regression case 42." in view["retry_context"]
    with pytest.raises(ValueError, match="changed"):
        findings.report_handoff(conn, *initial, "outdated")
    findings.report_handoff(conn, *attempt(conn, mid), "MISSING_EVIDENCE: Need the device model.")
    with pytest.raises(ValueError, match="already used"):
        findings.retry(conn, *attempt(conn, mid), "See regression case 42.")
    findings.retry(conn, *attempt(conn, mid), "Device model 9.")
    missions.resume(conn, mid)
    jobs.run_due(conn)
    assert job(conn, jid)["status"] == "done" and missions._get(conn, mid)["status"] == "running"


def test_legacy_receipts_through_guarded_api(conn):
    mid, jid = started(conn, "demo.code")
    stamp = db.utcnow().isoformat()
    summary = "SCOPE_CONFLICT: Policy excludes this page.\nSee robots metadata."
    receipt = {"investigation": {"body": summary, "state": "no_change", "checks": "not_run", "recorded_at": stamp}}
    pause = findings.NO_CHANGE + "Policy excludes this page."
    conn.execute("UPDATE job SET status='paused',output=?,error=? WHERE id=?", (json.dumps(receipt), pause, jid))
    missions.pause(conn, mid, pause)
    base = f"http://127.0.0.1:{config.cfg()['port']}"
    client = TestClient(web.create_app(), base_url=base)
    auth = {"X-CC-Token": (config.db_path().parent / "web.token").read_text().strip(), "Origin": base}
    route = f"/api/missions/{mid}/retry-finding"
    data = dict(app="demo", job_id=jid, recorded_at=stamp, evidence="See the signed policy.")
    assert current(conn, mid)["checks"] == "not_run"
    assert client.post(route, json=data).status_code == 403
    for extra, status in [({"app": "other"}, 404), ({"recorded_at": "old"}, 409), ({"job_id": "other"}, 409),
                          ({"evidence": "   "}, 409), ({"evidence": "x" * 1001}, 422)]:
        assert client.post(route, headers=auth, json={**data, **extra}).status_code == status
    assert client.post(route, headers=auth, json=data).status_code == 409  # worker not installed
    jobs.handler("demo.code", gated=True)(lambda ctx: {})
    db.set_setting(conn, "stop", "1")
    assert client.post(route, headers=auth, json=data).status_code == 409
    db.set_setting(conn, "stop", "0")
    db.add_spend(conn, "apify", 2, app="demo", mission_id=mid)
    assert client.post(route, headers=auth, json=data).status_code == 409
    conn.execute("DELETE FROM spend WHERE mission_id=?", (mid,))
    conn.execute("UPDATE job SET input=? WHERE id=?", ('{"extra":1}', jid))
    assert client.post(route, headers=auth, json=data).status_code == 409
    conn.execute("UPDATE job SET input='{}' WHERE id=?", (jid,))
    assert current(conn, mid)["recorded_at"] == stamp
    assert client.post(route, headers=auth, json=data).json() == {"ok": True, "status": "running"}
    assert client.post(route, headers=auth, json=data).status_code == 409


def test_older_excerpt_remains_a_finding(conn):
    mid, jid = started(conn, "demo.code")
    excerpt = "Investigation found a guard."
    pause = findings.LEGACY + ". It said: " + excerpt
    conn.execute("UPDATE job SET status='paused',error=? WHERE id=?", (pause, jid))
    missions.pause(conn, mid, pause)
    assert current(conn, mid)["body"] == excerpt and current(conn, mid)["category"] == "unclassified"
    with pytest.raises(ValueError, match="new evidence"):
        missions.resume(conn, mid)


def test_stopped_mission_stays_stopped(conn):
    def finish_after_stop(ctx):
        missions.kill(conn, ctx.job["mission_id"], "owner canceled")
        raise findings.NoCodeChange("ALREADY_SATISFIED: No edits needed.")
    jobs.handler("demo.code", gated=True)(finish_after_stop)
    mid, _ = started(conn, "demo.code")
    jobs.run_due(conn)
    assert missions._get(conn, mid)["status"] == "killed" and not current(conn, mid)


def test_downstream_runs_only_after_success_and_preview_stays_in_place(conn):
    mid, jid = started(conn, "demo.code")
    @jobs.handler("demo.code", gated=True)
    def investigate(ctx):
        raise findings.NoCodeChange("MISSING_EVIDENCE: Need a trace.")
    downstream = jobs.enqueue(conn, "next", {}, seq=1, app="demo", mission_id=mid)
    jobs.handler("next")(lambda ctx: {})
    missions.pause(conn, mid, "preview")
    jobs.run_due(conn)
    assert current(conn, mid)["mode"] == "finding" and job(conn, downstream)["status"] == "paused"
    assert findings.retry(conn, *attempt(conn, mid), "Trace 123.") == "running"
    assert job(conn, downstream)["status"] == "paused"
    with pytest.raises(ValueError, match="not paused"):
        missions.resume(conn, mid)
    jobs.handler("demo.code", gated=True)(lambda ctx: {"changed": True})
    jobs.run_due(conn)
    assert job(conn, jid)["status"] == "done" and job(conn, downstream)["status"] in ("queued", "done")  # the runner now claims a released step in the same pass
    assert missions._get(conn, mid)["pause_reason"] == "preview"


def test_manual_report_from_engine_queue_and_retry_prompt(conn):
    mid, jid = started(conn, "web.handoff", {"task": "sitemap"})
    @jobs.handler("web.handoff", gated=True)
    def write_brief(ctx):
        raise jobs.PauseMission(findings.HANDOFF + "brief.md")
    jobs.run_due(conn)
    base = f"http://127.0.0.1:{config.cfg()['port']}"
    client = TestClient(web.create_app(), base_url=base)
    auth = {"X-CC-Token": (config.db_path().parent / "web.token").read_text().strip(), "Origin": base}
    def payload():
        return {"app": "demo", "job_id": jid, "recorded_at": current(conn, mid)["recorded_at"]}
    actions = f"/api/missions/{mid}"
    report = {**payload(), "report": "SCOPE_CONFLICT: robots excludes this page."}
    assert client.post(actions + "/coding-finding", json=report).status_code == 403
    assert client.post(actions + "/coding-finding", headers=auth, json=report).json()["status"] == "paused"
    def card():
        return next(m for m in client.get("/api/v1/queue").json()["paused"] if m["id"] == mid)
    assert "robots excludes this page" in json.dumps(card())
    assert "retry_evidence" in [a["op"] for a in card()["actions"]] and not {"resume", "retry", "go"} & {a["op"] for a in card()["actions"]}
    assert client.post(actions + "/resume", headers=auth).status_code == 409
    retry = {**payload(), "evidence": "Eligible pages are listed in commit 22."}
    approved = missions._get(conn, mid)["approved_sig"]
    conn.execute("UPDATE mission SET approved_sig='stale' WHERE id=?", (mid,))
    assert client.post(actions + "/retry-finding", headers=auth, json=retry).status_code == 409
    conn.execute("UPDATE mission SET approved_sig=? WHERE id=?", (approved, mid))
    assert client.post(actions + "/retry-finding", headers=auth, json=retry).json()["status"] == "paused"
    assert retry["evidence"] in json.dumps(card())


# ---- one tolerant classifier -----------------------------------------------------------------------------------------------------

SITEMAP_BODY = ("I made no change. The brief's precondition fails: the `/watch` pages are deliberately not indexable.\n\n**What I inspected**\n- `src/app/sitemap.ts`\n"
                "**What I found**\n- **Both page types are `noindex`.** The canonicals are self-referencing.\n")
BILLING_BODY = ("I made no code change, because I found no fault in this repo. The checks (`flutter analyze && flutter test`) weren't run, since nothing changed.\n\n"
                "**What I found**\n- The app does send purchase events t")


def test_the_two_live_findings_are_classified_by_what_they_say():
    assert findings.describe(SITEMAP_BODY) == ("scope_conflict", "I made no change. The brief's precondition fails: the /watch pages are deliberately not indexable.")
    cat, reason = findings.describe(BILLING_BODY)
    assert cat == "already_satisfied" and reason.startswith("I made no code change, because I found no fault in this repo.")


@pytest.mark.parametrize("text, want", [
    ("SCOPE_CONFLICT: both routes forbid it", ("scope_conflict", "both routes forbid it")),
    ("**SCOPE_CONFLICT:** both routes forbid it", ("scope_conflict", "both routes forbid it")),
    ("## already_satisfied - the page is there", ("already_satisfied", "the page is there")),
    ("> `Missing Evidence`: need the trace", ("missing_evidence", "need the trace")),
    ("\n\n  **ALREADY_SATISFIED**\nThe behaviour is present.", ("already_satisfied", "The behaviour is present.")),
    ("Summary\nAlready present in the repo: nothing to add.", ("already_satisfied", "Summary")),
    ("Done. It conflicts with the existing guard tests, and the data is already present.", ("unclassified", "Done. It conflicts with the existing guard tests, and the data is already present.")),
    ("I looked around and changed nothing.", ("unclassified", "I looked around and changed nothing.")),
    ("", ("unclassified", "The coding session left no explanation.")),
    ("one\ntwo\nthree\nfour\nSCOPE_CONFLICT: too far down to count", ("unclassified", "one")),
])
def test_the_classifier_ignores_markdown_case_and_position_but_stays_conservative(text, want):
    assert findings.describe(text) == want


def test_a_finding_is_one_shape_whoever_wrote_it(conn):
    @jobs.handler("demo.code", gated=True)
    def implement(ctx):
        raise findings.NoCodeChange("**SCOPE_CONFLICT:** policy says no")
    mid, _ = started(conn, "demo.code")
    jobs.run_due(conn)
    f = findings.report(conn, mid)
    assert (f["mode"], f["state"], f["category"], f["reason"], f["historical_excerpt"]) == ("finding", "no_change", "scope_conflict", "policy says no", False)
    assert findings.report(conn, "m_missing") is None and findings.view(conn, missions._get(conn, mid)) == f
