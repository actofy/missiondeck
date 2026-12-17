"""Outreach apps: scout a market that is not adopted yet, push one idea onto the Queue, then run the playbook on the existing job clock.

One template, `outreach.series`. A yes locks the people and the words. Email jobs send on their day. A reply cancels the rest of that person.
The call is a brief. Nothing dials. Apollo is a lookup, and only when its key is saved."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict

from cc import config, constitution, db, gmail, identity, jobs, ledger, llm, missions, states, templates
from cc.card_brief import TITLE_LIMIT, summary
from cc.missions import Card, Step

PREVIEW_HOLD = "This email is ready. Have a look, then let it go."
SCOUT_PROMPT = "projects/outreach/command-center/scout.md"
QUALIFY_PROMPT = "projects/outreach/command-center/qualify.md"
STOP_LINE = "If you want me to stop, reply stop."
OUTCOMES = ("reached", "voicemail", "meeting", "not_interested", "replied", "would_pay", "would_not", "stop")
CHANNELS = ("email", "call")
DEFAULT_PLAYBOOK = {
    "hour": 9, "max_people": 15, "stop_on": ["reply", "bounce", "unsubscribe", "no"],
    "steps": [
        {"day": 0, "channel": "email", "intent": "why this person, one observation, one question"},
        {"day": 3, "channel": "email", "intent": "the same gap, one question"},
        {"day": 5, "channel": "email", "intent": "one proof and a clear ask"},
        {"day": 7, "channel": "call", "intent": "a short script the owner reads on the call"},
    ],
}
CHECKS = ["Only an address that was on this card is mailed", "A reply, a bounce, or a stop cancels the rest of that person", "The call is a brief, never a dial"]


class ScoutIdea(BaseModel):
    model_config = ConfigDict(extra="forbid")
    market: str
    who: str
    ask: str
    why: str
    source_url: str
    evidence: str


class ScoutOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ideas: list[ScoutIdea]


class TouchDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: int
    channel: str
    subject: str
    body: str


class Found(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    email: str
    why: str
    source_url: str
    touches: list[TouchDraft]


class FoundOut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    people: list[Found]


def configured(app: str) -> bool:
    return (config.apps().get(app) or {}).get("kind") == "outreach"


def _id(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:10]


def _key(app: str, which: str) -> str:
    return f"outreach.{which}.{app}"


def _load(conn, app: str, which: str, default: dict) -> dict:
    raw = db.get_setting(conn, _key(app, which))
    if not raw:
        return json.loads(json.dumps(default))
    try:
        got = json.loads(raw)
    except ValueError:
        return json.loads(json.dumps(default))
    return {**default, **got} if isinstance(got, dict) else json.loads(json.dumps(default))


def brief_of(conn, app: str) -> dict:
    return _load(conn, app, "brief", {"offer": "", "who": "", "ask": ""})


def playbook_of(conn, app: str) -> dict:
    book = _load(conn, app, "playbook", DEFAULT_PLAYBOOK)
    book["steps"] = _steps(book.get("steps") or DEFAULT_PLAYBOOK["steps"])
    book["hour"] = min(max(int(book.get("hour") or 9), 0), 23)
    book["max_people"] = min(max(int(book.get("max_people") or 15), 1), 40)
    stops = [s for s in (book.get("stop_on") or []) if s in ("reply", "bounce", "unsubscribe", "no")]
    book["stop_on"] = stops or list(DEFAULT_PLAYBOOK["stop_on"])
    return book


def _steps(raw) -> list[dict]:
    out = []
    for s in raw if isinstance(raw, list) else []:
        if not isinstance(s, dict):
            continue
        channel = s.get("channel")
        try:
            day = int(s.get("day"))
        except (TypeError, ValueError):
            continue
        intent = str(s.get("intent") or "").strip()
        if channel in CHANNELS and 0 <= day <= 30 and intent:
            out.append({"day": day, "channel": channel, "intent": intent[:240]})
    return out or json.loads(json.dumps(DEFAULT_PLAYBOOK["steps"]))


def save_brief(conn, app: str, *, offer: str, who: str, ask: str) -> dict:
    identity.require(conn, app)
    if identity.kind(conn, app) != "outreach":
        raise ValueError("That app is not an outreach app.")
    doc = {"offer": offer.strip()[:600], "who": who.strip()[:300], "ask": ask.strip()[:300]}
    if not all(doc.values()):
        raise ValueError("The brief needs the offer, who you reach, and the ask.")
    with db.tx(conn):
        db.set_setting(conn, _key(app, "brief"), json.dumps(doc))
    return doc


def save_playbook(conn, app: str, book: dict) -> dict:
    identity.require(conn, app)
    if identity.kind(conn, app) != "outreach":
        raise ValueError("That app is not an outreach app.")
    clean = playbook_of(conn, app)  # defaults, then overlay the owner's copy below
    clean = {"hour": book.get("hour", clean["hour"]), "max_people": book.get("max_people", clean["max_people"]),
             "stop_on": book.get("stop_on", clean["stop_on"]), "steps": book.get("steps", clean["steps"])}
    clean = {**DEFAULT_PLAYBOOK, **clean}
    clean["steps"] = _steps(clean["steps"])
    clean["hour"] = min(max(int(clean["hour"]), 0), 23)
    clean["max_people"] = min(max(int(clean["max_people"]), 1), 40)
    with db.tx(conn):
        db.set_setting(conn, _key(app, "playbook"), json.dumps(clean))
    return playbook_of(conn, app)


def brief_ready(conn, app: str) -> bool:
    b = brief_of(conn, app)
    return all(str(b.get(k) or "").strip() for k in ("offer", "who", "ask"))


def event(conn, app: str, title: str, text: str) -> None:
    conn.execute("INSERT INTO outreach_event(user_id,app_id,at,title,text) VALUES(?,?,?,?,?)", (identity.USER_ID, app, db.iso(), title, text))


def _https(url: str) -> bool:
    return str(url or "").startswith("https://") and " " not in url


def _email_ok(value: str) -> bool:
    value = (value or "").strip()
    return "@" in value and "." in value.split("@")[-1] and " " not in value and len(value) <= 120


def scout(conn, app: str, client=None) -> dict:
    """One scout. Safe to run twice: a repeated market title is skipped. Refuses, in plain words, until the brief is filled in."""
    identity.require(conn, app)
    if identity.kind(conn, app) != "outreach":
        raise ValueError("That app is not an outreach app.")
    if not brief_ready(conn, app):
        return {"ok": False, "reason": "Write the offer, who you reach, and the ask before a scout."}
    brief, book = brief_of(conn, app), playbook_of(conn, app)
    result = llm.call("worker", user_content=json.dumps({"brief": brief, "playbook": book["steps"]}), schema=ScoutOut, app=app, conn=conn,
                      client=client, label="outreach scout", prompt_name=SCOUT_PROMPT, web_search={"max_uses": 5})
    kept, dropped = [], 0
    seen = {r["market"].strip().lower() for r in conn.execute("SELECT market FROM outreach_idea WHERE app_id=? AND user_id=?", (app, identity.USER_ID))}
    with db.tx(conn):
        for idea in (result.parsed.ideas if result.parsed else [])[:5]:
            market, who, ask, why = (idea.market.strip(), idea.who.strip(), idea.ask.strip(), idea.why.strip())
            if not all((market, who, ask, why, idea.evidence.strip())) or not _https(idea.source_url) or market.lower() in seen:
                dropped += 1
                continue
            iid = _id("oi_")
            conn.execute("INSERT INTO outreach_idea(id,user_id,app_id,market,who,ask,why,source_url,evidence,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,'new',?)",
                         (iid, identity.USER_ID, app, market[:160], who[:240], ask[:240], why[:600], idea.source_url[:300], idea.evidence.strip()[:600], db.iso()))
            seen.add(market.lower())
            kept.append(iid)
        event(conn, app, "Scout", f"{len(kept)} ideas kept, {dropped} dropped.")
    return {"ok": True, "ideas": kept, "dropped": dropped}


def apollo_lookup(query: str, *, http: httpx.Client | None = None) -> list[dict]:
    """People from Apollo, only when the key is saved. The key is never returned. A failure is an empty list."""
    key = config.secret_or_none("APOLLO_API_KEY")
    if not key:
        return []
    own = http is None
    http = http or httpx.Client(timeout=20)
    try:
        r = http.post("https://api.apollo.io/api/v1/mixed_people/search", headers={"x-api-key": key}, json={"q_keywords": query, "per_page": 10})
        people = r.json().get("people") or []
    except (httpx.HTTPError, ValueError, AttributeError):
        return []
    finally:
        if own:
            http.close()
    out = []
    for p in people:
        email = (p.get("email") or "").strip()
        if not _email_ok(email):
            continue
        name = (p.get("name") or email).strip()
        why = (p.get("title") or "") + (" at " + p["organization"]["name"] if isinstance(p.get("organization"), dict) and p["organization"].get("name") else "")
        out.append({"name": name[:120], "email": email, "why": why.strip()[:400] or "Listed by Apollo for this search.", "source_url": "https://app.apollo.io"})
    return out


def _due(day: int, hour: int) -> str:
    tz = ZoneInfo(config.cfg().get("timezone") or "UTC")
    local = db.utcnow().astimezone(tz) + timedelta(days=day)
    target = datetime(local.year, local.month, local.day, hour, 5, tzinfo=tz).astimezone(timezone.utc)
    if target <= db.utcnow():
        target = db.utcnow()
    return db.iso(target)


def _series_card(conn, app: str, idea: dict, people: list[dict], book: dict) -> Card:
    decide = (db.utcnow().date() + timedelta(days=14)).isoformat()
    last = max(s["day"] for s in book["steps"])
    shown = [{"name": p["name"], "email": p["email"], "why": p["why"],
              "touches": [{"day": t["day"], "channel": t["channel"], "subject": t["subject"], "body": t["body"]} for t in p["touches"]]} for p in people]
    return Card(
        result=f"Reach {idea['who']} in {idea['market']}", lane="outreach", theme=idea["market"][:80],
        why=f"{idea['why']} Evidence: {idea['evidence']} ({idea['source_url']})", cites=[],
        checks=list(CHECKS), target_metric="outreach.replies", baseline=0, min_sample=1, success_at=1, kill_at=0, decide_on=decide,
        lock_keys=[f"outreach:{app}:{idea['id']}"], cooldown_days=14,
        steps=[
            Step(type="outreach.arm", input={}),
            Step(type="outreach.watch", input={"armed": True}),
            Step(type="outreach.send", input={"armed": True}),
            Step(type="outreach.call", input={"armed": True}),
            Step(type="outreach.result", input={"when": "end", "after_hours": max(last, 1) * 24}),
        ],
        creative={"kind": "outreach", "idea_id": idea["id"], "playbook": book, "people": shown},
    ).from_source("Scout", idea["id"], market=idea["market"], audience=idea["who"], reference_url=idea["source_url"])


def _match(touches: list[TouchDraft], book: dict) -> bool:
    want = [(s["day"], s["channel"]) for s in book["steps"]]
    got = [(t.day, t.channel) for t in touches]
    if got != want:
        return False
    for t, step in zip(touches, book["steps"]):
        if not t.body.strip():
            return False
        if step["channel"] == "email" and not t.subject.strip():
            return False
    return True


def push(conn, app: str, idea_id: str, client=None, http: httpx.Client | None = None) -> dict:
    """Turn one idea into a waiting card: find people, write the series, then the same review and critic as any card the owner asks for."""
    from cc import brain
    identity.require(conn, app)
    idea = conn.execute("SELECT * FROM outreach_idea WHERE id=? AND app_id=? AND user_id=?", (idea_id, app, identity.USER_ID)).fetchone()
    if idea is None:
        raise KeyError(idea_id)
    if idea["status"] != "new":
        raise ValueError("That idea is already in the Queue.")
    if not brief_ready(conn, app):
        raise ValueError("Write the offer, who you reach, and the ask first.")
    brief, book = brief_of(conn, app), playbook_of(conn, app)
    idea_d = dict(idea)
    extra = apollo_lookup(f"{idea_d['who']} {idea_d['market']}", http=http) if config.secret_or_none("APOLLO_API_KEY") else []
    found = llm.call("worker", user_content=json.dumps({"brief": brief, "idea": {k: idea_d[k] for k in ("market", "who", "ask", "why", "evidence", "source_url")},
                                                       "playbook": book["steps"], "lookup": extra}),
                     schema=FoundOut, app=app, conn=conn, client=client, label="outreach qualify", prompt_name=QUALIFY_PROMPT)
    people = []
    for person in (found.parsed.people if found.parsed else []):
        if not _email_ok(person.email) or not person.why.strip() or not person.name.strip() or not _match(person.touches, book):
            continue
        people.append({"name": person.name.strip()[:120], "email": person.email.strip(), "why": person.why.strip()[:400],
                       "source_url": person.source_url if _https(person.source_url) else idea_d["source_url"],
                       "touches": [{"day": t.day, "channel": t.channel, "subject": t.subject.strip()[:180], "body": t.body.strip()[:2000], "intent": step["intent"]}
                                   for t, step in zip(person.touches, book["steps"])]})
        if len(people) >= book["max_people"]:
            break
    if not people:
        raise ValueError("No one with a public email and a full series was found, so nothing was queued.")
    card = _stamped(conn, _series_card(conn, app, idea_d, people, book))
    if why := missions.Room(conn, app).why_not(card, round_cap=False):
        raise ValueError(f"No free slot: {why}")
    if reasons := constitution.review(conn, app, card, brain._state().scoreboard(conn, app), brain._state().metric_ids(conn, app)):
        raise ValueError("The review turned it down: " + "; ".join(reasons))
    asked = brain._ask("critic", brain.CRITIC, {"snapshot": {"app": app}, "cards": [card.model_dump()]}, brain.Verdicts, conn, app=app, client=client, rules=True)
    score = next((x for x in asked.parsed.scores if x.index == 0), None) or brain.Score(index=0, score=0, reasons=["the critic did not score this card"])
    critic = {"by": "model", "score": score.score, "reasons": score.reasons, "asked_by_owner": True}
    with db.tx(conn):
        mid = missions.create(conn, app=app, lane="outreach", title=summary(card.intake.request, TITLE_LIMIT), theme=card.theme, status="waiting", card=card.model_dump())
        conn.execute("UPDATE mission SET critic=?, template=? WHERE id=?", (missions.canonical(critic), "outreach.series", mid))
        for person in people:
            pid = _id("op_")
            conn.execute("INSERT INTO outreach_person(id,user_id,app_id,mission_id,idea_id,name,email,why,source_url,status,sent_ids,created_at) VALUES(?,?,?,?,?,?,?,?,?,'kept','[]',?)",
                         (pid, identity.USER_ID, app, mid, idea_id, person["name"], person["email"], person["why"], person["source_url"], db.iso()))
            for touch in person["touches"]:
                body = touch["body"] if touch["channel"] == "call" else f"{touch['body']}\n\n{STOP_LINE}"
                conn.execute("INSERT INTO outreach_touch(id,user_id,app_id,mission_id,person_id,day,channel,intent,subject,body,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,'draft',?)",
                             (_id("ot_"), identity.USER_ID, app, mid, pid, touch["day"], touch["channel"], touch["intent"], touch["subject"], body, db.iso()))
        conn.execute("UPDATE outreach_idea SET status='queued', mission_id=? WHERE id=?", (mid, idea_id))
        event(conn, app, "Queued", f"{card.result} with {len(people)} people.")
    return {"ok": True, "id": mid, "critic": brain.owner_critic(conn, mid)}


def _stamped(conn, card: Card) -> Card:
    """The same stamp build_card applies: template version and the run settings the yes covers."""
    from cc import tplset
    version, run = tplset.current(conn, "outreach.series")
    show = run["show_me_first"]
    return card.model_copy(update={"template": "outreach.series", "template_version": version, "run": run, "show_me_first": show})


def _template_build(conn, app: str, draft) -> Card:
    """The registry build. A real card is made by push, which has the people. This only lets the template exist."""
    raise ValueError("Push an idea from Scout. A series is built from that idea, not from a blank draft.")


templates.register(templates.Template(
    "outreach.series", "An outreach series: find people, write the notes, then mail on the days in the playbook and raise a call brief.",
    "The emails on the card, to the people on the card, on those days. A reply cancels the rest. The call is not dialed.",
    ("theme",), _template_build))


def _person(conn, person_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM outreach_person WHERE id=?", (person_id,)).fetchone()
    return dict(row) if row else None


RESULT_HOLD = "Waiting for all emails and call outcomes before measuring this series."
ORDER_HOLD = "Waiting for an earlier touch in this sequence."


def _unfinished(conn, mid):
    return conn.execute("SELECT 1 FROM outreach_touch WHERE mission_id=? AND status NOT IN ('sent','done','canceled') LIMIT 1", (mid,)).fetchone()


def _wake(conn, mid):
    # Preserve the original due dates. Only the runner may execute an approved step.
    conn.execute("UPDATE job SET status='queued',error=NULL,updated_at=? WHERE mission_id=? AND status='paused' AND error=? "
                 "AND NOT EXISTS (SELECT 1 FROM outreach_touch t WHERE t.person_id=json_extract(job.input,'$.person_id') "
                 "AND t.day<json_extract(job.input,'$.day') AND t.status NOT IN ('sent','done','canceled'))", (db.iso(), mid, ORDER_HOLD))
    if not _unfinished(conn, mid):
        conn.execute("UPDATE job SET status='queued',error=NULL,updated_at=? WHERE mission_id=? AND status='paused' AND error=?", (db.iso(), mid, RESULT_HOLD))


def _cancel_rest(conn, mission_id: str, person_id: str, reason: str) -> None:
    now = db.iso()
    conn.execute("UPDATE job SET status='canceled', error=?, updated_at=? WHERE mission_id=? AND status IN ('queued','paused') AND json_extract(input,'$.person_id')=?",
                 (reason, now, mission_id, person_id))
    conn.execute("UPDATE outreach_touch SET status='canceled' WHERE mission_id=? AND person_id=? AND status IN ('draft','queued','ready')", (mission_id, person_id))
    conn.execute("UPDATE outreach_person SET status=? WHERE id=?", ("replied" if reason == "replied" else "stopped", person_id))
    _wake(conn, mission_id)


def _replied(conn, person: dict) -> bool:
    if person["status"] in ("replied", "stopped"):
        return True
    sent = set(json.loads(person["sent_ids"] or "[]"))
    if not person.get("thread_id") or not sent:
        return False
    try:
        ids = gmail.thread_message_ids(person["thread_id"])
    except (gmail.NotSignedIn, RuntimeError, httpx.HTTPError):
        raise jobs.PauseMission(states.GMAIL_NO_REPLIES) from None
    return any(i not in sent for i in ids)


def _stop_if_needed(ctx: jobs.Ctx, person: dict) -> str | None:
    if person["status"] in ("replied", "stopped"):
        return person["status"]
    if ctx.input.get("day", 0) == 0:
        return None
    if _replied(ctx.conn, person):
        _cancel_rest(ctx.conn, ctx.job["mission_id"], person["id"], "replied")
        return "replied"
    earlier = ctx.conn.execute("SELECT 1 FROM outreach_touch WHERE person_id=? AND day<? AND status NOT IN ('sent','done','canceled') LIMIT 1",
                               (person["id"], ctx.input["day"])).fetchone()
    if earlier:
        raise jobs.HoldJob(ORDER_HOLD)
    return None


@jobs.handler("outreach.arm", gated=True)
def arm(ctx: jobs.Ctx) -> dict:
    """Queue one job per person per playbook step, each at its own day. A second run finds the same jobs and adds nothing."""
    if ctx.dry_run:
        return {"dry_run": True}
    mission = ctx.job["mission_id"]
    card = json.loads(ctx.conn.execute("SELECT card FROM mission WHERE id=?", (mission,)).fetchone()[0])
    book = (card.get("creative") or {}).get("playbook") or playbook_of(ctx.conn, ctx.job["app"])
    hour, n = book["hour"], 0
    for person in ctx.conn.execute("SELECT * FROM outreach_person WHERE mission_id=?", (mission,)).fetchall():
        touches = ctx.conn.execute("SELECT * FROM outreach_touch WHERE person_id=? ORDER BY day", (person["id"],)).fetchall()
        for index, touch in enumerate(touches):
            kind = "outreach.call" if touch["channel"] == "call" else "outreach.send"
            due = _due(touch["day"], hour)
            if index:
                watch_at = db.iso(datetime.fromisoformat(due.replace("Z", "+00:00")) - timedelta(hours=1))
                jobs.enqueue(ctx.conn, "outreach.watch", {"person_id": person["id"], "day": touch["day"]}, app=ctx.job["app"], mission_id=mission,
                             run_after=watch_at if watch_at > db.iso() else db.iso(), idem_key=f"{mission}:{person['id']}:{touch['day']}:watch", seq=touch["day"])
            jid = jobs.enqueue(ctx.conn, kind, {"person_id": person["id"], "touch_id": touch["id"], "day": touch["day"]}, app=ctx.job["app"],
                               mission_id=mission, run_after=due, idem_key=f"{mission}:{person['id']}:{touch['day']}:{touch['channel']}", seq=touch["day"])
            ctx.conn.execute("UPDATE outreach_touch SET status='queued', run_after=?, job_id=? WHERE id=? AND status='draft'", (due, jid, touch["id"]))
            n += 1
    return {"queued": n}


@jobs.handler("outreach.watch", gated=True)
def watch(ctx: jobs.Ctx) -> dict:
    """Before a later note, read only this mission's thread. A reply cancels the rest of that person."""
    person = _person(ctx.conn, ctx.input.get("person_id", ""))
    if person is None:
        return {"skipped": "no such person"}
    if ctx.dry_run:
        return {"dry_run": True}
    reason = _stop_if_needed(ctx, person)
    return {"status": reason or "silent"}


@jobs.handler("outreach.send", gated=True)
def send(ctx: jobs.Ctx) -> dict:
    """Send the exact draft, or wait for a look when the card says so. Never mails an address that was not stored for this touch."""
    touch = ctx.conn.execute("SELECT * FROM outreach_touch WHERE id=?", (ctx.input.get("touch_id"),)).fetchone()
    person = _person(ctx.conn, ctx.input.get("person_id", "")) if touch else None
    if touch is None or person is None:
        return {"skipped": "missing touch"}
    if ctx.dry_run:
        return {"dry_run": True, "to": person["email"]}
    if touch["status"] in ("sent", "done", "canceled"):
        return {"skipped": "This touch is already closed."}
    if touch["status"] == "sending":
        raise jobs.PauseMission(states.UNCONFIRMED)
    if reason := _stop_if_needed(ctx, person):
        return {"skipped": reason}
    card = json.loads(ctx.conn.execute("SELECT card FROM mission WHERE id=?", (ctx.job["mission_id"],)).fetchone()["card"])
    if (card.get("show_me_first") or (card.get("run") or {}).get("show_me_first")) and not ctx.input.get("released"):
        raise jobs.HoldJob(PREVIEW_HOLD)
    # Commit intent before the outside write. Losing a response must never resend the same message.
    claimed = ctx.conn.execute("UPDATE outreach_touch SET status='sending' WHERE id=? AND status='queued'", (touch["id"],)).rowcount
    if not claimed:
        raise jobs.PauseMission(states.NOT_QUEUED)
    try:
        sent = gmail.deliver(person["email"], touch["subject"] or "", touch["body"], thread_id=person.get("thread_id"), dry_run=False)
    except gmail.NotSignedIn as e:  # authorization failed before Gmail accepted a send
        ctx.conn.execute("UPDATE outreach_touch SET status='queued' WHERE id=?", (touch["id"],))
        raise jobs.PauseMission(str(e)) from None
    except (RuntimeError, httpx.HTTPError):
        raise jobs.PauseMission(states.UNCONFIRMED) from None
    if not sent.get("id"):
        raise jobs.PauseMission(states.NO_RECEIPT)
    ids = json.loads(person["sent_ids"] or "[]")
    if sent.get("id"):
        ids.append(sent["id"])
    ctx.conn.execute("UPDATE outreach_person SET thread_id=COALESCE(thread_id, ?), sent_ids=?, status='sent' WHERE id=?",
                     (sent.get("thread_id"), json.dumps(ids), person["id"]))
    ctx.conn.execute("UPDATE outreach_touch SET status='sent' WHERE id=?", (touch["id"],))
    _wake(ctx.conn, ctx.job["mission_id"])
    return {"sent": person["email"], "day": touch["day"]}


@jobs.handler("outreach.call", gated=True)
def call(ctx: jobs.Ctx) -> dict:
    """Raise the call brief. The job being done means the brief is waiting, not that anyone was called."""
    touch = ctx.conn.execute("SELECT * FROM outreach_touch WHERE id=?", (ctx.input.get("touch_id"),)).fetchone()
    person = _person(ctx.conn, ctx.input.get("person_id", "")) if touch else None
    if touch is None or person is None:
        return {"skipped": "missing touch"}
    if ctx.dry_run:
        return {"dry_run": True, "who": person["name"]}
    if reason := _stop_if_needed(ctx, person):
        return {"skipped": reason}
    ctx.conn.execute("UPDATE outreach_touch SET status='ready' WHERE id=?", (touch["id"],))
    return {"ready": person["name"], "script": touch["body"]}


@jobs.handler("outreach.result", gated=True)
def result(ctx: jobs.Ctx) -> dict:
    """Close the card from the replies, meetings, and would-pay notes recorded for it."""
    if ctx.dry_run:
        return {"dry_run": True}
    mid = ctx.job["mission_id"]
    row = ctx.conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()
    if row is None or row["status"] in ("done", "killed"):
        return {"skipped": "already closed"}
    if _unfinished(ctx.conn, mid):
        raise jobs.HoldJob(RESULT_HOLD)
    value, sample = mission_result(ctx.conn, mid)
    summary = _summary(ctx.conn, mid)
    missions.finish(ctx.conn, mid, {"summary": summary, "value": value, "sample": sample}, "scale" if value else "inconclusive")
    return {"summary": summary}


def mission_result(conn, mission_id: str) -> tuple[float, int]:
    replied = conn.execute("SELECT COUNT(*) FROM outreach_person WHERE mission_id=? AND status='replied'", (mission_id,)).fetchone()[0]
    sample = conn.execute("SELECT COUNT(*) FROM outreach_person WHERE mission_id=?", (mission_id,)).fetchone()[0]
    meetings = conn.execute("SELECT COUNT(*) FROM outreach_touch WHERE mission_id=? AND outcome='meeting'", (mission_id,)).fetchone()[0]
    return float(replied + meetings), int(sample)


def _summary(conn, mission_id: str) -> str:
    people = conn.execute("SELECT status, COUNT(*) n FROM outreach_person WHERE mission_id=? GROUP BY status", (mission_id,)).fetchall()
    outcomes = conn.execute("SELECT outcome, COUNT(*) n FROM outreach_touch WHERE mission_id=? AND outcome IS NOT NULL GROUP BY outcome", (mission_id,)).fetchall()
    bits = [f"{r['n']} {r['status']}" for r in people]
    bits += [f"{r['n']} {r['outcome']}" for r in outcomes]
    return "Series closed: " + (", ".join(bits) or "no one was reached")


def log_outcome(conn, app: str, touch_id: str, outcome: str) -> dict:
    identity.require(conn, app)
    if outcome not in OUTCOMES:
        raise ValueError("The outcome is not one this series records.")
    touch = conn.execute("SELECT * FROM outreach_touch WHERE id=? AND app_id=? AND user_id=?", (touch_id, app, identity.USER_ID)).fetchone()
    if touch is None:
        raise KeyError(touch_id)
    if touch["status"] not in ("sent", "ready"):
        raise ValueError("Only a sent email or ready call can receive an outcome.")
    with db.tx(conn):
        conn.execute("UPDATE outreach_touch SET outcome=?, status='done' WHERE id=?", (outcome, touch_id))
        if outcome in ("replied", "stop", "not_interested"):
            _cancel_rest(conn, touch["mission_id"], touch["person_id"], "replied" if outcome == "replied" else "stopped")
        _wake(conn, touch["mission_id"])
    return {"ok": True, "id": touch_id, "outcome": outcome}


def mark_delivery(conn, app: str, touch_id: str, sent) -> dict:
    """The owner checked Gmail Sent for a touch stuck in `sending`. Sent: record it and let the card go on. Not sent: back to queued, so Resume sends it or Stop drops it."""
    identity.require(conn, app)
    if not isinstance(sent, bool):
        raise ValueError("Say whether the email was sent: yes or no.")
    touch = conn.execute("SELECT * FROM outreach_touch WHERE id=? AND app_id=?", (touch_id, app)).fetchone()
    if touch is None:
        raise KeyError(touch_id)
    if touch["status"] != "sending":
        raise ValueError("That note is not waiting on a delivery check.")
    mid, now = touch["mission_id"], db.iso()
    with db.tx(conn):
        if sent:
            conn.execute("UPDATE outreach_touch SET status='sent' WHERE id=?", (touch_id,))
            conn.execute("UPDATE outreach_person SET status='sent' WHERE id=?", (touch["person_id"],))
            conn.execute("UPDATE job SET status='done', error=NULL, output=?, updated_at=? WHERE id=? AND status IN ('paused','queued','failed')",
                         (json.dumps({"sent": "confirmed by you", "day": touch["day"]}), now, touch["job_id"]))
            _wake(conn, mid)
        else:
            conn.execute("UPDATE outreach_touch SET status='queued' WHERE id=?", (touch_id,))
        ledger.emit(conn, mid, "you", f"Day {touch['day']} note marked as {'sent' if sent else 'not sent'}.", job_id=touch["job_id"], step="outreach.send")
    if sent and conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()["status"] == "paused":
        try:
            missions.resume(conn, mid)
        except ValueError:
            pass  # another pause is still there; the card shows it
    return {"ok": True, "id": touch_id, "sent": sent}


def release(conn, app: str, touch_id: str) -> dict:
    """Let one held email go. Later notes keep the day they were given."""
    identity.require(conn, app)
    touch = conn.execute("SELECT * FROM outreach_touch WHERE id=? AND app_id=?", (touch_id, app)).fetchone()
    if touch is None or not touch["job_id"]:
        raise KeyError(touch_id)
    job = conn.execute("SELECT * FROM job WHERE id=?", (touch["job_id"],)).fetchone()
    if job is None or job["status"] != "paused" or job["error"] != PREVIEW_HOLD or job["type"] != "outreach.send":
        raise ValueError("That note is not waiting for a look.")
    data = json.loads(job["input"] or "{}")
    data["released"] = True
    conn.execute("UPDATE job SET input=?, status='queued', error=NULL, run_after=? WHERE id=?", (json.dumps(data), db.iso(), job["id"]))
    return {"ok": True, "id": touch_id}


def view(conn, app: str) -> dict:
    """What the Scout screen reads. Store apps get an empty list so the fetch still succeeds."""
    kind = identity.kind(conn, app) if identity.row(conn, app) else "store"
    if kind != "outreach":
        return {"app": app, "kind": kind, "ready": False, "ideas": [], "calls": [], "sending": [], "brief": None, "playbook": None}
    ideas = [dict(r) for r in conn.execute("SELECT * FROM outreach_idea WHERE app_id=? AND user_id=? ORDER BY created_at DESC", (app, identity.USER_ID))]
    calls = [dict(r) for r in conn.execute(
        "SELECT t.id, t.mission_id, t.body, t.status, t.outcome, p.name, p.email, p.why FROM outreach_touch t JOIN outreach_person p ON p.id=t.person_id "
        "WHERE t.app_id=? AND t.channel='call' AND t.status IN ('ready','queued') ORDER BY t.day", (app,))]
    held = [dict(r) for r in conn.execute("SELECT t.id,t.mission_id,t.subject,t.body,p.name,p.email FROM outreach_touch t "
            "JOIN job j ON j.id=t.job_id JOIN outreach_person p ON p.id=t.person_id "
            "WHERE t.app_id=? AND t.user_id=? AND t.channel='email' AND j.status='paused' AND j.error=? ORDER BY t.run_after,t.id",
            (app, identity.USER_ID, PREVIEW_HOLD))]
    sending = [dict(r) for r in conn.execute("SELECT t.id,t.mission_id,p.name,p.email,t.subject FROM outreach_touch t JOIN outreach_person p ON p.id=t.person_id "
               "WHERE t.app_id=? AND t.user_id=? AND t.status='sending' ORDER BY t.run_after,t.id", (app, identity.USER_ID))]  # sent, but no receipt came back: the owner says whether it went
    outcomes = dict(conn.execute("SELECT outcome,COUNT(*) FROM outreach_touch WHERE app_id=? AND outcome IS NOT NULL GROUP BY outcome", (app,)))
    replied = conn.execute("SELECT COUNT(*) FROM outreach_person WHERE app_id=? AND status='replied'", (app,)).fetchone()[0]
    return {"held": held, "sending": sending, "outcomes": outcomes, "replied": replied, "app": app, "user_id": identity.USER_ID, "kind": "outreach", "ready": brief_ready(conn, app), "brief": brief_of(conn, app),
            "playbook": playbook_of(conn, app), "ideas": ideas, "calls": calls}


def flow_view(conn, app: str) -> dict:
    """The pulse for an outreach app. The reel flow is not called."""
    room = missions.Room(conn, app)
    waiting = conn.execute("SELECT COUNT(*) FROM mission WHERE app=? AND status='waiting' AND lane!='decision'", (app,)).fetchone()[0]
    ideas_n = conn.execute("SELECT COUNT(*) FROM outreach_idea WHERE app_id=? AND status='new'", (app,)).fetchone()[0]
    return {"app": app, "kind": "outreach", "user_id": identity.USER_ID,
            "next_up": None, "stages": [], "ready": brief_ready(conn, app),
            "waiting": {"decisions": {"waiting": room.decisions, "limit": room.lim["decisions_waiting"], "free": room.decisions_free()},
                        "cards": waiting, "ideas": ideas_n},
            "blockers": [] if brief_ready(conn, app) else [{"key": "brief", "text": "Write the offer, who you reach, and the ask. Scout stays off until then."}]}
