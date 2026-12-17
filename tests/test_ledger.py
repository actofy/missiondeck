from workflow_fixtures import delivered
import json

from cc import db, ledger, llm, missions


def card():
    return {"result": "r", "lane": "reels", "why": "w", "steps": [{"type": "a"}]}


def test_emit_and_events_after(conn):
    a = ledger.emit(conn, "m1", "note", "one", step="a", cost=0.5, data={"k": 1})
    b = ledger.emit(conn, "m1", "done", "two")
    ledger.emit(conn, "m2", "note", "other card")
    got = ledger.events(conn, "m1")
    assert [e["text"] for e in got] == ["one", "two"] and got[0]["data"] == {"k": 1} and got[0]["cost_usd"] == 0.5
    assert [e["id"] for e in ledger.events(conn, "m1", after=a)] == [b]
    assert len(ledger.events(conn, "m1", limit=1)) == 1


def test_emit_never_raises(conn):
    conn.execute("DROP TABLE run_event")
    assert ledger.emit(conn, "m1", "note", "x") is None
    assert ledger.emit(None, "m1", "note", "x") is None
    assert ledger.emit(conn, None, "note", "x") is None


def test_mission_lifecycle_writes_lines(conn):
    mid = missions.create(conn, app="demo", lane="reels", title="t", card=card())
    sig = missions.card_sig(card())
    missions.decide(conn, mid, "yes", sig)
    missions.start(conn, mid)
    missions.pause(conn, mid, "because")
    missions.resume(conn, mid)
    kinds = [e["kind"] for e in ledger.events(conn, mid)]
    assert kinds == ["you", "start", "pause", "resume"]
    delivered(conn,mid)
    missions.finish(conn, mid, {"value": 3.0}, "scale")
    last = ledger.events(conn, mid)[-1]
    assert last["kind"] == "result" and "scale" in last["text"]


def test_bill_writes_a_model_line(conn):
    class Msg:
        model = "claude-sonnet-5-5"
        usage = type("U", (), {"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0})()
    mid = missions.create(conn, app="demo", lane="reels", title="t", card=card())
    llm._bill(conn, "claude-sonnet-5-5", "worker", Msg(), dict(app="demo", mission_id=mid, job_id=None, label="draft"))
    e = ledger.events(conn, mid)[0]
    assert e["kind"] == "model" and "draft" in e["text"] and e["cost_usd"] == conn.execute("SELECT usd FROM spend").fetchone()[0]
