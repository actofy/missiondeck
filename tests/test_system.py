import json
import sys
from types import SimpleNamespace

import pytest

import cc
from cc import config, constitution, db, jobs, learn, llm, missions, sources, system, templates
from cc.missions import Card
from cc.system import Proposal, Retro, Scout, Suggestion
from cc.templates import Draft

BOARD = {"binding": {"key": "m.installs", "why": "top of funnel"}, "gates": [], "health": [], "numbers": []}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    st = SimpleNamespace(scoreboard=lambda conn, app: BOARD, metric_ids=lambda conn, app: {"m.installs", "m.views"})
    monkeypatch.setitem(sys.modules, "cc.state", st)
    monkeypatch.setattr(cc, "state", st, raising=False)
    monkeypatch.setattr(learn, "log_outcome", lambda *a, **k: True)


class Fake:
    def __init__(self, parsed):
        self.parsed, self.calls = parsed, []

    def __call__(self, role, **kw):
        self.calls.append((role, kw))
        return SimpleNamespace(parsed=self.parsed, cost_usd=0.02)


def run(conn, template: str, **draft) -> tuple[str, dict]:
    """Build the card from a draft, approve it and run its one job."""
    card = templates.build_card(conn, "demo", Draft(template=template, title=f"{template} run", why=draft.pop("why", "w"), **draft))
    mid = missions.propose(conn, app="demo", card=card)
    missions.decide(conn, mid, "yes", missions.card_sig(card.model_dump()))
    missions.start(conn, mid)
    jobs.run_due(conn)
    job = conn.execute("SELECT status, output, error FROM job WHERE mission_id=?", (mid,)).fetchone()
    assert job["status"] == "done", job["error"]
    return mid, json.loads(job["output"])


def decisions(conn, theme=None):
    sql = "SELECT * FROM mission WHERE lane='decision'" + (" AND theme=?" if theme else "")
    return [{**dict(r), "card": json.loads(r["card"])} for r in conn.execute(sql, (theme,) if theme else ())]


def rejected(conn):
    return [json.loads(r["critic"])["reasons"] for r in conn.execute("SELECT critic FROM mission WHERE status='rejected'")]


def judged(conn, title, verdict, success_at, value, sample):
    card = Card(result=title, lane="reels", why="w", steps=[{"type": "x"}], success_at=success_at, baseline=0.3)
    mid = missions.propose(conn, app="demo", card=card)
    conn.execute("UPDATE mission SET status='done', verdict=?, result=?, updated_at=? WHERE id=?", (verdict, json.dumps({"value": value, "sample": sample, "lift": 1.2}), db.iso(), mid))
    return mid


# ---- the catalog and the weekly templates --------------------------------------------------------------------------

def test_the_three_templates_are_in_the_catalog_and_their_cards_pass_review(conn):
    by_id = {t["id"]: t for t in templates.catalog()}
    assert {"retro.weekly", "scout.weekly", "models.trial"} <= set(by_id) and all(by_id[i]["a_yes_covers"] for i in ("retro.weekly", "scout.weekly", "models.trial"))
    for tid, step in (("retro.weekly", "retro.run"), ("scout.weekly", "scout.run")):
        c = templates.build_card(conn, "demo", Draft(template=tid, title="Weekly", why="w"))
        assert [s.type for s in c.steps] == [step] and not c.buys and not c.publishes and c.lane == "system"
        assert constitution.review(conn, "demo", c, BOARD, {"m.installs"}) == []


def test_retro_gathers_in_code_and_turns_proposals_into_at_most_three_decision_cards(conn, monkeypatch):
    good = judged(conn, "Hooks test", "kill", 0.5, 0.2, 400)
    conn.execute("INSERT INTO mission(id,app,lane,title,status,card,decline_reason,updated_at) VALUES('m_dec','demo','reels','Too many reels','declined','{}','too spammy',?)", (db.iso(),))
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status,created_at) VALUES('a1','demo','reel','m_x',?,'held',?)", (json.dumps({"reasons": ["claim not in facts"]}), db.iso()))
    db.set_fact(conn, "demo", "tag:hook_type", "score", {"question": {"lift": 1.4}}, db.iso(), "reels")
    fake = Fake(Retro(proposals=[
        Proposal(target="reel-batch.md", change="Open on the cost.", because=f"{good} killed at 0.2 vs 0.5", test="watch ratio over 300 views"),
        Proposal(target="critic.md", change="Weigh sample more.", because="m.installs flat", test="calibration up"),
        Proposal(target="ceo.md", change="Be nicer.", because="a hunch", test="vibes"),  # cites nothing: dropped
        Proposal(target="a", change="x", because="m.views and m.installs", test="t"),
        Proposal(target="b", change="x", because="m.views again", test="t")]))
    monkeypatch.setattr(llm, "call", fake)
    mid, out = run(conn, "retro.weekly")
    role, kw = fake.calls[0]
    sent = json.loads(kw["user_content"])
    assert role == "ceo" and kw["prompt_name"] == system.RETRO and kw["schema"] is Retro and "Weekly retro" in kw["prompt_text"] and "web_search" not in kw
    assert sent["calibration"]["n"] == 1 and sent["judged_missions"] == [{"id": good, "lane": "reels", "title": "Hooks test", "verdict": "kill", "predicted": 0.5,
                                                                          "baseline": 0.3, "actual": 0.2, "sample": 400, "lift": 1.2}]
    assert sent["declined"] == [{"id": "m_dec", "title": "Too many reels", "lane": "reels", "reason": "too spammy"}]
    assert sent["held_reels"] == [{"asset": "a1", "mission": "m_x", "reasons": ["claim not in facts"]}] and sent["tag_scores"] == {"hook_type": {"question": {"lift": 1.4}}}
    cards = decisions(conn, "retro")
    assert len(cards) == 3 and len(out["proposed"]) == 3 and {c["status"] for c in cards} == {"waiting"}
    assert all(c["card"]["cites"] and c["card"]["steps"] == [] and "Open on the cost." in cards[0]["card"]["question"] for c in cards)
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "done"


def test_a_retro_proposal_is_not_raised_twice_in_a_month(conn, monkeypatch):
    p = Proposal(target="critic.md", change="Weigh sample more.", because="m.installs flat", test="calibration up")
    monkeypatch.setattr(llm, "call", Fake(Retro(proposals=[p])))
    run(conn, "retro.weekly")
    conn.execute("UPDATE mission_lock SET until=?", (db.iso(),))
    conn.execute("UPDATE mission SET status='done' WHERE lane='system'")
    _, out = run(conn, "retro.weekly")
    assert out["repeats"] == 1 and len(decisions(conn, "retro")) == 1


def test_scout_drops_suggestions_that_improve_nothing_we_measure_and_keeps_three(conn, monkeypatch, tmp_path):
    watched = tmp_path / "github-sources.md"
    watched.write_text("- some/repo\n" * 1000)
    monkeypatch.setattr(sources, "watch", lambda: [{"name": "Langfuse", "url": "https://langfuse.com/changelog"}, {"name": "repos", "file": str(watched)}])
    mk = lambda what, improves, url="https://example.com/x": Suggestion(what=what, source_url=url, improves=improves, effort="1 day", cost="$0", risk="low", test="a week")
    fake = Fake(Scout(suggestions=[mk("cache prompts", "m.views"), mk("bigger model", "vibes"), mk("faster checks", "retro.run"), mk("no link", "m.installs", "ftp://x"),
                                   mk("batch calls", "reels.daily"), mk("extra", "m.installs")]))
    monkeypatch.setattr(llm, "call", fake)
    mid, out = run(conn, "scout.weekly")
    role, kw = fake.calls[0]
    sent = json.loads(kw["user_content"])
    assert role == "ceo" and kw["web_search"] == {"max_uses": 12} and kw["prompt_name"] == system.SCOUT
    assert sent["watch_list"] == [{"name": "Langfuse", "url": "https://langfuse.com/changelog"}] and len(sent["watched_repos_file"]) == system.GITHUB_CHARS
    assert {"binding_number", "lowest_calibration_lane", "most_frequent_pause_reasons", "cost_per_mission_usd"} <= set(sent["weak_points"])
    assert {"m.installs", "retro.run", "reels.daily"} <= set(sent["known_metric_ids_and_steps"])
    titles = [c["title"] for c in decisions(conn, "scout")]
    assert titles == ["Scout: cache prompts", "Scout: faster checks", "Scout: batch calls"] and out["dropped"] == 2
    by_title = {c["title"]: c["card"]["cites"] for c in decisions(conn, "scout")}
    assert by_title["Scout: cache prompts"] == ["m.views"] and by_title["Scout: faster checks"] == ["m.installs"]  # a step name cites the binding number
    first = decisions(conn, "scout")[0]["card"]
    assert first["template"] == "decision" and first["intake"]["request"] == "cache prompts"
    assert first["intake"]["reference"] == mid and first["intake"]["area"] == "Weekly scout"
    assert first["intake"]["facts"] == {"source_url":"https://example.com/x","metric":"m.views","effort":"1 day",
                                       "estimated_cost":"$0","risk":"low","proposed_test":"a week"}


def test_scout_works_without_the_watched_file(conn, monkeypatch):
    monkeypatch.setattr(sources, "watch", lambda: [{"name": "repos", "file": "/nonexistent/github-sources.md"}])
    fake = Fake(Scout(suggestions=[]))
    monkeypatch.setattr(llm, "call", fake)
    run(conn, "scout.weekly")
    assert json.loads(fake.calls[0][1]["user_content"])["watched_repos_file"] is None


def test_the_weekly_handlers_do_nothing_in_a_dry_run(conn):
    for tid, theme in (("retro.weekly", "retro"), ("scout.weekly", "scout")):
        card = templates.build_card(conn, "demo", Draft(template=tid, title=tid, why="w"))
        mid = missions.propose(conn, app="demo", card=card)
        missions.decide(conn, mid, "yes", missions.card_sig(card.model_dump()))
        missions.start(conn, mid)
    conn.execute("UPDATE job SET dry_run=1")
    jobs.run_due(conn)  # the real llm.call, in its dry-run mode, which prices the call and makes none
    outs = [json.loads(r["output"]) for r in conn.execute("SELECT output FROM job")]
    assert len(outs) == 2 and all(o["dry_run"] and o["worst_case_usd"] > 0 for o in outs)
    assert conn.execute("SELECT COUNT(*) FROM mission WHERE lane='decision'").fetchone()[0] == 0 and conn.execute("SELECT COUNT(*) FROM spend").fetchone()[0] == 0


# ---- models.trial ---------------------------------------------------------------------------------------------------

def stored_call(role="worker", cost=0.004):
    folder = config.examples_dir() / role
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "one.json").write_text(json.dumps({"prompt_name": "p.md", "system_chars": 400, "user_content": "{}", "parsed": {"verdict": "scale"}, "cost_usd": cost}))


@pytest.mark.parametrize("why,reason", [
    ("just try haiku", "needs 'role=<role> model=<model>'"),
    ("role=intern model=claude-haiku-5-5", "unknown role 'intern'"),
    ("role=worker model=gpt-9", "unknown model 'gpt-9'"),
    ("role=worker model=claude-sonnet-5-5", "already uses"),
    ("role=worker model=claude-haiku-5-5", "no stored calls for worker"),
])
def test_a_trial_draft_is_validated(conn, why, reason):
    with pytest.raises(ValueError, match=reason):
        templates.build_card(conn, "demo", Draft(template="models.trial", title="Try haiku for worker", why=why))


def test_trial_runs_the_replay_and_raises_a_decision_card_with_side_by_side_facts(conn, monkeypatch):
    stored_call()
    seen = []
    report = {"current_model": "claude-sonnet-5-5", "candidate_model": "claude-haiku-5-5", "n": 1, "replayed": 1, "errors": 0, "skipped_no_prompt": 0,
              "schema_valid": 1.0, "same_decision": 0.8, "median_seconds": 2.5, "total_cost_usd": 0.001}
    monkeypatch.setattr(learn, "trial", lambda role, model, **kw: seen.append((role, model, kw)) or ({"n": 1, "worst_case_usd": 0.05, "dry_run": True} if kw.get("dry_run") else report))
    mid, out = run(conn, "models.trial", why="role=worker model=claude-haiku-5-5")
    assert seen[0][2] == {"dry_run": True} and seen[1][:2] == ("worker", "claude-haiku-5-5")
    [card] = decisions(conn, "model_choice:worker")
    q = card["card"]["question"]
    assert card["title"] == "Move worker to claude-haiku-5-5?" and "80% same decision" in q and "$0.0010" in q and "$0.0040" in q and "2.5s" in q
    assert f"line {out['config_line']} of config.yaml" in q and "models:" in (config.ROOT / "config.yaml").read_text().splitlines()[out["config_line"] - 1]
    assert config.cfg()["models"]["worker"] == "claude-sonnet-5-5"  # code changed no config
    missions.decide(conn, card["id"], "yes", missions.card_sig(card["card"]))
    assert db.fact_at(conn, "demo", "model_choice:worker", "model") == "claude-haiku-5-5"
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "done"


def test_trial_with_no_successful_replay_raises_no_card(conn, monkeypatch):
    stored_call()
    monkeypatch.setattr(learn, "trial", lambda role, model, **kw: {"n": 1, "worst_case_usd": 0.05} if kw.get("dry_run") else {"current_model": "claude-sonnet-5-5", "n": 1, "replayed": 0})
    _, out = run(conn, "models.trial", why="role=worker model=claude-haiku-5-5")
    assert decisions(conn) == [] and "no card" in out["note"]


def test_retro_and_scout_decisions_use_the_three_decision_slots_and_no_more(conn):
    for i in range(2):
        missions.propose(conn, app="demo", card=missions.Card(result=f"older {i}", lane="decision", why="w", steps=[], question="q"))
    cards = [system._decision(f"Retro: {n}", "retro", "w", "q?", ["m.installs"]) for n in ("a", "b")]
    out = system._raise(conn, "demo", cards)
    assert len(out["proposed"]) == 1 and out["skipped"] == [{"title": "Retro: b", "reason": "3 decision cards are already waiting"}]
    assert missions.Room(conn, "demo").total_free() == 8  # decisions took no lane slot
