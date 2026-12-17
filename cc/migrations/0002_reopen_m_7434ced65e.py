"""Reopen the owner's 12-04 yes on m_7434ced65e. A start-up repair in the CEO session's 12-06 build closed it as done ("Answered yes"). The state that
means "answered yes, waiting for its work plan" is what `decision_work.return_unrouted` sets: status waiting, no approval signature, so the owner
can pick the work in the app (`decision_work.preview` accepts a waiting decision)."""
import json

from cc import db, ledger

NAME = "reopen m_7434ced65e (yes closed by a repair)"
MID = "m_7434ced65e"
LINE = "Reopened: a repair in the CEO session's 12-06 build closed your 12-04 yes as done. Pick the work for it."


def run(conn):
    m = conn.execute("SELECT status, result FROM mission WHERE id=?", (MID,)).fetchone()
    if m is None:
        return [f"{MID} is not in this database: nothing to reopen"]
    try:
        answered = json.loads(m["result"] or "{}").get("answered") == "yes"
    except ValueError:
        answered = False
    if m["status"] != "done" or not answered:
        return [f"{MID} is {m['status']}: left as it is"]
    conn.execute("UPDATE mission SET status='waiting', approved_sig=NULL, result=NULL, pause_reason=NULL, updated_at=? WHERE id=?", (db.iso(), MID))
    conn.execute("DELETE FROM setting WHERE key=?", (f"decision.answeronly.{MID}",))
    ledger.emit(conn, MID, "note", LINE)
    return [f"{MID}: done -> waiting for its work plan; ledger line written"]
