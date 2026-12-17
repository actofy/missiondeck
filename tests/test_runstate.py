"""The shared run framework: one state per app, one flight at a time, steps run in order."""
import json
import time

import pytest

from cc import db, runstate

KEY = "t.run"


class Declined(Exception):
    pass


def test_a_saved_state_is_per_app_and_a_old_single_blob_is_not_read(conn):
    db.set_setting(conn, KEY, json.dumps({"state": "running", "started_at": db.iso()}))
    assert runstate.all_(conn, KEY) == {} and runstate.one(conn, KEY, "a") == {}
    runstate.patch(conn, KEY, "a", state="idle")
    runstate.patch(conn, KEY, "b", state="running", started_at=db.iso())
    assert runstate.one(conn, KEY, "a")["state"] == "idle" and runstate.one(conn, KEY, "b")["state"] == "running"
    assert runstate.one(conn, KEY, "c") == {}


def test_claim_takes_one_flight_and_refuses_the_stop_switch(conn):
    runstate.claim(conn, KEY, "a", "first", Declined)
    assert runstate.one(conn, KEY, "a")["step"] == "first"
    with pytest.raises(Declined, match="already going"):
        runstate.claim(conn, KEY, "b", "first", Declined)
    db.set_setting(conn, "stop", "1")
    with pytest.raises(Declined, match="stop switch"):
        runstate.claim(conn, KEY, "b", "first", Declined)


def test_a_stale_running_state_does_not_block(conn):
    runstate.patch(conn, KEY, "a", state="running", started_at="2020-01-01T00:00:00Z")
    runstate.claim(conn, KEY, "b", "first", Declined)


def test_run_steps_records_notes_stops_and_failures(conn):
    seen = []
    steps = {"one": lambda c, a: seen.append("one") or {"n": 1}, "two": lambda c, a: seen.append("two") or {"n": 2}}
    out = runstate.run_steps(conn, KEY, "a", steps, lambda step, out: (None, "noted") if step == "one" else None)
    assert out == {"state": "idle", "note": "noted", "one": {"n": 1}, "two": {"n": 2}} and runstate.one(conn, KEY, "a")["state"] == "idle"
    out = runstate.run_steps(conn, KEY, "a", steps, lambda step, out: ("stopped", "cap") if step == "one" else None)
    assert out["state"] == "stopped" and out["note"] == "cap" and "two" in out  # the later step still runs, as before
    db.set_setting(conn, "stop", "1")
    seen.clear()
    assert runstate.run_steps(conn, KEY, "a", steps, lambda *a: None)["note"] == "The stop switch was turned on." and seen == []
    db.set_setting(conn, "stop", "0")
    boom = {"one": lambda c, a: (_ for _ in ()).throw(RuntimeError("sweep broke"))}
    out = runstate.run_steps(conn, KEY, "a", boom, lambda *a: None)
    assert out["state"] == "stopped" and "RuntimeError: sweep broke" in out["note"]


def test_start_thread_runs_the_claimed_run():
    got = []
    assert runstate.start_thread("t", lambda app, claimed: got.append((app, claimed)), "a") == {"ok": True, "state": "running"}
    for _ in range(50):
        if got:
            break
        time.sleep(0.02)
    assert got == [("a", True)]
