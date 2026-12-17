"""PATH for every service and every subprocess (REVIEW R9). launchd starts a service with `/usr/bin:/bin:/usr/sbin:/sbin`, where ffmpeg, node, gh,
flutter and claude are not found. `ensure()` runs first in every `cc` command, so the service and every child it starts find them. Standard library only."""
import os
import re
from pathlib import Path

TOOL_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local" / "bin"))
SYSTEM = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")


def nvm_bin() -> str | None:
    """The bin folder of the newest Node under ~/.nvm/versions/node (by version number), or None."""
    def key(d: Path):
        return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", d.name.lstrip("v")))
    found = [d for d in (Path.home() / ".nvm" / "versions" / "node").glob("*") if (d / "bin").is_dir()]
    return str(max(found, key=key) / "bin") if found else None


def wanted(tool_dirs=None) -> list[str]:
    """The folders a tool may live in, node first, then Homebrew, then the system's own."""
    dirs = [*([d] if (d := nvm_bin()) else []), *(TOOL_DIRS if tool_dirs is None else tool_dirs), *SYSTEM]
    return [d for d in dict.fromkeys(dirs) if Path(d).is_dir()]


def ensure(environ=None) -> str:
    """Put those folders on PATH (the ones it already has keep their place, after them). Returns the new PATH."""
    env = os.environ if environ is None else environ
    have = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    env["PATH"] = os.pathsep.join(dict.fromkeys([*wanted(), *have]))
    return env["PATH"]
