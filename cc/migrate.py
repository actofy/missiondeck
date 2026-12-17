"""Numbered one-shot data migrations. `db.init_db` only creates tables and adds columns; every repair or backfill of data lives in a file in
`cc/migrations/NNNN_name.py` and runs once, from `cc migrate` (the deploy script runs it), after a backup. A migration file defines:

    NAME = "short plain name"
    def run(conn) -> list[str]     # the lines it changed, for the printout; [] when there was nothing to do

`schema_migrations` records each applied number with its time and what it printed. A migration that raises is rolled back and stops the run."""
import importlib
import json
import re
import sqlite3
from pathlib import Path

from cc import db

FOLDER = Path(__file__).parent / "migrations"
TABLE = ("CREATE TABLE IF NOT EXISTS schema_migrations(version TEXT PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL, summary TEXT)")
FILE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.py$")


def ensure(conn: sqlite3.Connection) -> None:
    conn.execute(TABLE)


def available() -> list[tuple[str, str]]:
    """[(version, module name)] in order."""
    return sorted((m.group(1), p.stem) for p in FOLDER.glob("*.py") if (m := FILE.match(p.name)))


def applied(conn: sqlite3.Connection) -> dict[str, str]:
    ensure(conn)
    return {r["version"]: r["applied_at"] for r in conn.execute("SELECT version, applied_at FROM schema_migrations")}


def pending(conn: sqlite3.Connection) -> list[str]:
    done = applied(conn)
    return [stem for version, stem in available() if version not in done]


def latest() -> str:
    a = available()
    return a[-1][0] if a else "0000"


def apply(conn: sqlite3.Connection, only_dry: bool = False) -> list[dict]:
    """Run every pending migration in order, each in its own transaction. Returns [{version, name, lines}]. `only_dry` lists them without running."""
    out = []
    for stem in pending(conn):
        version = stem[:4]
        mod = importlib.import_module(f"cc.migrations.{stem}")
        if only_dry:
            out.append({"version": version, "name": mod.NAME, "lines": []})
            continue
        with db.tx(conn):
            lines = list(mod.run(conn) or [])
            conn.execute("INSERT INTO schema_migrations(version,name,applied_at,summary) VALUES(?,?,?,?)",
                         (version, mod.NAME, db.iso(), json.dumps(lines)))
        db.set_setting(conn, "schema_version", version)
        out.append({"version": version, "name": mod.NAME, "lines": lines})
    return out


def run_cmd(dry_run: bool = False) -> int:
    """`cc migrate`: back up first when anything is pending, run the migrations, print what each changed."""
    from cc import backup, config
    with db.connect() as conn:
        db.init_db(conn)
        todo = pending(conn)
        if not todo:
            print(f"no migrations pending (at {latest()})")
            return 0
        print(f"{len(todo)} pending: {', '.join(todo)}")
        if dry_run:
            for r in apply(conn, only_dry=True):
                print(f"  would run {r['version']} {r['name']}")
            return 0
        s = backup.settings()
        folder = s["dirs"][0] if s["dirs"] else config.data_dir() / "backup"  # no backup folder set: beside the database
        try:
            path = backup.to_folder(conn, folder, s["keep"] + 20, tag="pre-migrate")
            print(f"backed up to {path}")
        except Exception as e:  # noqa: BLE001
            print(f"migrate stopped: the backup failed ({config.redact(str(e))[:200]})")
            return 1
        for r in apply(conn):
            print(f"applied {r['version']} {r['name']}")
            for line in r["lines"]:
                print(f"  - {line}")
    return 0
