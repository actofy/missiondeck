"""A second worker lane (REVIEW R11): a short step runs while a long agent or render step is running."""
import threading
import time
from contextlib import closing

from cc import db, jobs, worker


def test_lane_of_names_the_long_steps():
    assert [jobs.lane_of(t) for t in ("agent.code", "reels.render", "studio.render", "market.ingest", "store.push", "sources.fetch")] == \
        ["long", "long", "long", "long", "short", "short"]


def test_a_short_step_runs_while_a_long_one_is_running(conn):
    gate, order = threading.Event(), []
    jobs.handler("agent.code")(lambda ctx: (gate.wait(10), order.append("long"), {})[2])
    jobs.handler("w_short")(lambda ctx: (order.append("short"), {})[1])
    long_id = jobs.enqueue(conn, "agent.code", {}, app="demo", idem_key="L")
    short_id = jobs.enqueue(conn, "w_short", {}, app="demo", idem_key="S")

    def long_lane():
        with closing(db.connect()) as c:
            jobs.run_due(c, limit=1, lane="long")
    t = threading.Thread(target=long_lane)
    t.start()
    for _ in range(100):
        if jobs._ACTIVE:
            break
        time.sleep(0.02)
    assert len(jobs._ACTIVE) == 1 and conn.execute("SELECT status FROM job WHERE id=?", (long_id,)).fetchone()[0] == "running"
    worker.loop_once(conn)  # the main lane: takes the short step, never the long one
    assert conn.execute("SELECT status FROM job WHERE id=?", (short_id,)).fetchone()[0] == "done" and order == ["short"]
    gate.set()
    t.join(10)
    assert order == ["short", "long"] and conn.execute("SELECT status FROM job WHERE id=?", (long_id,)).fetchone()[0] == "done" and not jobs._ACTIVE


def test_the_main_lane_leaves_a_long_step_to_the_long_lane(conn):
    ran = []
    jobs.handler("agent.code")(lambda ctx: ran.append(1) or {})
    jid = jobs.enqueue(conn, "agent.code", {}, app="demo", idem_key="L2")
    assert worker.loop_once(conn) == [] and ran == []
    assert conn.execute("SELECT status FROM job WHERE id=?", (jid,)).fetchone()[0] == "queued"
    assert [r["status"] for r in jobs.run_due(conn, limit=1, lane="long")] == ["done"] and ran == [1]
