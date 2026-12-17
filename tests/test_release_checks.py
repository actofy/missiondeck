import json
from datetime import timedelta

from cc import config, db, jobs, missions, product, release_checks, worker
from test_agent import rig  # noqa: F401


def test_worker_consumes_only_the_scoped_production_receipt_then_closes_once(rig, monkeypatch):
    conn = rig.conn
    mid = rig.start()
    assert rig.go(mid)["pause_reason"].startswith("review: ")
    m = missions._get(conn, mid)
    job = conn.execute("SELECT output FROM job WHERE mission_id=? AND type='agent.code'", (mid,)).fetchone()
    branch_proof = json.loads(job["output"])
    # The scheduler cannot clear the PR review. No process pushes, deploys, or contacts CI.
    now = db.utcnow()
    clock = [now]
    monkeypatch.setattr(db, "utcnow", lambda: clock[0])
    directory = config.db_path().parent / "release-checks"
    directory.mkdir()
    path = directory / (mid + ".json")
    payload = {"app": "demo", "mission_id": mid, "plan_signature": m["approved_sig"], "environment": "production",
               "criterion": json.loads(m["card"])["result"], "version": "build-31", "pr_url": branch_proof["pr_url"],
               "commit": branch_proof["commit"], "shipped_at": db.iso(now), "checked_at": db.iso(now), "passed": True,
               "summary": "Checkout on build 31 produced a single purchase event.", "reference": "https://ci.example/build/31/check/777"}
    path.write_text(json.dumps(payload))
    assert release_checks.review_due(conn) == [] and product.release_for(conn, "demo", mid) is None
    missions.resume(conn, mid)
    jobs.run_due(conn)
    for change in ({"commit": "f"*40}, {"mission_id":"m_0000000000"}, {"criterion":"some unrelated task"},
                   {"plan_signature":"x"*64}, {"environment":"staging"}, {"passed":"true"},
                   {"checked_at":db.iso(now+timedelta(hours=5))}):
        path.write_text(json.dumps({**payload, **change}))
        assert release_checks.review_due(conn) == [] and product.release_for(conn,"demo",mid) is None
        assert product.verification_for(conn, "demo", mid)["receipt_error"]
    path.write_text(json.dumps(payload))
    assert release_checks.review_due(conn) == []
    proof = product.verification_for(conn,"demo",mid)
    assert proof["state"] == "observing" and not proof["receipt_error"]
    assert proof["release"]["commit"] == branch_proof["commit"] and proof["acceptance"]["reference"] == payload["reference"]
    assert proof["acceptance"]["source"] == proof["release"]["source"] == "local_ci"
    clock[0] += timedelta(hours=24)
    # A newer failed smoke check blocks closure even once the waiting time has elapsed.
    path.write_text(json.dumps({**payload,"checked_at": db.iso(),"passed":False}))
    worker.loop_once(conn)
    assert product.verification_for(conn,"demo",mid)["state"] == "failed"
    clock[0] += timedelta(minutes=1)
    path.write_text(json.dumps({**payload,"checked_at":db.iso(),"passed":True}))
    worker.loop_once(conn)
    assert product.verification_for(conn,"demo",mid)["state"] == "verified" and rig.runs() == 1
    assert release_checks.review_due(conn) == []
    [result] = conn.execute("SELECT result FROM mission WHERE id=?", (mid,)).fetchone()
    assert json.loads(result)["release"]["commit"] == payload["commit"]
