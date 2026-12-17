"""Copy the CPP Studio dataset without rewriting ids, timestamps or image bytes.

The copy uses SQLite's backup API (a consistent snapshot, including any WAL) and checks every asset hash
before the new directory replaces the previous one. A failed copy leaves the last destination in place.
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from cc.cpp_studio import digest

TABLES = ("versions", "assets", "mascot_libraries", "reviews", "feedback", "current_designs", "events")
ASSET_NAME = re.compile(r"[a-f0-9]{64}\.(png|jpg)")


class MigrateError(Exception):
    pass


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _ro(path: Path) -> sqlite3.Connection:
    if path.is_symlink() or not path.is_file():
        raise MigrateError("Database is missing or is a symlink")
    conn = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _payload(row: dict, key: str) -> dict:
    if key in row and row[key] is not None:
        text = row[key]
        row[key + "_sha256"] = hashlib.sha256(text.encode()).hexdigest()
        row.pop(key)
    return row


def inventory(data: Path) -> dict:
    """Stable identifiers for the dataset. Large payloads are compared by SHA256 of their stored text."""
    data = Path(data)
    db_path = data / "manager.sqlite3"
    conn = _ro(db_path)
    try:
        present = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = [name for name in TABLES if name not in present]
        if missing:
            raise MigrateError("Database is missing tables: " + ", ".join(missing))
        counts = {name: conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in TABLES}
        versions = []
        for row in conn.execute("SELECT id, version, revision, fingerprint, label, source, source_time, imported_at, payload FROM versions ORDER BY version, revision"):
            item = _payload(dict(row), "payload")
            versions.append(item)
        assets = [dict(row) for row in conn.execute("SELECT id, ext, bytes, width, height, name FROM assets ORDER BY id")]
        libraries = [_payload(dict(row), "payload") for row in conn.execute("SELECT fingerprint, imported_at, payload FROM mascot_libraries ORDER BY fingerprint")]
        reviews = [dict(row) for row in conn.execute("SELECT version_id, family, status, notes, revision, updated_at FROM reviews ORDER BY version_id, family")]
        feedback = [dict(row) for row in conn.execute("SELECT id, version_id, family, at, detail FROM feedback ORDER BY id")]
        current = [dict(row) for row in conn.execute("SELECT family, version_id, revision, updated_at FROM current_designs ORDER BY family")]
        events = [dict(row) for row in conn.execute("SELECT id, at, kind, version_id, family, detail FROM events ORDER BY id")]
        sequence = conn.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()
    if integrity != "ok":
        raise MigrateError("Database failed its integrity check")
    problems, extras = _asset_problems(data, assets)
    sources = data / "sources.json"
    sources_sha = None
    if sources.exists():
        if sources.is_symlink():
            raise MigrateError("Sources symlink forbidden")
        sources_sha = hashlib.sha256(sources.read_bytes()).hexdigest()
    compare = {"counts": counts, "versions": versions, "assets": assets, "mascot_libraries": libraries, "reviews": reviews,
               "feedback": feedback, "current_designs": current, "events": events, "events_seq": sequence[0] if sequence else None,
               "sources_sha256": sources_sha, "asset_problems": problems, "asset_extras": extras}
    digest_value = hashlib.sha256(json.dumps(compare, sort_keys=True, default=str).encode()).hexdigest()
    report = {"counts": counts, "digest": digest_value, "versions": [{"id": row["id"], "fingerprint": row["fingerprint"], "source_time": row["source_time"], "imported_at": row["imported_at"]} for row in versions],
              "current_designs": current, "reviews": [{"version_id": row["version_id"], "family": row["family"], "status": row["status"], "revision": row["revision"], "updated_at": row["updated_at"]} for row in reviews],
              "feedback_ids": [row["id"] for row in feedback], "events": [{"id": row["id"], "at": row["at"], "kind": row["kind"]} for row in events],
              "mascot_fingerprints": [row["fingerprint"] for row in libraries], "asset_count": len(assets), "asset_problems": problems, "asset_extras": extras,
              "sources_sha256": sources_sha}
    return {"digest": digest_value, "compare": compare, "report": report}


def _asset_problems(data: Path, assets: list[dict]) -> tuple[list[str], list[str]]:
    folder = data / "assets"
    if folder.is_symlink() or not folder.is_dir():
        return ["assets directory missing"], []
    problems = []
    expected = set()
    for row in assets:
        name = row["id"] + row["ext"]
        expected.add(name)
        if not ASSET_NAME.fullmatch(name):
            problems.append("bad name " + name)
            continue
        path = folder / name
        if path.is_symlink() or not path.is_file():
            problems.append("missing " + row["id"])
            continue
        if digest(path) != row["id"]:
            problems.append("hash " + row["id"])
        elif path.stat().st_size != row["bytes"]:
            problems.append("size " + row["id"])
    extras = sorted(path.name for path in folder.iterdir() if path.name not in expected)
    return problems, extras


def backup_sqlite(src: Path, dest: Path) -> None:
    if src.is_symlink() or (dest.exists() and dest.is_symlink()):
        raise MigrateError("Database symlink forbidden")
    dest.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"file:{src.resolve()}?mode=ro", uri=True)
    target = sqlite3.connect(dest)
    try:
        source.backup(target)
        if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise MigrateError("Backup failed its integrity check")
    finally:
        target.close()
        source.close()


def copy_dataset(src: Path, dest: Path) -> dict:
    """A verified copy in a new directory. The destination must not already exist."""
    src, dest = Path(src), Path(dest)
    if dest.exists():
        raise MigrateError("Refusing to copy into an existing directory")
    if not (src / "manager.sqlite3").is_file():
        raise MigrateError("Source database is missing")
    before = inventory(src)
    if before["compare"]["asset_problems"] or before["compare"]["asset_extras"]:
        raise MigrateError("Source assets do not match the database")
    dest.mkdir(parents=True)
    try:
        backup_sqlite(src / "manager.sqlite3", dest / "manager.sqlite3")
        sources = src / "sources.json"
        if sources.exists():
            if sources.is_symlink():
                raise MigrateError("Sources symlink forbidden")
            (dest / "sources.json").write_bytes(sources.read_bytes())
        _copy_assets(src / "assets", dest / "assets", before["compare"]["assets"])
        copied = inventory(dest)
        if copied["digest"] != before["digest"]:
            raise MigrateError("Copied dataset does not match the source")
        (dest / "inventory.json").write_text(json.dumps(before["report"], indent=2) + "\n")
        return copied
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise


def _copy_assets(src: Path, dest: Path, assets: list[dict]) -> None:
    if src.is_symlink():
        raise MigrateError("Asset directory symlink forbidden")
    dest.mkdir()
    for row in assets:
        name = row["id"] + row["ext"]
        origin = src / name
        if origin.is_symlink() or not origin.is_file() or digest(origin) != row["id"]:
            raise MigrateError("Asset failed verification: " + row["id"])
        temp = dest / (name + ".partial")
        if temp.is_symlink():
            raise MigrateError("Temporary image symlink forbidden")
        with origin.open("rb") as incoming, temp.open("wb") as outgoing:
            shutil.copyfileobj(incoming, outgoing)
        if digest(temp) != row["id"]:
            temp.unlink()
            raise MigrateError("Asset changed during copy: " + row["id"])
        os.replace(temp, dest / name)


def backup(src: Path, root: Path) -> Path:
    dest = Path(root) / _stamp()
    copy_dataset(src, dest)
    return dest


def migrate(src: Path, dest: Path, *, dry_run: bool = False, resync: bool = False, backup_root: Path | None = None) -> dict:
    """Copy `src` onto `dest` when dest is missing or, with resync, when it differs. A matching dest is left untouched."""
    src, dest = Path(src), Path(dest)
    source = inventory(src)
    if source["compare"]["asset_problems"] or source["compare"]["asset_extras"]:
        raise MigrateError("Source assets do not match the database")
    destination = None
    if (dest / "manager.sqlite3").is_file():
        destination = inventory(dest)
        if destination["digest"] == source["digest"]:
            return {"result": "unchanged", "source": source["report"], "dest": str(dest)}
        if not resync:
            return {"result": "diverged", "source": source["report"], "dest_report": destination["report"], "dest": str(dest),
                    "message": "Destination differs from the source. Re-run with --resync after reviewing the difference. Nothing was written."}
    if dry_run:
        return {"result": "would-copy", "source": source["report"], "dest": str(dest), "had_destination": destination is not None}
    root = Path(backup_root) if backup_root else dest.parent / "cpp-backups"
    saved = backup(src, root)
    if destination is not None:
        backup(dest, root / "destination")
    staging = dest.parent / f".cpp-staging-{_stamp()}"
    previous = None
    try:
        copy_dataset(src, staging)
        again = inventory(src)
        if again["digest"] != source["digest"]:
            raise MigrateError("Source changed during copy. The destination was left untouched.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            previous = dest.parent / f"cpp.previous-{_stamp()}"
            os.rename(dest, previous)
        try:
            os.rename(staging, dest)
        except Exception:
            if previous is not None and previous.exists() and not dest.exists():
                os.rename(previous, dest)
            raise
        return {"result": "copied", "source": source["report"], "backup": str(saved), "dest": str(dest),
                "previous": str(previous) if previous else None}
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
