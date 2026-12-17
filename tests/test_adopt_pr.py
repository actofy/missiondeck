"""Adopting a pull request that exists already (the sitemap card's dead end): the API saves the request, the worker reads the pull request and checks its head in a
temporary worktree, the card waits at `review: <url>`. No network: `merge_watch.pr_state` is faked, the pull request's head is a ref in the local `origin`."""
import json

import pytest

from cc import agent, config, db, jobs, ledger, merge_watch, missions, phase, product, states, tplset
from test_agent import Rig, kinds, sh

URL = "https://github.com/owner/repo/pull/7"
BAD = "https://github.com/owner/repo/pull/8"


@pytest.fixture
def rig(tmp_path, monkeypatch, conn):
    r = Rig(tmp_path, monkeypatch, conn)
    r.monkeypatch = monkeypatch
    clone = tmp_path / "prclone"
    sh("git", "clone", str(r.origin), str(clone))
    (clone / "feature.txt").write_text("from the pull request\n")
    sh("git", "add", "-A", cwd=clone)
    sh("git", "commit", "-m", "pr 7", cwd=clone)
    r.good = sh("git", "rev-parse", "HEAD", cwd=clone)
    sh("git", "push", "origin", "HEAD:refs/pull/7/head", cwd=clone)
    sh("git", "reset", "--hard", "HEAD~1", cwd=clone)
    (clone / "other.txt").write_text("fails the check\n")
    sh("git", "add", "-A", cwd=clone)
    sh("git", "commit", "-m", "pr 8", cwd=clone)
    r.bad = sh("git", "rev-parse", "HEAD", cwd=clone)
    sh("git", "push", "origin", "HEAD:refs/pull/8/head", cwd=clone)
    monkeypatch.setattr(agent, "_origin", lambda repo: ("owner", "repo"))
    r.state_of = {}
    r.say(URL, r.good)
    r.say(BAD, r.bad)
    return r


def _say(self, url, head, **kw):
    base = {"merged": False, "state": "OPEN", "commit": None, "merged_at": None, "merge_commit": None, "head_oid": head, "base": "main", "cross_repo": False,
            "files": ["feature.txt"]}
    self.state_of[url] = {**base, **kw}
    self.monkeypatch.setattr(merge_watch, "pr_state", lambda u, run=None: self.state_of.get(u))


Rig.say = _say


def looked(rig, say="SCOPE_CONFLICT: the brief's precondition fails: the pages are deliberately noindex."):
    rig.plan([{"say": say}])
    mid = rig.start()
    m = rig.go(mid)
    assert m["pause_reason"].startswith("look: no repository changes.") and rig.runs() == 1
    return mid


def adopt(rig, mid, url=URL, scope=True):
    return agent.adopt_pr(rig.conn, mid, "demo", url, scope)


def job_out(rig, mid, type_=agent.STEP):
    return json.loads(rig.conn.execute("SELECT output FROM job WHERE mission_id=? AND type=? ORDER BY seq DESC", (mid, type_)).fetchone()["output"])


# ---- the sitemap card: an agent step that stopped for a look -------------------------------------------------------------------

def test_a_look_card_adopts_the_pull_request_checks_its_head_and_waits_for_the_merge(rig):
    mid = looked(rig)
    branch_head = sh("git", "rev-parse", f"cc/{mid}-fix-the-paywall", cwd=rig.repo)
    wt = agent.worktree_path(mid)
    r = adopt(rig, mid, URL + "/files")  # the /files address is the same pull request
    assert r == {"ok": True, "id": mid, "pr_url": URL, "status": "running"}
    assert missions.get(rig.conn, mid)["status"] == "running" and any(e["kind"] == "you" and "looked at its changes" in e["text"] for e in ledger.events(rig.conn, mid))
    m = rig.go(mid)
    assert (m["status"], m["pause_reason"]) == ("paused", f"review: {URL}") and rig.runs() == 1  # Claude was not run again
    out = job_out(rig, mid)
    assert {k: out[k] for k in ("pr_url", "adopted", "commit", "head_oid", "checks_passed", "check_command", "files")} == {
        "pr_url": URL, "adopted": True, "commit": rig.good, "head_oid": rig.good, "checks_passed": True, "check_command": "test -f feature.txt", "files": ["feature.txt"]}
    assert out["scope_ack"]["files"] == ["feature.txt"] and out["scope_ack"]["at"] and out["adopt_request"] is None
    # the card's own worktree and branch were not touched; the temporary worktree is gone
    assert sh("git", "rev-parse", f"cc/{mid}-fix-the-paywall", cwd=rig.repo) == branch_head and not (wt / "feature.txt").exists()
    assert not (config.worktrees_dir() / f"adopt-{mid}").exists() and "adopt-" not in sh("git", "worktree", "list", cwd=rig.repo)
    assert any("Adopting" in e["text"] and "feature.txt" in e["text"] for e in kinds(rig.conn, mid, "note"))
    ph = phase.of(rig.conn, rig.conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone())
    assert (ph["need"], ph["pr_url"]) == ("review", URL)
    # "I merged it": the step is done, and the release form reads the adopted proof
    missions.resume(rig.conn, mid)
    rig.go(mid)
    pre = merge_watch.release_prefill(rig.conn, mid, lambda *a, **k: None)
    assert (pre["version"], pre["pr_url"]) == (rig.good, URL) and pre["checks"] == "test -f feature.txt"
    assert rig.conn.execute("SELECT status FROM job WHERE mission_id=? AND type='agent.code'", (mid,)).fetchone()["status"] == "done" and rig.runs() == 1
    assert merge_watch.proof(rig.conn, mid)["adopted"] is True


def test_a_merged_pull_request_uses_the_merge_commit_and_the_merge_watch_moves_the_card_on(rig):
    mid = looked(rig)
    merged = db.iso(db.utcnow())
    rig.say(URL, rig.good, merged=True, state="MERGED", merged_at=merged, commit="c0ffee", merge_commit="c0ffee")
    adopt(rig, mid)
    rig.go(mid)
    assert job_out(rig, mid)["commit"] == "c0ffee" and job_out(rig, mid)["head_oid"] == rig.good
    assert merge_watch.check_merged(rig.conn) == [mid]


@pytest.mark.parametrize("state, why", [
    ({"state": "CLOSED"}, "look: pull request closed without merge: " + URL),
    ({"base": "develop"}, "against develop"),
    ({"cross_repo": True}, "from a fork"),
    ({"merged": True, "state": "MERGED", "merged_at": "2020-01-01T00:00:00Z"}, "before this card was approved"),
])
def test_the_worker_refuses_a_pull_request_it_cannot_use_with_a_plain_look(rig, state, why):
    mid = looked(rig)
    rig.say(URL, rig.good, **state)
    adopt(rig, mid)
    m = rig.go(mid)
    assert m["status"] == "paused" and why in m["pause_reason"] and m["pause_reason"].startswith("look: ") and rig.runs() == 1
    assert not (config.worktrees_dir() / f"adopt-{mid}").exists()
    adopt(rig, mid, URL)  # still a look: another pull request (or this one, fixed) can be adopted
    rig.say(URL, rig.good)
    assert rig.go(mid)["pause_reason"] == f"review: {URL}"


def test_failing_checks_and_an_unreadable_pull_request_are_a_look_not_a_proof(rig):
    mid = looked(rig)
    rig.say(BAD, rig.bad)
    adopt(rig, mid, BAD)
    m = rig.go(mid)
    assert m["pause_reason"].startswith("look: the pull request fails the repo's checks") and "checks_passed" not in job_out(rig, mid)
    rig.monkeypatch.setattr(merge_watch, "pr_state", lambda u, run=None: None)
    adopt(rig, mid)
    assert "could not be asked" in rig.go(mid)["pause_reason"]


def test_the_head_must_be_the_one_that_was_read(rig):
    mid = looked(rig)
    rig.say(URL, "0" * 40)
    adopt(rig, mid)
    assert "changed while it was being read" in rig.go(mid)["pause_reason"]


def test_the_api_refuses_what_it_must_refuse(rig):
    mid = looked(rig)
    for args, text in [((URL, False), "Tick the box"), ((URL, None), "Tick the box"), (("https://example.com/x", True), "Enter the pull request"),
                       (("https://github.com/other/repo/pull/7", True), "not in this card's repository")]:
        with pytest.raises(ValueError, match=text):
            adopt(rig, mid, *args)
    with pytest.raises(KeyError):
        agent.adopt_pr(rig.conn, mid, "outreach", URL, True)
    db.set_setting(rig.conn, "stop", "1")
    with pytest.raises(ValueError, match="stop switch"):
        adopt(rig, mid)
    db.set_setting(rig.conn, "stop", "0")
    rig.conn.execute("UPDATE mission SET approved_sig='stale' WHERE id=?", (mid,))
    with pytest.raises(ValueError, match="current approval"):
        adopt(rig, mid)
    rig.conn.execute("UPDATE mission SET approved_sig=? WHERE id=?", (missions.card_sig(json.loads(rig.conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])), mid))
    assert missions.get(rig.conn, mid)["status"] == "paused" and rig.conn.execute("SELECT status FROM job WHERE mission_id=? AND type=?", (mid, agent.STEP)).fetchone()["status"] == "paused"


def test_a_pull_request_on_any_card_is_refused_everywhere(rig):
    mid = looked(rig)
    for other in ("m_other", "m_other2"):  # the cards that hold them are open
        rig.conn.execute("INSERT INTO mission(id,app,lane,title,card,status,created_at,updated_at) SELECT ?,app,lane,title,card,'paused',created_at,updated_at FROM mission WHERE id=?", (other, mid))
    for subject, pred, value in [("delivery:m_other", "web", {"reference": URL}), ("shipped:m_other2", "release", {"pr_url": URL + "/files"})]:
        db.set_fact(rig.conn, "demo", subject, pred, value, db.iso(), "owner")
        with pytest.raises(ValueError, match="already recorded on card m_other"):
            adopt(rig, mid)
        rig.conn.execute("UPDATE fact SET valid_to=? WHERE subject=?", (db.iso(), subject))
    rig.conn.execute("INSERT INTO mission(id,app,lane,title,card,status,created_at,updated_at) SELECT 'm_x',app,lane,title,card,'paused',created_at,updated_at FROM mission WHERE id=?", (mid,))
    rig.conn.execute("INSERT INTO job(id,mission_id,app,type,seq,input,status,output,created_at,updated_at) VALUES('j_x','m_x','demo','agent.code',1,'{}','done',?,?,?)",
                     (json.dumps({"pr_url": URL}), db.iso(), db.iso()))
    with pytest.raises(ValueError, match="already recorded on card m_x"):
        adopt(rig, mid)
    adopt(rig, mid, BAD)  # another one is fine
    rig.conn.execute("UPDATE job SET output=? WHERE id='j_x'", (json.dumps({"pr_url": BAD}),))
    rig.say(URL, rig.good)
    assert rig.go(mid)["pause_reason"].startswith("look: that pull request is already recorded on card m_x")  # the worker checks again: m_x took it meanwhile


def test_an_agent_card_that_has_not_stopped_for_a_look_cannot_adopt(rig):
    mid = rig.start()
    with pytest.raises(ValueError, match="This card is not paused|can be adopted"):
        adopt(rig, mid)
    assert rig.go(mid)["pause_reason"].startswith("review: ")  # the agent's own pull request: nothing to adopt
    with pytest.raises(ValueError, match="can be adopted"):
        adopt(rig, mid)


def test_a_card_held_at_preview_can_adopt_before_the_agent_runs(rig):
    rig.monkeypatch.setattr(missions, "_needs_preview", lambda conn, card, *a: True)
    mid = rig.start()
    rig.go(mid)
    assert missions.get(rig.conn, mid)["pause_reason"] == "preview"
    rig.conn.execute("UPDATE job SET status='paused',error='waiting for preview' WHERE mission_id=? AND type=?", (mid, agent.STEP))
    adopt(rig, mid)
    assert rig.go(mid)["pause_reason"] == f"review: {URL}" and rig.runs() == 0


# ---- cards with no agent step ---------------------------------------------------------------------------------------------------

def handoff_card(rig, steps, pause, job_type, job_status, job_error=None, output=None):
    card = {"result": "Site change", "lane": "web", "why": "w", "steps": steps, "template": "product.fix", "lock_keys": ["k"]}
    mid = missions.create(rig.conn, app="demo", lane="web", title="Sitemap", card=card)
    sig = missions.card_sig(json.loads(rig.conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"]))
    missions.decide(rig.conn, mid, "yes", sig)
    rig.conn.execute("UPDATE mission SET status='running' WHERE id=?", (mid,))
    for n, s in enumerate(steps):
        rig.conn.execute("INSERT INTO job(id,mission_id,app,type,seq,input,status,error,output,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         (f"j_{n}{mid}", mid, "demo", s["type"], n, json.dumps(s["input"]), job_status if s["type"] == job_type else "queued",
                          job_error if s["type"] == job_type else None, json.dumps(output or {}) if s["type"] == job_type else None, db.iso(), db.iso()))
    missions.pause(rig.conn, mid, pause)
    return mid


def paused_product_card(rig, **kw):
    """The real product.handoff step: it writes the brief and pauses the card for a Claude session (no agent step)."""
    jobs._HANDLERS["product.handoff"] = (product.handoff_job, True)
    mid = rig.start(steps=[{"type": "product.handoff", "input": {"repo": "app", "kind": "product_fix"}}], **kw)
    m = rig.go(mid)
    assert m["pause_reason"].startswith("needs a Claude session: ") and m["pause_reason"].endswith(f"{mid}.md")
    return mid


def test_a_product_handoff_card_adopts_through_a_job_outside_its_steps(rig):
    mid = paused_product_card(rig)
    steps_before = json.loads(rig.conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])["steps"]
    assert adopt(rig, mid)["status"] == "paused"
    with pytest.raises(ValueError, match="being checked for this card already"):
        adopt(rig, mid, BAD)
    jobs.run_due(rig.conn)
    m = missions.get(rig.conn, mid)
    assert m["pause_reason"] == f"review: {URL}" and json.loads(m["card"])["steps"] == steps_before and m["approved_sig"] == missions.card_sig(json.loads(m["card"]))
    proof = merge_watch.proof(rig.conn, mid)
    assert (proof["pr_url"], proof["commit"], proof["checks_passed"], proof["adopted"]) == (URL, rig.good, True, True)
    # "I merged it": the release form reads the adopted proof, and recording the release accepts it (there is no agent job)
    missions.resume(rig.conn, mid)
    assert merge_watch.release_prefill(rig.conn, mid, lambda *a, **k: None)["version"] == rig.good
    rec = product.mark_shipped(rig.conn, mid, version=rig.good)
    assert rec["pr_url"] == URL and rec["commit"] == rig.good and rec["checks"] == "test -f feature.txt"


def test_a_failed_check_leaves_a_handoff_card_exactly_where_it_was(rig):
    mid = paused_product_card(rig)
    reason = missions.get(rig.conn, mid)["pause_reason"]
    rig.say(URL, rig.good, state="CLOSED")
    adopt(rig, mid)
    jobs.run_due(rig.conn)
    assert missions.get(rig.conn, mid)["pause_reason"] == reason
    assert any("closed without merge" in e["text"] for e in kinds(rig.conn, mid, "error")) and merge_watch.proof(rig.conn, mid) == {}
    adopt(rig, mid)  # and he can ask again


def test_a_site_card_waiting_for_its_receipt_adopts_and_web_result_finds_the_delivery(rig, monkeypatch):
    from cc import lanes
    monkeypatch.setattr(lanes, "lcfg", lambda app: {"web": {"clone": str(rig.repo), "data_dir": "x", "handoff_dir": "y"}})
    steps = [{"type": "web.handoff", "input": {"task": "sitemap"}}, {"type": "web.result", "input": {"when": "end", "after_hours": 1}}]
    mid = handoff_card(rig, steps, lanes.WEB_RECEIPT, "web.result", "paused", lanes.WEB_RECEIPT)
    adopt(rig, mid)
    jobs.run_due(rig.conn)
    assert missions.get(rig.conn, mid)["pause_reason"] == f"review: {URL}"
    fact = db.fact_at(rig.conn, "demo", f"delivery:{mid}", "web")
    assert (fact["source"], fact["reference"], fact["summary"]) == ("adopted pull request", URL, "test -f feature.txt")


def test_the_web_receipt_takes_only_a_pull_request_link(conn, monkeypatch):
    from cc import lanes
    mid = missions.create(conn, app="demo", lane="web", title="t", card={"result": "r", "lane": "web", "why": "w", "steps": [{"type": "web.result", "input": {}}]})
    for bad in ("https://example.com/notes", "http://github.com/o/r/pull/1", "https://github.com/o/r/issues/1", "not a url"):
        with pytest.raises(ValueError, match="pull request's link"):
            lanes.record_web_delivery(conn, mid, "changed and passing", bad)


def test_the_agent_adopt_job_and_state_names_are_registered():
    assert agent.ADOPT_STEP in jobs.types() and agent.adopt_job and states.make("review", URL) == f"review: {URL}"
    assert tplset.AGENT_STEP == agent.STEP


def test_adoptable_is_what_the_card_offers_and_includes_ask_and_a_closed_pull_request(rig):
    from cc import actions
    offered = lambda mid: "adopt_pr" in [a["op"] for a in actions.for_card(rig.conn, missions.get(rig.conn, mid), phase.of(rig.conn, missions.get(rig.conn, mid)))]  # noqa: E731
    mid = looked(rig)
    assert agent.adoptable(rig.conn, missions.get(rig.conn, mid)) and offered(mid)
    for reason, held in (("ask: agent.code", states.hold_error("ask: agent.code")), (states.PR_CLOSED + URL, states.PR_CLOSED + URL)):
        rig.conn.execute("UPDATE mission SET pause_reason=? WHERE id=?", (reason, mid))
        rig.conn.execute("UPDATE job SET error=? WHERE mission_id=? AND type=?", (held, mid, agent.STEP))
        assert agent.adoptable(rig.conn, missions.get(rig.conn, mid)) and offered(mid), reason
    rig.conn.execute("UPDATE mission SET pause_reason='ask: other.step' WHERE id=?", (mid,))
    assert not agent.adoptable(rig.conn, missions.get(rig.conn, mid)) and not offered(mid)
    rig.conn.execute("UPDATE mission SET pause_reason=? WHERE id=?", (states.PR_CLOSED + URL, mid))
    rig.conn.execute("UPDATE job SET error=? WHERE mission_id=? AND type=?", (states.PR_CLOSED + URL, mid, agent.STEP))
    adopt(rig, mid)  # the owner reopened the work as a new pull request
