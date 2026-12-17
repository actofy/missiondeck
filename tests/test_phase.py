import json
from datetime import timedelta

from cc import db, jobs, missions, phase


def mk(conn, status, steps=True, lane="reels", reason=None):
    card = {"result": "r", "lane": lane, "why": "w", "steps": [{"type": "a"}] if steps else [], **({} if steps else {"question": "ok?"})}
    mid = missions.create(conn, app="demo", lane=lane, title="t", card=card, status=status)
    if reason:
        conn.execute("UPDATE mission SET pause_reason=? WHERE id=?", (reason, mid))
    return mid


def of(conn, mid):
    return phase.of(conn, conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone())


def job(conn, mid, status, run_after=None, **cols):
    jid = jobs.enqueue(conn, "a", {}, app="demo", mission_id=mid, run_after=run_after, idem_key=f"{mid}:{status}:{cols}")
    conn.execute("UPDATE job SET status=? WHERE id=?", (status, jid))
    for k, v in cols.items():
        conn.execute(f"UPDATE job SET {k}=? WHERE id=?", (v, jid))
    return jid


def test_simple_statuses(conn):
    assert of(conn, mk(conn, "idea"))["phase"] == "idea"
    w = of(conn, mk(conn, "waiting"))
    assert (w["phase"], w["need"]) == ("you", "yes")
    d = of(conn, mk(conn, "waiting", steps=False, lane="decision"))
    assert (d["phase"], d["need"]) == ("you", "answer")
    for s in ("done", "declined", "killed", "rejected", "expired"):
        assert of(conn, mk(conn, s))["phase"] == "done"


def test_paused_reasons(conn):
    cases = {"preview": ("you", "preview"), "needs a Claude session: /x/h.md": ("you", "handoff"), "stalled: a stopped answering 3 times": ("you", "retry"),
             "checks failed: claims": ("you", "retry"), "Claude limit: this card has spent $1.00 of its $1.00 maximum": ("you", "limit"),
             "the voice would cost $3.00 and the card has $1.00 left for cartesia": ("you", "replan"), "a caption is missing": ("you", "retry"), "locked by another mission: x": ("ready", None)}  # R20: a lock lets go by itself
    for reason, (ph, need) in cases.items():
        r = of(conn, mk(conn, "paused", reason=reason))
        assert (r["phase"], r["need"]) == (ph, need), reason
    assert of(conn, mk(conn, "paused", reason="needs a Claude session: /x/h.md"))["handoff_path"] == "/x/h.md"


def test_running_stalled_ready_results_failed(conn):
    mid = mk(conn, "running")
    assert of(conn, mid)["phase"] == "ready" and of(conn, mid)["why"] == "Nothing queued."
    job(conn, mid, "running", heartbeat_at=db.iso(), locked_at=db.iso())
    r = of(conn, mid)
    assert r["phase"] == "running" and r["step"] == "a" and r["heartbeat_s"] < 5
    mid2 = mk(conn, "running")
    old = db.iso(db.utcnow() - timedelta(seconds=300))
    job(conn, mid2, "running", heartbeat_at=old, locked_at=old)
    assert of(conn, mid2)["phase"] == "stalled"
    mid3 = mk(conn, "running")
    job(conn, mid3, "queued", run_after=db.iso(db.utcnow() - timedelta(seconds=5)))
    assert of(conn, mid3)["phase"] == "ready" and "15-minute" in of(conn, mid3)["why"]
    db.set_setting(conn, "worker.heartbeat", db.iso())
    assert "worker" in of(conn, mid3)["why"] and "15" not in of(conn, mid3)["why"]
    mid4 = mk(conn, "running")
    future = job(conn, mid4, "queued", run_after=db.iso(db.utcnow() + timedelta(days=3)))
    assert of(conn, mid4)["phase"] == "ready" and "scheduled" in of(conn, mid4)["why"]
    conn.execute("UPDATE job SET input=? WHERE id=?", (json.dumps({"when":"end","after_hours":72}),future))
    assert of(conn, mid4)["phase"] == "results" and "72 h" not in of(conn, mid4)["why"] and of(conn, mid4)["why"].startswith("Waits for its result on")
    mid5 = mk(conn, "running")
    job(conn, mid5, "failed", error="boom")
    assert (of(conn, mid5)["phase"], of(conn, mid5)["need"]) == ("you", "retry")


def test_worker_state(conn):
    assert phase.worker_state(conn)["on"] is False
    db.set_setting(conn, "worker.heartbeat", db.iso())
    db.set_setting(conn, "worker.job", "j1")
    assert phase.worker_state(conn) == {"on": True, "heartbeat_s": 0, "job_id": "j1"} or phase.worker_state(conn)["job_id"] == "j1"
    db.set_setting(conn, "worker.heartbeat", db.iso(db.utcnow() - timedelta(seconds=60)))
    assert phase.worker_state(conn)["on"] is False


def test_r20_pauses_clear_themselves_or_have_a_button(conn):  # REVIEW R20
    held = mk(conn, "approved")
    conn.execute("INSERT INTO mission_lock(lock_key,mission_id,until) VALUES('k:x',?,?)", (held, db.iso(db.utcnow() + timedelta(days=1))))
    locked = mk(conn, "paused", reason="locked by another mission: k:x")
    assert of(conn, locked)["phase"] == "ready" and missions.resume_clearing(conn) == []
    conn.execute("DELETE FROM mission_lock")
    assert of(conn, locked)["phase"] == "ready" and missions.resume_clearing(conn) == [locked]
    assert conn.execute("SELECT status FROM mission WHERE id=?", (locked,)).fetchone()[0] != "paused"
    cap = mk(conn, "paused", reason="reels: daily limit of 3 posts reached")
    assert missions.resume_clearing(conn) == []  # still the same day
    conn.execute("UPDATE mission SET updated_at='2020-01-01T00:00:00Z' WHERE id=?", (cap,))
    assert missions.resume_clearing(conn) == [cap]
    for why in ("no free slot in the next 14 days for youtube", "both review slots are busy or cpp:x is itself in review (2 pages in review); resume when one is decided"):
        slot = mk(conn, "paused", reason=why)  # row 9: a day-long wait lets go by itself on the next day
        assert of(conn, slot)["phase"] == "ready" and missions.resume_clearing(conn) == []
        conn.execute("UPDATE mission SET updated_at='2020-01-01T00:00:00Z' WHERE id=?", (slot,))
        assert missions.resume_clearing(conn) == [slot]
    gm = of(conn, mk(conn, "paused", reason="Gmail is not signed in. Run cc outreach gmail-auth once."))
    assert (gm["phase"], gm["need"]) == ("blocked", None)
    lim = mk(conn, "paused", reason="Claude limit: this card has spent $1.00 of its $1.00 maximum")
    assert missions.resume_clearing(conn) == [] and of(conn, lim)["need"] == "limit"
