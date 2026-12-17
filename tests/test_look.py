"""The owner's look (REVIEW R17, R44): a Go releases one stretch, never every hold; store text is always shown first; a Resume never refills a card's Claude money.
These are the reviewers' rehearsals (r12_askpreview, r13_replies, rehearse_resume) run on a fresh test database, with the safe outcome pinned."""
import json

import pytest
from fastapi.testclient import TestClient

from cc import config, db, jobs, ledger, missions, tplset
from cc.web import create_app


def card(steps, **kw) -> dict:
    return missions.Card.model_validate({"result": "rehearsal", "lane": "rehearse", "why": "test", "steps": steps, **kw}).model_dump()


def approved(conn, c) -> str:
    mid = missions.create(conn, app="demo", lane=c["lane"], title="rehearsal", card=c, status="waiting")
    conn.execute("UPDATE mission SET status='approved', approved_sig=?, approved_at=? WHERE id=?", (missions.card_sig(c), db.iso(), mid))
    return mid


def show(conn, mid):
    return [(r["type"], r["status"], r["error"]) for r in conn.execute("SELECT type,status,error FROM job WHERE mission_id=? ORDER BY seq", (mid,))]


def mission(conn, mid):
    return tuple(conn.execute("SELECT status, pause_reason FROM mission WHERE id=?", (mid,)).fetchone())


def test_ask_before_never_removes_the_first_run_preview_and_two_go_presses_are_needed(conn):
    """r12: 'Ask before reels.render' plus 'Show me first'. One Go used to release render, check AND the booking, unseen."""
    run = {**tplset.defaults("reels.daily", conn), "ask_before": ["reels.render"], "show_me_first": True}
    steps = [{"type": "reels.write", "input": {"books": ["x"]}}, {"type": "reels.render", "input": {}}, {"type": "reels.check", "input": {}},
             {"type": "reels.book", "input": {"channels": ["instagram"], "count": 1}, "publishes": True},
             {"type": "reels.measure", "input": {"when": "end", "after_hours": 24, "stage": 0}}, {"type": "reels.result", "input": {"when": "end", "after_hours": 169}}]
    mid = approved(conn, card(steps, lane="reels", template="reels.daily", run=run, show_me_first=True, publishes=[{"channel": "instagram", "count": 1}]))
    missions.start(conn, mid)
    assert mission(conn, mid) == ("paused", "ask: reels.render")
    assert [(t, s) for t, s, _ in show(conn, mid)] == [("reels.write", "queued"), ("reels.render", "paused"), ("reels.check", "paused"), ("reels.book", "paused"), ]
    with pytest.raises(ValueError, match="still going"):
        missions.resume(conn, mid)  # the write has not finished: nothing to look at yet
    conn.execute("UPDATE job SET status='done' WHERE mission_id=? AND type='reels.write'", (mid,))
    missions.resume(conn, mid)  # Go number one: the render and the check, not the booking
    assert [(t, s) for t, s, _ in show(conn, mid)] == [("reels.write", "done"), ("reels.render", "queued"), ("reels.check", "queued"), ("reels.book", "paused")]
    assert mission(conn, mid) == ("paused", "preview")
    book = conn.execute("SELECT * FROM job WHERE mission_id=? AND type='reels.book'", (mid,)).fetchone()
    assert book["error"] == "waiting for preview"
    assert missions.authorize(conn, book)[0] is False  # the booking cannot run before the second Go
    conn.execute("UPDATE job SET status='done' WHERE mission_id=? AND type IN ('reels.render','reels.check')", (mid,))
    missions.resume(conn, mid)  # Go number two
    assert conn.execute("SELECT status FROM job WHERE mission_id=? AND type='reels.book'", (mid,)).fetchone()[0] == "queued"
    assert mission(conn, mid) == ("running", None)


def test_store_text_stops_for_the_owners_look_before_the_push_whatever_the_settings_say(conn):
    """r13: 'Ask before aso.write' on a reply card released the push (and its text) with a single Go, before any text was written."""
    for template in tplset.ALWAYS_PREVIEW:
        assert tplset.defaults(template, conn)["show_me_first"] is True
        with pytest.raises(ValueError, match="always shown to you first"):
            tplset.validate(template, {"show_me_first": False}, tplset.defaults(template, conn), conn)
    run = tplset.validate("reviews.reply", {"ask_before": ["aso.write"]}, tplset.defaults("reviews.reply", conn), conn)
    P = {"kind": "reviews.reply", "store": "ios", "review_ids": ["r1"]}
    steps = [{"type": "aso.write", "input": P}, {"type": "aso.check", "input": P}, {"type": "store.push", "input": {**P, "channels": ["app_store"], "count": 1}, "publishes": True}]
    mid = approved(conn, card(steps, lane="store", template="reviews.reply", run=run, show_me_first=True, publishes=[{"channel": "app_store", "count": 1}]))
    missions.start(conn, mid)
    missions.resume(conn, mid)  # one Go, before any text is written
    assert [(t, s) for t, s, _ in show(conn, mid)] == [("aso.write", "queued"), ("aso.check", "queued"), ("store.push", "paused")]
    assert mission(conn, mid) == ("paused", "preview")


@pytest.mark.parametrize("template,kind,last", [("ios.metadata", "ios.metadata", "store.push"), ("play.listing", "play.listing", "store.push"),
                                                ("ios.cpp_keywords", "ios.cpp_keywords", "store.handoff"), ("reviews.reply", "reviews.reply", "store.push")])
def test_every_store_text_template_holds_before_its_push_even_with_no_ask_and_after_a_live_run(conn, monkeypatch, template, kind, last):
    steps = [{"type": "aso.write", "input": {"kind": kind}}, {"type": "aso.check", "input": {"kind": kind}},
             {"type": last, "input": {"kind": kind, "channels": ["app_store"], "count": 1}, "publishes": last == "store.push"}]
    pub = [{"channel": "app_store", "count": 1}] if last == "store.push" else []
    mid = approved(conn, card(steps, lane="store", template=template, run=tplset.defaults(template, conn), publishes=pub))
    monkeypatch.setattr(tplset, "has_live_run", lambda c, t: True)  # a first live run is long done: the look is still due
    missions.start(conn, mid)
    assert mission(conn, mid) == ("paused", "preview")
    assert [(t, s) for t, s, _ in show(conn, mid)][-1] == (last, "paused")


def test_no_exemption_skips_the_first_run_look_of_the_agent(conn):
    """pipeline.fix m_e0bf7cea4d skipped its first-run look through the decision-route exemption."""
    steps = [{"type": "product.handoff", "input": {"repo": "app"}}, {"type": "agent.code", "input": {"repo": "app"}}]
    c = card(steps, template="pipeline.fix", run={**tplset.defaults("pipeline.fix", conn), "agent": True})
    mid = approved(conn, c)
    assert missions._needs_preview(conn, missions._card(conn, mid), mid) is True
    missions.start(conn, mid)
    assert mission(conn, mid) == ("paused", "preview")


def test_resume_after_a_claude_limit_gives_no_new_allowance_and_the_maximum_does_not_creep(conn):
    """rehearse_resume: a $5 card spent $20 across four Resumes."""
    c = card([{"type": "product.handoff", "input": {"repo": "app"}}, {"type": "agent.code", "input": {"repo": "app"}}], template="product.fix",
             run={**tplset.defaults("product.fix", conn), "agent": True})
    mid = missions.create(conn, app="demo", lane="product", title="rehearsal", card=c, status="running")
    conn.execute("UPDATE mission SET approved_sig=card_sig WHERE id=?", (mid,))
    job = {"mission_id": mid, "app": "demo", "type": "agent.code", "input": json.dumps({"repo": "app"}), "idem_key": None, "seq": 1}
    cap = tplset.run_of(conn, c)["claude_max_usd"]
    assert cap == tplset.AGENT_FLOOR == 5.0
    spent = 0.0
    for _ in range(4):  # the reviewers' four Resumes
        db.add_spend(conn, "anthropic", cap, app="demo", mission_id=mid, label="agent")
        spent += cap
        ok, why = missions.limits_ok(conn, missions._get(conn, mid), job)
        assert not ok and why == f"Claude limit: this card has spent ${spent:.2f} of its $5.00 maximum"  # lifetime spend is shown
        missions.pause(conn, mid, why)
        with pytest.raises(ValueError, match="Resume does not refill"):
            missions.resume(conn, mid)
        assert missions.limits_ok(conn, missions._get(conn, mid), job)[0] is False  # nothing was handed back
        assert db.get_setting(conn, f"claude.from.{mid}") is None
    # a finished card of the kind no longer lifts the next card's default ($5 -> $9.60 -> $19)
    done = missions.create(conn, app="demo", lane="product", title="done", card=c, status="done")
    db.add_spend(conn, "anthropic", 4.8, app="demo", mission_id=done, label="agent")
    assert tplset.defaults("product.fix", conn)["claude_max_usd"] == 5.0


def test_raise_limit_is_the_owners_deliberate_way_on_and_leaves_a_ledger_line_and_a_decision(conn):
    c = card([{"type": "product.handoff", "input": {"repo": "app"}}, {"type": "agent.code", "input": {"repo": "app"}}], template="product.fix",
             run={**tplset.defaults("product.fix", conn), "agent": True})
    mid = approved(conn, c)
    conn.execute("UPDATE mission SET status='paused', pause_reason=? WHERE id=?", ("Claude limit: this card has spent $5.00 of its $5.00 maximum", mid))
    db.add_spend(conn, "anthropic", 5.0, app="demo", mission_id=mid, label="agent")
    for bad in (5.0, 4.0, 25.0, 5.001, float("nan"), True):
        with pytest.raises(ValueError):
            missions.raise_limit(conn, mid, bad)
    out = missions.raise_limit(conn, mid, 8.0)
    assert (out["from_usd"], out["to_usd"], out["spent_usd"]) == (5.0, 8.0, 5.0)
    m = missions._get(conn, mid)
    card_now = json.loads(m["card"])
    assert card_now["run"]["claude_max_usd"] == 8.0 and m["approved_sig"] == missions.card_sig(card_now) == m["card_sig"] and not (m["pause_reason"] or "").startswith("Claude limit")
    assert any("raised this card's Claude limit from $5.00 to $8.00" in e["text"] for e in ledger.events(conn, mid))
    fact = conn.execute("SELECT value FROM fact WHERE subject=? AND predicate='owner.raise_limit' AND valid_to IS NULL", (f"mission:{mid}",)).fetchone()
    assert json.loads(fact["value"])["to_usd"] == 8.0
    with pytest.raises(ValueError, match="paused at its Claude limit"):  # only a card at its limit
        missions.raise_limit(conn, mid, 9.0)


def test_the_raise_limit_route_and_the_budget_route(conn):
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    headers = {"X-CC-Token": (config.db_path().parent / "web.token").read_text().strip()}
    c = card([{"type": "product.handoff", "input": {"repo": "app"}}, {"type": "agent.code", "input": {"repo": "app"}}], template="product.fix",
             run={**tplset.defaults("product.fix", conn), "agent": True})
    mid = approved(conn, c)
    conn.execute("UPDATE mission SET status='paused', pause_reason=? WHERE id=?", ("Claude limit: this card has spent $5.00 of its $5.00 maximum", mid))
    db.add_spend(conn, "anthropic", 5.0, app="demo", mission_id=mid, label="agent")
    url = f"/api/missions/{mid}/raise_limit"
    assert client.post(url, json={"to_usd": 8}).status_code == 403
    assert client.post(url, json={"to_usd": 99}, headers=headers).status_code == 422
    assert client.post(url, json={"to_usd": 4}, headers=headers).status_code == 409
    assert client.post("/api/missions/m_nope/raise_limit", json={"to_usd": 8}, headers=headers).status_code == 404
    assert client.post(f"/api/missions/{mid}/resume", headers=headers).status_code == 409  # Resume still gives nothing
    assert client.post(url, json={"to_usd": 8}, headers=headers).json()["to_usd"] == 8.0
    assert client.post("/api/pricing/anthropic/budget", json={"cap_usd": 500}, headers=headers).status_code == 409  # only lower
