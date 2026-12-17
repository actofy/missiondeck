"""Release the locks that cards already closed still hold. A card closed before the release-on-close fix (done, stopped, declined, replaced by a new version,
turned down or expired) kept its lock rows until their date, which kept every new card on the same subject waiting."""
NAME = "release the locks of closed cards"


def run(conn):
    rows = conn.execute("SELECT l.lock_key, l.mission_id, m.status FROM mission_lock l JOIN mission m ON m.id=l.mission_id "
                        "WHERE m.status IN ('done','killed','declined','rejected','expired') ORDER BY l.lock_key").fetchall()
    for r in rows:
        conn.execute("DELETE FROM mission_lock WHERE lock_key=? AND mission_id=?", (r["lock_key"], r["mission_id"]))
    return [f"{r['lock_key']}: released (held by {r['mission_id']}, {r['status']})" for r in rows]
