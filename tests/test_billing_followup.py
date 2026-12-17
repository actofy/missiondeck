import json
from datetime import datetime, timedelta, timezone

import pytest

from cc import billing_followup as follow, db, ledger, missions, product, release_checks
from cc import billing_review  # register the real workers before the per-test handler snapshot

APP = "demo"


@pytest.fixture
def clock(monkeypatch):
    time = [datetime(2026,12,7,4,10,tzinfo=timezone.utc)]
    monkeypatch.setattr(db,"utcnow",lambda:time[0])
    return time


def baseline(conn):
    mid = missions.create(conn,app=APP,lane="pipeline",title="Review",card={"steps":[]},status="paused")
    proof = {"checked_at":db.iso(),"tracking_complete":True,"posthog":{"local_collection":{"matches":True,"stored_rows":450}}}
    db.set_fact(conn,APP,"billing:reconciliation","evidence",proof,proof["checked_at"],"provider review")
    ledger.emit(conn,mid,"check","Baseline",data={"review_kind":"billing_provider_review","receipt":"billing-90-day-backfill-v1","review":proof})
    return mid


def stub(monkeypatch,expected,delivery="confirmed"):
    calls=[]
    def read(app,start,stop):
        calls.append((app,start,stop))
        return {(start+timedelta(days=i)).date().isoformat(): expected.get((start+timedelta(days=i)).date().isoformat(),0)
                for i in range((stop-start).days)}
    monkeypatch.setattr(follow,"_provider_days",read)
    monkeypatch.setattr(follow,"_delivery",lambda app,start,stop:{"state":delivery,"summary":"Sampled observations."})
    return calls


def record_day(conn,day,num):
    db.upsert_metric(conn,APP,day,"posthog","first_purchases",num)


def due(conn,mid,clock):
    clock[0]=db.parse_iso(follow.status(conn,APP,mid)["due_at"])


def test_followup_is_scoped_to_trusted_preexisting_baseline_and_new_complete_days(conn,clock,monkeypatch):
    mid=baseline(conn)
    with pytest.raises(ValueError):
        follow.attach(conn,"outreach",mid)
    other=missions.create(conn,app=APP,lane="pipeline",title="No receipt",card={"steps":[]})
    with pytest.raises(ValueError):
        follow.attach(conn,APP,other)
    calls=stub(monkeypatch,{"2026-12-08":1})
    plan=follow.attach(conn,APP,mid)
    assert plan["state"]=="pending" and plan["scope"]=="local_collector_verification"
    assert plan==follow.attach(conn,APP,mid)
    assert plan["due_at"]=="2026-12-09T06:00:00Z"
    assert not follow.run_due(conn) and not calls
    due(conn,mid,clock)
    db.set_setting(conn,"stop","1")
    assert not follow.run_due(conn) and not calls
    db.set_setting(conn,"stop","0")
    record_day(conn,"2026-12-07",1000)  # Baseline UTC day is strictly outside the initial observation.
    record_day(conn,"2026-12-08",1)
    assert follow.run_due(conn)=="confirmed" and len(calls)==1
    proof=follow.status(conn,APP,mid)
    assert proof["window_start"]=="2026-12-08T00:00:00Z" and proof["window_end"]=="2026-12-09T00:00:00Z"
    assert proof["collector"]["posthog_person_days"]==1 and proof["delivery"]["state"]=="confirmed"
    assert not proof["due_at"] and not follow.run_due(conn)
    assert conn.execute("SELECT status FROM mission WHERE id=?",(mid,)).fetchone()[0]=="paused"
    assert conn.execute("SELECT count(*) FROM spend").fetchone()[0]==0


def test_no_events_or_current_source_failure_is_inconclusive_after_bounded_observation(conn,clock,monkeypatch):
    mid=baseline(conn)
    follow.attach(conn,APP,mid)
    calls=stub(monkeypatch,{},delivery="missing")
    for i in range(follow.MAX_ATTEMPTS):
        due(conn,mid,clock)
        # A real routine collection when no post-fix consumers purchased.
        record_day(conn,(clock[0].date()-timedelta(days=1)).isoformat(),0)
        assert follow.run_due(conn)==("inconclusive" if i==follow.MAX_ATTEMPTS-1 else "waiting")
    state=follow.status(conn,APP,mid)
    assert "No eligible paid events" in state["collector"]["summary"] and not state["due_at"]
    assert len(calls)==follow.MAX_ATTEMPTS and not follow.run_due(conn)


def test_new_collector_pass_without_receipt_never_verifies_delivery(conn,clock,monkeypatch):
    mid=baseline(conn)
    follow.attach(conn,APP,mid)
    stub(monkeypatch,{"2026-12-08":1},delivery="unsupported")
    due(conn,mid,clock)
    record_day(conn,"2026-12-08",1)
    assert follow.run_due(conn)=="waiting"
    state=follow.status(conn,APP,mid)
    assert state["collector"]["state"]=="confirmed" and state["delivery"]["state"]=="unsupported"


def test_confirm_regression_only_after_same_count_differs_across_new_collections(conn,clock,monkeypatch):
    mid=baseline(conn)
    follow.attach(conn,APP,mid)
    stub(monkeypatch,{"2026-12-08":3})
    due(conn,mid,clock)
    assert follow.run_due(conn)=="waiting"
    assert follow.status(conn,APP,mid)["collector"]["missing_days"]==["2026-12-08"]
    record_day(conn,"2026-12-08",0)
    due(conn,mid,clock)
    assert follow.run_due(conn)=="waiting"
    due(conn,mid,clock)
    assert follow.run_due(conn)=="waiting"  # Same stale collection cannot corroborate itself.
    due(conn,mid,clock)
    record_day(conn,"2026-12-08",0)
    assert follow.run_due(conn)=="regressed"
    assert follow.status(conn,APP,mid)["delivery"]["state"]=="confirmed"


def test_stopped_card_and_provider_errors_do_not_leak_or_repeat(conn,clock,monkeypatch):
    mid=baseline(conn)
    follow.attach(conn,APP,mid)
    def unavailable(*args):
        raise RuntimeError("private-provider-identifier")
    monkeypatch.setattr(follow,"_provider_days",unavailable)
    monkeypatch.setattr(follow,"_delivery",unavailable)
    due(conn,mid,clock)
    assert follow.run_due(conn)=="waiting"
    assert "private-provider" not in json.dumps(follow.status(conn,APP,mid))
    conn.execute("UPDATE mission SET status='killed' WHERE id=?",(mid,))
    due(conn,mid,clock)
    follow.run_due(conn)
    assert follow.status(conn,APP,mid)["state"]=="cancelled"


def test_release_acceptance_gates_and_persistence_are_bound_to_confirmed_child(conn,clock,monkeypatch):
    parent=missions.create(conn,app=APP,lane="product",title="Check",card={"template":"billing.reconcile","steps":[]},status="paused")
    card={"template":"pipeline.fix","lane":"pipeline","why":"Verify collector behavior","engineering":{"repo":"command-center","billing_check":"posthog_paid_events","billing_parent_id":parent},
          "result":"Fix omitted purchase events","steps":[{"type":"product.handoff"}]}
    mid=missions.create(conn,app=APP,lane="pipeline",title="Fix",card=card,parent_id=parent,status="running")
    conn.execute("UPDATE mission SET approved_sig=card_sig WHERE id=?",(mid,))
    monkeypatch.setattr(missions,"work_delivered",lambda conn,id,card:True)
    with pytest.raises(ValueError):
        follow.attach(conn,APP,mid)
    rec={"version":"1.1","commit":"a"*40,"shipped_at":db.iso()}
    db.set_fact(conn,APP,f"shipped:{mid}","release",rec,db.iso(),"owner")
    db.set_fact(conn,APP,f"shipped:{mid}","acceptance",{"passed":True,"version":"1.1","checked_at":db.iso()},db.iso(),"owner")
    assert release_checks.review_due(conn,APP)==[]
    assert follow.status(conn,APP,mid)["scope"]=="collector_release"
    due(conn,mid,clock)
    # The software release, acceptance and elapsed wait alone cannot close a collector bug with no post-fix observation.
    assert release_checks.review_due(conn,APP)==[]
    assert product.verification_for(conn,APP,mid)["state"]=="awaiting_collector"
    stub(monkeypatch,{"2026-12-08":1},delivery="missing")
    record_day(conn,"2026-12-08",1)
    assert follow.run_due(conn)=="waiting"
    assert release_checks.review_due(conn,APP)==[mid]
    result=json.loads(conn.execute("SELECT result FROM mission WHERE id=?",(mid,)).fetchone()[0])
    assert result["collector_check"]["state"]=="confirmed" and result["release"]["version"]=="1.1"
    assert follow.status(conn,APP,mid)["delivery"]["state"]=="missing"


def test_new_signed_plan_requires_actual_successful_provider_read_before_monitoring(conn,clock):
    from cc import billing_scope
    card={"template":"billing.reconcile","steps":[{"type":"billing.evidence","input":{"repair_scope":{"app":APP,"predicate":billing_scope.TAG}}}]}
    mid=missions.create(conn,app=APP,lane="product",title="Investigate",card=card,status="running")
    conn.execute("UPDATE mission SET approved_sig=card_sig WHERE id=?",(mid,))
    evidence={"checked_at":db.iso(),"tracking_complete":True, "posthog":{"local_collection":{"stored_rows":5,"expected_rows":5,"matches":True}}}
    sql="INSERT INTO job(id,mission_id,app,type,status,output,dry_run) VALUES('j_e',?,?,'billing.evidence','done',?,1)"
    conn.execute(sql,(mid,APP,json.dumps({"evidence":evidence})))
    with pytest.raises(ValueError):
        follow.attach(conn,APP,mid)
    conn.execute("UPDATE job SET dry_run=0,output=?", (json.dumps({"evidence":{**evidence,"repair_required":True}}),))
    with pytest.raises(ValueError):
        follow.attach(conn,APP,mid)
    conn.execute("UPDATE job SET output=?", (json.dumps({"evidence":evidence}),))
    assert follow.attach(conn,APP,mid)["scope"]=="billing_plan_observation"


def test_lost_worker_lease_bounds_crash_retries_and_blocks_duplicate_observations(conn,clock,monkeypatch):
    mid=baseline(conn)
    follow.attach(conn,APP,mid)
    due(conn,mid,clock)
    for i in range(follow.MAX_ATTEMPTS):
        assert follow._claim(conn,db.utcnow())
        assert not follow._claim(conn,db.utcnow())
        clock[0] += timedelta(minutes=11)
    assert not follow._claim(conn,db.utcnow())
    final=follow.status(conn,APP,mid)
    assert final["state"]=="inconclusive" and not final["due_at"]
    assert final["attempts"]==follow.MAX_ATTEMPTS


def test_owner_stop_during_read_cannot_turn_the_task_into_a_success(conn,clock,monkeypatch):
    mid=baseline(conn)
    follow.attach(conn,APP,mid)
    due(conn,mid,clock)
    stub(monkeypatch,{"2026-12-08":1})
    record_day(conn,"2026-12-08",1)
    def stop(app,start,until):
        conn.execute("UPDATE mission SET status='killed' WHERE id=?",(mid,))
        return {"state":"confirmed","summary":"Sample passed"}
    monkeypatch.setattr(follow,"_delivery",stop)
    assert follow.run_due(conn)=="cancelled"
