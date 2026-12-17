"""The watch: alarms for the two ways growth stops without a sound. Read only and cheap (a few small queries, and the App Store report files on the
drive, cached until they change). Nothing here writes, calls a model or reaches the network.

    checks(conn) -> [{"key", "severity", "title", "text", "action"}]

`severity` is "critical", "warn" or "info" (the words `cc.alerts` uses). `action` is {"label", "href"} (a screen to open) or {"label", "op"} (a button
the Today screen knows: "restart_posting"). The alarms are on the Today screen and the alert path sends them. One bad source never hides the others."""
import csv
import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from cc import brain, config, db

IMPRESSIONS_FLOOR = 0.60     # the last 7 days a day, under this share of the 28 days before, is a fall
RECENT_DAYS, BASE_DAYS = 7, 28
MIN_RECENT_DAYS, MIN_BASE_DAYS = 4, 14   # days of data a side needs before its average counts
SEARCH_ZERO_DAYS = 7
NO_POST_HOURS = 48
FRESH_DAYS = 6               # report files older than this say "no data", not "zero"
SEARCH_SOURCE, FIRST_TIME = "app store search", "first-time download"
PLANNER_JOBS = ("brain.morning",)   # the planner round: when it is off, nothing proposes new work
RESTART = {"label": "Restart posting: one reels card, 7 days, 4 platforms", "op": "restart_posting"}


def _apps(conn) -> list[str]:
    return config.store_apps()


def _day(s: str) -> date:
    return date.fromisoformat(s[:10])


def _avg(vals: list[float]) -> float | None:
    return sum(vals) / len(vals) if vals else None


# ---- App Store impressions ---------------------------------------------------------------------------------------------

def impressions_trend(conn, app: str) -> dict | None:
    """{"recent", "base", "ratio", "end", "recent_days", "base_days"} from the daily impressions of the default page, or None when there is too little."""
    rows = {r["day"]: r["value"] for r in conn.execute(
        "SELECT day, value FROM metric_daily WHERE app=? AND source='asc' AND metric='store_impressions' AND dim='' ORDER BY day", (app,))}
    if not rows:
        return None
    end = _day(max(rows))
    recent = [v for d, v in rows.items() if end - timedelta(days=RECENT_DAYS - 1) <= _day(d) <= end]
    base = [v for d, v in rows.items() if end - timedelta(days=RECENT_DAYS + BASE_DAYS - 1) <= _day(d) <= end - timedelta(days=RECENT_DAYS)]
    if len(recent) < MIN_RECENT_DAYS or len(base) < MIN_BASE_DAYS or not _avg(base):
        return None
    r, b = _avg(recent), _avg(base)
    return {"recent": r, "base": b, "ratio": r / b, "end": end.isoformat(), "recent_days": len(recent), "base_days": len(base)}


def _impressions(conn, app: str) -> list[dict]:
    t = impressions_trend(conn, app)
    if not t or t["ratio"] >= IMPRESSIONS_FLOOR:
        return []
    return [{"key": "impressions_down", "severity": "critical", "title": "App Store impressions have fallen",
             "text": f"Impressions a day: {t['recent']:.0f} over the 7 days to {t['end']}, against {t['base']:.0f} over the 28 days before ({(1 - t['ratio']) * 100:.0f}% down). "
                     "Search brings nearly every install we can name, so this is the number to fix first.",
             "action": {"label": "See the App Store suggestions", "href": "/search"}}]


# ---- App Store search downloads ----------------------------------------------------------------------------------------

_files: dict[str, tuple] = {}


def _roots(app: str) -> list[Path]:
    src = (config.apps().get(app) or {}).get("sources") or {}
    return [*map(Path, src.get("asc_archives") or []), config.db_path().parent / "asc"]


def search_downloads(roots: list[Path]) -> dict[str, float]:
    """First-time downloads from App Store search per day, from the standard downloads report (newest file wins for a day, as `collect.parse_asc`).
    A day with no row is absent: Apple hides small counts, so absent means "none that Apple will show". Cached until a file changes."""
    named: dict[str, Path] = {}
    for root in roots:
        try:
            for p in (root / "app-downloads-standard").glob("*.csv"):
                named[p.name] = p
        except OSError:
            continue
    files = [named[n] for n in sorted(named)]
    sig = tuple((str(p), p.stat().st_mtime_ns) for p in files)
    key = "|".join(map(str, roots))
    if _files.get(key, (None,))[0] == sig:
        return _files[key][1]
    by_date: dict[str, list[tuple[str, float]]] = {}
    for p in files:
        seen: dict[str, list[tuple[str, float]]] = defaultdict(list)
        try:
            for r in csv.DictReader(p.read_text().splitlines(), delimiter="\t"):
                hit = (r.get("Source Type") or "").lower() == SEARCH_SOURCE and (r.get("Download Type") or "").lower() == FIRST_TIME
                seen[r["Date"]].append((r["Date"], float(r.get("Counts") or 0) if hit else 0.0))
        except (OSError, KeyError, ValueError):
            continue
        by_date.update(seen)
    out = {d: sum(n for _, n in rs) for d, rs in by_date.items()}
    _files[key] = (sig, out)
    return out


def _search_zero(conn, app: str, roots: list[Path] | None = None) -> list[dict]:
    days = search_downloads(roots if roots is not None else _roots(app))
    if not days:
        return []
    end = _day(max(days))
    if (db.utcnow().date() - end).days > FRESH_DAYS:
        return []  # the files are old: that is a source problem (the health rows say so), not a zero
    window = [d for d in days if end - timedelta(days=SEARCH_ZERO_DAYS - 1) <= _day(d) <= end]
    if len(window) < SEARCH_ZERO_DAYS - 2 or sum(days[d] for d in window):
        return []
    before = sum(v for d, v in days.items() if end - timedelta(days=SEARCH_ZERO_DAYS + 27) <= _day(d) < end - timedelta(days=SEARCH_ZERO_DAYS - 1))
    return [{"key": "search_downloads_zero", "severity": "critical", "title": "No installs from App Store search for 7 days",
             "text": f"App Store search gave no first-time downloads in the 7 days to {end.isoformat()}. In the 28 days before it gave {before:.0f}. "
                     "It is the one channel that has delivered installs.",
             "action": {"label": "See the App Store suggestions", "href": "/search"}}]


# ---- posting -------------------------------------------------------------------------------------------------------------

def _channels(app: str) -> list[str]:
    try:
        from cc import reels
        return list(reels.rcfg(app)["channels"])
    except (OSError, KeyError, ValueError, FileNotFoundError):
        return []


def last_posts(conn, app: str, channels: list[str]) -> dict[str, str | None]:
    return {c: (conn.execute("SELECT MAX(posted_at) FROM post WHERE app=? AND channel=? AND status='posted'", (app, c)).fetchone()[0]) for c in channels}


def _ago(iso_: str | None, now: datetime) -> str:
    if not iso_:
        return "never"
    h = (now - datetime.fromisoformat(iso_.replace("Z", "+00:00"))).total_seconds() / 3600
    return f"{h / 24:.0f} days ago" if h >= 48 else f"{h:.0f} hours ago"


def _no_post(conn, app: str) -> list[dict]:
    channels = _channels(app)
    if not channels:
        return []
    now = db.utcnow()
    cut = db.iso(now - timedelta(hours=NO_POST_HOURS))
    last = last_posts(conn, app, channels)
    quiet = [c for c in channels if not last[c] or last[c] < cut]
    if not quiet:
        return []
    names = {c: "TikTok" if c == "tiktok" else "YouTube" if c == "youtube" else c.capitalize() for c in channels}
    if len(quiet) == len(channels):
        newest = max((v for v in last.values() if v), default=None)
        return [{"key": "no_post", "severity": "critical", "title": "Nothing has posted on any platform for 48 hours",
                 "text": f"The last post was {_ago(newest, now)}. " + ", ".join(f"{names[c]} {_ago(last[c], now)}" for c in channels) + ". "
                         "Accounts lose momentum each silent week, and nothing else raises this.",
                 "action": RESTART}]
    return [{"key": "no_post", "severity": "warn", "title": "No post on " + ", ".join(names[c] for c in quiet) + " for 48 hours",
             "text": "Last posts: " + ", ".join(f"{names[c]} {_ago(last[c], now)}" for c in quiet) + ". The other platforms have posted since.", "action": RESTART}]


# ---- the system idle ---------------------------------------------------------------------------------------------------

def planner_on(conn) -> bool:
    from cc import schedule
    try:
        return any(schedule.get(conn, j)["enabled"] for j in PLANNER_JOBS)
    except (KeyError, ValueError):
        return False


def _publishing(card: dict) -> bool:
    return bool(card.get("publishes")) or any(s.get("publishes") for s in card.get("steps") or [])


def could_post(conn, app: str) -> list[str]:
    """Why something could still post: cards waiting for a yes, approved or running that publish, and posts already booked ahead. Empty when nothing could."""
    why = []
    for r in conn.execute("SELECT status, card FROM mission WHERE app=? AND status IN ('waiting','approved','running')", (app,)):
        try:
            if _publishing(json.loads(r["card"])):
                why.append(f"a card that posts is {r['status']}")
        except ValueError:
            continue
    n = conn.execute("SELECT COUNT(*) FROM post WHERE app=? AND status='scheduled' AND scheduled_at>=?", (app, db.iso())).fetchone()[0]
    if n:
        why.append(f"{n} post{'s' if n != 1 else ''} booked ahead")
    return list(dict.fromkeys(why))


def posting(conn) -> dict:
    """{"can_post", "why"} for the status strip: false only when the planner rounds are off and nothing that posts is waiting, approved, running or booked."""
    apps = _apps(conn)
    reasons = [w for a in apps for w in could_post(conn, a)]
    on = planner_on(conn)
    if reasons or on:
        return {"can_post": True, "why": "; ".join(reasons) or "the planner round is on"}
    return {"can_post": False, "why": "The planner rounds are off and no card that posts is waiting, approved, running or booked."}


def _idle(conn, app: str) -> list[dict]:
    p = posting(conn)
    if p["can_post"]:
        return []
    return [{"key": "system_idle", "severity": "critical", "title": "Nothing can post",
             "text": "The planner rounds are off, and no card that posts is waiting, running or booked. The timer is on, but it has nothing to run, so this will stay quiet "
                     "until you restart posting or switch planning on.", "action": RESTART}]


# ---- cards the critic held ---------------------------------------------------------------------------------------------

def _held(conn, app: str) -> list[dict]:
    cards = brain.held(conn, app)
    if not cards:
        return []
    reasons: dict[str, int] = defaultdict(int)
    for c in cards:
        for r in c["reasons"][:1]:
            reasons[r] += 1
    top = max(reasons.items(), key=lambda kv: kv[1])[0] if reasons else None
    n = len(cards)
    return [{"key": "critic_held", "severity": "warn", "title": f"The critic held {n} card{'s' if n != 1 else ''} this week",
             "text": f"{n} card{'s' if n != 1 else ''} scored under {brain.MIN_SCORE:g} and never reached the Queue." + (f" The usual reason: {top}" if top else ""),
             "action": {"label": "Review the held cards", "href": "/today#held"}}]


# ---- all of it ---------------------------------------------------------------------------------------------------------

ORDER = {"critical": 0, "warn": 1, "info": 2}


def checks(conn) -> list[dict]:
    """Every alarm that is on now, worst first: [{"key", "severity", "title", "text", "action"}]. With more than one app, a key carries ":<app>" after the first."""
    out: list[dict] = []
    apps = _apps(conn)
    for i, app in enumerate(apps):
        for fn in (_impressions, _search_zero, _no_post, _held):
            try:
                found = fn(conn, app)
            except Exception:  # noqa: BLE001 - one source that cannot be read never hides the rest
                continue
            out += [{**a, "key": a["key"] if i == 0 else f"{a['key']}:{app}", "app": app} for a in found]
    try:
        if apps:
            out += [{**a, "app": apps[0]} for a in _idle(conn, apps[0])]
    except Exception:  # noqa: BLE001
        pass
    return sorted(out, key=lambda a: ORDER.get(a["severity"], 9))
