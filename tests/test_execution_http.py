"""Run the operator's HTTP approval through the real job handlers in an isolated SQLite database."""
from fastapi.testclient import TestClient
from cc import config, db, jobs, missions, registry
from cc.web import create_app

# Register the real handlers before the per-test registry restore fixture snapshots them.
registry.load()


def test_signed_followup_from_archived_answer_runs_collects_and_waits_for_evidence(conn):
    base = f"http://127.0.0.1:{config.cfg()['port']}"
    client = TestClient(create_app(), base_url=base)
    auth = {"Origin": base, "X-CC-Token": (config.db_path().parent / "web.token").read_text().strip()}
    source = missions.propose(conn, app="demo", card=missions.Card(result="Review purchase reporting",
        lane="decision", why="A sale has no attribution", cites=["revenuecat.mrr"], question="Should we review purchase reporting?", steps=[]))
    conn.execute("""UPDATE mission SET status='done',result='{"answered":"yes","summary":"Answered yes"}' WHERE id=?""",(source,))
    db.upsert_metric(conn,"demo","2026-12-06","revenuecat","mrr",17.24)
    preview_url = f"/api/v1/decision-work/{source}"
    approve_url = f"/api/missions/{source}/decision-work"
    params = {"app":"demo","template":"decision.review"}
    assert client.get(preview_url,params={**params,"app":"outreach"}).status_code == 404
    p = client.get(preview_url,params=params).json()
    assert p["historical"] and len(p["plan"]["steps"]) == 2
    body = {"app":"demo","template_id":p["template_id"],"source_signature":p["source_signature"],"plan_signature":p["plan_signature"]}
    assert client.post(approve_url,json=body).status_code == 403
    assert client.post(approve_url,json={**body,"app":"outreach"},headers=auth).status_code == 404
    assert client.post(approve_url,json={**body,"plan_signature":"0"*64},headers=auth).status_code == 409
    assert conn.execute("select count(*) from job").fetchone()[0] == 0
    ok=client.post(approve_url,json=body,headers=auth)
    assert ok.status_code==200,ok.text
    target=ok.json()["tracking_id"]
    assert target != source and client.post(approve_url,json=body,headers=auth).json()["tracking_id"]==target
    assert client.get(preview_url,params=params).json()["tracking_id"]==target
    url=f"/api/v1/runs/{target}"
    def live(): return client.get(url,params={"app":"demo"}).json()
    assert live()["phase"]=="ready" and live()["parent_id"]==source
    jobs.run_due(conn,limit=1)
    run=live()
    assert [(s["type"],s["state"]) for s in run["steps"]]==[("decision.collect","done"),("decision.verify","queued")]
    assert any(e["step"]=="decision.collect" and (e["data"] or {}).get("observations",[{}])[0].get("value")==17.24 for e in run["events"])
    jobs.run_due(conn,limit=1)
    assert live()["need"]=="review_evidence"
    evidence={"app":"demo","summary":"Confirmed invoice in QA reconciliation","reference":"qa-record-21"}
    post=f"/api/missions/{target}/review-evidence"
    assert client.post(post,json={**evidence,"app":"outreach"},headers=auth).status_code==404
    assert client.post(post,json=evidence,headers=auth).status_code==200
    assert live()["phase"]!="done"
    jobs.run_due(conn,limit=1)
    assert live()["phase"]=="done" and "qa-record-21" in live()["outcome"]["summary"]
    assert client.get(f"/api/v1/runs/{source}",params={"app":"demo"}).json()["answer_only"] is True


def test_repair_approval_through_checked_git_change_and_recorded_release(conn, tmp_path, monkeypatch):
    """Real dispatch, local git change, repository check and evidence gates. No external model or remote."""
    import json
    from cc import agent, product, release_checks
    from test_agent import Rig, sh

    from cc import tplset
    tplset.save(conn, "pipeline.fix", {"agent": True})  # off by default (REVIEW R37); the owner has switched it on
    first_run_rule = missions._needs_preview
    rig = Rig(tmp_path, monkeypatch, conn)
    monkeypatch.setattr(missions, "_needs_preview", first_run_rule)
    jobs._HANDLERS["product.handoff"] = (product.handoff_job, True)

    # Keep the real handoff writer, with only its filesystem destination changed.
    class LocalConfig:
        ROOT = tmp_path
        def __getattr__(self, key):
            return getattr(config, key)

    monkeypatch.setattr(product, "config", LocalConfig())
    base = f"http://127.0.0.1:{config.cfg()['port']}"
    client = TestClient(create_app(), base_url=base)
    auth = {"Origin":base,"X-CC-Token":(config.db_path().parent/"web.token").read_text().strip()}
    question = "Should we repair missing PostHog purchase tracking in the app repo?"
    mid = missions.propose(conn, app="demo", card=missions.Card(result="Repair purchase tracking",
        lane="decision", why="Compare the cited source with the reported purchase", cites=["revenuecat.mrr"],question=question,steps=[]))
    db.upsert_metric(conn,"demo","2026-12-06","revenuecat","mrr",17.24)
    p=client.get(f"/api/v1/decision-work/{mid}",params={"app":"demo"}).json()
    body={"app":"demo","template_id":p["template_id"],"source_signature":p["source_signature"],"plan_signature":p["plan_signature"]}
    # Exercise preflight as well. This test's repo check uses the shell's test builtin.
    from cc import connections
    monkeypatch.setattr(connections,"_which",lambda name: f"/usr/bin/{name}")
    response=client.post(f"/api/missions/{mid}/decision-work",json=body,headers=auth)
    assert response.status_code==200,response.text
    assert response.json()["tracking_id"]==mid
    get_run=lambda: client.get(f"/api/v1/runs/{mid}",params={"app":"demo"}).json()
    assert get_run()["phase"]=="ready"
    for _ in range(3):
        jobs.run_due(conn,limit=1)
    assert get_run()["need"]=="preview" and rig.runs()==0  # no exemption: the first agent run of its kind is looked at first (REVIEW R17)
    assert client.post(f"/api/missions/{mid}/resume",json={},headers=auth).status_code==200  # the owner's Go
    for _ in range(3):
        jobs.run_due(conn,limit=1)
    assert get_run()["need"]=="review", (get_run()["phase_why"],[(s["type"],s["state"],s["note"]) for s in get_run()["steps"]])
    handoff=json.loads(conn.execute("SELECT output FROM job WHERE type='product.handoff' AND mission_id=?",(mid,)).fetchone()[0])
    assert question in (config.handoffs_dir()/f"{mid}.md").read_text() and handoff["handoff_path"]
    assert rig.runs()==1 and rig.branches()
    # The real local branch contains the fixture's change. The default branch remains untouched.
    assert sh("git","show",f"{rig.branches()[0]}:feature.txt",cwd=rig.origin)=="yes"
    assert sh("git","rev-parse","main",cwd=rig.origin)==rig.main_sha
    ship=f"/api/missions/{mid}/shipped"
    assert client.post(ship,json={"app":"demo","version":"qa-build-1"},headers=auth).status_code==409
    assert client.post(f"/api/missions/{mid}/resume",json={},headers=auth).status_code==200
    jobs.run_due(conn,limit=1)
    assert get_run()["need"]=="release"
    assert client.post(ship,json={"app":"demo","version":"qa-build-1"},headers=auth).status_code==200
    assert get_run()["phase"]!="done"
    check=f"/api/missions/{mid}/acceptance"
    evidence={"app":"demo","version":"qa-build-1","passed":True,
              "summary":"The production purchase flow emitted one matched event.", "reference":"https://ci.example/run/qa-build-1"}
    assert client.post(check,json=evidence).status_code==403
    assert client.post(check,json={**evidence,"app":"outreach"},headers=auth).status_code==404
    assert client.post(check,json={**evidence,"version":"different"},headers=auth).status_code==409
    assert client.post(check,json={**evidence,"reference":"javascript:alert(1)"},headers=auth).status_code==409
    assert client.post(check,json=evidence,headers=auth).status_code==200
    now=db.utcnow()
    assert release_checks.review_due(conn,"demo")==[]
    from datetime import timedelta
    monkeypatch.setattr(db,"utcnow",lambda: now+timedelta(days=1))
    assert release_checks.review_due(conn,"demo")==[mid]
    assert get_run()["phase"]=="done" and "qa-build-1" in get_run()["outcome"]["summary"]
    assert release_checks.review_due(conn,"demo")==[]


def test_regular_approval_and_first_dispatch_roll_back_together(conn, monkeypatch):
    base = f"http://127.0.0.1:{config.cfg()['port']}"
    client = TestClient(create_app(), base_url=base)
    auth = {"Origin":base,"X-CC-Token":(config.db_path().parent/"web.token").read_text().strip()}
    card=missions.Card(result="Prepare brief",lane="system",why="Test dispatch",steps=[missions.Step(type="decision.collect")]).model_dump()
    mid=missions.create(conn,app="demo",lane="system",title="Prepare brief",card=card)
    def fail(_conn, _mid):
        raise ValueError("Dispatch interrupted")
    monkeypatch.setattr(missions,"start",fail)
    res=client.post(f"/api/missions/{mid}/decide",json={"action":"yes","sig":missions.card_sig(card)},headers=auth)
    assert res.status_code==409 and "Dispatch interrupted" in res.text
    assert tuple(conn.execute("select status,approved_sig from mission where id=?",(mid,)).fetchone()) == ("waiting",None)
    assert not conn.execute("select 1 from job where mission_id=?",(mid,)).fetchone()
