from workflow_fixtures import delivered
import json
from datetime import timedelta

import pytest
from pydantic import ValidationError

from cc import config, constitution, db, jobs, missions
from cc.missions import Buy, Card, Publish, Step


def make_card(**kw) -> Card:
    base = dict(result="3 reels posted", lane="reels", why="installs flat (m.installs)", cites=["m.installs"],
                steps=[Step(type="write"), Step(type="post", input={"channel": "ig"}, publishes=True)],
                publishes=[Publish(channel="ig", count=2)], checks=["claims"], target_metric="m.installs", baseline=10,
                min_sample=50, success_at=20, kill_at=5, decide_on="2026-12-20")
    return Card(**{**base, **kw})


def approved(conn, card=None, **kw) -> str:
    mid = missions.propose(conn, app="demo", card=card or make_card(**kw))
    missions.decide(conn, mid, "yes", missions.card_sig(json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])))
    return mid


def jrow(conn, jid):
    return conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone()


def mrow(conn, mid):
    return conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()


def done(conn, jid, day=None):
    conn.execute("UPDATE job SET status='done', updated_at=? WHERE id=?", (day or db.iso(), jid))


def test_card_validation():
    with pytest.raises(ValidationError):
        Card(result="r", lane="l", why="w", steps=[])
    assert Card(result="r", lane="l", why="w", steps=[], question="ok?").question
    for days in (0, 15):
        with pytest.raises(ValidationError):
            make_card(days=days)
    with pytest.raises(ValidationError):
        make_card(buys=[Buy(provider="p", what="w", why="y", unit_price="$1", max_usd=-1)])


def test_propose_is_waiting_and_card_roundtrips(conn):
    mid = missions.propose(conn, app="demo", card=make_card(), critic={"score": 9})
    [w] = missions.list_waiting(conn, "demo")
    assert w["id"] == mid and w["card"]["steps"][1]["publishes"] is True and w["critic"] == {"score": 9}


def test_start_enqueues_in_order_with_stable_keys_and_is_idempotent(conn):
    mid = approved(conn, make_card(steps=[Step(type="a"), Step(type="b"), Step(type="c")], publishes=[], checks=[]))
    ids = missions.start(conn, mid)
    assert [jrow(conn, i)["idem_key"] for i in ids] == [f"{mid}:1:{n}:{t}" for n, t in enumerate("abc")]
    assert [jrow(conn, i)["seq"] for i in ids] == [0, 1, 2]
    assert missions.start(conn, mid) == ids and conn.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 3
    assert mrow(conn, mid)["status"] == "running"


def test_start_requires_approval(conn):
    mid = missions.propose(conn, app="demo", card=make_card())
    with pytest.raises(ValueError):
        missions.start(conn, mid)


def test_multi_day_advance(conn):
    mid = approved(conn, make_card(days=2, steps=[Step(type="a")], publishes=[], checks=[]))
    [j1] = missions.start(conn, mid)
    tomorrow = db.utcnow().date() + timedelta(days=1)
    assert missions.advance(conn, mid, tomorrow) == []  # day 1 not done
    done(conn, j1)
    assert missions.advance(conn, mid, db.utcnow().date()) == []  # same calendar day
    [j2] = missions.advance(conn, mid, tomorrow)
    assert jrow(conn, j2)["idem_key"] == f"{mid}:2:0:a"
    done(conn, j2)
    assert missions.advance(conn, mid, tomorrow + timedelta(days=1)) == []  # never past `days`


def test_lock_held_by_another_mission_pauses(conn):
    a = approved(conn, make_card(lock_keys=["page:main"], steps=[Step(type="a")], publishes=[], checks=[]))
    b = approved(conn, make_card(lock_keys=["page:main"], steps=[Step(type="a")], publishes=[], checks=[]))
    assert missions.start(conn, a)
    assert missions.start(conn, b) == []
    assert mrow(conn, b)["status"] == "paused" and "page:main" in mrow(conn, b)["pause_reason"]
    assert mrow(conn, a)["status"] == "running"


@pytest.mark.parametrize("kw", [{"show_me_first": True}, {}])  # owner switch, then probation (no step has run live)
def test_preview_gate_and_resume(conn, kw):
    mid = approved(conn, make_card(**kw))
    write, post = missions.start(conn, mid)
    m = mrow(conn, mid)
    assert (m["status"], m["pause_reason"]) == ("paused", "preview")
    assert (jrow(conn, write)["status"], jrow(conn, post)["status"]) == ("queued", "paused")
    assert missions.authorize(conn, jrow(conn, write))[0] is True  # the work before the post runs
    done(conn, write)
    conn.execute("UPDATE job SET status='queued' WHERE id=?", (post,))  # even if it were queued, it may not run yet
    assert missions.authorize(conn, jrow(conn, post)) == (False, "mission is paused")
    conn.execute("UPDATE job SET status='paused' WHERE id=?", (post,))
    missions.resume(conn, mid)
    assert mrow(conn, mid)["status"] == "running" and jrow(conn, post)["status"] == "queued"
    assert missions.authorize(conn, jrow(conn, post))[0] is True


def test_no_preview_once_every_step_has_run_live(conn):
    for t in ("write", "post"):
        done(conn, jobs.enqueue(conn, t, {}, app="demo"))
    mid = approved(conn)
    missions.start(conn, mid)
    assert mrow(conn, mid)["status"] == "running"


def test_dry_run_jobs_do_not_end_probation(conn):
    for t in ("write", "post"):
        done(conn, jobs.enqueue(conn, t, {}, app="demo", dry_run=True))
    mid = approved(conn)
    missions.start(conn, mid)
    assert mrow(conn, mid)["pause_reason"] == "preview"


def test_resume_after_lock_pause_starts_the_mission(conn):
    a = approved(conn, make_card(lock_keys=["k"], steps=[Step(type="a")], publishes=[], checks=[]))
    b = approved(conn, make_card(lock_keys=["k"], steps=[Step(type="a")], publishes=[], checks=[]))
    missions.start(conn, a)
    missions.start(conn, b)
    conn.execute("DELETE FROM mission_lock")
    assert len(missions.resume(conn, b)) == 1 and mrow(conn, b)["status"] == "running"


def running_mission(conn, **kw):
    for t in ("write", "post"):
        done(conn, jobs.enqueue(conn, t, {}, app="demo"))  # past probation
    mid = approved(conn, make_card(**kw))
    ids = missions.start(conn, mid)
    return mid, ids


def test_spend_over_max_pauses(conn):
    mid, (_, post) = running_mission(conn, buys=[Buy(provider="apify", what="trends", why="w", unit_price="$0.003", max_usd=0.6)])
    db.add_spend(conn, "apify", 0.4, mission_id=mid)
    assert missions.authorize(conn, jrow(conn, post))[0] is True
    db.add_spend(conn, "apify", 0.3, mission_id=mid)
    ok, why = missions.authorize(conn, jrow(conn, post))
    assert not ok and "apify" in why
    assert mrow(conn, mid)["status"] == "paused" and mrow(conn, mid)["pause_reason"] == why


def test_provider_not_on_card_refused_but_anthropic_is_not(conn):
    mid, (_, post) = running_mission(conn)
    db.add_spend(conn, "anthropic", 5, mission_id=mid)
    assert missions.authorize(conn, jrow(conn, post))[0] is True
    db.add_spend(conn, "elevenlabs", 0.1, mission_id=mid)
    ok, why = missions.authorize(conn, jrow(conn, post))
    assert not ok and "elevenlabs" in why


def test_channel_not_on_card_refused(conn):
    mid, _ = running_mission(conn)
    jid = jobs.enqueue(conn, "post", {"channel": "tiktok"}, app="demo", mission_id=mid)
    assert missions.authorize(conn, jrow(conn, jid)) == (False, "channel 'tiktok' is not on the card")


def test_publish_count_is_per_day_times_days(conn):
    mid, (_, post) = running_mission(conn, days=2, publishes=[Publish(channel="ig", count=1)])
    other = jobs.enqueue(conn, "post", {"channel": "ig"}, app="demo", mission_id=mid, idem_key="x")
    yesterday = db.iso(db.utcnow() - timedelta(days=1))
    done(conn, post, yesterday)
    assert missions.authorize(conn, jrow(conn, other))[0] is True  # 1 of 2 used
    done(conn, other, yesterday)
    third = jobs.enqueue(conn, "post", {"channel": "ig"}, app="demo", mission_id=mid, idem_key="y")
    ok, why = missions.authorize(conn, jrow(conn, third))
    assert not ok and "all done" in why


def test_hard_daily_limit_holds_whatever_the_card_says(conn):
    mid, (_, post) = running_mission(conn, publishes=[Publish(channel="ig", count=10)])
    for i in range(3):
        done(conn, jobs.enqueue(conn, "post", {"channel": "ig"}, app="demo", mission_id=mid, idem_key=f"d{i}"))
    ok, why = missions.authorize(conn, jrow(conn, post))
    assert not ok and "daily limit" in why


def test_publishing_step_without_channel_refused(conn):
    mid, (_, post) = running_mission(conn, steps=[Step(type="write"), Step(type="post", publishes=True)])
    assert missions.authorize(conn, jrow(conn, post)) == (False, "publishing step names no channel")


def test_running_missions_limit(conn, monkeypatch):
    monkeypatch.setitem(config.cfg()["limits"], "running_missions", 1)
    a = approved(conn, make_card(steps=[Step(type="a")], publishes=[], checks=[]))
    b = approved(conn, make_card(steps=[Step(type="a")], publishes=[], checks=[]))
    assert missions.start(conn, a) and missions.start(conn, b) == []
    assert "1 missions running" in mrow(conn, b)["pause_reason"]


def test_tweak_voids_the_old_yes(conn):
    mid = approved(conn)
    new = missions.tweak(conn, mid, {"days": 3})
    old, n = mrow(conn, mid), mrow(conn, new)
    assert (old["status"], old["decline_reason"]) == ("declined", "tweaked")
    assert (n["status"], n["parent_id"], n["approved_sig"]) == ("waiting", mid, None) and json.loads(n["card"])["days"] == 3
    with pytest.raises(ValueError):
        missions.start(conn, new)
    assert missions.lessons(conn, "demo") == []  # a tweak is not a lesson


@pytest.mark.parametrize("value,sample,verdict", [(25, 100, "scale"), (4, 100, "kill"), (12, 100, "repeat"), (25, 10, "inconclusive")])
def test_judge_higher_is_better(conn, value, sample, verdict):
    mid = approved(conn)
    delivered(conn,mid)
    assert missions.judge(conn, mid, value, sample) == verdict
    m = mrow(conn, mid)
    assert (m["status"], m["verdict"]) == ("done", verdict) and m["cooldown_until"]


@pytest.mark.parametrize("value,verdict", [(2.0, "scale"), (9.0, "kill"), (5.0, "repeat")])
def test_judge_lower_is_better(conn, value, verdict):
    mid = approved(conn, make_card(baseline=6, success_at=3, kill_at=8))
    assert missions.judge(conn, mid, value, 100) == verdict


def test_kill_and_finish_cancel_pending_jobs(conn):
    mid = approved(conn)
    ids = missions.start(conn, mid)
    missions.kill(conn, mid, "bad numbers")
    assert {jrow(conn, i)["status"] for i in ids} == {"canceled"} and mrow(conn, mid)["status"] == "killed"
    assert missions.list_results(conn, "demo")[0]["id"] == mid


def test_queries(conn):
    w = missions.propose(conn, app="demo", card=make_card())
    r = approved(conn)
    missions.start(conn, r)
    missions.set_lesson(conn, r, "hooks beat captions")
    delivered(conn,r)
    missions.judge(conn, r, 25, 100)
    n = missions.propose(conn, app="demo", card=make_card())
    conn.execute("UPDATE mission SET status='declined', decline_reason='too spammy' WHERE id=?", (n,))
    assert [m["id"] for m in missions.list_waiting(conn, "demo")] == [w]
    assert missions.list_running(conn, "demo") == [] and missions.list_paused(conn, "demo") == []
    got = {x["decline_reason"] or x["lesson"] for x in missions.lessons(conn, "demo")}
    assert got == {"too spammy", "hooks beat captions"}


# ---- constitution ----------------------------------------------------------------------------------------------

BOARD = {"health": [{"key": "revenuecat", "ok": True, "detail": ""}], "binding": {"key": "m.installs", "why": "w"},
         "gates": [{"key": "paid_ads", "label": "Paid ads", "have": 4, "need": 50, "eta_days": 90, "open": False}], "numbers": []}
KNOWN = {"m.installs", "m.trials"}


def test_constitution_passes_a_good_card(conn):
    assert constitution.review(conn, "demo", make_card(), BOARD, KNOWN) == []


def test_pipeline_first(conn):
    sick = {**BOARD, "health": [{"key": "posthog", "ok": False, "detail": "stale"}]}
    assert "numbers are too old or a health check is failing (posthog)" in constitution.review(conn, "demo", make_card(), sick, KNOWN)[0]
    assert constitution.review(conn, "demo", make_card(lane="pipeline", publishes=[], steps=[Step(type="fix")]), sick, KNOWN) == []
    assert constitution.review(conn, "demo", Card(result="r", lane="x", why="w", steps=[], question="?"), sick, KNOWN) == []


def test_unknown_citation_and_locked_key(conn):
    assert any("unknown" in r for r in constitution.review(conn, "demo", make_card(cites=["m.nope"]), BOARD, KNOWN))
    holder = approved(conn, make_card(lock_keys=["page:main"], steps=[Step(type="a")], publishes=[], checks=[]))
    missions.start(conn, holder)
    assert any("locked" in r for r in constitution.review(conn, "demo", make_card(lock_keys=["page:main"]), BOARD, KNOWN))


def test_paid_ads_locked_unless_read_only(conn):
    spend = make_card(lane="ads", publishes=[], checks=[], steps=[Step(type="ads.raise_budget")])
    assert any("paid acquisition" in r for r in constitution.review(conn, "demo", spend, BOARD, KNOWN))
    safe = make_card(lane="ads", publishes=[], checks=[], steps=[Step(type="ads.read"), Step(type="ads.pause")])
    assert constitution.review(conn, "demo", safe, BOARD, KNOWN) == []
    open_ = {**BOARD, "gates": [{**BOARD["gates"][0], "open": True, "eta_days": 0}]}
    assert constitution.review(conn, "demo", spend, open_, KNOWN) == []


def test_buys_and_checks(conn):
    bad = Buy(provider="apify", what="", why="w", unit_price="$1", max_usd=0)
    reasons = constitution.review(conn, "demo", make_card(buys=[bad], checks=[]), BOARD, KNOWN)
    assert any("buy" in r for r in reasons) and any("at least one check" in r for r in reasons)


def test_measurement_required_except_decision_or_pipeline(conn):
    bare = make_card(target_metric=None, baseline=None, min_sample=None, decide_on=None, success_at=None, kill_at=None)
    [r] = constitution.review(conn, "demo", bare, BOARD, KNOWN)
    assert "target_metric" in r and "success_at or kill_at" in r
    assert constitution.review(conn, "demo", bare.model_copy(update={"lane": "pipeline"}), BOARD, KNOWN) == []


def test_gate_decision_card_raised_once(conn):
    [c] = constitution.gate_cards(conn, "demo", BOARD)
    assert c.steps == [] and c.question and c.theme == "paid_ads" and "4 of 50" in c.question
    missions.propose(conn, app="demo", card=c)
    assert constitution.gate_cards(conn, "demo", BOARD) == []
    soon = {**BOARD, "gates": [{**BOARD["gates"][0], "eta_days": 20}]}
    assert constitution.gate_cards(conn, "other", soon) == []
    never = {**BOARD, "gates": [{**BOARD["gates"][0], "eta_days": None}]}
    assert len(constitution.gate_cards(conn, "other", never)) == 1


# ---- reels wiring: several channels per publishing job, and steps that run once after the last day -------------------

def multi_card(**kw) -> Card:
    return make_card(steps=[Step(type="write"), Step(type="post", input={"channels": ["ig", "tt"], "count": 2}, publishes=True),
                            Step(type="measure", input={"when": "end", "after_hours": 24})],
                     publishes=[Publish(channel="ig", count=2), Publish(channel="tt", count=2)], **kw)


def test_one_job_counts_its_posts_on_every_channel_it_names(conn):
    mid = approved(conn, multi_card(days=2))
    missions.start(conn, mid)
    conn.execute("UPDATE mission SET status='running'")
    first = jobs.enqueue(conn, "post", {"channels": ["ig", "tt"], "count": 2}, app="demo", mission_id=mid, idem_key="a")
    assert missions.authorize(conn, jrow(conn, first))[0] is True
    done(conn, first, db.iso(db.utcnow() - timedelta(days=1)))
    again = jobs.enqueue(conn, "post", {"channels": ["ig", "tt"], "count": 2}, app="demo", mission_id=mid, idem_key="b")
    assert missions.authorize(conn, jrow(conn, again))[0] is True  # 2 of 4 used on each channel
    done(conn, again, db.iso(db.utcnow() - timedelta(days=1)))
    third = jobs.enqueue(conn, "post", {"channels": ["ig", "tt"], "count": 2}, app="demo", mission_id=mid, idem_key="c")
    ok, why = missions.authorize(conn, jrow(conn, third))
    assert not ok and "all done" in why


def test_a_channel_off_the_card_refuses_the_whole_job_and_count_is_part_of_the_daily_limit(conn):
    mid = approved(conn, multi_card())
    missions.start(conn, mid)
    conn.execute("UPDATE mission SET status='running'")
    bad = jobs.enqueue(conn, "post", {"channels": ["ig", "yt"], "count": 1}, app="demo", mission_id=mid, idem_key="a")
    assert missions.authorize(conn, jrow(conn, bad)) == (False, "channel 'yt' is not on the card")
    done(conn, jobs.enqueue(conn, "post", {"channels": ["ig"], "count": 2}, app="demo", mission_id=mid, idem_key="b"))
    two_more = jobs.enqueue(conn, "post", {"channels": ["ig"], "count": 2}, app="demo", mission_id=mid, idem_key="c")
    assert not missions.authorize(conn, jrow(conn, two_more))[0]  # 2 done + 2 > the card's 2 a day


def test_end_steps_are_queued_once_after_the_last_day_and_never_block_advance(conn):
    mid = approved(conn, make_card(days=2, steps=[Step(type="a"), Step(type="m", input={"when": "end", "after_hours": 24}),
                                                 Step(type="r", input={"when": "end", "after_hours": 169})], publishes=[], checks=[]))
    [a1] = missions.start(conn, mid)
    conn.execute("UPDATE mission SET status='running'")
    assert conn.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 1  # day 1 has no end steps
    done(conn, a1)
    tomorrow = db.utcnow().date() + timedelta(days=1)
    [a2] = missions.advance(conn, mid, tomorrow)  # an unfinished end step never blocks this
    assert jrow(conn, a2)["type"] == "a" and missions.current_day(conn, mid) == 2
    assert missions.advance(conn, mid, tomorrow) == []  # day 2 not done
    done(conn, a2)
    ends = missions.advance(conn, mid, tomorrow)
    assert [jrow(conn, j)["type"] for j in ends] == ["m", "r"] and all(jrow(conn, j)["run_after"] > db.iso() for j in ends)
    assert missions.advance(conn, mid, tomorrow) == [] and conn.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 4
    assert missions.current_day(conn, mid) == 2


# ---- wiring: dry-run authorize, outcomes, traces, a decision's recorded fact, the buy rules ---------------------------

@pytest.fixture
def outcomes(monkeypatch):
    from cc import learn
    seen = []
    monkeypatch.setattr(learn, "log_outcome", lambda conn, mid, event, **d: seen.append((mid, event, d)) or True)
    return seen


def test_a_dry_run_authorize_does_not_pause_the_mission(conn):
    mid, (_, post) = running_mission(conn, buys=[Buy(provider="apify", what="trends", why="w", unit_price="$0.003", max_usd=0.6)])
    conn.execute("UPDATE mission SET status='running' WHERE id=?", (mid,))
    db.add_spend(conn, "apify", 0.7, mission_id=mid)
    jobs.handler("write", gated=True)(lambda ctx: {})
    jobs.handler("post", gated=True)(lambda ctx: {})
    assert missions.authorize(conn, jrow(conn, post), mutate=False)[0] is False and mrow(conn, mid)["status"] == "running"
    assert jobs.run_due(conn, dry_run=True)[-1]["status"] == "would_pause" and mrow(conn, mid)["status"] == "running"
    assert missions.authorize(conn, jrow(conn, post))[0] is False and mrow(conn, mid)["status"] == "paused"


def test_propose_stores_the_trace_and_logs_the_critic_score(conn, outcomes):
    mid = missions.propose(conn, app="demo", card=make_card(), critic={"by": "model", "score": 9.0, "reasons": []}, trace_id="t-1")
    assert mrow(conn, mid)["trace_id"] == "t-1" and outcomes == [(mid, "proposed", {"score": 9.0})]
    missions.propose(conn, app="demo", card=make_card(), critic={"by": "code", "reasons": ["x"]}, status="rejected")
    assert len(outcomes) == 1  # a code rejection has no score


def test_decide_and_judge_log_their_outcomes(conn, outcomes):
    a, b = approved(conn), missions.propose(conn, app="demo", card=make_card())
    missions.decide(conn, b, "no", "", "too risky")
    delivered(conn,a)
    missions.judge(conn, a, 25.0, 100)
    assert [(e, d) for _, e, d in outcomes] == [("decided", {"answer": "yes", "reason": None}), ("decided", {"answer": "no", "reason": "too risky"}),
                                                ("judged", {"verdict": "scale", "predicted": 20, "actual": 25.0})]


def test_a_yes_on_a_decision_records_its_fact_and_a_no_does_not(conn):
    fact = {"subject": "model_choice:worker", "predicate": "model", "value": "claude-haiku-5-5"}
    card = Card(result="Move worker?", lane="decision", why="w", steps=[], question="Move?", on_yes=fact)
    no, yes = (missions.propose(conn, app="demo", card=card) for _ in range(2))
    missions.decide(conn, no, "no", "", "later")
    assert db.fact_at(conn, "demo", "model_choice:worker", "model") is None
    missions.decide(conn, yes, "yes", missions.card_sig(json.loads(mrow(conn, yes)["card"])))
    assert db.fact_at(conn, "demo", "model_choice:worker", "model") == "claude-haiku-5-5"


def test_later_sets_a_card_aside_and_back_returns_it(conn):
    mid = missions.propose(conn, app="demo", card=make_card())
    assert missions.decide(conn, mid, "later", "") == "waiting"
    assert mrow(conn, mid)["cooldown_until"]
    assert missions.decide(conn, mid, "back", "") == "waiting"
    assert mrow(conn, mid)["cooldown_until"] is None
    with pytest.raises(ValueError, match="not set aside"):
        missions.decide(conn, mid, "back", "")


def test_pin_marks_a_card_and_leaves_its_signature_alone(conn):
    mid = missions.propose(conn, app="demo", card=make_card())
    sig = mrow(conn, mid)["card_sig"]
    first = missions.pin(conn, mid)
    assert first and mrow(conn, mid)["pinned_at"] == first
    assert missions.pin(conn, mid, True) == first  # pinning again keeps the first time
    assert mrow(conn, mid)["card_sig"] == sig and mrow(conn, mid)["status"] == "waiting"
    assert missions.pin(conn, mid, False) is None and mrow(conn, mid)["pinned_at"] is None
    with pytest.raises(KeyError):
        missions.pin(conn, "m_nope")


def test_buys_must_name_a_listed_source_with_its_key(conn):
    def reasons(*buys):
        return constitution.review(conn, "demo", make_card(buys=list(buys)), BOARD, KNOWN)
    ok = lambda p, usd: Buy(provider=p, what="w", why="y", unit_price="$1", max_usd=usd)
    assert any("not a source in sources.yaml" in r for r in reasons(ok("tiktok_magic", 1)))
    assert any("APIFY_TOKEN" in r and "owner step" in r for r in reasons(ok("apify", 1)))
    assert reasons(ok("own_results", 0)) == []  # a free source may be quoted at 0
    assert any("maximum above 0" in r for r in reasons(ok("cartesia", 0)))


def test_a_scout_or_retro_decision_that_cites_nothing_is_rejected(conn):
    def decision(theme, cites):
        return Card(result="r", lane="decision", theme=theme, why="w", cites=cites, steps=[], question="?")
    for theme in ("scout", "retro"):
        assert any("must cite" in r for r in constitution.review(conn, "demo", decision(theme, []), BOARD, KNOWN))
        assert constitution.review(conn, "demo", decision(theme, ["m.installs"]), BOARD, KNOWN) == []
    assert constitution.review(conn, "demo", decision("paid_ads", []), BOARD, KNOWN) == []


def test_room_counts_what_waits_per_lane_in_total_and_for_decisions_separately(conn):
    lane = lambda name, **kw: make_card(lane=name, **kw)
    decision = lambda: make_card(lane="decision", steps=[], question="Yes?")
    for c in (lane("reels"), lane("reels"), lane("youtube"), decision(), decision(), lane("system")):
        missions.propose(conn, app="demo", card=c)
    missions.propose(conn, app="demo", card=lane("youtube"), status="rejected")
    missions.propose(conn, app="demo", card=lane("web"), status="approved")   # answered: no longer waiting
    missions.propose(conn, app="other", card=lane("web"))
    room = missions.Room(conn, "demo")
    assert (room.lane_free("reels"), room.lane_free("youtube"), room.lane_free("web")) == (0, 1, 2)
    assert room.total_free() == 5 and room.decisions_free() == 1  # 3 lane cards wait; decisions and system use no lane slot
    assert "reels lane already has 2" in room.why_not(lane("reels")) and room.why_not(lane("web")) is None
    assert room.why_not(decision()) is None and room.why_not(lane("system")) is None
    room.take(decision())
    assert room.why_not(decision()) == "3 decision cards are already waiting" and room.total_free() == 5


def test_room_stops_at_eight_in_total_and_four_new_in_a_round(conn):
    for i in range(6):
        missions.propose(conn, app="demo", card=make_card(lane=f"lane{i}"))
    room = missions.Room(conn, "demo")
    assert room.total_free() == 2
    room.take(make_card(lane="lane6"))
    room.take(make_card(lane="lane7"))
    assert "8 cards are already waiting" in room.why_not(make_card(lane="lane8"))
    fresh = missions.Room(conn, "other")
    for i in range(4):
        assert fresh.why_not(make_card(lane=f"x{i}")) is None
        fresh.take(make_card(lane=f"x{i}"))
    assert "4 new cards" in fresh.why_not(make_card(lane="x9")) and fresh.why_not(make_card(lane="x9"), round_cap=False) is None


def test_spend_equal_to_the_maximum_still_lets_a_non_buying_step_run(conn):
    mid, (_, post) = running_mission(conn, buys=[Buy(provider="apify", what="trends", why="w", unit_price="$0.003", max_usd=0.6)])
    db.add_spend(conn, "apify", 0.6, mission_id=mid)
    assert missions.authorize(conn, jrow(conn, post))[0] is True and mrow(conn, mid)["status"] == "running"
    db.add_spend(conn, "apify", 0.01, mission_id=mid)
    assert missions.authorize(conn, jrow(conn, post))[0] is False and mrow(conn, mid)["status"] == "paused"


def test_a_buying_step_with_nothing_left_is_refused_and_so_is_an_unknown_provider(conn):
    mid, (_, post) = running_mission(conn, buys=[Buy(provider="apify", what="trends", why="w", unit_price="$0.003", max_usd=0.6)])
    buy = lambda p: jrow(conn, jobs.enqueue(conn, "write", {"buys": [{"provider": p, "max_usd": 0.1}]}, app="demo", mission_id=mid))
    assert missions.authorize(conn, buy("apify"), mutate=False)[0] is True
    db.add_spend(conn, "apify", 0.6, mission_id=mid)
    ok, why = missions.authorize(conn, buy("apify"), mutate=False)
    assert not ok and "nothing is left" in why
    assert not missions.authorize(conn, buy("elevenlabs"), mutate=False)[0]


def test_auto_approve_works_only_for_the_thinking_only_system_templates(conn):
    from cc.templates import Draft, build_card
    from cc import system  # noqa: F401  (registers the templates)
    ok = missions.propose(conn, app="demo", card=build_card(conn, "demo", Draft(template="retro.weekly", title="t", why="w")))
    missions.auto_approve(conn, ok, "weekly")
    row = mrow(conn, ok)
    assert row["status"] == "approved" and row["approved_sig"] == row["card_sig"] and "standing rule" in row["critic"]
    assert missions.start(conn, ok) and mrow(conn, ok)["status"] == "running"
    other = missions.propose(conn, app="demo", card=make_card(lane="system"))           # system lane, no allowlisted template
    reels_card = missions.propose(conn, app="demo", card=make_card(template="retro.weekly"))  # allowlisted name, wrong lane
    buying = missions.propose(conn, app="demo", card=make_card(lane="system", template="scout.weekly", buys=[Buy(provider="apify", what="w", why="y", unit_price="$1", max_usd=1)]))
    from cc import aeo  # noqa: F401  (registers aeo.panel, which must not auto-approve)
    panel = missions.propose(conn, app="demo", card=build_card(conn, "demo", Draft(template="aeo.panel", title="AI answers", why="w")))
    for mid in (other, reels_card, buying, panel):
        with pytest.raises(ValueError):
            missions.auto_approve(conn, mid, "weekly")
        assert mrow(conn, mid)["status"] == "waiting"
    with pytest.raises(ValueError, match="not waiting"):
        missions.auto_approve(conn, ok, "weekly")


def test_aeo_panel_stores_whether_the_answer_names_us(conn, monkeypatch):
    from types import SimpleNamespace
    from cc import aeo, llm
    from cc.templates import Draft
    card = aeo._card(conn, "demo", Draft(template="aeo.panel", title="t", why="w"))
    assert card.lane == "system" and "aeo.panel" not in missions.AUTO_APPROVED and card.steps[0].type == "aeo.panel"
    answers = iter((aeo.Answer(question="q", named=True, position=2, sources=["https://example.com"]),
                    aeo.Answer(question="q2", named=False, position=0, sources=[])))
    monkeypatch.setattr(llm, "call", lambda *a, **k: SimpleNamespace(parsed=next(answers), cost_usd=0.01))
    jid = jobs.enqueue(conn, "aeo.panel", {"questions": ["one", "two"]}, app="demo")
    job = conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone()
    out = aeo.panel(jobs.Ctx(conn, job, {"questions": ["one", "two"]}, False, config.cfg()))
    assert out == {"questions": 2, "named": 1}
    rows = {(r["metric"], r["dim"]): r["value"] for r in conn.execute("SELECT metric, dim, value FROM metric_daily WHERE source='aeo'")}
    assert rows[("named", "one")] == 1 and rows[("position", "two")] == 0 and rows[("mention_rate", "")] == 0.5


def test_a_question_closes_on_its_answer(conn):
    card = Card(result="Q", lane="decision", why="w", steps=[], question="ok?")
    mid = approved(conn, card)
    assert missions.start(conn, mid) == []
    m = mrow(conn, mid)
    assert m["status"] == "done" and json.loads(m["result"])["summary"] == "Answered yes"


def test_start_up_never_repairs_a_stuck_question(conn):
    q = missions.create(conn, app="demo", lane="decision", title="q", card={"result": "r", "lane": "decision", "why": "w", "steps": [], "question": "?"}, status="running")
    conn.execute("UPDATE mission SET approved_at='2026-12-04T10:00:00Z' WHERE id=?", (q,))
    real = missions.create(conn, app="demo", lane="reels", title="r", card={"result": "r", "steps": [{"type": "x"}]}, status="running")
    with_job = missions.create(conn, app="demo", lane="decision", title="j", card={"result": "r", "steps": [], "question": "?"}, status="running")
    jobs.enqueue(conn, "x", {}, app="demo", mission_id=with_job)
    db.init_db(conn)
    assert mrow(conn, q)["status"] == "running"  # init_db never repairs data (it closed an owner decision once; migration 0002 reopened it)
    assert mrow(conn, real)["status"] == "running" and mrow(conn, with_job)["status"] == "running"


def test_r36_yes_binds_models_and_prompts(conn):  # REVIEW R36
    mid = missions.propose(conn, app="demo", card=make_card(template="retro.weekly"))
    missions.decide(conn, mid, "yes", missions.card_sig(json.loads(mrow(conn, mid)["card"])), stamp=True)
    card = json.loads(mrow(conn, mid)["card"])
    assert card["stamp"]["models"] and mrow(conn, mid)["approved_sig"] == missions.card_sig(card) == mrow(conn, mid)["card_sig"]
    assert missions.stamp_drift(conn, card, "demo") is None
    card["stamp"]["models"][next(iter(card["stamp"]["models"]))] = "some-other-model"
    assert "changed after your yes" in missions.stamp_drift(conn, card, "demo")
    old = approved(conn, make_card())  # no template: no stamp, still works
    assert "stamp" not in json.loads(mrow(conn, old)["card"]) and missions.stamp_drift(conn, json.loads(mrow(conn, old)["card"]), "demo") is None
    # a model changed in config after the yes pauses the card instead of running it
    jid = jobs.enqueue(conn, "write", {}, app="demo", mission_id=mid, idem_key=f"{mid}:1:0:write")
    role = next(iter(card["stamp"]["models"]))
    had, before = role in config.cfg()["models"], config.cfg()["models"].get(role)
    config.cfg()["models"][role] = "changed-model"
    try:
        ok, why = missions.authorize(conn, jrow(conn, jid), mutate=False)
    finally:  # put back what config had, not the value this test wrote into the card above
        if had:
            config.cfg()["models"][role] = before
        else:
            config.cfg()["models"].pop(role, None)
    assert not ok and "changed after your yes" in why


def test_get_is_the_public_name_of__get(conn):
    assert missions.get is missions._get
    with pytest.raises(KeyError):
        missions.get(conn, "m_none")


def test_a_stop_is_not_a_verdict(conn):
    """A stopped card measured nothing: it carries no verdict, and the lessons the planner and the script writer read say it was stopped and why."""
    mid = approved(conn)
    missions.start(conn, mid)
    missions.kill(conn, mid, "replaced: pictures moved to another provider")
    assert mrow(conn, mid)["verdict"] is None and mrow(conn, mid)["status"] == "killed"
    row = next(r for r in missions.lessons(conn, "demo") if r["title"] == mrow(conn, mid)["title"])
    assert row["verdict"] is None and row["stopped"] == "replaced: pictures moved to another provider"


def test_the_migration_clears_the_verdict_of_cards_stopped_before(conn):
    import importlib
    mid = approved(conn)
    missions.start(conn, mid)
    missions.kill(conn, mid, "owner")
    conn.execute("UPDATE mission SET verdict='kill' WHERE id=?", (mid,))  # as a stop wrote it before
    out = importlib.import_module("cc.migrations.0004_stops_are_not_verdicts").run(conn)
    assert mrow(conn, mid)["verdict"] is None and len(out) == 1 and mid in out[0]
