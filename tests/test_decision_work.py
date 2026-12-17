import json
import re
from concurrent.futures import ThreadPoolExecutor

import pytest

from cc import config, db, decision_work as dw, jobs, missions


@pytest.fixture(autouse=True)
def agent_on(conn):
    """The coding agent is off by default (REVIEW R37); these tests are about routing work to it, so the owner has switched it on for the repair templates."""
    from cc import tplset
    for t in ("pipeline.fix", "product.fix"):
        tplset.save(conn, t, {"agent": True})


def question(conn, q="Should we check the store listing?", app="demo"):
    if re.search(r"\b(fix|repair|reconcil)", q, re.I):
        q += " The change is in the app repo."  # a question only routes to a coding template when it names a repo or a file (R23)
    c = missions.Card(lane="decision", result=q, question=q, why="A scoped finding", cites=["mrr"], steps=[])
    return missions.propose(conn, app=app, card=c)


def approve(conn, p):
    return dw.approve_route(conn, p["source_id"], p["template_id"], p["source_signature"], p["plan_signature"])


def row(conn, mid):
    return conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()


def test_fix_preview_routes_to_configured_repo_with_context_and_job_order(conn, tmp_path, monkeypatch):
    from cc import product
    q = "Are the RevenueCat subscribers real? If yes, should we repair the missing PostHog purchase tracking?"
    mid = question(conn, q)
    db.upsert_metric(conn, "demo", db.iso()[:10], "revenuecat", "mrr", 17.24)
    db.upsert_metric(conn, "outreach", db.iso()[:10], "revenuecat", "mrr", 8000)
    p = dw.preview(conn, mid, "pipeline.fix")
    assert p["template_id"] == "pipeline.fix" and p["plan"]["engineering"]["repo"] == "app"
    assert [s["type"] for s in p["plan"]["steps"]][:3] == ["decision.collect","product.handoff","agent.code"]
    prompt = p["plan"]["engineering"]["agent_prompt"]
    assert q in prompt and "17.24" in prompt and "8000" not in prompt and mid in prompt
    assert row(conn, mid)["status"] == "waiting" and not conn.execute("SELECT 1 FROM job").fetchone()
    with pytest.raises(ValueError, match="Choose a workflow"):
        missions.decide(conn, mid, "yes", p["source_signature"])
    # The first local check should catch data drift before this plan starts.
    db.upsert_metric(conn, "demo", db.iso()[:10], "revenuecat", "mrr", 19)
    with pytest.raises(ValueError, match="plan changed"):
        approve(conn, p)
    assert row(conn, mid)["status"] == "waiting"
    p = dw.preview(conn, mid, "pipeline.fix")
    from cc import preflight
    monkeypatch.setattr(preflight, "check", lambda *a: {"ok":True,"items":[]})
    out = approve(conn, p)
    assert out["id"] == mid and out["status"] == "paused" and out["reason"] == "preview" and len(out["jobs"]) >= 3  # no exemption: the first agent run is looked at first and row(conn, mid)["approved_sig"] == p["plan_signature"]
    assert approve(conn, p)["reused"] and dw.preview(conn, mid)["tracking_id"] == mid
    db.upsert_metric(conn, "demo", db.iso()[:10], "revenuecat", "mrr", 22)
    monkeypatch.setattr(product.config, "ROOT", tmp_path)
    jobs.run_due(conn, limit=1)
    jobs.run_due(conn, limit=1)
    text = (config.handoffs_dir()/f"{mid}.md").read_text()
    assert q in text and "Evidence collected by the worker" in text and "= 22" in text
    assert row(conn, mid)["status"] != "done"


def test_recover_answer_into_one_linked_task_and_verify_result(conn):
    mid = question(conn)
    original = row(conn,mid)["card"]
    acknowledge = dw.preview(conn, mid, "answer")
    assert approve(conn, acknowledge)["status"] == "done"
    p = dw.preview(conn,mid,dw.REVIEW)
    assert p["historical"] and p["template_id"] == "decision.review"
    out = approve(conn,p)
    target = out["id"]
    assert target != mid and row(conn,target)["parent_id"] == mid
    assert row(conn,mid)["card"] == original and row(conn,mid)["status"] == "done"
    assert row(conn,target)["status"] == "running" and len(out["jobs"]) == 2
    assert approve(conn,p)["id"] == target and dw.preview(conn,mid,dw.REVIEW)["tracking_id"] == target
    assert len(conn.execute("SELECT id FROM job").fetchall()) == 2
    for _ in range(2):
        jobs.run_due(conn)
    assert row(conn,target)["status"] == "paused" and row(conn,target)["pause_reason"] == dw.WAIT
    with pytest.raises(ValueError,match="evidence"):
        missions.resume(conn,target)
    with pytest.raises(ValueError):
        dw.record_review(conn,target,"Changed the tags"," ")
    assert dw.record_review(conn,target,"Reviewed assigned tags against approved listing","audit-log-42")["status"] == "running"
    assert row(conn,target)["result"] is None
    jobs.run_due(conn)
    assert row(conn,target)["status"] == "done"
    assert json.loads(row(conn,target)["result"])["reference"] == "audit-log-42"
    assert json.loads(conn.execute("SELECT output FROM job WHERE mission_id=? AND type='decision.verify'",(target,)).fetchone()[0])["attestation"] == "operator"


def test_preflight_failure_rolls_back_route_and_events(conn):
    mid = question(conn)
    p = dw.preview(conn,mid,dw.REVIEW)
    raw = row(conn,mid)["card"]
    db.set_setting(conn,"stop","1")
    with pytest.raises(ValueError,match="stop switch"):
        approve(conn,p)
    assert row(conn,mid)["card"] == raw and row(conn,mid)["status"] == "waiting"
    for table in ("job","decision_route"):
        assert not conn.execute("SELECT 1 FROM " + table).fetchone()
    assert not conn.execute("SELECT 1 FROM run_event WHERE kind='start'").fetchone()


def test_concurrent_approvals_returns_one_run(conn):
    mid = question(conn)
    p = dw.preview(conn,mid,dw.REVIEW)
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    def submit():
        c = db.connect(path)
        try:
            return approve(c,p)
        finally:
            c.close()
    with ThreadPoolExecutor(2) as threads:
        a,b = [f.result() for f in [threads.submit(submit),threads.submit(submit)]]
    assert a["id"] == b["id"] == mid and {a["reused"],b["reused"]} == {True,False}
    assert conn.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 2


def test_start_up_leaves_a_legacy_approval_alone_and_a_fact_question_still_answers(conn):
    mid = question(conn, "Should we fix the crash in lib/paywall.dart?")
    conn.execute("UPDATE mission SET status='approved',approved_at=?,approved_sig=card_sig WHERE id=?",(db.iso(),mid))
    db.init_db(conn)
    assert row(conn,mid)["status"] == "approved"  # start-up no longer repairs data (cc/migrate.py); the repair is run on purpose
    assert not conn.execute("SELECT 1 FROM job").fetchone()
    fact = question(conn,"Is the relevant App Store region Canada?")
    p = dw.preview(conn,fact)
    assert p["template_id"] == "answer" and p["plan"] is None and approve(conn,p)["status"] == "done"


def test_missing_repo_offers_manual_route_only_and_bad_signatures_refused(conn):
    mid = question(conn,"Should we fix the analytics pipeline?",app="outreach")
    p = dw.preview(conn,mid)
    assert p["template_id"] == dw.REVIEW and {k["id"] for k in p["options"]} == {"answer",dw.REVIEW}
    with pytest.raises(ValueError,match="available"):
        dw.preview(conn,mid,"pipeline.fix")
    with pytest.raises(ValueError,match="source decision changed"):
        dw.approve_route(conn,mid,dw.REVIEW,"old",p["plan_signature"])

def test_explicit_template_preview_and_ask_before_still_hold_routed_work(conn, monkeypatch):
    from cc import preflight, tplset
    monkeypatch.setattr(preflight, "check", lambda *args: {"ok":True,"items":[]})
    first = question(conn, "Should we repair the PostHog purchase tracking?")
    tplset.save(conn, "pipeline.fix", {"show_me_first": True}, "review every draft in this template")
    p = dw.preview(conn, first)
    out = approve(conn, p)
    assert out["status"] == "paused" and out["reason"] == "preview"
    tplset.save(conn, "pipeline.fix", {"show_me_first": False, "ask_before": ["product.handoff"]}, "hold before the handoff")
    second = question(conn, "Should we repair a different PostHog tracking issue?")
    p = dw.preview(conn, second)
    out = approve(conn, p)
    assert out["status"] == "paused" and out["reason"] == tplset.ASK + "product.handoff"


def test_startup_never_invents_result_for_empty_nondecision_import(conn):
    mid = missions.create(conn, app="demo", lane="product", title="Legacy import", card={"imported":True}, status="running")
    db.init_db(conn)
    assert row(conn,mid)["status"] == "running" and row(conn,mid)["result"] is None


def test_reconciliation_preview_scopes_providers_and_never_runs_on_preview(conn):
    from cc import billing_review, prompt_catalog, templates
    mid = question(conn, "Are the RevenueCat payers real customers and should PostHog tracking be fixed first?")
    today = db.iso()[:10]
    db.upsert_metric(conn, "demo", today, "revenuecat", "payers", 2)
    db.upsert_metric(conn, "outreach", today, "revenuecat", "payers", 789)
    p = dw.preview(conn, mid)
    assert p["template_id"] == billing_review.TEMPLATE
    assert p["plan"]["engineering"] is None and p["plan"]["publishes"] == []
    assert [s["type"] for s in p["plan"]["steps"]] == ["decision.collect","billing.evidence","billing.assess"]
    scope, llm_step = [s["input"] for s in p["plan"]["steps"][1:]]
    assert {"RevenueCat","PostHog","Supabase"} <= set(scope["sources"])
    assert scope["local_snapshot"] == [{"day":today,"source":"revenuecat","metric":"payers","value":2}]
    assert llm_step["max_usd"] == 1 and llm_step["prompt_name"] == billing_review.prompt_for("demo")
    assert any(r["name"] == billing_review.prompt_for("demo") and billing_review.TEMPLATE in r["templates"] for r in prompt_catalog.listing(conn,"demo"))
    assert not conn.execute("SELECT id FROM job").fetchone()
    with pytest.raises(ValueError, match="configured for this workspace"):
        templates.build_card(conn, "outreach", templates.Draft(template=billing_review.TEMPLATE,title="Review payers",why="Check"))
    db.upsert_metric(conn, "demo", today, "revenuecat", "payers", 3)
    with pytest.raises(ValueError, match="plan changed"):
        approve(conn,p)


def test_pause_no_change_offers_fresh_idempotent_billing_continuation(conn, monkeypatch):
    from cc import preflight
    monkeypatch.setattr(preflight, "check", lambda *args: {"ok":True,"items":[]})
    mid = question(conn, "Are RevenueCat payers real customers and should we fix purchase tracking?")
    approve(conn, dw.preview(conn,mid,"answer"))
    pipeline = approve(conn,dw.preview(conn,mid,"pipeline.fix"))["id"]
    old = row(conn,pipeline)["card"]
    reason = "look: the agent made no change. It said: No repository fault located."
    conn.execute("UPDATE mission SET status='paused',pause_reason=? WHERE id=?", (reason,pipeline))
    conn.execute("UPDATE job SET status='paused',error=? WHERE mission_id=? AND type='agent.code'",(reason,pipeline))
    p = dw.preview(conn,pipeline)
    assert dw.can_recover(conn,pipeline) and p["recovery"] and p["root_source_id"] == mid
    assert [s["type"] for s in p["plan"]["steps"]] == ["decision.collect","billing.evidence","billing.assess"]
    assert p["plan"]["steps"][0]["input"]["context"]["prior_run"]["id"] == pipeline
    assert not conn.execute("SELECT id FROM mission WHERE parent_id=?",(pipeline,)).fetchone()
    with pytest.raises(ValueError,match="source changed"):
        dw.approve_route(conn,pipeline,"billing.reconcile",p["source_signature"],row(conn,pipeline)["approved_sig"])
    target = approve(conn,p)["id"]
    assert target != pipeline and row(conn,target)["parent_id"] == pipeline
    assert approve(conn,p)["id"] == target and dw.preview(conn,pipeline)["tracking_id"] == target
    assert row(conn,pipeline)["status"] == "paused" and row(conn,pipeline)["card"] == old
    assert conn.execute("SELECT COUNT(*) FROM mission WHERE parent_id=?",(pipeline,)).fetchone()[0] == 1
    assert json.loads(row(conn,target)["card"])["template"] == "billing.reconcile"


@pytest.mark.parametrize("complete", [False,True])
def test_billing_investigation_collects_then_calls_agent_once_and_reports(conn, monkeypatch, complete):
    from types import SimpleNamespace
    from cc import billing, billing_review, llm, preflight
    monkeypatch.setattr(preflight, "check", lambda *args: {"ok":True,"items":[]})
    events = []
    def read(conn, app, days):
        events.append(("read", app, days))
        return {"summary":"Two recorded subscriptions.","next":["Check internal account classification."],
                "limitations":[] if complete else ["No owner classification available."],
                "classification_complete":complete, "tracking_complete":True}
    def model(role, **kw):
        events.append(("model", kw["app"], kw["max_usd"]))
        assert kw["prompt_name"] == billing_review.prompt_for("demo") and role == "worker"
        assert "Two recorded subscriptions." in kw["user_content"]
        return SimpleNamespace(parsed=billing_review.Assessment(interpretation="Review references.",recommended_check="Compare prod counts."),
                               model="test",trace_id=None)
    monkeypatch.setattr(billing,"billing_evidence",read)
    monkeypatch.setattr(llm,"call",model)
    mid = question(conn, "Are the RevenueCat subscribers genuine customers or owner purchases?")
    p = dw.preview(conn,mid)
    approve(conn,p)
    assert not events and row(conn,mid)["status"] == "running"
    for _ in range(3):
        jobs.run_due(conn)
    assert events == [("read","demo",90),("model","demo",1.0)]
    result = json.loads(row(conn,mid)["result"])
    assert not result["code_changed"] and not result["repair_verified"] and result["needs_evidence"] == (not complete)
    if not complete:
        assert row(conn,mid)["pause_reason"] == billing_review.WAIT
        with pytest.raises(ValueError,match="evidence"):
            missions.resume(conn,mid)
        dw.record_review(conn,mid,"Operator matched sandbox receipts","private-audit-ref")
        jobs.run_due(conn)
        assert len(events) == 2 and "operator_receipt" in json.loads(row(conn,mid)["result"])
    assert row(conn,mid)["status"] == "done"


def test_zero_allowance_cannot_invoke_a_paid_billing_model(conn, monkeypatch):
    from cc import billing, llm, preflight, tplset
    monkeypatch.setattr(preflight, "check", lambda *args: {"ok":True,"items":[]})
    monkeypatch.setattr(billing,"billing_evidence",lambda *args, **kwargs: {"summary":"Pending","limitations":[],"next":[]})
    monkeypatch.setattr(llm,"call",lambda *a,**kw: pytest.fail("model called"))
    tplset.save(conn,"billing.reconcile",{"claude_max_usd":0})
    mid = question(conn, "Are the RevenueCat subscribers genuine customers?")
    approve(conn,dw.preview(conn,mid))
    for _ in range(3):
        jobs.run_due(conn)
    assert row(conn,mid)["status"] == "paused" and "budget" in row(conn,mid)["pause_reason"]


def test_prior_provider_report_is_scoped_dated_and_bound_to_plan(conn):
    from cc import billing_review, templates
    def make(app, at, label, source="provider review"):
        db.set_fact(conn,app,"billing:reconciliation","evidence",{"checked_at":at,"summary":label,
            "supabase":{"status":"ok","external_paid_subscriptions":2},
            "unrelated":"never imported"},at,source)
    q = "Are RevenueCat payers real customers?"
    mid = question(conn,q)
    make("outreach","2026-12-01","other workspace")
    make("demo","2026-12-01","untrusted","user entry")
    assert dw.preview(conn,mid)["plan"]["steps"][1]["input"]["previous_evidence"] is None
    make("demo","2026-12-02","two external payers")
    p = dw.preview(conn,mid)
    prior = p["plan"]["steps"][1]["input"]["previous_evidence"]
    assert prior["summary"] == "two external payers" and prior["checked_at"] == "2026-12-02" and "unrelated" not in prior
    direct = templates.build_card(conn,"demo",templates.Draft(template=billing_review.TEMPLATE,title=q,why=q))
    assert direct.steps[1].input["previous_evidence"] == prior
    make("demo","2026-12-03","updated report")
    with pytest.raises(ValueError,match="plan changed"):
        approve(conn,p)


def test_only_confirmed_source_defect_makes_new_waiting_repair(conn):
    from cc import billing_review
    mid = question(conn)
    def stage(**fields):
        return billing_review._repair_proposal(conn,"demo",mid,{"repair":fields})
    d = {"title":"Fix purchase event filter","repo":"command-center","evidence":"Verified filter excludes paid events.",
         "check":"Confirm a paid external integration event is counted once, and a sandbox event is excluded."}
    assert stage(**d) is None and stage(**{**d,"confirmed":True,"repo":"outreach"}) is None
    child = stage(**d,confirmed=True)
    assert child and stage(**d,confirmed=True) == child
    r = row(conn,child)
    assert r["status"] == "waiting" and r["parent_id"] == mid and r["approved_sig"] is None
    plan = json.loads(r["card"])
    assert plan["engineering"]["repo"] == "command-center" and d["check"] in plan["checks"]
    assert not conn.execute("SELECT id FROM job WHERE mission_id=?",(child,)).fetchone()


def test_model_step_records_real_prompt_receipt_and_cost_with_stub_provider(conn, monkeypatch):
    from types import SimpleNamespace
    from cc import billing, billing_review, llm, preflight
    from test_llm import fake_client
    monkeypatch.setattr(preflight, "check", lambda *args: {"ok":True,"items":[]})
    monkeypatch.setattr(billing, "billing_evidence", lambda *args, **kw: {
        "summary":"Two subscriptions reconciled.","next":[],"limitations":["No personal data."],"checked_at":db.iso(),
        "classification_complete":True,"tracking_complete":True})
    # The real model entry point, prompt resolution, worker, cost check and receipt storage all run.
    # Only the SDK network transport is replaced.
    api = fake_client(json.dumps({"interpretation":"Two subscriptions matched.","recommended_check":"Check the next cohort."})).messages
    monkeypatch.setattr(llm, "_client", lambda *args: SimpleNamespace(messages=api))
    mid = question(conn, "Are the RevenueCat subscribers real customers?")
    p = dw.preview(conn,mid)
    assert approve(conn,p)["status"] == "running"
    for _ in range(3):
        jobs.run_due(conn)
    assert row(conn,mid)["status"] == "done" and row(conn,mid)["result"]
    step = conn.execute("SELECT id FROM job WHERE mission_id=? AND type='billing.assess'",(mid,)).fetchone()
    use = conn.execute("SELECT p.*,s.body FROM prompt_use p JOIN prompt_snapshot s ON p.digest=s.digest WHERE job_id=?",(step["id"],)).fetchone()
    assert use["name"] == billing_review.prompt_for("demo") and "aggregate evidence" in use["body"]
    assert 0 < use["cost_usd"] < p["plan"]["steps"][2]["input"]["max_usd"]
    assert db.fact_at(conn,"demo","billing:reconciliation","evidence")["classification_complete"] is True


def test_repair_requires_coding_agent_budget_and_approval_before_enqueue(conn, monkeypatch):
    from cc import billing_review, preflight, templates, tplset
    parent = templates.build_card(conn,"demo",templates.Draft(template="billing.reconcile",title="Verify billing",why="Check receipts"))
    mid = missions.create(conn,app="demo",lane=parent.lane,title=parent.result,card=parent.model_dump())
    finding = {"repair":{"confirmed":True, "title":"Correct verified collector omission", "repo":"command-center",
                         "evidence":"Scoped audit found eligible people while collector returned zero.",
                         "check":"Replay both queries over identical dates."}}
    tplset.save(conn,"pipeline.fix",{"agent":False})
    assert not billing_review._repair_proposal(conn,"demo",mid,finding)
    tplset.save(conn,"pipeline.fix",{"agent":True,"claude_max_usd":0})
    assert not billing_review._repair_proposal(conn,"demo",mid,finding)
    tplset.save(conn,"pipeline.fix",{"claude_max_usd":2.75})
    child = billing_review._repair_proposal(conn,"demo",mid,finding)
    plan = json.loads(row(conn,child)["card"])
    assert plan["run"]["claude_max_usd"] == 2.75 and plan["engineering"]["verify_metric"] == "first_purchases"
    assert [s["type"] for s in plan["steps"]] == ["product.handoff", "agent.code"]
    assert row(conn,child)["status"] == "waiting" and not conn.execute("SELECT 1 FROM job WHERE mission_id=?",(child,)).fetchone()
    # The assessor binds the exact child signature in its result. Editing a repair or setting an explicit hold restores preview.
    conn.execute("UPDATE mission SET result=? WHERE id=?",(json.dumps({"repair_task_id":child,"repair_plan_signature":missions.card_sig(plan)}),mid))
    monkeypatch.setattr(preflight,"check",lambda *a: {"ok":True, "items":[]})
    missions.decide(conn,child,"yes",missions.card_sig(plan))
    missions.start(conn,child)
    assert (row(conn,child)["status"], row(conn,child)["pause_reason"]) == ("paused", "preview")  # a signed first draft is still looked at first (REVIEW R17)
    assert [r[0] for r in conn.execute("SELECT type FROM job WHERE mission_id=? ORDER BY seq",(child,))]==["product.handoff","agent.code"]
