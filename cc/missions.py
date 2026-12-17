"""Mission cards and the approval gate. A yes binds to the exact card (its signature); any edit voids it."""
import hashlib
import json
import re
import uuid
from datetime import date, datetime, timedelta

from pydantic import BaseModel, Field, model_validator

from cc import card_brief, config, db, learn, ledger, states, tplset, workflow

STOP_REASON = states.STOP  # authorize's answer while the stop switch is on; the runner leaves such a job queued
LATER_HOURS = 24
SPEND_TOLERANCE = 0.005  # dollars: spend this close to the card's maximum counts as equal to it


class Step(BaseModel):
    type: str
    input: dict = {}
    publishes: bool = False


class Buy(BaseModel):
    provider: str
    what: str
    why: str
    unit_price: str
    max_usd: float = Field(ge=0)


class Publish(BaseModel):
    channel: str
    count: int  # per day when the card runs more than one day


class Card(BaseModel):
    intake: card_brief.Intake | None = None
    result: str
    lane: str
    theme: str | None = None
    why: str
    cites: list[str] = []
    steps: list[Step]
    buys: list[Buy] = []
    publishes: list[Publish] = []
    days: int = Field(default=1, ge=1, le=14)
    checks: list[str] = []
    target_metric: str | None = None
    baseline: float | None = None
    min_sample: int | None = None
    success_at: float | None = None
    kill_at: float | None = None
    target: float | None = None  # an outside standard for this length: shown beside the result, never a pass or stop line
    basis: str | None = None  # where baseline, success_at and kill_at came from, in words (set on watch-measure cards)
    decide_on: str | None = None
    lock_keys: list[str] = []
    cooldown_days: int = 14
    show_me_first: bool = False
    question: str | None = None  # set only on a decision card (no steps)
    template: str | None = None  # the template that built it (set by templates.build_card)
    template_version: int | None = None  # the version of that template's settings the card was made from (0 = the defaults)
    run: dict | None = None  # how it runs: the template's effective settings when it was made (cc/tplset.py); a card without one runs on the defaults
    on_yes: dict | None = None  # a decision's yes records this fact: {"subject", "predicate", "value"}; code never changes anything else
    creative: dict | None = None  # optional blueprint shown before approval: a reel, or an outreach series (kind "outreach")
    completion: workflow.Completion | None = Field(default=None, exclude_if=lambda x: x is None)
    stamp: dict | None = Field(default=None, exclude_if=lambda x: x is None)  # REVIEW R36: the models and prompts the yes was given for
    engineering: dict | None = None  # optional Product/Engineering blueprint (root_cause, files, plan, tests, agent_prompt, linear, shipped)

    def from_source(self, area: str, reference: str | None = None, *, request: str | None = None, **facts: str):
        intake = card_brief.Intake(area=area, reference=reference, request=request or self.intake.request or self.result, facts=facts)
        return self.model_copy(update={"intake": intake})

    @model_validator(mode="after")
    def _steps_or_question(self):
        if self.intake is None:
            self.intake = card_brief.Intake(request=self.result)
        if not self.steps and not self.question:
            raise ValueError("a card with no steps must have a question")
        if self.steps and all(s.input.get("armed") for s in self.steps):
            raise ValueError("A plan with conditional jobs needs a scheduled step to start them.")
        if self.completion and not self.steps:
            raise ValueError("Outcome checks require a runnable plan.")
        if self.completion and any(c.step is not None and (c.step >= len(self.steps) or self.steps[c.step].input.get("armed")) for c in self.completion.checks):
            raise ValueError("Outcome evidence must refer to a scheduled step on this card.")
        return self


def canonical(card: dict) -> str:
    return json.dumps(card, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def card_sig(card: dict) -> str:
    return hashlib.sha256(canonical(card).encode()).hexdigest()


def create(conn, *, app: str, lane: str, title: str, card: dict, theme: str | None = None,
           status: str = "waiting", parent_id: str | None = None) -> str:
    from cc import identity
    mid, now = "m_" + uuid.uuid4().hex[:10], db.iso()
    conn.execute(
        "INSERT INTO mission(id,app,user_id,lane,theme,title,status,card,card_sig,parent_id,created_at,updated_at,template) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (mid, app, identity.USER_ID, lane, theme, title, status, canonical(card), card_sig(card), parent_id, now, now, card.get("template")),
    )
    return mid


def _get(conn, mission_id: str):
    row = conn.execute("SELECT * FROM mission WHERE id=?", (mission_id,)).fetchone()
    if row is None:
        raise KeyError(mission_id)
    return row


get = _get  # public name; _get stays for the callers not moved yet


def stamp_of(conn, card: dict, app: str) -> dict | None:
    """REVIEW R36: the model each role of this card's template resolves to, and a hash of each prompt it can use. None for a card with no template."""
    from cc import config, llm, prompt_catalog, tplset
    tpl = card.get("template")
    if not tpl or tpl not in tplset.PROFILE or tpl.startswith(("billing.", "decision.")):  # signed-plan flows compare their own signatures: left as they were
        return None
    over = (tplset.run_of(conn, card) or {}).get("models") or {}
    models = {r: over.get(r) or config.cfg()["models"].get(r) for r in tplset.roles(tpl)}
    prompts = {}
    for name, _area, _use, templates, _sched in prompt_catalog.named(app):
        if tpl in templates:
            try:
                prompts[name] = hashlib.sha256(llm.resolve_prompt(name, offline=True)[0].encode()).hexdigest()[:16]
            except llm.PromptUnavailable:
                pass
    return {"models": models, "prompts": prompts}


def stamp_drift(conn, card: dict, app: str) -> str | None:
    """REVIEW R36: a plain-words reason when the model or prompt now differs from the stamp on the approved card (None: same, or an old card with no stamp)."""
    was = card.get("stamp")
    if not was:
        return None
    now = stamp_of(conn, card, app) or {}
    for kind in ("models", "prompts"):
        for k, v in (was.get(kind) or {}).items():
            if (now.get(kind) or {}).get(k) != v:
                return f"The {kind[:-1]} for {k} {states.DRIFT}. Look at the card again, then approve it again."
    return None


def _approve(conn, mission_id: str, m, sig: str, now: str, stamp: bool = True) -> str:
    """The approval write. A card with a template gets its stamp, so the signature the yes binds covers the models and prompts too (REVIEW R36)."""
    card = json.loads(m["card"])
    if stamp and (st := stamp_of(conn, card, m["app"])):
        card["stamp"] = st
        sig = card_sig(card)
        conn.execute("UPDATE mission SET card=?, card_sig=? WHERE id=?", (canonical(card), sig, mission_id))
    conn.execute("UPDATE mission SET status='approved', approved_sig=?, approved_at=?, updated_at=? WHERE id=?", (sig, now, now, mission_id))
    return sig


def decide(conn, mission_id: str, action: str, sig: str, reason: str | None = None, *, answer_only: bool = False, _approval_source: str | None = None, stamp: bool = False) -> str:
    """Record the owner's answer; returns the mission's new status. Raises KeyError (no such mission) or ValueError
    (bad action, mission not waiting, or `sig` is not the signature of the card as stored now). `stamp` (the owner's own yes from the web route) binds
    the resolved models and prompts into the card (REVIEW R36)."""
    m = _get(conn, mission_id)
    if action not in ("yes", "no", "later", "back"):
        raise ValueError(f"unknown action {action!r}")
    if m["status"] not in ("waiting", "draft"):
        raise ValueError(f"mission is {m['status']}, not waiting")
    now = db.iso()
    if action == "yes":
        if sig != card_sig(json.loads(m["card"])):
            raise ValueError("card changed since it was shown; review it again")
        from cc import decision_work, preflight
        raw = json.loads(m["card"])
        if not answer_only and raw.get("question") and not raw.get("steps") and decision_work.suggestion(raw) != "answer":
            raise ValueError("Choose a workflow for this decision and review its steps before approving, or explicitly record the answer only.")
        if why := preflight.why_not(preflight.check(conn, json.loads(m["card"]), m["app"])):
            raise ValueError(f"It cannot run yet. {why}")
        if dup := open_duplicate(conn, m["app"], raw, exclude=mission_id, statuses=("approved", "running", "paused")):
            raise ValueError(f"The same work is already open on {dup}.")
        if answer_only:
            db.set_setting(conn, "decision.answeronly." + mission_id, sig)
        sig = _approve(conn, mission_id, m, sig, now, stamp=stamp and not (_approval_source or m["parent_id"]))  # signed plans and the tasks a signed plan makes keep their own signature
        if fact := json.loads(m["card"]).get("on_yes"):
            db.set_fact(conn, m["app"], fact["subject"], fact["predicate"], fact["value"], now, "owner")
        learn.log_outcome(conn, mission_id, "decided", answer="yes", reason=reason)
        ledger.emit(conn, mission_id, "you", f"Approved under the signed plan of {_approval_source}." if _approval_source else "You said yes")
        return "approved"
    if action == "no":
        conn.execute("UPDATE mission SET status='declined', decline_reason=?, updated_at=? WHERE id=?", (reason, now, mission_id))
        learn.log_outcome(conn, mission_id, "decided", answer="no", reason=reason)
        ledger.emit(conn, mission_id, "you", "You said no" + (f": {reason}" if reason else ""))
        return "declined"
    if action == "back":
        if not (m["cooldown_until"] and m["cooldown_until"] > now):
            raise ValueError("This card is not set aside.")
        conn.execute("UPDATE mission SET cooldown_until=NULL, updated_at=? WHERE id=?", (now, mission_id))
        return "waiting"
    until = db.iso(db.utcnow() + timedelta(hours=LATER_HOURS))
    conn.execute("UPDATE mission SET cooldown_until=?, updated_at=? WHERE id=?", (until, now, mission_id))
    ledger.emit(conn, mission_id, "you", "You said later")
    return m["status"]


def pin(conn, mission_id: str, on: bool = True) -> str | None:
    """Pin a card to the top of its Queue column, or unpin it. A view mark only: the card, its signature and its status stay as they are.
    Returns when it was pinned (pinning again keeps the first time), or None once unpinned. Raises KeyError (no such mission)."""
    m = _get(conn, mission_id)
    at = (m["pinned_at"] or db.iso()) if on else None
    conn.execute("UPDATE mission SET pinned_at=? WHERE id=?", (at, mission_id))
    return at


def set_plan(conn, mission_id: str, run: dict) -> dict:
    """The owner changes how a waiting card runs (`run` is laid over the card's settings). The card's signature changes with it, so only a yes
    given after this one counts. Raises KeyError (no such mission) or ValueError (not waiting, nothing to plan, a setting is wrong).
    Returns the stored card."""
    m = _get(conn, mission_id)
    if m["status"] != "waiting":
        raise ValueError(f"mission is {m['status']}: the plan can only change while it waits for your yes")
    card = json.loads(m["card"])
    if not card.get("steps"):
        raise ValueError("This card is a question: there is no plan to change.")
    old = tplset.run_of(conn, card)
    new = tplset.validate(card.get("template"), run, old, conn)
    diff = tplset.changes(card.get("template"), old, new)
    if not diff and card.get("run") == new:
        return card
    card.update(run=new, show_me_first=new["show_me_first"])
    if new.get("agent") != old.get("agent"):  # the agent step goes in or out with the setting
        card["steps"] = tplset.with_agent_steps(card["steps"], bool(new["agent"]))
    conn.execute("UPDATE mission SET card=?, card_sig=?, updated_at=? WHERE id=?", (canonical(card), card_sig(card), db.iso(), mission_id))
    ledger.emit(conn, mission_id, "you", "You changed the plan: " + ("; ".join(diff) if diff else "saved the settings as they are"))
    return card


# Thinking-only system missions the owner has said may run without a yes each time: they read, think and raise decision cards.
AUTO_APPROVED = ("retro.weekly", "scout.weekly")


def auto_approve(conn, mission_id: str, reason: str) -> None:
    """Approve a waiting mission by standing rule. Works only for a `system` mission built from a template in AUTO_APPROVED that
    buys and publishes nothing; anything else raises ValueError. Who approved is written in the critic column, not the card."""
    m = _get(conn, mission_id)
    card = json.loads(m["card"])
    if m["lane"] != "system" or card.get("template") not in AUTO_APPROVED or card.get("buys") or any(s.get("publishes") for s in card.get("steps", [])):
        raise ValueError(f"mission {mission_id} is not a thinking-only system mission; only the owner can approve it")
    if m["status"] not in ("waiting", "draft"):
        raise ValueError(f"mission is {m['status']}, not waiting")
    now = db.iso()
    critic = {**json.loads(m["critic"] or "{}"), "approved_by": f"standing rule: thinking-only system mission ({reason})"}
    conn.execute("UPDATE mission SET status='approved', approved_sig=?, approved_at=?, critic=?, updated_at=? WHERE id=?",
                 (card_sig(card), now, canonical(critic), now, mission_id))


def authorize(conn, job_row, mutate: bool = True) -> tuple[bool, str]:
    """May this job run? Only if its mission is approved or running, the approved card is the card as it stands,
    the stop switch is off, and the job type is one of the card's steps. With mutate=False (a runner dry run) it only
    answers: a mission is not paused as a side effect."""
    if db.get_setting(conn, "stop") == "1":
        return False, STOP_REASON
    if not job_row["mission_id"]:
        return False, "job has no mission"
    m = conn.execute("SELECT * FROM mission WHERE id=?", (job_row["mission_id"],)).fetchone()
    if m is None or m["app"] != job_row["app"]:
        return False, "mission not found in this workspace"
    card = json.loads(m["card"])
    steps = [x for x in card.get("steps", []) if x.get("type") == job_row["type"]]
    publishing = any(x.get("publishes") for x in steps)
    hold = states.split(m["pause_reason"])[0] if m["status"] == "paused" else None
    preview_stage = (hold == "preview" and not publishing) or hold == "ask"
    if m["status"] not in ("approved", "running") and not preview_stage:
        return False, f"mission is {m['status']}"
    if not m["approved_sig"] or m["approved_sig"] != card_sig(card):
        return False, "card changed after approval"
    if not steps:
        return False, f"step {job_row['type']!r} is not on the approved card"
    has_pr = conn.execute("SELECT 1 FROM job WHERE mission_id=? AND json_valid(output) AND json_extract(output,'$.pr_url') IS NOT NULL LIMIT 1", (m["id"],)).fetchone()  # the approved work is done: the rest only watches
    if not has_pr and (why := stamp_drift(conn, card, m["app"])):  # REVIEW R36
        if mutate:
            reapprove(conn, m["id"], why)
        return False, why
    key=job_row["idem_key"] or ""
    if re.fullmatch(re.escape(m["id"])+r":(?:end|[0-9]+):[0-9]+:.+",key):
        match = next((p for p in planned_jobs(m["id"],card) if p[0] == key), None)
        if match is None:
            return False, "Step is outside the approved execution cycle."
        _, seq, kind, inp = match
        if job_row["type"] != kind or job_row["seq"] != seq or json.loads(job_row["input"] or "{}") != inp:
            return False, "Step inputs differ from the approved plan."
    ok, why = limits_ok(conn, m, job_row)
    if not ok and (m["status"] == "running" or preview_stage) and mutate:  # a card at its look is paused too: Resume then sends it back to the hold
        pause(conn, m["id"], why)
    return ok, why if not ok else "ok"


def reapprove(conn, mission_id: str, why: str) -> None:
    """The prompt or model changed after the yes: the card goes back to waiting with its approval cleared, so the owner looks and says yes again.
    Its unfinished steps are set aside (their keys freed) and queue again from the new yes; steps already done stay done."""
    if conn.execute("UPDATE mission SET status='waiting', approved_sig=NULL, pause_reason=NULL, updated_at=? WHERE id=? AND status IN ('approved','running','paused')",
                    (db.iso(), mission_id)).rowcount:
        conn.execute("UPDATE job SET status='canceled', idem_key='~'||idem_key, updated_at=? WHERE mission_id=? AND status IN ('queued','paused') AND idem_key IS NOT NULL",
                     (db.iso(), mission_id))
        ledger.emit(conn, mission_id, "pause", f"{why} It is back in your queue.")


def _publish_types(card: dict) -> list[str]:
    return [x["type"] for x in card.get("steps", []) if x.get("publishes")]


def _done_publishes(conn, channel: str, types: list[str], mission_id: str | None = None, day: str | None = None) -> int:
    """Posts on `channel` made by completed publishing jobs: each job counts its input.count (1 when absent)."""
    sql = (f"SELECT COALESCE(SUM(COALESCE(json_extract(input,'$.count'),1)),0) FROM job WHERE status='done' AND dry_run=0 "
           f"AND (json_extract(input,'$.channel')=? OR EXISTS(SELECT 1 FROM json_each(job.input,'$.channels') WHERE value=?)) "
           f"AND type IN ({','.join('?' * len(types))})")
    args: list = [channel, channel, *types]
    if mission_id:
        sql, args = sql + " AND mission_id=?", args + [mission_id]
    if day:
        sql, args = sql + " AND substr(updated_at,1,10)=?", args + [day]
    return conn.execute(sql, args).fetchone()[0]


def limits_ok(conn, mission_row, job_row) -> tuple[bool, str]:
    """The card's limits (spend per provider, channels and counts) and the hard limits in config, for one job."""
    card, hard = json.loads(mission_row["card"]), limits_for(conn, mission_row["app"])
    allowed = {}
    for b in card.get("buys", []):
        allowed[b["provider"]] = allowed.get(b["provider"], 0.0) + b["max_usd"]
    inp = json.loads(job_row["input"] or "{}")
    spent = {r["provider"]: r["usd"] for r in conn.execute("SELECT provider, SUM(usd) AS usd FROM spend WHERE mission_id=? GROUP BY provider", (mission_row["id"],))}
    for provider, usd in spent.items():
        if provider != "anthropic" and usd > allowed.get(provider, 0.0) + SPEND_TOLERANCE:  # anthropic is governed by the global monthly cap
            return False, f"spend with {provider} is ${usd:.2f}, card allows ${allowed.get(provider, 0.0):.2f}"
    for b in inp.get("buys", []):  # a step that would buy (a free source asks for 0) needs something left; spending exactly the maximum is fine for every other step
        provider = str(b.get("provider", "")).lower()
        if b.get("max_usd", 0) > 0 and provider != "anthropic" and spent.get(provider, 0.0) >= allowed.get(provider, 0.0) - SPEND_TOLERANCE:
            return False, f"nothing is left to buy from {provider}: card allows ${allowed.get(provider, 0.0):.2f}, spent ${spent.get(provider, 0.0):.2f}"
    if card.get("steps") and (card.get("run") or card.get("template")):  # Claude money for this card, checked between jobs; the monthly cap (llm._gate) is separate and is never raised by this
        cap = float(tplset.run_of(conn, card)["claude_max_usd"])
        used = spent.get("anthropic", 0.0)  # lifetime spend of the card: a Resume never refills it (raise_limit is the only way up)
        if used > 0 and used >= cap - SPEND_TOLERANCE:
            return False, own_limit_text(used, cap)
    types = _publish_types(card)
    channels = inp.get("channels") or ([inp["channel"]] if inp.get("channel") else [])
    publishing, n = job_row["type"] in types, inp.get("count") or 1
    if publishing and not channels:
        return False, "publishing step names no channel"
    per_day = {p["channel"]: p["count"] for p in card.get("publishes", [])}
    for channel in channels:
        if channel not in per_day:
            return False, f"channel {channel!r} is not on the card"
        if publishing:
            allowed = per_day[channel] * card.get("days", 1)
            if _done_publishes(conn, channel, types, mission_row["id"]) + n > allowed:
                return False, f"{channel}: card allows {allowed} posts, all done"
            if channel not in STORE_CHANNELS and _done_publishes(conn, channel, types, day=db.iso()[:10]) + n > hard["posts_per_platform_per_day"]:  # R33: store writes are not social posts
                return False, f"{channel}: daily limit of {hard['posts_per_platform_per_day']} posts reached"
    if mission_row["status"] == "running" and running_slots(conn, mission_row["id"]) + 1 > hard["running_missions"]:
        return False, slot_wait_reason(hard["running_missions"])  # R24: the one reason string the slot waiter recognises
    return True, "ok"


def pause(conn, mission_id: str, reason: str) -> None:
    if conn.execute("UPDATE mission SET status='paused', pause_reason=?, updated_at=? WHERE id=? AND status NOT IN ('done','killed','declined','expired','rejected')", (reason, db.iso(), mission_id)).rowcount:
        ledger.emit(conn, mission_id, "pause", reason)


def locked(conn, keys: list[str]) -> list[str]:
    """The subset of `keys` held right now by a live (unexpired) lock."""
    now = db.iso()
    return [k for k in keys if conn.execute("SELECT 1 FROM mission_lock WHERE lock_key=? AND until>?", (k, now)).fetchone()]


def lock_until(card: Card) -> str:
    """A card's locks last until its decide-on date (R31: a 28-day read behind a 14-day lock lets a second card touch the same field), or the cooldown if that is later."""
    until = db.utcnow() + timedelta(days=card.cooldown_days)
    try:
        until = max(until, datetime.fromisoformat(card.decide_on[:10]).replace(tzinfo=until.tzinfo) + timedelta(days=1))
    except (TypeError, ValueError):
        pass
    return db.iso(until)


def acquire_locks(conn, mission_id: str, keys: list[str], until: str) -> None:
    """All-or-nothing: take every key for `mission_id` until `until`, or raise ValueError naming keys another mission holds."""
    now = db.iso()
    with db.tx(conn):
        held = [r["lock_key"] for r in conn.execute(
            f"SELECT lock_key FROM mission_lock WHERE until>? AND mission_id!=? AND lock_key IN ({','.join('?' * len(keys))})",
            (now, mission_id, *keys)).fetchall()] if keys else []
        if held:
            raise ValueError(f"locked by another mission: {', '.join(held)}")
        for k in keys:
            conn.execute("INSERT INTO mission_lock(lock_key,mission_id,until) VALUES(?,?,?) "
                         "ON CONFLICT(lock_key) DO UPDATE SET mission_id=excluded.mission_id, until=excluded.until", (k, mission_id, until))


# ---- lifecycle -------------------------------------------------------------------------------------------------

def _dicts(rows) -> list[dict]:
    out = []
    for r in rows:
        d = dict(r)
        d["card"] = json.loads(d["card"])
        d["critic"] = json.loads(d["critic"]) if d["critic"] else None
        out.append(d)
    return out


def _card(conn, mission_id: str) -> Card:
    return Card.model_validate_json(_get(conn, mission_id)["card"])


REJECT_MEMORY_DAYS = 7  # a rejected card does not come back under the same title inside this many days (REVIEW R89)


def card_title(card: Card, title: str | None = None) -> str:
    return card_brief.summary(title or card.intake.title or card.intake.request, card_brief.TITLE_LIMIT)


def recent_rejection(conn, app: str, title: str, days: int = REJECT_MEMORY_DAYS) -> str | None:
    """The id of a card with this title rejected in the last `days` (still rejected: one the owner sent on is not counted), or None."""
    since = db.iso(db.utcnow() - timedelta(days=days))
    row = conn.execute("SELECT id FROM mission WHERE app=? AND status='rejected' AND created_at>=? AND (title=? OR title=?) ORDER BY created_at DESC LIMIT 1",
                       (app, since, title, title[:80])).fetchone()
    return row["id"] if row else None


def propose(conn, *, app: str, card: Card, critic: dict | None = None, title: str | None = None, status: str = "waiting",
            trace_id: str | None = None) -> str:
    """Store a card for the owner (status `waiting`; the brain passes `rejected` for cards that failed review).
    `trace_id` is the Langfuse trace of the model call that wrote it, so later outcomes can be scored on it.
    A card rejected again under a title already rejected this week is not stored twice: the earlier row's id comes back."""
    if status == "rejected" and (again := recent_rejection(conn, app, card_title(card, title))):
        return again
    mid = create(conn, app=app, lane=card.lane, title=card_title(card, title), card=card.model_dump(), theme=card.theme, status=status)
    if critic is not None:
        conn.execute("UPDATE mission SET critic=? WHERE id=?", (canonical(critic), mid))
    if trace_id:
        conn.execute("UPDATE mission SET trace_id=? WHERE id=?", (trace_id, mid))
    if critic and critic.get("score") is not None:
        learn.log_outcome(conn, mid, "proposed", score=critic["score"], **({"asked_by_owner": True} if critic.get("asked_by_owner") else {}))
    return mid


def _job_ids(conn, mission_id: str, day: int | str) -> list[str]:
    return [r["id"] for r in conn.execute("SELECT id FROM job WHERE idem_key LIKE ? ORDER BY seq", (f"{mission_id}:{day}:%",))]


def current_day(conn, mission_id: str) -> int:
    keys = conn.execute("SELECT idem_key FROM job WHERE mission_id=? AND idem_key LIKE ?", (mission_id, f"{mission_id}:%")).fetchall()
    return max((int(k["idem_key"].split(":")[1]) for k in keys if k["idem_key"].split(":")[1].isdigit()), default=0)


def _looks_at(card: Card, s) -> bool:
    """A step the owner always sees first, whatever the settings say: the store text of the always-preview templates goes out (or is handed over)
    at `store.push` / `store.handoff`."""
    return card.template in tplset.ALWAYS_PREVIEW and s.type in tplset.LOOK_STEPS


def _holds(conn, card: Card, preview: bool, *, terminal: bool = False) -> list[tuple[int, str]]:
    """Every place a day's run stops to wait for the owner, in step order: (index of the step held, why). The first publishing step (or the agent step,
    or the store push of an always-preview template) when a preview is due (reason "preview"), and each step the card asks before (reason "ask: <step>").
    One Go (resume) releases only up to the next one. A preview and an ask on the same step make one hold, the preview. Steps queued at the end never hold."""
    ask = set(tplset.run_of(conn, card.model_dump())["ask_before"])
    out, previewed = [], False
    for i, s in enumerate(card.steps):
        if (s.input.get("when") == "end") != terminal or s.input.get("armed"):
            continue
        if preview and not previewed and (s.publishes or s.type == tplset.AGENT_STEP or _looks_at(card, s)):  # the agent opens a pull request: the first run of its kind is looked at first
            out.append((i, states.PREVIEW))
            previewed = True
        elif s.type in ask:
            out.append((i, states.make("ask", s.type)))
    return out


def _hold(conn, card: Card, preview: bool, *, terminal: bool = False) -> tuple[int, str] | None:
    """The first hold (see `_holds`), or None."""
    return next(iter(_holds(conn, card, preview, terminal=terminal)), None)


def _pause_at_holds(conn, mission_id: str, holds: list[tuple[int, str]], *, only_status: str = "queued", app: str | None = None) -> None:
    """Pause the queued jobs from each hold on, each with the reason of the last hold at or before it (so one Go releases one stretch)."""
    for n, (seq, reason) in enumerate(holds):
        upper = holds[n + 1][0] if n + 1 < len(holds) else None
        sql, args = "UPDATE job SET status='paused', error=? WHERE mission_id=? AND status=? AND seq>=?", [states.hold_error(reason), mission_id, only_status, seq]
        if upper is not None:
            sql, args = sql + " AND seq<?", args + [upper]
        if app:
            sql, args = sql + " AND app=?", args + [app]
        conn.execute(sql, args)


def _enqueue_day(conn, m, card: Card, day: int, preview: bool) -> list[str]:
    from cc import jobs
    ids, holds = [], _holds(conn, card, preview)
    for seq, step in enumerate(card.steps):
        if step.input.get("when") == "end" or step.input.get("armed"):
            continue  # end steps wait for the last day; armed steps are queued by the card's own first job, one per person
        ids.append(jobs.enqueue(conn, step.type, step.input, app=m["app"], mission_id=m["id"], seq=seq,
                                idem_key=f"{m['id']}:{day}:{seq}:{step.type}"))
    _pause_at_holds(conn, m["id"], holds)
    return ids


# Where an end step's hours start, by step type: fn(conn, mission_id) -> datetime, or None for "now". A lane whose last day books posts for a
# later slot registers its read-out steps here (cc.reels, cc.lanes), so "24 hours" means after the last post, not after the booking.
END_CLOCK: dict = {}


def _end_from(conn, mission_id: str, step_type: str, delay_days: int) -> datetime:
    clock = END_CLOCK.get(step_type)
    return (clock(conn, mission_id) if clock else None) or db.utcnow() + timedelta(days=delay_days)


def _enqueue_end(conn, m, card: Card, *, delay_days=0) -> list[str]:
    """Once, after the last day: steps with input.when == "end" run after input.after_hours (a measurement window). The hours count from now
    (the last day's steps are done), or from the step type's `END_CLOCK` (the last booked post) when it has one."""
    if conn.execute("SELECT 1 FROM job WHERE idem_key LIKE ?", (f"{m['id']}:end:%",)).fetchone():
        return []
    from cc import jobs
    ids = [jobs.enqueue(conn, s.type, s.input, app=m["app"], mission_id=m["id"], seq=seq, idem_key=f"{m['id']}:end:{seq}:{s.type}",
                        run_after=db.iso(_end_from(conn, m["id"], s.type, delay_days) + timedelta(hours=s.input.get("after_hours", LATER_HOURS))))
           for seq, s in enumerate(card.steps) if s.input.get("when") == "end" and not s.input.get("armed")]
    if ids:
        at = min(r["run_after"] for r in conn.execute(f"SELECT run_after FROM job WHERE id IN ({','.join('?' * len(ids))})", ids))
        ledger.emit(conn, m["id"], "wait", f"Results are read at {at.replace('T', ' ').rstrip('Z')} UTC")
    return ids


def _needs_preview(conn, card: Card, mission_id: str | None = None) -> bool:
    """Show the owner the first run before anything publishes? Yes when the card says so or its template's settings do, while no card of the
    template has finished a live run (`tplset.has_live_run`; the rule, no setting turns it off), or while any of its steps has never run for real."""
    if not any(s.publishes or s.type == tplset.AGENT_STEP or _looks_at(card, s) for s in card.steps):  # the agent worker opens a pull request: it counts as going out
        return False
    if card.show_me_first or tplset.run_of(conn, card.model_dump())["show_me_first"]:
        return True
    if card.template in tplset.ALWAYS_PREVIEW:  # review replies: you read each one before it is sent, every time
        return True
    # No exemptions (REVIEW R17): a reviewed decision route or a signed first draft no longer skips the first look.
    if card.template and not tplset.has_live_run(conn, card.template):
        return True
    return any(not conn.execute("SELECT 1 FROM job WHERE type=? AND status='done' AND dry_run=0 LIMIT 1", (s.type,)).fetchone()
               for s in card.steps)


STORE_CHANNELS = ("app_store", "google_play")  # listing pushes and review replies: they have their own per-card count, not the social daily cap


def limits_for(conn, app: str) -> dict:
    """R26: the limits the engine enforces are the ones in Settings (the owner's numbers over config.yaml), for every reader."""
    from cc import prefs  # late: prefs imports lanes, which imports this module
    return prefs.limits(conn, app)


def slot_wait_reason(limit: int) -> str:
    return f"already {limit} missions running"  # a card paused with this waits for a running slot, not for the owner


SLOT_RE, LOCK_RE, DAILY_RE = states.SLOT_RE, states.LOCK_RE, states.DAILY_RE


def waits_for_slot(reason: str | None) -> bool:
    return bool(SLOT_RE.match(reason or ""))


def running_slots(conn, exclude: str | None = None) -> int:
    """Running cards that hold a running slot. A card whose only open steps are end steps (a measurement window of days or weeks) holds none."""
    open_ = "j.mission_id=m.id AND j.status IN ('queued','running','paused','failed')"
    return conn.execute(f"SELECT COUNT(*) FROM mission m WHERE m.status='running' AND m.id IS NOT ? AND NOT (EXISTS(SELECT 1 FROM job j WHERE {open_} "
                        f"AND json_extract(j.input,'$.when')='end') AND NOT EXISTS(SELECT 1 FROM job j WHERE {open_} AND COALESCE(json_extract(j.input,'$.when'),'')!='end'))",
                        (exclude,)).fetchone()[0]


def resume_waiting(conn) -> list[str]:
    """Start the cards waiting for a running slot, oldest first, while there is room. Returns the mission ids resumed."""
    out = []
    waiting = [(r["id"], r["app"]) for r in conn.execute("SELECT id, app, pause_reason FROM mission WHERE status='paused' ORDER BY created_at, id").fetchall() if waits_for_slot(r["pause_reason"])]
    for mid, app in waiting:
        if running_slots(conn) >= limits_for(conn, app)["running_missions"]:
            break
        ledger.emit(conn, mid, "resume", "A running slot freed up.")
        resume(conn, mid)
        out.append(mid)
    return out


def self_clearing(conn, m) -> str | None:
    """REVIEW R20: why a pause clears by itself ("lock", "day", "month"), or None when its cause is still there or only the owner can clear it.
    A day-long wait (the daily post cap, no free reel slot, both review slots busy) is tried again on the next day; this month's Claude cap, in a new month."""
    kind, arg = states.split(m["pause_reason"])
    if kind == "lock":
        keys = [k.strip() for k in arg.split(",")]
        held = conn.execute(f"SELECT 1 FROM mission_lock WHERE until>? AND mission_id!=? AND lock_key IN ({','.join('?' * len(keys))})", (db.iso(), m["id"], *keys)).fetchone()
        return None if held else "lock"
    if kind in ("daily", "no_slot", "review_slots") and (m["updated_at"] or "")[:10] < db.iso()[:10]:
        return "day"
    if kind == "month_cap" and (m["updated_at"] or "")[:7] < db.iso()[:7]:
        return "month"
    return None


def resume_clearing(conn) -> list[str]:
    """REVIEW R20: resume the cards paused on a lock, the daily post cap or a full month once the cause is gone. Never a budget or card-limit pause."""
    out = []
    for m in conn.execute("SELECT * FROM mission WHERE status='paused' ORDER BY created_at, id").fetchall():
        if self_clearing(conn, m):
            try:
                resume(conn, m["id"])
            except ValueError:
                continue
            ledger.emit(conn, m["id"], "resume", "The cause of the pause is gone.")
            out.append(m["id"])
    return out


def start(conn, mission_id: str) -> list[str]:
    """Run an approved card: take its locks, queue day 1. A second call returns the same job ids."""
    m = _get(conn, mission_id)
    if m["status"] in ("running", "paused"):
        return _job_ids(conn, mission_id, 1) or _job_ids(conn,mission_id,"end")
    if m["status"] != "approved":
        raise ValueError(f"mission is {m['status']}, not approved")
    card = _card(conn, mission_id)
    if not card.steps:
        from cc import decision_work
        if decision_work.return_unrouted(conn, m):
            return []
        ledger.emit(conn, mission_id, "start", "Started")
        _close(conn, mission_id, "done", {"answered": "yes", "summary": "Answered yes"})
        return []
    limit = limits_for(conn, m["app"])["running_missions"]
    if running_slots(conn) >= limit:
        pause(conn, mission_id, slot_wait_reason(limit))
        return []
    if dup := open_duplicate(conn, m["app"], card, exclude=mission_id, statuses=("running", "paused")):
        raise ValueError(f"The same work is already open on {dup}.")
    try:
        acquire_locks(conn, mission_id, card.lock_keys, lock_until(card))
    except ValueError as e:
        pause(conn, mission_id, str(e))
        return []
    preview = _needs_preview(conn, card, mission_id)
    hold = _hold(conn, card, preview)
    ids = _enqueue_day(conn, m, card, 1, preview)
    if not ids:
        # A measurement-only plan still schedules its terminal jobs from the approved start.
        ids = _enqueue_end(conn,m,card,delay_days=card.days-1)
        holds = _holds(conn, card, preview, terminal=True)
        hold = holds[0] if holds else None
        _pause_at_holds(conn, mission_id, holds, app=m["app"])
    conn.execute("UPDATE mission SET status=?, pause_reason=?, updated_at=? WHERE id=?",
                 ("paused" if hold else "running", hold[1] if hold else None, db.iso(), mission_id))
    ledger.emit(conn, mission_id, "start", f"Started: {len(ids)} step{'s' if len(ids) != 1 else ''} queued for day 1")
    if hold:
        ledger.emit(conn, mission_id, "pause", hold[1])
    return ids


def _nothing_left(conn, mission_id: str, card: Card) -> bool:
    """Every step of a card that measures nothing is done, and no later step (an end step, an armed one) is waiting."""
    if card.target_metric is not None or any(s.input.get("when") == "end" or s.input.get("armed") for s in card.steps):
        return False
    return not conn.execute("SELECT 1 FROM job WHERE mission_id=? AND status NOT IN ('done','canceled') LIMIT 1", (mission_id,)).fetchone()


def advance(conn, mission_id: str, today: date | str) -> list[str]:
    """Queue the next day's steps once every job of the day before is done and a new calendar day has begun."""
    m, day = _get(conn, mission_id), current_day(conn, mission_id)
    card = _card(conn, mission_id)
    if m["status"] != "running" or day == 0:
        return []
    rows = conn.execute("SELECT status, created_at FROM job WHERE idem_key LIKE ?", (f"{mission_id}:{day}:%",)).fetchall()
    if any(r["status"] != "done" for r in rows):
        return []
    if day >= card.days:
        ids = _enqueue_end(conn, m, card)
        if not ids and _nothing_left(conn, mission_id, card):  # R21: a card with nothing left to do closes instead of holding a run slot
            finish(conn, mission_id, {"summary": "Every step is done."})
        return ids
    if min(r["created_at"][:10] for r in rows) >= str(today):
        return []
    ids = _enqueue_day(conn, m, card, day + 1, False)
    if hold := _hold(conn, card, False):  # a step the card asks before: stop again, the way day 1 did
        pause(conn, mission_id, hold[1])
    return ids


def planned_jobs(mid, card):
    """Materialize signed step instances in execution order, with all end steps after the last day."""
    ordinary, terminal = [], []
    for i,s in enumerate(card.get("steps") or []):
        inp=s.get("input") or {}
        if inp.get("armed"):continue
        (terminal if inp.get("when")=="end" else ordinary).append((i,s["type"],inp))
    work=[(f"{mid}:{day}:{i}:{kind}",i,kind,inp) for day in range(1,card.get("days",1)+1) for i,kind,inp in ordinary]
    return [*work,*[(f"{mid}:end:{i}:{kind}",i,kind,inp) for i,kind,inp in terminal]]


def _delivered(row,seq,kind,expected):
    return (row is not None and row["status"]=="done" and not row["dry_run"] and row["type"]==kind and row["seq"]==seq
            and json.loads(row["input"] or "{}")==expected)


def work_delivered(conn, mid: str, card: dict) -> bool:
    """Require actual matching job receipts for every scheduled day and every terminal step."""
    rows=conn.execute("SELECT * FROM job WHERE mission_id=? AND app=(SELECT app FROM mission WHERE id=job.mission_id)",(mid,)).fetchall()
    if not rows or any(r["dry_run"] or r["status"] not in ("done","canceled") for r in rows):return False
    by_key={r["idem_key"]:r for r in rows}
    required=planned_jobs(mid,card)
    return bool(required) and all(_delivered(by_key.get(key),seq,kind,inp) for key,seq,kind,inp in required)


def own_limit_text(used: float, cap: float) -> str:
    return f"{states.CLAUDE_LIMIT}this card has spent ${used:.2f} of its ${cap:.2f} maximum"


def claude_room(conn, mission_id: str, card: dict) -> tuple[float, str | None]:
    """(what Claude may still spend on this card, why none): the lower of the card's own maximum less everything it has spent (a Resume gives no new
    allowance; only `raise_limit` does) and what is left of this month's Claude cap. The one helper for both limits."""
    from cc import pricing
    cap = float(tplset.run_of(conn, card)["claude_max_usd"])
    used = conn.execute("SELECT COALESCE(SUM(usd),0) FROM spend WHERE mission_id=? AND provider='anthropic'", (mission_id,)).fetchone()[0]
    month_cap = pricing.cap_usd("anthropic", conn)
    room = month_cap - db.month_spend(conn, "anthropic")
    if cap - used <= 0.01:
        return 0.0, own_limit_text(used, cap)
    if room <= 0.01:
        return 0.0, f"{states.MONTH_CAP}${month_cap:.2f} is used up"
    return min(cap - used, room), None


def outside_hold(conn, m):
    """The paused job a card waits on because a step was cut off, or an outside write has no receipt: the owner must check what happened first."""
    from cc import jobs
    kind, _ = states.split(m["pause_reason"])
    job = jobs.held(conn, m["id"], m["pause_reason"], last=True) if m["status"] == "paused" else None
    return job if job and (kind == "look_stopped" or (kind == "look" and (m["pause_reason"] or "").startswith(states.LOOK_OUTSIDE))) else None


def resume(conn, mission_id: str) -> list[str]:
    """The owner's go after a pause: paused jobs are queued again (after "preview" this is their second look)."""
    m = _get(conn, mission_id)
    kind, _ = states.split(m["pause_reason"])
    if m["status"] in ("running", "paused"):
        failed = conn.execute("SELECT id,type FROM job WHERE mission_id=? AND status='failed' ORDER BY seq,id LIMIT 1", (mission_id,)).fetchone()
        if failed and (m["status"] == "running" or kind in ("preview", "ask", "stalled")):
            conn.execute("UPDATE job SET status='queued',attempts=0,error=NULL,run_after=?,updated_at=? WHERE id=? AND status='failed'", (db.iso(), db.iso(), failed["id"]))
            if kind == "stalled":  # the stall wrote over the card's hold: back to the hold its paused jobs wait at, running only when there is none
                held = next((h for r in conn.execute("SELECT error FROM job WHERE mission_id=? AND status='paused' ORDER BY seq,id", (mission_id,)) if (h := states.hold_of(r["error"]))), None)
                conn.execute("UPDATE mission SET status=?, pause_reason=?, updated_at=? WHERE id=?", ("paused" if held else "running", held, db.iso(), mission_id))
            ledger.emit(conn, mission_id, "resume", f"Retry requested for {failed['type']}.", job_id=failed["id"], step=failed["type"])
            return [failed["id"]]
    if m["status"] != "paused":
        raise ValueError(f"mission is {m['status']}, not paused")
    if kind in ("preview", "ask") and conn.execute("SELECT 1 FROM job WHERE mission_id=? AND status IN ('queued','running') AND seq < COALESCE((SELECT MIN(seq) FROM job "
                                                    "WHERE mission_id=? AND status='paused' AND error LIKE 'waiting for%'), 0)", (mission_id, mission_id)).fetchone():
        raise ValueError("The first run is still going. Look at it when it is done.")
    from cc import agent
    if finding := agent.investigation_report(conn, mission_id):
        raise ValueError(f"{finding['reason']} Review the finding before requesting another coding run.")
    if kind in ("no_change", "legacy_no_change"):
        raise ValueError("Review the coding finding and provide new evidence before retrying.")
    if kind == "pr_closed":
        raise ValueError("The pull request was closed without merging. Make a new version of this card, or stop it.")
    if hold := workflow.managed_pause(m, json.loads(m["card"])):
        raise ValueError(hold["resume_error"])
    if kind == "evidence":
        raise ValueError("Record what was done and its evidence in the task before continuing.")
    if outside_hold(conn, m):
        raise ValueError("A step was cut off while it was changing something outside. Look at what happened, then say you checked it.")
    if kind in ("claude_limit", "month_cap"):  # a Resume gives no new allowance (REVIEW R44): the owner raises the limit on purpose, or it stays paused
        room, why = claude_room(conn, mission_id, json.loads(m["card"]))
        if why:
            raise ValueError(why + (". It frees itself on the 1st of the month, or the owner raises caps_monthly_usd in config.yaml." if why.startswith(states.MONTH_CAP)
                                    else ". Resume does not refill it: raise this card's limit on purpose (raise_limit) to go on."))
    if not (_job_ids(conn, mission_id, 1) or _job_ids(conn, mission_id, "end")):  # paused before it began (a lock or the running limit)
        conn.execute("UPDATE mission SET status='approved', pause_reason=NULL WHERE id=?", (mission_id,))
        return start(conn, mission_id)
    if kind == "review":
        url = m["pause_reason"].removeprefix(states.REVIEW)
        for j in conn.execute("SELECT id,output FROM job WHERE mission_id=? AND type=? AND status='paused' AND error=?", (mission_id, tplset.AGENT_STEP, m["pause_reason"])):
            out = json.loads(j["output"] or "{}")
            if out.get("pr_url") == url:
                conn.execute("UPDATE job SET output=? WHERE id=?", (json.dumps({**out, "reviewed_pr_url": url}), j["id"]))
    if (m["pause_reason"] or "").startswith(states.UPSTREAM):
        workflow.forget_inputs(conn, mission_id)  # the owner reviewed the changed result: the next try binds the fresh one
    return _go(conn, mission_id, m)


def _go(conn, mission_id: str, m) -> list[str]:
    """Release a paused card: queue its paused jobs again, but never past a hold of its own (preview, ask) or a step the owner has not yet checked."""
    limit = limits_for(conn, m["app"])["running_missions"]  # R24: Resume honours the slot limit as Start does
    if running_slots(conn, mission_id) >= limit:
        pause(conn, mission_id, slot_wait_reason(limit))
        return []
    reason = m["pause_reason"] or ""
    rows = conn.execute("SELECT id, error FROM job WHERE mission_id=? AND status='paused' AND error LIKE 'waiting for%' ORDER BY seq, id", (mission_id,)).fetchall()
    held = None
    if reason == states.PREVIEW or states.split(reason)[0] == "ask":  # one Go releases one stretch: the rows of this card's own hold, up to the next hold (REVIEW R17)
        mine = states.hold_error(reason)
        conn.execute("UPDATE job SET status='queued', error=NULL, run_after=MAX(run_after,?) WHERE mission_id=? AND status='paused' AND error=?", (db.iso(), mission_id, mine))
        held = next((states.hold_of(r["error"]) for r in rows if r["error"] != mine), None)
    else:  # another cause is resolved: the steps held for the owner's go stay held, and the card goes back to that hold
        conn.execute("UPDATE job SET status='queued', error=NULL, run_after=MAX(run_after,?) WHERE mission_id=? AND status='paused' "
                     "AND (error IS NULL OR (error NOT LIKE 'waiting for%' AND error NOT LIKE 'look: stopped mid-step%' AND error NOT LIKE ?))",
                     (db.iso(), mission_id, states.LOOK_OUTSIDE + "%"))
        left = conn.execute("SELECT error FROM job WHERE mission_id=? AND status='paused' AND (error LIKE 'look: stopped mid-step%' OR error LIKE ?) ORDER BY seq, id LIMIT 1",
                            (mission_id, states.LOOK_OUTSIDE + "%")).fetchone()
        held = left["error"] if left else next((h for r in rows if (h := states.hold_of(r["error"]))), None)
    if held:  # the next stretch waits for its own Go
        conn.execute("UPDATE mission SET status='paused', pause_reason=?, updated_at=? WHERE id=?", (held, db.iso(), mission_id))
        ledger.emit(conn, mission_id, "resume", f"Resumed up to the next hold ({held})")
    else:
        conn.execute("UPDATE mission SET status='running', pause_reason=NULL, updated_at=? WHERE id=?", (db.iso(), mission_id))
        ledger.emit(conn, mission_id, "resume", "Resumed")
    return [r["id"] for r in conn.execute("SELECT id FROM job WHERE mission_id=? AND status='queued' ORDER BY seq", (mission_id,))]


def clear_hold(conn, mission_id: str, app: str, job_id: str) -> list[str]:
    """The owner checked a step that was cut off (or an outside write that left no receipt) and says it did not happen: the pending marker goes,
    the job queues again and the card goes on. Raises KeyError, or ValueError in plain words."""
    from cc import jobs
    with db.tx(conn):
        m = _get(conn, mission_id)
        if m["app"] != app:
            raise KeyError(mission_id)
        job = outside_hold(conn, m)
        if job is None or job["id"] != job_id:
            raise ValueError("This card is not waiting for you to check that step. Look at the card again.")
        gone = jobs.clear_pending(conn, job_id)
        now = db.iso()
        conn.execute("UPDATE job SET status='queued', error=NULL, run_after=?, updated_at=? WHERE id=?", (now, now, job_id))
        ledger.emit(conn, mission_id, "you", f"You checked {job['type']} and said it did not go through" + (f" ({', '.join(gone)})" if gone else "") + ": it runs again.",
                    job_id=job_id, step=job["type"])
        return _go(conn, mission_id, _get(conn, mission_id))


def _close(conn, mission_id: str, status: str, result: dict, verdict: str | None = None) -> None:
    card = _card(conn, mission_id)
    now = db.iso()
    conn.execute("UPDATE mission SET status=?, result=?, verdict=?, cooldown_until=?, updated_at=? WHERE id=?",
                 (status, json.dumps(result, default=str), verdict, db.iso(db.utcnow() + timedelta(days=card.cooldown_days)), now, mission_id))
    conn.execute("UPDATE job SET status='canceled', updated_at=? WHERE mission_id=? AND status IN ('queued','paused')", (now, mission_id))
    conn.execute("DELETE FROM mission_lock WHERE mission_id=?", (mission_id,))  # R31: a closed or stopped card releases its locks
    ledger.emit(conn, mission_id, "result", _result_line(status, result, verdict))


def _result_line(status: str, result: dict, verdict: str | None) -> str:
    if status == "killed":
        return f"Stopped: {result.get('killed') or 'by you'}"
    if result.get("summary"):
        return str(result["summary"])
    if verdict:
        return f"Finished: {verdict}" + (f" ({result['value']:g} measured)" if isinstance(result.get("value"), (int, float)) else "")
    return "Finished"


def finish(conn, mission_id: str, result: dict, verdict: str | None = None) -> None:
    complete_result(conn, mission_id, result, verdict)


def complete_result(conn, mid, result, verdict=None, judgement=None):
    if workflow.defer(conn,mid,result,verdict,judgement):return False
    with db.tx(conn):
        m=_get(conn,mid)
        card=json.loads(m["card"])
        if m["status"] not in ("running","paused") or not work_delivered(conn,mid,card):return False
        if not workflow.remember(conn,mid,result,verdict,judgement):return False
        return workflow.reconcile(conn,mid)


def kill(conn, mission_id: str, reason: str) -> None:
    """The owner stops a card. A stop carries no verdict: "kill" is what a measured result says when the work did worse than its kill line."""
    _close(conn, mission_id, "killed", {"killed": reason})


def judge(conn, mission_id: str, value: float, sample: int, *, evidence: dict | None = None) -> str:
    """Apply the thresholds fixed in the card. No model is involved."""
    c = _card(conn, mission_id)
    higher_better = c.baseline is None or (c.success_at is not None and c.success_at >= c.baseline) \
        or (c.success_at is None and c.kill_at is not None and c.kill_at <= c.baseline)
    beats = (lambda v, t: v >= t) if higher_better else (lambda v, t: v <= t)
    if sample < (c.min_sample or 0):
        verdict = "inconclusive"
    elif c.success_at is not None and beats(value, c.success_at):
        verdict = "scale"
    elif c.kill_at is not None and beats(c.kill_at, value):
        verdict = "kill"
    else:
        verdict = "repeat"
    complete_result(conn, mission_id, {"value": value, "sample": sample, **(evidence or {})}, verdict,
                    judgement={"verdict":verdict,"predicted":c.success_at,"actual":value})
    return verdict


def set_lesson(conn, mission_id: str, lesson: str) -> None:
    conn.execute("UPDATE mission SET lesson=? WHERE id=?", (lesson, mission_id))


HANDOFF_PAUSE = states.HANDOFF.strip()
REPLAN = ("handoff", "look", "no_change", "legacy_no_change", "pr_closed", "plan", "look_stopped", "claude_limit")  # a paused card on one of these can be replaced by a new version of itself


def can_replan(m) -> bool:
    return m["status"] == "paused" and states.split(m["pause_reason"])[0] in REPLAN


def tweak(conn, mission_id: str, changes: dict) -> str:
    """Decline the old card and make a new waiting one; the old yes cannot carry over. A card paused on a handoff, a look at the agent's work, a
    pull request closed unmerged or a limit of its own plan can be tweaked too (a new version of it): its waiting steps are canceled and its
    locks released, so the new card can take them."""
    m = _get(conn, mission_id)
    paused = can_replan(m)
    if m["status"] not in ("waiting", "draft", "approved") and not paused:
        raise ValueError(f"mission is {m['status']}, cannot be tweaked")
    card = Card.model_validate({**json.loads(m["card"]), **changes})
    conn.execute("UPDATE mission SET status='declined', decline_reason='tweaked', updated_at=? WHERE id=?", (db.iso(), mission_id))
    conn.execute("UPDATE job SET status='canceled', updated_at=? WHERE mission_id=? AND status IN ('queued','paused')", (db.iso(), mission_id))
    conn.execute("DELETE FROM mission_lock WHERE mission_id=?", (mission_id,))
    if paused:
        ledger.emit(conn, mission_id, "you", "Replaced by a new version of this card")
    return create(conn, app=m["app"], lane=card.lane, title=m["title"], card=card.model_dump(), theme=card.theme, parent_id=mission_id)


CLOSE_KINDS = {"satisfied": ("done", "It was already done"), "not_needed": ("declined", "Not needed"), "duplicate": ("declined", "A duplicate")}


def close_as(conn, mission_id: str, app: str, kind: str, note: str | None = None, duplicate_of: str | None = None) -> str:
    """The owner closes an open card that does not need to run: "satisfied" (the work is already done: the card finishes), "not_needed" or "duplicate"
    (a no, kept apart from a Stop). A duplicate names another card of this workspace. Steps waiting are canceled and locks released. Raises KeyError or
    ValueError in plain words. Returns the new status."""
    if kind not in CLOSE_KINDS:
        raise ValueError("Choose why it closes: already done, not needed or a duplicate.")
    note = (note or "").strip()[:500]
    with db.tx(conn):
        m = _get(conn, mission_id)
        if m["app"] != app:
            raise KeyError(mission_id)
        if m["status"] not in ("waiting", "approved", "running", "paused"):
            raise ValueError(f"mission is {m['status']}, nothing to close")
        if kind == "duplicate":
            other = conn.execute("SELECT id FROM mission WHERE id=? AND app=?", (duplicate_of or "", app)).fetchone()
            if not other or other["id"] == mission_id:
                raise ValueError("Name the other card this duplicates (a card of this workspace).")
        status, said = CLOSE_KINDS[kind]
        line = said + (f" of {duplicate_of}" if kind == "duplicate" else "") + (f": {note}" if note else "")
        _close(conn, mission_id, status, {"summary": line, "closed_as": kind, **({"duplicate_of": duplicate_of} if kind == "duplicate" else {})})
        return status


def fingerprint(card: dict) -> tuple | None:
    """One card's identity for "is the same work already open?": its template, its request, its title and the page or address it works on. None for a card
    that is not plain work (a decision, a system card, one with no template)."""
    if not card.get("template") or not card.get("steps") or card.get("lane") in ("decision", "system"):
        return None
    words = lambda t: " ".join(re.findall(r"[a-z0-9]+", str(t or "").lower()))  # noqa: E731
    intake = card.get("intake") or {}
    target = next((words(i[k]) for st in card["steps"] for i in [st.get("input") or {}] for k in ("url", "page_key", "slug", "path") if i.get(k)), "")
    return (card["template"], words(intake.get("request") or card.get("result")), words(intake.get("title")), target)


def open_duplicate(conn, app: str, card, *, exclude: str | None = None, statuses: tuple = ("waiting", "approved", "running", "paused")) -> str | None:
    """The id of an open card of this workspace that is the same work as `card` (dict or Card), or None."""
    card = card.model_dump() if isinstance(card, Card) else card
    if not (fp := fingerprint(card)):
        return None
    for r in conn.execute(f"SELECT id, card FROM mission WHERE app=? AND template=? AND status IN ({','.join('?' * len(statuses))}) AND id IS NOT ? ORDER BY created_at, id",
                          (app, card["template"], *statuses, exclude)):
        if fingerprint(json.loads(r["card"])) == fp:
            return r["id"]
    return None


def agent_version(conn, mission_id: str) -> str:
    """For a card paused on a handoff: a new waiting card that is the same card with the agent step added (so the owner gives a fresh yes, with its quote).
    The old card closes as replaced. Raises KeyError (no such mission) or ValueError (not paused on a handoff, no code for an agent, already an agent card)."""
    m = _get(conn, mission_id)
    card = json.loads(m["card"])
    if m["status"] != "paused" or states.split(m["pause_reason"])[0] != "handoff":
        raise ValueError("Only a card waiting for a Claude session can be made an agent card.")
    if not tplset.agent_capable(card.get("template")):
        raise ValueError(f"{tplset.name_of(card.get('template')) or 'This card'} has no code for the agent to write.")
    if tplset.AGENT_STEP in [s.get("type") for s in card.get("steps") or []]:
        raise ValueError("This card is already an agent card.")
    old = tplset.run_of(conn, card)
    run = tplset.validate(card["template"], {"agent": True, "claude_max_usd": max(old["claude_max_usd"], tplset.AGENT_FLOOR)}, old, conn)
    return tweak(conn, mission_id, {"steps": tplset.with_agent_steps(card["steps"], True), "run": run, "show_me_first": run["show_me_first"]})


# ---- queries ---------------------------------------------------------------------------------------------------

def _by_status(conn, statuses: tuple[str, ...], app: str | None, order: str, limit: int = 100) -> list[dict]:
    sql = f"SELECT * FROM mission WHERE status IN ({','.join('?' * len(statuses))})" + (" AND app=?" if app else "")
    return _dicts(conn.execute(f"{sql} ORDER BY {order} LIMIT ?", (*statuses, *([app] if app else []), limit)).fetchall())


def list_waiting(conn, app: str | None = None) -> list[dict]:
    return _by_status(conn, ("waiting",), app, "created_at")


def list_running(conn, app: str | None = None) -> list[dict]:
    return _by_status(conn, ("running",), app, "created_at")


def list_paused(conn, app: str | None = None) -> list[dict]:
    return _by_status(conn, ("paused",), app, "updated_at DESC")


def list_results(conn, app: str | None = None, limit: int = 20) -> list[dict]:
    return _by_status(conn, ("done", "killed"), app, "updated_at DESC", limit)


def lessons(conn, app: str, limit: int = 15) -> list[dict]:
    """What closed cards taught, newest first: a measured verdict and its lesson, the owner's no and why, or the owner's stop and why (`stopped`;
    a stop measured nothing, so it carries no verdict)."""
    rows = conn.execute(
        "SELECT title, lane, theme, verdict, lesson, decline_reason, status, result FROM mission WHERE app=? "
        "AND (verdict IS NOT NULL OR (decline_reason IS NOT NULL AND decline_reason!='tweaked') OR status='killed') ORDER BY updated_at DESC LIMIT ?",
        (app, limit)).fetchall()
    out = []
    for r in rows:
        d = {k: r[k] for k in ("title", "lane", "theme", "verdict", "lesson", "decline_reason")}
        if r["status"] == "killed":
            d["verdict"], d["stopped"] = None, (json.loads(r["result"] or "{}").get("killed") or "by the owner")
        out.append(d)
    return out


class Room:
    """The waiting slots free right now, from the `limits` in config.yaml. Lane cards: at most `cards_per_lane` waiting in a lane,
    `cards_total` in all and `cards_per_round` new in one planner round. Decision cards have their own allowance and never use
    the lane slots; `system` missions count toward neither. `why_not` says why a card does not fit, `take` spends its slot."""

    def __init__(self, conn, app: str):
        from cc import prefs
        self.lim, self.new = prefs.limits(conn, app), 0
        self.by_lane = {r["lane"]: r["n"] for r in conn.execute(
            "SELECT lane, COUNT(*) AS n FROM mission WHERE app=? AND status='waiting' AND lane!='system' GROUP BY lane", (app,))}
        self.decisions = self.by_lane.pop("decision", 0)

    def lane_free(self, lane: str) -> int:
        return max(self.lim["cards_per_lane"] - self.by_lane.get(lane, 0), 0)

    def total_free(self) -> int:
        return max(self.lim["cards_total"] - sum(self.by_lane.values()), 0)

    def decisions_free(self) -> int:
        return max(self.lim["decisions_waiting"] - self.decisions, 0)

    def why_not(self, card: Card, *, round_cap: bool = True) -> str | None:
        if card.lane == "system":
            return None
        if card.lane == "decision":
            return None if self.decisions_free() else f"{self.lim['decisions_waiting']} decision cards are already waiting"
        if not self.lane_free(card.lane):
            return f"the {card.lane} lane already has {self.lim['cards_per_lane']} cards waiting"
        if not self.total_free():
            return f"{self.lim['cards_total']} cards are already waiting"
        if round_cap and self.new >= self.lim["cards_per_round"]:
            return f"{self.lim['cards_per_round']} new cards were already made this round"
        return None

    def take(self, card: Card) -> None:
        if card.lane == "decision":
            self.decisions += 1
        elif card.lane != "system":
            self.by_lane[card.lane] = self.by_lane.get(card.lane, 0) + 1
            self.new += 1

    def view(self, lanes: list[str]) -> dict:
        """What the planner is told: free card slots by lane (the lanes named and any lane with a card waiting), the total, the round cap."""
        return {"cards_free_by_lane": {l: self.lane_free(l) for l in dict.fromkeys([*lanes, *self.by_lane])},
                "cards_free_any_other_lane": self.lim["cards_per_lane"], "cards_free_total": self.total_free(),
                "cards_max_new_this_round": self.lim["cards_per_round"], "decisions_free": self.decisions_free()}


# ---- raising a card's Claude limit on purpose (REVIEW R44) ------------------------------------------------------------------

def raise_limit(conn, mission_id: str, to_usd: float, *, app: str | None = None) -> dict:
    """The owner raises this card's Claude maximum after a "Claude limit" pause, on purpose. Only up (never below what it has spent, never above the
    template ceiling), written into the card, which is signed again by this act. Leaves a ledger line and a recorded owner decision, then resumes the card.
    Raises KeyError, or ValueError in plain words."""
    from cc import pricing
    m = _get(conn, mission_id)
    if app and m["app"] != app:
        raise KeyError(mission_id)
    kind, _ = states.split(m["pause_reason"])
    if m["status"] == "paused" and kind == "month_cap":
        raise ValueError("This month's Claude cap is used up, not this card's limit, so raising the card's limit changes nothing. It frees itself on the 1st of the month, "
                         "or the owner raises caps_monthly_usd in config.yaml and presses Resume.")
    if m["status"] != "paused" or kind != "claude_limit":
        raise ValueError("Only a card paused at its Claude limit can have its limit raised.")
    if isinstance(to_usd, bool) or not isinstance(to_usd, (int, float)) or to_usd != to_usd:
        raise ValueError("Give the new Claude limit in dollars.")
    to = round(float(to_usd), 2)
    card = json.loads(m["card"])
    old = float(tplset.run_of(conn, card)["claude_max_usd"])
    spent = conn.execute("SELECT COALESCE(SUM(usd),0) FROM spend WHERE mission_id=? AND provider='anthropic'", (mission_id,)).fetchone()[0]
    if to <= old:
        raise ValueError(f"The new limit must be above the current ${old:.2f}.")
    if to > tplset.CLAUDE_MAX[1]:
        raise ValueError(f"The most one card may be given is ${tplset.CLAUDE_MAX[1]:.2f}.")
    if to <= spent + 0.01:
        raise ValueError(f"This card has already spent ${spent:.2f}; the new limit must leave room above that.")
    if pricing.cap_usd("anthropic", conn) - db.month_spend(conn, "anthropic") <= 0.01:
        raise ValueError("This month's Claude cap is used up too, so a higher card limit would not let it run. It frees itself on the 1st of the month, "
                         "or the owner raises caps_monthly_usd in config.yaml.")
    card["run"] = {**tplset.run_of(conn, card), "claude_max_usd": to}
    sig, now = card_sig(card), db.iso()
    with db.tx(conn):  # the new limit, the ledger lines and the go are one act: a refused resume takes the raise back
        conn.execute("UPDATE mission SET card=?, card_sig=?, approved_sig=?, updated_at=? WHERE id=?", (canonical(card), sig, sig, now, mission_id))
        ledger.emit(conn, mission_id, "you", f"You raised this card's Claude limit from ${old:.2f} to ${to:.2f} (it has spent ${spent:.2f}).",
                    data={"from_usd": old, "to_usd": to, "spent_usd": round(spent, 4)})
        db.set_fact(conn, m["app"], f"mission:{mission_id}", "owner.raise_limit", {"from_usd": old, "to_usd": to, "spent_usd": round(spent, 4), "at": now}, now, "owner")  # the owner's decision, recorded
        resume(conn, mission_id)
    return {"ok": True, "id": mission_id, "from_usd": old, "to_usd": to, "spent_usd": round(spent, 4)}
