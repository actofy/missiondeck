"""The original billing request follows the repair and its production evidence."""
import json
from types import SimpleNamespace

import pytest

from cc import billing, billing_followup, billing_review, billing_scope, db, decision_work, jobs, llm, missions, phase, preflight, product, states, templates, tplset



@pytest.fixture(autouse=True)
def agent_on(conn):
    """The coding agent is off by default (REVIEW R37); these tests are about the repair flow that uses it, so the owner has switched it on."""
    tplset.save(conn, "pipeline.fix", {"agent": True})


def job(conn, mid, step):
    return conn.execute("SELECT * FROM job WHERE mission_id=? AND type=?",(mid,step)).fetchone()


def read(conn, mid):
    return json.loads(missions._get(conn,mid)["result"])


def investigate(conn, monkeypatch, classified=True, defect=True, scoped=False, cap=None):
    # Stop at the provider assessment. This suite exercises orchestration with no repository or model subprocess.
    def fake_child_work(ctx):
        raise jobs.HoldJob("A simulated repair is waiting for its tests.")
    monkeypatch.setitem(jobs._HANDLERS, "agent.code", (fake_child_work, True))
    monkeypatch.setitem(jobs._HANDLERS, "product.handoff", (fake_child_work, False))
    count = []
    evidence = {"summary":"Original provider assessment.", "next":[], "limitations":[],
                "classification_complete":classified,"tracking_complete":True,
                "posthog":{"local_collection":{"matches":not defect,"stored_rows":450, "expected_rows":450}},
                "checked_at":db.iso()}
    if defect:
        evidence.update(repair={"confirmed":True,"code":billing_scope.TAG,"repo":"command-center","title":"Fix the collector filter",
                                "evidence":"Direct query finds two eligible payments while the scoped collector returns zero.",
                                "check":"Repeat this scoped query in production."})
    monkeypatch.setattr(preflight,"check",lambda *a:{"ok":True,"items":[]})
    monkeypatch.setattr(billing,"billing_evidence", lambda *a,**kw:evidence)
    def assess(*a,**kw):
        count.append(kw["mission_id"])
        if cap:
            raise llm.CapExceeded(cap)
        return SimpleNamespace(parsed=billing_review.Assessment(interpretation="Checked active production receipts.",
                           recommended_check="Verify new receipts."),model="test",trace_id=None)
    monkeypatch.setattr(llm,"call",assess)
    card = templates.build_card(conn,"demo",templates.Draft(template="billing.reconcile",title="Verify purchase tracking",why="Confirm delivery"))
    raw = card.model_dump()
    # Choose the exact scope as it existed at approval. Empty scope is the original investigation-only template.
    if scoped:
        scope = billing_scope.offer(conn,"demo")
        assert scope
        raw = billing_scope.include(raw,scope)
    mid=missions.create(conn,app="demo",lane=card.lane,title=card.result,card=raw)
    missions.decide(conn,mid,"yes",missions.card_sig(raw))
    missions.start(conn,mid)
    for _ in range(3):
        jobs.run_due(conn,limit=1)
    assert count==[mid]
    return mid, count


def recorded_release(conn, child, monkeypatch, *, include_proof=True):
    row = missions._get(conn,child)
    if row["status"]=="waiting":
        missions.decide(conn,child,"yes",row["card_sig"])
        missions.start(conn,child)
    conn.execute("UPDATE job SET status='done',error=NULL WHERE mission_id=?", (child,))
    conn.execute("UPDATE mission SET status='running',pause_reason=NULL WHERE id=?", (child,))
    if not include_proof:
        # Import an invalid historical closure, which the current gate correctly refuses to create.
        conn.execute("UPDATE mission SET status='done',result=? WHERE id=?",(json.dumps({"summary":"Closed by earlier worker."}),child))
        return
    rec = product.mark_shipped(conn,child,version="3",pr_url="https://example.com/pull/123",checks="Repository tests passed.")
    accept = product.record_acceptance(conn,child,version="3",summary="Production totals include the two eligible records.",
                                      passed=True,reference="https://checks.example/run/123")
    rec=product.release_for(conn,"demo",child)
    from datetime import timedelta
    clock=db.utcnow()+timedelta(days=2)
    monkeypatch.setattr(db,"utcnow",lambda:clock)
    monkeypatch.setattr(billing_followup,"status",lambda *a:{"state":"waiting","collector":{"state":"confirmed"}})
    missions.finish(conn,child,{"release":rec,"acceptance":accept,"verified_at":db.iso(),"summary":"Release verified."})


def test_read_only_parent_tracks_approved_repair_until_feature_and_delivery_are_proven(conn, monkeypatch):
    parent, calls = investigate(conn,monkeypatch)
    report=read(conn,parent); child=report["repair_task_id"]
    assert report["repair_state"]=="awaiting_approval" and not report["repair_verified"]
    assert missions._get(conn,parent)["pause_reason"]==billing_review.TRACK
    assert phase.of(conn,missions._get(conn,parent))["phase"]=="results"
    with pytest.raises(ValueError,match="linked repair"):
        missions.resume(conn,parent)
    with pytest.raises(ValueError,match="operator evidence"):
        decision_work.record_review(conn,parent,"someone said it is fixed","ref")
    assert not billing_review.refresh_linked(conn,"outreach")
    recorded_release(conn,child,monkeypatch)
    progress={"state":"waiting"}
    monkeypatch.setattr(billing_followup,"status",lambda c,app,mid: dict(progress))
    billing_review.refresh_linked(conn)
    assert read(conn,parent)["repair_state"]=="awaiting_delivery"
    assert not read(conn,parent)["repair_verified"] and missions._get(conn,parent)["status"]=="paused"
    progress.update(state="regressed")
    billing_review.refresh_linked(conn)
    ended=missions._get(conn,parent)
    assert ended["pause_reason"].startswith(states.BILLING_ENDED) and ended["pause_reason"]!=billing_review.TRACK
    assert phase.of(conn,ended)["phase"]!="blocked"  # the owner is told and has a button, not a refused Resume
    assert missions.resume(conn,parent) is not None  # Resume is accepted
    jobs.run_due(conn)
    assert missions._get(conn,parent)["pause_reason"].startswith(states.BILLING_ENDED)  # and it ends at the same honest reason
    progress.update(state="confirmed")
    db.set_setting(conn,"stop","1")
    assert not billing_review.refresh_linked(conn) and missions._get(conn,parent)["status"]=="paused"
    db.set_setting(conn,"stop","0")
    assert billing_review.refresh_linked(conn)==[parent]
    final=read(conn,parent)
    assert final["repair_verified"] and final["delivery_verified"] and final["code_changed"]
    assert final["repair_proof"]["acceptance"]["version"]=="3" and final["repair_task_id"]==child
    assert missions._get(conn,parent)["status"]=="done" and not missions._get(conn,parent)["pause_reason"]
    assert job(conn,parent,"billing.assess")["status"]=="done"
    assert not billing_review.refresh_linked(conn) and calls==[parent]


def test_repair_cannot_resolve_missing_account_classification(conn,monkeypatch):
    parent,calls=investigate(conn,monkeypatch,classified=False)
    child=read(conn,parent)["repair_task_id"]
    recorded_release(conn,child,monkeypatch)
    monkeypatch.setattr(billing_followup,"status",lambda *a: {"state":"confirmed"})
    assert not billing_review.refresh_linked(conn)
    assert missions._get(conn,parent)["pause_reason"]==billing_review.WAIT
    assert read(conn,parent)["needs_evidence"] and read(conn,parent)["repair_verified"]
    decision_work.record_review(conn,parent,"Account classification remains unknown.","workspace/audit/1")
    jobs.run_due(conn)
    done=missions._get(conn,parent)
    assert done["status"]=="done" and done["verdict"]=="inconclusive"
    assert calls==[parent] and read(conn,parent)["operator_receipt"]["reference"]=="workspace/audit/1"


@pytest.mark.parametrize("ending, repair_state",[("decline","declined"),("closed_without_proof","missing_release_proof"),("different_parent","missing_child"),("changed_plan","scope_changed")])
def test_unresolved_or_unrelated_child_cannot_close_parent(conn,monkeypatch,ending,repair_state):
    parent,calls=investigate(conn,monkeypatch)
    child=read(conn,parent)["repair_task_id"]
    if ending=="decline":
        m=missions._get(conn,child)
        missions.decide(conn,child,"no",m["card_sig"],reason="No release requested.")
    elif ending=="closed_without_proof":
        recorded_release(conn,child,monkeypatch,include_proof=False)
    elif ending=="different_parent":
        conn.execute("UPDATE mission SET parent_id=NULL WHERE id=?",(child,))
    else:
        conn.execute("UPDATE mission SET card=json_set(card,'$.result','Something else') WHERE id=?",(child,))
    assert not billing_review.refresh_linked(conn)
    assert read(conn,parent)["repair_state"]==repair_state and not read(conn,parent)["repair_verified"]
    assert missions._get(conn,parent)["status"]=="paused" and calls==[parent]


def test_enabling_repair_template_can_stage_missing_child_without_a_second_assessment(conn,monkeypatch):
    tplset.save(conn,"pipeline.fix",{"agent":False})
    parent,calls=investigate(conn,monkeypatch)
    assert read(conn,parent)["repair_state"]=="unassigned" and not read(conn,parent).get("repair_task_id")
    tplset.save(conn,"pipeline.fix",{"agent":True})
    billing_review.refresh_linked(conn)
    child=read(conn,parent)["repair_task_id"]
    assert read(conn,parent)["repair_state"]=="awaiting_approval"
    billing_review.refresh_linked(conn)
    assert conn.execute("SELECT count(*) FROM mission WHERE parent_id=?",(parent,)).fetchone()[0]==1
    assert not job(conn,child,"agent.code") and calls==[parent]


def test_clean_snapshot_requires_new_delivery_on_an_explicit_end_to_end_card(conn,monkeypatch):
    progress={"state":"pending","version":None}
    monkeypatch.setattr(billing_followup,"status",lambda *a: dict(progress))
    parent,calls=investigate(conn,monkeypatch,defect=False,scoped=True)
    r=read(conn,parent)
    assert r["repair_state"]=="awaiting_delivery" and not r["delivery_verified"] and not r["code_changed"]
    assert not r.get("repair_task_id") and missions._get(conn,parent)["status"]=="paused"
    progress.update(state="inconclusive")
    assert not billing_review.refresh_linked(conn) and read(conn,parent)["repair_state"]=="inconclusive"
    progress.update(state="confirmed")
    assert billing_review.refresh_linked(conn)==[parent]
    r=read(conn,parent)
    assert r["delivery_verified"] and not r["code_changed"] and not r["repair_verified"]
    assert "No code change was required" in r["summary"] and calls==[parent]


def test_matching_scoped_defect_starts_the_signed_child_once(conn,monkeypatch):
    parent, calls = investigate(conn,monkeypatch,scoped=True)
    linked = read(conn,parent)
    child_id = linked["repair_task_id"]
    child = missions._get(conn,child_id)
    assert child["approved_sig"] == linked["repair_plan_signature"]
    assert job(conn,child_id,"agent.code") and child["status"] in {"paused","running"}
    assert missions._get(conn,parent)["pause_reason"] == billing_review.TRACK
    billing_review.refresh_linked(conn)
    assert calls == [parent]
    assert conn.execute("SELECT count(*) FROM mission WHERE parent_id=?",(parent,)).fetchone()[0] == 1


def test_history_restores_the_original_title_only_from_a_saved_matching_prefix(conn):
    from cc import api
    full = "Are the payers customers and should purchase tracking be fixed first?"
    question = "Which receipts and account records confirm actual customers?"
    c = missions.Card(result=full[:40], why="Check billing",lane="product",steps=[
        missions.Step(type="decision.collect",input={"context":{"question":question,"requested_result":full}})])
    mid=missions.create(conn,app="demo",lane="product",title=full[:40],card=c.model_dump())
    assert api.runs(conn,mid)["title"]==full and api.runs(conn,mid)["source_question"]==question
    conn.execute("UPDATE mission SET title='My own task title' WHERE id=?",(mid,))
    assert api.runs(conn,mid)["title"]=="My own task title"


def test_the_month_cap_during_a_billing_review_reads_as_the_month_cap(conn, monkeypatch):
    mid, _ = investigate(conn, monkeypatch, cap="anthropic cap $60.00: spent $59.99 + worst case $0.10")
    row = missions._get(conn, mid)
    assert row["status"] == "paused" and states.split(row["pause_reason"])[0] == "month_cap"
