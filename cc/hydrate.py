"""Re-runnable import of what already exists on the drive: briefs, posts, experiments, store pages.
Read-only on the drive; every write is skipped when the stored value already matches, so a second run adds nothing.
    python -m cc.hydrate --app demo [--only briefs|posts|experiments|pages]"""
import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import yaml

from cc import checks, config, db, missions

SOURCE = "history"
PART_NAMES = ("briefs", "posts", "experiments", "pages")
SOCIAL = ("tiktok", "youtube", "instagram", "facebook", "pinterest")
THEMES = {"HABITS": "habits", "MONEY": "money", "STOIC": "stoic", "MIND": "mind", "VISUAL": "visual"}
NUM = r"(\d[\d,]*(?:\.\d+)?)"


def _json(path: Path):
    return json.loads(path.read_text()) if path.is_file() else {}


def _first(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text)
    return float(m.group(1).replace(",", "")) if m else None


def _newest(folder: Path, pattern: str) -> dict:
    files = sorted(folder.glob(pattern))
    return json.loads(files[-1].read_text()) if files else {}


def _zulu(text: str) -> str:
    """'2026-11-22 21:49' or '2026-11-21T06:42:42+00:00' or '20261123T043434Z' as ISO UTC (naive times read as UTC)."""
    if re.fullmatch(r"\d{8}T\d{6}Z", text):
        return db.iso(datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc))
    dt = datetime.fromisoformat(text.replace(" ", "T"))
    return db.iso(dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))


def _put(conn, table: str, row: dict, c: Counter) -> None:
    old = conn.execute(f"SELECT * FROM {table} WHERE id=?", (row["id"],)).fetchone()
    if old is not None and all(old[k] == v for k, v in row.items()):
        c["unchanged"] += 1
        return
    conn.execute(f"INSERT OR REPLACE INTO {table}({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
    c["imported"] += 1


def _metric(conn, app, day, metric, value, c: Counter, dim="") -> None:
    old = conn.execute("SELECT value FROM metric_daily WHERE app=? AND day=? AND source=? AND metric=? AND dim=?",
                       (app, day, SOURCE, metric, dim)).fetchone()
    if old is not None and old["value"] == value:
        c["unchanged"] += 1
        return
    db.upsert_metric(conn, app, day, SOURCE, metric, value, dim)
    c["imported"] += 1


def _fact(conn, app, subject, predicate, value, valid_from, source, c: Counter) -> None:
    if db.fact_at(conn, app, subject, predicate) == value:
        c["unchanged"] += 1
        return
    db.set_fact(conn, app, subject, predicate, value, valid_from, source)
    c["imported"] += 1


# ---- briefs ---------------------------------------------------------------------------------------------------

def _brief_numbers(text: str) -> dict[str, float]:
    base: dict[str, float] = {}
    m = re.search(r"\*\*Baseline:\*\*\s*MRR \$" + NUM + r",\s*" + NUM + r" active subs,\s*" + NUM + r" active trials", text)
    if m:
        base = {k: float(v.replace(",", "")) for k, v in zip(("mrr", "payers", "trials"), m.groups())}
    table: dict[str, float] = {}
    for line in text.splitlines():
        cells = [x.strip().replace("*", "") for x in line.strip().strip("|").split("|")] if line.startswith("|") else []
        if len(cells) < 2:
            continue
        name, value = cells[0].lower(), cells[1]
        found: dict[str, float | None] = {}
        if name.startswith("mrr"):
            found["mrr"] = _first(r"\$\s*" + NUM, value)
            if "payers" in name:
                found["payers"] = _first(r"·\s*" + NUM, value)
            found["trials"] = _first(NUM + r"\s*trials?", value)
        elif name.startswith(("payers", "paying subscribers", "active paid")):
            found["payers"] = _first(NUM, value)
        elif name.startswith("active trials"):
            found["trials"] = _first(NUM, value)
        elif name.startswith("installs a day"):
            found["installs_24h"] = _first(NUM, value)
        for k, v in found.items():
            if v is not None:
                table.setdefault(k, v)
    return {**base, **table}


def _pulse_numbers(text: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for line in text.splitlines():
        if line.startswith("**Money"):
            found = {"mrr": _first(r"MRR \**\$" + NUM, line),
                     "payers": _first(NUM + r"\s*\**\s*(?:active |paying )?subs?\b", line),
                     "trials": _first(NUM + r"\s*\**\s*(?:active )?trials?\b", line)}
        elif line.startswith("**Funnel") and not re.search(r"\b7[ -]?d", line.split(":**")[0]):
            body = line.split("Biggest gap")[0]
            found = {"installs_24h": _first(NUM + r"\s+(?:people\s+)?install", body),
                     "opens_24h": _first(NUM + r"\s+(?:people\s+)?opened(?!\s+the\s+paywall)", body),
                     "paywall_24h": _first(NUM + r"\s+(?:paywall|(?:people\s+)?(?:saw|viewed|opened) the (?:onboarding )?paywall)", body),
                     "trial_starts_24h": _first(NUM + r"\s+(?:trial starts?|trials)", body)}
        else:
            continue
        out.update({k: v for k, v in found.items() if v is not None})
    return out


def import_briefs(conn, app: str, growth: Path, c: Counter) -> None:
    runs = growth / "runs"
    notes = [(d.name, 0, d / "README.md", _brief_numbers) for d in runs.glob("*-growth-daily-brief*")]
    notes += [(f.parent.name, 1, f, _pulse_numbers) for f in runs.glob("*-ceo-heartbeat/*.md")]
    days: dict[str, dict[str, float]] = {}
    for name, _, path, parse in sorted(notes, key=lambda n: (n[0][:10], n[1], n[0], n[2].name)):
        if not re.match(r"\d{4}-\d{2}-\d{2}", name) or not path.is_file():
            c["skipped"] += 1
            continue
        numbers = parse(path.read_text())
        if not numbers:
            c["skipped"] += 1
        days.setdefault(name[:10], {}).update(numbers)  # a later note in the same day wins
    for day, numbers in days.items():
        for metric, value in numbers.items():
            _metric(conn, app, day, metric, value, c)


# ---- posts ----------------------------------------------------------------------------------------------------

FORMATS = ("pin", "carousel", "longform", "trailer", "short", "reel", "chapter")  # the one list of imported formats, first match wins
_FORMAT_ALIASES = {"s1r": "short", "film": "chapter"}  # a word in a post id or folder name that stands for a format
_BOOK_PATTERNS = (r"stories/(\d{3})-", r"^w\d+-[a-z]{3}-(?:\d{4}|longform)-(\d{3})-")  # slate source path, then the post id; 000 is Demo itself


def _book(slate: dict, pid: str) -> str | None:
    """The book's number: the slate's own label, then the story folder its source names, then the number inside a weekly post id."""
    labels = slate.get("labels", {})
    for text, pattern in ((str(labels.get("book") or ""), r"^(\d{3})"), (str(labels.get("source") or ""), _BOOK_PATTERNS[0]), (pid, _BOOK_PATTERNS[1])):
        if (m := re.search(pattern, text)) and m.group(1) != "000":
            return m.group(1)
    return None


def _format(pid: str, media: str | None) -> str | None:
    """One of FORMATS from the words in the post id and the media folder's name; blank when neither says."""
    words = {_FORMAT_ALIASES.get(w, w) for w in re.split(r"[-/]", pid + "-" + str(Path(media or "").parent.name))} | ({"chapter"} if re.search(r"-ch\d+(-|$)", pid) else set())
    return next((f for f in FORMATS if f in words), None)


def _length_s(slate: dict, store: Path, old: float | None) -> float | None:
    """Seconds: a single value in the slate's length label ("30s"), else what is already stored, else ffprobe of a video that still exists."""
    if m := re.fullmatch(r"(\d+)s", str(slate.get("labels", {}).get("length") or "")):
        return float(m.group(1))
    media = (slate.get("media") or [None])[0]
    if old is not None or not media or not media.lower().endswith((".mp4", ".mov")) or not (store / media).is_file():
        return old
    try:
        return round(checks.probe(store / media)["duration"], 1)
    except ValueError:
        return None


def _asset_row(app: str, pid: str, slate: dict, week: str, store: Path, old: dict) -> dict:
    """`old` is the tags already stored: they stay, new values win, and a changed hook drops its `hook_type`."""
    channels = {k: v for k, v in slate.get("channels", {}).items() if isinstance(v, dict)}
    caption = next((v["caption"] for v in channels.values() if v.get("caption")), "")
    labels, media = slate.get("labels", {}), (slate.get("media") or [None])[0]
    hook = re.split(r"(?<=[.!?])\s", caption, maxsplit=1)[0][:140] if caption else None
    tags = {**labels, "week": week, "book": _book(slate, pid), "format": _format(pid, media), "length_s": _length_s(slate, store, old.get("length_s")),
            "hook": hook, "series": labels.get("series"),
            "control": bool(re.search(r"\bcontrol\b", " ".join(str(labels.get(k, "")) for k in ("cell", "variant", "pattern")), re.I) or re.search(r"-c(-|$)", pid))}
    if hook != old.get("hook"):
        old = {k: v for k, v in old.items() if k != "hook_type"}
    return {"id": f"a_{pid}", "app": app, "kind": "reel", "theme": None, "mission_id": None,
            "title": next((v["title"] for v in channels.values() if v.get("title")), pid),
            "path": media, "tags": json.dumps({**old, **tags}, sort_keys=True),
            "status": "live", "created_at": db.iso(datetime.fromisoformat(slate["when"])) if slate.get("when") else None}


def _asset_id(conn, pid: str) -> str:
    """A slate post the app booked itself already has an asset named by its id (the mission id prefix); everything else gets `a_<id>`."""
    return pid if conn.execute("SELECT 1 FROM asset WHERE id=?", (pid,)).fetchone() else f"a_{pid}"


def import_posts(conn, app: str, growth: Path, c: Counter) -> None:
    by_integration = {v["id"]: ch for ch, v in _json(growth / "social/postiz-channels.json").items() if v}
    now = db.iso()
    slates: dict[str, tuple[dict, str]] = {}
    entries: dict[tuple[str, str], dict] = {}
    paused: dict[str, tuple[dict, str]] = {}
    for week in sorted(growth.glob("social/posts/*/*-W*")):
        try:
            for p in _json(week / "posts.json").get("posts", []):
                slates[p["id"]] = (p, week.name)
            paused.update({pid: ({**p, "id": pid}, week.name) for pid, p in _json(week / "posts.paused.json").get("posts", {}).items()})
            for rf in [week / "receipt.json", *sorted(week.glob("*.receipt.json"))]:
                for pid, r in _json(rf).get("posts", {}).items():
                    if r.get("deleted"):
                        continue
                    when = db.iso(datetime.fromisoformat(r["when"]))
                    for n, x in enumerate(r.get("response", [])):
                        names = r.get("channels") or []
                        ch = by_integration.get(x.get("integration")) or (names[n] if n < len(names) else None)
                        if ch:
                            entries[(pid, ch)] = {"platform_post_id": x["postId"], "url": None, "scheduled_at": when,
                                                  "posted_at": when if when <= now else None}
            for rf in ("meta-receipt.json", "local-receipt.json"):  # written by meta_post.py and by cc.reels for channels routed local
                for key, v in _json(week / rf).items():
                    pid, _, ch = key.partition(":")
                    mid = v.get("media_id") or v.get("video_id") if isinstance(v, dict) else None
                    if mid and ch in ("instagram", "facebook", "youtube"):
                        when = db.iso(datetime.fromisoformat(v["when"] if v.get("when") else slates[pid][0]["when"])) if v.get("when") or pid in slates else None
                        posted = db.iso(datetime.fromisoformat(v["at"])) if v.get("at") else when if when and when <= now else None
                        entries[(pid, ch)] = {"platform_post_id": str(mid), "url": v.get("permalink"), "scheduled_at": when, "posted_at": posted}
        except (OSError, ValueError, KeyError, AttributeError):
            c["errors"] += 1
    for pid in {p for p, _ in entries}:  # a post the owner paused and re-slotted is no longer in posts.json: its paused slate still knows it
        if pid in paused:
            slates.setdefault(pid, paused[pid])
    log = list(csv.DictReader((growth / "log.csv").open())) if (growth / "log.csv").is_file() else []
    for r in log:  # the log knows the public URL of posts the receipts do not carry
        if r["type"] in ("post", "publish") and r["url"] and r["channel"] in SOCIAL:
            e = entries.setdefault((r["id"], r["channel"]), {"platform_post_id": None, "scheduled_at": None, "posted_at": r["date"] + "T00:00:00Z"})
            e["url"] = e.get("url") or r["url"]
    for pid in {p for p, _ in entries} | set(slates):
        slate, week = slates.get(pid, ({}, ""))
        if _asset_id(conn, pid) == f"a_{pid}":
            old = conn.execute("SELECT tags FROM asset WHERE id=?", (f"a_{pid}",)).fetchone()
            _put(conn, "asset", _asset_row(app, pid, slate, week, growth.parent, json.loads(old["tags"] or "{}") if old else {}), c)
    for (pid, ch), e in sorted(entries.items()):
        _put(conn, "post", {"id": f"{pid}:{ch}", "app": app, "asset_id": _asset_id(conn, pid), "channel": ch,
                            "platform_post_id": e["platform_post_id"], "url": e["url"], "scheduled_at": e["scheduled_at"],
                            "posted_at": e["posted_at"], "status": "posted" if e["posted_at"] else "scheduled"}, c)
    known = {p for p, _ in entries} | set(slates)
    for r in log:
        for col, metric in (("views", "views"), ("clicks", "clicks"), ("installs", "installs")):
            if r["id"] in known and r["channel"] in SOCIAL and r[col]:
                _metric(conn, app, r["date"], metric, float(r[col]), c, dim=f"post:{r['id']}:{r['channel']}")


# ---- experiments ----------------------------------------------------------------------------------------------

OUTCOMES = {  # a known result the source file does not hold yet (REVIEW R93): (result, verdict, lesson)
    "EXP-13": ("Expected search impressions up from about 223 a day. Measured about 73 a day on Dec 1-5, so it did not hold.", "kill",
               "Keyword set A did not lift impressions; the fall came with it. Read impressions against the 28 days before any next keyword change."),
}


def import_experiments(conn, app: str, root: Path, c: Counter) -> None:
    """Old experiments are history, flagged `imported`. One with a recorded result (or a known outcome) is `done`; one the source still calls
    planned, proposed, parked or running is `parked`, never `done` without a verdict, and no screen shows it as running or waiting."""
    path = root / "store/brain/experiments.csv"
    for r in csv.DictReader(path.open()) if path.is_file() else []:
        card = {"result": r["what"], "steps": [], "imported": True, "imported_from": r["id"], "decide_on": r["decide_on"],
                "imported_status": r["status"]}
        old = conn.execute("SELECT created_at FROM mission WHERE id=?", (f"m_exp_{r['id']}",)).fetchone()
        when = db.iso(datetime.fromisoformat(r["start"]).replace(tzinfo=timezone.utc)) if r["start"] else old["created_at"] if old else db.iso()
        known = OUTCOMES.get(r["id"])
        result = r["result"] or (known[0] if known else None)
        _put(conn, "mission", {"id": f"m_exp_{r['id']}", "app": app, "lane": r["channel"], "theme": None, "title": r["what"], "status": "done" if result else "parked",
                               "card": missions.canonical(card), "card_sig": missions.card_sig(card), "verdict": known[1] if known and not r["result"] else None,
                               "lesson": r["result"] or (known[2] if known else None), "result": result, "created_at": when, "updated_at": when}, c)


# ---- store pages ----------------------------------------------------------------------------------------------

def _key(name: str) -> str:
    return name.removeprefix("CPP-")


def _snapshot(growth: Path) -> tuple[list[dict], str | None]:
    """Apple's own list of the custom pages: the newest `cpps-<stamp>.json` (GET-only dump, `read_cpps.py`) of any run."""
    files = sorted(growth.glob("runs/*/asc/cpps-*.json"), key=lambda f: f.stem.rsplit("-", 1)[1])
    return (json.loads(files[-1].read_text()), _zulu(files[-1].stem.rsplit("-", 1)[1])) if files else ([], None)


def _page_records(growth: Path) -> tuple[list[dict], str | None]:
    """One record per page. The manager file knows keys, deep links and screenshots but only holds the pages it was built with
    (the V08 pages were submitted outside it); Apple's list is complete and newer, so it decides which pages exist and their state.
    Also returns the list's timestamp (None when no list is on disk)."""
    mgr = _json(growth / "aso/custom-pages/manager.json")
    built = _zulu(mgr["built"]) if mgr else None
    by_id = {p["url"].partition("ppid=")[2]: {"key": p["short"], "label": p["label"], "name": p["name"], "url": p["url"], "state": p["state"],
                                              "version": p["version"], "deep_link": p["deep_link"], "locales": p["locales"], "promo": p["promo"],
                                              "slots": len(p["slots"]), "full_key": p["key"], "at": built} for p in mgr.get("pages", [])}
    listed, stamp = _snapshot(growth)
    if not listed:
        return list(by_id.values()), None
    out = []
    for page in listed:
        v = max(page["versions"], key=lambda v: int(v["version"]))
        en = next((loc for loc in v["locs"] if loc["locale"] == "en-US"), {})
        full = page["name"].split(" · ")[0]
        out.append({"key": _key(full), "label": None, "deep_link": None, "slots": None, "full_key": full, **by_id.get(page["id"], {}),
                    "name": page["name"], "url": page["url"], "state": v["state"], "version": v["version"],
                    "locales": [loc["locale"] for loc in v["locs"]], "promo": en.get("promo"), "at": stamp})
    return out, stamp


def import_pages(conn, app: str, root: Path, c: Counter) -> None:
    growth = root / "store/growth"
    src = "aso/custom-pages/manager.json + asc cpps list"
    records, stamp = _page_records(growth)
    for rec in records:
        key, subject = rec["key"], f"cpp:{rec['key']}"
        old = conn.execute("SELECT created_at FROM asset WHERE id=?", (f"cpp_{key}",)).fetchone()
        _put(conn, "asset", {"id": f"cpp_{key}", "app": app, "kind": "cpp", "theme": THEMES.get(key.removeprefix("V08-")), "mission_id": None,
                             "title": rec["name"], "path": rec["url"], "status": rec["state"].lower(), "created_at": old["created_at"] if old else rec["at"],
                             "tags": json.dumps({"key": rec["full_key"], "locales": rec["locales"], "promo": rec["promo"], "label": rec["label"]}, sort_keys=True)}, c)
        for pred in ("name", "state", "version", "deep_link", "slots"):
            if rec[pred] is not None:
                _fact(conn, app, subject, "slot_count" if pred == "slots" else pred, rec[pred], rec["at"], src, c)
    if stamp:  # a page Apple no longer lists must not keep its last state
        listed = {f"cpp_{rec['key']}" for rec in records}
        for (aid,) in conn.execute("SELECT id FROM asset WHERE app=? AND kind='cpp'", (app,)).fetchall():
            if aid not in listed:
                conn.execute("UPDATE asset SET status='not_listed' WHERE id=?", (aid,))
                _fact(conn, app, f"cpp:{aid.removeprefix('cpp_')}", "state", "NOT_LISTED", stamp, src, c)
    asc = growth / "runs/2026-11-20-aso-cpp-test/asc"
    readback, links = _newest(asc, "readback-keywords-*.json"), _newest(asc, "cpp-keyword-links-log-*.json")
    rb_stamp = _zulu(sorted(asc.glob("readback-keywords-*.json"))[-1].stem.rsplit("-", 1)[1]) if readback else built
    live: dict[str, tuple[int, dict]] = {}  # newest version of each page in the readback
    for name, v in readback.items():
        page, _, ver = name.rpartition(" v")
        if int(ver) > live.get(_key(page), (0, {}))[0]:
            live[_key(page)] = (int(ver), v["locs"])
    for key, (_, locs) in live.items():
        for loc, d in locs.items():
            if d["kw"]:
                _fact(conn, app, f"cpp:{key}", f"keywords:{loc}", d["kw"], rb_stamp, "readback-keywords", c)
    for loc, pages in links.get("map", {}).items():  # intended links the readback does not show
        for page, words in pages.items():
            seen = set(live.get(_key(page), (0, {}))[1].get(loc, {}).get("kw", [])) | set(links.get("readback", {}).get(f"{page} {loc}", []))
            if not set(words) <= seen:
                _fact(conn, app, f"cpp:{_key(page)}", f"keywords_unverified:{loc}", words, _zulu(links["stamp"]), "cpp-keyword-links-log", c)
    ads = yaml.safe_load((config.ROOT / "apps" / f"{app}.pages.yaml").read_text())
    groups: dict[str, list[dict]] = {}
    for g in ads["ad_groups"]:
        groups.setdefault(_key(g["page"]).upper(), []).append(
            {"campaign": g["campaign"], "ad_group_id": g["ad_group_id"], "ad_group": g["ad_group"], "ad": g["ad"]})
    for key, value in groups.items():
        _fact(conn, app, f"cpp:{key}", "ad_groups", value, _zulu(str(ads["as_of"])), "apps/pages.yaml", c)
    latest: dict[str, dict] = {}
    play = growth / "runs/2026-11-20-aso-play/receipts/custom-listings-console.jsonl"
    for line in play.read_text().splitlines() if play.is_file() else []:
        row = json.loads(line)
        if not row.get("page"):
            c["skipped"] += 1
            continue
        old = latest.get(row["page"], {})  # a later row may carry only what changed
        latest[row["page"]] = {**old, **row, "state": row.get("state") or row.get("action") or old.get("state")}
    for page, row in latest.items():
        for pred in ("state", "listing_id", "rollout"):
            if row.get(pred):
                _fact(conn, app, f"play_listing:{page}", pred, row[pred], _zulu(row["when_utc"]), "custom-listings-console", c)


PARTS = {"briefs": lambda conn, app, root, c: import_briefs(conn, app, root / "store/growth", c),
         "posts": lambda conn, app, root, c: import_posts(conn, app, root / "store/growth", c),
         "experiments": import_experiments, "pages": import_pages}


def run(conn, app: str, only: str | None = None) -> dict:
    """Counts per part: imported (new or changed), unchanged, skipped (did not parse), errors. {"error": ...} if the drive is away."""
    if not config.drive_available():
        return {"error": f"drive not available at {config.cfg()['drive_root']}"}
    root, out = Path(config.cfg()["drive_root"]), {}
    for name in ([only] if only else PART_NAMES):
        c: Counter = Counter()
        try:
            PARTS[name](conn, app, root, c)
        except (OSError, ValueError, KeyError, yaml.YAMLError) as e:
            c["errors"] += 1
            out[name + "_error"] = f"{type(e).__name__}: {config.redact(str(e))[:200]}"
        out[name] = {k: c[k] for k in ("imported", "unchanged", "skipped", "errors")}
    return out


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m cc.hydrate")
    ap.add_argument("--app", required=True)
    ap.add_argument("--only", choices=PART_NAMES)
    args = ap.parse_args()
    with db.connect() as conn:
        db.init_db(conn)
        result = run(conn, args.app, args.only)
    print(json.dumps(result, indent=1))
    return 1 if "error" in result else 0


if __name__ == "__main__":
    sys.exit(main())
