"""These tests execute approved jobs against a temporary DB. No provider/agent is called."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from cc import agent, brain, db, jobs, missions, phase, product, tplset


def approve(conn, mid):
    sig = conn.execute("SELECT card_sig FROM mission WHERE id=?", (mid,)).fetchone()[0]
    missions.decide(conn, mid, "yes", sig)
    missions.start(conn, mid)


def mrow(conn, mid):
    return conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()


def test_ordered_work_cannot_bypass_a_failed_dependency_or_lose_its_retry(conn):
    ran = []
    def collect(ctx):
        ran.append("collect")
        if ran.count("collect") == 1:
            raise RuntimeError("unavailable")
        return {"evidence": 37}
    def repair(ctx):
        assert json.loads(ctx.conn.execute("SELECT output FROM job WHERE type='test.collect'").fetchone()[0])["evidence"] == 37
        ran.append("repair")
        return {"summary": "Fix checked"}
    jobs.handler("test.collect", gated=True)(collect)
    jobs.handler("test.repair", gated=True)(repair)
    card = missions.Card(result="Fix after inspecting", lane="product", why="A measured failure",
                         steps=[missions.Step(type="test.collect"),missions.Step(type="test.repair")], run={"retries":1})
    mid = missions.propose(conn, app="demo", card=card)
    approve(conn,mid)
    jobs.run_due(conn)
    # Use an exhausted retry, including the case where a template used an inherited retry policy.
    conn.execute("UPDATE job SET status='failed' WHERE mission_id=? AND type='test.collect'", (mid,))
    for _ in range(2):
        jobs.run_due(conn)
    assert ran == ["collect"] and phase.of(conn,mrow(conn,mid))["need"] == "retry"
    assert not missions.work_delivered(conn,mid,card.model_dump())
    assert len(missions.resume(conn,mid)) == 1
    conn.execute("UPDATE job SET run_after='2000-01-01' WHERE type='test.repair'")
    for _ in range(2):
        jobs.run_due(conn,limit=1)
    assert ran == ["collect","collect","repair"] and missions.work_delivered(conn,mid,card.model_dump())


def test_pipeline_release_and_metric_judging_require_delivered_evidence(conn,monkeypatch):
    now = [datetime(2026,1,10,12,tzinfo=timezone.utc)]
    monkeypatch.setattr(db,"utcnow",lambda:now[0])
    monkeypatch.setattr(brain,"_ask",lambda *a,**k: (_ for _ in ()).throw(brain.llm.CapExceeded("test")))
    for i in range(1,15):
        d=(now[0].date()-timedelta(days=i)).isoformat()
        db.upsert_metric(conn,"demo",d,"posthog","installs",20)
        db.upsert_metric(conn,"demo",d,"posthog","trial_starts",4)
    for metric in ("install_to_trial",None):
        c=missions.Card(result="Checked fix",lane="product" if metric else "pipeline",why="Source evidence",template="product.fix" if metric else "pipeline.fix",
                        steps=[missions.Step(type="product.handoff",input={"repo":"app"})], target_metric=metric,
                        success_at=22,baseline=20,min_sample=30,decide_on="2025-01-01",run={"agent":False})
        def handoff(ctx):
            missions.pause(ctx.conn,ctx.job["mission_id"],missions.HANDOFF_PAUSE+" test brief")
            return {"handoff_path":"isolated"}
        jobs.handler("product.handoff",gated=True)(handoff)
        mid=missions.propose(conn,app="demo",card=c)
        approve(conn,mid)
        assert mid not in brain.judge_due(conn,"demo")
        with pytest.raises(ValueError):
            product.mark_shipped(conn,mid,version="1.1",checks="Build passed")
        jobs.run_due(conn)
        sig=mrow(conn,mid)["approved_sig"]
        with pytest.raises(ValueError,match="checks"):
            product.mark_shipped(conn,mid,version="1.1")
        with pytest.raises(ValueError,match="HTTPS"):
            product.mark_shipped(conn,mid,version="1.1",pr_url="javascript:demo",checks="Build passed")
        rec=product.mark_shipped(conn,mid,version="1.1",checks="Isolated unit and integration checks passed",pr_url="https://git.example/repairs/pull/7")
        assert product.mark_shipped(conn,mid,version="1.1")["shipped_at"]==rec["shipped_at"]
        assert missions.card_sig(json.loads(mrow(conn,mid)["card"]))==sig
        assert mrow(conn,mid)["status"]=="running"
        release=now[0]
        now[0]+=timedelta(days=15)
        assert mid not in brain.judge_due(conn,"demo")
        proof=dict(version="1.1",summary="The deployed checkout emitted exactly one purchase event.",reference="https://ci.example/checkout/runs/123")
        product.record_acceptance(conn,mid,passed=False,**proof)
        assert mid not in brain.judge_due(conn,"demo")
        product.record_acceptance(conn,mid,passed=True,**proof)
        if not metric:
            assert brain.judge_due(conn,"demo")==[mid]
            result=json.loads(mrow(conn,mid)["result"])
            assert result["acceptance"]["passed"] and result["release"]["version"]=="1.1" and "No revenue impact" in result["summary"]
            continue
        # One-sided or old metrics are insufficient even after the decision date.
        for i in range(1,15):
            d=(release.date()+timedelta(days=i)).isoformat()
            db.upsert_metric(conn,"demo",d,"posthog","installs",20)
            if i>1:
                db.upsert_metric(conn,"demo",d,"posthog","trial_starts",6)
        assert brain.judge_due(conn,"demo")==[]
        db.upsert_metric(conn,"demo",(release.date()+timedelta(days=1)).isoformat(),"posthog","trial_starts",6)
        assert brain.judge_due(conn,"demo")==[mid]
        result=json.loads(mrow(conn,mid)["result"])
        assert result["value"]==30 and result["sample"]==280 and result["acceptance"]["reference"]==proof["reference"]


def test_direct_product_proposal_uses_the_selected_template_and_repository(conn):
    tplset.save(conn,"product.fix",{"agent":True})  # the coding agent is off by default (REVIEW R37); the owner has switched it on
    mid=product.quick_fix(conn,"demo",title="Repair the page layout",repo="web",files=["app/page.tsx"])["id"]
    card=json.loads(mrow(conn,mid)["card"])
    assert card["engineering"]["files"]==["app/page.tsx"] and card["template_version"]==1
    assert [s["type"] for s in card["steps"]]==["product.handoff",tplset.AGENT_STEP]
    assert agent.card_repo(card,"demo")["id"]=="web"
    assert agent.card_repo(card,"outreach") is None and agent.find_repo(None,"demo") is None
    with pytest.raises(ValueError,match="No repository"):
        product.quick_fix(conn,"demo",title="Unknown repo",repo="nonexistent")


def test_manual_web_result_requires_a_delivery_receipt_even_when_the_brief_exists(conn):
    from cc import lanes
    c=missions.Card(result="Open a sitemap PR",lane="seo",why="The index lacks the new pages",template="web.sitemap",
                    steps=[missions.Step(type="web.handoff"),missions.Step(type="web.result")],run={"agent":False})
    jobs.handler("web.handoff",gated=True)(lambda ctx: {"handoff":"already-written.md"})
    jobs.handler("web.result",gated=True)(lanes.web_result)
    mid=missions.propose(conn,app="demo",card=c)
    approve(conn,mid)
    jobs.run_due(conn)
    assert mrow(conn,mid)["pause_reason"]==lanes.WEB_RECEIPT
    assert phase.of(conn,mrow(conn,mid))["step"]=="web.result"
    with pytest.raises(ValueError):
        missions.resume(conn,mid)
    with pytest.raises(ValueError,match="pull request's link"):
        lanes.record_web_delivery(conn,mid,"Tests passed","the brief exists")
    lanes.record_web_delivery(conn,mid,"Sitemap regression checks passed","https://github.com/owner/web/pull/22")
    assert mrow(conn,mid)["status"]=="running"
    jobs.run_due(conn)
    assert mrow(conn,mid)["status"]=="running"  # R29: delivered today, so the result waits for day 28
    conn.execute("UPDATE job SET run_after=? WHERE mission_id=? AND type='web.result'",(db.iso(),mid))
    old=db.iso(db.utcnow()-timedelta(days=29))
    db.set_fact(conn,"demo",f"delivery:{mid}","web",{"summary":"Sitemap regression checks passed","reference":"https://github.com/owner/web/pull/22","at":old,"source":"operator"},old,"owner")
    jobs.run_due(conn)
    assert mrow(conn,mid)["status"]=="done"
    result=json.loads(mrow(conn,mid)["result"])
    assert result["delivery"]["source"]=="operator" and result["delivery"]["reference"].endswith("22")
    assert "inconclusive" in result["summary"]
