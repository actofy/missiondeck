"""Code checks for a reel before it can be booked. Each returns a list of plain reasons; an empty list is a pass.
They encode core/rules/social-posting.md (AI line, Meta route, poster first, rhythm, links, music, no re-upload)."""
import csv
import hashlib
import json
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlparse

from cc import config

# Today's channel token, a legacy per-link token, or the per-post code (yt- plus 6 base-32 characters).
YT_LINK = re.compile(r"demo\.ai/(\?|watch[^\s]*[?&])ct=(social-youtube-video|lc-[a-z0-9-]+-yt|yt-[a-z2-7]{6})(&|\s|$)")
CT = re.compile(r"[?&]ct=([^&\s#]+)")
LIMITS = {"tiktok": (2200, 90), "instagram": (2200, None), "facebook": (5000, None), "youtube": (5000, 60), "pinterest": (500, 100)}  # caption chars, title chars
URL = re.compile(r"https?://[^\s)>\]]+")
CLAIM_SEVERE = ("B", "F")


class Booked(NamedTuple):
    when: datetime  # timezone-aware
    channel: str
    book: str


def caption_ok(channel: str, text: str, title: str | None, ai_line: str, domains: list[str], banned: list[str]) -> list[str]:
    out: list[str] = []
    cap, tmax = LIMITS.get(channel, (2200, None))
    if ai_line.lower() not in text.lower():
        out.append(f"{channel}: caption lacks the AI line")
    if len(text) > cap:
        out.append(f"{channel}: caption is {len(text)} characters, limit {cap}")
    limit = int((config.cfg().get("links") or {}).get("campaign_token_max") or 30)
    for tok in CT.findall(text):
        if len(tok) > limit:
            out.append(f"{channel}: campaign token is {len(tok)} characters, limit {limit}")
    if channel == "youtube":
        if not YT_LINK.search(text):
            out.append("youtube: caption lacks the tagged example.com watch link (ct=)")
        if not title or not 2 <= len(title) <= (tmax or 100):
            out.append(f"youtube: title must be 2 to {tmax} characters")
    elif tmax and title and len(title) > tmax:
        out.append(f"{channel}: title is {len(title)} characters, limit {tmax}")
    for url in URL.findall(text):
        host = (urlparse(url).hostname or "").lower()
        if host not in domains:
            out.append(f"{channel}: link to {host or url} (only {', '.join(domains)})")
    out += [f"{channel}: banned wording {w!r}" for w in banned if w.lower() in f"{text} {title or ''}".lower()]
    return out


def claims_ok(texts: list[str], allowed: list[str], scanner: str, workdir: Path) -> list[str]:
    """Run the existing claims scanner (surface web) over every text. A blocker or failed assertion stays a reason unless the
    flagged excerpt holds an allowed phrase (the yaml list or a `claim` fact row). Fails closed when the scanner cannot run."""
    if not Path(scanner).is_file():
        return ["claims scanner not found: " + scanner]
    workdir.mkdir(parents=True, exist_ok=True)
    src = workdir / "texts.txt"
    src.write_text("\n".join(" ".join(t.split()) for t in texts if t.strip()) + "\n")
    try:
        r = subprocess.run(["python3", "-I", scanner, "scan", "--surface", "web", "--label", "reel", "--root", str(src), "--out", str(workdir)],
                           capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return ["claims scanner timed out after 120 s"]
    found = re.search(r"-> (\S+\.json)", r.stdout)
    if not found:
        return ["claims scanner failed: " + (r.stderr or r.stdout)[-200:].strip()]
    ok = [a.lower() for a in allowed]
    return [f"claim {h['id']}: ...{h['excerpt'].strip()}..." for h in json.loads(Path(found.group(1)).read_text())["hits"]
            if h["sev"] in CLAIM_SEVERE and not any(a in h["excerpt"].lower() for a in ok)]


def music_ok(path: str | None, folder: str, index: str) -> list[str]:
    if not path:
        return []
    p = Path(path)
    if p.parent != Path(folder):
        return [f"music {p.name} is not in the allowlisted folder"]
    try:
        rows = list(csv.DictReader(open(index, newline="")))
    except OSError:
        return ["music index not readable"]
    return [] if any(r["kind"] == "music" and Path(r["file"]).name == p.name for r in rows) else [f"music {p.name} is not listed as music in the library index"]


def probe(path: str | Path) -> dict:
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:format=duration,size", "-of", "json", str(path)],
                           capture_output=True, text=True, timeout=120)  # probe: 2 minutes
    except subprocess.TimeoutExpired:
        raise ValueError(f"ffprobe timed out on {path}") from None
    if r.returncode:
        raise ValueError(f"ffprobe cannot read {path}")
    j = json.loads(r.stdout)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), {})
    return {"width": v.get("width"), "height": v.get("height"), "audio": any(s["codec_type"] == "audio" for s in j["streams"]),
            "duration": float(j["format"]["duration"]), "size": int(j["format"]["size"])}


def media_ok(path: str | Path, min_s: float, max_s: float) -> list[str]:
    if not Path(path).is_file():
        return [f"file missing: {path}"]
    try:
        m = probe(path)
    except ValueError as e:
        return [str(e)]
    out = [] if (m["width"], m["height"]) == (1080, 1920) else [f"size is {m['width']}x{m['height']}, need 1080x1920"]
    out += [] if m["audio"] else ["no audio track"]
    out += [] if min_s <= m["duration"] <= max_s else [f"length {m['duration']:.1f}s outside {min_s:g} to {max_s:g}s"]
    return out


def loudness(path: str | Path) -> float | None:
    """Integrated loudness in LUFS (ffmpeg's ebur128 filter), or None when the file has no audio, is silent or ffmpeg fails. Measured, never a gate."""
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", "ebur128=framelog=quiet", "-f", "null", "-"], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = re.findall(r"\bI:\s+(-?[\d.]+)\s+LUFS", r.stderr)
    if r.returncode or not found:
        return None
    value = float(found[-1])
    return round(value, 1) if value > -69.5 else None  # -70 is the floor ebur128 reports for silence


def caption_area(spec: dict, margins: dict, width: int = 1080, height: int = 1920) -> list[str]:
    """The texts of the cut spec's overlays whose box leaves the safe area: `margins` are shares of the height kept clear at the top and bottom
    (a box is its lines times 1.2 x the font size, plus the 20 px border promo_cut draws; it is centred across)."""
    out = []
    for o in spec.get("overlays", []):
        y = o.get("y", "h*0.5")
        try:
            top = float(y) if not isinstance(y, str) else float(y.split("*")[1]) * height if y.startswith("h*") else float(y)
        except (ValueError, IndexError):
            continue  # an expression this check cannot read is not judged
        size, lines = o.get("size", 48), str(o["text"]).split("\n")
        box_top, box_bottom = top - 20, top + len(lines) * size * 1.2 + 20
        box_w = max(len(x) for x in lines) * size * 0.55 + 40
        if box_top < margins["top"] * height or box_bottom > (1 - margins["bottom"]) * height or box_w > width:
            out.append(" ".join(str(o["text"]).split()))
    return out


def poster_first_ok(video: str | Path, poster_9x16: str | Path, poster_3x4: str | Path, min_psnr: float = 20.0) -> list[str]:
    """The opening frame is the book's poster, and the 3:4 crop exists for the cover and thumbnail. The poster is compared as a reel shows it: scaled
    to fill the 9:16 frame and cut to it at the centre (a 3:4 poster loses its sides), never stretched."""
    out = [] if Path(poster_3x4).is_file() and "3x4" in Path(poster_3x4).parts else [f"no 3:4 poster at {poster_3x4}"]
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(video), "-i", str(poster_9x16), "-frames:v", "1", "-lavfi",
                            "[1:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920[p];[0:v]scale=1080:1920[v];[v][p]psnr", "-f", "null", "-"], capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return [*out, "first-frame check timed out"]
    m = re.search(r"average:([\d.]+|inf)", r.stderr)
    if not m or float(m.group(1)) < min_psnr:
        out.append("first frame is not the book's poster")
    return out


def slots_ok(booked: list[Booked], when: datetime, channels: list[str], book: str, hard: dict) -> list[str]:
    """The posting rhythm for one new post, against everything already booked (the week's slate and the post table)."""
    out: list[str] = []
    for ch in channels:
        mine = [b for b in booked if b.channel == ch]
        if sum(b.when.astimezone(when.tzinfo).date() == when.date() for b in mine) >= hard["posts_per_platform_per_day"]:
            out.append(f"{ch}: already {hard['posts_per_platform_per_day']} posts on {when.date()}")
        if any(abs(b.when - when) < timedelta(hours=hard["min_hours_between_posts"]) for b in mine):
            out.append(f"{ch}: less than {hard['min_hours_between_posts']} h from another post")
        if any(b.book == book and abs(b.when - when) < timedelta(days=hard["same_book_gap_days"]) for b in mine):
            out.append(f"{ch}: {book} posted within {hard['same_book_gap_days']} days")
    return out


def file_sha(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cut_key(spec: dict) -> list:
    return [spec["book"], spec["chapter"], spec["format"], " ".join(spec["hook_text"].lower().split()), spec.get("ending_text")]  # a mix varies the closing line only


def not_reupload(conn, app: str, asset_id: str, kind: str = "reel") -> list[str]:
    """No cut is posted twice: same file bytes, or the same book, chapter, format and hook, as any asset already booked or posted."""
    mine = json.loads(conn.execute("SELECT tags FROM asset WHERE id=?", (asset_id,)).fetchone()["tags"])
    for r in conn.execute("SELECT id, tags FROM asset WHERE app=? AND kind=? AND id!=? AND (status IN ('booked','posted') "
                          "OR EXISTS(SELECT 1 FROM post p WHERE p.asset_id=asset.id))", (app, kind, asset_id)):
        t = json.loads(r["tags"] or "{}")
        if (mine.get("sha") and t.get("sha") == mine["sha"]) or (t.get("spec") and cut_key(t["spec"]) == cut_key(mine["spec"])):
            return [f"same cut as {r['id']}, already booked or posted"]
    return []


def facts_allowed(conn, app: str) -> list[str]:
    """Claim phrases the owner has recorded as true, from fact rows (subject 'claim', one row per phrase as the predicate)."""
    return [r["predicate"] for r in conn.execute("SELECT predicate FROM fact WHERE app=? AND subject='claim' AND valid_to IS NULL", (app,))]



RESULTS_GRACE_DAYS = 3     # a post younger than this is not expected to have numbers yet
RESULTS_BACKLOG_DAYS = 14  # a post older than this with no numbers is old backlog: counted, but it does not turn the health row red


def results_missing(conn, app: str, days: int = RESULTS_GRACE_DAYS, max_days: int | None = None) -> list[str]:
    """Posts published more than `days` days ago (and, with `max_days`, no more than that) that have no per-post numbers
    and are not marked gone (see posts.collect_posts)."""
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    oldest = (now - timedelta(days=max_days)).strftime("%Y-%m-%dT%H:%M:%SZ") if max_days is not None else ""
    return [f"{r['id']}: posted {r['posted_at'][:10]}, no results and not marked gone" for r in conn.execute(
        "SELECT p.id, p.posted_at FROM post p WHERE p.app=? AND p.platform_post_id IS NOT NULL AND p.posted_at<? AND p.posted_at>=? "
        "AND NOT EXISTS (SELECT 1 FROM metric_daily m WHERE m.app=p.app AND m.dim='post:'||p.id AND m.source IN ('postiz','meta','youtube')) "
        "AND NOT EXISTS (SELECT 1 FROM setting s WHERE s.key='posts.gone.'||p.id) ORDER BY p.posted_at", (app, cutoff, oldest))]
