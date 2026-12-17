"""Template settings, versioned. The owner changes how a kind of card runs (show me first, ask before a step, tries, Claude money, models);
each save is a new version, and a card keeps the version it was made from (`card.template_version`, `card.run`). Like cc/prefs.py, the
settings live in the database and config.yaml is never rewritten. Caps, publishing limits and the stop switch are not settings here.

Six settings and nothing more: show_me_first, ask_before, retries, claude_max_usd, models, agent (the agent worker writes the code and opens a
draft PR; only for the templates in AGENT_TEMPLATES)."""
import json
from pathlib import Path

from cc import config, db, states

RETRIES = (1, 5)
CLAUDE_MAX = (0.0, 20.0)
CLAUDE_FLOOR = 1.0       # the default Claude maximum is never below this
ASK = states.ASK         # the pause reason of a card that stops before one step
KEYS = ("show_me_first", "ask_before", "retries", "claude_max_usd", "models", "agent")
AGENT_STEP = "agent.code"
AGENT_FLOOR = 5.0        # the default Claude maximum of a template the agent writes code for
AGENT_TEMPLATES = ("product.fix", "product.feature", "pipeline.fix", "product.experiment", "web.sitemap", "seo.page", "aeo.page", "refresh.page")
HANDOFFS = ("product.handoff", "web.handoff")  # the agent step goes right after the first of these
PREVIEW_FIRST = ("studio.reel", "outreach.series", "reviews.reply", "ios.metadata", "play.listing", "ios.cpp_keywords")  # shown before anything goes out by default (the card said so itself before settings existed)
ALWAYS_PREVIEW = ("reviews.reply", "ios.metadata", "play.listing", "ios.cpp_keywords")  # App Store and Play text: shown before anything goes out, every time, whatever the settings say (core/rules/owner-review-before-send.md)
LOOK_STEPS = ("store.push", "store.handoff")  # the step an always-preview template stops before

_ASO_END = ("aso.measure", "aso.measure", "aso.result")
_ASO_KEYS = ("ASC_KEY_ID", "ASC_ISSUER_ID", "ASC_KEY_PATH")
_PLAY_KEYS = ("PLAY_JSON_KEY_PATH", "PLAY_PACKAGE_NAME")
_REEL = ("reels.write", "reels.render", "reels.check", "reels.book")
_END = ("reels.measure", "reels.result")
_UNITS_STILL = ("unit.decode_source", "unit.write_script", "unit.split_scenes", "unit.draw_picture", "unit.speak", "unit.render_clip", "unit.stitch",
                "unit.check_reel", "reels.book", *_END)  # cc/flows.py PRESETS["images_voice"]
_UNITS_ALL = ("unit.decode_source", "unit.write_script", "unit.split_scenes", "unit.draw_picture", "unit.pick_moment", "unit.speak", "unit.render_clip",
              "unit.part", "unit.stitch", "unit.check_reel", "reels.book", *_END)  # cc/units.py, in catalog order
# What each template can make: its step types, the model roles its handlers call (grep of llm.call in the handler modules), and what it needs
# beyond a model (connection ids; a tuple means any one of them will do). Checked against the registry in tests/test_tplset.py.
PROFILE: dict[str, dict] = {
    "decision": {"steps": (), "roles": (), "needs": ()},
    "decision.review": {"steps": ("decision.collect", "decision.verify"), "roles": (), "needs": ()},
    "billing.reconcile": {"steps": ("decision.collect", "billing.evidence", "billing.assess"), "roles": ("worker",), "needs": ()},
    "reels.daily": {"steps": ("sources.fetch", *_REEL, *_END), "roles": ("worker",), "needs": ("ffmpeg", "POSTIZ_API_KEY")},
    "reels.pull": {"steps": ("reels.pull",), "roles": (), "needs": ("POSTIZ_API_KEY",)},
    "reels.still": {"steps": _UNITS_STILL, "roles": ("worker",), "needs": ("ffmpeg", "POSTIZ_API_KEY", "OPENAI_API_KEY", "CARTESIA_API_KEY")},
    "reels.recipe": {"steps": _UNITS_ALL, "roles": ("worker",), "needs": ("ffmpeg",)},  # a card's own steps say the rest: its quoted buys need their keys
    "studio.reel": {"steps": ("studio.render", "studio.check", "studio.book", *_END), "roles": ("worker",),
                    "needs": ("ffmpeg", "POSTIZ_API_KEY", "CARTESIA_API_KEY")},
    "product.fix": {"steps": ("product.handoff",), "roles": (), "needs": ()},
    "product.feature": {"steps": ("product.handoff",), "roles": (), "needs": ()},
    "pipeline.fix": {"steps": ("product.handoff",), "roles": (), "needs": ()},
    "product.experiment": {"steps": ("product.handoff",), "roles": (), "needs": ()},
    "lifecycle.day2": {"steps": ("product.handoff",), "roles": (), "needs": ()},  # R92: a product experiment judged on the day-2 cohort (cc/growth.py)
    "store.event": {"steps": (), "roles": (), "needs": ()},  # R80: a question; the owner makes and submits the In-App Event himself
    "scale.initiative": {"steps": ("product.handoff",), "roles": (), "needs": ()},
    "store_pages.review": {"steps": ("pages.record",), "roles": (), "needs": ()},
    "store_pages.publish": {"steps": ("cpp.publish_brief", "cpp.publish_readback"), "roles": (), "needs": _ASO_KEYS},
    "store_page.improve": {"steps": ("pages.brief", "pages.build", "pages.check", "pages.submit", "pages.measure", "pages.result"), "roles": ("worker",), "needs": ()},
    "youtube.chapter": {"steps": ("longform.write", "longform.check", "longform.book", "longform.measure", "longform.result"), "roles": ("worker",),
                        "needs": ("ffmpeg", "signin:youtube")},
    "pins.batch": {"steps": ("pins.write", "pins.check", "pins.book", "pins.measure", "pins.result"), "roles": ("worker",), "needs": ("ffmpeg", "POSTIZ_API_KEY")},
    "seo.page": {"steps": ("web.write", "web.handoff", "web.result"), "roles": ("worker",), "needs": ()},
    "aeo.page": {"steps": ("web.write", "web.handoff", "web.result"), "roles": ("worker",), "needs": ()},
    "refresh.page": {"steps": ("web.write", "web.handoff", "web.result"), "roles": ("worker",), "needs": ()},
    "web.sitemap": {"steps": ("web.handoff", "web.result"), "roles": (), "needs": ()},
    "multiply.chapter": {"steps": ("sources.fetch", *_REEL, "longform.write", "longform.check", "longform.book", "pins.write", "pins.check", "pins.book",
                                   "web.write", "web.handoff", "reels.measure", "multiply.result"), "roles": ("worker",), "needs": ("ffmpeg", "POSTIZ_API_KEY")},
    "ads.stage": {"steps": (), "roles": (), "needs": ()},
    "ads.matrix": {"steps": (), "roles": (), "needs": ()},
    "retro.weekly": {"steps": ("retro.run",), "roles": ("ceo",), "needs": ()},
    "scout.weekly": {"steps": ("scout.run",), "roles": ("ceo",), "needs": ()},
    "models.trial": {"steps": ("trial.run",), "roles": (), "needs": ("ANTHROPIC_API_KEY",)},
    "aeo.panel": {"steps": ("aeo.panel",), "roles": ("worker",), "needs": ()},
    "outreach.series": {"steps": ("outreach.arm", "outreach.watch", "outreach.send", "outreach.call", "outreach.result"), "roles": ("worker",), "needs": ()},
    "ios.metadata": {"steps": ("aso.write", "aso.check", "store.push", *_ASO_END), "roles": ("worker",), "needs": _ASO_KEYS},
    "ios.cpp_keywords": {"steps": ("aso.write", "aso.check", "store.handoff", *_ASO_END), "roles": ("worker",), "needs": ()},
    "play.listing": {"steps": ("aso.write", "aso.check", "store.push", *_ASO_END), "roles": ("worker",), "needs": _PLAY_KEYS},
    "play.keyword_listing": {"steps": ("aso.write", "aso.check", "store.handoff", *_ASO_END), "roles": ("worker",), "needs": ()},
    "reviews.reply": {"steps": ("aso.write", "aso.check", "store.push", *_ASO_END), "roles": ("worker",), "needs": (("ASC_KEY_ID", "PLAY_JSON_KEY_PATH"),)},
    "ai.app_visibility": {"steps": ("aso.ask", "aso.write", "aso.cards", "aso.ask", "aso.result"), "roles": ("worker", "parse"), "needs": ()},
}
NONE = {"steps": (), "roles": (), "needs": ()}


def profile(template: str | None) -> dict:
    return PROFILE.get(template or "", NONE)


def agent_capable(template: str | None) -> bool:
    return template in AGENT_TEMPLATES


def roles(template: str | None, run: dict | None = None) -> tuple[str, ...]:
    """The model roles of a template. A template the agent can write code for also has the `worker` role (the model the agent runs on)."""
    r = profile(template)["roles"]
    return r if "worker" in r or not agent_capable(template) else (*r, "worker")


def with_agent_steps(steps: list[dict], on: bool, repo: str | None = None) -> list[dict]:
    """`steps` (card step dicts) with the agent step right after the handoff step when `on`, or without it when not. `repo` is the repo id the
    agent works in (the handoff step's own `repo` when it has one, else `web`)."""
    out = [s for s in steps if s.get("type") != AGENT_STEP]
    if on:
        i = next((n for n, s in enumerate(out) if s.get("type") in HANDOFFS), None)
        if i is not None:
            rid = repo or (out[i].get("input") or {}).get("repo") or "web"
            out.insert(i + 1, {"type": AGENT_STEP, "input": {"repo": rid}, "publishes": False})
    return out


def askable(template: str | None) -> list[str]:
    """Steps a card can stop before: the ones queued when a day starts. The read-out steps (`measure`, `result`) are queued later, by time."""
    return list(dict.fromkeys(s for s in profile(template)["steps"] if not s.endswith((".measure", ".result"))))


def label(step: str) -> str:
    if step in ("decision.collect","billing.evidence","billing.assess"):
        return {"decision.collect":"Collect task context","billing.evidence":"Check billing sources",
                "billing.assess":"Review findings with the model"}[step]
    return step.replace(".", " ").replace("_", " ").capitalize()


def _money(v: float) -> str:
    return f"${v:.2f}"


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# ---- defaults --------------------------------------------------------------------------------------------------------

def claude_spent(conn, template: str) -> list[float]:
    """Claude spend (USD) of each finished card of this template, from the spend table."""
    return [r[0] for r in conn.execute(
        "SELECT (SELECT COALESCE(SUM(usd),0) FROM spend WHERE mission_id=m.id AND provider='anthropic') FROM mission m "
        "WHERE m.status='done' AND json_extract(m.card,'$.template')=?", (template,))]


def typical(conn, template: str | None) -> tuple[float | None, int]:
    """(average Claude spend of finished cards of this template, how many). None when there are none."""
    spent = claude_spent(conn, template) if template else []
    return (round(sum(spent) / len(spent), 4) if spent else None), len(spent)


def defaults(template: str | None, conn=None) -> dict:
    """What a template runs with before the owner changes anything. The Claude maximum is a fixed figure ($1.00, or $5.00 for a template the agent can
    write code for): it does not grow with what finished cards have spent (REVIEW R44: $5 became $9.60, then $19). The agent is off for every
    template until the owner turns it on, and it still refuses to start until the sandbox has passed its check (cc/agent.py)."""
    tries = min(max(int(config.cfg()["limits"]["job_max_attempts"]), RETRIES[0]), RETRIES[1])
    floor = AGENT_FLOOR if agent_capable(template) else CLAUDE_FLOOR
    return {"show_me_first": template in PREVIEW_FIRST, "ask_before": [], "retries": tries,
            "claude_max_usd": round(min(floor, CLAUDE_MAX[1]), 2), "models": {}, "agent": False}


def _rows(conn, template: str) -> list:
    return conn.execute("SELECT * FROM template_setting WHERE template=? ORDER BY version DESC", (template,)).fetchall()


def current(conn, template: str) -> tuple[int, dict]:
    """(version, settings) now in force for a template. Version 0 is the defaults."""
    base = defaults(template, conn)
    rows = conn.execute("SELECT version, settings FROM template_setting WHERE template=? ORDER BY version DESC LIMIT 1", (template,)).fetchall()
    if not rows:
        return 0, base
    try:
        saved = json.loads(rows[0]["settings"])
    except ValueError:
        saved = {}
    return rows[0]["version"], {**base, **{k: saved[k] for k in KEYS if k in saved}}


def history(conn, template: str) -> list[dict]:
    return [{"version": r["version"], "at": r["created_at"], "note": r["note"] or "", "changes": json.loads(r["changes"] or "[]")} for r in _rows(conn, template)]


# ---- checking and saving ---------------------------------------------------------------------------------------------

def model_choices(conn=None) -> list[str]:
    """Every value a role may be set to: the models in config.yaml, and local:<tag> for each Ollama model installed on this Mac."""
    from cc import connections
    own = list(dict.fromkeys(config.cfg()["models"].values()))
    from cc import llm
    return list(dict.fromkeys([*own, *(f"local:{t}" for t in connections.ollama_tags() or []), *llm.openai_choices(conn)]))


def validate(template: str | None, change: dict, base: dict, conn=None) -> dict:
    """`base` with `change` laid over it, checked. Raises ValueError with a plain sentence. Unknown settings are refused."""
    if not isinstance(change, dict):
        raise ValueError("settings must be an object")
    if bad := [k for k in change if k not in KEYS]:
        raise ValueError(f"unknown setting: {', '.join(map(str, bad))}. The settings are {', '.join(KEYS)}")
    out = {**base, **change}
    if not isinstance(out["show_me_first"], bool):
        raise ValueError("show_me_first must be true or false")
    if not isinstance(out["agent"], bool):
        raise ValueError("agent must be true or false")
    if template in ALWAYS_PREVIEW and not out["show_me_first"]:
        raise ValueError(f"{name_of(template)} are always shown to you first; this one cannot be turned off")
    if out["agent"] and not agent_capable(template):
        raise ValueError(f"{name_of(template) or 'this card'} has no code for the agent to write")
    steps = askable(template)
    ask = out["ask_before"]
    if not isinstance(ask, list) or not all(isinstance(s, str) for s in ask):
        raise ValueError("ask_before must be a list of step names")
    if bad := [s for s in ask if s not in steps]:
        raise ValueError(f"{', '.join(bad)} is not a step of {template or 'this card'}" + (f"; choose from {', '.join(steps)}" if steps else ""))
    out["ask_before"] = [s for s in steps if s in ask]
    t = out["retries"]
    if not (isinstance(t, int) and not isinstance(t, bool) and RETRIES[0] <= t <= RETRIES[1]):
        raise ValueError(f"retries must be a whole number from {RETRIES[0]} to {RETRIES[1]}")
    m = out["claude_max_usd"]
    if not _is_num(m) or not CLAUDE_MAX[0] <= m <= CLAUDE_MAX[1]:
        raise ValueError(f"claude_max_usd must be from {_money(CLAUDE_MAX[0])} to {_money(CLAUDE_MAX[1])}")
    out["claude_max_usd"] = round(float(m), 2)
    models, roles_ = out["models"], roles(template)
    if not isinstance(models, dict):
        raise ValueError("models must map a role to a model")
    allowed, kept = None, {}
    for role, model in models.items():
        if role not in roles_:
            raise ValueError(f"{template or 'this card'} has no model role {role!r}" + (f"; its roles are {', '.join(roles_)}" if roles_ else ""))
        if not isinstance(model, str):
            raise ValueError(f"the model for {role} must be a name")
        if model != config.cfg()["models"].get(role):  # setting a role to what config.yaml already says is no override
            allowed = allowed if allowed is not None else model_choices(conn)
            if model not in allowed:
                raise ValueError(f"{model} is not a model this app can use for {role}; choose from {', '.join(allowed)}"
                                 + ("" if any(a.startswith("local:") for a in allowed) else " (Ollama models appear when Ollama is running)"))
            kept[role] = model
    out["models"] = kept
    return out


def changes(template: str | None, old: dict, new: dict) -> list[str]:
    """What differs between two effective settings, in words: "retries 3 → 2"."""
    out = []
    if old["show_me_first"] != new["show_me_first"]:
        out.append(f"show me first {'on' if old['show_me_first'] else 'off'} → {'on' if new['show_me_first'] else 'off'}")
    if old["ask_before"] != new["ask_before"]:
        words = lambda v: ", ".join(label(s) for s in v) or "nothing"
        out.append(f"ask before {words(old['ask_before'])} → {words(new['ask_before'])}")
    if old["agent"] != new["agent"]:
        out.append(f"the agent writes the code {'on' if old['agent'] else 'off'} → {'on' if new['agent'] else 'off'}")
    if old["retries"] != new["retries"]:
        out.append(f"retries {old['retries']} → {new['retries']}")
    if old["claude_max_usd"] != new["claude_max_usd"]:
        out.append(f"Claude at most {_money(old['claude_max_usd'])} → {_money(new['claude_max_usd'])}")
    for role in dict.fromkeys([*old["models"], *new["models"]]):
        was, now = (old["models"].get(role) or config.cfg()["models"].get(role)), (new["models"].get(role) or config.cfg()["models"].get(role))
        if was != now:
            out.append(f"{role} model {was} → {now}")
    return out


def save(conn, template: str, settings: dict, note: str = "") -> int:
    """A new version of a template's settings (`settings` is laid over the version now in force). Returns the version.
    Raises ValueError when a setting is wrong or nothing changed."""
    if template not in PROFILE:
        raise ValueError(f"unknown template {template!r}")
    version, old = current(conn, template)
    new = validate(template, settings, old, conn)
    diff = changes(template, old, new)
    if not diff:
        raise ValueError("Nothing changed.")
    version += 1
    conn.execute("INSERT INTO template_setting(template,version,settings,note,changes,created_at) VALUES(?,?,?,?,?,?)",
                 (template, version, json.dumps(new, sort_keys=True), (note or "").strip()[:300], json.dumps(diff), db.iso()))
    return version


# ---- what a card and its jobs run with -------------------------------------------------------------------------------

def run_of(conn, card: dict) -> dict:
    """The settings a card runs with: its own `run`, or (a card made before settings existed) the template's defaults now."""
    base = defaults(card.get("template"), conn)
    run = card.get("run")
    out = {**base, **{k: run[k] for k in KEYS if k in run}} if isinstance(run, dict) else base
    if card.get("steps"):  # whether the agent writes the code is what the card's steps say
        out = {**out, "agent": any(s.get("type") == AGENT_STEP for s in card["steps"])}
    return out


def mission_run(conn, mission_id: str | None) -> dict:
    row = conn.execute("SELECT card FROM mission WHERE id=?", (mission_id,)).fetchone() if mission_id else None
    return run_of(conn, json.loads(row["card"])) if row else defaults(None)


def retries(conn, mission_id: str | None) -> int:
    """How many tries a job of this mission gets (replaces config limits.job_max_attempts)."""
    try:
        return int(mission_run(conn, mission_id)["retries"])
    except (TypeError, ValueError):
        return defaults(None)["retries"]


def models_for(conn, mission_id: str | None) -> dict:
    """The role → model overrides for this mission's jobs."""
    m = mission_run(conn, mission_id).get("models")
    return dict(m) if isinstance(m, dict) else {}


def has_live_run(conn, template: str | None) -> bool:
    """A finished live run of this kind of card: a card of the template that ended `done` with at least one of its publishing steps run for real
    (a job `done`, not a dry run). A template that publishes nothing counts when any of its jobs finished for real."""
    if not template:
        return False
    for m in conn.execute("SELECT id, card FROM mission WHERE status='done' AND json_extract(card,'$.template')=?", (template,)):
        steps = json.loads(m["card"]).get("steps") or []
        types = [s["type"] for s in steps if s.get("publishes")] or [s["type"] for s in steps]
        if types and conn.execute(f"SELECT 1 FROM job WHERE mission_id=? AND status='done' AND dry_run=0 AND type IN ({','.join('?' * len(types))}) LIMIT 1",
                                  (m["id"], *types)).fetchone():
            return True
    return False


def locked(conn, template: str | None) -> str | None:
    """Why show_me_first cannot be turned off, or None when it can."""
    if template in ALWAYS_PREVIEW:
        return "You always see the exact text before it is sent (a rule, owner-review-before-send.md), so this cannot be turned off."
    return None if has_live_run(conn, template) else "No card of this kind has finished a live run yet, so you always see the first one before it posts."


def quote(conn, card: dict) -> dict:
    """What a card may cost at most, and what cards of its kind have cost."""
    steps = bool(card.get("steps"))
    claude = float(run_of(conn, card)["claude_max_usd"]) if steps else 0.0
    buys = round(sum(b.get("max_usd", 0) for b in card.get("buys", [])), 4)
    avg, n = typical(conn, card.get("template"))
    extra = {}
    if card.get("template") == "billing.reconcile":
        from cc import billing_scope
        scope = billing_scope.scope_for(card)
        if scope:
            extra["conditional_repair_usd"] = float(scope["max_usd"])
            assessment = next((s["input"]["max_usd"] for s in card["steps"] if s["type"]=="billing.assess"), 0)
            claude = 0 if buys else assessment
    # A card with an OpenAI role is quoted for it too (REVIEW R45): the run's model maximum bounds the model money of each provider it uses.
    models = (run_of(conn, card).get("models") or {}) if steps else {}
    openai = claude if any(str(m).startswith(("gpt", "openai:")) for m in models.values()) else 0.0
    if openai:
        extra["openai_max_usd"] = openai  # only on a card that has an OpenAI role
    return {**extra, "claude_max_usd": claude, "buys_max_usd": buys,
            "total_max_usd": round(claude + openai + buys + extra.get("conditional_repair_usd",0), 4), "typical_usd": avg, "typical_n": n}


def template_row(conn, t, rows: list[dict], counts: dict | None = None, choices=None) -> dict:
    """One template as `GET /api/v1/templates` shows it."""
    from cc import connections
    p = profile(t.id)
    version, settings = current(conn, t.id)
    choices = model_choices(conn) if choices is None else choices
    need = connections.needs(t.id, settings)
    why = locked(conn, t.id) if p["steps"] else None
    mine = (counts if counts is not None else card_counts(conn)).get(t.id) or {"counts": dict.fromkeys(("waiting", "ready", "running", "blocked", "results", "done"), 0), "recent": []}
    return {"id": t.id, "key": t.id, "name": name_of(t.id), "what": t.what, "covers": t.covers, "version": version, "settings": settings, "defaults": defaults(t.id, conn),
            "locked": bool(why), "locked_why": why, "steps": list(p["steps"]), "askable": askable(t.id),
            "roles": [{"role": r, "default": config.cfg()["models"].get(r)} for r in roles(t.id)], "agent_capable": agent_capable(t.id), "model_choices": choices,
            "connections": connections.summary(rows, need), "history": history(conn, t.id),
            "flow": flow(t.id, settings, bool(why) or bool(settings["show_me_first"])), "counts": mine["counts"], "recent": mine["recent"],
            "cards": sum(mine["counts"].values())}


# ---- the code flow: what a template makes, step by step, read from the registry ---------------------------------------

NAMES = {"decision": "Question for you", "reels.daily": "Reels, daily", "reels.still": "Reels, images + voice", "reels.recipe": "Reels, your template", "reels.pull": "Take a post down", "studio.reel": "Studio reel",
         "billing.reconcile": "Billing and purchase tracking", "decision.review": "Investigate a task",
         "product.fix": "Product fix", "product.feature": "Product feature", "pipeline.fix": "Pipeline fix", "product.experiment": "Product experiment",
         "scale.initiative": "Scale initiative", "store_pages.review": "Store page review", "store_page.improve": "Store page improvement",
         "youtube.chapter": "YouTube chapter", "pins.batch": "Pinterest pins", "seo.page": "Site SEO page", "aeo.page": "Site answer page",
         "refresh.page": "Site page refresh", "web.sitemap": "Site sitemap PR", "multiply.chapter": "One chapter, every format",
         "ads.stage": "Stage paid ads", "ads.matrix": "Ad matrix", "retro.weekly": "Weekly retro", "scout.weekly": "Weekly scout",
         "models.trial": "Model trial", "aeo.panel": "Answer-engine panel", "outreach.series": "Outreach series",
         "ios.metadata": "App Store text", "ios.cpp_keywords": "App Store page keywords", "play.listing": "Google Play listing", "play.keyword_listing": "Play keyword listings",
         "reviews.reply": "Review replies", "ai.app_visibility": "AI answers about the app"}
# Plain words for each step type (the handler's own docstring is the fallback). One line each, shown to the owner.
STEP_WHAT = {
    "decision.collect":"Reads the original request, linked tasks and dated observations.",
    "billing.evidence":"Compares production subscriptions, account classification and purchase events.",
    "billing.assess":"The approved model reviews the evidence and reports what still needs verification.",
    "sources.fetch": "Fetches the bought sources, each within its maximum.",
    "reels.write": "Writes the day's reel scripts and hooks.", "reels.render": "Renders each reel to video.",
    "reels.check": "Checks every reel (quality, captions, claims) before it can be booked.", "reels.book": "Schedules the checked reels on the channels.",
    "reels.measure": "Reads the views of the posts and records them.", "reels.result": "Closes the card with a verdict and a lesson.",
    "reels.pull": "Takes one scheduled or posted post down.",
    "unit.decode_source": "Reads how the source market reels are built, from the Market tab's stored decode.",
    "unit.write_script": "Writes each reel as a script: hook, scenes and captions.", "unit.split_scenes": "Splits each script into its scenes.",
    "unit.draw_picture": "Draws one picture per scene.", "unit.pick_moment": "Picks one moment of the book's film per scene.",
    "unit.speak": "Records each scene's narration.", "unit.render_clip": "Renders each scene: its picture or film moment, words and voice.",
    "unit.part": "Runs a part (a reusable piece of the template) for each reel or scene.", "unit.stitch": "Joins each reel: the poster first, then the scenes.",
    "unit.check_reel": "Checks every reel before it can be booked.",
    "studio.render": "Renders the approved Studio reel to video.", "studio.check": "Checks the video, captions and claims.", "studio.book": "Schedules the approved Studio reel.",
    "product.handoff": "Writes a brief for a Claude session that makes the change and opens the pull request.",
    AGENT_STEP: "The agent worker makes the change in its own copy of the repo, runs the repo's checks and opens a draft pull request. You review it; it never merges.",
    "pages.record": "Records the store page review.", "pages.brief": "Writes the brief for the page change.", "pages.build": "Builds the page change.",
    "pages.check": "Checks the page change.", "pages.submit": "Submits the page change to the store.", "pages.measure": "Reads the page's numbers.",
    "pages.result": "Closes the card with a verdict and a lesson.",
    "longform.write": "Writes the long video from the chapter.", "longform.check": "Checks the long video.", "longform.book": "Schedules the long video on YouTube.",
    "longform.measure": "Reads the video's numbers.", "longform.result": "Closes the card with a verdict and a lesson.",
    "pins.write": "Writes the pins.", "pins.check": "Checks the pins.", "pins.book": "Schedules the pins on Pinterest.",
    "pins.measure": "Reads the pins' numbers.", "pins.result": "Closes the card with a verdict and a lesson.",
    "web.write": "Writes the page entry for the site.", "web.handoff": "Writes a brief for a Claude session that opens the pull request. Nothing publishes from here.",
    "web.result": "Closes the card with a verdict and a lesson.", "multiply.result": "Closes the card with a verdict and a lesson.",
    "retro.run": "Runs the weekly retro and records what it learned.", "scout.run": "Scouts the market and records what it found.",
    "outreach.arm": "Puts each note on its day.", "outreach.watch": "Reads the thread this series opened, and stops a person who replied.",
    "outreach.send": "Sends the email that was approved, to the address on the card.", "outreach.call": "Raises the call brief. It does not dial.",
    "outreach.result": "Closes the card from replies, meetings, and whether they would pay.",
    "trial.run": "Replays a role's saved calls through a candidate model and scores them.", "aeo.panel": "Asks the answer engines a panel of questions and records the answers.",
    "aso.write": "Writes the store text (or the review replies) with the ASO prompt: exact limits, no word twice, claims only from the facts.",
    "aso.check": "Checks every limit, byte and rule in code, then lets the text through or stops and says why. One rewrite if it fails.",
    "store.push": "Writes the checked text to the store, once: the editable App Store version, a Play listing, or a review reply. Never creates or submits a version.",
    "store.handoff": "Writes the exact steps for the part only the console can do, then waits for you.",
    "aso.measure": "Reads the stores and the App Store Connect numbers again and records where the card stands.",
    "aso.result": "Closes the card with a verdict from its own pass and stop lines.",
    "aso.ask": "Asks the answer panel the app questions and records who names the app.",
    "aso.cards": "Keeps each change the write step proposed as a suggestion; no card is made without your yes.",
    "agent.fetch": "A read-only agent looks something up on the web and answers in a fixed shape, with the pages it used. It cannot write anything."}
PUBLISHES = frozenset({"reels.book", "reels.pull", "studio.book", "longform.book", "pins.book", "pages.submit", "store.push"})  # the Step(..., publishes=True) in the builders
MODEL_STEPS = frozenset({"billing.assess", "sources.fetch", "reels.write", "unit.write_script", "reels.check", "studio.render", "longform.write", "pins.write", "web.write", "pages.brief",
                         "pages.build", "retro.run", "scout.run", "aeo.panel", AGENT_STEP, "aso.write", "aso.check", "aso.ask", "agent.fetch"})  # the step types whose handlers call llm.call
NEED_STEPS = {"ffmpeg": (".render", ".check", "unit.render_clip", "unit.stitch", "unit.check_reel"), "POSTIZ_API_KEY": (".book", ".pull"), "signin:youtube": ("longform.book",), "ANTHROPIC_API_KEY": ("trial.run",),
              "CARTESIA_API_KEY": ("studio.render", "unit.speak"), "OPENAI_API_KEY": ("unit.draw_picture",),
              "ASC_KEY_ID": ("store.push",), "ASC_ISSUER_ID": ("store.push",), "ASC_KEY_PATH": ("store.push",), "PLAY_JSON_KEY_PATH": ("store.push",), "PLAY_PACKAGE_NAME": ("store.push",)}  # which step of a template uses which need
DAILY = ("reels.", "unit.", "studio.", "longform.", "pins.", "sources.")  # step types queued every day of a card


def _hours(h: int) -> str:
    return f"{h // 24} days" if h % 168 == 0 else f"{h} h"


def _is_end(step: str) -> bool:
    return step.endswith((".measure", ".result"))


def when(step: str) -> str:
    """When a step runs, in words (the same rule the card builders use: read-outs wait for the end, the rest run on each day of the card)."""
    from cc import lanes, reels
    stages = reels.STAGES
    if step.startswith("aso."):
        return ("7 days and 28 days after the change goes out" if step == "aso.measure" else "once, 28 days after the change goes out" if step == "aso.result" else
                "twice: now, and again 28 days later" if step == "aso.ask" else "once, when the card runs")
    if step.endswith(".measure") and not step.startswith("pages."):
        return "at " + ", ".join(_hours(h) for h in stages[:-1]) + f" and {_hours(stages[-1])} after the last post"
    if step in ("reels.result", "longform.result", "pins.result", "multiply.result"):
        return f"once, {stages[-1] + 1} h after the last post"
    if step == "web.result":
        return "once, 1 h after the last day"
    if step.startswith("pages.") and _is_end(step):
        return "once, after the page's read window"
    if step == "sources.fetch":
        return "each day, only when the card buys data"  # reels.py adds it only when the draft has buys
    if step.startswith(DAILY) and step != "reels.pull":
        return "each day of the card"
    return "once, when the card runs"


def _handler(step: str) -> tuple[dict | None, bool, str]:
    """(code location, gated, docstring first line) from the job registry; (None, False, "") when no handler is registered."""
    import inspect
    from cc import config as cfg, jobs
    entry = jobs._HANDLERS.get(step)
    if entry is None:
        return None, False, ""
    fn, gated = entry
    fn = inspect.unwrap(fn)
    try:
        path, (lines, line) = Path(inspect.getsourcefile(fn)).resolve(), inspect.getsourcelines(fn)
        line += next((i for i, t in enumerate(lines) if t.lstrip().startswith(("def ", "async def "))), 0)  # the def, not its decorator
        code_root = Path(__file__).resolve().parent.parent  # the code's own folder (config.ROOT is the data root, which a test or a release may move)
        file = str(path.relative_to(code_root)) if path.is_relative_to(code_root) else str(path)
    except (TypeError, OSError, ValueError):
        return None, gated, ""
    return {"file": file, "line": line, "function": fn.__name__}, gated, (inspect.getdoc(fn) or "").strip().split("\n")[0]


def flow(template: str, settings: dict | None = None, preview: bool = False) -> list[dict]:
    """The steps a template makes, in run order, each with the code that runs it. `settings` (the version in force) says which steps ask first;
    `preview` is true while the first run is shown first."""
    p = profile(template)
    ask = set((settings or {}).get("ask_before") or [])
    steps = [s["type"] for s in with_agent_steps([{"type": t} for t in p["steps"]], bool((settings or {}).get("agent")))]
    first_pub = next((s for s in steps if s in PUBLISHES and not _is_end(s)), None)
    out = []
    for order, step in enumerate(steps, 1):
        code, gated, doc = _handler(step)
        what = STEP_WHAT.get(step) or doc or label(step)
        if code is None:
            what += " (No handler is registered for this step yet, so it cannot run.)"
        stop = ("review the draft PR" if step == AGENT_STEP else "needs a Claude session" if step.endswith(".handoff") and AGENT_STEP not in steps
                else "show me first" if preview and step == first_pub
                else "ask before" if step in ask else None)
        uses = [n if isinstance(n, str) else " or ".join(n) for n in p["needs"]
                if any(step.endswith(m) if m.startswith(".") else step == m for m in NEED_STEPS.get(n if isinstance(n, str) else n[0], ()))]
        out.append({"order": order, "type": step, "label": label(step), "what": what, "code": code, "gated": gated, "publishes": step in PUBLISHES,
                    "when": when(step), "roles": list(roles(template)) if step in MODEL_STEPS else [], "connections": uses, "stops_for_you": stop})
    return out


def name_of(template: str | None) -> str | None:
    return None if not template else NAMES.get(template, label(template))


PHASE_COUNT = {"you": "waiting", "ready": "ready", "running": "running", "stalled": "running", "blocked": "blocked", "results": "results", "done": "done"}


def card_counts(conn, app=None) -> dict[str, dict]:
    """{template: {counts: {waiting, ready, running, blocked, results, done}, recent: [{mission_id, title, phase, at}] (newest 10)}}: one query for
    every mission with a template, `phase.of` over each (a done card needs no job query)."""
    from cc import phase
    worker, now, out = phase.worker_state(conn), db.utcnow(), {}
    sql = "SELECT * FROM mission WHERE template IS NOT NULL" + (" AND app=?" if app is not None else "")
    for r in conn.execute(sql + " ORDER BY updated_at DESC, id", (app,) if app is not None else ()):
        ph = phase.of(conn, r, worker, now)["phase"]
        e = out.setdefault(r["template"], {"counts": dict.fromkeys(("waiting", "ready", "running", "blocked", "results", "done"), 0), "recent": []})
        if k := PHASE_COUNT.get(ph):
            e["counts"][k] += 1
        if len(e["recent"]) < 10:
            e["recent"].append({"mission_id": r["id"], "title": r["title"], "phase": ph, "at": r["updated_at"]})
    return out
