"""The sandbox of the coding agent, its checks and the fetcher (REVIEW R37, R38).

Three tools, all macOS `sandbox-exec` plus a stripped environment:
  - `check_cmd`   the repo's own test command, run by the worker: no network, writes only to the worktree and temp.
  - `setup_cmd`   `npm ci` / `flutter pub get`: the same, but with outbound web (the package mirrors) allowed.
The real package caches and SDKs are never writable: a job that needs flutter or npm gets APFS clones of them in a job-private temp folder (`toolchains`).
  - `claude_cmd`  the Claude Code process itself: writes only to the worktree and its throwaway home; outbound web on port 443 only.
Every profile denies reading the owner's keys and our own secrets (ssh, gh login, keychains, .env files, data/ outside the worktree).
Nothing here talks to a network or a model."""
import contextvars
import os
import pwd
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from cc import config

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
HOME_SECRETS = (".ssh", ".gnupg", ".aws", ".config/gh", ".config/git", ".netrc", ".git-credentials", ".docker", ".kube", ".npmrc", ".pypirc",
                "Library/Keychains", "Library/Cookies", "Library/Messages", "Library/Mail", "Library/Application Support/Claude",
                ".claude", ".claude.json", ".zsh_history", ".bash_history", "Documents/ops-hq")
ENV_FILE = r"(^|/)\.env($|\.[^/]+$)"            # .env, .env.local, .env.production ...
KEY_FILE = r"\.(p8|p12|keystore|jks)$"
TOKEN_FILE = r"(^|/)web\.token$"
ENV_KEEP = ("LANG", "LC_ALL", "TERM", "TZ", "USER", "LOGNAME", "SHELL")
SAFE_VARS = {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "CI": "1", "NO_COLOR": "1",
             "DISABLE_AUTOUPDATER": "1", "DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1", "NPM_CONFIG_UPDATE_NOTIFIER": "false", "NPM_CONFIG_FUND": "false",
             "NPM_CONFIG_AUDIT": "false", "PUB_ENVIRONMENT": "command_center", "FLUTTER_SUPPRESS_ANALYTICS": "true", "PYTHONDONTWRITEBYTECODE": "1"}
# Folders a sandboxed process may still read under the home and /Volumes (reads there are denied by default). Evidence, 12-06: the claude CLI is
# ~/.local/bin/claude -> ~/.local/share/claude/versions/<v>; node/npm come from nvm; flutter/dart live in /opt/homebrew (outside the home) and need
# ~/.pub-cache and ~/.config/flutter. Never add ~/Documents, ~/Desktop, ~/Library as a whole, ~/.ssh, ~/.config/gh, the data folder or the files drive.
DEFAULT_READ_OK = ("~/.local/share/claude", "~/.local/bin/claude", "~/.nvm/versions/node", "~/.pub-cache", "~/.npm", "~/.cache", "~/.gradle",
                   "~/Library/Caches/pip", "~/.config/flutter", "~/.dart", "~/.dart-tool")
CLONE_TIMEOUT = 600


class CloneFailed(RuntimeError):
    """A per-job toolchain clone could not be made. The job stops; it never falls back to the real caches."""


class Unavailable(RuntimeError):
    """The sandbox cannot be used on this machine (no sandbox-exec, or it refuses to start). Callers stop and say so; they never run unsandboxed."""


def available() -> bool:
    return os.path.exists(SANDBOX_EXEC)


def _q(path: str | Path) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _real(path: str | Path) -> str:
    """A path as the kernel sees it (/tmp is /private/tmp; sandbox rules match the real path)."""
    try:
        return os.path.realpath(os.path.expanduser(str(path)))
    except OSError:
        return str(path)


def real_home() -> str:
    """The real home folder of the user (HOME inside a run is a throwaway)."""
    return _real(pwd.getpwuid(os.getuid()).pw_dir)


EXTRA_READ_OK: list[str] = []  # empty in production; the test suite adds its own interpreter folder (the venv lives under ~/Documents)


def read_ok() -> list[str]:
    return [_real(p) for p in [*((config.cfg().get("agent") or {}).get("read_ok") or DEFAULT_READ_OK), *EXTRA_READ_OK]]


def secret_paths() -> list[str]:
    """Folders and files no sandboxed process may read: the owner's keys, our env files and data folder, the ops-hq keystore."""
    home = Path.home()
    out = [_real(home / p) for p in HOME_SECRETS]
    out.append(_real(config.ROOT / "data"))
    out += [_real(p) for p in [(config.cfg().get("stores") or {}).get("ops_env") or "", *((config.cfg().get("agent") or {}).get("deny_read") or [])] if p]
    out += [_real(config.env_file_path())]
    return [p for p in dict.fromkeys(out) if p and p != "/"]


def profile(worktree: str | Path, *, net: str = "none", writable: list | None = None, readable: list | None = None, deny_read: list | None = None,
            ports: tuple = (443,)) -> str:
    """The SBPL text. Later rules win, so: allow everything, deny network and writes, then allow back the few places, then deny reads of secrets and of
    the whole real home and /Volumes, and allow back what the job needs to read (worktree, throwaway home, extra folders, `agent.read_ok` toolchains).
    The .env/key/token regex deny is last and wins everywhere.
    net: "none" (nothing, not even loopback), or "web" (outbound TCP to `ports`, DNS)."""
    wt = _real(worktree)
    tmp = _real(tempfile.gettempdir())
    lines = ["(version 1)", "(allow default)", "(deny network*)"]
    if net == "web":
        lines.append("(allow network-outbound (literal \"/private/var/run/mDNSResponder\"))")
        lines += [f'(allow network-outbound (remote tcp "*:{int(p)}"))' for p in ports]
        lines.append("(allow network-outbound (remote udp \"*:53\"))")
    write_ok = [wt, tmp, "/private/var/folders", "/private/tmp", *[_real(w) for w in (writable or [])], *[_real(w) for w in (active_writable())]]
    lines.append("(deny file-write*)")
    lines.append("(allow file-write* " + " ".join(f"(subpath {_q(p)})" for p in dict.fromkeys(write_ok)) + ")")
    lines.append('(allow file-write* (literal "/dev/null") (literal "/dev/tty") (literal "/dev/dtracehelper") (regex #"^/dev/fd/"))')
    deny = [_real(p) for p in (deny_read if deny_read is not None else secret_paths())]
    if deny:
        lines.append("(deny file-read* " + " ".join(f"(subpath {_q(p)})" for p in deny) + ")")
    # reads are deny-by-default under the real home and the business drive; only the job's own places and the toolchains come back
    lines.append("(deny file-read* " + " ".join(f"(subpath {_q(p)})" for p in (real_home(), "/Volumes")) + ")")
    allow_back = [wt, *[_real(w) for w in (writable or [])], *[_real(w) for w in active_writable()], *[_real(r) for r in (readable or [])], *read_ok()]
    lines.append("(allow file-read* " + " ".join(f"(subpath {_q(p)})" for p in allow_back) + ")")
    # tools resolve their working folder (realpath, getcwd), which stats every parent: metadata only (no content, no listing) for those parents
    parents = sorted({str(a) for p in allow_back for a in Path(p).parents if str(a).startswith((real_home(), "/Volumes")) and str(a) not in ("/", "/Volumes")})
    if parents:
        lines.append("(allow file-read-metadata " + " ".join(f"(literal {_q(p)})" for p in parents) + ")")
    lines.append(f'(deny file-read* (regex #"{ENV_FILE}") (regex #"{KEY_FILE}") (regex #"{TOKEN_FILE}"))')  # last: these win everywhere, the worktree too
    return "\n".join(x for x in lines if x)


def wrap(cmd: list[str], worktree: str | Path, **kw) -> list[str]:
    if not available():
        raise Unavailable("sandbox-exec is not available on this machine, so nothing was run")
    return [SANDBOX_EXEC, "-p", profile(worktree, **kw), *cmd]


def throwaway_home() -> Path:
    home = Path(tempfile.mkdtemp(prefix="cc-home-"))
    (home / "tmp").mkdir()
    return home


@contextmanager
def home():
    path = throwaway_home()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def tool_path() -> str:
    from cc import connections
    base = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    return os.pathsep.join(dict.fromkeys([*os.environ.get("PATH", "").split(os.pathsep), *connections.tool_dirs(), *base]))


def clean_env(home_dir: str | Path, *, extra: dict | None = None, cache_env: bool = True) -> dict:
    """A stripped environment (`cache_env` is kept for old callers and does nothing: the real caches are never named; a job's clones come in through `ACTIVE`): PATH, a throwaway HOME and TMPDIR, locale, and a few safe switches. No SSH_AUTH_SOCK, no key, token, secret or
    password variable. `agent.env_pass` (a list of names, for tests) may pass more through. `extra` is added last."""
    env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
    env |= {"PATH": tool_path(), "HOME": str(home_dir), "TMPDIR": str(Path(home_dir) / "tmp"), **SAFE_VARS}
    for name in (config.cfg().get("agent") or {}).get("env_pass") or []:
        if name in os.environ:
            env[name] = os.environ[name]
    if cache_env and (tc := ACTIVE.get()):
        env.update(tc.env())
    env.update(extra or {})
    bad = [k for k in env if k == "SSH_AUTH_SOCK" or (config._SECRET_NAME.search(k) and k not in (extra or {}) and k not in ((config.cfg().get("agent") or {}).get("env_pass") or []))]
    for k in bad:
        env.pop(k, None)
    return env


def git_common_dir(path: str | Path) -> str | None:
    """The git common dir of the repo `path` belongs to (a linked worktree's `.git` file points there), resolved; None when it is not a repo or git fails."""
    try:
        r = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=path, capture_output=True, text=True, timeout=15,
                           env={**os.environ, "PATH": tool_path(), "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, subprocess.SubprocessError):
        return None
    out = r.stdout.strip()
    return _real(out) if r.returncode == 0 and out.startswith("/") else None


def git_readable(worktree: str | Path) -> list[str]:
    """The folders git needs to READ in a linked worktree: the repo's git common dir (never writable)."""
    d = git_common_dir(worktree)
    return [d] if d else []


# ---- toolchains per job -----------------------------------------------------------------------------------------------------

class Toolchain:
    """APFS clones (`cp -cR`) of what one job's checks need, in a job-private temp folder. Writable for that job only; deleted when it ends."""

    def __init__(self, root: Path):
        self.root, self.path_dirs, self.vars = root, [], {}

    def writable(self) -> list[str]:
        return [_real(self.root)]

    def env(self) -> dict:
        out = dict(self.vars)
        if self.path_dirs:
            out["PATH"] = os.pathsep.join([*self.path_dirs, tool_path()])
        return out


ACTIVE: contextvars.ContextVar = contextvars.ContextVar("cc_toolchain", default=None)


def active_writable() -> list[str]:
    tc = ACTIVE.get()
    return tc.writable() if tc else []


def _clone(src: str | Path, dst: Path) -> None:
    try:
        r = subprocess.run(["cp", "-cR", str(src), str(dst)], capture_output=True, text=True, timeout=CLONE_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as e:
        raise CloneFailed(f"could not copy {src}: {config.redact(str(e))[:200]}") from e
    if r.returncode:
        raise CloneFailed(f"could not copy {src}: {config.redact((r.stderr or r.stdout).strip()[-200:])}")


def flutter_sdk() -> Path | None:
    """The Flutter SDK folder that `flutter` resolves to on the tool path (bin/flutter's real parent's parent)."""
    found = shutil.which("flutter", path=tool_path())
    return Path(os.path.realpath(found)).parent.parent if found else None


@contextmanager
def toolchains(test_cmd: str):
    """Clone what `test_cmd` needs (flutter: the SDK folder and ~/.pub-cache; npm: ~/.npm) into a job-private folder, point PATH, FLUTTER_ROOT, PUB_CACHE
    and npm_config_cache at the clones for every sandboxed run in this context, and delete them at the end. Raises CloneFailed; never falls back to the
    real caches. A command that needs neither gets no clones."""
    want_flutter, want_npm = "flutter" in (test_cmd or ""), "npm" in (test_cmd or "")
    if not (want_flutter or want_npm):
        yield None
        return
    root = Path(tempfile.mkdtemp(prefix="cc-toolchain-"))
    token = None
    try:
        tc = Toolchain(root)
        if want_flutter:
            sdk = flutter_sdk()
            if not sdk or not (sdk / "bin" / "flutter").exists():
                raise CloneFailed("the Flutter SDK was not found, so its job copy could not be made")
            _clone(sdk, root / "flutter")
            _clone(Path("~/.pub-cache").expanduser(), root / "pub-cache") if Path("~/.pub-cache").expanduser().exists() else (root / "pub-cache").mkdir()
            tc.path_dirs.append(str(_real(root / "flutter" / "bin")))
            tc.vars |= {"FLUTTER_ROOT": _real(root / "flutter"), "PUB_CACHE": _real(root / "pub-cache")}
        if want_npm:
            npm = Path("~/.npm").expanduser()
            _clone(npm, root / "npm") if npm.exists() else (root / "npm").mkdir()
            tc.vars["npm_config_cache"] = _real(root / "npm")
        token = ACTIVE.set(tc)
        yield tc
    finally:
        if token is not None:
            ACTIVE.reset(token)
        shutil.rmtree(root, ignore_errors=True)


def run_checked(cmd: str | list[str], worktree: Path, *, timeout: int, net: str = "none", shell: bool = False, readable: list | None = None):
    """Run `cmd` (a shell line when `shell`) inside the sandbox in `worktree`, with a throwaway home. Returns the CompletedProcess.
    Raises subprocess.TimeoutExpired, or Unavailable."""
    argv = ["/bin/sh", "-c", cmd] if shell else list(cmd)
    with home() as h:
        return subprocess.run(wrap(argv, worktree, net=net, readable=[*(readable or []), *git_readable(worktree)]), cwd=worktree, capture_output=True, text=True, timeout=timeout,
                              env=clean_env(h))
