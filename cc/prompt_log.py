"""Receipts for completed, named model calls. Opening a receipt never re-runs the prompt."""
import hashlib
import logging
import sqlite3
from urllib.parse import quote, urlencode

from cc import config, db


def console_links(name, source, version, trace=None):
    """Links to the local project's real version and trace, when those references exist."""
    cfg = config.cfg()
    base, project = cfg.get("langfuse_ui_url"), cfg.get("langfuse_project_id")
    if not base or not project:
        return {}
    root = base.rstrip("/") + "/project/" + quote(project, safe="")
    links = {}
    if source == "Langfuse" and version is not None:
        links["version_url"] = root + "/prompts/prompt-detail?" + urlencode({"promptName": name, "version": version})
    if trace:
        links["trace_url"] = root + "/traces/" + quote(trace, safe="")
    return links


def record(conn, meta, name, source, version, system, role, model, cost, trace):
    # Model output and user input can contain customer data. Only retain system instructions here.
    try:
        body = config.redact(system)
        digest = hashlib.sha256(body.encode()).hexdigest()
        conn.execute("INSERT OR IGNORE INTO prompt_snapshot VALUES(?,?)", (digest, body))
        conn.execute("INSERT INTO prompt_use(app,mission_id,job_id,at,name,source,version,digest,role,model,cost_usd,trace_id) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (meta["app"], meta.get("mission_id"), meta.get("job_id"), db.iso(),
                     name, source, version, digest, role, model, cost, trace))
    except sqlite3.Error:
        logging.getLogger(__name__).warning("Could not record prompt use for %s", name)


def recent(conn, app, *, mission=None, limit=50, before=None):
    sql = "SELECT * FROM prompt_use WHERE app=?"
    args = [app]
    if mission is not None:
        sql += " AND mission_id=?"
        args.append(mission)
    if before is not None:
        sql += " AND id<?"
        args.append(before)
    return [dict(r) for r in conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit))]


def snapshot(conn, app, use_id):
    row = conn.execute("SELECT u.*, s.body FROM prompt_use u JOIN prompt_snapshot s USING(digest) WHERE u.id=? AND u.app=?",
                       (use_id, app)).fetchone()
    return {**dict(row), **console_links(row["name"], row["source"], row["version"], row["trace_id"])} if row else None
