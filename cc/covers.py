"""A book's cover, made the same way every time. Every book has its own, and none shows a scene from the book: the picture is one
simple symbol for the book, drawn text-free by the image model (cc/images.py, so the stop switch, the monthly OpenAI cap and the spend
record apply) in one of the workspace's looks, which rotate along the shelf. Code then sets the label, title and author on it in the
workspace's own typefaces, so a title is never misspelt and every cover is set alike.
The symbol is one short line per book. A model writes it from the title, author and category alone (stored prompt, key `cover-symbol`);
the lines are kept in one file the owner can read and change before any picture is bought. Everything about the look is the workspace's
(apps/<app>.covers.yaml). Files go under the app's own data folder, a new version each time: nothing is overwritten, nothing is written
on the drive, and nothing is published from here.
    cc covers --app <app> symbols <book> [...] | all   [--yes]                          write the symbols still missing, and list them
    cc covers --app <app> make <book> [...] | all      [--symbol "a ..."] [--art picture.png] [--yes]
Without --yes it rehearses: it fits each title, checks the cap, says the most the pictures could cost, and calls no model."""
import json
import math
import re
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field

from cc import config, db, images, llm, reels

REF = 200  # every typeface is measured at this size; ink scales with the size
SYMBOLS = "symbols.json"  # every book's symbol, in the covers folder
SYMBOLS_PER_CALL = 30
WORDS_IN_PICTURE = re.compile(r"[\"“”]|\b(text|words?|caption|logo|title|says|reads|written|spells?)\b", re.I)
UNWRITTEN = "a simple object (its symbol is not written yet)"


class Symbol(BaseModel):
    book: str
    symbol: str = Field(min_length=3, max_length=120)


class Symbols(BaseModel):
    symbols: list[Symbol]


def ccfg(app: str) -> dict:
    cfg = config.app_yaml(app, "covers")
    fonts = {k: str(config.resolve_path(v)) for k, v in (cfg.get("fonts") or {}).items()}
    return {**cfg, "fonts": fonts}


# ---- the book, its symbol and its look ----------------------------------------------------------------------------------------

def book(app: str, slug: str) -> dict:
    """What a cover says about a book, from its folder's book.json ("2. The 5 AM Club" is "The 5 AM Club")."""
    root = Path(reels.rcfg(app)["stories"]) / slug
    try:
        b = json.loads((root / "book.json").read_text())
    except (OSError, ValueError):
        raise ValueError(f"{slug}: no readable book.json in {root}") from None
    m = re.match(r"\d+", slug)
    return {"slug": slug, "short": slug.split("-", 1)[-1], "number": int(m.group()) if m else len(slug),
            "title": re.sub(r"^\d+\.\s*", "", b.get("title") or "").strip(), "author": (b.get("author") or "").strip(), "category": (b.get("category") or "").strip()}


def shelf(app: str) -> list[str]:
    """Every book folder that has a book.json."""
    return sorted(p.parent.name for p in Path(reels.rcfg(app)["stories"]).glob("*/book.json"))


def look_for(cfg: dict, info: dict) -> dict:
    """The look and colours a book is drawn in. The look goes by the book's number, so neighbours on the shelf differ; the colours are
    one of its category's, stepped once each time the looks come round, so the same look comes back in other colours. A remake matches."""
    looks, palettes = cfg["looks"], cfg["palettes"].get(info["category"])
    if not palettes:
        raise ValueError(f"{info['slug']}: the settings have no cover colours for category {info['category']!r}")
    return {**looks[info["number"] % len(looks)], **palettes[(info["number"] // len(looks)) % len(palettes)]}


def symbol_problem(symbol: str) -> str | None:
    """Why a symbol cannot go to the image model, in words; None when it can. The words on a cover are set by code, never drawn."""
    s = (symbol or "").strip()
    if not 3 <= len(s) <= 120:
        return "a symbol is one short phrase of 3 to 120 characters"
    if m := WORDS_IN_PICTURE.search(s):
        return f"the symbol asks for words in the picture ({m.group(0)!r}); the title is set by code"
    return None


def picture_prompt(cfg: dict, look: dict, symbol: str) -> str:
    return f"{look['style']} {cfg['frame']}".format(subject=symbol.strip().rstrip("."), palette=look["palette"], ground=look["ground"],
                                                 above=look["above"].format(sky=look["sky"]))


def symbols(cfg: dict) -> dict[str, dict]:
    """Every book's kept symbol: {book: {symbol, by, at}}. `by` is "model" or "owner"."""
    try:
        return json.loads((config.ROOT / cfg["dir"] / SYMBOLS).read_text())
    except FileNotFoundError:
        return {}


def keep_symbols(cfg: dict, new: dict[str, str], by: str) -> None:
    path = config.ROOT / cfg["dir"] / SYMBOLS
    path.parent.mkdir(parents=True, exist_ok=True)
    kept = {**symbols(cfg), **{slug: {"symbol": s.strip(), "by": by, "at": db.iso()} for slug, s in new.items()}}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(sorted(kept.items())), indent=1, ensure_ascii=False))
    tmp.replace(path)


def write_symbols(conn, app: str, slugs: list[str], *, mission_id: str | None = None) -> dict[str, str]:
    """A symbol for each of these books from the stored prompt, a shelf-full to a call, kept as they come. The model is given the title,
    author and category and the symbols already taken, and nothing of what the book says."""
    cfg = ccfg(app)
    name, out = config.prompt_name(app, cfg["prompt"]), {}
    for i in range(0, len(slugs), SYMBOLS_PER_CALL):
        part = slugs[i:i + SYMBOLS_PER_CALL]
        brief = {"books": [{"book": b["slug"], "title": b["title"], "author": b["author"], "category": b["category"]} for b in (book(app, s) for s in part)],
                 "taken": sorted({v["symbol"] for v in symbols(cfg).values()})}
        got = llm.call("worker", user_content=json.dumps(brief), prompt_name=name, schema=Symbols, app=app, mission_id=mission_id, label=name, conn=conn).parsed.symbols
        if sorted(s.book for s in got) != sorted(part):
            raise ValueError("the model's symbols are not for the books the brief asked for")
        new = {s.book: s.symbol.strip() for s in got}
        keep_symbols(cfg, new, "model")
        out.update(new)
    return out


# ---- measuring and setting words: ffmpeg does both, so fitting and drawing can never disagree --------------------------------

def _ffmpeg(args: list[str], what: str, quiet: bool = True) -> subprocess.CompletedProcess:
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", *(["-v", "error"] if quiet else []), *args], capture_output=True, timeout=180)
    except FileNotFoundError:
        raise RuntimeError("ffmpeg is not installed: the words on a cover are set with it") from None
    if r.returncode:
        raise RuntimeError(f"{what} failed: {r.stderr.decode(errors='replace').strip()[-400:]}")
    return r


def _opt(path) -> str:
    """A path as one filter option: quoted for the filter graph, a colon escaped for the filter's own option list."""
    s = str(path)
    if "'" in s:
        raise ValueError(f"a path with an apostrophe cannot be given to ffmpeg: {s}")
    return "'" + s.replace("\\", "\\\\").replace(":", "\\:") + "'"


@lru_cache(maxsize=4096)
def _ink(font: str, text: str) -> tuple[int, int, int]:
    """How `text` is drawn at size REF with its baseline at y: (how far right of x the ink starts, how wide it is, how far it rises above
    the baseline). Read from ffmpeg's bbox filter on a blank frame."""
    if not text.strip():
        return 0, 0, 0
    font_path = str(Path(font).expanduser())
    if not Path(font_path).is_file():
        raise ValueError(f"no typeface at {font} (apps/<app>.covers.yaml fonts)")
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "t.txt"
        f.write_text(text)
        draw = f"drawtext=fontfile={_opt(font_path)}:textfile={_opt(f)}:expansion=none:fontsize={REF}:fontcolor=white:x={REF}:y={2 * REF}:y_align=baseline"
        r = _ffmpeg(["-f", "lavfi", "-i", f"color=c=black:s={2 * REF + len(text) * REF}x{3 * REF}", "-vf", f"{draw},bbox", "-frames:v", "1", "-f", "null", "-"],
                    "measuring the words", quiet=False)
    found = re.findall(r"x1:(\d+) x2:(\d+) y1:(\d+) y2:\d+", r.stderr.decode(errors="replace"))
    if not found:
        raise RuntimeError(f"ffmpeg could not measure {text!r} in {font}")
    x1, x2, y1 = map(int, found[-1])
    return x1 - REF, x2 - x1 + 1, 2 * REF - y1


def _at(v: int, size: int) -> int:
    return math.ceil(v * size / REF)


def _cap(font: str, size: int) -> int:
    return _at(_ink(font, "H")[2], size)


def _rows(cfg: dict, size: int, n: int) -> dict:
    """The baselines of the label, of each of the title's `n` lines at `size`, and of the author."""
    w, t, f = cfg["words"], cfg["title"], cfg["fonts"]
    label = w["top"] + _cap(f["label"], cfg["label"]["size"])
    first = label + round(size * t["gap_above"]) + _cap(f["title"], size)
    title = [first + i * round(size * t["line_height"]) for i in range(n)]
    return {"label": label, "title": title, "author": title[-1] + round(size * t["gap_below"]) + _cap(f["author"], cfg["author"]["size"])}


def _wrap(words: list[str], width, room: int) -> list[str] | None:
    """The words on as few lines as hold them, broken only between words and never after a number, and of those ways the one whose
    longest line is shortest, so no line is left much longer than the rest; None when one word alone is wider than the room."""
    need, cur = 1, ""
    for word in words:  # how few lines hold them: fill each line in turn
        if width(word) > room:
            return None
        trial = f"{cur} {word}".strip()
        if cur and width(trial) > room:
            need, cur = need + 1, word
        else:
            cur = trial

    def ways(i: int, k: int):
        if k == 1:
            yield [" ".join(words[i:])]
            return
        for j in range(i + 1, len(words) - k + 2):
            for rest in ways(j, k - 1):
                yield [" ".join(words[i:j]), *rest]
    fits = [w for w in ways(0, need) if all(width(line) <= room for line in w)]
    whole = [w for w in fits if not any(line.split()[-1].isdigit() for line in w[:-1])]  # a number stays with the word after it: "5 AM", "7 Habits"
    return min(whole or fits, key=lambda w: max(width(line) for line in w))


def _stub(lines: list[str]) -> bool:
    """A line of its own for one tiny word ("The" above the rest of a title), or a line that ends on a number, reads as a mistake."""
    return len(lines) > 1 and (any(" " not in line and len(line) <= 3 for line in lines) or any(line.split()[-1].isdigit() for line in lines[:-1]))


def fit(cfg: dict, title: str) -> tuple[int, list[str]]:
    """The largest size in the settings at which the title fits the width between the margins, the line limit and the height above the
    picture's subject, and its lines there. A smaller size is taken when the larger ones leave one tiny word on a line of its own."""
    words = title.split()
    if not words:
        raise ValueError("the book has no title")
    room, font, t, ok = cfg["canvas"]["width"] - 2 * cfg["words"]["side"], cfg["fonts"]["title"], cfg["title"], []
    for size in sorted(t["sizes"], reverse=True):
        lines = _wrap(words, lambda s: _at(_ink(font, s)[1], size), room)
        if lines and len(lines) <= t["max_lines"] and _rows(cfg, size, len(lines))["author"] <= cfg["words"]["end"]:
            if not _stub(lines):
                return size, lines
            ok.append((size, lines))
    if not ok:
        raise ValueError(f"the title does not fit the cover at any size in the settings: {title}")
    return ok[0]


def _luminance(rgb) -> float:
    return sum(k * (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) for k, c in zip((0.2126, 0.7152, 0.0722), (v / 255 for v in rgb)))


def _contrast(a, b) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def read_ink(cfg: dict, art: Path, bottom: int | None = None) -> dict:
    """Which ink reads better on the picture in the band the words sit in, the contrast it gets there, and how much that band varies
    (0 to 255). The band runs edge to edge, from just above the label to `bottom` (the lowest the words may go when not given): a roof
    or a branch that comes in beside the words spoils a cover as surely as one behind them."""
    cw, ch, w = cfg["canvas"]["width"], cfg["canvas"]["height"], cfg["words"]
    k = f"ih/{ch}"  # the picture fills the canvas height, its sides cut to the canvas shape
    top = w["top"] - 20
    area = f"crop=w='ih*{cw}/{ch}':h='{(bottom or w['end']) + 20 - top}*{k}':x='(iw-ih*{cw}/{ch})/2':y='{top}*{k}'"
    raw = _ffmpeg(["-i", str(art), "-vf", f"{area},scale=16:12:flags=area", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], "reading the picture").stdout
    cells = [tuple(raw[i:i + 3]) for i in range(0, len(raw) - 2, 3)]
    if len(cells) != 192:
        raise RuntimeError(f"could not read the picture where the words go: {art}")
    mean = tuple(sum(c[j] for c in cells) / len(cells) for j in range(3))
    luma = [0.299 * r + 0.587 * g + 0.114 * b for r, g, b in cells]
    ink = max(cfg["ink"].values(), key=lambda h: _contrast(bytes.fromhex(h), mean))
    return {"ink": ink, "contrast": round(_contrast(bytes.fromhex(ink), mean), 2), "spread": round(max(luma) - min(luma))}


def compose(cfg: dict, art: Path, out: Path, *, label: str, lines: list[str], size: int, author: str, plain: bool = False) -> dict:
    """The cover (the canvas shape) and its centred 3:4 crop from a text-free picture: the picture fills the canvas, each line is set on its
    own baseline. Returns the two paths, the ink used and any notes for the person who approves it. `plain` says the look has nothing but
    background around its subject, so anything just under the crop is the subject cut off, and is noted."""
    cw, ch, f, side = cfg["canvas"]["width"], cfg["canvas"]["height"], cfg["fonts"], cfg["words"]["side"]
    rows = _rows(cfg, size, len(lines))
    seen = read_ink(cfg, art, bottom=(rows["author"] if author else rows["title"][-1]) + cfg["author"]["size"])
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        def words(i: int, text: str, font: str, px: int, y: int, opacity: float = 1.0, x: int = side) -> str:
            p = Path(tmp) / f"{i}.txt"
            p.write_text(text)
            font_path = str(Path(font).expanduser())
            return (f"drawtext=fontfile={_opt(font_path)}:textfile={_opt(p)}:expansion=none:fontsize={px}:fontcolor=0x{seen['ink']}@{opacity}:"
                    f"x={x}:y={y}:y_align=baseline")
        chain = [f"crop=w='ih*{cw}/{ch}':h=ih,scale={cw}:{ch}:flags=lanczos"]
        if label:
            chain.append(words(0, " ".join(label.upper()), f["label"], cfg["label"]["size"], rows["label"], cfg["label"]["opacity"]))  # open spacing
        chain += [words(i + 1, line, f["title"], size, y, x=side - _at(_ink(f["title"], line)[0], size)) for i, (line, y) in enumerate(zip(lines, rows["title"]))]
        if author:
            chain.append(words(len(lines) + 1, author, f["author"], cfg["author"]["size"], rows["author"], cfg["author"]["opacity"]))
        _ffmpeg(["-y", "-i", str(art), "-vf", ",".join(chain), "-frames:v", "1", str(out)], "setting the words")
    crop, h = out.with_name(f"{out.stem}-3x4.png"), cfg["crop"]["height"]
    _ffmpeg(["-y", "-i", str(out), "-vf", f"crop={cw}:{h}:0:{(ch - h) // 2}", "-frames:v", "1", str(crop)], "cutting the 3:4 crop")
    notes = [f"the title may be hard to read on this picture (contrast {seen['contrast']})"] if seen["contrast"] < cfg["min_contrast"] else []
    notes += ["something in the picture comes into the band the words sit in"] if seen["spread"] > cfg["quiet"] else []
    if plain:
        under = _ffmpeg(["-i", str(out), "-vf", f"crop={cw}:60:0:{(ch + h) // 2},scale=16:1:flags=area,format=gray", "-frames:v", "1", "-f", "rawvideo", "-"],
                        "reading the picture under the crop").stdout
        notes += ["the 3:4 crop cuts the bottom of the subject"] if under and max(under) - min(under) > cfg["quiet"] else []
    return {"cover": str(out), "crop_3x4": str(crop), "ink": seen["ink"], "notes": notes}


def sheet(paths: list[str], out: Path, cols: int = 5, cell: tuple[int, int] = (306, 544), gap: int = 12, ground: str = "0x121212") -> Path:
    """Many covers on one picture, for the person who approves them."""
    if not paths:
        raise ValueError("no covers to put on a sheet")
    w, h = cell[0] + 2 * gap, cell[1] + 2 * gap
    one = f"scale={cell[0]}:{cell[1]}:flags=lanczos,pad={w}:{h}:{gap}:{gap}:color={ground}"
    if len(paths) == 1:
        graph = f"[0:v]{one}"
    else:
        cells = ";".join(f"[{i}:v]{one}[c{i}]" for i in range(len(paths)))
        layout = "|".join(f"{(i % cols) * w}_{(i // cols) * h}" for i in range(len(paths)))
        graph = f"{cells};{''.join(f'[c{i}]' for i in range(len(paths)))}xstack=inputs={len(paths)}:layout={layout}:fill={ground}"
    out.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg(["-y", *[a for p in paths for a in ("-i", str(p))], "-filter_complex", graph, "-frames:v", "1", str(out)], "building the sheet")
    return out


# ---- making covers ---------------------------------------------------------------------------------------------------------

def _next(folder: Path, short: str) -> int:
    taken = [int(m.group(1)) for p in folder.glob(f"{short}-cover-*") if (m := re.search(r"-v(\d+)", p.name))]
    return max(taken, default=0) + 1


def make(conn, app: str, slug: str, *, symbol: str | None = None, art: Path | None = None, mission_id: str | None = None, dry_run: bool = False,
         client=None) -> dict:
    """One cover for one book, as the next version in its folder: its symbol drawn in its look, then the words. `symbol` replaces the
    kept one (and is kept as the owner's). With `art`, the words are set on that finished picture and nothing is bought. With `dry_run`,
    nothing is called, kept or written: the title is fitted, the cap is checked and cost_usd is the worst case."""
    cfg, info = ccfg(app), book(app, slug)
    size, lines = fit(cfg, info["title"])  # first: a title that cannot be set stops here, before any money is spent
    folder = config.ROOT / cfg["dir"] / slug
    n = _next(folder, info["short"])
    cover, kept = folder / f"{info['short']}-cover-v{n}.png", folder / f"{info['short']}-cover-art-v{n}.png"
    base = {"book": slug, "version": n, "title_size": size, "title_lines": lines}
    if art is not None:
        if not Path(art).is_file():
            raise ValueError(f"{slug}: no picture at {art}")
        source, base = Path(art), {**base, "look": None, "symbol": None, "prompt": None, "model": None, "cost_usd": 0.0}
    else:
        look = look_for(cfg, info)
        symbol = symbol or (symbols(cfg).get(slug) or {}).get("symbol")
        if symbol is None and not dry_run:
            raise ValueError(f"{slug}: no symbol yet (`cc covers symbols {slug} --yes` writes one, or give --symbol)")
        if symbol is not None and (why := symbol_problem(symbol)):
            raise ValueError(f"{slug}: {why}")
        prompt, ask = picture_prompt(cfg, look, symbol or UNWRITTEN), {**(reels.rcfg(app).get("pictures") or {}), **(cfg.get("picture") or {})}
        drawn = images.generate(conn, prompt, kept, mission_id=mission_id, max_usd=cfg["max_usd_per_picture"], size=ask.get("size"), quality=ask.get("quality"),
                                model=ask.get("model"), app=app, label=f"cover art: {slug}", dry_run=dry_run, client=client)
        source, base = kept, {**base, "look": look["name"], "symbol": symbol, "prompt": prompt, "model": drawn["model"], "cost_usd": drawn["cost_usd"]}
    if dry_run:
        return {**base, "would_write": str(cover)}
    if base["symbol"] and (symbols(cfg).get(slug) or {}).get("symbol") != base["symbol"]:
        keep_symbols(cfg, {slug: base["symbol"]}, "owner")
    record = {**base, **compose(cfg, source, cover, label=info["category"], lines=lines, size=size, author=info["author"], plain=bool(base["look"]) and look.get("plain", False)), "art": str(source), "made_at": db.iso()}
    cover.with_suffix(".json").write_text(json.dumps(record, indent=1))
    return record


def batch(conn, app: str, slugs: list[str], *, dry_run: bool = False, client=None) -> list[dict]:
    """A cover for each book. Symbols still missing are written by the model first (never in a rehearsal). A book that fails says why
    and the rest go on; the stop switch, the cap and a refused model stop the whole batch."""
    if not dry_run and (need := [s for s in slugs if s not in symbols(ccfg(app)) and (Path(reels.rcfg(app)["stories"]) / s / "book.json").is_file()]):
        write_symbols(conn, app, need)
    out = []
    for slug in slugs:
        try:
            out.append(make(conn, app, slug, dry_run=dry_run, client=client))
        except (ValueError, RuntimeError, OSError) as e:
            out.append({"book": slug, "error": str(e)})
    return out
