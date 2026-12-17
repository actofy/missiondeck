"""Dead ends of the card lifecycle (sweep 2026-12-07, findings sections 1 and 4). Each test builds the stuck state first, then shows the way out."""
import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from cc import config, db, jobs, migrate, missions, phase, states, tplset, workflow
from cc.missions import Buy, Card, Publish, Step
from cc.web import create_app

UNTIL_PR = "https://github.com/o/r/pull/1"


def card(steps=None, **kw) -> Card:
    base = dict(result="Fix the thing", lane="product", why="because", steps=steps or [Step(type="a.one"), Step(type="a.two")])
    return Card(**{**base, **kw})


def approved(conn, c: Card | None = None, **kw) -> str:
    mid = missions.propose(conn, app="demo", card=c or card(**kw))
    missions.decide(conn, mid, "yes", missions.card_sig(json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])))
    return mid


def started(conn, c: Card | None = None, **kw) -> str:
    mid = approved(conn, c, **kw)
    missions.start(conn, mid)
    return mid


def raw(conn, steps, status="running", reason=None, **kw) -> str:
    """A card put straight into a state (no yes, no preflight): for steps whose preflight needs a real repo or key."""
    c = card(steps=steps, **kw).model_dump()
    mid = missions.create(conn, app="demo", lane="product", title="t", card=c, status=status)
    conn.execute("UPDATE mission SET approved_sig=?, pause_reason=? WHERE id=?", (missions.card_sig(c), reason, mid))
    for seq, st in enumerate(steps):
        jobs.enqueue(conn, st.type, st.input, app="demo", mission_id=mid, seq=seq, idem_key=f"{mid}:1:{seq}:{st.type}")
    return mid


def mrow(conn, mid):
    return conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()


def jobs_of(conn, mid):
    return {r["type"]: r for r in conn.execute("SELECT * FROM job WHERE mission_id=? ORDER BY seq", (mid,))}


def ledger_text(conn, mid) -> str:
    return " | ".join(r["text"] for r in conn.execute("SELECT text FROM run_event WHERE mission_id=? ORDER BY id", (mid,)))


def kinds(conn, mid) -> list[str]:
    from cc import actions
    m = dict(mrow(conn, mid))
    m["card"] = json.loads(m["card"])
    return [a["op"] for a in actions.for_card(conn, m, phase.of(conn, m))]


# ---- row 4 (safety): a preview hold must survive another pause and a Retry -----------------------------------------------------

def test_retry_after_another_pause_stops_at_the_preview_hold(conn):
    @jobs.handler("aso.check", gated=True)
    def check(ctx):
        raise jobs.PauseMission("look: the claims scan could not run")

    @jobs.handler("store.push", gated=True)
    def push(ctx):  # must never run before the owner's look
        raise AssertionError("pushed without the owner's go")

    mid = started(conn, card(steps=[Step(type="aso.check"), Step(type="store.push", publishes=True)], publishes=[Publish(channel="app_store", count=1)], show_me_first=True))
    assert mrow(conn, mid)["pause_reason"] == "preview"
    jobs.run_due(conn)
    row = mrow(conn, mid)
    assert row["pause_reason"].startswith("look: the claims scan") and jobs_of(conn, mid)["store.push"]["error"] == "waiting for preview"  # the other pause overwrote the hold
    missions.resume(conn, mid)  # Retry
    row, js = mrow(conn, mid), jobs_of(conn, mid)
    assert (row["status"], row["pause_reason"]) == ("paused", "preview")  # back at the hold, not running
    assert js["aso.check"]["status"] == "queued" and (js["store.push"]["status"], js["store.push"]["error"]) == ("paused", "waiting for preview")
    jobs.run_due(conn)  # the check looks again; nothing is pushed
    assert jobs_of(conn, mid)["store.push"]["status"] == "paused"


def test_retry_that_resolves_a_failure_before_the_hold_keeps_the_hold(conn):
    mid = started(conn, card(steps=[Step(type="a.one"), Step(type="a.two", publishes=True)], publishes=[Publish(channel="ig", count=1)], show_me_first=True))
    conn.execute("UPDATE job SET status='failed', error='boom' WHERE mission_id=? AND type='a.one'", (mid,))
    assert kinds(conn, mid)[0] == "retry"
    missions.resume(conn, mid)
    assert jobs_of(conn, mid)["a.one"]["status"] == "queued" and (mrow(conn, mid)["status"], mrow(conn, mid)["pause_reason"]) == ("paused", "preview")


# ---- rows 1-2: one press is enough --------------------------------------------------------------------------------------------

def test_a_stalled_step_is_retried_by_one_press(conn):
    mid = started(conn)
    jid = jobs_of(conn, mid)["a.one"]["id"]
    conn.execute("UPDATE job SET status='failed', attempts=3, error='stalled: stopped answering 3 times' WHERE id=?", (jid,))
    missions.pause(conn, mid, "stalled: a.one stopped answering 3 times")
    assert missions.resume(conn, mid) == [jid]
    assert (mrow(conn, mid)["status"], jobs_of(conn, mid)["a.one"]["status"]) == ("running", "queued")


def test_a_failed_step_on_a_running_card_is_retried_and_listed(conn):
    mid = started(conn)
    jid = jobs_of(conn, mid)["a.one"]["id"]
    conn.execute("UPDATE job SET status='failed', error='boom' WHERE id=?", (jid,))
    assert kinds(conn, mid) == ["retry", "stop"]
    assert missions.resume(conn, mid) == [jid]


# ---- row 3: a step cut off mid-way pauses the card, and the owner clears it --------------------------------------------------------

def run_job(conn, mid, step):
    jid = jobs_of(conn, mid)[step]["id"]
    conn.execute("UPDATE job SET status='running', worker='tick:1:x', locked_at=?, heartbeat_at=? WHERE id=?", (db.iso(), db.iso(), jid))
    return jid


def test_a_job_cut_off_by_a_restart_pauses_its_card_and_clear_hold_runs_it_again(conn):
    mid = started(conn, card(steps=[Step(type="youtube.comment"), Step(type="a.two")]))
    jid = run_job(conn, mid, "youtube.comment")
    assert jobs.interrupt(conn, jid, why="stopped by a restart") == "paused"
    row = mrow(conn, mid)
    assert (row["status"], row["pause_reason"]) == ("paused", states.LOOK_STOPPED) and phase.of(conn, row)["need"] == "look"
    assert kinds(conn, mid) == ["clear_hold", "replan", "close", "stop"]
    with pytest.raises(ValueError, match="checked"):
        missions.resume(conn, mid)  # a plain Resume would repeat what may already have happened
    with pytest.raises(ValueError, match="not waiting"):
        missions.clear_hold(conn, mid, "demo", "j_nope")
    with pytest.raises(KeyError):
        missions.clear_hold(conn, mid, "other", jid)
    missions.clear_hold(conn, mid, "demo", jid)
    assert (mrow(conn, mid)["status"], jobs_of(conn, mid)["youtube.comment"]["status"]) == ("running", "queued")
    assert "You checked youtube.comment" in ledger_text(conn, mid)


def test_the_watchdog_pauses_the_card_for_a_stuck_publishing_step(conn):
    mid = started(conn, card(steps=[Step(type="store.push", publishes=True)], publishes=[Publish(channel="app_store", count=1)]))
    jid = run_job(conn, mid, "store.push")
    conn.execute("UPDATE job SET locked_at=?, heartbeat_at=? WHERE id=?", (db.iso(db.utcnow() - timedelta(hours=2)), db.iso(db.utcnow() - timedelta(hours=2)), jid))
    assert jobs.watchdog(conn)[0]["status"] == "paused"
    row = mrow(conn, mid)
    assert row["status"] == "paused" and row["pause_reason"].startswith(states.LOOK_STOPPED) and "clear_hold" in kinds(conn, mid)


def test_an_outside_write_without_a_receipt_pauses_the_card_and_clear_hold_drops_the_marker(conn):
    calls = []

    @jobs.handler("cartesia.voice", gated=True)
    def voice(ctx):
        return jobs.external_write(ctx, "voice", lambda: calls.append(1) or {"ok": 1}, lambda: None)

    mid = started(conn, card(steps=[Step(type="cartesia.voice"), Step(type="a.two")]))
    jid = jobs_of(conn, mid)["cartesia.voice"]["id"]
    conn.execute("UPDATE job SET output=? WHERE id=?", (json.dumps({"_pending": {"voice": db.iso()}}), jid))  # an earlier run wrote and never got a receipt
    jobs.run_due(conn)
    row = mrow(conn, mid)
    assert row["status"] == "paused" and row["pause_reason"].startswith(states.LOOK_OUTSIDE) and not calls
    assert phase.of(conn, row)["need"] == "look" and kinds(conn, mid) == ["clear_hold", "replan", "close", "stop"]
    missions.clear_hold(conn, mid, "demo", jid)
    assert jobs.pending_writes(jobs.output(conn, jid)) == []
    jobs.run_due(conn)
    assert calls == [1] and jobs_of(conn, mid)["cartesia.voice"]["status"] == "done"


def test_a_hold_that_is_only_this_jobs_leaves_the_card_running(conn):
    @jobs.handler("outreach.send", gated=True)
    def send(ctx):
        raise jobs.HoldJob("An email is ready. Have a look.")

    mid = started(conn, card(steps=[Step(type="outreach.send")]))
    jobs.run_due(conn)
    assert mrow(conn, mid)["status"] == "running"


# ---- rows 5-6: money pauses ---------------------------------------------------------------------------------------------------

def paused_with(conn, reason, **kw) -> str:
    mid = started(conn, **kw)
    missions.pause(conn, mid, reason)
    return mid


def test_only_the_cards_own_claude_limit_offers_raise_limit(conn):
    own = paused_with(conn, "Claude limit: this card has spent $1.00 of its $1.00 maximum")
    assert phase.of(conn, mrow(conn, own))["need"] == "limit" and kinds(conn, own)[0] == "raise_limit"
    for why in ("the voice would cost $3.00 and the card has $1.00 left for cartesia", "spend with apify is $5.00, card allows $4.00", "nothing is left to buy from apify: card allows $1.00, spent $1.00",
                "the card's maximum for apify is used up", "There is no approved model budget remaining for this assessment."):
        mid = paused_with(conn, why)
        assert phase.of(conn, mrow(conn, mid))["need"] != "limit" and "raise_limit" not in kinds(conn, mid), why
        assert kinds(conn, mid) == ["replan", "close", "stop"]
    caption = paused_with(conn, "the caption could not be read")  # "cap" inside a longer word is not a money word
    assert phase.of(conn, mrow(conn, caption))["need"] == "retry"
    lock = paused_with(conn, "locked by another mission: web:page-cap-fix")
    assert phase.of(conn, mrow(conn, lock))["phase"] == "ready"  # a lock key built from a title is not money either


def test_the_monthly_cap_has_no_raise_button_and_refuses_before_writing_anything(conn):
    mid = paused_with(conn, "Claude limit: this month's cap of $60.00 is used up")
    assert kinds(conn, mid) == ["resume", "stop"]
    before = mrow(conn, mid)
    events = conn.execute("SELECT COUNT(*) FROM run_event WHERE mission_id=?", (mid,)).fetchone()[0]
    with pytest.raises(ValueError, match="month"):
        missions.raise_limit(conn, mid, 9.0)
    after = mrow(conn, mid)
    assert (after["card"], after["approved_sig"], after["card_sig"]) == (before["card"], before["approved_sig"], before["card_sig"])
    assert conn.execute("SELECT COUNT(*) FROM run_event WHERE mission_id=?", (mid,)).fetchone()[0] == events


def test_a_raise_that_resume_refuses_is_taken_back(conn, monkeypatch):
    mid = paused_with(conn, states.CLAUDE_LIMIT + "this card has spent $1.00 of its $1.00 maximum")
    db.add_spend(conn, "anthropic", 1.0, app="demo", mission_id=mid)
    monkeypatch.setitem(config.cfg(), "caps_monthly_usd", {"anthropic": 1.0})  # the month's cap is gone too
    before = mrow(conn, mid)["card"]
    with pytest.raises(ValueError, match="month"):
        missions.raise_limit(conn, mid, 9.0)
    assert mrow(conn, mid)["card"] == before


def test_the_monthly_cap_pause_lets_go_in_a_new_month(conn):
    mid = paused_with(conn, "Claude limit: this month's cap of $60.00 is used up")
    assert missions.resume_clearing(conn) == []
    conn.execute("UPDATE mission SET updated_at='2020-01-01T00:00:00Z' WHERE id=?", (mid,))
    assert missions.self_clearing(conn, mrow(conn, mid)) == "month" and missions.resume_clearing(conn) == [mid]
    assert mrow(conn, mid)["status"] == "running" and "The cause of the pause is gone." in ledger_text(conn, mid)


def test_the_cause_is_gone_line_is_written_only_after_a_resume_that_worked(conn):
    mid = paused_with(conn, "Claude limit: this month's cap of $60.00 is used up")
    conn.execute("UPDATE mission SET updated_at='2020-01-01T00:00:00Z' WHERE id=?", (mid,))
    db.add_spend(conn, "anthropic", 100.0, app="demo")  # this month's cap is used up again: the resume refuses
    for _ in range(3):
        assert missions.resume_clearing(conn) == []
    assert "cause of the pause is gone" not in ledger_text(conn, mid)


def test_a_cap_lowered_in_the_app_can_be_raised_back_but_not_above_config(conn, monkeypatch):
    from cc import pricing
    monkeypatch.setitem(config.cfg(), "caps_monthly_usd", {"anthropic": 60})
    assert pricing.set_cap(conn, "anthropic", 10) == 10 and pricing.set_cap(conn, "anthropic", 60) == 60
    with pytest.raises(ValueError, match="config.yaml"):
        pricing.set_cap(conn, "anthropic", 61)


# ---- row 7: stamp drift --------------------------------------------------------------------------------------------------------

def test_a_stamp_drift_sends_the_card_back_to_waiting_for_a_fresh_yes(conn, monkeypatch):
    mid = started(conn)
    assert (mrow(conn, mid)["status"], len(jobs_of(conn, mid))) == ("running", 2)
    monkeypatch.setattr(missions, "stamp_drift", lambda conn, card, app: "The model for worker changed after your yes. Look at the card again, then approve it again.")
    assert jobs.run_due(conn) == []  # nothing ran
    row = mrow(conn, mid)
    assert (row["status"], row["approved_sig"], row["pause_reason"]) == ("waiting", None, None)
    assert "back in your queue" in ledger_text(conn, mid) and kinds(conn, mid) == ["approve"]
    assert jobs.run_due(conn) == []  # no loop
    monkeypatch.undo()
    missions.decide(conn, mid, "yes", missions.card_sig(json.loads(row["card"])))
    missions.start(conn, mid)
    assert mrow(conn, mid)["status"] == "running" and {r["status"] for r in conn.execute("SELECT status FROM job WHERE mission_id=? AND idem_key NOT LIKE '~%'", (mid,))} == {"queued"}


# ---- row 10: checks that failed the same way on every Retry --------------------------------------------------------------------

def test_retry_after_an_upstream_change_binds_the_fresh_result(conn):
    @jobs.handler("a.one")
    def one(ctx):
        return {"n": ctx.saved().get("n", 0) + 1, "v": ctx.input.get("v", 1)}

    @jobs.handler("a.two", gated=True)
    def two(ctx):
        return {"ok": True}

    mid = started(conn, card(steps=[Step(type="a.one"), Step(type="a.two")]))
    jobs.run_due(conn, limit=1)
    consumer = jobs_of(conn, mid)["a.two"]["id"]
    conn.execute("INSERT INTO workflow_input(app,mission_id,consumer_id,producer_id,event_id,digest) VALUES('demo',?,?,?,NULL,'stale')", (mid, consumer, jobs_of(conn, mid)["a.one"]["id"]))
    jobs.run_due(conn)
    row = mrow(conn, mid)
    assert row["status"] == "paused" and row["pause_reason"].startswith(states.UPSTREAM)
    missions.resume(conn, mid)
    jobs.run_due(conn)
    assert jobs_of(conn, mid)["a.two"]["status"] == "done"


def test_a_card_that_posts_all_it_may_has_no_retry_only_a_new_version_or_close(conn):
    mid = paused_with(conn, "reels: card allows 2 posts, all done")
    assert phase.of(conn, mrow(conn, mid))["need"] == "replan" and kinds(conn, mid) == ["replan", "close", "stop"]
    new = missions.tweak(conn, mid, {"result": "More posts"})
    assert mrow(conn, mid)["status"] == "declined" and mrow(conn, new)["status"] == "waiting"


# ---- row 11: measuring cards do not hold a running slot -------------------------------------------------------------------------

def test_a_card_that_only_waits_for_its_measurement_holds_no_slot(conn):
    first = started(conn, card(steps=[Step(type="a.one"), Step(type="a.measure", input={"when": "end", "after_hours": 24 * 28})], days=1))
    conn.execute("UPDATE job SET status='done' WHERE mission_id=? AND type='a.one'", (first,))
    assert missions.running_slots(conn) == 1
    missions.advance(conn, first, "2999-01-01")  # queues the end step
    assert jobs_of(conn, first)["a.measure"]["status"] == "queued" and missions.running_slots(conn) == 0
    limit = missions.limits_for(conn, "demo")["running_missions"]
    others = [started(conn, result=f"Work {i}", steps=[Step(type="x.run")]) for i in range(limit)]
    assert all(mrow(conn, o)["status"] == "running" for o in others)  # the measuring card did not take one of the slots


# ---- stale locks, closing, duplicates --------------------------------------------------------------------------------------------

def test_migration_0003_releases_the_locks_of_closed_cards_only(conn):
    live = started(conn, lock_keys=["k:live"])
    gone = started(conn, result="Other", lock_keys=["k:gone"])
    until = db.iso(db.utcnow() + timedelta(days=5))
    conn.execute("UPDATE mission SET status='done' WHERE id=?", (gone,))
    conn.execute("INSERT OR REPLACE INTO mission_lock(lock_key,mission_id,until) VALUES('k:gone',?,?)", (gone, until))
    migrate.apply(conn)
    keys = {r["lock_key"] for r in conn.execute("SELECT lock_key FROM mission_lock")}
    assert keys == {"k:live"} and mrow(conn, live)["status"] == "running"


def test_every_way_to_close_a_card_releases_its_locks(conn):
    for how in ("stop", "close", "tweak"):
        mid = started(conn, result=how, lock_keys=[f"k:{how}"])
        if how == "stop":
            missions.kill(conn, mid, "owner")
        elif how == "close":
            missions.close_as(conn, mid, "demo", "satisfied")
        else:
            missions.pause(conn, mid, "look: x")
            missions.tweak(conn, mid, {})
        assert conn.execute("SELECT COUNT(*) FROM mission_lock WHERE mission_id=?", (mid,)).fetchone()[0] == 0, how


def test_close_as_satisfied_is_done_not_killed_and_cancels_its_steps(conn):
    mid = paused_with(conn, "look: no repository changes. ALREADY_SATISFIED: it is there", lock_keys=["k:one"])
    assert missions.close_as(conn, mid, "demo", "satisfied", "merged by hand") == "done"
    row = mrow(conn, mid)
    assert (row["status"], row["verdict"], phase.of(conn, row)["phase"]) == ("done", None, "done") and "merged by hand" in phase.of(conn, row)["why"]
    assert {r["status"] for r in conn.execute("SELECT status FROM job WHERE mission_id=?", (mid,))} <= {"done", "canceled"}
    assert "It was already done: merged by hand" in ledger_text(conn, mid) and kinds(conn, mid) == []


def test_close_as_not_needed_and_duplicate_are_declined_and_checked(conn):
    a, b = started(conn, result="A"), started(conn, result="B")
    c = started(conn, result="C")
    assert missions.close_as(conn, a, "demo", "not_needed") == "declined"
    assert mrow(conn, a)["decline_reason"] is None and phase.of(conn, mrow(conn, a))["why"].startswith("Closed:")
    with pytest.raises(ValueError, match="other card"):
        missions.close_as(conn, b, "demo", "duplicate")
    with pytest.raises(ValueError, match="other card"):
        missions.close_as(conn, b, "demo", "duplicate", duplicate_of="m_nope")
    with pytest.raises(ValueError, match="other card"):
        missions.close_as(conn, b, "demo", "duplicate", duplicate_of=b)
    assert missions.close_as(conn, b, "demo", "duplicate", duplicate_of=a) == "declined"  # a closed card of the same app counts
    assert mrow(conn, b)["status"] == "declined"
    with pytest.raises(ValueError, match="nothing to close"):
        missions.close_as(conn, b, "demo", "not_needed")
    with pytest.raises(ValueError, match="Choose why"):
        missions.close_as(conn, c, "demo", "killed")
    with pytest.raises(KeyError):
        missions.close_as(conn, c, "other", "not_needed")


def test_tweak_replaces_a_card_stopped_on_an_agent_look_a_handoff_or_a_closed_pr(conn):
    for reason in ("look: no repository changes. SCOPE_CONFLICT: x", "look: the agent never changes Command Center itself", "needs a Claude session: /x/h.md",
                   "look: pull request closed without merge: https://github.com/o/r/pull/1"):
        mid = paused_with(conn, reason, result=reason, lock_keys=[f"k:{len(reason)}"])
        assert ("replan" in kinds(conn, mid)) == (not reason.startswith("needs a Claude")), reason  # a handoff has its own ways: adopt, agent version, close
        new = missions.tweak(conn, mid, {"result": "A narrower fix"})
        assert (mrow(conn, mid)["status"], mrow(conn, mid)["decline_reason"]) == ("declined", "tweaked") and mrow(conn, new)["status"] == "waiting"
        assert phase.of(conn, mrow(conn, mid))["why"] == "Replaced by a new version of this card."
    running = started(conn, result="still going")
    with pytest.raises(ValueError, match="cannot be tweaked"):
        missions.tweak(conn, running, {})


def test_a_yes_for_work_that_is_already_open_is_refused(conn):
    def sitemap(title):
        return card(result=title, template="web.sitemap", lane="seo", steps=[Step(type="web.handoff", input={"task": "sitemap"})], intake={"request": "Add /watch to the sitemap"})

    first = missions.propose(conn, app="demo", card=sitemap("Add the /watch pages to the sitemap"))
    twin = missions.propose(conn, app="demo", card=sitemap("Add the /watch pages to the sitemap"))
    assert missions.open_duplicate(conn, "demo", json.loads(mrow(conn, twin)["card"]), exclude=twin) == first
    sig = lambda i: missions.card_sig(json.loads(mrow(conn, i)["card"]))  # noqa: E731
    missions.decide(conn, first, "yes", sig(first))
    with pytest.raises(ValueError, match=f"The same work is already open on {first}"):
        missions.decide(conn, twin, "yes", sig(twin))
    other = missions.propose(conn, app="demo", card=card(result="Different", template="web.sitemap", lane="seo", steps=[Step(type="web.handoff", input={"task": "robots"})],
                                                            intake={"request": "Fix robots.txt"}))
    missions.decide(conn, other, "yes", sig(other))  # another request is not a twin
    assert missions.open_duplicate(conn, "elsewhere", json.loads(mrow(conn, twin)["card"])) is None
    assert missions.open_duplicate(conn, "demo", card(template=None)) is None  # a card with no template is never a twin


# ---- routes ------------------------------------------------------------------------------------------------------------------------

def client():
    c = TestClient(create_app(), base_url="http://127.0.0.1:3440")
    return c, {"X-CC-Token": (config.db_path().parent / "web.token").read_text().strip()}


def test_close_and_clear_hold_routes(conn):
    c, h = client()
    mid = started(conn)
    r = c.post(f"/api/missions/{mid}/close", json={"app": "demo", "kind": "bogus"}, headers=h)
    assert r.status_code == 409 and "Choose why" in r.json()["detail"]
    assert c.post(f"/api/missions/{mid}/close", json={"app": "other", "kind": "not_needed"}, headers=h).status_code == 404
    assert c.post(f"/api/missions/{mid}/close", json={"app": "demo", "kind": "satisfied", "note": "done by hand"}, headers=h).json() == {"ok": True, "status": "done"}
    other = started(conn, result="x", steps=[Step(type="youtube.comment")])
    jid = run_job(conn, other, "youtube.comment")
    jobs.interrupt(conn, jid)
    assert c.post(f"/api/missions/{other}/clear-hold", json={"app": "demo", "job_id": "j_wrong"}, headers=h).status_code == 409
    assert c.post(f"/api/missions/{other}/clear-hold", json={"app": "demo", "job_id": jid}, headers=h).json() == {"ok": True, "status": "running"}


# ---- wording (phase) -----------------------------------------------------------------------------------------------------------------

def test_look_pauses_of_other_steps_do_not_blame_the_agent(conn):
    mid = started(conn, card(steps=[Step(type="aso.check"), Step(type="store.push", publishes=True)], publishes=[Publish(channel="app_store", count=1)]))
    jid = jobs_of(conn, mid)["aso.check"]["id"]
    conn.execute("UPDATE job SET status='paused', error='look: the claims scan found a claim' WHERE id=?", (jid,))
    missions.pause(conn, mid, "look: the claims scan found a claim")
    ph = phase.of(conn, mrow(conn, mid))
    assert ph["step"] == "aso.check" and "agent" not in ph["why"].lower() and "agent.code" not in json.dumps(ph) and ph["need"] == "retry"
    assert kinds(conn, mid) == ["retry", "close", "stop"]


def test_a_failed_check_does_not_say_it_waits_for_your_go(conn):
    mid = paused_with(conn, "page failed its checks: no source")
    ph = phase.of(conn, mrow(conn, mid))
    assert ph["need"] == "retry" and "go" not in ph["why"].lower().split()


def test_an_adopted_pr_review_pause_says_so(conn):
    mid = raw(conn, [Step(type="agent.code")], status="paused", reason="x")
    url = "https://github.com/o/r/pull/9"
    jid = jobs_of(conn, mid)["agent.code"]["id"]
    for adopted, words in ((True, "You adopted"), (False, "The agent opened")):
        conn.execute("UPDATE job SET status='paused', error=?, output=? WHERE id=?", (f"review: {url}", json.dumps({"pr_url": url, "adopted": adopted}), jid))
        missions.pause(conn, mid, f"review: {url}")
        ph = phase.of(conn, mrow(conn, mid))
        assert ph["need"] == "review" and ph["why"].startswith(words) and ph["pr_url"] == url
        assert kinds(conn, mid) == ["merged", "stop"]


def test_workflow_forget_inputs_is_scoped_to_the_card(conn):
    conn.execute("INSERT INTO workflow_input(app,mission_id,consumer_id,producer_id,event_id,digest) VALUES('demo','m_a','c1','p1',NULL,'d'),('demo','m_b','c2','p2',NULL,'d')")
    workflow.forget_inputs(conn, "m_a")
    assert [r["mission_id"] for r in conn.execute("SELECT mission_id FROM workflow_input")] == ["m_b"]


# ---- finding 1: no Go before there is anything to look at ----------------------------------------------------------------------

def test_go_is_refused_while_a_step_before_the_hold_is_still_running(conn):
    mid = started(conn, card(steps=[Step(type="a.one"), Step(type="a.two", publishes=True)], publishes=[Publish(channel="ig", count=1)], show_me_first=True))
    assert mrow(conn, mid)["pause_reason"] == "preview" and "go" not in kinds(conn, mid)
    with pytest.raises(ValueError, match="still going"):
        missions.resume(conn, mid)
    assert jobs_of(conn, mid)["a.two"]["status"] == "paused"
    conn.execute("UPDATE job SET status='done' WHERE mission_id=? AND type='a.one'", (mid,))
    assert kinds(conn, mid)[0] == "go" and missions.resume(conn, mid)


# ---- finding 12: one Go is one release, and Resume is all or nothing ---------------------------------------------------------------

def test_go_releases_only_the_stretch_of_the_cards_own_hold(conn):
    c = card(steps=[Step(type="a.one"), Step(type="a.two", publishes=True), Step(type="a.three")], publishes=[Publish(channel="ig", count=1)], show_me_first=True)
    c = c.model_copy(update={"run": {**tplset.run_of(conn, c.model_dump()), "ask_before": ["a.three"]}})
    mid = started(conn, c)
    conn.execute("UPDATE job SET status='done' WHERE mission_id=? AND type='a.one'", (mid,))
    stale = mrow(conn, mid)  # a second Go that read the card before the first one finished
    missions.resume(conn, mid)
    assert mrow(conn, mid)["pause_reason"] == "ask: a.three" and jobs_of(conn, mid)["a.two"]["status"] == "queued"
    missions._go(conn, mid, stale)
    assert jobs_of(conn, mid)["a.three"]["status"] == "paused"


def test_a_resume_that_fails_leaves_the_card_as_it_was(conn):
    twin = dict(template="product.fix", result="Fix the paywall", steps=[Step(type="a.one")])
    raw(conn, twin["steps"], status="running", **{k: v for k, v in twin.items() if k != "steps"})
    mid = raw(conn, twin["steps"], status="paused", reason="locked by another mission: k:x", **{k: v for k, v in twin.items() if k != "steps"})
    conn.execute("DELETE FROM job WHERE mission_id=?", (mid,))  # paused before it began
    c, h = client()
    r = c.post(f"/api/missions/{mid}/resume", headers=h)
    assert r.status_code == 409 and "already open" in r.json()["detail"]
    assert (mrow(conn, mid)["status"], mrow(conn, mid)["pause_reason"]) == ("paused", "locked by another mission: k:x")


# ---- finding 2: a stall before a hold must not drop the hold -----------------------------------------------------------------------

def test_retrying_a_stalled_step_goes_back_to_the_hold_behind_it(conn):
    mid = started(conn, card(steps=[Step(type="a.one"), Step(type="a.two", publishes=True)], publishes=[Publish(channel="ig", count=1)], show_me_first=True))
    conn.execute("UPDATE job SET status='failed', attempts=3, error='stalled: stopped answering 3 times' WHERE mission_id=? AND type='a.one'", (mid,))
    missions.pause(conn, mid, "stalled: a.one stopped answering 3 times")  # the watchdog writes over "preview"
    assert missions.resume(conn, mid)
    assert (mrow(conn, mid)["status"], mrow(conn, mid)["pause_reason"]) == ("paused", "preview")
    assert jobs_of(conn, mid)["a.one"]["status"] == "queued" and jobs_of(conn, mid)["a.two"]["status"] == "paused" and "go" not in kinds(conn, mid)


# ---- finding 3: a step parked by a limit during a preview must not leave the card stuck ----------------------------------------------

def test_a_limit_hit_during_a_preview_pause_pauses_the_card_and_raise_limit_returns_it_to_the_hold(conn):
    c = card(steps=[Step(type="a.one"), Step(type="a.two", publishes=True)], publishes=[Publish(channel="ig", count=1)], show_me_first=True)
    c = c.model_copy(update={"run": {**tplset.run_of(conn, c.model_dump()), "claude_max_usd": 1.0}})
    mid = started(conn, c)
    assert mrow(conn, mid)["pause_reason"] == "preview"
    db.add_spend(conn, "anthropic", 1.0, app="demo", mission_id=mid)
    jobs.run_due(conn)  # a.one is held back by the card's own limit
    row = mrow(conn, mid)
    assert row["pause_reason"].startswith(states.CLAUDE_LIMIT) and kinds(conn, mid)[0] == "raise_limit"
    missions.raise_limit(conn, mid, 3.0)
    assert (mrow(conn, mid)["status"], mrow(conn, mid)["pause_reason"]) == ("paused", "preview")
    assert jobs_of(conn, mid)["a.one"]["status"] == "queued" and jobs_of(conn, mid)["a.two"]["status"] == "paused"


# ---- finding 6: a drift after the pull request exists must not throw the proof away ------------------------------------------------------

def test_a_drift_after_the_pull_request_exists_does_not_reapprove(conn, monkeypatch):
    mid = started(conn)
    conn.execute("UPDATE job SET status='paused', error=?, output=? WHERE mission_id=? AND type='a.one'", (states.make("review", UNTIL_PR), json.dumps({"pr_url": UNTIL_PR}), mid))
    monkeypatch.setattr(missions, "stamp_drift", lambda conn, card, app: "The model for worker changed after your yes. Look at the card again, then approve it again.")
    assert missions.authorize(conn, jobs_of(conn, mid)["a.two"])[0] is True
    assert mrow(conn, mid)["status"] == "running" and jobs_of(conn, mid)["a.one"]["status"] == "paused"
    conn.execute("UPDATE job SET output='{}' WHERE mission_id=? AND type='a.one'", (mid,))  # before there is a pull request, a drift still asks again
    assert missions.authorize(conn, jobs_of(conn, mid)["a.two"])[0] is False and mrow(conn, mid)["status"] == "waiting"


# ---- finding 5: the stop switch during a fetch is a stop pause, not a Claude limit -----------------------------------------------------

def test_the_stop_switch_during_a_fetch_pauses_as_stop_and_resume_goes_on(conn, monkeypatch):
    from cc import fetcher, llm, registry
    registry.load()

    def stopped(*a, **k):
        raise llm.Stopped("the stop switch is on")
    monkeypatch.setattr(fetcher, "fetch", stopped)
    mid = started(conn, card(steps=[Step(type="agent.fetch", input={"question": "q", "schema": {"type": "object"}})]))
    jobs.run_due(conn)
    assert mrow(conn, mid)["pause_reason"] == states.STOP and kinds(conn, mid) == ["resume", "stop"]
    assert missions.resume(conn, mid) and mrow(conn, mid)["status"] == "running"


# ---- finding 7: a cut-off adoption check runs again -----------------------------------------------------------------------------------

def test_an_adoption_check_cut_off_by_a_restart_is_queued_again_with_time_to_finish(conn):
    mid = started(conn)
    jid = jobs.enqueue(conn, "agent.adopt", {}, app="demo", mission_id=mid, idem_key=f"{mid}:adopt:1")
    conn.execute("UPDATE job SET status='running', worker='tick:1:x', locked_at=?, heartbeat_at=? WHERE id=?", (db.iso(), db.iso(), jid))
    assert jobs.interrupt(conn, jid, why="stopped by a restart") == "queued"
    assert mrow(conn, mid)["status"] == "running" and jobs.ceiling_s("agent.adopt") == 45 * 60


# ---- finding 9: which pull requests a card really holds -----------------------------------------------------------------------------

def test_recorded_prs_counts_open_and_finished_cards_and_real_records(conn):
    from cc import agent
    def holder(output, status="paused"):
        mid = raw(conn, [Step(type="agent.code")], status=status)
        conn.execute("UPDATE job SET output=? WHERE mission_id=?", (json.dumps(output), mid))
        return mid
    shut = holder({"pr_url": "https://github.com/o/r/pull/1"}, "declined")
    asked = holder({"adopt_request": {"pr_url": "https://github.com/o/r/pull/2"}})
    mixed = holder({"pr_url": "https://github.com/Owner/Repo/pull/3"})
    delivered = holder({"pr_url": "https://github.com/o/r/pull/4"}, "done")
    got = agent.recorded_prs(conn)
    assert got == {"https://github.com/owner/repo/pull/3": mixed, "https://github.com/o/r/pull/4": delivered}, (shut, asked)  # a declined card and a mere request do not count; keys compare in lower case


def test_a_web_delivery_for_a_pull_request_on_another_open_card_is_refused(conn):
    from cc import lanes
    url = "https://github.com/o/r/pull/9"
    first = raw(conn, [Step(type="agent.code")], status="paused")
    conn.execute("UPDATE job SET output=? WHERE mission_id=?", (json.dumps({"pr_url": url.replace("/o/", "/O/")}), first))
    second = raw(conn, [Step(type="web.result")], status="paused", reason=lanes.WEB_RECEIPT)
    conn.execute("UPDATE job SET status='paused', error=? WHERE mission_id=?", (lanes.WEB_RECEIPT, second))
    with pytest.raises(ValueError, match=f"already recorded on card {first}"):
        lanes.record_web_delivery(conn, second, "Opened the change and the checks pass", url)
    conn.execute("UPDATE mission SET status='declined' WHERE id=?", (first,))
    assert lanes.record_web_delivery(conn, second, "Opened the change and the checks pass", url)["status"] == "running"


# ---- R1: a site card finds its repo when the registered folder is another clone of the same GitHub repository ----------------------------

def test_a_site_card_finds_the_registered_repo_by_its_github_origin(tmp_path, monkeypatch):
    import subprocess
    from cc import agent, lanes, product
    def clone(name, url):
        d = tmp_path / name
        d.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=d, check=True)
        subprocess.run(["git", "remote", "add", "origin", url], cwd=d, check=True)
        return d
    routine, registered = clone("routine-clone", "git@github.com:demo/demo-web.git"), clone("ops-hq", "https://github.com/Demo/demo-web")
    other = clone("other", "https://github.com/demo/another")
    repo = lambda d: {"id": d.name, "path": str(d), "exists": True}  # noqa: E731
    monkeypatch.setattr(lanes, "lcfg", lambda app: {"web": {"clone": str(routine)}})
    monkeypatch.setattr(product, "repos_for", lambda app: [repo(other), repo(registered)])
    assert agent.adopt_repo({"steps": []}, "demo")["id"] == "ops-hq"
    monkeypatch.setattr(product, "repos_for", lambda app: [repo(other)])
    assert agent.adopt_repo({"steps": []}, "demo") is None


# ---- R2: the wait on a measuring card names no hours ---------------------------------------------------------------------------------

def test_a_measuring_card_says_when_its_result_comes_without_hours(conn):
    mid = started(conn, card(steps=[Step(type="a.one", input={"when": "end", "after_hours": 1})]))
    why = phase.of(conn, mrow(conn, mid))["why"]
    assert why.startswith("Waits for its result on ") and " h " not in why


def test_one_malformed_output_does_not_block_authorize(conn):
    mid = started(conn)
    conn.execute("UPDATE job SET output='not json' WHERE mission_id=? AND type='a.one'", (mid,))
    assert missions.authorize(conn, jobs_of(conn, mid)["a.two"])[0] is True
