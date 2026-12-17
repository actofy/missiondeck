"""Read-only attribution of the AI provider budgets to tasks. Never discovers models or makes a paid call."""
import json
from collections import Counter
from math import ceil

from cc import config, db, pricing, search, tplset

# Only known generic operations may be named when a receipt has no workspace.
OPERATIONS = {
    "core/command-center/ceo.md": "Morning planning",
    "core/command-center/critic.md": "Critic review",
    "core/command-center/scout.md": "Weekly AI radar",
    "core/command-center/retro.md": "Weekly review",
    "core/command-center/lesson.md": "Mission lesson",
    "judge pair": "Judge comparison", "schema-probe": "Schema check", "ask_data": "Ask about workspace data",
    "market decode": "Analyze market reels", "agent fetch": "Store research agent", "agent": "Coding agent",
    "search panel": "Search answer panel",
}


def operation(label):
    if not label:
        return "Unlabeled activity"
    if label.startswith("rehearsal: "):
        return "Rehearsal · " + operation(label.removeprefix("rehearsal: "))
    if label in OPERATIONS:
        return OPERATIONS[label]
    if label.endswith(".md"):
        label = label.rsplit("/", 1)[-1][:-3].replace("-", " ")
    label = label.replace("_", " ")
    return label[:1].upper() + label[1:]


def _receipts(conn, app, month):
    # A receipt can have both a job and a mission. Resolve one owner before grouping so it is counted exactly once.
    # Only join titles from this workspace. Preserve costs even when a historical task no longer exists.
    sql = """
        WITH linked AS (
          SELECT s.provider, s.usd, s.label, COALESCE(NULLIF(s.app,''),j.app,m.app) owner,
                 m.id mid, CASE WHEN json_valid(s.detail) THEN COALESCE(json_extract(s.detail,'$.model'),
                    (SELECT group_concat(value, ' + ') FROM json_each(s.detail,'$.models') WHERE type='text')) END model
          FROM spend s LEFT JOIN job j ON j.id=s.job_id AND (NULLIF(s.app,'') IS NULL OR j.app=s.app)
          LEFT JOIN mission m ON m.id=COALESCE(NULLIF(s.mission_id,''),j.mission_id)
            AND (COALESCE(NULLIF(s.app,''),j.app) IS NULL OR m.app=COALESCE(NULLIF(s.app,''),j.app))
          WHERE substr(s.at,1,7)=? AND s.provider IN (SELECT value FROM json_each(?))
        ), scoped AS (
          SELECT provider,usd,CASE WHEN owner=? THEN 'workspace' WHEN owner IS NULL THEN 'unassigned' ELSE 'other' END scope,
                 CASE WHEN owner=? THEN mid END mission_id,
                 CASE WHEN owner=? AND mid IS NULL THEN label
                      WHEN owner IS NULL AND label IN (SELECT value FROM json_each(?)) THEN label END activity,
                 CASE WHEN (owner=? OR owner IS NULL) AND typeof(model)='text' THEN NULLIF(model,'') END model_id
          FROM linked
        )
        SELECT scope,provider,mission_id,activity,model_id,COUNT(*) receipts,SUM(usd) usd
        FROM scoped GROUP BY scope,provider,mission_id,activity,model_id ORDER BY usd DESC
    """
    return conn.execute(sql, (month, json.dumps(list(pricing.RATES)), app, app, app, json.dumps(list(OPERATIONS)), app))


def _assignments(card, defaults, panel_role, chatgpt):
    """Resolve the model-bearing steps on the saved card, including pinned models and optional engines."""
    overrides = (card.get("run") or {}).get("models") or {}
    calls = {}

    def add(role, model, note=None):
        if model:
            calls[role, model] = {"role": role, "model": model, "note": note or (calls.get((role, model)) or {}).get("note")}

    for step in card.get("steps") or []:
        kind, inputs = step["type"], step.get("input") or {}
        if kind == "trial.run":
            add("trial", inputs.get("model"))
        if kind not in tplset.MODEL_STEPS:
            continue
        role = "ceo" if kind in ("retro.run", "scout.run") else panel_role if kind == "aso.ask" else "worker"
        model = overrides.get(role) or defaults.get(role)
        if kind == "billing.assess":
            model = inputs.get("model") or model
        needs_claude = kind in (tplset.AGENT_STEP, "agent.fetch") and model and not model.startswith("claude")
        add(role, model, f"{tplset.label(kind)} requires Claude" if needs_claude else None)
        if kind == "aso.ask" and chatgpt:
            add("search panel", "openai:auto")
    return list(calls.values())


def _reliability(conn, app, month):
    """One sample per finished Claude run, even if it needed multiple paid requests."""
    groups = {}
    review = dict(batches=0, reordered=0, cards=0, held=0)
    rows = conn.execute("""
        SELECT label, usd, detail FROM spend
        WHERE provider='anthropic' AND app=? AND at>=? AND at<date(?,'+1 month')
          AND CASE WHEN json_valid(detail) THEN json_type(detail,'$.run')='object'
              AND NOT coalesce(json_extract(detail,'$.provisional'),0) END
    """, (app, month, month + "-01"))
    for label, usd, raw in rows:
        detail = json.loads(raw)
        run = detail["run"]
        if run.get("kind") not in ("call", "ask", "cli") or not isinstance(run.get("outcome"), str):
            continue
        model = detail.get("model") or " + ".join(detail.get("models", []))
        role, effort, kind = detail.get("role"), run.get("effort"), run["kind"]
        key = label, model, role, effort, kind
        if key not in groups:
            groups[key] = dict(title=operation(label), model=model, role=role, effort=effort, kind=kind,
                               outcomes=Counter(), lengths=[], usd=0.0)
        g = groups[key]
        g["outcomes"][run["outcome"]] += 1
        g["usd"] += run.get("usd", usd)
        length = run.get("turns" if run["kind"] == "cli" else "steps")
        if isinstance(length, int):
            g["lengths"].append(length)
        if batch := detail.get("review"):
            review["batches"] += 1
            for field in ("reordered", "cards", "held"):
                review[field] += batch[field]

    for g in groups.values():
        lengths = sorted(g.pop("lengths"))
        g["samples"] = len(lengths)
        g["percentiles"] = [lengths[ceil(len(lengths) * p / 100) - 1] for p in (50, 95, 99)] if lengths else None
        g["runs"] = g["outcomes"].total()
        g["completed"] = g["outcomes"].pop("completed", 0)
        g["cost_per_completion"] = g["usd"] / g["completed"] if g["completed"] else None
    ordered = sorted(groups.values(), key=lambda g: (g["completed"] - g["runs"], -g["runs"], g["title"]))
    return {"groups": ordered, "review": review}


def view(conn, app):
    month = db.iso()[:7]
    defaults = config.cfg()["models"]
    search_enabled = search.engine_enabled(conn, "chatgpt") if search.configured(app) else None
    panel_role = search.scfg(app)["panel"]["role"] if search_enabled is not None else None
    totals = {p: {"receipts": 0, "usd": 0.0} for p in pricing.RATES}
    groups = {}
    for r in _receipts(conn, app, month):
        scope, provider, mid, label, model, count, usd = r
        key = scope, provider, mid, label
        if key not in groups:
            groups[key] = {"scope": scope, "provider": provider, "mission_id": mid, "title":
                           "Other workspaces" if scope == "other" else "Unattributed activity" if scope == "unassigned" and not label else operation(label),
                           "receipts": 0, "usd": 0.0, "models": []}
        item = groups[key]
        item["models"].append({"model": model, "usd": usd, "receipts": count})
        for bucket in (item, totals[provider]):
            bucket["receipts"] += count
            bucket["usd"] += usd

    charged = {g["mission_id"] for g in groups.values() if g["mission_id"]}
    titles = {}
    assignments = []
    for m in conn.execute("""
        SELECT m.id,m.title,m.status,m.card,d.intake FROM mission m
        LEFT JOIN mission_display d ON d.mission_id=m.id AND d.app=m.app AND d.card_sig=m.card_sig
        WHERE m.app=? AND (m.status IN ('waiting','paused','running') OR m.id IN (SELECT value FROM json_each(?)))
        ORDER BY m.created_at DESC,m.id""", (app, json.dumps(sorted(charged)))):
        card = json.loads(m["card"] or "{}")
        intake = json.loads(m["intake"]) if m["intake"] else (card.get("intake") or {})
        title = titles[m["id"]] = intake.get("title") or m["title"] or "Untitled task"
        if m["status"] in ("waiting", "paused", "running"):
            calls = _assignments(card, defaults, panel_role, search_enabled)
            if calls:
                assignments.append({"mission_id": m["id"], "title": title, "status": m["status"], "calls": calls})

    items = list(groups.values())
    for item in items:
        if item["mission_id"] in titles:
            item["title"] = titles[item["mission_id"]]
    items.sort(key=lambda x: (-x["usd"], x["title"], x["provider"]))
    return {"month": month, "app": app, "totals": totals, "tasks": items, "queue": assignments,
            "default_models": defaults, "chatgpt_search": search_enabled, "reliability": _reliability(conn, app, month)}
