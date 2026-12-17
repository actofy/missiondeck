"""Postgres migrations for the new engine. `cc pg migrate` applies cc/pg/migrations in order.

The driver is psycopg 3. The spec left the driver unnamed; it is recorded in docs/build-log.md.
Without CC_PG_DSN the command lists the files and changes nothing.
"""
import os
from pathlib import Path

FOLDER = Path(__file__).parent / "migrations"


def files() -> list[Path]:
    return sorted(p for p in FOLDER.glob("*.sql") if p.name[:1].isdigit())


def migrate(dsn: str | None = None, *, dry_run: bool = False) -> list[str]:
    """Apply pending SQL files. Returns the names applied, or every name when dry-run or no database is configured."""
    pending = files()
    dsn = dsn if dsn is not None else os.environ.get("CC_PG_DSN")
    if dry_run or not dsn:
        return [p.name for p in pending]
    import psycopg
    applied = []
    with psycopg.connect(dsn, autocommit=False) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migration(version text primary key, applied_at timestamptz not null default now())")
        conn.commit()
        have = {row[0] for row in conn.execute("SELECT version FROM schema_migration")}
        for path in pending:
            if path.name in have:
                continue
            with conn.transaction():
                conn.execute(path.read_text())
                conn.execute("INSERT INTO schema_migration(version) VALUES (%s)", (path.name,))
            applied.append(path.name)
    return applied
