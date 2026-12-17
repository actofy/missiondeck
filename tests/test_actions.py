"""The invariant behind the card's `actions`: every state a card can be in has a way forward besides Stop, and each action the engine lists is one it accepts there."""
import json

import pytest

from cc import actions, agent, coding_findings, db, jobs, lanes, missions, phase, states, tplset
from cc.missions import Publish, Step
from test_dead_ends_lifecycle import card, jobs_of, mrow, paused_with, raw, run_job, started

@pytest.fixture(autouse=True)
def a_repo(monkeypatch):
    """The card's repo is on this machine unless a test says otherwise (adoption needs it)."""
    monkeypatch.setattr(agent, "adopt_repo", lambda card, app: {"exists": True})


PENDING = {  # ops with no engine check here
    "cursor_edits": "needs a real coding worktree (covered by test_agent)",
    "record_release": "product.mark_shipped needs a delivered, reviewed pull request (covered by test_product)",
}
UNTIL = "https://github.com/o/r/pull/1"
AGENT = [Step(type="agent.code")]


def agent_card(conn, reason, output=None, status="paused", error=None):
    mid = raw(conn, AGENT, status=status, reason=reason)
    jid = conn.execute("SELECT id FROM job WHERE mission_id=?", (mid,)).fetchone()["id"]
    if output and "investigation" in output:
        output["investigation"]["job_id"] = jid
    conn.execute("UPDATE job SET status='paused', error=?, output=? WHERE mission_id=?", (error or reason, json.dumps(output or {}), mid))
    return mid


def finding(body):
    return {"investigation": {"state": "no_change", "job_id": "x", "body": body, "category": "already_satisfied", "reason": body, "recorded_at": "2026-12-07T00:00:00",
                              "historical_excerpt": False, "truncated": False, "repo": "r", "checks": "not_run"}}


def with_job(conn, step_type, reason):
    mid = raw(conn, [Step(type=step_type)], status="paused", reason=reason)
    conn.execute("UPDATE job SET status='paused', error=? WHERE mission_id=?", (reason, mid))
    return mid


def own_limit(conn):
    c = card()
    run = {**tplset.run_of(conn, c.model_dump()), "claude_max_usd": 1.0}
    mid = raw(conn, c.steps, status="paused", reason="x", run=run)
    conn.execute("UPDATE mission SET pause_reason=? WHERE id=?", (states.CLAUDE_LIMIT + "this card has spent $1.00 of its $1.00 maximum", mid))
    conn.execute("UPDATE job SET status='paused', error='mission is paused' WHERE mission_id=?", (mid,))
    db.add_spend(conn, "anthropic", 1.0, app="demo", mission_id=mid)
    return mid


def handoff(conn):
    c = card(template="product.fix", steps=[Step(type="product.handoff")], result="Fix the paywall")
    mid = raw(conn, c.steps, status="paused", reason=states.HANDOFF + "/x/h.md", template="product.fix")
    conn.execute("UPDATE job SET status='paused', error=? WHERE mission_id=?", (states.HANDOFF + "/x/h.md", mid))
    return mid


def pages_handoff(conn):
    mid = raw(conn, [Step(type="pages.build")], status="paused", reason=states.HANDOFF + "/x/h.md")
    conn.execute("UPDATE job SET status='paused', error=? WHERE mission_id=?", (states.HANDOFF + "/x/h.md", mid))
    return mid


def web_receipt(conn):
    mid = raw(conn, [Step(type="web.result", input={"when": "end", "after_hours": 1})], status="paused", reason=lanes.WEB_RECEIPT)
    conn.execute("UPDATE job SET status='paused', error=? WHERE mission_id=?", (lanes.WEB_RECEIPT, mid))
    return mid


def decision_evidence(conn):
    mid = raw(conn, [Step(type="decision.collect"), Step(type="decision.verify")], status="paused", reason=states.EVIDENCE + "Record what was done and a reference to the result.", template="decision.review")
    conn.execute("UPDATE job SET status='done' WHERE mission_id=? AND type='decision.collect'", (mid,))
    conn.execute("UPDATE job SET status='paused', error=? WHERE mission_id=? AND type='decision.verify'", (states.EVIDENCE + "Record what was done and a reference to the result.", mid))
    from cc import decision_work
    assert mrow(conn, mid)["pause_reason"] == decision_work.WAIT
    return mid


def stopped_mid_step(conn):
    mid = raw(conn, [Step(type="youtube.comment")], status="paused", reason=states.LOOK_STOPPED)
    conn.execute("UPDATE job SET status='paused', error=? WHERE mission_id=?", (states.LOOK_STOPPED, mid))
    return mid


def waiting(conn, **kw):
    return missions.propose(conn, app="demo", card=card(**kw))


def ask(conn):
    mid = raw(conn, [Step(type="a.one"), Step(type="a.two")], status="paused", reason="ask: a.two")
    conn.execute("UPDATE job SET status='done' WHERE mission_id=? AND type='a.one'", (mid,))
    conn.execute("UPDATE job SET status='paused', error=? WHERE mission_id=? AND type='a.two'", (states.hold_error("ask: a.two"), mid))
    return mid


# state -> (builder, the forward ops it must offer, first)
CASES = {
    "waiting yes": (lambda c: waiting(c), ["approve"]),
    "waiting answer": (lambda c: missions.propose(c, app="demo", card=card(steps=[], question="Is it ok?", lane="decision")), ["answer"]),
    "preview": (lambda c: first_run_done(c), ["go"]),
    "preview, first run still going": (lambda c: started(c, card(steps=[Step(type="a.one"), Step(type="a.two", publishes=True)], publishes=[Publish(channel="ig", count=1)], show_me_first=True)), []),
    "preview, agent step": (lambda c: agent_card(c, "preview", error=states.HOLD_PREVIEW), ["go", "adopt_pr"]),
    "stop": (lambda c: paused_with(c, states.STOP), ["resume"]),
    "ask": (ask, ["go"]),
    "ask on the agent step": (lambda c: agent_card(c, states.ASK + "agent.code", error=states.hold_error(states.ASK + "agent.code")), ["go", "adopt_pr"]),
    "handoff": (handoff, ["adopt_pr", "agent_version", "resume", "close"]),
    "handoff with no adopt and no agent version": (pages_handoff, ["resume", "close"]),
    "review": (lambda c: agent_card(c, states.REVIEW + UNTIL, {"pr_url": UNTIL}), ["merged"]),
    "look: agent stopped on an error": (lambda c: agent_card(c, "look: the agent stopped with an error: boom"), ["retry", "adopt_pr", "replan", "close"]),
    "look: repo binding changed": (lambda c: agent_card(c, "look: The registered repository or check command changed since approval. Review the updated scope."), ["adopt_pr", "replan", "close"]),
    "look: the agent never changes itself": (lambda c: agent_card(c, "look: the agent never changes Command Center itself (Phase 0 rule R53)."), ["adopt_pr", "replan", "close"]),
    "look: non-Claude worker": (lambda c: agent_card(c, "look: the agent runs on a Claude model, and this card's worker model is gpt-x"), ["adopt_pr", "replan", "close"]),
    "no change": (lambda c: agent_card(c, states.NO_CHANGE + "it is there", finding("ALREADY_SATISFIED: it is there")), ["retry_evidence", "adopt_pr", "replan", "close"]),
    "legacy no change": (lambda c: agent_card(c, states.LEGACY_NO_CHANGE + ". It said: SCOPE_CONFLICT: x"), ["retry_evidence", "adopt_pr", "replan", "close"]),
    "look on another step": (lambda c: with_job(c, "aso.check", "look: the claims scan found a claim"), ["retry", "close"]),
    "stopped mid-step": (stopped_mid_step, ["clear_hold", "replan", "close"]),
    "outside write": (lambda c: with_job(c, "cartesia.voice", states.LOOK_OUTSIDE + "voice) started at 2026-12-07T00:00:00Z and no receipt came back; check before repeating it"), ["clear_hold", "replan", "close"]),
    "pull request closed": (lambda c: agent_card(c, states.PR_CLOSED + UNTIL), ["adopt_pr", "replan", "close"]),
    "evidence on web.result": (web_receipt, ["record_delivery", "adopt_pr"]),
    "evidence on decision.verify": (decision_evidence, ["record_delivery"]),
    "own Claude limit": (own_limit, ["raise_limit", "replan", "close"]),
    "month cap": (lambda c: paused_with(c, states.MONTH_CAP + "$60.00 is used up"), ["resume"]),
    "month cap (fetcher's words)": (lambda c: paused_with(c, "Claude limit: anthropic cap $60.00: spent $59.99 + worst case $0.10"), ["resume"]),
    "stalled": (lambda c: paused_with(c, "stalled: a.one ran past its 20-minute limit 3 times"), ["retry"]),
    "slot": (lambda c: paused_with(c, "already 3 missions running"), ["resume"]),
    "lock": (lambda c: paused_with(c, "locked by another mission: k:x"), ["resume"]),
    "daily": (lambda c: paused_with(c, "reels: daily limit of 3 posts reached"), ["resume"]),
    "no free slot": (lambda c: paused_with(c, "no free slot in the next 14 days for youtube"), ["resume"]),
    "review slots": (lambda c: paused_with(c, "both review slots are busy or cpp:x is itself in review (2 pages in review); resume when one is decided"), ["resume"]),
    "gmail": (lambda c: paused_with(c, "Delivery is unconfirmed. Check Gmail Sent before starting a new series."), ["resume"]),
    "gmail signed out": (lambda c: paused_with(c, "Gmail is not signed in. Run cc outreach gmail-auth once."), ["resume"]),
    "billing follow-up ended": (lambda c: paused_with(c, states.make("billing_ended", "Wait for the repair to ship.")), ["resume", "close"]),
    "plan money": (lambda c: paused_with(c, "the voice would cost $3.00 and the card has $1.00 left for cartesia"), ["replan", "close"]),
    "plan posts": (lambda c: paused_with(c, "reels: card allows 2 posts, all done"), ["replan", "close"]),
    "failed check": (lambda c: paused_with(c, "page failed its checks: no source"), ["retry"]),
    "failed step on a running card": (lambda c: failed_running(c), ["retry"]),
    "running, measuring": (lambda c: started(c), []),
}


def first_run_done(conn):
    mid = started(conn, card(steps=[Step(type="a.one"), Step(type="a.two", publishes=True)], publishes=[Publish(channel="ig", count=1)], show_me_first=True))
    conn.execute("UPDATE job SET status='done' WHERE mission_id=? AND type='a.one'", (mid,))
    return mid


def failed_running(conn):
    mid = started(conn)
    conn.execute("UPDATE job SET status='failed', error='boom' WHERE mission_id=? AND type='a.one'", (mid,))
    return mid


def listed(conn, mid):
    m = dict(mrow(conn, mid))
    m["card"] = json.loads(m["card"])
    return actions.for_card(conn, m, phase.of(conn, m))


def accepts(conn, mid, a):
    """Run the engine function behind one listed action in this state: it must not raise."""
    op = a["op"]
    sig = lambda: missions.card_sig(json.loads(mrow(conn, mid)["card"]))  # noqa: E731
    if op in ("go", "retry", "resume", "merged"):
        missions.resume(conn, mid)
    elif op == "approve":
        missions.decide(conn, mid, "yes", sig())
    elif op == "answer":
        missions.decide(conn, mid, "yes", sig(), answer_only=True)
    elif op == "clear_hold":
        missions.clear_hold(conn, mid, "demo", a["job_id"])
    elif op == "raise_limit":
        missions.raise_limit(conn, mid, 3.0)
    elif op == "replan":
        missions.tweak(conn, mid, {})
    elif op == "close":
        for kind in ("satisfied",):
            missions.close_as(conn, mid, "demo", kind, "checked")
    elif op == "agent_version":
        missions.agent_version(conn, mid)
    elif op == "retry_evidence":
        job = conn.execute("SELECT * FROM job WHERE mission_id=? AND status='paused'", (mid,)).fetchone()
        view = coding_findings.view(conn, mrow(conn, mid))
        coding_findings.retry(conn, mid, "demo", view["job_id"], view["recorded_at"], "the file is missing")
        assert job
    elif op == "record_delivery":
        if mrow(conn, mid)["pause_reason"] == lanes.WEB_RECEIPT:
            lanes.record_web_delivery(conn, mid, "Opened the change and the checks pass", UNTIL)
        else:
            from cc import decision_work
            decision_work.record_review(conn, mid, "It was done by hand", "ticket 12")
    elif op == "stop":
        missions.kill(conn, mid, "owner")
    elif op == "adopt_pr":
        assert agent.adoptable(conn, mrow(conn, mid))  # offered means accepted (test_adopt_pr runs the adoption itself)
    elif op == "scout":
        assert phase.of(conn, dict(mrow(conn, mid)) | {"card": json.loads(mrow(conn, mid)["card"])})["need"] == "outreach_review"
    else:
        assert op in PENDING, f"{op} has no engine check and is not listed as pending"


@pytest.mark.parametrize("name", CASES)
def test_every_state_has_a_way_forward_and_the_engine_accepts_each_action(conn, name):
    build, forward = CASES[name]
    mid = build(conn)
    ops = [a["op"] for a in listed(conn, mid)]
    status = mrow(conn, mid)["status"]
    assert ops[:len(forward)] == forward, (name, ops)
    assert all(set(a) >= {"op", "label"} for a in listed(conn, mid))
    if status != "waiting":
        assert ops[-1] == "stop"  # Stop is last, on every live card (a waiting card is answered or declined on the plan tab)
    assert forward or ops == ["stop"]
    for op in ops:
        fresh = build(conn)  # one state per action: an action may change the card
        accepts(conn, fresh, next(x for x in listed(conn, fresh) if x["op"] == op))


def test_every_kind_in_states_has_a_case(conn):
    """A kind added to cc/states.py with no case here has no tested way forward."""
    covered = set()
    for name, (build, forward) in CASES.items():
        mid = build(conn)
        if mrow(conn, mid)["status"] == "paused":
            covered.add(states.split(mrow(conn, mid)["pause_reason"])[0])
    assert set(states.KINDS) - covered == set(), set(states.KINDS) - covered


def test_terminal_cards_and_ideas_have_no_actions(conn):
    for status in ("done", "declined", "killed", "rejected", "expired", "idea"):
        mid = raw(conn, [Step(type="a.one")], status=status)
        assert listed(conn, mid) == [], status


def test_release_and_outreach_evidence_map_to_their_ops(conn):
    mid = started(conn)
    m = dict(mrow(conn, mid))
    m["card"] = json.loads(m["card"])
    for need, op in (("release", "record_release"), ("acceptance", "record_release"), ("review_evidence", "record_delivery"), ("outreach_review", "scout"), ("retry", "retry")):
        ph = {**phase.of(conn, m), "phase": "you", "need": need, "why": "x"}
        assert [a["op"] for a in actions.for_card(conn, m, ph)] == [op, "stop"], need


def test_hints_say_what_the_owner_needs_to_know(conn):
    month = {a["op"]: a for a in listed(conn, paused_with(conn, states.MONTH_CAP + "$60.00 is used up"))}
    assert "1st of the month" in month["resume"]["hint"] and "caps_monthly_usd" in month["resume"]["hint"] and "raise_limit" not in month
    for reason in ("already 3 missions running", "locked by another mission: k:x", "no free slot in the next 14 days for youtube"):
        assert "by itself" in listed(conn, paused_with(conn, reason))[0]["hint"]
    assert "Gmail" in listed(conn, paused_with(conn, "Gmail is not signed in."))[0]["hint"]
    review = listed(conn, agent_card(conn, states.REVIEW + UNTIL, {"pr_url": UNTIL, "adopted": True}))[0]
    plain = listed(conn, agent_card(conn, states.REVIEW + UNTIL, {"pr_url": UNTIL}))[0]
    assert "adopted" in review["hint"] and "adopted" not in plain["hint"]


def test_agent_version_is_listed_only_when_the_engine_would_accept_it(conn):
    handed = handoff(conn)
    assert "agent_version" in [a["op"] for a in listed(conn, handed)]
    plain = raw(conn, [Step(type="product.handoff")], status="paused", reason=states.HANDOFF + "/x/h.md")  # no template: no code for the agent to write
    conn.execute("UPDATE job SET status='paused', error=? WHERE mission_id=?", (states.HANDOFF + "/x/h.md", plain))
    assert [a["op"] for a in listed(conn, plain)] == ["adopt_pr", "resume", "close", "stop"]
    with pytest.raises(ValueError):
        missions.agent_version(conn, plain)


def test_a_billing_recovery_card_does_not_offer_new_evidence(conn, monkeypatch):
    from cc import decision_work
    mid = agent_card(conn, states.NO_CHANGE + "x", finding("MISSING_EVIDENCE: x"))
    assert listed(conn, mid)[0]["op"] == "retry_evidence"
    monkeypatch.setattr(decision_work, "can_recover", lambda conn, mid: True)
    assert "retry_evidence" not in [a["op"] for a in listed(conn, mid)]
    _ = jobs, jobs_of, run_job


def test_adopt_is_not_offered_where_no_repo_folder_is_found(conn, monkeypatch):
    mid = agent_card(conn, "look: the agent stopped with an error: boom")
    assert "adopt_pr" in [a["op"] for a in listed(conn, mid)]
    monkeypatch.setattr(agent, "adopt_repo", lambda card, app: None)
    assert "adopt_pr" not in [a["op"] for a in listed(conn, mid)]
    monkeypatch.setattr(agent, "adopt_repo", lambda card, app: {"exists": False})
    assert "adopt_pr" not in [a["op"] for a in listed(conn, mid)]
