import json

import pytest

from cc import ai_usage, config, db, pricing


def mission(conn, mid, title, *, app="demo", template="billing.reconcile", steps=(), models=None):
    card = {"template": template, "steps": list(steps), "run": {"models": models or {}}}
    conn.execute("INSERT INTO mission(id,app,title,card,status,card_sig) VALUES(?,?,?,?,?,?)",
                 (mid, app, title, json.dumps(card), "paused", "v1"))


def test_monthly_task_costs_reconcile_and_keep_workspace_details_private(conn):
    mission(conn, "ours", "Original title")
    mission(conn, "private-id", "Private second workspace", app="outreach")
    conn.execute("INSERT INTO mission_display VALUES ('ours','demo','v1',?)", (json.dumps({"title": "Reviewed title"}),))
    conn.execute("INSERT INTO job(id,mission_id,app,type,status) VALUES ('j','ours','demo','billing.assess','done')")
    for mid, jid, model, cost in [("ours", "j", "claude-a", 1), (None, "j", "claude-b", .12)]:
        db.add_spend(conn, "anthropic", cost, mission_id=mid, job_id=jid, detail={"model": model})
    db.add_spend(conn, "openai", .00002, mission_id="ours", detail={"model": "gpt-x"})
    db.add_spend(conn, "openai", 0, app="demo", label="search panel")
    db.add_spend(conn, "openai", .4, mission_id="private-id", label="Private operation", detail={"model":"Private model"})
    db.add_spend(conn, "anthropic", .05, label="judge pair")
    db.add_spend(conn, "anthropic", .09, app="demo", mission_id="missing", label="rehearsal: old run")
    db.add_spend(conn, "anthropic", .11, app="demo", mission_id="private-id", label="legacy label")
    db.add_spend(conn, "anthropic", .01, app="demo", label="legacy agent")
    conn.execute("UPDATE spend SET detail='truncated json' WHERE label='legacy agent'")
    db.add_spend(conn, "anthropic", .1, app="demo", label="agent", detail={"models":["claude-a","claude-b"]})
    db.add_spend(conn, "other", 85, app="demo")
    conn.execute("INSERT INTO spend(at,provider,usd,app) VALUES ('2000-02-03','openai',850,'demo')")
    r = ai_usage.view(conn, "demo")
    assert "private-id" not in json.dumps(r) and "Private" not in json.dumps(r)
    for p in pricing.RATES:
        assert r["totals"][p]["usd"] == pytest.approx(db.month_spend(conn, p))
        assert r["totals"][p]["receipts"] == sum(x["receipts"] for x in r["tasks"] if x["provider"] == p)
    linked = [x for x in r["tasks"] if x["mission_id"] == "ours"]
    assert len(linked) == 2 and all(x["title"] == "Reviewed title" for x in linked)
    assert linked[0]["usd"] == pytest.approx(1.12) and len(linked[0]["models"]) == 2
    assert r["totals"]["openai"]["receipts"] == 3
    by_title = {x["title"]: x for x in r["tasks"]}
    assert by_title["Other workspaces"]["usd"] == .4 and by_title["Judge comparison"]["scope"] == "unassigned"
    assert by_title["Legacy agent"]["models"][0]["model"] is None
    assert by_title["Coding agent"]["models"][0]["model"] == "claude-a + claude-b"
    assert by_title["Rehearsal · Old run"]["mission_id"] is None and by_title["Legacy label"]["mission_id"] is None


def test_assignments_show_saved_models_before_any_charge(conn):
    mission(conn, "billing", "Review billing", steps=[{"type":"billing.assess","input":{"model":"openai:gpt-x"}}],
            models={"worker":"local:ignored"})
    mission(conn, "agent", "Repair", template="pipeline.fix", steps=[{"type":"product.handoff"},{"type":"agent.code"}])
    mission(conn, "handoff", "Manual", template="product.fix", steps=[{"type":"product.handoff"}])
    mission(conn, "search", "App visibility", template="ai.app_visibility", steps=[{"type":"aso.ask"},{"type":"aso.write"}])
    mission(conn, "trial", "Try candidate", template="models.trial", steps=[{"type":"trial.run","input":{"model":"local:trial"}}])
    r = ai_usage.view(conn,"demo")
    assert r["totals"]["openai"] == {"receipts":0,"usd":0} and r["chatgpt_search"] is False
    by_id = {q["mission_id"]: q["calls"] for q in r["queue"]}
    assert by_id["billing"][0]["model"] == "openai:gpt-x" and by_id["agent"][0]["model"] == config.cfg()["models"]["worker"]
    assert "handoff" not in by_id and by_id["trial"][0]["model"] == "local:trial"
    assert "openai:auto" not in [c["model"] for c in by_id["search"]]
    db.set_setting(conn, "search.engine.chatgpt", "on")
    assert ai_usage.view(conn,"demo")["chatgpt_search"] is True
    assert any(q["mission_id"]=="search" and any(c["model"]=="openai:auto" for c in q["calls"]) for q in ai_usage.view(conn,"demo")["queue"])
    assert ai_usage.view(conn,"outreach")["chatgpt_search"] is None


def test_reliability_excludes_other_workspaces_unsettled_and_legacy_receipts(conn):
    detail = {"model": "claude-a", "role": "worker", "run": {"kind": "cli", "effort": "medium", "outcome": "time", "turns": None}}
    db.add_spend(conn, "anthropic", .50, app="demo", label="agent", detail=detail)
    db.add_spend(conn, "anthropic", .50, app="demo", label="agent", detail={**detail, "provisional": True})
    db.add_spend(conn, "anthropic", .50, app="outreach", label="Private label", detail=detail)
    db.add_spend(conn, "anthropic", .50, app="demo", label="agent", detail={"model":"legacy"})
    db.add_spend(conn, "anthropic", .50, app="demo", label="agent", detail=detail)
    conn.execute("UPDATE spend SET at='2000-01-01' WHERE id=5")
    db.add_spend(conn, "anthropic", .25, app="demo", label="agent",
                 detail={**detail, "run": {**detail["run"], "turns": 7, "outcome": "completed", "effort": "high"}})
    r = ai_usage.view(conn, "demo")
    low, high = r["reliability"]["groups"]
    assert low["runs"] == 1 and low["percentiles"] is None and low["cost_per_completion"] is None
    assert high["effort"] == "high" and high["percentiles"] == [7, 7, 7] and high["cost_per_completion"] == .25
    assert "Private" not in json.dumps(r)
