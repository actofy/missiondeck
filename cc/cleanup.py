"""Weekly cleanup of what piles up on the disk (REVIEW R12): closed cards' worktrees, render scraps, orphan briefs and old rotated logs.

`plan` only looks. `run(apply=False)` is a dry run and says what it would remove. `run(apply=True)` removes only when a good database backup is less
than BACKUP_MAX_H hours old (a cleanup never deletes before a backup exists). Everything is under the folder the database lives in (`config.data_dir()`),
so a test with a temporary database cleans only its own temporary folder. A low-disk alarm is recorded in `cleanup.low_disk`."""
import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path

from cc import backup, config, db

BACKUP_MAX_H = 26
WORKTREE_DAYS, RENDER_DAYS, BRIEF_DAYS, LOG_DAYS = 7, 30, 7, 30
LOW_DISK_GB = 20
OPEN = ("waiting", "approved", "running", "paused", "planned", "queued")


def _newest(path: Path) -> float:
    """The newest modification time in a folder (or of a file), so a folder somebody is still writing in is never old."""
    if path.is_file():
        return path.stat().st_mtime
    newest = path.stat().st_mtime
    for dirpath, dirs, files in os.walk(path):
        for name in (*dirs, *files):
            try:
                newest = max(newest, os.lstat(os.path.join(dirpath, name)).st_mtime)
            except OSError:
                pass
    return newest


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for dirpath, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def _statuses(conn) -> dict[str, str]:
    return {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM mission")}


def plan(conn, root: Path | None = None, now: float | None = None) -> list[dict]:
    """What a cleanup would remove: [{kind, path, bytes, why}]. Reads only."""
    root, now = Path(root or config.data_dir()), now or time.time()
    status, out = _statuses(conn), []

    def old(p: Path, days: int) -> bool:
        return now - _newest(p) > days * 86400

    def add(kind: str, p: Path, why: str):
        out.append({"kind": kind, "path": str(p), "bytes": _size(p), "why": why})
    wt = root / "worktrees"
    for p in sorted(wt.iterdir()) if wt.is_dir() else []:
        if p.is_dir() and status.get(p.name) not in OPEN and old(p, WORKTREE_DAYS):
            add("worktree", p, f"card {p.name} is {status.get(p.name) or 'gone'}; untouched for {WORKTREE_DAYS}+ days")
    rd = root / "reels"
    for p in sorted(rd.iterdir()) if rd.is_dir() else []:
        if p.is_dir() and status.get(p.name) not in OPEN and old(p, RENDER_DAYS):
            add("render", p, f"renders of {status.get(p.name) or 'a card that exists nowhere'}; untouched for {RENDER_DAYS}+ days")
    hd = root / "handoffs"
    for p in sorted(hd.glob("*.md")) if hd.is_dir() else []:
        if p.stem not in status and old(p, BRIEF_DAYS):
            add("brief", p, "a brief that belongs to no card")
    ld = root / "logs"
    for p in sorted(ld.glob("*")) if ld.is_dir() else []:
        if p.is_file() and (".log." in p.name or p.suffix == ".gz") and old(p, LOG_DAYS):
            add("log", p, f"a rotated log older than {LOG_DAYS} days")
    return out


def backup_ok(conn) -> bool:
    age = backup.age_hours(conn)
    return age is not None and age < BACKUP_MAX_H


def run(conn, apply: bool = False, root: Path | None = None, now: float | None = None) -> dict:
    """{applied, would_remove, removed, bytes, refused, low_disk}. `apply=False` deletes nothing. `apply=True` with no fresh backup deletes nothing and says why."""
    root = Path(root or config.data_dir())
    items = plan(conn, root, now)
    total = sum(i["bytes"] for i in items)
    free_gb = shutil.disk_usage(root if root.exists() else root.parent).free / 1e9 if (root.exists() or root.parent.exists()) else None
    low = free_gb is not None and free_gb < LOW_DISK_GB
    db.set_setting(conn, "cleanup.low_disk", f"{free_gb:.0f} GB free" if low else "")
    out = {"applied": False, "would_remove": len(items), "removed": 0, "bytes": total, "refused": None, "low_disk": low, "items": items}
    if not apply:
        return out
    if not backup_ok(conn):
        out["refused"] = f"no database backup in the last {BACKUP_MAX_H} hours: nothing was deleted"
        return out
    removed = 0
    for i in items:
        p = Path(i["path"])
        try:
            if root.resolve() not in p.resolve().parents:  # never outside the data folder
                continue
            shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
            removed += 1
        except OSError:
            pass
    out.update(applied=True, removed=removed)
    db.set_setting(conn, "cleanup.last", json.dumps({"at": db.iso(), "removed": removed, "bytes": total}))
    return out
