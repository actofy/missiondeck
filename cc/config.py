"""Config, secrets by name, redaction, drive check. Secret values are never logged or returned except by secret()."""
import json
import os
import re
import sqlite3
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


class MissingSecret(Exception):
    def __init__(self, name: str):
        super().__init__(f"missing secret: {name}")
        self.name = name


def _overlay(base: dict, top: dict) -> dict:
    """top's keys over base's; a dict in both is merged key by key, anything else is replaced."""
    out = dict(base)
    for k, v in top.items():
        out[k] = _overlay(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


@lru_cache(maxsize=1)
def cfg() -> dict:
    """config.yaml, loaded once. The same dict is returned every time (tests may patch it).

    Optional overlays, applied in order: gitignored `config.local.yaml` (this machine's home/drive/key
    paths), then `CC_CONFIG` when set (container sandbox/live keeps its own database, port and keys so
    it never touches the repo's data/ or .env)."""
    base = yaml.safe_load((ROOT / "config.yaml").read_text())
    local = ROOT / "config.local.yaml"
    if local.is_file():
        top = yaml.safe_load(local.read_text()) or {}
        if not isinstance(top, dict):
            raise ValueError(f"{local} is not a mapping")
        base = _overlay(base, top)
    extra = os.environ.get("CC_CONFIG")
    if not extra:
        return base
    top = yaml.safe_load(Path(extra).read_text()) or {}
    if not isinstance(top, dict):
        raise ValueError(f"CC_CONFIG {extra} is not a mapping")
    return _overlay(base, top)


MAIN = "main"  # the workspace document itself; the other parts are its helper documents (market, lanes, reels, pages, search)


def stored_docs(part: str | None = None) -> dict[tuple[str, str], dict]:
    """The newest saved version of each workspace document in the database, keyed by (app, part); {} when there is no database or table yet.
    Read-only and opened per call, so a save is seen at once by every process (cc/workspaces.py writes them)."""
    p = db_path()
    if not p.is_file():
        return {}
    try:
        with sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5) as c:
            rows = c.execute("SELECT d.app, d.part, d.body FROM workspace_doc d JOIN (SELECT app, part, MAX(version) v FROM workspace_doc"
                             + (" WHERE part=?" if part else "") + " GROUP BY app, part) n ON d.app=n.app AND d.part=n.part AND d.version=n.v",
                             (part,) if part else ()).fetchall()
    except sqlite3.Error:
        return {}
    return {(a, k): json.loads(b) for a, k, b in rows}


def file_apps() -> dict[str, dict]:
    """apps/*.yaml keyed by file stem: the seed a workspace starts from. Files with a dot in the stem (demo.pages.yaml) are helper documents."""
    return {p.stem: yaml.safe_load(p.read_text()) for p in sorted((ROOT / "apps").glob("*.yaml")) if "." not in p.stem}


def apps() -> dict[str, dict]:
    """Every workspace's settings: its saved document in the database, else its apps/<app>.yaml (a workspace not yet imported)."""
    out = file_apps()
    out.update({app: body for (app, _), body in stored_docs(MAIN).items()})
    return out


PROMPT_SPACE = "projects/{app}/command-center"  # where a workspace's prompts live unless its apps/<app>.yaml moves them
PROMPT_KEY = re.compile(r"^[a-z0-9][a-z0-9-]{1,59}$")


def prompt_name(app: str, key: str) -> str:
    """A workspace's prompt for one job, by the job's key ("reel-still"). Code names no workspace's prompt: apps/<app>.yaml may name one
    outright (`prompts: {reel-still: some/name.md}`) or move them all (`prompts: {space: some/folder}`); otherwise it is
    projects/<app>/command-center/<key>.md."""
    if not app or not PROMPT_KEY.fullmatch(key or ""):
        raise ValueError(f"a prompt needs a workspace and a key, not {app!r} and {key!r}")
    own = (apps().get(app) or {}).get("prompts") or {}
    if not isinstance(own, dict):
        raise ValueError(f"apps/{app}.yaml: prompts must be a mapping of keys to prompt names")
    return own.get(key) or f"{str(own.get('space') or PROMPT_SPACE.format(app=app)).rstrip('/')}/{key}.md"


def app_yaml_path(app: str, kind: str) -> Path:
    return ROOT / "apps" / f"{app}.{kind}.yaml"


def app_yaml(app: str, kind: str) -> dict:
    """A workspace's helper document (kind: market, lanes, reels, pages, search): the saved one in the database, else apps/<app>.<kind>.yaml.
    Read each time, no cache (a save, or a test editing the file, is seen at once). A missing one raises FileNotFoundError as before."""
    if (doc := stored_docs(kind).get((app, kind))) is not None:
        return doc
    return yaml.safe_load(app_yaml_path(app, kind).read_text())


def has_app_yaml(app: str, kind: str) -> bool:
    return (app, kind) in stored_docs(kind) or app_yaml_path(app, kind).is_file()


def store_apps() -> list[str]:
    return [app for app, spec in apps().items() if (spec or {}).get("kind") != "outreach"]


def resolve_path(raw) -> Path:
    """Expand `~` and, when the path is relative, resolve it against the repo root (not the process cwd)."""
    p = Path(str(raw)).expanduser()
    return p if p.is_absolute() else ROOT / p


def db_path() -> Path:
    p = Path(cfg()["db_path"])
    return p if p.is_absolute() else ROOT / p


def data_dir() -> Path:
    """The folder the database lives in. Every folder the app writes (handoff briefs, claims scans, worktrees) hangs off this, never off the repo
    root, so a test with a temporary database writes into its temporary folder and never into the live data (REVIEW R13)."""
    return db_path().parent


def handoffs_dir() -> Path:
    """Where coding briefs are written: under data_dir(), resolved. In a deployed release `<release>/data` is a symlink to the shared data folder,
    so a path stored or compared unresolved would name a folder that goes away with the release."""
    return (data_dir() / "handoffs").resolve()


def worktrees_dir() -> Path:
    """Where the agent's git worktrees live: under data_dir(), resolved (see handoffs_dir)."""
    return (data_dir() / "worktrees").resolve()


def examples_dir() -> Path:
    p = Path(cfg().get("examples_dir", "data/examples"))
    return p if p.is_absolute() else ROOT / p


def _resolve_path(raw: str | Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else ROOT / p


def env_file_path() -> Path:
    return _resolve_path(cfg()["env_file"])


def board_keys_path() -> Path:
    """The key file the Whiteboard writes (cc/boardkeys.py): beside the database, so every role of the app reads the same one."""
    return _resolve_path(cfg()["db_path"]).parent / "board-keys.env"


def _env_pairs() -> dict[str, str]:
    """KEY=VALUE pairs from `env_file`, then each of `extra_env_files`, then the keys saved in the app; the first file to define a name wins."""
    pairs: dict[str, str] = {}
    for raw in [cfg()["env_file"], *cfg().get("extra_env_files", []), board_keys_path()]:
        try:
            lines = _resolve_path(raw).read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                pairs.setdefault(k.strip().removeprefix("export ").strip(), v.strip().strip("'\""))
    return pairs


def _lookup(name: str) -> str | None:
    pairs = _env_pairs()
    if val := pairs.get(name):
        return val
    low = name.lower()
    for k, v in pairs.items():
        if k.lower() == low and v:
            return v
    return None


def secret(name: str) -> str:
    """Value of `name` from the env files, read at call time. Raises MissingSecret(name) (the name only)."""
    value = _lookup(name)
    if not value:
        raise MissingSecret(name)
    return value


def app_secret(app: str, name: str) -> str:
    """Resolve a trusted workspace's environment-key name; never take credentials from a card."""
    refs=(apps().get(app,{}) or {}).get("credential_keys") or {}
    key=refs.get(name,name)
    if not isinstance(key,str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",key):
        raise MissingSecret(name)
    return secret(key)


def secret_or_none(name: str) -> str | None:
    """Value of `name` from the env files, or None when unset."""
    return _lookup(name)


_TOKEN_SHAPES = re.compile(r"sk-ant-[A-Za-z0-9_\-]+|(?i:bearer)\s+[A-Za-z0-9._\-]{12,}")


_SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASS|PRIVATE|CREDENTIAL|WEBHOOK", re.I)  # PASS covers PASSWORD; a name ending in _ID is not enough


def redact(text: str) -> str:
    """Remove the value of every env variable whose NAME looks secret, and anything shaped like an API key or bearer token."""
    for name, value in _env_pairs().items():
        if len(value) >= 6 and _SECRET_NAME.search(name):
            text = text.replace(value, "[REDACTED]")
    return _TOKEN_SHAPES.sub("[REDACTED]", text)


def tick_minutes() -> int:
    """How often the timer runs a tick: config.yaml `tick_minutes` (default 15)."""
    return max(1, int(cfg().get("tick_minutes", 15)))


def drive_available() -> bool:
    """True when both the files drive and the prompts/tools folder exist. Empty settings mean "not configured"."""
    drive, tools = (cfg().get("drive_root") or "").strip(), (cfg().get("prompts_tools") or "").strip()
    if not drive or not tools:
        return False
    return resolve_path(drive).is_dir() and resolve_path(tools).is_dir()
