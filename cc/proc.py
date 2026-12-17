"""Run one command and return its result. Text mode, redacted failure messages, a timeout when the caller gives one."""
import re
import subprocess
from pathlib import Path

from cc import config


def run(cmd: list[str], cwd: Path | str | None = None, *, timeout: float | None = None, env: dict | None = None,
        input: str | None = None, check: bool = True, hide_urls: bool = False) -> subprocess.CompletedProcess:
    """The finished process (stdout and stderr captured as text). With `check` (the default) a failing command raises RuntimeError with the
    command's first words, its exit code and the redacted tail of its output (links hidden); a hung one is killed and raises RuntimeError too,
    whatever `check` says. `hide_urls` replaces links in that tail with <url> (collect.py did). `cmd` is a list: nothing goes through a shell."""
    name = " ".join(str(c) for c in cmd[:3])
    try:
        r = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, timeout=timeout, env=env, input=input)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{name} timed out after {timeout:g} s") from None
    if check and r.returncode:
        tail = (r.stderr or r.stdout or "").strip()[-400:]
        if hide_urls:
            tail = re.sub(r"https?://\S+", "<url>", tail)
        raise RuntimeError(config.redact(f"{name} failed (exit {r.returncode}): {tail}"))
    return r
