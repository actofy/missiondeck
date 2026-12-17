"""One reservation per paid call (REVIEW R57, R39, R52).

Before a paid call a provisional `spend` row is written at the call's worst case, inside one write transaction that also checks
`spent this month + worst case <= the provider's monthly cap`. Two callers at once (web thread, worker, tick) therefore cannot both pass the
check: the second one sees the first one's row. After the call the row is settled to the real cost; if the call fails and the provider certainly
did not charge, the row is deleted; if the process is killed mid-call the row stays at the worst case and is a spend row that every cap counts.
"""
import json
from contextlib import contextmanager

from cc import db, pricing


class CapExceeded(Exception):
    """The provider's monthly cap would be passed. llm.CapExceeded is this class."""


def reserve(conn, provider: str, worst: float, *, app=None, mission_id=None, job_id=None, label: str = "", detail: dict | None = None) -> int:
    """Check the cap and write the provisional row in ONE transaction. Raises CapExceeded; a provider with no cap in config.yaml has cap 0 (closed)."""
    worst = float(worst)
    if worst < 0 or worst != worst:
        raise ValueError("a reservation is a positive amount")
    with db.tx(conn):
        cap = pricing.cap_usd(provider, conn)
        spent = db.month_spend(conn, provider)
        if cap <= 0 or spent + worst > cap + 1e-9:
            raise CapExceeded(f"{provider} cap ${cap:.2f}: spent ${spent:.2f} + worst case ${worst:.2f}")
        cur = conn.execute("INSERT INTO spend(at,provider,app,mission_id,job_id,label,usd,detail) VALUES(?,?,?,?,?,?,?,?)",
                           (db.iso(), provider, app, mission_id, job_id, label, worst,
                            db._dumps({**(detail or {}), "provisional": True})))
    return cur.lastrowid


def settle(conn, rid: int, usd: float, detail: dict | None = None) -> None:
    """The call finished: the row now holds the real cost, no longer provisional."""
    conn.execute("UPDATE spend SET usd=?, detail=? WHERE id=?", (float(usd), db._dumps(detail or {}), rid))


def release(conn, rid: int, error: BaseException | None = None) -> None:
    """The call failed. Deleted when the provider certainly did not charge (`error.not_billed`); else it stays at the worst case, marked failed."""
    if getattr(error, "not_billed", False):
        conn.execute("DELETE FROM spend WHERE id=?", (rid,))
    else:
        row = conn.execute("SELECT detail FROM spend WHERE id=?", (rid,)).fetchone()
        old = json.loads(row["detail"]) if row and row["detail"] else {}
        conn.execute("UPDATE spend SET detail=? WHERE id=?", (db._dumps({**old, "provisional": True, "failed": str(error)[:200] if error else "interrupted"}), rid))


@contextmanager
def paid_call(conn, provider: str, worst: float, **meta):
    """`with paid_call(conn, "veo", 1.75, app=..., label=...) as t:` ... `t.settle(usd)`. Left without settling (an exception), the reservation stays
    at the worst case unless the error says nothing was billed; so killed or failed paid work always leaves a spend row."""
    class Ticket:
        id = reserve(conn, provider, worst, **meta)
        done = False

        def settle(self, usd: float, detail: dict | None = None):
            settle(conn, self.id, usd, detail)
            self.done = True
    t = Ticket()
    try:
        yield t
    except BaseException as e:
        if not t.done:
            release(conn, t.id, e)
        raise
    if not t.done:  # the body ended without a settle: keep the worst case on record rather than lose the spend
        release(conn, t.id, None)
