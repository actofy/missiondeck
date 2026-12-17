"""The CEO loop. Models return fixed-shape JSON; this module and the constitution decide what happens to it.

    python -m cc.brain --app demo [--dry-run] [--judge]
"""
import argparse
import json
from datetime import date, timedelta
from typing import Callable

from pydantic import BaseModel

from cc import card_brief
from cc import ask, config, constitution, db, growth, ideas, identity, learn, llm, missions, outreach, reels, registry, sources, templates
from cc.ideas import IdeaOut
from cc.missions import Card, Room
from cc.templates import Draft, DraftOut

CEO, CRITIC, LESSON = ("core/command-center/" + n for n in ("ceo.md", "critic.md", "lesson.md"))
MIN_SCORE = 8.0
INVESTIGATE = dict(max_steps=6, max_usd=0.40)  # the CEO's drill-down budget when it may query the database
# Per-lane result: (conn, mission_id) -> (value or None, sample). A lane adds its own here; judge_due prefers it
# to the scoreboard number.
RESULT_FNS: dict[str, Callable] = {"reels": reels.mission_result, "outreach": outreach.mission_result}
SOFT_LLM_ERRORS = (llm.Stopped, llm.CapExceeded, llm.Refused, llm.Truncated, RuntimeError)


class Proposals(BaseModel):
    binding: str
    evidence: list[str]
    drafts: list[DraftOut]
    ideas: list[IdeaOut]


class Score(BaseModel):
    index: int
    score: float
    reasons: list[str]


class Verdicts(BaseModel):
    scores: list[Score]


class Lesson(BaseModel):
    lesson: str


def _state():
    from cc import state  # built by another track; imported late so this module loads without it
    return state


def _ask(role: str, name: str, content: dict, schema, conn, *, app: str, mission_id: str | None = None,
         dry_run: bool = False, client=None, rules: bool = False, investigate: bool = False, max_tokens: int | None = None,
         label: str | None = None) -> llm.LLMResult:
    """Call the model. `rules` sends the Constitution with the role prompt, each from Langfuse or its draft file;
    `investigate` lets it run read-only queries first (the one tool, from ask.tools). `max_tokens` bounds the answer (and so the worst case)."""
    kw = dict(user_content=json.dumps(content, default=str), schema=schema, app=app, mission_id=mission_id, label=label or name, dry_run=dry_run,
              client=client, conn=conn, prompt_text=constitution.system_prompt(name, rules=rules, dry_run=dry_run), prompt_name=name,
              **({"max_tokens": max_tokens} if max_tokens else {}))
    if investigate:
        result = llm.ask(role, tools=ask.tools(config.db_path()), **INVESTIGATE, **kw)
        if not dry_run and result.parsed is None:
            raise llm.Truncated(f"Investigation stopped at {result.usage.get('stopped', 'its limit')} before a proposal was ready.")
        return result
    return llm.call(role, **kw)


def season_span(today: date, start: str, end: str) -> tuple[date, date]:
    """The occurrence of a season (MM-DD to MM-DD, year-wrap allowed) that is current or next."""
    sm, sd = (int(x) for x in start.split("-"))
    em, ed = (int(x) for x in end.split("-"))
    wraps = (sm, sd) > (em, ed)
    if wraps and (today.month, today.day) <= (em, ed):
        return date(today.year - 1, sm, sd), date(today.year, em, ed)
    span = (date(today.year, sm, sd), date(today.year + (1 if wraps else 0), em, ed))
    if today > span[1]:
        return date(today.year + 1, sm, sd), date(today.year + 1 + (1 if wraps else 0), em, ed)
    return span


def seasons_near(app: str, today: date | None = None, within: int = 30) -> list[dict]:
    """Seasons from the app config that are on now, or start within `within` days."""
    today = today or db.utcnow().date()
    out = []
    for s in config.apps()[app].get("seasons") or []:
        start, end = season_span(today, s["start"], s["end"])
        days = (start - today).days
        active = start <= today <= end
        if active or 0 <= days <= within:
            out.append({"name": s["name"], "note": s.get("note") or "", "start": start.isoformat(), "end": end.isoformat(),
                        "days_until": days, "active": active})
    return out


def season_cards(conn, app: str, today: date | None = None) -> list[Card]:
    """One decision card when a season starts within 14 days, or is already on, and no card exists for that occurrence."""
    cards = []
    for s in seasons_near(app, today, within=14):
        if s["days_until"] > 14:
            continue
        theme = f"season:{s['name']}:{s['start']}"
        if conn.execute("SELECT 1 FROM mission WHERE app=? AND theme=? AND status!='rejected'", (app, theme)).fetchone():
            continue
        when = "is on now" if s["active"] else f"starts in {s['days_until']} days"
        cards.append(Card(
            result=f"Plan the {s['name']} season", lane="decision", theme=theme,
            why=f"{s['name']} ({s['start'][5:]} to {s['end'][5:]}) {when}. {s['note']}".strip(),
            steps=[], question=(f"{s['name']} {when}. Should the next cards cover it "
                                f"({s['note'] or 'a seasonal push'})? A yes records the go-ahead; it posts nothing.")))
    return cards


def competitor_watch(conn, app: str) -> list[dict]:
    """Current competitor facts, and which of them changed against the previous value."""
    preds = ("name", "version", "rating_count", "screenshot_count")
    subjects = [r["subject"] for r in conn.execute(
        "SELECT DISTINCT subject FROM fact WHERE app=? AND subject LIKE 'competitor:%' ORDER BY subject", (app,))]
    out = []
    for subject in subjects:
        now, changed = {}, []
        for pred in preds:
            cur = conn.execute("SELECT value FROM fact WHERE app=? AND subject=? AND predicate=? AND valid_to IS NULL", (app, subject, pred)).fetchone()
            prev = conn.execute("SELECT value FROM fact WHERE app=? AND subject=? AND predicate=? AND valid_to IS NOT NULL ORDER BY valid_from DESC LIMIT 1",
                                (app, subject, pred)).fetchone()
            if cur:
                now[pred] = json.loads(cur["value"])
            if cur and prev and cur["value"] != prev["value"]:
                changed.append({"field": pred, "was": json.loads(prev["value"]), "now": json.loads(cur["value"])})
        out.append({"id": subject.split(":", 1)[1], "now": now, "changed": changed})
    return out


def _lanes_and_books(conn, app: str, spec: dict) -> dict:
    """The lanes that are on and the books eligible now (cc/lanes.py decides both). An app with no lanes file keeps its spec `lanes`."""
    try:
        from cc import lanes
        return lanes.planner_view(conn, app)
    except (ImportError, FileNotFoundError):
        return {"lanes": spec.get("lanes", [])}


def snapshot(conn, app: str) -> dict:
    """The model's only input: numbers, funnel, what is waiting and running, what was learned."""
    registry.load()
    st, spec = _state(), config.apps()[app]
    brief = lambda ms: [{"title": m["title"], "lane": m["lane"], "theme": m["theme"], "lock_keys": m["card"].get("lock_keys", [])} for m in ms]
    view = _lanes_and_books(conn, app, spec)
    lane_ids = [l["id"] if isinstance(l, dict) else l for l in view["lanes"]]
    return {"card_format": card_brief.WRITING_GUIDE, "app": app, "today": db.iso()[:10], "scoreboard": st.scoreboard(conn, app), "funnel": st.funnel(conn, app),
            "room": {**Room(conn, app).view(lane_ids), **ideas.view(conn, app, lane_ids)}, "ideas_stored": ideas.titles(conn, app),
            "running": brief(missions.list_running(conn, app)), "waiting": brief(missions.list_waiting(conn, app)),
            "lessons": missions.lessons(conn, app), **view, "themes": spec.get("themes", []),
            "templates": templates.catalog(), "sources": sources.available(conn),
            "seasons": seasons_near(app), "competitors": competitor_watch(conn, app), **growth.planner_feedback(conn, app)}


def _round(conn, app: str, snap: dict, room: Room, *, extra: list[Card], dry_run: bool, client, investigate: bool = False) -> dict:
    """Shared by morning and command: CEO, code review, critic, store the survivors that fit the free slots. A card that does
    not fit is not stored and not scored: it is listed under `skipped` with the reason."""
    out = {"proposed": [], "rejected": [], "ideas": [], "skipped": [], "dry_run": dry_run}
    if dry_run:
        out["snapshot"] = snap
        out["worst_case_usd"] = round(sum(_ask(r, n, snap, s, conn, app=app, dry_run=True, rules=True, investigate=inv).cost_usd
                                          for r, n, s, inv in (("ceo", CEO, Proposals, investigate), ("critic", CRITIC, Verdicts, False))), 4)
        return out
    known, board = _state().metric_ids(conn, app), snap["scoreboard"]

    def screen(cards: list[Card]) -> list[Card]:
        kept = []
        for c in cards:
            if reasons := constitution.review(conn, app, c, board, known):
                out["rejected"].append(missions.propose(conn, app=app, card=c, critic={"by": "code", "reasons": reasons}, status="rejected"))
            else:
                kept.append(c)
        return kept

    def store(c: Card, critic: dict, trace=None) -> None:
        if why := room.why_not(c):
            out["skipped"].append({"title": c.result, "reason": why})
        else:
            out["proposed"].append(missions.propose(conn, app=app, card=c, critic=critic, trace_id=trace))
            room.take(c)

    def twin(c: Card) -> str | None:
        """The same work is already open on a card (waiting, approved, running or paused): not stored, scored or paid for."""
        dup = missions.open_duplicate(conn, app, c)
        return f"the same work is already open on {dup}" if dup else None

    def fresh(cards: list[Card]) -> list[Card]:
        """A card whose title was rejected in the last 7 days does not come back, nor does one that repeats an open card: it is not stored, scored or paid for (REVIEW R89)."""
        kept = []
        for c in cards:
            if again := missions.recent_rejection(conn, app, missions.card_title(c)):
                out["skipped"].append({"title": c.result, "reason": f"rejected in the last {missions.REJECT_MEMORY_DAYS} days ({again})"})
            elif why := twin(c):
                out["skipped"].append({"title": c.result, "reason": why})
            else:
                kept.append(c)
        return kept

    for c in screen(fresh(extra)):
        store(c, {"by": "code", "reasons": []})
    asked = _ask("ceo", CEO, snap, Proposals, conn, app=app, client=client, rules=True, investigate=investigate)
    ceo, trace = asked.parsed, getattr(asked, "trace_id", None)
    out["binding"], out["evidence"] = ceo.binding, ceo.evidence
    out["ideas"] = ideas.store(conn, app, ceo.ideas)
    built = []
    for d in (o.to_draft() for o in ceo.drafts):  # models choose a template; code builds the card
        if again := missions.recent_rejection(conn, app, missions.card_brief.summary(d.title, missions.card_brief.TITLE_LIMIT)):
            out["skipped"].append({"title": d.title, "reason": f"rejected in the last {missions.REJECT_MEMORY_DAYS} days ({again})"})
            continue
        try:
            if snap.get("owner_request"):
                d = d.from_source("Today", owner_request=snap["owner_request"])
            else:
                d = d.from_source("Planner", trace)
            built.append(templates.build_card(conn, app, d))
        except ValueError as e:
            mid = missions.create(conn, app=app, lane="rejected", title=d.title[:80], card={"result": d.title, "template": d.template, "draft": d.model_dump()},
                                  theme=d.theme, status="rejected")
            conn.execute("UPDATE mission SET critic=? WHERE id=?", (missions.canonical({"by": "code", "reasons": [f"cannot build a {d.template} card: {e}"]}), mid))
            out["rejected"].append(mid)
    survivors = []
    for c in screen(built):  # no critic call for a card whose lane is already full
        if why := twin(c) or room.why_not(c, round_cap=False):
            out["skipped"].append({"title": c.result, "reason": why})
        else:
            survivors.append(c)
    if survivors:
        review = _ask("critic", CRITIC, {"snapshot": snap, "cards": [c.model_dump() for c in survivors]},
                      Verdicts, conn, app=app, client=client, rules=True)
        scores = {s.index: s for s in review.parsed.scores}
        ranked = sorted(enumerate(survivors), key=lambda p: -(scores[p[0]].score if p[0] in scores else 0))
        llm.annotate_receipt(conn, getattr(review, "receipt_id", None), "review", {
            "cards": len(survivors), "reordered": any(i != j for j, (i, _) in enumerate(ranked)),
            "held": sum(i not in scores or scores[i].score < MIN_SCORE for i in range(len(survivors))),
        })
        for i, c in ranked:
            s = scores.get(i) or Score(index=i, score=0, reasons=["the critic did not score this card"])
            critic = {"by": "model", "score": s.score, "reasons": s.reasons}
            if s.score < MIN_SCORE:
                out["rejected"].append(missions.propose(conn, app=app, card=c, critic=critic, status="rejected", trace_id=trace))
            else:
                store(c, critic, trace)
    return out


def _nothing_free(conn, app: str, room: Room) -> bool:
    return not (room.total_free() or room.decisions_free() or ideas.view(conn, app, [])["ideas_free_total"])


def morning(conn, app: str, dry_run: bool = False, client=None, investigate: bool = False) -> dict:
    if identity.kind(conn, app) == "outreach":
        return {"proposed": [], "rejected": [], "ideas": [], "skipped": ["an outreach app is scouted on its own"], "dry_run": dry_run}
    if not dry_run:
        ideas.expire(conn, app)
    room = Room(conn, app)
    if _nothing_free(conn, app, room) and not dry_run:
        return {"proposed": [], "rejected": [], "stopped": "the queue is full"}
    snap = snapshot(conn, app)
    extra = constitution.gate_cards(conn, app, snap["scoreboard"]) + season_cards(conn, app)
    return _round(conn, app, snap, room, extra=extra, dry_run=dry_run, client=client, investigate=investigate)


def command(conn, app: str, text: str, client=None) -> dict:
    """The owner's request goes through the same CEO, review and critic path as every other card."""
    ideas.expire(conn, app)
    room = Room(conn, app)
    if _nothing_free(conn, app, room):
        return {"proposed": [], "rejected": [], "stopped": "the queue is full"}
    snap = {**snapshot(conn, app), "owner_request": text}
    return _round(conn, app, snap, room, extra=[], dry_run=False, client=client)


def promote(conn, app: str, mission_id: str, client=None) -> str:
    """Turn an idea into a card the way a draft becomes one: build from its template, the Constitution's review, then the critic.
    The idea row becomes the card (waiting) or a rejected row with the reasons. Raises ValueError, in plain words, when it
    is not an idea any more, a slot is not free, the card cannot be built or it did not pass; the row is then not a card."""
    ideas.expire(conn, app)
    row = conn.execute("SELECT * FROM mission WHERE id=? AND app=?", (mission_id, app)).fetchone()
    if row is None:
        raise KeyError(mission_id)
    if row["status"] != "idea":
        raise ValueError("this is not an open idea any more" + (" (it expired after a week)" if row["status"] == "expired" else ""))
    try:
        card = templates.build_card(conn, app, Draft.model_validate(json.loads(row["card"])["draft"])).from_source("Queue · Ideas", mission_id)
    except ValueError as e:
        raise ValueError(f"this idea cannot become a card yet: {e}")
    if why := Room(conn, app).why_not(card):
        raise ValueError(f"No free slot, so it stays an idea: {why}. Answer one of those first.")

    def settle(status: str, critic: dict, trace=None) -> None:
        now = db.iso()
        conn.execute("UPDATE mission SET status=?, lane=?, theme=?, card=?, card_sig=?, critic=?, trace_id=?, updated_at=? WHERE id=?",
                     (status, card.lane, card.theme, missions.canonical(card.model_dump()), missions.card_sig(card.model_dump()), missions.canonical(critic), trace, now, mission_id))
        if critic.get("score") is not None:
            learn.log_outcome(conn, mission_id, "proposed", score=critic["score"], **({"asked_by_owner": True} if critic.get("asked_by_owner") else {}))

    if reasons := constitution.review(conn, app, card, _state().scoreboard(conn, app), _state().metric_ids(conn, app)):
        settle("rejected", {"by": "code", "reasons": reasons})
        raise ValueError("The review turned it down: " + "; ".join(reasons))
    asked = _ask("critic", CRITIC, {"snapshot": snapshot(conn, app), "cards": [card.model_dump()]}, Verdicts, conn, app=app, client=client, rules=True)
    s = next((x for x in asked.parsed.scores if x.index == 0), None) or Score(index=0, score=0, reasons=["the critic did not score this card"])
    critic = {"by": "model", "score": s.score, "reasons": s.reasons, "asked_by_owner": True}  # the owner asked for this card: the score sits on it, the owner decides
    settle("waiting", critic, getattr(asked, "trace_id", None))
    return mission_id


def owner_critic(conn, mission_id: str) -> dict:
    """The score a card the owner asked for was given and the pass mark, for the answer that tells the owner at once."""
    row = conn.execute("SELECT critic FROM mission WHERE id=?", (mission_id,)).fetchone()
    return {"score": (json.loads(row["critic"]) if row and row["critic"] else {}).get("score"), "pass_mark": MIN_SCORE}


HELD_DAYS = 7  # "held by the critic this week"
JUDGE_GRACE_DAYS = 14  # a result with no fresh number this long after its decide-on date closes as inconclusive


def held(conn, app: str, days: int = HELD_DAYS) -> list[dict]:
    """Cards the critic scored under the pass mark in the last `days`, newest first, still stored as `rejected`. Read only. A card the code review turned
    down, or one that could not be built, is not here: those have no score, and sending them on would skip a rule, not an opinion."""
    since = db.iso(db.utcnow() - timedelta(days=days))
    out = []
    for r in conn.execute("SELECT id, lane, title, critic, created_at, updated_at, template FROM mission WHERE app=? AND status='rejected' AND critic IS NOT NULL "
                          "AND COALESCE(updated_at, created_at)>=? ORDER BY COALESCE(updated_at, created_at) DESC", (app, since)):
        c = json.loads(r["critic"])
        if c.get("by") != "model" or c.get("score") is None or c.get("released_by_owner"):
            continue
        out.append({"id": r["id"], "title": r["title"], "lane": r["lane"], "template": r["template"], "score": c["score"], "pass_mark": MIN_SCORE,
                    "reasons": [str(x) for x in c.get("reasons") or []][:6], "at": r["updated_at"] or r["created_at"]})
    return out


def release_held(conn, mission_id: str) -> dict:
    """The owner's "Send it to me anyway": a card the critic held moves to Waiting on you, with the score and reasons kept and a ledger line. It still
    needs his yes before anything runs. Raises KeyError (no such card) or ValueError in plain words (not held by the critic, or no free slot)."""
    from cc import ledger
    row = conn.execute("SELECT * FROM mission WHERE id=?", (mission_id,)).fetchone()
    if row is None:
        raise KeyError(mission_id)
    critic = json.loads(row["critic"]) if row["critic"] else {}
    if row["status"] != "rejected" or critic.get("by") != "model" or critic.get("score") is None:
        raise ValueError("Only a card the critic held can be sent this way.")
    card = missions._card(conn, mission_id)
    if why := Room(conn, row["app"]).why_not(card, round_cap=False):
        raise ValueError(f"No free slot, so it stays held: {why}. Answer one of those first.")
    critic = {**critic, "released_by_owner": True, "asked_by_owner": True}
    conn.execute("UPDATE mission SET status='waiting', critic=?, updated_at=? WHERE id=?", (missions.canonical(critic), db.iso(), mission_id))
    ledger.emit(conn, mission_id, "you", f"You sent it to the Queue although the critic held it (score {critic['score']:g} of {MIN_SCORE:g}).")
    learn.log_outcome(conn, mission_id, "proposed", score=critic["score"], asked_by_owner=True)
    return {"ok": True, "id": mission_id, "status": "waiting", "score": critic["score"], "pass_mark": MIN_SCORE}


def judge_due(conn, app: str, client=None) -> list[str]:
    """Judge running missions whose decide-on date has passed: with the lane's own result function when it has one,
    else with the number as the scoreboard states it."""
    numbers = {n["key"]: n for n in _state().scoreboard(conn, app)["numbers"]}
    from cc import product, release_checks
    today, judged = db.iso()[:10], release_checks.review_due(conn, app)
    for m in missions.list_running(conn, app):
        card = m["card"]
        if not card.get("decide_on") or card["decide_on"] > today:
            continue
        late = card["decide_on"] < db.iso(db.utcnow() - timedelta(days=JUDGE_GRACE_DAYS))[:10]  # a measurement that never arrives must not hold the card forever
        if not missions.work_delivered(conn, m["id"], card):
            continue  # an old decide-on date is never evidence that the approved work ran
        if product.requires_release(card):
            continue  # release_checks handles these with feature-specific proof
        elif fn := RESULT_FNS.get(m["lane"]):
            value, sample = fn(conn, m["id"])
        elif (n := numbers.get(card.get("target_metric") or "")) and n.get("fresh") is not False:
            value, sample = n["value"], n["sample"] or 0
        else:
            value = None
        if value is None:
            if late:
                missions.finish(conn, m["id"], {"summary": f"Inconclusive: no fresh measurement came within {JUDGE_GRACE_DAYS} days of {card['decide_on']}."}, "inconclusive")
                judged.append(m["id"])
            continue
        verdict = missions.judge(conn, m["id"], value, sample)
        judged.append(m["id"])
        facts = {"mission": m["title"], "result": card.get("result"), "verdict": verdict, "value": value, "sample": sample,
                 "baseline": card.get("baseline"), "success_at": card.get("success_at"), "kill_at": card.get("kill_at")}
        try:
            missions.set_lesson(conn, m["id"], _ask("worker", LESSON, facts, Lesson, conn, app=app, mission_id=m["id"], client=client).parsed.lesson)
        except SOFT_LLM_ERRORS:
            pass  # the verdict stands without a lesson
    growth.lessons_to_rules(conn, app)  # each lesson and each owner decline becomes a rule the planner reads (REVIEW R89)
    return judged


def brief_md(conn, app: str) -> str:
    sb = _state().scoreboard(conn, app)
    lines = [f"# {app}: daily brief, {db.iso()[:10]}", "", f"**Binding number:** {sb['binding']['key']}. {sb['binding']['why']}", "", "## Five numbers"]
    for n in sb["numbers"][:5]:
        lines.append(f"- {n['label']}: {n['value']} {n['unit']}" + ("" if n["fresh"] else " (stale)"))
    waiting = [f"- {m['title']} ({m['lane']})" for m in missions.list_waiting(conn, app)]
    lines += ["", "## Cards waiting for you"] + (waiting or ["- none"])
    lines += ["", "## Running"]
    for m in missions.list_running(conn, app):
        left = m["card"].get("days", 1) - missions.current_day(conn, m["id"])
        lines.append(f"- {m['title']}: {left} day(s) left")
    since = db.iso(db.utcnow() - timedelta(days=1))
    lines += ["", "## Results since yesterday"]
    done = [m for m in missions.list_results(conn, app) if m["updated_at"] >= since]
    lines += [f"- {m['title']}: {m['verdict'] or missions._result_line(m['status'], json.loads(m['result'] or '{}'), None)}" + (f". {m['lesson']}" if m["lesson"] else "")
              for m in done]
    day = (db.utcnow().date() - timedelta(days=1)).isoformat()
    posted = conn.execute("SELECT id, channel FROM post WHERE app=? AND status='posted' AND substr(COALESCE(posted_at, scheduled_at),1,10)=? ORDER BY channel",
                          (app, day)).fetchall()
    lines += ["", "## Yesterday's posts"]
    lines += [f"- {r['channel']} ({r['id']}): Pull this post" for r in posted] or ["- none"]
    lines += ["", "## Gates"]
    for g in sb["gates"]:
        eta = "open" if g["open"] else "no date" if g["eta_days"] is None else f"opens in about {g['eta_days']} days"
        lines.append(f"- {g['label']}: {g['have']} of {g['need']}, {eta}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="cc.brain")
    ap.add_argument("--app", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--investigate", action="store_true", help="let the CEO run read-only queries before it drafts")
    args = ap.parse_args(argv)
    if args.judge and args.dry_run:
        ap.error("--judge has no dry run")
    with db.connect() as conn:
        db.init_db(conn)
        result = judge_due(conn, args.app) if args.judge else morning(conn, args.app, dry_run=args.dry_run, investigate=args.investigate)
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
