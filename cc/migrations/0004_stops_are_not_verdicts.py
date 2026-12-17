"""A stopped card carried the verdict "kill", the word a measured result uses when a reel did worse than its kill line. A stop is the owner's call and
measures nothing, yet the lessons the planner, the script writer and the critic read listed it as a failed format. Stops now keep no verdict
(cc/missions.py kill); this clears the verdict of the cards stopped before."""
NAME = "stopped cards carry no verdict"


def run(conn):
    rows = conn.execute("SELECT id, title FROM mission WHERE status='killed' AND verdict IS NOT NULL ORDER BY id").fetchall()
    for r in rows:
        conn.execute("UPDATE mission SET verdict=NULL WHERE id=?", (r["id"],))
    return [f"{r['id']}: verdict cleared (stopped, not measured): {r['title'][:80]}" for r in rows]
