"""The Editing tab's engine side: our own reels on a map against the market, what is being made, the second check with measured values, the owner's
rulebook (a comment on a reel becomes one rule) and posting. `view` reads stored rows only (no write, no model call). `comment`, `set_rule` and
`gap_card` are the writes behind the three POST routes; only `comment` and `gap_card` call a model, through cc/llm.py and cc/brain.py."""
import json
import re
import statistics
import subprocess
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from cc import api, config, db, llm, market, mix, parts, reels
from cc.templates import Draft, build_card

PROMPT = "projects/demo/command-center/rule-from-comment.md"
COLS = ["clip", "promo", "text_hook", "glimpse", "list", "motion", "short", "other"]
MARKET_FORMATS = {"text on footage": ("text_hook", "glimpse"), "list": ("list",), "talking head": ("other",), "split screen": ("other",), "slideshow": ("promo",),
                  "screen recording": ("other",), "voice over stills": ("motion",), "other": ("other",)}
NOTE = ("Market formats are matched to ours like this: text on footage to text_hook and glimpse, list to list, slideshow to promo, voice over stills to motion, "
        "and talking head, split screen, screen recording and other to other.")
MIN_ACCOUNTS, MIN_POSTS = 3, 3   # a gap: the market side has this many accounts and ours fewer than this many posts; a median hold needs this many measured posts
ITEMS_CAP, INSPECTOR_N, TRACE_N, SLOTS_BOOKED, SLOTS_POSTED = 500, 12, 12, 20, 10
MAKING = ("written", "rendered", "checked", "held")
STEP_OF = {"written": "cut", "rendered": "check", "checked": "book", "held": "held"}
LOUD_OK = (-20.0, -9.0)   # LUFS range shown as fine; never a gate
JOB_WORDS = {"reels.write": "Wrote the reels", "reels.render": "Rendered the reels", "reels.check": "Checked the reels", "reels.book": "Booked the reels",
             "reels.measure": "Read the numbers", "reels.result": "Judged the result", "sources.fetch": "Fetched outside data", "reels.pull": "Pulled a post"}
CHECK_NAMES = (("length", "Length"), ("size is", "Size"), ("audio", "Audio"), ("music", "Music"), ("poster", "Poster"), ("owner rule", "Owner rule"), ("claim", "Claims"),
               ("spoken", "Claims"), ("caption", "Captions"), ("title", "Title"), ("link", "Links"), ("banned", "Wording"), ("same cut", "Repeat"), ("vision", "Pictures"),
               ("frame", "Pictures"), ("slot", "Posting limits"), ("posts on", "Posting limits"), ("within", "Posting limits"))
LLM_REASONS = {llm.CapExceeded: "The monthly model budget is used up, so no rule was made.", llm.Stopped: "The stop switch is on, so no rule was made.",
               llm.PromptUnavailable: "The prompt could not be loaded, so no rule was made."}


class RuleOut(BaseModel):
    text: str
    applies_to: Literal["reels", "pages"]
    check: Literal["words", "picture", "sound", "captions", "other"]


# ---- posters ----------------------------------------------------------------------------------------------------------

def _solid_png(w: int, h: int, rgb: tuple[int, int, int]) -> bytes:
    """A flat PNG, so a book with no 3:4 file still has a picture. No extra library."""
    import struct
    import zlib
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def poster_file(app: str, book: str) -> Path | None:
    """The book's 3:4 poster, or a plain stand-in when the book folder exists and the poster does not. Nothing outside the stories folder is invented for an unknown book."""
    found = poster_path(app, book)
    if found:
        return found
    if not re.fullmatch(r"\d{3}", book or ""):
        return None
    root = Path(reels.rcfg(app)["stories"])
    if not any(root.glob(f"{book}-*")):
        return None
    dest = config.db_path().parent / "posters" / f"{app}-{book}.png"
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(_solid_png(90, 120, (28, 36, 48)))
    return dest if dest.resolve().is_relative_to(config.db_path().parent.resolve()) else None


def local_reel(conn, asset_id: str) -> Path | None:
    """The reel's own file, and only that file. An id that is not a reel, or a path that is not a file, is nothing."""
    row = conn.execute("SELECT path FROM asset WHERE id=? AND kind='reel'", (asset_id,)).fetchone()
    if not row or not row["path"]:
        return None
    path = Path(row["path"])
    return path if path.is_file() else None


def shot_strip(src: Path, dest: Path, run=None) -> list[Path]:
    """Up to six frames from one of our reels. `run(src, dest)` stands in for ffmpeg in tests. Cached frames are reused."""
    dest.mkdir(parents=True, exist_ok=True)
    have = sorted(p for p in dest.glob("*.png") if p.is_file())
    if have:
        return have
    if run:
        return run(src, dest)
    try:
        subprocess.run(["ffmpeg", "-y", "-i", str(src), "-vf", "fps=1/3,scale=160:-1", "-frames:v", "6", str(dest / "s%d.png")],
                       check=False, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return sorted(p for p in dest.glob("*.png") if p.is_file())


def poster_path(app: str, book: str) -> Path | None:
    """The book's newest 3:4 poster under the stories folder, or None. `book` must be three digits; nothing outside the stories folder is ever returned."""
    if not re.fullmatch(r"\d{3}", book or ""):
        return None
    root = Path(reels.rcfg(app)["stories"])
    for folder in sorted(root.glob(f"{book}-*")):
        files = list((folder / "posters/3x4").glob("*.png"))
        if files:
            best = max(files, key=reels._version)
            return best if best.resolve().is_relative_to(root.resolve()) else None
    return None


# ---- the rulebook -----------------------------------------------------------------------------------------------------

def _rule(r) -> dict:
    return {"id": r["id"], "n": r["n"], "text": r["text"], "applies_to": r["applies_to"], "check": r["check_kind"], "active": bool(r["active"]),
            "created_at": r["created_at"], "source": json.loads(r["source"] or "{}")}


def rules(conn, app: str) -> list[dict]:
    return [_rule(r) for r in conn.execute("SELECT * FROM rule WHERE app=? AND applies_to!='planner' ORDER BY n DESC", (app,))]


def _trouble(e: Exception) -> str:
    if type(e) in LLM_REASONS:
        return LLM_REASONS[type(e)]
    return "The model could not make a rule from that comment: " + config.redact(str(e))[:200]


def comment(conn, app: str, *, asset_id: str | None = None, post_id: str | None = None, at_s: float, text: str, client=None) -> dict:
    """One owner comment on one reel (at second `at_s`) becomes one active rule, through one small model call. Answers {"ok": True, "rule", "usd"}
    or {"ok": False, "reason"} in plain words, and stores nothing when the model could not make a rule."""
    text = " ".join((text or "").split())
    if not text:
        return {"ok": False, "reason": "Write the comment first."}
    if len(text) > 1000:
        return {"ok": False, "reason": "That comment is too long: keep it under 1,000 characters."}
    if not (asset_id or post_id):
        return {"ok": False, "reason": "Say which reel the comment is about."}
    if post_id:
        row = conn.execute("SELECT asset_id FROM post WHERE id=? AND app=?", (post_id, app)).fetchone()
        if row is None:
            return {"ok": False, "reason": "There is no such post."}
        asset_id = asset_id or row["asset_id"]
    video = None
    if asset_id:
        a = conn.execute("SELECT tags FROM asset WHERE id=? AND app=?", (asset_id, app)).fetchone()
        if a is None:
            return {"ok": False, "reason": "There is no such reel."}
        t, spec = json.loads(a["tags"] or "{}"), json.loads(a["tags"] or "{}").get("spec") or {}
        video = {"format": spec.get("format") or t.get("format"), "hook": spec.get("hook_text") or t.get("hook"), "length_s": t.get("length_s")}
    brief = {"comment": text, "at_s": at_s, "video": video, "existing_rules": [{"n": r["n"], "text": r["text"]} for r in rules(conn, app)]}
    try:
        res = llm.call("parse", user_content=json.dumps(brief, default=str), prompt_name=PROMPT, schema=RuleOut, max_tokens=500, app=app,
                       label="rule from comment", client=client, conn=conn)
        out = res.parsed
    except (llm.CapExceeded, llm.Stopped, llm.PromptUnavailable, llm.Refused, llm.Truncated, RuntimeError, ValidationError, ValueError) as e:
        return {"ok": False, "reason": _trouble(e)}
    rule_text = " ".join(out.text.split())
    if not 3 <= len(rule_text) <= 300:
        return {"ok": False, "reason": "The model did not give a usable rule, so nothing was stored."}
    now = db.iso()
    source = {"asset_id": asset_id, "post_id": post_id, "at_s": at_s, "comment": text}
    with db.tx(conn):
        n = (conn.execute("SELECT MAX(n) FROM rule WHERE app=?", (app,)).fetchone()[0] or 0) + 1
        rid = "rule_" + uuid.uuid4().hex[:10]
        conn.execute("INSERT INTO rule(id,app,n,text,applies_to,check_kind,active,source,created_at,updated_at) VALUES(?,?,?,?,?,?,1,?,?,?)",
                     (rid, app, n, rule_text, out.applies_to, out.check, json.dumps(source), now, now))
    return {"ok": True, "rule": _rule(conn.execute("SELECT * FROM rule WHERE id=?", (rid,)).fetchone()), "usd": round(res.cost_usd or 0, 4)}


def set_rule(conn, app: str, rule_id: str, active: bool | None = None, text: str | None = None) -> dict:
    """Switch a rule on or off, or reword it. Raises ValueError, in plain words, for an unknown rule or an empty text."""
    row = conn.execute("SELECT * FROM rule WHERE id=? AND app=?", (rule_id, app)).fetchone()
    if row is None:
        raise ValueError("There is no such rule.")
    if text is not None:
        text = " ".join(text.split())
        if not 3 <= len(text) <= 300:
            raise ValueError("A rule is one sentence of 3 to 300 characters.")
    conn.execute("UPDATE rule SET active=?, text=?, updated_at=? WHERE id=?",
                 (row["active"] if active is None else int(active), row["text"] if text is None else text, db.iso(), rule_id))
    return _rule(conn.execute("SELECT * FROM rule WHERE id=?", (rule_id,)).fetchone())


# ---- the map: our posts against the market's ---------------------------------------------------------------------------

def _col(fmt: str | None) -> str:
    return fmt if fmt in COLS else "other"


def market_cells(conn, app: str) -> dict[tuple[str, str], dict]:
    """(hook type, our format) to the kept, decoded market reels there: reels, distinct accounts, median outlier and the pattern ids."""
    pats = {r["id"]: r for r in conn.execute("SELECT id, hook_type, format FROM market_pattern WHERE app=?", (app,))}
    raw: dict[tuple[str, str], list] = {}
    for r in conn.execute("SELECT account_id, outlier, pattern_id, dna FROM market_item WHERE app=? AND kept=1 AND dna IS NOT NULL", (app,)):
        dna, p = json.loads(r["dna"]), pats.get(r["pattern_id"])
        hook, fmt = (p["hook_type"], p["format"]) if p else (dna.get("hook_type"), dna.get("format"))
        if hook not in market.HOOK_TYPES:
            continue
        for col in MARKET_FORMATS.get(fmt, ("other",)):
            raw.setdefault((hook, col), []).append(r)
    return {k: {"reels": len(rs), "accounts": len({r["account_id"] for r in rs if r["account_id"]}), "median_outlier": api._median([r["outlier"] for r in rs]),
                "pattern_ids": sorted({r["pattern_id"] for r in rs if r["pattern_id"]})} for k, rs in raw.items()}


def _ours(rows) -> dict[tuple[str, str], dict]:
    by: dict[tuple[str, str], list] = {}
    for r in rows:
        if r["hook_type"] in market.HOOK_TYPES:
            by.setdefault((r["hook_type"], _col(r["format"])), []).append(r["watch_ratio"])
    out = {}
    for k, ws in by.items():
        held = [w for w in ws if w is not None]
        out[k] = {"posts": len(ws), "median_hold": round(statistics.median(held), 4) if len(held) >= MIN_POSTS else None, "best_hold": round(max(held), 4) if held else None}
    return out


def _why(ours: int, m: dict | None) -> str:
    said = "we have posted none" if not ours else f"we have posted {ours}"
    if m is None:
        return f"The market has no decoded outlier here; {said}."
    return f"The market's outliers use this in {m['accounts']} account{'s' if m['accounts'] != 1 else ''}; {said}."


def matrix(conn, app: str, rows) -> dict:
    ours, theirs = _ours(rows), market_cells(conn, app)
    cells = []
    for hook in market.HOOK_TYPES:
        for col in COLS:
            o, m = ours.get((hook, col)), theirs.get((hook, col))
            if not (o or m):
                continue
            n = o["posts"] if o else 0
            cells.append({"hook_type": hook, "format": col, "ours": o or {"posts": 0, "median_hold": None, "best_hold": None},
                          "market": {k: m[k] for k in ("reels", "accounts", "median_outlier", "pattern_ids")} if m else {"reels": 0, "accounts": 0, "median_outlier": None, "pattern_ids": []},
                          "gap": bool(m and m["accounts"] >= MIN_ACCOUNTS and n < MIN_POSTS), "why": _why(n, m)})
    return {"rows": list(market.HOOK_TYPES), "cols": COLS, "cells": cells, "note": NOTE}


# ---- the view ---------------------------------------------------------------------------------------------------------

def _parse(iso: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def _items(conn, app: str, rc: dict, line: float | None, names: dict) -> list[dict]:
    store = {r["id"]: (r["title"], json.loads(r["tags"] or "{}")) for r in conn.execute("SELECT id, title, tags FROM asset WHERE app=? AND kind='part'", (app,))}
    said = [json.loads(r["source"] or "{}") for r in conn.execute("SELECT source FROM rule WHERE app=?", (app,))]
    posters: dict[str, bool] = {}
    out = []
    for r in conn.execute("SELECT r.*, p.url AS post_url, a.tags AS atags FROM post_result r JOIN post p ON p.id=r.post_id LEFT JOIN asset a ON a.id=r.asset_id "
                          "WHERE r.app=? AND COALESCE(r.posted_at, r.scheduled_at) IS NOT NULL ORDER BY COALESCE(r.posted_at, r.scheduled_at) DESC, r.post_id LIMIT ?", (app, ITEMS_CAP)):
        tags = json.loads(r["atags"] or "{}")
        used = [store[i] for i in tags.get("parts") or [] if i in store]
        book = r["book"]
        if book not in posters:
            posters[book] = bool(book and poster_path(app, book))
        when = r["posted_at"] or r["scheduled_at"]
        hold = round(r["watch_ratio"], 4) if r["watch_ratio"] is not None else None
        out.append({"id": r["post_id"], "asset_id": r["asset_id"], "channel": r["channel"], "book": book, "book_title": names.get(book or "", ""), "format": r["format"],
                    "length_s": api.whole(round(r["length_s"])) if r["length_s"] else None, "hook": r["hook"] or "", "hook_type": r["hook_type"], "series": r["series"], "posted_at": when,
                    "age_days": api._age_days(when), "views": api.whole(r["views"]), "hold": hold, "likes": api.whole(r["likes"]), "shares": api.whole(r["shares"]), "saves": api.whole(r["saves"]),
                    "above_line": bool(hold is not None and line is not None and hold >= line), "url": r["post_url"], "thumb": f"/api/v1/poster/{book}" if posters[book] else None,
                    "pattern_id": next((t["pattern"] for _, t in used if t.get("pattern")), None),
                    "parts": {t.get("part"): title for title, t in used if t.get("part")} if used else None,
                    "comments": sum(1 for s in said if (r["asset_id"] and s.get("asset_id") == r["asset_id"]) or s.get("post_id") == r["post_id"])})
    return out


def _check_name(reason: str) -> str:
    low = reason.lower()
    return next((name for needle, name in CHECK_NAMES if needle in low), "Check")


def _checks(rc: dict, t: dict) -> list[dict]:
    spec, reasons, m = t.get("spec") or {}, t.get("reasons") or [], t.get("measures") or {}
    fmt = rc["formats"].get(spec.get("format")) or {}
    length_bad = [x for x in reasons if _check_name(x) in ("Length", "Size")]
    rows = [{"name": "Length", "value": f"{t['length_s']:g} s" if t.get("length_s") else "not measured", "ok": not length_bad,
             "note": (f"{fmt['min_s']} to {fmt['max_s']} s for {spec['format']}" if fmt else "") + ("; " + "; ".join(length_bad) if length_bad else "")}]
    rows += [{"name": _check_name(x), "value": x, "ok": False, "note": ""} for x in reasons if x not in length_bad]
    if m.get("loudness_lufs") is not None:
        rows.append({"name": "Loudness", "value": f"{m['loudness_lufs']:g} LUFS", "ok": LOUD_OK[0] <= m["loudness_lufs"] <= LOUD_OK[1], "note": "measured, not a gate"})
    if m.get("captions_outside") is not None:
        out = m["captions_outside"]
        rows.append({"name": "Captions", "value": "inside the safe area" if not out else f"{len(out)} outside the safe area: " + "; ".join(out)[:200], "ok": not out, "note": "measured, not a gate"})
    return rows


def _asset_book(t: dict) -> str | None:
    book = (t.get("spec") or {}).get("book") or t.get("book") or ""
    return book[:3] if book[:3].isdigit() else None


def _making(conn, app: str, rc: dict) -> dict:
    rows = conn.execute("SELECT a.* FROM asset a JOIN mission m ON m.id=a.mission_id WHERE a.app=? AND a.kind='reel' AND m.status='running' ORDER BY a.created_at, a.id", (app,)).fetchall()
    items = []
    for a in rows:
        if a["status"] not in MAKING:
            continue
        t = json.loads(a["tags"] or "{}")
        book = _asset_book(t)
        items.append({"asset_id": a["id"], "title": a["title"] or "", "book": book or "", "format": (t.get("spec") or {}).get("format") or "", "status": a["status"],
                      "step": STEP_OF[a["status"]], "thumb": f"/api/v1/poster/{book}" if book and poster_path(app, book) else None})
    return {"done": sum(1 for a in rows if a["status"] in ("checked", "booked", "posted", "live")), "of": len(rows),
            "tools": [{"step": "write", "tool": "Claude"}, {"step": "cut", "tool": "promo_cut and ffmpeg"}, {"step": "voice", "tool": "Cartesia"}], "items": items}


def _inspector(conn, app: str, rc: dict) -> list[dict]:
    out = []
    for a in conn.execute("SELECT * FROM asset WHERE app=? AND kind='reel' AND status IN ('checked','held') "
                          "ORDER BY COALESCE(json_extract(tags,'$.checked_at'), created_at) DESC, id LIMIT ?", (app, INSPECTOR_N)):
        t = json.loads(a["tags"] or "{}")
        out.append({"asset_id": a["id"], "title": a["title"] or "", "verdict": "ship" if a["status"] == "checked" else "held", "checked_at": t.get("checked_at") or a["created_at"],
                    "checks": _checks(rc, t)})
    return out


def _posting(conn, app: str, rc: dict) -> dict:
    sql = ("SELECT p.channel, COALESCE(p.scheduled_at, p.posted_at) AS at, p.status, COALESCE(r.hook, a.title, '') AS title FROM post p LEFT JOIN asset a ON a.id=p.asset_id "
           "LEFT JOIN post_result r ON r.post_id=p.id WHERE p.app=? AND p.status=? AND COALESCE(p.scheduled_at, p.posted_at) IS NOT NULL ORDER BY at %s LIMIT ?")
    slots = [{"channel": r["channel"], "when": r["at"], "title": r["title"], "status": "booked" if r["status"] == "scheduled" else r["status"], "route": (rc.get("routes") or {}).get(r["channel"], "postiz")}
             for status, order, n in (("scheduled", "ASC", SLOTS_BOOKED), ("posted", "DESC", SLOTS_POSTED)) for r in conn.execute(sql % order, (app, status, n))]
    hard = config.cfg()["limits"]
    seen = {r[0]: r[1] for r in conn.execute("SELECT dim, MAX(fetched_at) FROM metric_daily WHERE app=? AND dim LIKE 'post:%' GROUP BY dim", (app,))}
    gone = {r[0] for r in conn.execute("SELECT key FROM setting WHERE key LIKE 'posts.gone.%'")}
    posted = [(r["id"], db.utcnow(), r["posted_at"]) for r in conn.execute("SELECT id, posted_at FROM post WHERE app=? AND status='posted' AND platform_post_id IS NOT NULL AND posted_at IS NOT NULL", (app,))]
    reads = []
    for hours in reels.STAGES:
        due = done = 0
        for pid, now, at in posted:
            start = _parse(at)
            if start is None or (now - start).total_seconds() < hours * 3600 or f"posts.gone.{pid}" in gone:
                continue
            got = seen.get(f"post:{pid}")
            if got and got >= db.iso(start + timedelta(hours=hours)):
                done += 1
            else:
                due += 1
        reads.append({"label": "24 hours" if hours == 24 else "72 hours" if hours == 72 else "7 days", "due": due, "done": done})
    return {"slots": slots, "limits": {"per_platform_per_day": hard["posts_per_platform_per_day"], "min_hours_between": hard["min_hours_between_posts"], "same_book_gap_days": hard["same_book_gap_days"]}, "reads": reads}


def _trace(conn, app: str) -> list[dict]:
    out = []
    for j in conn.execute("SELECT j.type, j.status, j.updated_at, j.error, m.title FROM job j JOIN mission m ON m.id=j.mission_id WHERE j.app=? AND m.lane='reels' AND j.status IN ('done','failed') "
                          "ORDER BY j.updated_at DESC LIMIT ?", (app, TRACE_N)):
        out.append({"at": j["updated_at"], "title": JOB_WORDS.get(j["type"], j["type"]) + ("" if j["status"] == "done" else " (failed)"),
                    "text": (j["title"] or "") + (f": {j['error'][:160]}" if j["status"] == "failed" and j["error"] else "")})
    for r in conn.execute("SELECT n, text, created_at, updated_at, active FROM rule WHERE app=? ORDER BY updated_at DESC, n DESC LIMIT ?", (app, TRACE_N)):
        new = r["created_at"] == r["updated_at"]
        out.append({"at": r["updated_at"], "title": f"Rule {r['n']} " + ("added" if new else "changed" if r["active"] else "switched off"), "text": r["text"]})
    return sorted(out, key=lambda e: e["at"] or "", reverse=True)[:TRACE_N]


def _count(conn, sql: str, *args) -> int:
    return conn.execute(sql, args).fetchone()[0]


def view(conn, app: str) -> dict:
    """The whole Editing screen in one read."""
    rc = reels.rcfg(app)
    names = parts.book_names(rc)
    pl = api._pass_line(conn, app, rc)
    line = pl["pass"]
    items = _items(conn, app, rc, line, names)
    allrows = conn.execute("SELECT hook_type, format, watch_ratio FROM post_result WHERE app=? AND COALESCE(posted_at, scheduled_at) IS NOT NULL", (app,)).fetchall()
    holds = [r["watch_ratio"] for r in allrows if r["watch_ratio"] is not None]
    mx = matrix(conn, app, allrows)
    gaps = sum(1 for c in mx["cells"] if c["gap"])
    making, inspector, posting = _making(conn, app, rc), _inspector(conn, app, rc), _posting(conn, app, rc)
    rl = rules(conn, app)
    active = sum(1 for r in rl if r["active"])
    last_pull = conn.execute("SELECT MAX(fetched_at) FROM metric_daily WHERE app=? AND dim LIKE 'post:%'", (app,)).fetchone()[0]
    above = sum(1 for h in holds if h >= line)
    totals = {"posts": len(allrows), "measured": len(holds), "above_line": above, "median_hold": round(statistics.median(holds), 4) if holds else None, "rules": active, "gaps": gaps, "last_pull": last_pull}
    n = {"parts": _count(conn, "SELECT COUNT(*) FROM asset WHERE app=? AND kind='part'", app),
         "patterns": _count(conn, "SELECT COUNT(*) FROM market_pattern WHERE app=?", app), "approved": _count(conn, "SELECT COUNT(*) FROM market_pattern WHERE app=? AND status='approved'", app),
         "decoded": _count(conn, "SELECT COUNT(*) FROM market_item WHERE app=? AND kept=1 AND dna IS NOT NULL", app),
         "lines": _count(conn, "SELECT COUNT(*) FROM asset WHERE app=? AND kind='part' AND json_extract(tags,'$.pattern') IS NOT NULL", app),
         "waiting": _count(conn, "SELECT COUNT(*) FROM mission WHERE app=? AND lane='reels' AND status='waiting'", app),
         "started": _count(conn, "SELECT COUNT(*) FROM mission WHERE app=? AND lane='reels' AND status NOT IN ('waiting','rejected','declined','idea','draft','expired')", app),
         "running": _count(conn, "SELECT COUNT(*) FROM mission WHERE app=? AND lane='reels' AND status='running'", app),
         "checked": _count(conn, "SELECT COUNT(*) FROM asset WHERE app=? AND kind='reel' AND status IN ('checked','booked','posted','live')", app),
         "held": _count(conn, "SELECT COUNT(*) FROM asset WHERE app=? AND kind='reel' AND status='held'", app),
         "booked": _count(conn, "SELECT COUNT(*) FROM post WHERE app=? AND status='scheduled'", app), "posted": _count(conn, "SELECT COUNT(*) FROM post WHERE app=? AND status='posted'", app)}
    making_now = sum(1 for i in making["items"] if i["status"] == "written")
    checking_now = sum(1 for i in making["items"] if i["status"] == "rendered")
    steps = [
        (1, "Reads our own results every morning", f"{totals['posts']} posts, {totals['measured']} measured", "done" if totals["measured"] else "idle"),
        (2, "Decodes our reels into parts", f"{n['parts']} parts stored", "done" if n["parts"] else "idle"),
        (3, "Reads the market's patterns", f"{n['patterns']} patterns from {n['decoded']} reels", "done" if n["patterns"] else "idle"),
        (4, "Matches the two", f"{len(mx['cells'])} cells, {gaps} gaps", "done" if mx["cells"] else "idle"),
        (5, "Picks patterns worth a test", f"{n['approved']} approved by you", "done" if n["approved"] else "idle"),
        (6, "Rewrites for our book", f"{n['lines']} opening lines stored", "done" if n["lines"] else "idle"),
        (7, "The sheet you approve", f"{n['waiting']} waiting for you" if n["waiting"] else f"{n['started']} approved so far", "done" if n["started"] else "idle"),
        (8, "Makes the approved reels", f"{making['done']} of {making['of']} made", "running" if making_now else "done" if making["of"] else "idle"),
        (9, "A second check on every reel", f"{n['checked']} passed, {n['held']} held", "running" if checking_now else "done" if n["checked"] or n["held"] else "idle"),
        (10, "Your comment becomes a rule", f"{active} active of {len(rl)}", "done" if rl else "idle")]
    steps = [{"n": i, "title": t, "stat": s, "state": st} for i, t, s, st in steps]
    st = {s["n"]: s for s in steps}
    mc = lambda role: f"Claude ({role})"  # noqa: E731
    nodes = [
        api.node("results", "source", "Our own results", "Posts and their numbers", "live" if totals["measured"] else "idle", st[1]["stat"], "Command Center results"),
        api.node("parts", "rule", "Parts", "Opening, story and ending of each reel", st[2]["state"], st[2]["stat"], "Command Center"),
        api.node("market", "source", "The market", "Decoded outlier reels", "live" if n["decoded"] else "idle", f"{n['decoded']} reels, {n['patterns']} patterns", "YouTube"),
        api.node("gaps", "rule", "Gaps", "Hook type by format, theirs against ours", st[4]["state"], st[4]["stat"], "Command Center"),
        api.node("writer", "agent", "Writer", "Lines for our book", st[6]["state"], st[6]["stat"], mc("worker")),
        api.node("sheet", "person", "Your sheet", "You approve each card", st[7]["state"], st[7]["stat"], "You"),
        api.node("maker", "rule", "Maker", "Cuts and renders the reels", st[8]["state"], st[8]["stat"], "promo_cut and ffmpeg"),
        api.node("checker", "agent", "Second check", "Code checks, the picture reader and measured values", st[9]["state"], st[9]["stat"], f"{mc('worker')} and ffmpeg"),
        api.node("rulebook", "store", "Rulebook", "Your comments as rules", st[10]["state"], st[10]["stat"], mc("parse")),
        api.node("booker", "rule", "Booker", "Slots inside the posting limits", "done" if n["booked"] or n["posted"] else "idle", f"{n['booked']} booked", "Command Center"),
        api.node("poster", "rule", "Poster", "Postiz or this Mac", "done" if n["posted"] else "idle", f"{n['posted']} posted", "Postiz"),
        api.node("measure", "rule", "Measure", "Reads at 24 hours, 72 hours and 7 days", "done" if totals["last_pull"] else "idle",
                  ", ".join(f"{r['label']}: {r['done']} read" for r in posting["reads"]), "Command Center"),
        api.node("ad_candidate", "store", "Ad candidates", "Reels above the line", "done" if above else "idle", f"{above} above the line", "Command Center")]
    links = [{"from": a, "to": b, "label": label} for a, b, label in (
        ("results", "parts", "our posted reels"), ("parts", "gaps", "what we use"), ("market", "gaps", "market patterns"), ("gaps", "writer", "cells worth a test"),
        ("rulebook", "writer", "your rules for the words"), ("writer", "sheet", "reel cards"), ("sheet", "maker", "approved cards"), ("maker", "checker", "rendered reels"),
        ("rulebook", "checker", "your rules for the pictures"), ("checker", "rulebook", "your comment on a reel"), ("checker", "booker", "reels that passed"),
        ("booker", "poster", "booked slots"), ("poster", "measure", "posted reels"), ("measure", "results", "their numbers"), ("measure", "ad_candidate", "reels above the line"))]
    graph = {"state": "running" if n["running"] else "complete" if totals["measured"] else "idle", "nodes": nodes, "links": links}
    run_rows = conn.execute("SELECT id, created_at, card FROM mission WHERE app=? AND lane='reels' AND status='running' ORDER BY created_at", (app,)).fetchall()
    spent = conn.execute("SELECT COALESCE(SUM(usd),0) FROM spend WHERE app=? AND mission_id IN (SELECT id FROM mission WHERE app=? AND lane='reels' AND status='running')", (app, app)).fetchone()[0]
    cap = sum(b.get("max_usd") or 0 for r in run_rows for b in json.loads(r["card"] or "{}").get("buys") or [])
    run = {"state": "running" if run_rows else "idle", "started_at": run_rows[0]["created_at"] if run_rows else None, "spent_usd": round(spent, 4), "max_usd": round(cap, 4),
           "note": f"{len(run_rows)} reels card{'s' if len(run_rows) != 1 else ''} running" if run_rows else "No reels card is running."}
    return {"app": app, "totals": totals, "pass_line": {"value": pl["pass"], "kill": pl["stop"], "kind": "own top quarter" if pl["own_history"] else "default baseline", "channel": pl["channel"]},
            "steps": steps, "items": items, "matrix": mx, "making": making, "inspector": inspector, "rules": rl, "posting": posting, "graph": graph, "trace": _trace(conn, app), "run": run}


# ---- a card for a gap -------------------------------------------------------------------------------------------------

def _free_book(conn, app: str, rc: dict) -> str | None:
    """The book posted longest ago that has no post inside the same-book gap and no one-book reels card open; None when every book is busy."""
    gap = config.cfg()["limits"]["same_book_gap_days"]
    since = db.iso(db.utcnow() - timedelta(days=gap))
    open_books = set()
    for r in conn.execute("SELECT card FROM mission WHERE app=? AND lane='reels' AND status IN ('waiting','approved','running','paused')", (app,)):
        for s in json.loads(r["card"] or "{}").get("steps") or []:
            books = (s.get("input") or {}).get("books") or []
            if s.get("type") == "reels.write" and len(books) == 1:
                open_books.add(books[0])
            if book := ((s.get("input") or {}).get("brief") or {}).get("book"):  # a card made from units (Images + voice) names its book in its brief
                open_books.add(book)
    last = {r["book"]: r["at"] for r in conn.execute("SELECT book, MAX(COALESCE(posted_at, scheduled_at)) AS at FROM post_result WHERE app=? AND book IS NOT NULL GROUP BY book", (app,))}
    free = [b["slug"] for b in rc["books"] if b["slug"] not in open_books and (last.get(b["slug"][:3]) or "") < since]
    return min(free, key=lambda s: last.get(s[:3]) or "") if free else None


def gap_card(conn, app: str, hook_type: str, format: str, client=None) -> dict:
    """One reels card for a cell of the map, built, reviewed and scored as `mix.make` does (same Constitution review, same critic, same queue limits).
    Answers {"ok": True, "id", "title"} or {"ok": False, "reason"} in plain words; a model failure raises (the route turns it into the same shape)."""
    rc = reels.rcfg(app)
    spec = rc["formats"].get(format)
    if hook_type not in market.HOOK_TYPES:
        return {"ok": False, "reason": f"{hook_type!r} is not a hook type: use {', '.join(market.HOOK_TYPES)}."}
    if spec is None or spec.get("needs_buy") or not reels.FORMAT_SHOWS.get(format, {}).get("hook"):
        return {"ok": False, "reason": f"The reels lane cannot make a {format} reel with a chosen hook today: it needs a format that draws its opening line without a purchase."}
    cell = market_cells(conn, app).get((hook_type, format))
    if cell is None or not cell["pattern_ids"]:
        return {"ok": False, "reason": "The market has no stored pattern for that cell, so there is nothing to test."}
    slug = _free_book(conn, app, rc)
    if slug is None:
        return {"ok": False, "reason": "No book is free: each has a post inside the same-book gap or a card of its own waiting."}
    pats = conn.execute(f"SELECT id, template FROM market_pattern WHERE app=? AND id IN ({','.join('?' * len(cell['pattern_ids']))})", (app, *cell["pattern_ids"])).fetchall()
    why = (f"The market's outliers use a {hook_type} opening in a {format} reel in {cell['accounts']} accounts (median {cell['median_outlier']}x their usual views); we are testing it. "
           "Patterns: " + "; ".join(f"{p['id']} “{p['template']}”" for p in pats[:5]) + ".")
    try:
        info = reels.book_info(rc, slug)
        card = build_card(conn, app, Draft(template="reels.daily", title=f"A {hook_type} {format} reel from a gap in the market", why=why, books=[slug], formats=[format],
                                           channels=rc["default_channels"], per_day=1, days=1, theme=info["theme"], hook_type=hook_type))
        mid = mix.settle(conn, app, card.from_source("Market", hook=hook_type, format=format, book=slug), client)
    except ValueError as e:
        return {"ok": False, "reason": str(e)}
    except (OSError, KeyError, StopIteration):
        return {"ok": False, "reason": f"The files for book {slug[:3]} could not be read."}
    title = f"A {hook_type} reel in the {format} format, to fill a gap the market shows"  # the card's own result line stays the generic one the queue and checks read
    conn.execute("UPDATE mission SET title=? WHERE id=?", (title, mid))
    return {"ok": True, "id": mid, "title": title}
