"""Gmail problems and unconfirmed delivery: the card can be resumed or the touch marked sent / not sent."""
import json
from datetime import timedelta

import pytest

from cc import appspec, db, gmail, jobs, missions, outreach
from tests.test_outreach import Fake, root  # noqa: F401  (fixtures)


def _held_touch(conn, slug):
    appspec.create_app(conn, name=slug.title(), slug=slug, kind="outreach")
    outreach.save_brief(conn, slug, offer="Booking", who="Hosts", ask="Demo")
    mid = outreach.push(conn, slug, outreach.scout(conn, slug)["ideas"][0])["id"]
    card = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()[0])
    missions.decide(conn, mid, "yes", missions.card_sig(card))
    missions.start(conn, mid)
    jobs.run_due(conn)
    conn.execute("UPDATE job SET run_after=? WHERE mission_id=? AND status='queued'", (db.iso(), mid))
    jobs.run_due(conn)
    touch = outreach.view(conn, slug)["held"][0]["id"]
    outreach.release(conn, slug, touch)
    return mid, touch


def _status(conn, touch):
    return conn.execute("SELECT status FROM outreach_touch WHERE id=?", (touch,)).fetchone()[0]


def _later(conn, seconds=2):
    return jobs.run_due(conn, now=db.utcnow() + timedelta(seconds=seconds))


def test_resume_after_signing_in_again_sends_once(conn, root, monkeypatch):
    mid, touch = _held_touch(conn, "gm1")
    sent = []
    def down(*a, **k):
        raise gmail.NotSignedIn("Gmail refused the saved sign-in. Run cc outreach gmail-auth again.")
    monkeypatch.setattr(gmail, "deliver", down)
    _later(conn)
    assert _status(conn, touch) == "queued"
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "paused"
    monkeypatch.setattr(gmail, "deliver", lambda *a, **k: sent.append(a) or {"id": "m9", "thread_id": "t9"})
    missions.resume(conn, mid)
    _later(conn, 4)
    assert len(sent) == 1 and _status(conn, touch) == "sent"
    _later(conn, 60)
    assert len(sent) == 1


def test_a_receipt_less_answer_can_be_marked_sent(conn, root, monkeypatch):
    mid, touch = _held_touch(conn, "gm2")
    monkeypatch.setattr(gmail, "deliver", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("lost receipt")))
    _later(conn)
    assert _status(conn, touch) == "sending"
    (row,) = outreach.view(conn, "gm2")["sending"]  # the Scout screen lists it so the owner can say whether it went
    assert set(row) == {"id", "mission_id", "name", "email", "subject"} and row["id"] == touch and row["mission_id"] == mid
    with pytest.raises(ValueError):
        outreach.mark_delivery(conn, "gm2", touch, "yes")  # not a bool
    out = outreach.mark_delivery(conn, "gm2", touch, True)
    assert out["ok"] and _status(conn, touch) == "sent" and outreach.view(conn, "gm2")["sending"] == []
    assert conn.execute("SELECT status FROM outreach_person WHERE mission_id=?", (mid,)).fetchone()[0] == "sent"
    assert conn.execute("SELECT 1 FROM run_event WHERE mission_id=? AND text LIKE '%marked as sent%'", (mid,)).fetchone()
    # the card continues: the paused send step is done, no second send
    calls = []
    monkeypatch.setattr(gmail, "deliver", lambda *a, **k: calls.append(a) or {"id": "x"})
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "running"  # the card went on by itself
    _later(conn, 4)
    assert not calls
    with pytest.raises(ValueError):
        outreach.mark_delivery(conn, "gm2", touch, False)  # no longer stuck


def test_not_sent_puts_the_touch_back_so_it_can_be_retried(conn, root, monkeypatch):
    mid, touch = _held_touch(conn, "gm3")
    monkeypatch.setattr(gmail, "deliver", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("lost receipt")))
    _later(conn)
    assert _status(conn, touch) == "sending"
    outreach.mark_delivery(conn, "gm3", touch, False)
    assert _status(conn, touch) == "queued"
    calls = []
    monkeypatch.setattr(gmail, "deliver", lambda *a, **k: calls.append(a) or {"id": "m2", "thread_id": "t2"})
    missions.resume(conn, mid)
    _later(conn, 4)
    assert len(calls) == 1 and _status(conn, touch) == "sent"


def test_route_marks_delivery(conn, root, monkeypatch):
    from fastapi.testclient import TestClient
    from cc import config
    from cc.web import create_app
    mid, touch = _held_touch(conn, "gm4")
    monkeypatch.setattr(gmail, "deliver", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("lost receipt")))
    _later(conn)
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    auth = {"X-CC-Token": (config.db_path().parent / "web.token").read_text().strip()}
    url = f"/api/outreach/{touch}/delivery"
    assert client.post(url, json={"app": "gm4", "sent": False}).status_code == 403
    assert client.post(url, json={"app": "gm4", "sent": "maybe"}, headers=auth).status_code == 409
    assert client.post("/api/outreach/nope/delivery", json={"app": "gm4", "sent": True}, headers=auth).status_code == 404
    assert client.post(url, json={"app": "gm4", "sent": False}, headers=auth).status_code == 200
    assert _status(conn, touch) == "queued"
    assert client.post(url, json={"app": "gm4", "sent": True}, headers=auth).status_code == 409
