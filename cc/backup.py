"""Backups of the live database: SQLite's own backup API, then an integrity check, into each folder in config `backup.dirs`, keeping the newest N.
`cc backup now` runs it; the daily schedule entry `backup.daily` runs it from the tick. Records `backup.last_at` (when at least one copy was made and
checked) and `backup.last_error` (empty when every folder worked)."""
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from cc import config, db

DEFAULT_DIRS: tuple[str, ...] = ()  # no folder is named in code: config.yaml backup.dirs lists them (none listed: no backup is kept)
DEFAULT_KEEP = 14
DEFAULT_COPY_TIMEOUT_S = 60
COPIER = "/bin/cp"  # tests may point this at a fake that hangs
ICLOUD = Path("~/Library/Mobile Documents").expanduser()
NAME = re.compile(r"^cc-\d{4}-\d{2}-\d{2}T\d{4}Z(-[\w.]+)?\.sqlite$")


def settings() -> dict:
    c = config.cfg().get("backup") or {}
    return {"dirs": [Path(str(d)).expanduser() for d in c.get("dirs", DEFAULT_DIRS)], "keep": int(c.get("keep", DEFAULT_KEEP)),
            "hour": int(c.get("hour", 3)), "copy_timeout_s": float(c.get("copy_timeout_s", DEFAULT_COPY_TIMEOUT_S))}


def stamp(now: datetime | None = None) -> str:
    return (now or db.utcnow()).strftime("%Y-%m-%dT%H%MZ")


def copy_db(source: sqlite3.Connection | str | Path, dest: Path) -> Path:
    """Write a consistent copy of the database to `dest` with the backup API (safe while the services write), and check it. The file appears under
    `dest` only when the check says ok. Raises RuntimeError when it does not."""
    dest = Path(dest)
    tmp = dest.with_name(dest.name + ".part")
    tmp.unlink(missing_ok=True)
    src = source if isinstance(source, sqlite3.Connection) else sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    out = sqlite3.connect(tmp)
    try:
        src.backup(out)
        verdict = out.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        out.close()
        if src is not source:
            src.close()
    if verdict != "ok":
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"integrity check failed: {verdict[:120]}")
    tmp.replace(dest)
    return dest


def prune(folder: Path, keep: int) -> list[Path]:
    """Delete all but the newest `keep` backups (by name, which sorts by time) in `folder`. Only files this module names are touched."""
    files = sorted((p for p in folder.iterdir() if NAME.match(p.name)), key=lambda p: p.name)
    old = files[:-keep] if keep > 0 else []
    for p in old:
        p.unlink(missing_ok=True)
    return old


def to_folder(source, folder: Path, keep: int, now: datetime | None = None, tag: str = "") -> Path:
    folder = Path(folder)
    if not folder.parent.is_dir():
        raise RuntimeError(f"{folder.parent} is not there (drive not mounted?)")
    folder.mkdir(exist_ok=True)  # one level only: never create a mount point's path by accident
    path = copy_db(source, folder / f"cc-{stamp(now)}{'-' + tag if tag else ''}.sqlite")
    prune(folder, keep)
    return path


def is_icloud(folder: Path) -> bool:
    p = os.path.abspath(str(Path(folder).expanduser()))
    return p == str(ICLOUD) or p.startswith(str(ICLOUD) + os.sep)


def _child(argv: list[str], timeout: float) -> tuple[bool, str]:
    """Run argv in its own process group. Returns (finished_in_time, stderr). On timeout the whole group is killed and not waited on for long."""
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True, text=True)
    try:
        _, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            p.communicate(timeout=2)
        except Exception:  # noqa: BLE001 - a process stuck in the kernel may not die; never wait on it
            pass
        return False, ""
    if p.returncode != 0:
        raise RuntimeError((err or f"exit {p.returncode}").strip()[:160])
    return True, err


_PUT = 'set -e; [ -d "$(dirname "$2")" ] || { echo "$(dirname "$2") is not there" >&2; exit 3; }; [ -d "$2" ] || mkdir "$2"; "$3" "$1" "$2/$4.part"; mv -f "$2/$4.part" "$2/$4"'
_PRUNE = ("import re,sys,os\nd,keep,pat=sys.argv[1],int(sys.argv[2]),re.compile(sys.argv[3])\n"
          "f=sorted(n for n in os.listdir(d) if pat.match(n))\n"
          "[os.unlink(os.path.join(d,n)) for n in (f[:-keep] if keep>0 else [])]\n")


def put_in_folder(file: Path, folder: Path, keep: int, timeout: float) -> Path:
    """Copy a finished backup into `folder` through child processes that are killed after `timeout` seconds, so a folder that never answers
    (iCloud Drive under launchd) cannot hold the caller. Raises RuntimeError with a plain reason."""
    folder = Path(folder)
    label = "iCloud Drive" if is_icloud(folder) else str(folder)
    why = f"{label} did not answer within {timeout:g} s" + (" (under launchd macOS may need Python allowed to reach iCloud Drive)" if is_icloud(folder) else "")
    dest = folder / file.name
    done, _ = _child(["/bin/sh", "-c", _PUT, "sh", str(file), str(folder), COPIER, file.name], timeout)
    if not done:
        _child_quiet(["/bin/rm", "-f", f"{dest}.part"], 5)  # best effort
        raise RuntimeError(why)
    try:
        _child([sys.executable, "-I", "-c", _PRUNE, str(folder), str(keep), NAME.pattern], timeout)  # a slow prune is skipped, the copy stands
    except RuntimeError:
        pass
    return dest


def _child_quiet(argv: list[str], timeout: float) -> None:
    try:
        _child(argv, timeout)
    except Exception:  # noqa: BLE001
        pass


def run(conn: sqlite3.Connection | None = None, now: datetime | None = None) -> dict:
    """Back up into every configured folder. The SQLite backup is made only in the first local folder (not iCloud Drive); every other folder gets
    the finished file through a child `cp` with a timeout (`backup.copy_timeout_s`, default 60), so a tick never blocks on a folder. With no local
    folder the backup is made in a scratch folder and copied the same way. Each folder is tried on its own. Returns {ok: [paths], failed:
    {folder: reason}} and records the settings. Never raises for a folder failure."""
    own = conn is None
    conn = conn or db.connect()
    scratch = None
    try:
        s = settings()
        ok, failed = [], {}
        local = next((d for d in s["dirs"] if not is_icloud(d)), None)
        made = None
        if local is not None:
            try:
                made = to_folder(conn, local, s["keep"], now)
                ok.append(str(made))
            except Exception as e:  # noqa: BLE001 - one bad folder must not stop the others
                failed[str(local)] = config.redact(f"{type(e).__name__}: {e}")[:200]
        if made is None:  # no local folder, or it failed: still produce one finished file for the others
            try:
                scratch = Path(tempfile.mkdtemp(prefix="cc-backup-"))
                made = copy_db(conn, scratch / f"cc-{stamp(now)}.sqlite")
            except Exception as e:  # noqa: BLE001
                failed["(scratch copy)"] = config.redact(f"{type(e).__name__}: {e}")[:200]
        for folder in s["dirs"]:
            if folder == local or made is None:
                continue
            try:
                ok.append(str(put_in_folder(made, folder, s["keep"], s["copy_timeout_s"])))
            except Exception as e:  # noqa: BLE001
                failed[str(folder)] = config.redact(f"{type(e).__name__}: {e}")[:200]
        if ok:
            db.set_setting(conn, "backup.last_at", db.iso(now))
        db.set_setting(conn, "backup.last_error", json.dumps(failed) if failed else "")
        db.set_setting(conn, "backup.last_detail", json.dumps({"at": db.iso(now), "ok": ok, "failed": failed}))
        return {"ok": ok, "failed": failed}
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)
        if own:
            conn.close()


def age_hours(conn, now: datetime | None = None) -> float | None:
    """Hours since the last good backup, or None when there never was one."""
    last = db.get_setting(conn, "backup.last_at")
    if not last:
        return None
    return ((now or db.utcnow()) - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() / 3600
