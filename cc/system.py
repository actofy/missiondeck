"""Templates that improve the system itself: a weekly retro, a weekly scout of new AI improvements, and a model trial.
Models propose; every proposal becomes a decision card and nothing changes without the owner's yes. A yes on a trial
card only records a fact (`model_choice:<role>`); changing config.yaml is done by the owner or a session."""
import json
import re
import statistics
from datetime import timedelta
from pathlib import Path

from pydantic import BaseModel

from cc import card_brief, config, constitution, db, jobs, learn, llm, missions, reels, sources, templates
from cc.missions import Card, Step
from cc.templates import Draft, Template

RETRO, SCOUT = "core/command-center/retro.md", "core/command-center/scout.md"
WEEKS, MAX_CARDS, REPEAT_DAYS, GITHUB_CHARS = 4, 3, 30, 6000
MISSION_ID = re.compile(r"\bm_[0-9a-f]{10}\b")


class Proposal(BaseModel):
    target: str
    change: str
    because: str
    test: str


class Retro(BaseModel):
    proposals: list[Proposal]


class Suggestion(BaseModel):
    what: str
    source_url: str
    improves: str
    effort: str
    cost: str
    risk: str
    test: str


class Scout(BaseModel):
    suggestions: list[Suggestion]


def _state():
    from cc import state  # late, as in cc/brain.py
    return state


def _call(ctx: jobs.Ctx, role: str, name: str, content: dict, schema, **kw) -> llm.LLMResult:
    return llm.call(role, user_content=json.dumps(content, default=str), prompt_text=constitution.system_prompt(name, rules=False, dry_run=ctx.dry_run),
                    prompt_name=name, schema=schema, app=ctx.job["app"], mission_id=ctx.job["mission_id"], job_id=ctx.job["id"], label=name,
                    dry_run=ctx.dry_run, conn=ctx.conn, **kw)


def _finish(ctx: jobs.Ctx, result: dict) -> dict:
    if ctx.job["mission_id"]:
        missions.finish(ctx.conn, ctx.job["mission_id"], result)
    return result


def _raise(conn, app: str, cards: list[Card]) -> dict:
    """Review each decision card in code, then store it for the owner (or as rejected with the reasons). A card with the
    same title raised in the last 30 days is not raised again, and none is stored while 3 decision cards already wait."""
    st = _state()
    board, known, since = st.scoreboard(conn, app), st.metric_ids(conn, app), db.iso(db.utcnow() - timedelta(days=REPEAT_DAYS))
    out: dict = {"proposed": [], "rejected": [], "repeats": 0, "skipped": []}
    room = missions.Room(conn, app)
    for c in cards:
        if conn.execute("SELECT 1 FROM mission WHERE app=? AND lane IN ('decision','rejected') AND created_at>=? "
                        "AND (title=? OR json_extract(card,'$.result')=? OR (theme=? AND json_extract(card,'$.intake.request')=?))",
                        (app, since, c.result, c.result, c.theme, c.intake.request)).fetchone():
            out["repeats"] += 1
        elif reasons := constitution.review(conn, app, c, board, known):
            out["rejected"].append(missions.propose(conn, app=app, card=c, critic={"by": "code", "reasons": reasons}, status="rejected"))
        elif why := room.why_not(c):  # decision cards have their own allowance of waiting cards
            out["skipped"].append({"title": c.result, "reason": why})
        else:
            out["proposed"].append(missions.propose(conn, app=app, card=c, critic={"by": "code", "reasons": []}))
            room.take(c)
    return out


def _decision(title: str, theme: str, why: str, question: str, cites: list[str], on_yes: dict | None = None) -> Card:
    return Card(result=title, lane="decision", template="decision", theme=theme, why=why, cites=cites, steps=[], question=question, on_yes=on_yes)


def _weekly(step: str, theme: str):
    def build(conn, app: str, d: Draft) -> Card:
        return Card(result=d.title, lane="system", theme=theme, why=d.why, cites=d.cites, steps=[Step(type=step)], lock_keys=[f"system:{theme}"], cooldown_days=6)
    return build


# ---- a. weekly retro -----------------------------------------------------------------------------------------------

def _retro_input(conn, app: str) -> dict:
    since = db.iso(db.utcnow() - timedelta(weeks=WEEKS))
    judged = []
    for m in conn.execute("SELECT id, lane, title, verdict, card, result FROM mission WHERE app=? AND status='done' AND verdict IS NOT NULL AND updated_at>=?", (app, since)):
        card, res = json.loads(m["card"]), json.loads(m["result"] or "{}")
        judged.append({"id": m["id"], "lane": m["lane"], "title": m["title"], "verdict": m["verdict"], "predicted": card.get("success_at"), "baseline": card.get("baseline"),
                       "actual": res.get("value", res.get("watch_ratio")), "sample": res.get("sample", res.get("views")), "lift": res.get("lift")})
    return {
        "calibration": learn.calibration(conn, app), "judged_missions": judged,
        "declined": [dict(r) for r in conn.execute("SELECT id, title, lane, decline_reason AS reason FROM mission WHERE app=? AND status='declined' "
                                                   "AND decline_reason IS NOT NULL AND decline_reason!='tweaked' AND updated_at>=?", (app, since))],
        "held_reels": [{"asset": a["id"], "mission": a["mission_id"], "reasons": json.loads(a["tags"] or "{}").get("reasons")}
                       for a in conn.execute("SELECT id, mission_id, tags FROM asset WHERE app=? AND status='held' AND created_at>=? LIMIT 40", (app, since))],
        "tag_scores": {t: s for t in reels.TAGS if (s := db.fact_at(conn, app, f"tag:{t}", "score"))},
        "known_metric_ids": sorted(_state().metric_ids(conn, app))}


def _evidence(conn, text: str, known: set[str]) -> list[str]:
    """Metric ids named in `text`, and mission ids named in it that exist; empty when it names no evidence."""
    return [k for k in sorted(known) if k in text] + [m for m in MISSION_ID.findall(text) if conn.execute("SELECT 1 FROM mission WHERE id=?", (m,)).fetchone()]


@jobs.handler("retro.run", gated=True)
def retro(ctx: jobs.Ctx) -> dict:
    app, conn, st = ctx.job["app"], ctx.conn, _state()
    r = _call(ctx, "ceo", RETRO, _retro_input(conn, app), Retro)
    if ctx.dry_run:
        return {"dry_run": True, "worst_case_usd": r.cost_usd}
    known, binding, cards = st.metric_ids(conn, app), st.scoreboard(conn, app)["binding"]["key"], []
    for p in r.parsed.proposals:
        found = _evidence(conn, p.because, known)
        if not found:
            continue  # a proposal that cites no metric or mission of ours is dropped
        cites = [f for f in found if f in known] or [binding] * (binding in known)
        cards.append(_decision(f"Retro: change {p.target}", "retro", f"{p.because} Test: {p.test}",
                               f"Change {p.target}?\n\nNew wording or value:\n{p.change}\n\nWhy: {p.because}\n\nHow we will know it helped: {p.test}", cites))
    return _finish(ctx, _raise(conn, app, cards[:MAX_CARDS]))


# ---- b. weekly scout -----------------------------------------------------------------------------------------------

def _weak_points(conn, app: str) -> dict:
    cal = learn.calibration(conn, app)
    lanes = [{"lane": k, "n": v["n"], "hit_rate": v["hits"] / v["n"]} for k, v in cal["by_lane"].items() if v["n"]]
    since = db.iso(db.utcnow() - timedelta(days=30))
    return {"binding_number": _state().scoreboard(conn, app)["binding"], "lowest_calibration_lane": min(lanes, key=lambda x: x["hit_rate"], default=None),
            "most_frequent_pause_reasons": [dict(r) for r in conn.execute(
                "SELECT substr(error,1,120) AS reason, COUNT(*) AS n FROM job WHERE app=? AND status IN ('paused','failed') AND error IS NOT NULL "
                "AND created_at>=? GROUP BY reason ORDER BY n DESC LIMIT 5", (app, since))],
            "cost_per_mission_usd": conn.execute("SELECT AVG(t) FROM (SELECT SUM(usd) t FROM spend WHERE app=? AND mission_id IS NOT NULL GROUP BY mission_id)", (app,)).fetchone()[0]}


def _watch_list() -> tuple[list[dict], str | None]:
    """The watched pages, and the text of the first watched file that can be read (capped; it is data)."""
    pages = [w for w in sources.watch() if "url" in w]
    for w in (w for w in sources.watch() if "file" in w):
        try:
            return pages, Path(w["file"]).read_text()[:GITHUB_CHARS]
        except OSError:
            continue
    return pages, None


@jobs.handler("scout.run", gated=True)
def scout(ctx: jobs.Ctx) -> dict:
    app, conn, st = ctx.job["app"], ctx.conn, _state()
    known = st.metric_ids(conn, app) | set(jobs.types()) | set(templates.TEMPLATES)
    pages, github = _watch_list()
    content = {"weak_points": _weak_points(conn, app), "watch_list": pages, "watched_repos_file": github, "known_metric_ids_and_steps": sorted(known)}
    r = _call(ctx, "ceo", SCOUT, content, Scout, web_search={"max_uses": 12})
    if ctx.dry_run:
        return {"dry_run": True, "worst_case_usd": r.cost_usd}
    binding, cards = st.scoreboard(conn, app)["binding"]["key"], []
    for s in r.parsed.suggestions:
        if s.improves not in known or not s.source_url.startswith("https://"):
            continue  # it names no metric or step of this system, or no real source
        cites = [s.improves] if s.improves in st.metric_ids(conn, app) else [binding]
        title = card_brief.summary(f"Scout: {s.what}", card_brief.TITLE_LIMIT)
        card = _decision(f"Scout: {s.what}", "scout", f"The weekly scout proposed this test to improve {s.improves}.",
                         "Should we proceed with the proposed test?", cites)
        intake = card_brief.Intake(title=title, area="Weekly scout", reference=ctx.job["mission_id"], request=s.what,
                                   facts={"source_url": s.source_url, "metric": s.improves, "effort": s.effort,
                                          "estimated_cost": s.cost, "risk": s.risk, "proposed_test": s.test})
        cards.append(card.model_copy(update={"intake": intake}))
    return _finish(ctx, {**_raise(conn, app, cards[:MAX_CARDS]), "dropped": len(r.parsed.suggestions) - len(cards)})


# ---- c. model trial ------------------------------------------------------------------------------------------------

def _config_line(key: str) -> int | None:
    return next((i for i, line in enumerate((config.ROOT / "config.yaml").read_text().splitlines(), 1) if line.startswith(f"{key}:")), None)


def _trial_target(d: Draft) -> tuple[str, str]:
    """`role=<role> model=<model>` from draft.why, both checked."""
    m = re.search(r"\brole=(\S+)\s+model=(\S+)", d.why)
    if not m:
        raise ValueError("a model trial needs 'role=<role> model=<model>' in why")
    role, model = m.groups()
    roles = config.cfg()["models"]
    if role not in roles:
        raise ValueError(f"unknown role {role!r}; roles are {', '.join(roles)}")
    if model not in llm.PRICES and not re.fullmatch(r"local:[\w.:/-]+", model):
        raise ValueError(f"unknown model {model!r}; use one of {', '.join(llm.PRICES)} or local:<name>")
    if model == roles[role]:
        raise ValueError(f"{role} already uses {model}")
    return role, model


def _trial_card(conn, app: str, d: Draft) -> Card:
    role, model = _trial_target(d)
    plan = learn.trial(role, model, dry_run=True)
    if not plan["n"]:
        raise ValueError(f"no stored calls for {role} to replay yet")
    return Card(result=d.title, lane="system", theme=f"model_trial:{role}", cites=d.cites, lock_keys=[f"system:trial:{role}"], cooldown_days=7,
                why=f"{d.why} Replays {plan['n']} stored calls; worst case ${plan['worst_case_usd']:.2f} of the monthly Anthropic cap.",
                steps=[Step(type="trial.run", input={"role": role, "model": model})])


@jobs.handler("trial.run", gated=True)
def trial(ctx: jobs.Ctx) -> dict:
    role, model = ctx.input["role"], ctx.input["model"]
    res = learn.trial(role, model, dry_run=ctx.dry_run)
    if ctx.dry_run:
        return {"dry_run": True, **res}
    current, done = res["current_model"], res["replayed"]
    if not done:
        return _finish(ctx, {"trial": res, "note": "no replay succeeded; no card raised"})
    stored = [e["cost_usd"] for e in learn.examples(role, res["n"]) if e.get("cost_usd") is not None]
    line = _config_line("models")
    pct = lambda v: "unknown" if v is None else f"{v:.0%}"
    facts = (f"Quality: {pct(res['schema_valid'])} of replies valid, {pct(res['same_decision'])} same decision as the stored answer (now: the stored answer itself).\n"
             f"Cost per call: ${res['total_cost_usd'] / done:.4f} on {model} against ${statistics.mean(stored) if stored else 0:.4f} stored on {current}.\n"
             f"Speed: median {res['median_seconds']:.1f}s per call on {model} (the current model's speed was not recorded).")
    card = _decision(f"Move {role} to {model}?", f"model_choice:{role}", facts.replace("\n", " "),
                     f"Move {role} from {current} to {model}?\n\n{facts}\n\nA yes only records the choice. To apply it, change `{role}` in the `models:` "
                     f"mapping on line {line} of config.yaml.", [], on_yes={"subject": f"model_choice:{role}", "predicate": "model", "value": model})
    return _finish(ctx, {**_raise(ctx.conn, ctx.job["app"], [card]), "trial": res, "config_line": line})


templates.register(Template("retro.weekly", "Weekly review of the system itself: predictions against results, declines and holds. Proposes at most 3 wording or rule changes, each as a yes/no card.",
                            "One model call and, at most, three decision cards. Nothing changes until you answer yes to one of them.", (), _weekly("retro.run", "retro")))
templates.register(Template("scout.weekly", "Weekly search of release notes, rankings and watched repos for AI improvements that fit this system's weak points. At most 3 suggestions, each a yes/no card.",
                            "One model call with web search (at most 12 searches, inside the monthly Anthropic cap) and, at most, three decision cards.", (), _weekly("scout.run", "scout")))
templates.register(Template("models.trial", "Replays a role's stored calls through a candidate model and raises a card with quality, cost and speed. Put `role=<role> model=<model>` in why.",
                            "Replaying stored calls through the named model, inside the monthly cap, and one decision card. The model is not changed by code.", (), _trial_card))
