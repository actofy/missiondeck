"""SQLite access: connection, schema, metrics, dated facts, settings, spend."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from cc import config

SCHEMA_VERSION = "1"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None = None) -> str:
    """ISO-8601 UTC, second precision, so strings compare in time order."""
    return (dt or utcnow()).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    """A stored time as a UTC-aware datetime. Takes db.iso()'s "2026-12-07T01:00:00Z", fractions, an explicit offset, or no zone (read as UTC).
    Raises ValueError for anything else, as the strptime copies it replaces did."""
    if not isinstance(s, str):
        raise ValueError(f"not a time: {s!r}")
    d = datetime.fromisoformat(s.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def age_s(s: str | None, now: datetime | None = None) -> float | None:
    """Seconds from the stored time `s` to `now` (default: now); None when `s` is empty or not a time. Not clamped: a future time is negative."""
    if not s:
        return None
    try:
        return ((now or utcnow()) - parse_iso(s)).total_seconds()
    except ValueError:
        return None


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    p = Path(path) if path else config.db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, isolation_level=None, check_same_thread=False)  # autocommit; use tx() for transactions
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


@contextmanager
def tx(conn: sqlite3.Connection):
    """One atomic write. A nested helper participates in the outer transaction using a savepoint."""
    if conn.in_transaction:
        conn.execute("SAVEPOINT cc_nested")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK TO cc_nested")
            conn.execute("RELEASE cc_nested")
            raise
        conn.execute("RELEASE cc_nested")
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _column(conn: sqlite3.Connection, table: str, name: str, decl: str) -> None:
    """Add a column to a table that already exists. A new database gets it from schema.sql."""
    have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    if name not in have:
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
        except sqlite3.OperationalError as e:  # two services starting together: the other one added it first
            if "duplicate column" not in str(e):
                raise


def init_db(conn: sqlite3.Connection) -> None:
    """Create what is missing: tables, indexes, columns. It never rewrites data. Every repair or backfill is a numbered migration (cc/migrate.py)."""
    conn.executescript((Path(__file__).parent / "schema.sql").read_text())
    _column(conn, "market_item", "transcript", "TEXT")
    _column(conn, "market_item", "days_live", "INTEGER")
    _column(conn, "search_page", "clicks", "INTEGER")
    _column(conn, "job", "heartbeat_at", "TEXT")
    _column(conn, "job", "worker", "TEXT")
    _column(conn, "mission", "template", "TEXT")
    _column(conn, "mission", "template_inferred", "INTEGER DEFAULT 0")
    _column(conn, "mission", "user_id", "TEXT NOT NULL DEFAULT 'me'")
    _column(conn, "mission", "pinned_at", "TEXT")  # the owner pinned the card to the top of its Queue column; NULL is not pinned
    _column(conn, "post", "link_code", "TEXT")  # per-post campaign code (6 chars); the caption token is the channel prefix plus this
    from cc import appspec, migrate
    migrate.ensure(conn)
    appspec.seed(conn)  # registers apps from their yaml; a sync, not a repair
    conn.execute("INSERT OR IGNORE INTO setting(key,value) VALUES('schema_version',?)", (SCHEMA_VERSION,))  # `cc migrate` moves it forward


def upsert_metric(conn, app: str, day: str, source: str, metric: str, value: float, dim: str = "") -> None:
    conn.execute(
        "INSERT INTO metric_daily(app,day,source,metric,dim,value,fetched_at) VALUES(?,?,?,?,?,?,?) "
        "ON CONFLICT(app,day,source,metric,dim) DO UPDATE SET value=excluded.value, fetched_at=excluded.fetched_at",
        (app, day, source, metric, dim, value, iso()),
    )


def _dumps(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def set_fact(conn, app: str, subject: str, predicate: str, value, valid_from: str, source: str) -> None:
    """Record that subject.predicate is `value` from `valid_from`. A different open value is closed at valid_from;
    the same value is a no-op."""
    new = _dumps(value)
    with tx(conn):
        open_ = conn.execute(
            "SELECT id, value FROM fact WHERE app=? AND subject=? AND predicate=? AND valid_to IS NULL",
            (app, subject, predicate),
        ).fetchone()
        if open_ and open_["value"] == new:
            return
        if open_:
            conn.execute("UPDATE fact SET valid_to=? WHERE id=?", (valid_from, open_["id"]))
        conn.execute(
            "INSERT INTO fact(app,subject,predicate,value,valid_from,valid_to,recorded_at,source) VALUES(?,?,?,?,?,NULL,?,?)",
            (app, subject, predicate, new, valid_from, iso(), source),
        )


def fact_at(conn, app: str, subject: str, predicate: str, at: str | None = None):
    """The decoded value that was true at `at` (default now), or None."""
    at = at or iso()
    row = conn.execute(
        "SELECT value FROM fact WHERE app=? AND subject=? AND predicate=? AND valid_from<=? "
        "AND (valid_to IS NULL OR valid_to>?) ORDER BY valid_from DESC, id DESC LIMIT 1",
        (app, subject, predicate, at, at),
    ).fetchone()
    return json.loads(row["value"]) if row else None


def get_setting(conn, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM setting WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO setting(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def add_spend(conn, provider: str, usd: float, *, app=None, mission_id=None, job_id=None, label="", detail=None) -> None:
    conn.execute(
        "INSERT INTO spend(at,provider,app,mission_id,job_id,label,usd,detail) VALUES(?,?,?,?,?,?,?,?)",
        (iso(), provider, app, mission_id, job_id, label, usd, _dumps(detail) if detail is not None else None),
    )


def month_spend(conn, provider: str, month: str | None = None) -> float:
    """USD spent with `provider` in `month` ('YYYY-MM', default this month)."""
    month = month or iso()[:7]
    row = conn.execute("SELECT COALESCE(SUM(usd),0) AS s FROM spend WHERE provider=? AND substr(at,1,7)=?", (provider, month)).fetchone()
    return float(row["s"])
