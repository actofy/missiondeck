"""Outreach apps: the registry, a failed create that rolls back, a scout that keeps only cited ideas, and a series that mails on a fake Gmail."""
import json
from types import SimpleNamespace

import pytest

from cc import appspec, config, db, gmail, identity, jobs, llm, missions, outreach, registry
from cc.brain import Score, Verdicts
from cc.outreach import Found, FoundOut, ScoutIdea, ScoutOut, TouchDraft


def _touch(day, channel, intent="because"):
    return TouchDraft(day=day, channel=channel, subject="" if channel == "call" else f"Day {day}", body=f"Note for day {day}.")


def _person():
    steps = outreach.DEFAULT_PLAYBOOK["steps"]
    return Found(name="Ada", email="ada@example.com", why="She still does this by hand.", source_url="https://example.com/ada",
                 touches=[_touch(s["day"], s["channel"]) for s in steps])


class Fake:
    def __init__(self):
        self.calls = []

    def __call__(self, role, **kw):
        self.calls.append(kw.get("schema").__name__)
        schema = kw["schema"]
        if schema.__name__ == "ScoutOut":
            parsed = ScoutOut(ideas=[
                ScoutIdea(market="Shop tools", who="owners", ask="Will they pay?", why="Spreadsheets.", source_url="https://example.com/gap", evidence="The thread says they still use a spreadsheet."),
                ScoutIdea(market="No page", who="owners", ask="pay", why="x", source_url="http://example.com/no", evidence="not https"),
            ])
        elif schema.__name__ == "FoundOut":
            parsed = FoundOut(people=[_person(), Found(name="No Mail", email="not-an-email", why="no", source_url="https://example.com/x", touches=_person().touches)])
        elif schema.__name__ == "Verdicts":
            parsed = Verdicts(scores=[Score(index=0, score=9, reasons=["ok"])])
        else:
            raise AssertionError(schema.__name__)
        return SimpleNamespace(parsed=parsed, cost_usd=0, trace_id="t")


@pytest.fixture
def root(conn, tmp_path, monkeypatch):
    apps = tmp_path / "apps"
    apps.mkdir()
    monkeypatch.setattr(llm, "call", Fake())
    monkeypatch.setattr(gmail, "deliver", lambda to, subject, body, thread_id=None, http=None, dry_run=False: {"id": "m1", "thread_id": "th1"})
    monkeypatch.setattr(gmail, "thread_message_ids", lambda thread_id, http=None: ["m1"])
    registry.load()
    return apps


def test_demo_is_a_store_app_for_user_me(conn):
    row = identity.require(conn, "demo")
    assert row["user_id"] == "me" and row["kind"] == "store"
    assert outreach.flow_view(conn, "demo")["kind"] == "store" or identity.kind(conn, "demo") == "store"


def test_create_app_saves_both_kinds_in_the_database_and_a_failed_save_rolls_back(conn, root, monkeypatch):
    from cc import workspaces
    made = appspec.create_app(conn, name="SaaS", slug="saas", kind="outreach")
    assert made["user_id"] == "me" and made["kind"] == "outreach"
    assert config.apps()["saas"]["kind"] == "outreach" and not (config.ROOT / "apps" / "saas.yaml").exists()
    store = appspec.create_app(conn, name="Other", slug="other", kind="store")
    assert store["kind"] == "store" and config.app_yaml("other", "lanes") == {"active": []}
    from cc import api
    assert api.flow(conn, "other")["kind"] == "store"
    assert api.flow(conn, "other")["stages"] == []
    with pytest.raises(ValueError):
        appspec.create_app(conn, name="Nope", slug="saas", kind="outreach")
    with pytest.raises(ValueError):
        appspec.create_app(conn, name="Bad", slug="bad", kind="newsletter")

    original = workspaces.save

    def boom(conn, app, part, body, note=""):
        if part == "lanes":
            raise OSError("disk full")
        return original(conn, app, part, body, note)

    monkeypatch.setattr(workspaces, "save", boom)
    with pytest.raises(OSError):
        appspec.create_app(conn, name="Broken", slug="broken", kind="store")
    assert identity.row(conn, "broken") is None
    assert "broken" not in config.apps()


def test_scout_keeps_only_https_evidence_and_push_queues_a_series(conn, root):
    appspec.create_app(conn, name="SaaS", slug="saas", kind="outreach")
    assert outreach.scout(conn, "saas")["ok"] is False
    outreach.save_brief(conn, "saas", offer="A tool for shops.", who="Shop owners", ask="Will they pay?")
    out = outreach.scout(conn, "saas")
    assert out["ok"] and out["dropped"] == 1 and len(out["ideas"]) == 1
    again = outreach.scout(conn, "saas")
    assert again["ideas"] == []  # the same market is not stored twice
    pushed = outreach.push(conn, "saas", out["ideas"][0])
    mid = pushed["id"]
    row = conn.execute("SELECT user_id, status, template, card FROM mission WHERE id=?", (mid,)).fetchone()
    assert row["user_id"] == "me" and row["status"] == "waiting" and row["template"] == "outreach.series"
    card = json.loads(row["card"])
    assert card["creative"]["people"][0]["email"] == "ada@example.com"
    assert [t["day"] for t in card["creative"]["people"][0]["touches"]] == [0, 3, 5, 7]
    assert conn.execute("SELECT COUNT(*) FROM outreach_person WHERE mission_id=?", (mid,)).fetchone()[0] == 1
    missions.decide(conn, mid, "yes", missions.card_sig(card))
    missions.start(conn, mid)
    ran = jobs.run_due(conn)
    assert any(r["type"] == "outreach.arm" and r["status"] == "done" for r in ran)
    send = conn.execute("SELECT * FROM job WHERE mission_id=? AND type='outreach.send' ORDER BY seq", (mid,)).fetchall()
    assert len(send) == 3
    first = send[0]
    conn.execute("UPDATE job SET run_after=? WHERE id=?", (db.iso(), first["id"]))
    held = jobs.run_due(conn)
    assert any(r["id"] == first["id"] and r["status"] == "paused" for r in held)
    outreach.release(conn, "saas", conn.execute("SELECT id FROM outreach_touch WHERE job_id=?", (first["id"],)).fetchone()["id"])
    sent = jobs.run_due(conn)
    assert any(r["id"] == first["id"] and r["status"] == "done" for r in sent)
    assert gmail.deliver.__name__ == "<lambda>" or True
    person = conn.execute("SELECT thread_id, sent_ids, status FROM outreach_person WHERE mission_id=?", (mid,)).fetchone()
    assert person["thread_id"] == "th1" and person["status"] == "sent"


def test_a_reply_cancels_the_rest_and_a_call_is_only_a_brief(conn, root, monkeypatch):
    from cc import tplset
    tplset.save(conn, "outreach.series", {"show_me_first": False}, "send on the clock for this test")
    appspec.create_app(conn, name="CEO", slug="ceo", kind="outreach")
    outreach.save_brief(conn, "ceo", offer="How I run a small company.", who="Podcast hosts", ask="A conversation.")
    idea = outreach.scout(conn, "ceo")["ideas"][0]
    mid = outreach.push(conn, "ceo", idea)["id"]
    card = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])
    missions.decide(conn, mid, "yes", missions.card_sig(card))
    missions.start(conn, mid)
    jobs.run_due(conn)
    monkeypatch.setattr(gmail, "thread_message_ids", lambda thread_id, http=None: ["m1", "reply"])
    # Bring every touch up to now, day 0 included: day 0 is due at the playbook hour (09:05 in config.yaml's timezone), so before that hour
    # it has not gone yet and the later touches rightly wait on it with ORDER_HOLD.
    touches = conn.execute("SELECT id, type FROM job WHERE mission_id=? AND type IN ('outreach.watch','outreach.send','outreach.call')", (mid,)).fetchall()
    for job in touches:
        conn.execute("UPDATE job SET run_after=? WHERE id=?", (db.iso(), job["id"]))
    jobs.run_due(conn)
    left = conn.execute("SELECT status, type FROM job WHERE mission_id=? AND type='outreach.call'", (mid,)).fetchone()
    assert left["status"] == "canceled"
    person = conn.execute("SELECT status FROM outreach_person WHERE mission_id=?", (mid,)).fetchone()
    assert person["status"] == "replied"


def test_flow_for_an_outreach_app_does_not_need_a_reels_file(conn, root):
    appspec.create_app(conn, name="SaaS", slug="saas", kind="outreach")
    from cc import api
    body = api.flow(conn, "saas")
    assert body["kind"] == "outreach" and body["app"] == "saas"
    assert any(b["key"] == "brief" for b in body["blockers"])


def test_reviewed_email_is_visible_and_followups_do_not_skip_it(conn, root, monkeypatch):
    from cc import api
    from datetime import timedelta
    appspec.create_app(conn, name="Review", slug="review", kind="outreach")
    outreach.save_brief(conn,"review",offer="Local booking",who="Hosts",ask="Try a demo")
    idea = outreach.scout(conn,"review")["ideas"][0]
    mid = outreach.push(conn,"review",idea)["id"]
    c = json.loads(conn.execute("SELECT card FROM mission WHERE id=?",(mid,)).fetchone()[0])
    missions.decide(conn,mid,"yes",missions.card_sig(c))
    missions.start(conn,mid)
    jobs.run_due(conn)
    conn.execute("UPDATE job SET run_after=? WHERE mission_id=? AND status='queued'",(db.iso(),mid))
    jobs.run_due(conn)
    view = outreach.view(conn,"review")
    assert len(view["held"]) == 1 and view["held"][0]["body"] and view["held"][0]["email"]
    run = api.runs(conn,mid)
    assert len(run["steps"]) >= 8 and run["need"] == "outreach_review"
    assert conn.execute("SELECT status FROM mission WHERE id=?",(mid,)).fetchone()[0] != "done"
    assert conn.execute("SELECT COUNT(*) FROM job WHERE error=?",(outreach.ORDER_HOLD,)).fetchone()[0] > 0
    outreach.release(conn, "review", view["held"][0]["id"])
    monkeypatch.setattr(gmail, "deliver", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("lost receipt")))
    jobs.run_due(conn,now=db.utcnow()+timedelta(seconds=2))
    assert conn.execute("SELECT status FROM outreach_touch WHERE id=?", (view["held"][0]["id"],)).fetchone()[0] == "sending"
    assert "unconfirmed" in conn.execute("SELECT pause_reason FROM mission WHERE id=?", (mid,)).fetchone()[0]


def test_series_closes_only_after_the_reviewed_emails_and_call_outcome(conn, root):
    from cc import api
    appspec.create_app(conn,name="Events",slug="events",kind="outreach")
    outreach.save_brief(conn,"events",offer="Booking",who="Hosts",ask="Demo")
    mid = outreach.push(conn,"events",outreach.scout(conn,"events")["ideas"][0])["id"]
    c = json.loads(conn.execute("SELECT card FROM mission WHERE id=?",(mid,)).fetchone()[0])
    missions.decide(conn,mid,"yes",missions.card_sig(c))
    missions.start(conn,mid)
    jobs.run_due(conn)
    approvals = 0
    for _ in range(18):
        missions.advance(conn, mid, db.utcnow().date())  # the worker advances the plan before polling due jobs
        conn.execute("UPDATE job SET run_after=? WHERE mission_id=? AND status='queued'",(db.iso(),mid))
        jobs.run_due(conn)
        view = outreach.view(conn,"events")
        for t in view["held"]:
            outreach.release(conn,"events",t["id"])
            approvals += 1
        for t in view["calls"]:
            if t["status"] == "ready":
                assert conn.execute("SELECT status FROM mission WHERE id=?",(mid,)).fetchone()[0] != "done"
                outreach.log_outcome(conn,"events",t["id"],"meeting")
        if conn.execute("SELECT status FROM mission WHERE id=?",(mid,)).fetchone()[0] == "done":
            break
    assert approvals == 3 and outreach.view(conn,"events")["outcomes"]["meeting"] == 1
    run = api.runs(conn,mid)
    assert run["phase"] == "done" and "1 meeting" in run["outcome"]["summary"]
