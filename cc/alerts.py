"""Proactive alerts and daily digest over Slack, Discord, or Telegram webhooks (using env keys already in .env).
Every alert is deduplicated so a 15-minute tick never spams, and dry-run previews without sending."""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timedelta

import httpx

from cc import pricing, config, db, product, state, states

TIMEOUT = 15


def channels_status() -> list[dict]:
    """Which alert channels are configured (env var names only, never values)."""
    slack = bool(config.secret_or_none("SLACK_SHIP_WEBHOOK_URL"))
    discord = bool(config.secret_or_none("DISCORD_ALERT_WEBHOOK_URL"))
    telegram = bool(config.secret_or_none("TELEGRAM_BOT_TOKEN") and config.secret_or_none("TELEGRAM_CHAT_ID"))
    return [
        {"id": "slack", "label": "Slack webhook", "env": "SLACK_SHIP_WEBHOOK_URL", "ready": slack},
        {"id": "discord", "label": "Discord webhook", "env": "DISCORD_ALERT_WEBHOOK_URL", "ready": discord},
        {"id": "telegram", "label": "Telegram bot", "env": "TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID", "ready": telegram},
    ]



def pending_alerts(conn, app: str) -> list[dict]:
    """High-priority alerts that have not been sent today yet."""
    today = db.utcnow().date().isoformat()
    sb = state.scoreboard(conn, app)
    alerts: list[dict] = []

    for h in sb["health"]:
        if not h["ok"]:
            alerts.append({"key": f"health:{h['key']}:{today}", "level": "warn",
                           "text": f"[{app}] Health issue ({h['key']}): {h['detail']}"})

    for provider, cap in pricing.caps(conn).items():
        if cap and cap > 0:
            spent = db.month_spend(conn, provider)
            if spent >= cap * 0.8:
                alerts.append({"key": f"cap:{provider}:{today[:7]}", "level": "warn",
                               "text": f"[{app}] {provider} spend reached ${spent:.2f} of ${cap:.0f} monthly cap ({spent/cap*100:.0f}%)."})

    signals = product.health_signals_view(conn, app)
    for err in signals["errors"][:2]:
        if (err.get("users") or 0) >= 3:
            sig_hash = hashlib.sha1((err.get("message") or "").encode()).hexdigest()[:10]
            alerts.append({"key": f"err:{sig_hash}:{today}", "level": "critical",
                           "text": f"[{app}] App error affecting {err.get('users')} users: {(err.get('message') or '')[:120]}"})

    unseen = []
    for a in alerts:
        if db.get_setting(conn, f"alert.sent.{a['key']}") != "1":
            unseen.append(a)
    return unseen


def _post_webhooks(text: str, *, http: httpx.Client | None = None) -> list[dict]:
    sent: list[dict] = []
    client, own = http or httpx.Client(timeout=TIMEOUT), http is None
    try:
        slack = config.secret_or_none("SLACK_SHIP_WEBHOOK_URL")
        if slack:
            r = client.post(slack, json={"text": text})
            r.raise_for_status()
            sent.append({"channel": "slack", "ok": True})
        discord = config.secret_or_none("DISCORD_ALERT_WEBHOOK_URL")
        if discord:
            r = client.post(discord, json={"content": text[:1950]})
            r.raise_for_status()
            sent.append({"channel": "discord", "ok": True})
        tg_tok, tg_chat = config.secret_or_none("TELEGRAM_BOT_TOKEN"), config.secret_or_none("TELEGRAM_CHAT_ID")
        if tg_tok and tg_chat:
            r = client.post(f"https://api.telegram.org/bot{tg_tok}/sendMessage",
                            json={"chat_id": tg_chat, "text": text})
            r.raise_for_status()
            sent.append({"channel": "telegram", "ok": True})
    except httpx.HTTPError as e:
        raise RuntimeError(config.redact(f"Webhook delivery failed: {type(e).__name__}: {e}")) from None
    finally:
        if own:
            client.close()
    return sent



def tick_alerts(conn, app: str, *, dry_run: bool = False, http: httpx.Client | None = None) -> dict:
    """Send deduplicated urgent alerts during cc tick if any webhook channel is configured."""
    _tick_end_once(conn, http=http, dry_run=dry_run)
    alerts = pending_alerts(conn, app)
    if not alerts:
        return {"alerts": 0, "sent": []}
    ready = [c for c in channels_status() if c["ready"]]
    if dry_run or not ready:
        return {"alerts": len(alerts), "sent": [], "dry_run": dry_run}
    text = "*Command Center Alert*\n" + "\n".join(f"• {a['text']}" for a in alerts)
    sent = _post_webhooks(text, http=http)
    for a in alerts:
        db.set_setting(conn, f"alert.sent.{a['key']}", "1")
    return {"alerts": len(alerts), "sent": sent}


# ---- the daily phone digest (R61): one message a day over the webhooks already set -------------------------------------------------------
DIGEST_HOUR = 8  # local hour (Settings timezone) from which the day's digest may go


def phone_digest(conn, now: datetime | None = None) -> dict:
    """What he needs on the phone, in a few lines: cards waiting on him over 24 h, steps that stalled, verdicts since yesterday, spend.
    It carries no link: nothing here lets a phone approve or raise spend."""
    from cc import inbox, phase
    now = now or db.utcnow()
    turn = inbox.your_turn(conn, None, now)
    old = [i for i in turn if i["days_waiting"] >= 1]
    w = phase.worker_state(conn, now)
    stalls = [m for m in conn.execute("SELECT * FROM mission WHERE status IN ('approved','running')").fetchall() if phase.of(conn, m, w, now)["phase"] == "stalled"]
    since = db.iso(now - timedelta(hours=24))
    verdicts = conn.execute("SELECT title, verdict FROM mission WHERE verdict IS NOT NULL AND updated_at>=? ORDER BY updated_at DESC LIMIT 5", (since,)).fetchall()
    total, _ = pricing.monthly(conn)
    lines = ["*Command Center · today*", f"• Your turn: {len(turn)} card(s)" + (f", {len(old)} waiting over a day" if old else "")]
    lines += [f"   - {i['verb']}: {i['title'][:70]} ({i['days_waiting']} d)" for i in sorted(old, key=lambda i: -i["days_waiting"])[:5]]
    if stalls:
        lines.append(f"• Stalled: {len(stalls)} card(s): " + "; ".join(s["title"][:50] for s in stalls[:3]))
    if verdicts:
        lines.append("• Verdicts since yesterday: " + "; ".join(f"{v['title'][:40]} ({v['verdict']})" for v in verdicts))
    lines.append(f"• AI spend this month: ${total['spent_usd']:.2f} of ${total['cap_usd']:.2f}")
    lines.append("• Open the Command Center on the Mac to answer. Nothing can be approved from this message.")
    return {"text": "\n".join(lines), "your_turn": len(turn), "waiting_over_24h": len(old), "stalled": len(stalls), "verdicts": len(verdicts)}


def daily_digest(conn, *, now: datetime | None = None, http: httpx.Client | None = None, dry_run: bool = False) -> dict:
    """Send the phone digest once a day, after DIGEST_HOUR in the Settings timezone. Safe to call every tick: it records the day it went."""
    from cc import inbox
    now = now or db.utcnow()
    local = now.astimezone(inbox.zone())
    day = local.date().isoformat()
    if local.hour < DIGEST_HOUR or db.get_setting(conn, "alerts.daily_digest.day") == day:
        return {"sent": [], "due": False}
    ready = [c for c in channels_status() if c["ready"]]
    if dry_run or not ready:
        return {"sent": [], "due": True, "dry_run": dry_run, "ready": bool(ready)}
    digest = phone_digest(conn, now)
    sent = _post_webhooks(digest["text"], http=http)
    db.set_setting(conn, "alerts.daily_digest.day", day)  # after the send: a failed post tries again on the next tick
    return {"sent": sent, "due": True, **digest}


# ---- the system's own alarms: silence, stuck steps, disk, backups, growth ------------------------------------------------------------------
# Each alarm has a stable key and goes out at most once in 24 hours. They ring the phone through the same Slack / Discord / Telegram webhooks.

WORKER_SILENT_S = 5 * 60       # the tick raises this
TICK_SILENT_S = 40 * 60        # the worker raises this
PING_EVERY_S = 5 * 60          # the worker's own dead-man ping
DISK_MIN_GB = 10
BACKUP_MAX_H = 36
REPEAT_H = 24
UNSETTLED_H = 2                # a provisional spend row still open after this long


def _since(conn, key: str, now: datetime) -> float | None:
    """Seconds since a timestamp setting, or None when it was never set."""
    at = db.get_setting(conn, key)
    if not at:
        return None
    return db.age_s(at, now)


def ping(conn, kind: str, *, ok: bool = True, http: httpx.Client | None = None, now: datetime | None = None) -> bool:
    """The dead-man ping. It always lands in settings (`heartbeat.<kind>.at`); when `heartbeat_url` is set it also calls that address
    (`/fail` appended when ok is False). Only the error's type is logged, because the URL carries a token. Returns whether the URL answered."""
    now = now or db.utcnow()
    db.set_setting(conn, f"heartbeat.{kind}.at", db.iso(now))
    url = config.cfg().get("heartbeat_url")
    if not url:
        return False
    target = url.rstrip("/") + ("" if ok else "/fail")
    try:
        (http.get(target) if http is not None else httpx.get(target, timeout=10)).raise_for_status()
        db.set_setting(conn, "heartbeat.error", "")
        return True
    except httpx.HTTPError as e:
        db.set_setting(conn, "heartbeat.error", f"{type(e).__name__} at {db.iso(now)}")
        return False


def _alarm(key: str, text: str, level: str = "warn") -> dict:
    return {"key": key, "text": text, "level": level}


def silence_alarms(conn, who: str, now: datetime | None = None) -> list[dict]:
    """`who` is "worker" (looks at the tick: silent for 40 minutes) or "tick" (looks at the worker: silent for 5)."""
    now = now or db.utcnow()
    if db.get_setting(conn, "stop") == "1":
        return []  # the owner stopped everything on purpose
    if who == "worker":
        age = _since(conn, "tick.last_at", now)
        if age is None:
            since = db.get_setting(conn, "tick.watch_since")
            if not since:
                db.set_setting(conn, "tick.watch_since", db.iso(now))  # the clock starts when the worker first looks
                return []
            age = _since(conn, "tick.watch_since", now)
        if age is not None and age > TICK_SILENT_S:
            return [_alarm("tick_silent", f"The 15-minute tick has been silent for {int(age // 60)} minutes. The timer or the web service may be down.", "critical")]
    else:
        age = _since(conn, "worker.last_beat", now)
        if age is not None and age > WORKER_SILENT_S:
            return [_alarm("worker_silent", f"The worker has been silent for {int(age // 60)} minutes. Jobs are only running on the 15-minute tick.", "critical")]
    return []


def step_alarms(conn, now: datetime | None = None) -> list[dict]:
    """Steps that failed in the last 24 hours, and running steps that stopped beating."""
    from cc import jobs
    now = now or db.utcnow()
    out = []
    day_ago = db.iso(now - timedelta(hours=24))
    for j in conn.execute("SELECT id, type, error FROM job WHERE status='failed' AND updated_at>=? ORDER BY updated_at DESC LIMIT 5", (day_ago,)):
        out.append(_alarm(f"step_failed:{j['id']}", f"A step failed: {j['type']} ({config.redact(j['error'] or '')[:160]})", "critical"))
    stall = db.iso(now - timedelta(seconds=jobs.STALL_AFTER * 2))
    for j in conn.execute("SELECT id, type FROM job WHERE status='running' AND COALESCE(heartbeat_at, locked_at)<? LIMIT 5", (stall,)):
        out.append(_alarm(f"step_stalled:{j['id']}", f"A step has stopped answering: {j['type']}", "critical"))
    for j in conn.execute("SELECT id, type FROM job WHERE status='paused' AND error LIKE ? AND updated_at>=? LIMIT 5", (states.LOOK_STOPPED + "%", day_ago)):
        out.append(_alarm(f"step_look:{j['id']}", f"A step was stopped mid-way and needs your look before it runs again: {j['type']}"))
    return out


def disk_alarm(*, path=None, free_gb: float | None = None) -> list[dict]:
    if free_gb is None:
        free_gb = shutil.disk_usage(path or config.db_path().parent).free / 1e9
    return [_alarm("disk_low", f"Only {free_gb:.1f} GB of disk is free (the alarm is under {DISK_MIN_GB} GB).", "critical")] if free_gb < DISK_MIN_GB else []


def backup_alarm(conn, now: datetime | None = None) -> list[dict]:
    now = now or db.utcnow()
    age = _since(conn, "backup.last_at", now)
    err = db.get_setting(conn, "backup.last_error")
    if age is None:
        return [_alarm("backup_old", "No backup of the database has ever been recorded." + (f" Last error: {err[:160]}" if err else ""), "critical")]
    if age > BACKUP_MAX_H * 3600:
        return [_alarm("backup_old", f"The last backup is {int(age // 3600)} hours old (the alarm is over {BACKUP_MAX_H})." + (f" Last error: {err[:160]}" if err else ""), "critical")]
    return []


def spend_alarm(conn, now: datetime | None = None) -> list[dict]:
    """Provisional spend rows (a paid call's worst case, kept until the real cost is known) that nobody settled."""
    now = now or db.utcnow()
    rows = conn.execute("SELECT COUNT(*) n FROM spend WHERE detail LIKE '%\"provisional\"%' AND at<?", (db.iso(now - timedelta(hours=UNSETTLED_H)),)).fetchone()
    return [_alarm("spend_unsettled", f"{rows['n']} paid call(s) are still held at their worst-case price after {UNSETTLED_H} hours. A call may have died; check the spend ledger.")] if rows["n"] else []


def _action(a) -> str:
    return str(a.get("label") or a.get("op") or "") if isinstance(a, dict) else str(a)


def growth_alarms(conn) -> list[dict]:
    """The growth alarms of cc/watch.py (stream P4). Until that module exists this returns nothing."""
    try:
        import importlib
        checks = importlib.import_module("cc.watch").checks(conn)
    except ImportError:
        return []
    except Exception:  # noqa: BLE001 - a broken check must not silence the others
        return []
    return [_alarm(f"watch:{c['key']}", f"{c.get('title') or c['key']}: {c.get('text') or ''}" + (f" Next: {_action(c['action'])}" if c.get("action") else ""),
                   "critical" if c.get("severity") in ("critical", "high", "red") else "warn") for c in checks or []]


def system_alarms(conn, who: str, now: datetime | None = None) -> list[dict]:
    return [*silence_alarms(conn, who, now), *step_alarms(conn, now), *disk_alarm(), *backup_alarm(conn, now), *spend_alarm(conn, now), *growth_alarms(conn)]


def send_alarms(conn, alarms: list[dict], *, http: httpx.Client | None = None, now: datetime | None = None, dry_run: bool = False) -> dict:
    """One message for the alarms not sent in the last 24 hours (one per key). The time is recorded only when a webhook took the message."""
    now = now or db.utcnow()
    fresh = [a for a in alarms if (_since(conn, f"alarm.sent.{a['key']}", now) or 1e12) >= REPEAT_H * 3600]
    if not fresh:
        return {"alarms": len(alarms), "sent": []}
    if dry_run or not [c for c in channels_status() if c["ready"]]:
        return {"alarms": len(alarms), "fresh": [a["key"] for a in fresh], "sent": []}
    text = "*Command Center ALARM*\n" + "\n".join(f"• {a['text']}" for a in fresh)
    sent = _post_webhooks(text, http=http)
    for a in fresh:
        db.set_setting(conn, f"alarm.sent.{a['key']}", db.iso(now))
    return {"alarms": len(alarms), "fresh": [a["key"] for a in fresh], "sent": sent}


def tick_end(conn, *, http: httpx.Client | None = None, now: datetime | None = None, dry_run: bool = False) -> dict:
    """The end of a tick: record it, run the alarms (including the worker's silence), send them, then ping the dead-man check.
    The ping comes last, so a tick that died on the way does not look alive; it goes to `/fail` while a critical alarm stands."""
    now = now or db.utcnow()
    db.set_setting(conn, "tick.last_at", db.iso(now))
    alarms = system_alarms(conn, "tick", now)
    try:
        res = send_alarms(conn, alarms, http=http, now=now, dry_run=dry_run)
    except RuntimeError as e:  # the webhook is down: the ping still goes, with the failure
        res = {"alarms": len(alarms), "sent": [], "error": str(e)}
    ping(conn, "tick", ok=not [a for a in alarms if a["level"] == "critical"], http=http, now=now)
    return res


def worker_beat(conn, *, http: httpx.Client | None = None, now: datetime | None = None) -> dict | None:
    """Called every worker pass; acts every 5 minutes: ping the dead-man check and look at the tick."""
    now = now or db.utcnow()
    last = _since(conn, "heartbeat.worker.at", now)
    if last is not None and last < PING_EVERY_S:
        return None
    ping(conn, "worker", http=http, now=now)
    try:
        return send_alarms(conn, system_alarms(conn, "worker", now), http=http, now=now)
    except RuntimeError as e:
        return {"error": str(e)}


def _tick_end_once(conn, *, http=None, dry_run=False) -> None:
    """`tick_alerts` runs once per app at the end of a tick; the system alarms and the ping must go once per tick."""
    now = db.utcnow()
    last = _since(conn, "tick.last_at", now)
    if last is not None and last < 60:
        return
    tick_end(conn, http=http, now=now, dry_run=dry_run)
