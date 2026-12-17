"""Arrange completed plan receipts for tests focused on the *later* result, history or release.
No handler, provider, network call or running worker is needed to seed this state.
"""

import json
from cc import db, jobs, missions, workflow


def delivered(conn, mid):
    m = missions._get(conn, mid)
    card = json.loads(m["card"])
    conn.execute("UPDATE mission SET approved_sig=card_sig,status='running',pause_reason=NULL WHERE id=?", (mid,))
    for i, s in enumerate(card.get("steps", [])):
        args = s.get("input", {})
        if args.get("armed"):
            continue
        for cycle in ["end"] if args.get("when") == "end" else range(1, card.get("days", 1) + 1):
            jobs.enqueue(
                conn, s["type"], args, app=m["app"], mission_id=mid, seq=i, idem_key=f"{mid}:{cycle}:{i}:{s['type']}"
            )
    conn.execute("UPDATE job SET status='done',updated_at=?,error=NULL WHERE mission_id=?", (db.iso(), mid))


def final_handler(call, conn, handler, mid, *args, **kw):
    """Unit-test a result handler against the receipts that the real scheduler requires."""
    delivered(conn, mid)
    pending = {"conn": conn, "mid": mid}
    token = workflow.request.set(pending)
    try:
        result = call(conn, handler, mid, *args, **kw)
    finally:
        workflow.request.reset(token)
    delivered(conn, mid)
    if "result" in pending:
        missions.complete_result(conn, mid, pending["result"], pending["verdict"], pending.get("judgement"))
    return result
