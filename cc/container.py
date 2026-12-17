"""What the app's container mounts from this computer. No folder is named here: every one comes from the settings.

The user's settings (config.yaml, laid over by the container's own YAML): the files folder (`drive_root`, `prompts_tools`), the key folders
(`stores.key_dirs`), the backup folders (`backup.dirs`, written to), the env files, every `*_PATH` the env files hold (key files; a sign-in token's
folder is written to) and the folders the sign-in tokens live in by default. Each workspace's settings (its saved documents, else apps/*.yaml):
every folder or file they name.

A path is mounted at the place it has on this computer, so a path in the settings or in the database means the same file inside the container.
`~` is this computer's home: ops/container/live.sh runs the container with HOME set to it (an empty folder in memory, with the mounts laid in it),
so `~/...` resolves the same inside and out. A relative path is the repo's: it is mounted under /app, where the code is.

`cc container mounts` prints one line per mount; live.sh runs it inside the container (HOME and CC_HOST_ROOT set to this computer's), keeps the
lines whose path exists here and writes the compose file that mounts them. Standard library and cc only."""
import os
from pathlib import Path, PurePosixPath

from cc import config

APP_ROOT = PurePosixPath("/app")  # where the repo is mounted inside the container (ops/container/compose.yaml)
# Folders the container owns or the system needs: a setting that points into one is never mounted over it.
RESERVED = tuple(PurePosixPath(p) for p in ("/app", "/data", "/tmp", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/var", "/proc", "/sys",
                                              "/dev", "/run", "/root", "/opt", "/srv", "/boot", "/home", "/mnt", "/media", "/private"))
MIN_PARTS = 3  # "/", then two names at least ("/Volumes/Drive", "/Users/me"): a bare top folder is never mounted
# Folders a cloud service keeps in sync (iCloud Drive, and the File Provider folders of Dropbox, Google Drive, OneDrive): macOS asks before Docker may
# read one, and while a file there is fetched Docker's file sharing stalls for every container. Never mounted; a backup goes to a local folder.
CLOUD_SYNCED = ("~/Library/Mobile Documents", "~/Library/CloudStorage")


def _home() -> PurePosixPath:
    return PurePosixPath(os.path.expanduser("~"))


def _host_root() -> PurePosixPath | None:
    raw = os.environ.get("CC_HOST_ROOT")
    return PurePosixPath(raw) if raw and raw.startswith("/") else None


def _under(p: PurePosixPath, top: PurePosixPath) -> bool:
    return p == top or top in p.parents


def _place(raw, why: str, write: bool, out: list[dict], skipped: list[dict]) -> None:
    """One wanted path: `~` expanded to this computer's home, a relative one taken as the repo's. Checked, then added to `out` or `skipped`."""
    s = str(raw or "").strip()
    if not s or "\n" in s or "\t" in s:
        return
    if s.startswith("~/"):
        s = str(_home()) + s[1:]
    target = None
    if not s.startswith("/"):  # the repo's own file (".env", "keys/x.p8"): this computer's repo, mounted under /app
        root = _host_root()
        if root is None or s.startswith(".."):
            skipped.append({"path": s, "why": why, "reason": "relative, and the repo's folder on this computer is not known"})
            return
        target, s = APP_ROOT / s, str(root / s)
    p = PurePosixPath(os.path.normpath(s))
    home = _home()
    if target is None:
        if any(_under(p, r) for r in RESERVED) or len(p.parts) < MIN_PARTS:
            skipped.append({"path": str(p), "why": why, "reason": "a system or container folder"})
            return
        if _under(home, p):
            skipped.append({"path": str(p), "why": why, "reason": "the whole home folder (or above it) is never mounted"})
            return
        if any(_under(p, PurePosixPath(str(home) + c[1:])) for c in CLOUD_SYNCED):
            skipped.append({"path": str(p), "why": why, "reason": "a cloud-synced folder (iCloud Drive, CloudStorage): Docker's file sharing stalls on it"})
            return
    out.append({"path": str(p), "target": str(target or p), "write": write, "why": why})


def _env_paths(out: list[dict], skipped: list[dict]) -> None:
    """Every `*_PATH` in the env files (a path, never a secret value). A sign-in token's folder is written to when the token refreshes."""
    for name, value in config._env_pairs().items():
        if not name.upper().endswith("_PATH") or not value:
            continue
        if "TOKEN" in name.upper():
            p = value if value.startswith(("/", "~/")) else None
            _place(str(Path(p).parent) if p else value, f".env {name} (its folder)", True, out, skipped)
        elif value.startswith(("/", "~/")):
            _place(value, f".env {name}", False, out, skipped)
        else:  # relative: looked for in the repo, then in each key folder (cc/stores.py); the key folders are mounted on their own
            _place(value, f".env {name}", False, out, skipped)


def _token_dirs(out: list[dict], skipped: list[dict]) -> None:
    """The folders the sign-in tokens are kept in when the env files name none (each module's own default), written to on a refresh."""
    from cc import console, gmail, youtube
    for name, mod in (("YouTube", youtube), ("Search Console", console), ("Gmail", gmail)):
        _place(str(mod.token_path().parent), f"{name} sign-in token folder", True, out, skipped)


def workspace_docs() -> dict[tuple[str, str], object]:
    """Every workspace document by (app, part): the saved one in the database, else its apps/*.yaml file."""
    import yaml
    docs: dict[tuple[str, str], object] = {(app, config.MAIN): body for app, body in config.file_apps().items()}
    for p in sorted((config.ROOT / "apps").glob("*.*.yaml")):
        app, part = p.stem.split(".", 1)
        try:
            docs[(app, part)] = yaml.safe_load(p.read_text())
        except (OSError, yaml.YAMLError):
            continue
    docs.update(config.stored_docs())
    return docs


def _workspace_paths(out: list[dict], skipped: list[dict]) -> None:
    """Every folder or file a workspace's settings name (cc/workspaces.paths)."""
    from cc import workspaces
    for (app, part), body in sorted(workspace_docs().items()):
        for hit in workspaces.paths(body):
            _place(hit["path"], f"workspace {app} {part}: {hit['at']}", False, out, skipped)


def _booking_dirs(out: list[dict], skipped: list[dict]) -> None:
    """Each workspace's posting folder, read-write: booking (cc/reels.py plan_slot, commit) writes the week's slate, the posts' files and the
    scheduler's receipts under the reels settings' store_root/week_dir, and nowhere else on the drive."""
    for (app, part), body in sorted(workspace_docs().items()):
        if part == "reels" and isinstance(body, dict) and body.get("store_root") and body.get("week_dir"):
            _place(str(PurePosixPath(body["store_root"]) / body["week_dir"]), f"workspace {app} reels: booking (store_root/week_dir)", True, out, skipped)


def _collapse(items: list[dict]) -> list[dict]:
    """One mount per target: the same path asked twice is written to if either asks; a path inside a folder already mounted is dropped
    unless it needs writing and that folder is read-only."""
    by: dict[str, dict] = {}
    for it in items:
        have = by.get(it["target"])
        by[it["target"]] = it if have is None else {**have, "write": have["write"] or it["write"],
                                                    "why": have["why"] if it["why"] in have["why"].split("; ") else f"{have['why']}; {it['why']}"}
    kept: list[dict] = []
    for it in sorted(by.values(), key=lambda m: (len(PurePosixPath(m["target"]).parts), m["target"])):
        t = PurePosixPath(it["target"])
        cover = [k for k in kept if PurePosixPath(k["target"]) in t.parents]
        if cover and (it["write"] <= max(k["write"] for k in cover)):
            continue
        kept.append(it)
    return kept


def mounts() -> dict:
    """{"mounts": [{path, target, write, why}], "skipped": [{path, why, reason}]}: what the container mounts from this computer and why."""
    c = config.cfg()
    out: list[dict] = []
    skipped: list[dict] = []
    _place(c.get("drive_root"), "drive_root (the files folder)", False, out, skipped)
    _place(c.get("prompts_tools"), "prompts_tools", False, out, skipped)
    for d in (c.get("stores") or {}).get("key_dirs") or []:
        _place(d, "stores.key_dirs (key files)", False, out, skipped)
    for d in (c.get("backup") or {}).get("dirs") or []:
        _place(d, "backup.dirs (database backups)", True, out, skipped)
    for f in [c.get("env_file"), *(c.get("extra_env_files") or [])]:
        if f:
            _place(f, "env file (keys by name)", False, out, skipped)
    _env_paths(out, skipped)
    _token_dirs(out, skipped)
    _workspace_paths(out, skipped)
    _booking_dirs(out, skipped)
    _cpp_paths(c, out, skipped)
    return {"mounts": _collapse(out), "skipped": skipped}


def _cpp_paths(cfg: dict, out: list[dict], skipped: list[dict]) -> None:
    """Demo design sources, read-only. The studio database lives in the container volume (`cpp.data_dir`), so it is not a host mount."""
    cpp = cfg.get("cpp") or {}
    if not isinstance(cpp, dict):
        return
    for key, why in (("source_root", "cpp.source_root (Demo design sources)"),
                     ("catalog", "cpp.catalog (V1 and V2 book titles)"),
                     ("manager_data", "cpp.manager_data (CPP Studio source database)")):
        if cpp.get(key):
            _place(cpp[key], why, False, out, skipped)


def lines(found: dict) -> str:
    """`ro|rw <TAB> path on this computer <TAB> path in the container <TAB> why`, one mount a line, then `skip <TAB> path <TAB> - <TAB> reason`."""
    rows = [f"{'rw' if m['write'] else 'ro'}\t{m['path']}\t{m['target']}\t{m['why']}" for m in found["mounts"]]
    rows += [f"skip\t{s['path']}\t-\t{s['why']}: {s['reason']}" for s in found["skipped"]]
    return "\n".join(rows)
