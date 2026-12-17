"""Create an app in one transaction: a registry row for user `me`, and its settings saved in the database (cc/workspaces.py).

Two kinds. `store` is an iOS and Google app. `outreach` is a series run from the Queue. Demo is seeded as a store app."""
import re

from cc import config, db, identity

SLUG = re.compile(r"[a-z0-9_-]{1,32}")


def seed(conn) -> int:
    """Register every app yaml that has no dot in its name. Safe to run again: the yaml's name and kind win, the created date stays."""
    now, n = db.iso(), 0
    for app_id, spec in config.apps().items():
        if "." in app_id or not isinstance(spec, dict):
            continue
        kind, name = identity.kind_of_spec(spec), str(spec.get("name") or app_id)
        if identity.row(conn, app_id):
            conn.execute("UPDATE app_account SET kind=?, name=? WHERE app_id=? AND user_id=?", (kind, name, app_id, identity.USER_ID))
            continue
        conn.execute("INSERT INTO app_account(app_id,user_id,kind,name,created_at) VALUES(?,?,?,?,?)", (app_id, identity.USER_ID, kind, name, now))
        n += 1
    return n


def _store_yaml(name: str, *, posthog_project: str = "", app_store_id: str = "", repo_path: str = "", linear_project: str = "") -> dict:
    doc: dict = {
        "name": name, "kind": "store", "themes": [], "lanes": [], "ids": {},
        "product": {
            "repos": {"app": {"label": f"{name} App", "path": repo_path or str(config.ROOT), "test_cmd": "pytest -q", "default_branch": "main"}},
            "linear": {"project": linear_project or name, "state": "In Progress"},
        },
    }
    if posthog_project.isdigit():
        doc["ids"]["posthog_project"] = int(posthog_project)
    if app_store_id:
        doc["ids"]["app_store_id"] = app_store_id
    return doc


def create_app(conn, *, name: str, slug: str, kind: str, user_id: str = identity.USER_ID, posthog_project: str = "",
               app_store_id: str = "", repo_path: str = "", linear_project: str = "") -> dict:
    """A new workspace, saved in the database (cc/workspaces.py) with its registry row, in one transaction. No file is written."""
    from cc import workspaces
    slug, name = (slug or "").strip().lower(), (name or "").strip()
    if user_id != identity.USER_ID:
        raise ValueError("The only user is me.")
    if kind not in identity.KINDS:
        raise ValueError("An app is either an iOS and Google app or an outreach app.")
    if not SLUG.fullmatch(slug) or "." in slug:
        raise ValueError("Use a short name of letters, numbers and dashes.")
    if not name:
        raise ValueError("The app needs a name.")
    if kind == "outreach":
        workspaces.create(conn, slug, {"name": name, "kind": "outreach", "themes": [], "lanes": []})
    else:
        body = _store_yaml(name, posthog_project=posthog_project, app_store_id=app_store_id, repo_path=repo_path, linear_project=linear_project)
        workspaces.create(conn, slug, body, {"lanes": {"active": []}})
    return {"ok": True, "app_id": slug, "user_id": user_id, "kind": kind, "name": name}
