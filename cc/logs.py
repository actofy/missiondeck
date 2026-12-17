"""Service logs that can run for months (REVIEW R15): a time on every line, the whole traceback of a failure, rotation at 10 MB keeping 5, and a
way to clear a log. Standard library only (cc.cli imports it first)."""
import os
import re
import shutil
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

MAX_BYTES = 10 * 1024 * 1024
KEEP = 5
STAMPED = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


class Stamped:
    """A text stream that puts the UTC time at the front of every line that does not already start with one. Everything else passes through."""

    def __init__(self, stream):
        self._s, self._bol = stream, True

    def write(self, text: str) -> int:
        out = []
        for part in text.splitlines(keepends=True):
            if self._bol and part.strip() and not STAMPED.match(part):
                out.append(datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ "))
            out.append(part)
            self._bol = part.endswith("\n")
        self._s.write("".join(out))
        return len(text)

    def __getattr__(self, name):
        return getattr(self._s, name)


def stamp_streams() -> None:
    """Called once by a service command. Idempotent."""
    for name in ("stdout", "stderr"):
        s = getattr(sys, name)
        if not isinstance(s, Stamped):
            setattr(sys, name, Stamped(s))


def trace(exc: BaseException | None = None, limit: int = 4000) -> str:
    """The whole traceback of `exc` (or the one being handled), with secrets removed, never cut to just the error type."""
    from cc import config
    text = "".join(traceback.format_exception(exc)) if exc is not None else traceback.format_exc()
    return config.redact(text)[-limit:]


def rotate(path: Path, max_bytes: int = MAX_BYTES, keep: int = KEEP) -> bool:
    """If `path` is over `max_bytes`: web.log.4 -> .5 (dropped past `keep`), ..., web.log -> web.log.1, and the live file is emptied in place
    (copy then truncate), because launchd keeps writing to the same open file. Returns whether it rotated."""
    path = Path(path)
    try:
        if path.stat().st_size <= max_bytes:
            return False
    except OSError:
        return False
    path.with_name(f"{path.name}.{keep}").unlink(missing_ok=True)
    for n in range(keep - 1, 0, -1):
        src = path.with_name(f"{path.name}.{n}")
        if src.exists():
            os.replace(src, path.with_name(f"{path.name}.{n + 1}"))
    shutil.copyfile(path, path.with_name(f"{path.name}.1"))
    with path.open("r+b") as f:
        f.truncate(0)
    return True


def rotate_all(folder: Path, max_bytes: int = MAX_BYTES, keep: int = KEEP) -> list[str]:
    """Rotate every `*.log` in `folder`. Returns the names rotated."""
    folder = Path(folder)
    return [p.name for p in sorted(folder.glob("*.log")) if p.is_file() and rotate(p, max_bytes, keep)] if folder.is_dir() else []


def clear(folder: Path, name: str) -> bool:
    """Empty one log (`web.log`) in place, and its rotated copies. Only a plain `*.log` name inside `folder` is accepted."""
    folder = Path(folder)
    if not re.fullmatch(r"[\w.-]+\.log", name):
        raise ValueError("a log file name, like web.log")
    p = folder / name
    if not p.is_file():
        return False
    with p.open("r+b") as f:
        f.truncate(0)
    for n in range(1, KEEP + 1):
        p.with_name(f"{name}.{n}").unlink(missing_ok=True)
    return True
