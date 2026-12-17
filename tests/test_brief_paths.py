"""Handoff, brief and worktree paths in the deployed layout: `<release>/data` is a link to the shared data folder (it was always False for
`agent._brief_path` there, so every agent run failed with "the brief is not written yet")."""
import json

import pytest

from cc import agent, coding_findings, config, jobs, missions, product, tplset


@pytest.fixture
def deployed(conn, tmp_path, monkeypatch):
    """A release folder whose `data` is a link to the shared data folder, as ops/deploy.sh leaves it."""
    shared, release = tmp_path / "shared", tmp_path / "cc-releases" / "rel-new"
    shared.mkdir()
    release.mkdir(parents=True)
    (release / "data").symlink_to(shared)
    monkeypatch.setattr(config, "ROOT", release)
    monkeypatch.setitem(config.cfg(), "db_path", str(release / "data" / "cc.sqlite"))
    return shared.resolve()


def agent_card(conn, monkeypatch):
    monkeypatch.setattr(config, "apps", lambda: {"demo": {}})
    monkeypatch.setattr(tplset, "has_live_run", lambda conn, t: True)
    monkeypatch.setattr(missions, "_needs_preview", lambda conn, card, *args: False)
    monkeypatch.setattr(product, "repos_for", lambda app: [{"id": "app", "label": "A", "path": "/nowhere", "test_cmd": "true", "default_branch": "main", "exists": True}])
    jobs._HANDLERS["agent.code"] = (lambda ctx: {"summary": "stub"}, True)
    steps = tplset.with_agent_steps([{"type": "product.handoff", "input": {"repo": "app"}}], True)
    card = {"result": "r", "lane": "product", "why": "w", "steps": steps, "template": "product.fix", "lock_keys": ["k"]}
    mid = missions.create(conn, app="demo", lane="product", title="Fix", card=card)
    missions.decide(conn, mid, "yes", missions.card_sig(json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])))
    missions.start(conn, mid)
    return mid


def test_the_brief_is_found_when_data_is_a_link(conn, deployed, monkeypatch):
    mid = agent_card(conn, monkeypatch)
    jobs.run_due(conn)
    stored = json.loads(conn.execute("SELECT output FROM job WHERE mission_id=? AND type='product.handoff'", (mid,)).fetchone()["output"])
    assert stored["handoff_path"] == str(deployed / "handoffs" / f"{mid}.md")  # resolved: never inside the release folder
    seq = conn.execute("SELECT seq FROM job WHERE mission_id=? AND type='agent.code'", (mid,)).fetchone()["seq"]
    assert agent._brief_path(conn, mid, "demo", seq) == deployed / "handoffs" / f"{mid}.md"


def test_a_path_stored_inside_an_old_release_names_the_same_file_here(conn, deployed, monkeypatch):
    mid = agent_card(conn, monkeypatch)
    jobs.run_due(conn)
    old = f"/Users/x/cc-releases/rel-old/data/handoffs/{mid}.md"
    conn.execute("UPDATE job SET output=? WHERE mission_id=? AND type='product.handoff'", (json.dumps({"handoff_path": old}), mid))
    seq = conn.execute("SELECT seq FROM job WHERE mission_id=? AND type='agent.code'", (mid,)).fetchone()["seq"]
    assert agent._brief_path(conn, mid, "demo", seq) == deployed / "handoffs" / f"{mid}.md"
    assert coding_findings.handoff_file(old) == deployed / "handoffs" / f"{mid}.md"
    assert coding_findings.handoff_file("/elsewhere/notes.md").as_posix() == "/elsewhere/notes.md"  # only a handoffs folder is mapped


def test_a_brief_that_is_a_link_elsewhere_is_refused(conn, deployed, monkeypatch, tmp_path):
    mid = agent_card(conn, monkeypatch)
    jobs.run_due(conn)
    brief = deployed / "handoffs" / f"{mid}.md"
    other = tmp_path / "other.md"
    other.write_text("not the brief")
    brief.unlink()
    brief.symlink_to(other)
    seq = conn.execute("SELECT seq FROM job WHERE mission_id=? AND type='agent.code'", (mid,)).fetchone()["seq"]
    assert agent._brief_path(conn, mid, "demo", seq) is None


def test_worktrees_and_web_briefs_are_under_the_resolved_data_folder(conn, deployed):
    assert agent.worktree_path("m_abc") == deployed / "worktrees" / "m_abc"
    assert config.handoffs_dir() == deployed / "handoffs"
