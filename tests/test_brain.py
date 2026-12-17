import json
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import cc
from cc import ask, brain, config, db, ideas, learn, llm, missions, templates
from cc.ideas import IdeaOut
from cc.brain import Proposals, Score, Verdicts
from cc.missions import Card, Publish, Step
from cc.templates import Draft, DraftOut, Template

BOARD = {"app": "demo", "as_of": "2026-12-03", "numbers": [
            {"key": "m.installs", "label": "Installs", "value": 12.0, "unit": "/day", "day": 12, "d7": 1, "d28": 2, "fresh": True,
             "source": "asc", "target": 20, "sample": 80}],
         "binding": {"key": "m.installs", "why": "top of the funnel"},
         "gates": [{"key": "paid_ads", "label": "Paid ads", "have": 4, "need": 50, "eta_days": 20, "open": False}],
         "health": [{"key": "posthog", "ok": True, "detail": ""}]}


@pytest.fixture(autouse=True)
def fake_state(monkeypatch):
    st = SimpleNamespace(scoreboard=lambda conn, app: BOARD, metric_ids=lambda conn, app: {"m.installs"}, funnel=lambda conn, app, days=28: {"open": 100})
    monkeypatch.setitem(sys.modules, "cc.state", st)
    monkeypatch.setattr(cc, "state", st, raising=False)
    monkeypatch.setattr(config, "apps", lambda: {"demo": {"themes": ["habits"], "lanes": ["reels", "ads"]}})


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No Langfuse (prompts come from the draft files) and outcomes are recorded in a list, never sent."""
    OUTCOMES.clear()
    monkeypatch.setattr(learn, "log_outcome", lambda conn, mid, event, **d: OUTCOMES.append((mid, event, d)) or True)


OUTCOMES: list[tuple] = []
CARDS: dict[str, Card] = {}


@pytest.fixture(autouse=True)
def card_template(monkeypatch):
    """A template that hands back a prepared Card, so these tests keep exercising review and the critic on exact cards."""
    CARDS.clear()
    monkeypatch.setitem(templates.TEMPLATES, "t.card", Template("t.card", "test", "test", (), lambda conn, app, d: CARDS[d.title]))


def card(name="r", **kw) -> Card:
    c = _card(name, **kw)
    CARDS[name] = c
    return c


def _card(name="r", **kw) -> Card:
    base = dict(result=name, lane="reels", why="w", cites=["m.installs"], steps=[Step(type="write"), Step(type="post", publishes=True)],
                publishes=[Publish(channel="ig", count=2)], checks=["claims"], target_metric="m.installs", baseline=10, min_sample=50,
                success_at=20, decide_on="2026-12-20")
    return Card(**{**base, **kw})


def _out(**kw) -> DraftOut:
    base = dict(cites=[], theme="", books=[], formats=[], channels=[], per_day=0, days=1, page_key="", keywords=[], buys=[], question="")
    return DraftOut(**{**base, **kw})


class Fake:
    """Stands in for llm.call: a canned CEO proposal and critic scores, and a record of every call."""
    def __init__(self, cards, scores=None, lesson="Hooks beat captions.", ideas=()):
        self.cards, self.scores, self.lesson, self.ideas, self.calls = cards, scores, lesson, list(ideas), []

    def __call__(self, role, **kw):
        self.calls.append((role, kw))
        if role == "ceo":
            parsed = Proposals(binding="installs", evidence=["m.installs"],
                               drafts=[c if isinstance(c, DraftOut) else _out(template="t.card", title=c.result, why="w") for c in self.cards],
                               ideas=self.ideas)
        elif role == "critic":
            n = len(json.loads(kw["user_content"])["cards"])
            parsed = Verdicts(scores=[Score(index=i, score=(self.scores or [9] * n)[i], reasons=["ok"]) for i in range(n)])
        else:
            parsed = brain.Lesson(lesson=self.lesson)
        return SimpleNamespace(parsed=parsed, cost_usd=0.1, trace_id="trace-1")


def use(monkeypatch, fake):
    monkeypatch.setattr(llm, "call", fake)
    return fake


def waiting(conn):
    return {r["title"] for r in conn.execute("SELECT title FROM mission WHERE status='waiting'")}


def statuses(conn):
    return {r["title"]: r["status"] for r in conn.execute("SELECT title, status FROM mission")}


def test_morning_rejects_by_code_by_critic_and_proposes(conn, monkeypatch):
    cards = [card("good"), card("unknown cite", cites=["m.nope"]), card("weak"), card("no check", checks=[])]
    fake = use(monkeypatch, Fake(cards, scores=[9, 5]))  # the critic sees only the two code survivors: good, weak
    out = brain.morning(conn, "demo")
    assert statuses(conn) == {"good": "waiting", "unknown cite": "rejected", "weak": "rejected", "no check": "rejected"}
    assert len(out["proposed"]) == 1 and len(out["rejected"]) == 3
    crit = {r["title"]: json.loads(r["critic"]) for r in conn.execute("SELECT title, critic FROM mission")}
    assert crit["unknown cite"]["by"] == "code" and "unknown" in crit["unknown cite"]["reasons"][0]
    assert crit["weak"] == {"by": "model", "score": 5, "reasons": ["ok"]}
    assert [c[0] for c in fake.calls] == ["ceo", "critic"]
    snap = json.loads(fake.calls[0][1]["user_content"])
    assert snap["scoreboard"]["binding"]["key"] == "m.installs" and [l["id"] for l in snap["lanes"]] == ["reels", "youtube", "web"] and "pins" in snap["lanes_off"] and "owner_request" not in snap


def waiting(conn):
    return {r["title"] for r in conn.execute("SELECT title FROM mission WHERE status='waiting'")}


def test_morning_makes_four_cards_at_most_two_per_lane_best_first(conn, monkeypatch):
    missions.propose(conn, app="demo", card=_card("old web", lane="web"))
    cards = [card("a"), card("b"), card("c"), card("d", lane="youtube"), card("e", lane="web"), card("f", lane="web"), card("g", lane="seo"), card("h", lane="store")]
    use(monkeypatch, Fake(cards, scores=[8, 10, 9, 9, 9, 9, 9, 9]))
    out = brain.morning(conn, "demo")
    assert waiting(conn) == {"old web", "b", "c", "d", "e"} and len(out["proposed"]) == 4  # four new; reels b and c beat a
    reasons = {s["title"]: s["reason"] for s in out["skipped"]}
    assert set(reasons) == {"a", "f", "g", "h"} and "reels lane already has 2" in reasons["a"] and "web lane already has 2" in reasons["f"]
    assert "4 new cards" in reasons["g"] and "rejected" not in statuses(conn).values()  # nothing is stored for a card that did not fit


def test_a_lane_that_is_full_gets_no_critic_call_and_a_full_queue_stops_the_round(conn, monkeypatch):
    for n in ("x1", "x2"):
        missions.propose(conn, app="demo", card=_card(n, lane="reels"))
    fake = use(monkeypatch, Fake([card("a"), card("b", lane="youtube")]))
    out = brain.morning(conn, "demo")
    assert [c["result"] for c in json.loads(fake.calls[1][1]["user_content"])["cards"]] == ["b"] and out["skipped"][0]["title"] == "a"
    for i in range(6):
        missions.propose(conn, app="demo", card=_card(f"y{i}", lane=f"l{i}"))
    for i in range(3):
        missions.propose(conn, app="demo", card=Card(result=f"d{i}", lane="decision", why="w", steps=[], question="q"))
    for i in range(20):
        missions.create(conn, app="demo", lane=f"i{i % 7}", title=f"idea {i}", card={"result": "x", "why": "w", "draft": {}}, status="idea")
    fake = use(monkeypatch, Fake([card("c")]))
    assert brain.morning(conn, "demo")["stopped"] == "the queue is full" and fake.calls == []


def test_decision_cards_have_their_own_three_slots_and_never_use_a_lane_slot(conn, monkeypatch):
    for i in range(2):
        missions.propose(conn, app="demo", card=Card(result=f"d{i}", lane="decision", why="w", steps=[], question="q"))
    ask_q = lambda n: _out(template="decision", title=n, why="w", question="Yes?")
    use(monkeypatch, Fake([ask_q("q1"), ask_q("q2"), card("a"), card("b"), card("c")], scores=[9] * 5))
    out = brain.morning(conn, "demo")
    assert waiting(conn) == {"d0", "d1", "q1", "a", "b"}  # a third decision fits; reels still got its two
    assert {s["title"] for s in out["skipped"]} == {"q2", "c"} and "3 decision cards" in out["skipped"][0]["reason"]


def test_morning_adds_gate_decision_card_once(conn, monkeypatch):
    board = {**BOARD, "gates": [{**BOARD["gates"][0], "eta_days": None}]}
    monkeypatch.setattr(sys.modules["cc.state"], "scoreboard", lambda conn, app: board)
    use(monkeypatch, Fake([]))
    brain.morning(conn, "demo")
    brain.morning(conn, "demo")
    assert conn.execute("SELECT COUNT(*) FROM mission WHERE lane='decision' AND status='waiting'").fetchone()[0] == 1


def test_dry_run_stores_nothing_and_calls_no_model(conn, monkeypatch):
    called = []
    real = llm.call
    monkeypatch.setattr(llm, "call", lambda role, **kw: (called.append(kw.get("dry_run")), real(role, **kw))[1])
    out = brain.morning(conn, "demo", dry_run=True)
    assert called == [True, True] and out["worst_case_usd"] > 0 and out["snapshot"]["scoreboard"]["binding"]["key"] == "m.installs"
    assert conn.execute("SELECT COUNT(*) FROM mission").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM spend").fetchone()[0] == 0


def test_constitution_travels_with_the_ceo_and_critic_prompt_each_by_name(conn, monkeypatch):
    fake = use(monkeypatch, Fake([card("good")]))
    asked = []
    monkeypatch.setattr(llm, "_from_langfuse", lambda name: (asked.append(name), (f"LF[{name}]", 3))[1])
    brain.morning(conn, "demo")
    (_, ceo), (_, critic) = fake.calls
    assert ceo["prompt_text"] == "LF[core/command-center/constitution.md]\n\nLF[core/command-center/ceo.md]" and ceo["prompt_name"] == brain.CEO
    assert critic["prompt_text"].endswith("LF[core/command-center/critic.md]") and critic["prompt_text"].startswith("LF[core/command-center/constitution.md]")
    assert asked.count("core/command-center/constitution.md") == 2


def test_each_part_falls_back_to_its_draft_alone(conn, monkeypatch):
    fake = use(monkeypatch, Fake([]))
    monkeypatch.setattr(llm, "_from_langfuse", lambda name: (_ for _ in ()).throw(llm.PromptUnavailable("x")) if "ceo" in name else (f"LF[{name}]", 1))
    brain.morning(conn, "demo")
    text = fake.calls[0][1]["prompt_text"]
    assert text.startswith("LF[core/command-center/constitution.md]") and "# CEO agent" in text


def test_the_ceos_trace_id_is_stored_on_its_cards_and_the_critic_score_is_logged(conn, monkeypatch):
    use(monkeypatch, Fake([card("good"), card("weak")], scores=[9, 5]))
    brain.morning(conn, "demo")
    assert {r["title"]: r["trace_id"] for r in conn.execute("SELECT title, trace_id FROM mission")} == {"good": "trace-1", "weak": "trace-1"}
    assert sorted(d["score"] for _, e, d in OUTCOMES if e == "proposed") == [5, 9]


def test_investigate_runs_the_ceo_through_ask_with_the_read_only_tool(conn, monkeypatch):
    plain = use(monkeypatch, Fake([card("good")]))
    seen = []

    def asking(role, **kw):
        seen.append(kw)
        return plain(role, **kw)
    monkeypatch.setattr(llm, "ask", asking)
    brain.morning(conn, "demo", investigate=True)
    assert len(seen) == 1 and seen[0]["max_steps"] == 6 and seen[0]["max_usd"] == 0.40
    assert [t.name for t in seen[0]["tools"]] == ["sql"] and all(t.read_only for t in seen[0]["tools"]) and [c[0] for c in plain.calls] == ["ceo", "critic"]
    brain.morning(conn, "demo")  # default: no tools, the plain call
    assert len(seen) == 1


def test_the_snapshot_tells_the_ceo_what_data_it_may_buy(conn):
    ids = {s["id"]: s for s in brain.snapshot(conn, "demo")["sources"]}
    assert ids["own_results"]["key_present"] is True and ids["apify"]["usd_per_1000"] > 0 and "value" not in str(ids["apify"].keys())


def test_judge_due_prefers_the_lanes_own_result_function(conn, monkeypatch):
    mid = running(conn, lane="ads", decide_on="2000-01-01", min_sample=10)
    use(monkeypatch, Fake([]))
    monkeypatch.setitem(brain.RESULT_FNS, "ads", lambda c, m: (30.0, 99))
    assert brain.judge_due(conn, "demo") == [mid]
    m = conn.execute("SELECT verdict, result FROM mission WHERE id=?", (mid,)).fetchone()
    assert m["verdict"] == "scale" and json.loads(m["result"]) == {"value": 30.0, "sample": 99}  # the scoreboard's 12 would be "repeat"
    assert [(e, d["verdict"], d["predicted"], d["actual"]) for _, e, d in OUTCOMES if e == "judged"] == [("judged", "scale", 20, 30.0)]


def test_a_lane_function_with_no_value_yet_waits(conn, monkeypatch):
    soon = (db.utcnow() - timedelta(days=2)).date().isoformat()
    mid = running(conn, lane="ads", decide_on=soon)
    use(monkeypatch, Fake([]))
    monkeypatch.setitem(brain.RESULT_FNS, "ads", lambda c, m: (None, 3))
    assert brain.judge_due(conn, "demo") == [] and conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "running"


def test_a_wait_past_its_grace_closes_as_inconclusive_instead_of_waiting_forever(conn, monkeypatch):
    """Dead end (findings 4 row 11): a result with no fresh number kept its running slot for good."""
    mid = running(conn, lane="ads", decide_on="2000-01-01")
    use(monkeypatch, Fake([]))
    monkeypatch.setitem(brain.RESULT_FNS, "ads", lambda c, m: (None, 3))
    assert brain.judge_due(conn, "demo") == [mid]
    row = conn.execute("SELECT status, verdict FROM mission WHERE id=?", (mid,)).fetchone()
    assert (row["status"], row["verdict"]) == ("done", "inconclusive")


def test_command_carries_request_through_the_same_path(conn, monkeypatch):
    fake = use(monkeypatch, Fake([card("asked"), card("bad", cites=["nope"])]))
    out = brain.command(conn, "demo", "post more about stoics")
    assert json.loads(fake.calls[0][1]["user_content"])["owner_request"] == "post more about stoics"
    assert statuses(conn) == {"asked": "waiting", "bad": "rejected"} and len(out["proposed"]) == 1


def running(conn, **kw):
    mid = missions.propose(conn, app="demo", card=card(**kw))
    missions.decide(conn, mid, "yes", missions.card_sig(json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])))
    missions.start(conn, mid)
    conn.execute("UPDATE job SET status='done' WHERE mission_id=?", (mid,))
    conn.execute("UPDATE mission SET status='running' WHERE id=?", (mid,))
    return mid


def test_judge_due_applies_code_verdict_and_writes_lesson(conn, monkeypatch):
    due, later = running(conn, lane="ads", decide_on="2000-01-01"), running(conn, lane="ads", decide_on="2999-01-01")
    use(monkeypatch, Fake([]))
    assert brain.judge_due(conn, "demo") == [due]
    m = conn.execute("SELECT * FROM mission WHERE id=?", (due,)).fetchone()
    assert (m["status"], m["verdict"], m["lesson"]) == ("done", "repeat", "Hooks beat captions.")  # 12 vs success 20, sample 80
    assert conn.execute("SELECT status FROM mission WHERE id=?", (later,)).fetchone()[0] == "running"


def test_judge_due_keeps_verdict_when_lesson_is_blocked(conn, monkeypatch):
    mid = running(conn, lane="ads", decide_on="2000-01-01")

    def blocked(role, **kw):
        raise llm.CapExceeded("cap")
    monkeypatch.setattr(llm, "call", blocked)
    assert brain.judge_due(conn, "demo") == [mid]
    m = conn.execute("SELECT verdict, lesson FROM mission WHERE id=?", (mid,)).fetchone()
    assert (m["verdict"], m["lesson"]) == ("repeat", None)


def test_brief_is_plain_and_pure(conn, monkeypatch):
    fake = use(monkeypatch, Fake([]))
    missions.propose(conn, app="demo", card=card("Three reels"))
    text = brain.brief_md(conn, "demo")
    assert "m.installs" in text and "Installs: 12.0 /day" in text and "Three reels" in text and "Paid ads: 4 of 50, opens in about 20 days" in text
    assert fake.calls == []


def test_a_draft_that_cannot_become_a_card_is_stored_rejected_with_the_reason(conn, monkeypatch):
    drafts = [_out(template="nope", title="invented", why="w"), _out(template="decision", title="no question", why="w"),
              _out(template="decision", title="Lower the bar?", why="w", question="Lower the sample needed?")]
    use(monkeypatch, Fake(drafts))
    out = brain.morning(conn, "demo")
    assert statuses(conn) == {"invented": "rejected", "no question": "rejected", "Lower the bar?": "waiting"} and len(out["rejected"]) == 2
    crit = {r["title"]: json.loads(r["critic"]) for r in conn.execute("SELECT title, critic FROM mission")}
    assert "unknown template" in crit["invented"]["reasons"][0] and "needs a question" in crit["no question"]["reasons"][0]


def test_snapshot_lists_the_template_catalog(conn, monkeypatch):
    fake = use(monkeypatch, Fake([]))
    brain.morning(conn, "demo")
    snap = json.loads(fake.calls[0][1]["user_content"])
    ids = {t["id"] for t in snap["templates"]}
    assert {"decision", "reels.daily"} <= ids
    assert all({"id", "what", "draft_fields", "a_yes_covers"} <= set(t) for t in snap["templates"])


def test_a_season_within_14_days_raises_one_decision_and_not_a_second(conn, monkeypatch):
    from datetime import date, timedelta
    today = date(2026, 12, 1)
    start = today + timedelta(days=10)
    monkeypatch.setattr(db, "utcnow", lambda: datetime(2026, 12, 1, tzinfo=timezone.utc))
    monkeypatch.setattr(config, "apps", lambda: {"demo": {"themes": ["habits"], "lanes": [], "seasons": [
        {"name": "New Year", "start": start.strftime("%m-%d"), "end": "01-15", "note": "reading goals"}]}})
    use(monkeypatch, Fake([]))
    brain.morning(conn, "demo")
    rows = conn.execute("SELECT title, status, theme FROM mission WHERE lane='decision'").fetchall()
    assert len(rows) == 1 and rows[0]["status"] == "waiting" and rows[0]["title"] == "Plan the New Year season"
    brain.morning(conn, "demo")
    assert conn.execute("SELECT COUNT(*) FROM mission WHERE lane='decision'").fetchone()[0] == 1
    assert brain.seasons_near("demo", today)[0]["days_until"] == 10


def test_new_year_wraps_the_year():
    from datetime import date
    assert brain.season_span(date(2026, 12, 1), "12-15", "01-15") == (date(2026, 12, 15), date(2027, 1, 15))
    assert brain.season_span(date(2027, 1, 5), "12-15", "01-15") == (date(2026, 12, 15), date(2027, 1, 15))
    assert brain.season_span(date(2026, 2, 1), "12-15", "01-15")[0] == date(2026, 12, 15)


def test_brief_lists_yesterdays_posts(conn, monkeypatch):
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(db, "utcnow", lambda: now)
    conn.execute("INSERT INTO post(id,app,channel,status,posted_at) VALUES('p1','demo','tiktok','posted',?)", (db.iso(now - timedelta(days=1)),))
    assert "Pull this post" in brain.brief_md(conn, "demo") and "p1" in brain.brief_md(conn, "demo")


def test_draft_is_flat_and_strict():
    with pytest.raises(Exception):
        Draft(template="decision", title="t", why="w", steps=[{"type": "x"}])  # a model cannot smuggle in steps


def idea(title="Post the chapter 3 reel at noon", lane="reels", **kw) -> IdeaOut:
    base = dict(lane=lane, template="t.card", title=title, why="Noon reels hold 31% watch ratio (reels.watch_ratio).", cites=[], theme="", books=[],
                formats=[], channels=[], per_day=0, days=1, page_key="", keywords=[], question="")
    return IdeaOut(**{**base, **kw})


def test_the_planner_is_told_its_free_slots_and_the_ideas_already_stored(conn, monkeypatch):
    missions.propose(conn, app="demo", card=_card("w1", lane="reels"))
    missions.propose(conn, app="demo", card=_card("w2", lane="seo"))
    missions.propose(conn, app="demo", card=_card("w3", lane="seo"))
    missions.create(conn, app="demo", lane="reels", title="Old idea", card={"result": "x", "why": "w", "draft": {}}, status="idea")
    snap = brain.snapshot(conn, "demo")
    assert snap["room"] == {"cards_free_by_lane": {"reels": 1, "youtube": 2, "web": 2, "seo": 0}, "cards_free_any_other_lane": 2, "cards_free_total": 5,
                            "cards_max_new_this_round": 4, "decisions_free": 3,
                            "ideas_free_by_lane": {"reels": 2, "youtube": 3, "web": 3}, "ideas_free_any_other_lane": 3, "ideas_free_total": 19}
    assert snap["ideas_stored"] == ["Old idea"]


def test_ideas_are_stored_without_a_critic_call_and_a_repeat_is_not_stored(conn, monkeypatch):
    missions.create(conn, app="demo", lane="reels", title="Already waiting", card={"result": "x"}, status="waiting")
    missions.create(conn, app="demo", lane="reels", title="Was declined", card={"result": "x"}, status="declined")
    ideas_in = [idea("Fresh one"), idea("fresh ONE!"), idea("Already waiting"), idea("was declined"), idea("Unknown template", template="nope"), idea("Two", lane="youtube")]
    fake = use(monkeypatch, Fake([], ideas=ideas_in))
    out = brain.morning(conn, "demo")
    assert [r["title"] for r in conn.execute("SELECT title FROM mission WHERE status='idea' ORDER BY rowid")] == ["Fresh one", "Two"] and len(out["ideas"]) == 2
    assert [c[0] for c in fake.calls] == ["ceo"]  # no critic call: nothing to score
    again = use(monkeypatch, Fake([], ideas=[idea("Fresh one")]))
    assert brain.morning(conn, "demo")["ideas"] == [] and again.calls[0][0] == "ceo"


def test_ideas_are_capped_three_per_lane_and_twenty_in_all_in_the_planners_order(conn, monkeypatch):
    use(monkeypatch, Fake([], ideas=[idea(f"r{i}") for i in range(5)] + [idea(f"l{i}", lane=f"lane{i % 8}") for i in range(30)]))
    brain.morning(conn, "demo")
    n = conn.execute("SELECT COUNT(*) FROM mission WHERE status='idea'").fetchone()[0]
    per = {r["lane"]: r["n"] for r in conn.execute("SELECT lane, COUNT(*) n FROM mission WHERE status='idea' GROUP BY lane")}
    assert n == 20 and max(per.values()) == 3 and per["reels"] == 3
    assert {r["title"] for r in conn.execute("SELECT title FROM mission WHERE lane='reels' AND status='idea'")} == {"r0", "r1", "r2"}


def test_an_idea_not_promoted_within_a_week_expires_and_is_kept(conn, monkeypatch):
    old = missions.create(conn, app="demo", lane="reels", title="Stale", card={"result": "x", "why": "w", "draft": {}}, status="idea")
    new = missions.create(conn, app="demo", lane="reels", title="Recent", card={"result": "x", "why": "w", "draft": {}}, status="idea")
    conn.execute("UPDATE mission SET created_at=? WHERE id=?", (db.iso(db.utcnow() - timedelta(days=8)), old))
    assert brain.snapshot(conn, "demo")["ideas_stored"] == ["Recent"]  # a stale one is not shown even before the sweep
    use(monkeypatch, Fake([]))
    brain.morning(conn, "demo")
    assert statuses(conn) == {"Stale": "expired", "Recent": "idea"}
    assert conn.execute("SELECT COUNT(*) FROM mission").fetchone()[0] == 2  # never deleted
    stale_again = use(monkeypatch, Fake([], ideas=[idea("Stale")]))
    assert brain.morning(conn, "demo")["ideas"] == [] and stale_again.calls  # a lapsed idea is not made again for 30 days


def stored_idea(conn, **kw) -> str:
    [i] = ideas.store(conn, "demo", [idea(**kw)])
    return i


def test_promote_builds_reviews_and_scores_like_a_draft_and_the_idea_row_becomes_the_card(conn, monkeypatch):
    card("Post the chapter 3 reel at noon")
    mid = stored_idea(conn)
    fake = use(monkeypatch, Fake([], scores=[9]))
    assert brain.promote(conn, "demo", mid) == mid
    row = conn.execute("SELECT status, lane, critic, card FROM mission WHERE id=?", (mid,)).fetchone()
    assert row["status"] == "waiting" and json.loads(row["critic"])["score"] == 9 and json.loads(row["card"])["steps"][0]["type"] == "write"
    assert [c[0] for c in fake.calls] == ["critic"] and conn.execute("SELECT COUNT(*) FROM mission").fetchone()[0] == 1
    assert (mid, "proposed", {"score": 9.0, "asked_by_owner": True}) in OUTCOMES


def test_promote_leaves_the_idea_when_the_lane_or_the_total_is_full_and_says_so(conn, monkeypatch):
    card("Post the chapter 3 reel at noon")
    mid = stored_idea(conn)
    for n in ("x1", "x2"):
        missions.propose(conn, app="demo", card=_card(n, lane="reels"))
    fake = use(monkeypatch, Fake([], scores=[9]))
    with pytest.raises(ValueError, match="stays an idea.*reels lane already has 2"):
        brain.promote(conn, "demo", mid)
    assert statuses(conn)["Post the chapter 3 reel at noon"] == "idea" and fake.calls == []
    conn.execute("UPDATE mission SET status='declined' WHERE title='x1'")
    for i in range(7):
        missions.propose(conn, app="demo", card=_card(f"t{i}", lane=f"t{i}"))
    with pytest.raises(ValueError, match="8 cards are already waiting"):
        brain.promote(conn, "demo", mid)


def test_promote_rejects_by_code_or_critic_and_never_for_a_non_idea(conn, monkeypatch):
    card("Weak one", cites=["m.nope"])
    mid = stored_idea(conn, title="Weak one")
    with pytest.raises(ValueError, match="review turned it down.*unknown metrics"):
        brain.promote(conn, "demo", mid)
    assert statuses(conn)["Weak one"] == "rejected"
    with pytest.raises(ValueError, match="not an open idea"):
        brain.promote(conn, "demo", mid)
    card("Scored low")
    low = stored_idea(conn, title="Scored low")
    use(monkeypatch, Fake([], scores=[5]))
    assert brain.promote(conn, "demo", low) == low  # the owner asked for it: a score under the pass mark does not hold it back
    assert statuses(conn)["Scored low"] == "waiting"
    crit = json.loads(conn.execute("SELECT critic FROM mission WHERE id=?", (low,)).fetchone()[0])
    assert (crit["score"], crit["asked_by_owner"]) == (5, True) and brain.owner_critic(conn, low) == {"score": 5, "pass_mark": 8.0}
    with pytest.raises(KeyError):
        brain.promote(conn, "demo", "m_nope")


# ---- Phase 3: what was said about earlier cards changes the next one (REVIEW R89) --------------------------------------------

def test_the_planner_is_shown_what_was_rejected_and_why_and_the_rules_the_verdicts_made(conn, monkeypatch):
    use(monkeypatch, Fake([card("weak one")], scores=[4]))
    brain.morning(conn, "demo")
    assert statuses(conn) == {"weak one": "rejected"}
    conn.execute("INSERT INTO rule(id,app,n,text,applies_to,check_kind,active,source,created_at,updated_at) VALUES('r1','demo',1,'Hooks beat captions.','planner','lesson',1,'{}','t','t')")
    snap = brain.snapshot(conn, "demo")
    assert snap["rejected_recently"][0]["title"] == "weak one" and snap["rejected_recently"][0]["score"] == 4 and snap["rejected_recently"][0]["reasons"] == ["ok"]
    assert snap["learned_rules"] == ["Hooks beat captions."]


def test_a_rejected_title_does_not_come_back_inside_seven_days_and_costs_no_critic_call(conn, monkeypatch):
    fake = use(monkeypatch, Fake([card("weak one")], scores=[4]))
    brain.morning(conn, "demo")
    again = use(monkeypatch, Fake([card("weak one"), card("fresh")], scores=[9]))
    out = brain.morning(conn, "demo")
    assert [s["title"] for s in out["skipped"]] == ["weak one"] and "rejected in the last 7 days" in out["skipped"][0]["reason"]
    assert [c["result"] for c in json.loads(again.calls[1][1]["user_content"])["cards"]] == ["fresh"]
    assert conn.execute("SELECT title, COUNT(*) FROM mission WHERE status='rejected' AND created_at>date('now','-7 day') GROUP BY title HAVING COUNT(*)>1").fetchall() == []
    old = db.iso(db.utcnow() - timedelta(days=8))
    conn.execute("UPDATE mission SET created_at=? WHERE title='weak one'", (old,))
    assert missions.recent_rejection(conn, "demo", "weak one") is None  # after a week it may be tried again
    assert len(fake.calls) == 2


def test_propose_will_not_store_the_same_rejected_title_twice(conn):
    a = missions.propose(conn, app="demo", card=_card("same"), critic={"by": "code", "reasons": ["x"]}, status="rejected")
    b = missions.propose(conn, app="demo", card=_card("same"), critic={"by": "code", "reasons": ["x"]}, status="rejected")
    assert a == b and conn.execute("SELECT COUNT(*) FROM mission").fetchone()[0] == 1


def test_a_verdicts_lesson_and_an_owner_decline_become_rules(conn, monkeypatch):
    from cc import growth
    due = running(conn, lane="ads", decide_on="2000-01-01")
    use(monkeypatch, Fake([]))
    brain.judge_due(conn, "demo")
    no = missions.propose(conn, app="demo", card=_card("declined one"))
    conn.execute("UPDATE mission SET status='declined', decline_reason='too many words' WHERE id=?", (no,))
    assert growth.lessons_to_rules(conn, "demo") == 1  # the verdict's rule was made by judge_due; the decline's now
    texts = [r["text"] for r in conn.execute("SELECT text FROM rule WHERE applies_to='planner' ORDER BY n")]
    assert len(texts) == 2 and "Hooks beat captions." in texts[0] and "too many words" in texts[1]
    assert growth.lessons_to_rules(conn, "demo") == 0  # once each
    assert conn.execute("SELECT COUNT(*) FROM rule").fetchone()[0] == 2 and due


def test_a_proposal_that_repeats_an_open_card_is_not_stored_or_scored(conn, monkeypatch):
    """Findings 1: web.sitemap had no open-card check, so the brain proposed the same work again beside a card that was already open."""
    twin = dict(template="t.card", intake={"request": "Add the watch pages to the sitemap"}, steps=[Step(type="web.handoff", input={"task": "sitemap"})], publishes=[])
    open_one = missions.propose(conn, app="demo", card=_card("Add the watch pages to the sitemap", **twin))
    fake = use(monkeypatch, Fake([card("Add the watch pages to the sitemap", **twin), card("fresh")]))
    out = brain.morning(conn, "demo")
    assert len(out["proposed"]) == 1 and conn.execute("SELECT status FROM mission WHERE id=?", (out["proposed"][0],)).fetchone()[0] == "waiting"
    assert [s["reason"] for s in out["skipped"]] == [f"the same work is already open on {open_one}"]
    critic = [c for c in fake.calls if c[0] == "critic"]
    assert len(json.loads(critic[0][1]["user_content"])["cards"]) == 1  # no model money for the twin


def test_critic_review_counts_original_order_and_threshold_without_extra_run(conn, monkeypatch):
    from cc import ai_usage
    fake = Fake([card("weak"), card("good")], scores=[5, 9])

    def tracked(role, **kw):
        r = fake(role, **kw)
        if role == "critic":
            db.add_spend(conn, "anthropic", .01, app="demo", label=brain.CRITIC,
                         detail={"model": "claude-a", "role": role, "run": {"kind": "call", "outcome": "completed", "effort": "high", "steps": 1}})
            r.receipt_id = conn.execute("SELECT max(id) FROM spend").fetchone()[0]
        return r

    use(monkeypatch, tracked)
    brain.morning(conn, "demo")
    assert ai_usage.view(conn, "demo")["reliability"]["review"] == {"batches": 1, "reordered": 1, "cards": 2, "held": 1}
    assert [c[0] for c in fake.calls] == ["ceo", "critic"] and statuses(conn) == {"weak": "rejected", "good": "waiting"}


def test_investigation_limit_is_a_soft_stop(conn, monkeypatch):
    monkeypatch.setattr(llm, "ask", lambda *a, **kw: SimpleNamespace(parsed=None, usage={"stopped": "max_steps"}))
    with pytest.raises(llm.Truncated, match="max_steps"):
        brain.morning(conn, "demo", investigate=True)
