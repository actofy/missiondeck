"""Reusable parts of a reel, stored once: an opening (the first 2 to 3 seconds), a story (the body, cut from a chapter film) and an ending
(what the viewer is asked to do). A part is an `asset` row with kind 'part' and tags {part, text, book, ...}; a reel records the parts it used as
a list of part ids in its own tags (`parts`), so `part_result` can read results per part. The import is read-only toward the outside world and
safe to run twice: ids come from what a part is, so a second run updates the same rows."""
import hashlib
import json
import re
from pathlib import Path

from cc import config, db, reels

KINDS = ("opening", "story", "ending")
LIBRARY = "store/growth/ads/meta/modules/modules.json"  # under the drive root: the ad parts library
LIBRARY_KINDS = {"hooks": "opening", "bodies": "story", "endcards": "ending"}
LIBRARY_SOURCE, POSTED_SOURCE, FILM_SOURCE, CLAIM_SOURCE = "ad library", "posted reel", "chapter film", "approved claim line"


def normal(text: str) -> str:
    """The text a part is known by: lower case, one space between words, no end punctuation or quotes."""
    return re.sub(r"\s+", " ", text.lower()).strip(" \t\n\"'“”‘’.!?…")


def part_id(kind: str, key: str) -> str:
    return "part_" + hashlib.sha1(f"{kind}|{key}".encode()).hexdigest()[:10]


def _book(value: str | None) -> str | None:
    m = re.match(r"\d{3}", (value or "").strip())
    return m.group(0) if m else None


def book_names(cfg: dict) -> dict[str, str]:
    """Book code to title, from each book folder's book.json ("2. The 5 AM Club" is "The 5 AM Club")."""
    out = {}
    for f in sorted(Path(cfg["stories"]).glob("[0-9][0-9][0-9]-*/book.json")):
        try:
            out[f.parent.name[:3]] = re.sub(r"^\d+\.\s*", "", json.loads(f.read_text())["title"])
        except (OSError, ValueError, KeyError):
            pass
    return out


class Found:
    """Parts found so far, one entry per id; the same opening seen in two places stays one part with both sources."""

    def __init__(self) -> None:
        self.parts: dict[str, dict] = {}

    def add(self, kind: str, key: str, source: str, **tags) -> str:
        pid = part_id(kind, key)
        tags = {k: v for k, v in tags.items() if v not in (None, "")}
        cur = self.parts.setdefault(pid, {"part": kind, "sources": []})
        if source not in cur["sources"]:
            cur["sources"].append(source)
        for k, v in tags.items():
            cur.setdefault(k, v)  # the first place to know a detail wins
        return pid


def library_items(path: Path) -> list[tuple[str, dict]]:
    data = json.loads(path.read_text())
    return [(LIBRARY_KINDS[k], item) for k, kind in LIBRARY_KINDS.items() for item in data.get(k, [])]


def _tag(tags: dict, *paths: str):
    for p in paths:
        cur = tags
        for step in p.split("."):
            cur = cur.get(step) if isinstance(cur, dict) else None
        if cur not in (None, ""):
            return cur
    return None


def find(conn, app: str, library: Path | None = None) -> tuple[Found, dict[str, set[str]]]:
    """Every part the three places hold, and for each posted reel asset the opening part it used. Writes nothing."""
    found, links = Found(), {}
    cfg = reels.rcfg(app)

    for row in conn.execute("SELECT DISTINCT a.id, a.tags FROM asset a JOIN post p ON p.asset_id=a.id WHERE a.app=? AND p.status='posted' AND a.kind!='part' ORDER BY a.id", (app,)):
        tags = json.loads(row["tags"] or "{}")
        hook = _tag(tags, "hook", "spec.hook_text")
        if hook and normal(hook):
            links.setdefault(row["id"], set()).add(
                found.add("opening", normal(hook), POSTED_SOURCE, text=hook.strip(), book=_book(_tag(tags, "book", "spec.book")), hook_type=_tag(tags, "hook_type", "tags.hook_type")))

    path = library or Path(config.cfg()["drive_root"]) / LIBRARY
    if path.is_file():
        for kind, item in library_items(path):
            if item.get("line") and normal(item["line"]):
                found.add(kind, normal(item["line"]), LIBRARY_SOURCE, text=item["line"].strip(), book=_book(item.get("book")), library_id=item.get("id"),
                          file=(item.get("files") or [None])[0], voice=item.get("voice"), origin=item.get("source"))

    for book in cfg["books"]:
        try:
            info = reels.book_info(cfg, book["slug"])
        except (OSError, ValueError, KeyError, StopIteration):
            continue
        code = book["slug"][:3]
        for ch, title in info["chapters"].items():
            film = reels.clean_files(info, ch)
            spans = reels._cue_spans(film["vtt"]) if film["vtt"].is_file() else []
            found.add("story", f"{code}:ch{ch}", FILM_SOURCE, text=f"Chapter {ch}: {title}", book=code, chapter=ch,
                      length_s=round(max(e for _, e, _ in spans), 1) if spans else None, file=str(film["film"]), clean_master=film["film"].name.endswith("-clean.mp4"))

    for claim in cfg.get("allowed_claims", []):
        found.add("ending", normal(claim), CLAIM_SOURCE, text=claim.strip())
    return found, links


def run(conn, app: str, library: Path | None = None, dry: bool = False) -> dict:
    """Store the parts and link each posted reel to its opening. Returns counts; with dry=True nothing is written."""
    found, links = find(conn, app, library)
    have = {r["id"] for r in conn.execute("SELECT id FROM asset WHERE app=? AND kind='part'", (app,))}
    names = {"opening": "openings", "story": "stories", "ending": "endings"}
    out = {"openings": 0, "stories": 0, "endings": 0, "new": 0, "reels_linked": 0}
    for pid, tags in found.parts.items():
        out[names[tags["part"]]] += 1
        out["new"] += pid not in have
    todo = []  # reels whose list of parts changes
    for asset_id, ids in links.items():
        row = conn.execute("SELECT json_extract(tags, '$.parts') AS parts FROM asset WHERE id=?", (asset_id,)).fetchone()
        current = json.loads(row["parts"]) if row["parts"] else []
        if sorted({*current, *ids}) != current:
            todo.append((asset_id, sorted({*current, *ids})))
    out["reels_linked"] = len(todo)
    if dry:
        return out
    now = db.iso()
    with db.tx(conn):
        for pid, tags in found.parts.items():
            tags = {**tags, "source": " + ".join(tags.pop("sources"))}
            old = conn.execute("SELECT tags FROM asset WHERE id=?", (pid,)).fetchone()
            merged = {**json.loads(old["tags"] or "{}"), **tags} if old else tags
            conn.execute("INSERT INTO asset(id,app,kind,theme,title,path,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?,?) "
                         "ON CONFLICT(id) DO UPDATE SET title=excluded.title, path=excluded.path, tags=excluded.tags",
                         (pid, app, "part", None, tags["text"], tags.get("file"), json.dumps(merged, sort_keys=True), "stored", now))
        for asset_id, ids in todo:
            conn.execute("UPDATE asset SET tags=json_set(tags, '$.parts', json(?)) WHERE id=?", (json.dumps(ids), asset_id))
    return out
