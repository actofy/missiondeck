import copy
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from cc import billing_scope as bs, collect, db, decision_work, missions, preflight, templates, tplset

STOP = datetime(2026, 11, 5, 1, tzinfo=timezone.utc)



@pytest.fixture(autouse=True)
def agent_on(conn):
    """The coding agent is off by default (REVIEW R37); these tests are about the repair flow that uses it, so the owner has switched it on."""
    tplset.save(conn, "pipeline.fix", {"agent": True})


def plan(conn):
    draft = templates.Draft(template="billing.reconcile",title="Check RevenueCat payers and PostHog tracking",why="Review purchase delivery")
    return bs.include(templates.build_card(conn,"demo",draft).model_dump(),bs.offer(conn,"demo"))


def setup(conn, monkeypatch):
    raw = plan(conn)
    data = raw["steps"][1]["input"]
    data["period_days"] = 3
    mid = missions.propose(conn, app="demo", card=missions.Card.model_validate(raw))
    missions.decide(conn,mid,"yes",missions.card_sig(raw))
    missions.start(conn,mid)
    cutoff=db.iso(STOP)
    expected={(day,m,""):float(m=="first_purchases") for day in ["2026-11-03","2026-11-04","2026-11-05"] for m in bs.SERIES}
    db.upsert_metric(conn,"demo","2026-11-05","posthog","first_purchases",1)
    events=[]
    ctx=SimpleNamespace(conn=conn,input=copy.deepcopy(data),dry_run=False,job={"app":"demo","mission_id":mid,"type":"billing.evidence"},
                        emit=lambda *a,**kw:events.append((a,kw)))
    local={"status":"ok","matches":False,"independent_audit":{"matches":True},"replay_digest":collect.billing_digest(expected),
           "expected_rows":len(expected),"stored_rows":1,"expected_totals":{"first_purchases":3}}
    report={"events_before":cutoff,"summary":"Reviewed the three sources.","period_days":3,"posthog":{"status":"ok","local_collection":local},
            "next":["Refresh the five local billing series for 3 days","Classify the remaining payer"],"tracking_complete":False}
    monkeypatch.setattr(db,"utcnow",lambda:STOP)
    monkeypatch.setattr(collect,"posthog_billing_rows",lambda app,days,cutoff:expected)
    return ctx, report, expected, events


def test_local_repair_is_bounded_and_idempotent(conn,monkeypatch):
    ctx,r,expected,events=setup(conn,monkeypatch)
    for k,n in expected.items():
        if k[0]=="2026-11-05": db.upsert_metric(conn,"demo",k[0],"posthog",k[1],n)
    db.upsert_metric(conn,"outreach","2026-11-03","posthog","first_purchases",23)
    db.upsert_metric(conn,"demo","2026-11-03","posthog","unrelated",9)
    out=bs.reconcile_cache(ctx,r)
    assert out["local_repair"]["rows_updated"]==10 and out["posthog"]["local_collection"]["matches"]
    assert out["next"]==["Classify the remaining payer"] and out["tracking_complete"] and len(events)==1
    assert bs.reconcile_cache(ctx,r)==r and len(events)==1
    assert conn.execute("SELECT value FROM metric_daily WHERE app='outreach'").fetchone()[0]==23
    assert conn.execute("SELECT value FROM metric_daily WHERE metric='unrelated'").fetchone()[0]==9


def test_incomplete_day_and_newer_collection_are_preserved(conn,monkeypatch):
    ctx,r,expected,events=setup(conn,monkeypatch)
    db.upsert_metric(conn,"demo","2026-11-03","posthog","first_purchases",2)
    out=bs.reconcile_cache(ctx,r)
    assert out["local_repair"]["rows_updated"]==9 and out["local_repair"]["rows_remaining"]==5
    assert not out["tracking_complete"] and not out["posthog"]["local_collection"]["matches"]
    assert conn.execute("SELECT count(*) FROM metric_daily WHERE day='2026-11-05'").fetchone()[0]==1
    assert conn.execute("SELECT value FROM metric_daily WHERE day='2026-11-03' AND metric='first_purchases'").fetchone()[0]==2


@pytest.mark.parametrize("case",["unsigned","wrong_scope","source_difference","unverified_collector","failed_collector","changed_rows","readonly","stop","dry"])
def test_cache_is_never_written_from_unapproved_or_unreliable_inputs(conn,monkeypatch,case):
    ctx,r,expected,events=setup(conn,monkeypatch)
    if case=="unsigned": conn.execute("UPDATE mission SET approved_sig='other'")
    if case=="wrong_scope": ctx.input["missing_proof"]="substituted instructions"
    if case=="source_difference": r["repair_required"]=True
    if case=="unverified_collector": r["posthog"]["local_collection"]["independent_audit"]["matches"]=False
    if case=="failed_collector": r["posthog"]["local_collection"]["status"]="unavailable"
    if case=="changed_rows": expected[("2026-11-04","first_purchases","")]=5
    if case=="readonly": ctx.input.pop("repair_scope")
    if case=="stop": db.set_setting(conn,"stop","1")
    if case=="dry": ctx.dry_run=True
    assert bs.reconcile_cache(ctx,r)==r
    assert not events and conn.execute("SELECT count(*) FROM metric_daily").fetchone()[0]==1


def test_approval_binds_price_predicate_repository_and_frozen_child(conn,monkeypatch):
    q="Are the RevenueCat payers real and should PostHog purchase tracking be fixed?"
    mid=missions.propose(conn,app="demo",card=missions.Card(lane="decision",result=q,question=q,why="Provider discrepancy",steps=[]))
    readonly=decision_work.preview(conn,mid)
    scoped=decision_work.preview(conn,mid,include_repair=True)
    assert scoped["includes_repair"] and scoped["plan_signature"]!=readonly["plan_signature"]
    quote=tplset.quote(conn,scoped["plan"])
    assert quote["total_max_usd"]==quote["conditional_repair_usd"]+1
    with pytest.raises(ValueError,match="plan changed"):
        decision_work.approve_route(conn,mid,scoped["template_id"],scoped["source_signature"],readonly["plan_signature"],True)
    monkeypatch.setattr(preflight,"check",lambda *args:{"ok":True,"items":[]})
    decision_work.approve_route(conn,mid,scoped["template_id"],scoped["source_signature"],scoped["plan_signature"],True)
    ev={"repair":{"confirmed":True,"repo":"command-center","code":bs.TAG,"condition":"partial"}}
    child = bs.frozen_child(conn,"demo",mid,ev)
    assert child and "cc/collect.py" in child.engineering["files"]
    assert child.engineering["baseline"] is None and not any("14 days" in s for s in child.checks)
    assert not bs.frozen_child(conn,"outreach",mid,ev)
    assert not bs.frozen_child(conn,"demo",mid,{"repair":dict(ev["repair"],repo="app")})
    assert not bs.frozen_child(conn,"demo",mid,{"repair":dict(ev["repair"],code="other")})
    monkeypatch.setattr(bs,"_repo_binding",lambda app:{"path":"elsewhere"})
    assert not bs.frozen_child(conn,"demo",mid,ev)
