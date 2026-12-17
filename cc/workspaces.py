"""Workspaces: each workspace's settings live in the database, one document per part, a new version per save.

  main     the workspace itself: name, kind, ids, product repos, prompts, credential key names, sources... (what apps/<app>.yaml held)
  market, lanes, reels, pages, search
           its helper documents (what apps/<app>.<part>.yaml held)

The newest version of each is live: config.apps() and config.app_yaml() read it before the yaml files, which are only the seed a workspace is
imported from (`import_files`, `cc workspace import`). Nothing is edited in place, so any earlier version can be brought back (`revert`).
Code never names a workspace: everything one workspace needs, it reads from here."""
import json
import re
from pathlib import Path

import yaml

from cc import config, db, identity

MAIN = config.MAIN
PARTS = (MAIN, "market", "lanes", "reels", "pages", "search")
SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MAX_BYTES = 256_000

# The Settings tabs: one per area of a workspace's settings. A tab shows some top-level keys of the main document, or a whole helper document.
# These are the engine's own setting names, the same for every workspace; main keys no tab names show under "other".
SECTIONS = [
    {"id": "basics", "label": "Basics", "part": MAIN, "keys": ["name", "kind", "themes", "seasons"], "hint": "The workspace's name, kind, themes and dated seasons."},
    {"id": "folders", "label": "Folders & sources", "part": MAIN, "keys": ["sources"], "hint": "Local folders, scripts and snapshots the collectors read. A path the engine cannot see is marked."},
    {"id": "code", "label": "Code & tracker", "part": MAIN, "keys": ["product"], "hint": "The code repositories engineering cards work in, their test commands, and the issue tracker."},
    {"id": "stores", "label": "Stores", "part": MAIN, "keys": ["ids", "competitors", "aso"], "hint": "Store and analytics ids, competitors, and the listing work."},
    {"id": "billing", "label": "Billing", "part": MAIN, "keys": ["billing"], "hint": "Where billing numbers are read from and how they are checked."},
    {"id": "answers", "label": "AI answers", "part": MAIN, "keys": ["aeo_prompt", "aeo_questions"], "hint": "The questions the AI-answer panel asks."},
    {"id": "search", "label": "Search & SEO", "part": "search", "hint": "The web site, search console and SEO settings."},
    {"id": "pages", "label": "Web pages", "part": "pages", "hint": "The pages the site builds and where they live."},
    {"id": "market", "label": "Market", "part": "market", "hint": "Market sweeps, decoding and their spend."},
    {"id": "lanes", "label": "Lanes", "part": "lanes", "hint": "The channels that run, and their settings."},
    {"id": "reels", "label": "Reels", "part": "reels", "hint": "How reels are made."},
    {"id": "prompts", "label": "Prompts", "part": MAIN, "keys": ["prompts"], "hint": "Which prompt each job uses. Empty means projects/<workspace>/command-center/<job>.md."},
    {"id": "keys", "label": "Key names", "part": MAIN, "keys": ["credential_keys"], "hint": "Which environment variable holds each key. Names only: a key itself is never stored here."},
    {"id": "other", "label": "Other", "part": MAIN, "keys": [], "hint": "Main settings no other tab shows."},
]
NAMED = {k for s in SECTIONS if s["part"] == MAIN for k in (s.get("keys") or [])}


def _part(part: str) -> str:
    if part not in PARTS:
        raise ValueError(f"A workspace has no {part!r} settings. It has: {', '.join(PARTS)}.")
    return part


def _app(app: str) -> str:
    if not SLUG.fullmatch(app or ""):
        raise ValueError("A workspace id is a short name of letters, numbers, dashes and underscores.")
    return app


def check(part: str, body) -> dict:
    """What every save goes through. The engine's own loaders check the details of each part when they read it."""
    if not isinstance(body, dict):
        raise ValueError("Settings are a mapping of names to values.")
    text = json.dumps(body, ensure_ascii=False)
    if len(text.encode()) > MAX_BYTES:
        raise ValueError(f"These settings are over {MAX_BYTES // 1000} KB.")
    if part != MAIN:
        return json.loads(text)
    name = body.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
        raise ValueError("The workspace needs a name of up to 60 characters.")
    if "kind" in body and body["kind"] not in identity.KINDS:
        raise ValueError(f"A workspace's kind is one of: {', '.join(identity.KINDS)}.")
    prompts = body.get("prompts")
    if prompts is not None and (not isinstance(prompts, dict) or not all(isinstance(v, str) and v for v in prompts.values())):
        raise ValueError("prompts maps a job's key to a prompt name.")
    keys = body.get("credential_keys")
    if keys is not None and (not isinstance(keys, dict) or not all(isinstance(v, str) and ENV_NAME.fullmatch(v) for v in keys.values())):
        raise ValueError("credential_keys maps a key's name to the name of an environment variable, never to the key itself.")
    return json.loads(text)


def _newest(conn, app: str, part: str):
    return conn.execute("SELECT * FROM workspace_doc WHERE app=? AND part=? ORDER BY version DESC LIMIT 1", (app, part)).fetchone()


def _sync_registry(conn, app: str, body: dict) -> None:
    """The registry row (app_account) follows the workspace's name and kind."""
    kind, name = identity.kind_of_spec(body), str(body.get("name") or app)
    if identity.row(conn, app):
        conn.execute("UPDATE app_account SET kind=?, name=? WHERE app_id=? AND user_id=?", (kind, name, app, identity.USER_ID))
    else:
        conn.execute("INSERT INTO app_account(app_id,user_id,kind,name,created_at) VALUES(?,?,?,?,?)", (app, identity.USER_ID, kind, name, db.iso()))


def save(conn, app: str, part: str, body, note: str = "", base: int | None = None) -> dict:
    """A new version of one of a workspace's documents. A helper document needs the workspace first. Saving what is already live changes nothing.
    `base` is the version the editor started from (0: the seed file); a save over a newer version is refused, so two editors never lose a change."""
    app, part = _app(app), _part(part)
    body = check(part, body)
    with db.tx(conn):
        if part != MAIN and not _newest(conn, app, MAIN) and app not in config.file_apps():
            raise KeyError(app)
        last = _newest(conn, app, part)
        if base is not None and base != (last["version"] if last else 0):
            raise ValueError(f"These settings changed since you opened them (now version {last['version'] if last else 0}). Load them again first.")
        if last and json.loads(last["body"]) == body:
            return doc(conn, app, part)
        version = (last["version"] if last else 0) + 1
        conn.execute("INSERT INTO workspace_doc(app,part,version,body,note,saved_at) VALUES(?,?,?,?,?,?)",
                     (app, part, version, json.dumps(body, ensure_ascii=False), (note or "").strip()[:200], db.iso()))
        if part == MAIN:
            _sync_registry(conn, app, body)
    return doc(conn, app, part)


def doc(conn, app: str, part: str) -> dict:
    """One document as it is live: saved (with its version) or, until it is imported, from its seed file. KeyError when there is neither.
    `paths` says, for every value that names a local folder or file, whether this engine can see it."""
    app, part = _app(app), _part(part)
    if row := _newest(conn, app, part):
        out = {"app": app, "part": part, "source": "saved", "version": row["version"], "saved_at": row["saved_at"], "note": row["note"] or "",
               "body": json.loads(row["body"])}
    else:
        body = config.file_apps().get(app) if part == MAIN else (_file(app, part) or None)
        if body is None:
            raise KeyError(f"{app}/{part}")
        out = {"app": app, "part": part, "source": "file", "version": 0, "saved_at": None, "note": "", "body": body}
    return {**out, "paths": paths(out["body"])}


def paths(body, at: str = "") -> list[dict]:
    """Every string that names a local folder or file (starts with / or ~/), with its place in the settings and whether it is there."""
    found: list[dict] = []
    if isinstance(body, dict):
        for k, v in body.items():
            found += paths(v, f"{at}.{k}" if at else str(k))
    elif isinstance(body, list):
        for i, v in enumerate(body):
            found += paths(v, f"{at}.{i}")
    elif isinstance(body, str) and (body.startswith("/") or body.startswith("~/")) and "\n" not in body and len(body) < 500:
        p = Path(body).expanduser()
        found.append({"at": at, "path": body, "exists": p.exists(), "kind": "folder" if p.is_dir() else "file" if p.is_file() else None})
    return found


def _file(app: str, part: str) -> dict | None:
    p = config.app_yaml_path(app, part)
    return yaml.safe_load(p.read_text()) if p.is_file() else None


def history(conn, app: str, part: str) -> list[dict]:
    rows = conn.execute("SELECT version, note, saved_at FROM workspace_doc WHERE app=? AND part=? ORDER BY version DESC", (_app(app), _part(part)))
    return [dict(r) for r in rows]


def version(conn, app: str, part: str, v: int) -> dict:
    row = conn.execute("SELECT body FROM workspace_doc WHERE app=? AND part=? AND version=?", (_app(app), _part(part), v)).fetchone()
    if not row:
        raise KeyError(f"{app}/{part} v{v}")
    return json.loads(row["body"])


def revert(conn, app: str, part: str, v: int) -> dict:
    """Bring an earlier version back, as a new version (history is never rewritten)."""
    return save(conn, app, part, version(conn, app, part, v), note=f"back to version {v}")


def listing(conn) -> list[dict]:
    """Every workspace, saved or still only a seed file, with where each of its parts lives and its version."""
    out: dict[str, dict] = {}
    for app, spec in config.file_apps().items():
        out[app] = {"app": app, "name": str((spec or {}).get("name") or app), "kind": identity.kind_of_spec(spec), "parts": {}}
        for part in PARTS:
            if part == MAIN or config.app_yaml_path(app, part).is_file():
                out[app]["parts"][part] = {"source": "file", "version": 0}
    rows = conn.execute("SELECT app, part, MAX(version) v FROM workspace_doc GROUP BY app, part").fetchall()
    for r in rows:
        w = out.setdefault(r["app"], {"app": r["app"], "name": r["app"], "kind": "store", "parts": {}})
        w["parts"][r["part"]] = {"source": "saved", "version": r["v"]}
        if r["part"] == MAIN:
            body = version(conn, r["app"], MAIN, r["v"])
            w["name"], w["kind"] = str(body.get("name") or r["app"]), identity.kind_of_spec(body)
    return sorted(out.values(), key=lambda w: w["app"])


def import_files(conn, app: str | None = None) -> list[dict]:
    """Copy seed files into the database for each part that has no saved version yet. A part already saved is left alone (the database wins).
    Safe to run again; returns what it copied."""
    made = []
    for a in ([_app(app)] if app else sorted(config.file_apps())):
        for part in PARTS:
            if _newest(conn, a, part):
                continue
            body = config.file_apps().get(a) if part == MAIN else _file(a, part)
            if body is None:
                continue
            if part == MAIN and not isinstance(body, dict):
                continue
            save(conn, a, part, body, note=f"imported from apps/{a}{'' if part == MAIN else '.' + part}.yaml")
            made.append({"app": a, "part": part})
    return made


def create(conn, app: str, body: dict, parts: dict[str, dict] | None = None) -> dict:
    """A new workspace with its first documents, in one transaction. Refuses an id that is taken (saved, seeded or registered)."""
    app = _app(app)
    if _newest(conn, app, MAIN) or app in config.file_apps() or identity.row(conn, app):
        raise ValueError(f"Workspace {app} already exists.")
    with db.tx(conn):
        save(conn, app, MAIN, body, note="created")
        for part, doc_body in (parts or {}).items():
            save(conn, app, part, doc_body, note="created")
    return doc(conn, app, MAIN)
