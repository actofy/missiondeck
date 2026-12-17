"""Every recurring job in one list: what it does, which models it calls, how often it runs, what a run costs, when it ran last and when it is next due.
`cc tick` asks `due` for each job; Settings shows `view` and changes a job with `set`. Defaults come from config.yaml; an owner's change is stored in
the database (`schedule.<id>` settings and a short change log), and config.yaml is never rewritten. A job that is off is skipped by the tick; it can
still be run by hand. Contract: docs/api-v1.md (`GET /api/v1/schedules`)."""
import json
import statistics
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from cc import api, brain, config, db, fetcher, judge, market, outreach, search, stores, system

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAMES = dict(zip(WEEKDAYS, ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")))
KINDS = ("hours", "daily", "weekly", "monthly")
FIELDS = {"hours": ("hours",), "daily": ("hour",), "weekly": ("day", "hour"), "monthly": ("day_of_month", "hour")}
GROUPS = ("decisions", "reels", "search", "stores", "outreach", "numbers")
CHANGES_KEY, KEEP_CHANGES = "schedule.changes", 30
RUNS_READ = 5                # an estimate is the mean of the last this many days with spend for the job
MONTH_DAYS = 30
EXAM_PAIRS, EXAM_MAX_USD = 150, 0.5   # what `cc judge exam` uses when it is given nothing
RUN_HOURS = 2                # the morning round's cards are looked for this long after it starts
WEEKLY_JOBS = ("reels.score_tags", "ads.stage_winners", "retro.weekly", "scout.weekly")


@dataclass(frozen=True)
class Job:
    id: str
    group: str
    title: str
    what: str
    default: Callable[[], dict]                       # {"enabled": bool, "every": {...}} from config.yaml (or the build's own choice for a new job)
    roles: Callable[[str], tuple[str, ...]] = lambda app: ()   # a role from config.yaml `models`, or "local:<name>" for a local model
    labels: tuple[str, ...] = ()                      # spend labels one run writes
    maximum: Callable[[str], float | None] = lambda app: None  # what one run may cost at most, from its own config
    choices: tuple[str, ...] = KINDS
    legacy: tuple[str, str] | None = None             # (setting key, kind) that `cc tick` used before schedules existed; read and kept up to date
    marker: str | None = None                         # a setting that records the last run by itself (the numbers' `last_ok`)


def _conf(app: str, mod, fn: str) -> dict:
    try:
        return getattr(mod, fn)(app) if mod.configured(app) else {}
    except OSError:
        return {}


def _daily() -> dict:
    return {"enabled": True, "every": {"kind": "daily", "hour": config.cfg().get("brain_hour", 6)}}


def _weekly() -> dict:
    c = config.cfg()
    return {"enabled": True, "every": {"kind": "weekly", "day": c.get("weekly_day", "mon"), "hour": c.get("weekly_hour", 7)}}


def _new(every: dict) -> Callable[[], dict]:
    """A job that is off until the owner switches it on."""
    return lambda: {"enabled": False, "every": every}


def _market_roles(app: str) -> tuple[str, ...]:
    m = _conf(app, market, "mcfg")
    return (m.get("decode", {}).get("role", "parse"), m.get("patterns", {}).get("role", "worker"))


def _market_max(app: str) -> float | None:
    m = _conf(app, market, "mcfg")
    return float(m["decode"]["max_usd"]) + float(m["patterns"]["max_usd"]) if m else None


def _exam_model(app: str) -> str | None:
    return _conf(app, market, "mcfg").get("judge", {}).get("model")


def _exam_roles(app: str) -> tuple[str, ...]:
    return (m,) if (m := _exam_model(app)) else ()


def _exam_max(app: str) -> float | None:
    m = _exam_model(app)
    return None if m is None else 0.0 if m.startswith("local:") else EXAM_MAX_USD


SOURCE_TEXT = {  # source: (title, what)
    "revenuecat": ("Revenue numbers", "Pulls subscribers, revenue and trials from RevenueCat."),
    "posthog": ("App usage numbers", "Pulls what people do in the app (installs, opens, film views) from PostHog."),
    "posthog_web": ("Website numbers", "Pulls website visits and where they came from, from PostHog."),
    "posthog_errors": ("App error numbers", "Pulls crashes and errors from PostHog, and from Sentry when it is set up."),
    "reviews": ("App Store reviews", "Reads the public App Store customer reviews and groups what people say."),
    "experiments": ("Experiments and offers", "Reads the running PostHog experiments and feature flags and the RevenueCat offerings."),
    "asc": ("App Store numbers", "Reads the App Store Connect reports saved on the drive: impressions, downloads and conversion."),
    "appleads": ("Apple Ads numbers", "Reads the Apple Ads reports saved on the drive: spend, taps and installs."),
    "meta_ads": ("Meta Ads numbers", "Pulls the daily Meta Ads account and campaign results (read only)."),
    "posts": ("Post results", "Reads the views and watch time of our own posts from each platform."),
    "competitors": ("Competitor listings", "Reads the competitors' public App Store listings: name, version, rating and screenshots."),
}


def jobs() -> list[Job]:
    """Every recurring job, in the order Settings shows them (grouped). The numbers are one job per source in config.yaml `collect_every_hours`."""
    out = [
        Job("brain.morning", "decisions", "Morning planning round", "The planner reads the numbers and writes mission cards; the critic scores each one before it reaches the Queue.",
            _daily, roles=lambda app: ("ceo", "critic"), labels=(brain.CEO, brain.CRITIC), legacy=("brain.last_morning", "daily")),
        Job("brain.judge", "decisions", "Verdicts on finished missions", "Missions whose decide-on date has passed get a verdict from their number, and a model writes the lesson.",
            _daily, roles=lambda app: ("worker",), labels=(brain.LESSON,), legacy=("brain.last_morning", "daily")),
        Job("retro.weekly", "decisions", "Weekly review", "A standing mission reviews predictions against results, declines and holds, and raises decision cards for wording or rule changes.",
            _weekly, roles=lambda app: ("ceo",), labels=(system.RETRO,), legacy=("weekly.last_week", "weekly")),
        Job("scout.weekly", "decisions", "Weekly AI radar", "A standing mission searches release notes and watched repos for AI improvements that fit this system's weak points.",
            _weekly, roles=lambda app: ("ceo",), labels=(system.SCOUT,), legacy=("weekly.last_week", "weekly")),
        Job("market.run", "reels", "Reel market run", "Sweeps the channels we watch, decodes the kept reels and groups their openings into patterns.",
            _new({"kind": "weekly", "day": "mon", "hour": 5}), roles=_market_roles, labels=("market decode", "market patterns"), maximum=_market_max),
        Job("judge.exam", "reels", "Judge exam", "Tests the judge model on pairs of reels: it must pick the real outlier both ways round before it may be used.",
            _new({"kind": "monthly", "day_of_month": 1, "hour": 5}), roles=_exam_roles, labels=("judge pair",), maximum=_exam_max),
        Job("reels.score_tags", "reels", "Score the reel tags", "Works out which hooks, pacing, topics and formats earn their place, from our own posts.",
            _weekly, legacy=("weekly.last_week", "weekly")),
        Job("ads.stage_winners", "reels", "Stage winners as ad drafts", "Winning reels become paused ad drafts; nothing is published.",
            _weekly, legacy=("weekly.last_week", "weekly")),
        Job("search.run", "search", "Search run", "Reads our own pages and asks the AI engines our questions, to see who is named and cited.",
            _new({"kind": "weekly", "day": "mon", "hour": 5}), roles=lambda app: (_conf(app, search, "scfg").get("panel", {}).get("role", "parse"),),
            labels=("search panel",), maximum=lambda app: float(c["panel"]["max_usd"]) if (c := _conf(app, search, "scfg")) else None),
        Job("search.propose", "search", "Page card planner", "The planner picks at most two page cards from the biggest gaps; the critic scores each one.",
            _new({"kind": "weekly", "day": "mon", "hour": 6}), roles=lambda app: (_conf(app, search, "scfg").get("planner", {}).get("role", "worker"), "critic"), labels=("search planner",)),
        Job("stores.refresh", "stores", "Read the stores", "Reads what the App Store and Google Play show about the app now: listing, ranks, reviews, pages. Free, GET only.",
            _daily, labels=()),
        Job("stores.agent_fetch", "stores", "Agent fetch for the stores", "A read-only agent looks up what no read reaches (App Store tags, public Play numbers, competitor listings), one question a topic, each with its maximum.",
            _new({"kind": "weekly", "day": "mon", "hour": 9}), roles=lambda app: ("worker",), labels=(fetcher.LABEL,),
            maximum=lambda app: float(fetcher.fcfg()["max_usd"]) * len(fetcher.TOPICS) if stores.configured(app) else None),
        Job("backup.daily", "numbers", "Database backup", "Copies the database with SQLite's backup API, checks the copy, and keeps the newest 14 on the 2 TB drive and in iCloud Drive. Free.",
            lambda: {"enabled": True, "every": {"kind": "daily", "hour": int((config.cfg().get("backup") or {}).get("hour", 3))}}, choices=("daily",)),
        Job("cleanup.weekly", "numbers", "Weekly cleanup", "Removes closed cards' worktrees, render scraps older than 30 days, briefs that belong to no card and old rotated logs, but only when a database backup under 26 hours old exists. Free.",
            lambda: {"enabled": True, "every": {"kind": "weekly", "day": "sun", "hour": 4}}, choices=("weekly",)),
        Job("outreach.scout", "outreach", "Outreach scout", "Looks for markets that have not adopted the offer, and keeps the ideas that cite a page.",
            _new({"kind": "weekly", "day": "mon", "hour": 8}), roles=lambda app: ("worker",), labels=("outreach scout",)),
    ]
    for source in config.cfg().get("collect_every_hours", {}):
        title, what = SOURCE_TEXT.get(source, (source.replace("_", " ").capitalize() + " numbers", f"Pulls the {source.replace('_', ' ')} numbers."))
        out.append(Job(f"collect.{source}", "numbers", title, what, (lambda s=source: {"enabled": True, "every": {"kind": "hours", "hours": config.cfg()["collect_every_hours"][s]}}),
                       choices=("hours",), marker=f"collect.{source}.last_ok"))
    return out


def find(id_: str) -> Job:
    for j in jobs():
        if j.id == id_:
            return j
    raise KeyError(id_)


# ---- default, change and merge ---------------------------------------------------------------------------------------

def _stored(conn, id_: str) -> dict:
    try:
        v = json.loads(db.get_setting(conn, f"schedule.{id_}") or "{}")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def get(conn, id_: str) -> dict:
    """The job's default merged with the owner's change: {id, enabled, every, default, changed_at}. KeyError for an unknown id."""
    default = find(id_).default()
    s = _stored(conn, id_)
    return {"id": id_, "enabled": s.get("enabled", default["enabled"]), "every": s.get("every", default["every"]), "default": default, "changed_at": s.get("at")}


def phrase(enabled: bool, every: dict) -> str:
    """The frequency in plain words, for the change log and the table."""
    if not enabled:
        return "off"
    k = every["kind"]
    if k == "hours":
        h = every["hours"]
        return "every hour" if h == 1 else "every day" if h == 24 else f"every {h // 24} days" if h % 24 == 0 else f"every {h} hours"
    at = f"{every['hour']:02d}:00"
    if k == "daily":
        return f"daily at {at}"
    return f"weekly, {DAY_NAMES[every['day']]} {at}" if k == "weekly" else f"monthly, day {every['day_of_month']} at {at}"


def parse_every(text: str) -> dict:
    """`hours:6`, `daily:6`, `weekly:mon:7`, `monthly:1:7` as the frequency object."""
    kind, *rest = text.split(":")
    if kind not in FIELDS or len(rest) != len(FIELDS[kind]):
        raise ValueError("A frequency looks like hours:6, daily:6, weekly:mon:7 or monthly:1:7.")
    out = {"kind": kind}
    for name, raw in zip(FIELDS[kind], rest):
        try:
            out[name] = raw if name == "day" else int(raw)
        except ValueError:
            raise ValueError(f"{raw!r} is not a whole number.") from None
    return out


def _whole(v, lo: int, hi: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _check_every(job: Job, e) -> dict:
    """The frequency in its one canonical shape, or ValueError in plain words."""
    if not isinstance(e, dict):
        raise ValueError("That is not a frequency.")
    kind = e.get("kind")
    if kind not in KINDS:
        raise ValueError("The kind must be hours, daily, weekly or monthly.")
    if kind not in job.choices:
        raise ValueError(f"{job.title} can only run: {', '.join(job.choices)}.")
    if extra := e.keys() - {"kind", *FIELDS[kind]}:
        raise ValueError(f"A {kind} frequency has no {sorted(extra)[0]}.")
    rules = {"hours": (_whole, (1, 168), "Hours must be a whole number from 1 to 168."), "hour": (_whole, (0, 23), "The hour must be from 0 to 23."),
             "day": (lambda v, *_: v in WEEKDAYS, (), "The day must be Monday to Sunday."), "day_of_month": (_whole, (1, 28), "The day of the month must be from 1 to 28.")}
    for name in FIELDS[kind]:
        check, args, message = rules[name]
        if not check(e.get(name), *args):
            raise ValueError(message)
    return {"kind": kind, **{name: e[name] for name in FIELDS[kind]}}


def set(conn, app: str, id_: str, enabled=None, every=None, reset: bool = False) -> dict:  # noqa: A001 - the contract's name
    """Switch a job on or off and/or change how often it runs; `reset` goes back to the default. Raises ValueError in plain words when the change is
    not allowed. Records the change in the log. A job that would start at once because of the change waits for its next time instead (so switching
    a paid job on never spends at once; run it by hand for that). Returns the job as `view` shows it."""
    try:
        job = find(id_)
    except KeyError:
        raise ValueError("There is no such schedule.") from None
    if reset and (enabled is not None or every is not None):
        raise ValueError("Go back to the default on its own.")
    if not reset and enabled is None and every is None:
        raise ValueError("Nothing was changed.")
    if enabled is not None and not isinstance(enabled, bool):
        raise ValueError("On or off must be yes or no.")
    before = get(conn, id_)
    change = {} if reset else {k: v for k, v in _stored(conn, id_).items() if k != "at"}
    if enabled is not None:
        change["enabled"] = enabled
    if every is not None:
        change["every"] = _check_every(job, every)
    change = {k: v for k, v in change.items() if v != before["default"][k]}  # what equals the default is not a change
    after = {"enabled": change.get("enabled", before["default"]["enabled"]), "every": change.get("every", before["default"]["every"])}
    if after != {"enabled": before["enabled"], "every": before["every"]}:
        if change:
            db.set_setting(conn, f"schedule.{id_}", json.dumps({**change, "at": db.iso()}, sort_keys=True))
        else:
            conn.execute("DELETE FROM setting WHERE key=?", (f"schedule.{id_}",))
        log = json.loads(db.get_setting(conn, CHANGES_KEY) or "[]")
        log.insert(0, {"at": db.iso(), "id": id_, "from": phrase(before["enabled"], before["every"]), "to": phrase(after["enabled"], after["every"]), "by": "owner"})
        db.set_setting(conn, CHANGES_KEY, json.dumps(log[:KEEP_CHANGES]))
        now = db.utcnow()
        if due(conn, id_, now):
            mark(conn, id_, now, seed=True)
    return job_view(conn, app, job, db.utcnow())


# ---- when ------------------------------------------------------------------------------------------------------------

def _local(now: datetime) -> datetime:
    return now.astimezone(ZoneInfo(config.cfg()["timezone"]))


def _when(text: str | None) -> datetime | None:
    try:
        d = datetime.fromisoformat(text) if text else None
    except ValueError:
        return None
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


def period_id(every: dict, local: datetime) -> str:
    """Names the day (`2026-12-04`), ISO week (`2026-W49`) or month (`2026-12`) a job last started in; the tick's old settings use the first two."""
    k = every["kind"]
    if k == "daily":
        return local.date().isoformat()
    if k == "weekly":
        year, week, _ = local.isocalendar()
        return f"{year}-W{week:02d}"
    return local.strftime("%Y-%m")


def _slot(every: dict, local: datetime) -> datetime:
    """This period's start time, in local time (not an hours job)."""
    k, tz = every["kind"], local.tzinfo
    day = (local.date() if k == "daily" else local.date() - timedelta(days=local.isoweekday() - 1) + timedelta(days=WEEKDAYS.index(every["day"])) if k == "weekly"
           else date(local.year, local.month, every["day_of_month"]))
    return datetime.combine(day, time(every["hour"]), tzinfo=tz)


def _after(every: dict, slot: datetime) -> datetime:
    """The start time of the period after the one `slot` is in."""
    k = every["kind"]
    day = (slot.date() + timedelta(days=1 if k == "daily" else 7) if k != "monthly"
           else date(slot.year + (slot.month == 12), slot.month % 12 + 1, every["day_of_month"]))
    return datetime.combine(day, time(every["hour"]), tzinfo=slot.tzinfo)


def _last(conn, job: Job, every: dict) -> str | None:
    """When (hours) or in which period (the rest) the job last started."""
    v = db.get_setting(conn, job.marker or f"schedule.{job.id}.last")
    if v is None and job.legacy and job.legacy[1] == every["kind"]:
        v = db.get_setting(conn, job.legacy[0])
    return v


def due(conn, id_: str, now: datetime) -> bool:
    """Whether the job should start now: it is on, its time has come, and it has not started in this period (this day, week or month; for
    `hours`, the last start is at least that many hours ago). Reads only; `mark` records the start."""
    st, job = get(conn, id_), find(id_)
    if not st["enabled"]:
        return False
    every, last = st["every"], _last(conn, job, st["every"])
    if every["kind"] == "hours":
        started = _when(last)
        return started is None or now - started >= timedelta(hours=every["hours"])
    local = _local(now)
    return local >= _slot(every, local) and last != period_id(every, local)


def mark(conn, id_: str, now: datetime, seed: bool = False) -> None:
    """Record that the job starts now. The tick calls it before the work, so a crash cannot repeat paid calls in the same period. The numbers
    record their own pull and are not marked. `seed` (a change that would start the job at once) only keeps it from starting; it is not a run."""
    st, job = get(conn, id_), find(id_)
    if job.marker:
        return
    every = st["every"]
    value = db.iso(now) if every["kind"] == "hours" else period_id(every, _local(now))
    db.set_setting(conn, f"schedule.{id_}.last", value)
    if not seed:
        db.set_setting(conn, f"schedule.{id_}.ran", db.iso(now))
        if job.legacy and job.legacy[1] == every["kind"]:
            db.set_setting(conn, job.legacy[0], value)


def next_due(conn, id_: str, now: datetime) -> datetime | None:
    """When the job would next start (local time; `now` when it is due already), or None when it is off."""
    st, job = get(conn, id_), find(id_)
    if not st["enabled"]:
        return None
    every, last, local = st["every"], _last(conn, job, st["every"]), _local(now)
    if every["kind"] == "hours":
        started = _when(last)
        return local if started is None else max(local, (started + timedelta(hours=every["hours"])).astimezone(local.tzinfo))
    slot = _slot(every, local)
    if last != period_id(every, local):
        return max(slot, local)
    return _after(every, slot)


# ---- what a run costs, what it did -----------------------------------------------------------------------------------

def _money(usd: float) -> str:
    return f"${usd:.2f}" if usd >= 1 else f"{round(usd * 100)} cents" if usd >= 0.005 else "under a cent"


def estimate(conn, app: str, job: Job) -> tuple[float, str]:
    """(usd, note): the mean of the last runs' spend rows for this job's labels, else its configured maximum, else 0 with the reason."""
    if not job.roles(app):
        return 0.0, "No model is called, so a run costs nothing."
    if job.labels:
        rows = [r[0] for r in conn.execute(f"SELECT SUM(usd) FROM spend WHERE app=? AND label IN ({','.join('?' * len(job.labels))}) AND usd>0 "
                                           "GROUP BY substr(at,1,10) ORDER BY substr(at,1,10) DESC LIMIT ?", (app, *job.labels, RUNS_READ))]
        if rows:
            return round(statistics.fmean(rows), 4), f"about {_money(statistics.fmean(rows))} a run, from the last {len(rows)} run{'s' if len(rows) != 1 else ''}"
    top = job.maximum(app)
    if top == 0:
        return 0.0, "Runs on a local model, so it costs nothing."
    if top:
        return round(top, 4), f"no run on record yet; a run stops at {_money(top)}"
    return 0.0, "No run on record yet, so there is no estimate."


def calls(app: str, job: Job) -> list[dict]:
    out = []
    for r in job.roles(app):
        out.append({"role": "judge", "model": r} if r.startswith("local:") else {"role": r, "model": config.cfg()["models"].get(r, r)})
    return out


def _cards_after(conn, app: str, ran: str | None) -> str | None:
    if not ran:
        return None
    end = db.iso(_when(ran) + timedelta(hours=RUN_HOURS))
    n = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM mission WHERE app=? AND lane<>'system' AND created_at>=? AND created_at<=? GROUP BY status", (app, ran, end))}
    if not n:
        return "No cards were proposed."
    return f"{sum(n.values())} card{'s' if sum(n.values()) != 1 else ''} proposed, {n.get('waiting', 0)} waiting for you, {n.get('rejected', 0)} turned down."


def _judged_after(conn, app: str, ran: str | None) -> str | None:
    if not ran:
        return None
    n = conn.execute("SELECT COUNT(*) FROM mission WHERE app=? AND verdict IS NOT NULL AND updated_at>=? AND updated_at<=?", (app, ran, db.iso(_when(ran) + timedelta(hours=RUN_HOURS)))).fetchone()[0]
    return f"{n} mission{'s' if n != 1 else ''} judged." if n else "No mission was due for a verdict."


def _system_card(conn, app: str, template: str) -> str | None:
    r = conn.execute("SELECT status FROM mission WHERE app=? AND json_extract(card,'$.template')=? ORDER BY created_at DESC LIMIT 1", (app, template)).fetchone()
    return f"The latest card is {r[0]}." if r else None


def _run_note(state: dict) -> tuple[str | None, str | None]:
    """(started, result) from a market or search run's own state."""
    if not state.get("started_at"):
        return None, None
    s = state.get("state")
    note = "Running now." if s == "running" else (f"Stopped: {state['note']}" if state.get("note") and s == "stopped" else "Stopped." if s == "stopped" else
                                                  f"Finished; the model calls cost {_money(float(state.get('spent_usd') or 0))}." + (f" {state['note']}" if state.get("note") else ""))
    return state["started_at"], note


def last_run(conn, app: str, job: Job) -> tuple[str | None, str | None]:
    """(when it last started, a plain line about what it did), each None when not known."""
    if job.marker:
        return db.get_setting(conn, job.marker), None
    if job.id == "backup.daily":
        err = db.get_setting(conn, "backup.last_error")
        return db.get_setting(conn, "backup.last_at"), ("Failed: " + err[:160]) if err else "Copied and checked."
    if job.id == "market.run":
        return _run_note(market.run_state(conn, app))
    if job.id == "search.run":
        return _run_note(search.run_state(conn, app))
    if job.id == "judge.exam":
        e = judge.exam_result(conn, m) if (m := _exam_model(app)) else None
        return (e["at"], f"{'Passed' if e['passed'] else 'Did not pass'}: {e['pairs']} pairs, the real outlier picked in {round(e['correct'] * 100)}% of the steady ones.") if e else (None, None)
    ran = db.get_setting(conn, f"schedule.{job.id}.ran") or (conn.execute(f"SELECT MAX(at) FROM spend WHERE app=? AND label IN ({','.join('?' * len(job.labels))})", (app, *job.labels)).fetchone()[0] if job.labels else None)
    result = {"brain.morning": lambda: _cards_after(conn, app, ran), "brain.judge": lambda: _judged_after(conn, app, ran),
              "retro.weekly": lambda: _system_card(conn, app, "retro.weekly"), "scout.weekly": lambda: _system_card(conn, app, "scout.weekly"),
              "search.propose": lambda: db.get_setting(conn, "schedule.search.propose.note") or None}.get(job.id)
    return ran, result() if result else None


# ---- the view --------------------------------------------------------------------------------------------------------

def _runs_a_month(every: dict) -> float:
    return {"hours": lambda: 24 * MONTH_DAYS / every.get("hours", 1), "daily": lambda: MONTH_DAYS, "weekly": lambda: MONTH_DAYS / 7, "monthly": lambda: 1}[every["kind"]]()


def job_view(conn, app: str, job: Job, now: datetime) -> dict:
    st = get(conn, job.id)
    usd, note = estimate(conn, app, job)
    ran, result = last_run(conn, app, job)
    nxt = next_due(conn, job.id, now)
    c = calls(app, job)
    return {"id": job.id, "group": job.group, "title": job.title, "what": job.what, "calls": c, "uses_model": bool(c), "est_usd": usd, "est_note": note,
            "enabled": st["enabled"], "every": st["every"], "default": st["default"], "choices": list(job.choices),
            "last_run": ran, "last_result": result, "next_due": db.iso(nxt) if nxt else None, "changed_at": st["changed_at"]}


def view(conn, app: str, now: datetime | None = None) -> dict:
    """The contract's object for `GET /api/v1/schedules`."""
    now = now or db.utcnow()
    rows = sorted(jobs(), key=lambda j: GROUPS.index(j.group))
    from cc import identity
    is_outreach = identity.kind(conn, app) == "outreach"
    rows = [j for j in rows if (j.group == "outreach") == is_outreach]
    ids = {j.id for j in rows}
    out = [job_view(conn, app, j, now) for j in rows]
    scheduled = sum(j["est_usd"] * _runs_a_month(j["every"]) for j in out if j["enabled"])
    status = api.status(conn)
    return {"app": app, "timer": {**status["timer"], "every_minutes": config.tick_minutes()}, "timezone": config.cfg()["timezone"],
            "month": {"spent_usd": status["spend"]["spent_usd"], "cap_usd": status["spend"]["cap_usd"], "scheduled_usd": round(scheduled, 2)},
            "jobs": out, "changes": [c for c in json.loads(db.get_setting(conn, CHANGES_KEY) or "[]") if c["id"] in ids]}


def table(conn, app: str, now: datetime | None = None) -> str:
    """The jobs in plain text: id, on or off, how often, when it next starts (`now` when it would start at the next tick) and a run's cost."""
    now = now or db.utcnow()
    tz = ZoneInfo(config.cfg()["timezone"])
    rows = []
    for j in view(conn, app, now)["jobs"]:
        nxt = datetime.fromisoformat(j["next_due"].replace("Z", "+00:00")) if j["next_due"] else None
        start = "off" if nxt is None else "now" if due(conn, j["id"], now) else nxt.astimezone(tz).strftime("%a %b %d %H:%M")
        rows.append((j["id"], phrase(j["enabled"], j["every"]), start, _money(j["est_usd"]) if j["uses_model"] else "no model"))
    head = ("job", "runs", "next start", "a run costs")
    width = [max(len(r[i]) for r in (head, *rows)) for i in range(4)]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(r, width)).rstrip() for r in (head, *rows))
