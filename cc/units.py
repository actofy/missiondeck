"""Units: the smallest parts a reel is made of. Each unit is one function with a contract:

  reads       the data it needs (by type), and `uses`: data it reads when there
  makes       the one thing it makes. An item type (scene, visual, voice, clip) means it works on one item: a flow repeats it for each
  params      its settings, a pydantic model (fields, defaults and limits are the builder's form)
  capability  what it asks a model for (text, vision, image, speech: cc/adapters.py), or None for code; the step picks who answers
  prompt      the named prompt it sends (Langfuse first)

A unit never names a vendor, a card or a job: it gets a `Call` (its inputs, params, a folder, and `ask` for its one model call) and returns
plain data. So every unit runs the same way in a card, in a try on its own, and in a rehearsal of a whole flow for $0 (cc/flows.py).

The data a reel passes along:
  brief    what the card is about: book, chapter, hook, angle, channels (the first input)
  source   the shape of the market reels the card came from
  script   one reel as text: hook, scenes, captions per channel
  scenes   the script's scenes, one item each        visuals  one picture or film moment per scene
  voices   one narration per scene                   clips    one finished scene: its picture or film moment, words and voice
  video    the 1080x1920 reel, the book's poster first
  checked  passed, or held with the reasons

A new unit is one `register(Unit(...))` call; `cc/flows.py` checks it against the others before any flow uses it."""
import json
import re
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cc import adapters, card_brief, checks, config, missions, reels

SCRIPT_PROMPT = "reel-still"
TOPIC_PROMPT = "reel-topic"  # the same writer for a reel with no book: a subject of its own, every picture and line new  # prompt keys: each workspace names its own prompt for them (config.prompt_name)
JUDGE_PROMPT = "reel-judge"
DEFAULT_STYLE = "Cinematic painted illustration, rich light, vertical composition. No text, no letters, no logos, no real people's faces."
FONTS = ("/System/Library/Fonts/Supplemental/Arial Bold.ttf",            # macOS
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",         # Debian/Ubuntu (the container image installs fonts-dejavu-core)
         "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf")       # Fedora
FPS = 30
FIT = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
AUDIO = ["-c:a", "aac", "-ar", "44100", "-ac", "2"]
VIDEO = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS)]

TYPES = {"brief": "the card's brief: book, chapter, hook, angle, channels", "source": "the source reels' shape (opening, beats, proof, ask)",
         "script": "one reel as text: hook, scenes, captions per channel", "scenes": "the script's scenes in order",
         "visuals": "one picture or film moment per scene", "voices": "one narration per scene",
         "clips": "one finished scene per scene: picture or film, words, voice", "video": "the 1080x1920 reel, the book's poster first",
         "checked": "passed, or held with the reasons",
         "scene": "one scene: words on screen, narration, picture description", "visual": "one picture or film moment", "voice": "one narration",
         "clip": "one finished scene clip"}
ITEM = {"scenes": "scene", "visuals": "visual", "voices": "voice", "clips": "clip"}  # a list type and the item it holds
LIST = {v: k for k, v in ITEM.items()}


# ---- the contract ------------------------------------------------------------------------------------------------------

class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoParams(Params):
    pass


@dataclass
class Call:
    """One run of a unit: what it reads (by type), its params, its own folder, and the step's model for `ask`."""
    unit: "Unit"
    rt: adapters.Rt
    params: dict
    inp: dict
    key: str                    # unique to the card, reel, step, item and candidate: a paid call is made once per key
    work: Path
    model: dict | None = None   # {provider, model} the step chose
    index: int = 0              # the item's place, and how many there are, when a step repeats for each item
    count: int = 1
    variant: int = 0            # the candidate's number when a step makes several for a judge

    def ask(self, stand_in: Callable[[], Any] | None = None, **request) -> Any:
        return adapters.ask(self.rt, self.unit.capability, self.model, self.key, stand_in=stand_in, **request)


@dataclass(frozen=True)
class Unit:
    name: str
    label: str
    what: str
    reads: tuple[str, ...]
    makes: str
    run: Callable[[Call], Any]
    params: type[Params] = NoParams
    uses: tuple[str, ...] = ()
    capability: str | None = None
    prompt: str | None = None
    judge: str | None = None    # the unit that picks the best of several candidates (a step may ask for 2 to 4)
    hidden: bool = False        # the runner calls it (the judge); a flow does not place it

    @property
    def per(self) -> str:
        return "item" if self.makes in LIST else "reel"

    def contract(self, app: str) -> dict:
        schema = self.params.model_json_schema()
        return {"name": self.name, "label": self.label, "what": self.what, "reads": list(self.reads), "uses": list(self.uses), "makes": self.makes,
                "per": self.per, "capability": self.capability, "choices": adapters.choices(self.capability) if self.capability else [],
                "prompt": prompt_of(app, self.prompt), "judge": self.judge, "params": schema.get("properties") or {},
                "defaults": self.params().model_dump()}


def prompt_of(app: str, key: str | None) -> str | None:
    """The workspace's prompt name for a unit's prompt key (None for a unit that sends no prompt)."""
    return config.prompt_name(app, key) if key else None


UNITS: dict[str, Unit] = {}


def register(u: Unit) -> Unit:
    """Add a unit. Its contract is checked here, so a bad unit fails at import, not inside a card."""
    if u.name in UNITS:
        raise ValueError(f"unit {u.name} is registered twice")
    if not u.hidden:
        if bad := [t for t in (*u.reads, *u.uses, u.makes) if t not in TYPES]:
            raise ValueError(f"unit {u.name}: unknown data {bad}; add it to TYPES first")
    if u.capability and u.capability not in adapters.CAPABILITIES:
        raise ValueError(f"unit {u.name}: unknown capability {u.capability}")
    if u.prompt and u.capability not in ("text", "vision"):
        raise ValueError(f"unit {u.name}: only a text or vision unit sends a prompt")
    UNITS[u.name] = u
    return u


# ---- shared helpers ----------------------------------------------------------------------------------------------------

def font() -> str:
    """The bold font the words on screen are drawn in: CC_FONT when set, else the first of FONTS this machine (or container) has."""
    found = next((f for f in (os.environ.get("CC_FONT"), *FONTS) if f and Path(f).is_file()), None)
    if found is None:
        raise RuntimeError("No bold font for the words on screen: set CC_FONT to a .ttf file.")
    return found


def ffmpeg(cmd: list[str]) -> None:
    reels._run(cmd)


def book(app: str, slug: str) -> tuple[dict, dict]:
    cfg = reels.rcfg(app)
    try:
        return cfg, reels.book_info(cfg, slug)
    except (ValueError, OSError, KeyError) as e:  # no poster or film on the drive: say so, not "max() iterable argument is empty"
        raise ValueError(f"The book {slug} has no poster or film at {Path(cfg['stories']) / slug}. Mount the books drive "
                         "(in the container sandbox: sandbox.sh up --drive) or pick another book.") from e


def title_of(app: str, brief: dict) -> str:
    if not brief.get("book"):  # a reel with no book is about its own subject
        return str(brief.get("topic") or "a subject of its own")
    try:
        return reels.book_title(book(app, brief["book"])[1])
    except Exception:  # a try with a book this workspace does not have: its slug reads well enough in a prompt
        return str(brief.get("book") or "the book")


def narration(spec: dict) -> str:
    return " ".join(s["narration"].strip() for s in spec.get("scenes") or [] if s.get("narration", "").strip())


def wrap(text: str, width: int = 24, most: int = 4) -> str:
    """The words drawn on a scene, wrapped near `width` characters a line, at most `most` lines."""
    lines, line = [], ""
    for w in text.split():
        if line and len(line) + 1 + len(w) > width:
            lines.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    if line:
        lines.append(line)
    return "\n".join(lines[:most])


def seconds(path: str | Path) -> float:
    return round(float(checks.probe(path).get("duration") or 0.0), 3)


# ---- decode_source ----------------------------------------------------------------------------------------------------

DNA_KEYS = ("opening", "on_screen", "visual", "hook_type", "format", "beats", "proof", "ask", "ask_type", "why")


class DecodeP(Params):
    examples: int = Field(3, ge=1, le=5, description="How many decoded market reels the writer sees")


def source_reels(conn, app: str, source: dict, hook: str | None, n: int) -> dict:
    """The decoded market reels behind a card: those of its Market pattern, the one market reel it names, or else the most viewed decoded reels
    with its hook type. {pattern, examples, basis}."""
    ref, pattern, rows, basis = (source or {}).get("reference") or "", None, [], "none"
    cols = "id, platform, url, title, views, length_s, dna"
    if ref and (p := conn.execute("SELECT id, template, hook_type, format, why FROM market_pattern WHERE id=? AND app=?", (ref, app)).fetchone()):
        pattern = dict(p)
        rows = conn.execute(f"SELECT {cols} FROM market_item WHERE app=? AND pattern_id=? AND dna IS NOT NULL ORDER BY views DESC LIMIT ?", (app, ref, n)).fetchall()
        basis = "the card's market pattern"
    elif ref.startswith("mi_"):
        rows = conn.execute(f"SELECT {cols} FROM market_item WHERE app=? AND id=? AND dna IS NOT NULL", (app, ref)).fetchall()
        basis = "the market reel the card names"
    if not rows and hook:
        rows = conn.execute(f"SELECT {cols} FROM market_item WHERE app=? AND dna IS NOT NULL AND json_extract(dna,'$.hook_type')=? ORDER BY views DESC LIMIT ?",
                            (app, hook, n)).fetchall()
        basis = f"the most viewed decoded reels with a {hook} hook" if rows else basis
    examples = []
    for r in rows:
        dna = json.loads(r["dna"] or "{}")
        examples.append({"item": r["id"], "platform": r["platform"], "url": r["url"], "views": r["views"], "length_s": r["length_s"],
                         **{k: dna.get(k) for k in DNA_KEYS}})
    return {"pattern": pattern, "examples": examples, "basis": basis}


def _decode(c: Call) -> dict:
    brief = c.inp["brief"]
    task = card_brief.stored(c.rt.conn, c.rt.app, c.rt.mission_id) if c.rt.mission_id else None
    source = (task or {}).get("source") or {"reference": brief.get("reference") or ""}
    out = source_reels(c.rt.conn, c.rt.app, source, brief.get("hook"), c.params["examples"])
    if not out["examples"]:
        out["note"] = "No decoded market reel matched, so the script is written from the brief alone."
    return out


# ---- write_script -----------------------------------------------------------------------------------------------------

class Scene(BaseModel):
    on_screen: str      # the words drawn on the picture: short
    narration: str      # what the voice says over it
    image_prompt: str   # what the picture shows (no words in the picture)


class ScriptReel(BaseModel):
    book: str | None = None     # None: a reel with no book (its own subject)
    chapter: int | None = None
    theme: str
    hook_text: str
    scenes: list[Scene]
    posts: list[reels.Post]
    tags: reels.Tags


class ScriptBatch(BaseModel):
    reels: list[ScriptReel]


class ScriptP(Params):
    scenes: int = Field(5, ge=3, le=8, description="Scenes in the reel")


def writer_brief(conn, app: str, brief: dict, scenes: int, source: dict | None) -> dict:
    """What the writer is given: the brief, the book's chapters (or, with no book, the subject), the source reels' shape, the claims it may make
    and the owner's rules."""
    if brief.get("book"):
        cfg, info = book(app, brief["book"])
        chapters = {c: t for c, t in info["chapters"].items() if not brief.get("chapter") or c == brief["chapter"]} or info["chapters"]
        about = {"book": {"slug": info["slug"], "title": reels.book_title(info), "theme": info["theme"], "chapters": chapters}}
    else:
        cfg, about = reels.rcfg(app), {"book": None, "topic": brief.get("topic") or ""}
    out = {"day": brief.get("day") or 1, "count": 1, "reel": {"n": (brief.get("reel") or 0) + 1, "of": brief.get("of") or 1}, "scenes": scenes, **about,
           "angle": brief.get("angle") or "", "hook_type": brief.get("hook"), "theme": brief.get("theme"), "channels": brief.get("channels") or [],
           "allowed_claims": cfg["allowed_claims"] + checks.facts_allowed(conn, app), "ai_line": cfg["ai_line"], "banned": cfg["banned"],
           "lessons": missions.lessons(conn, app, 8)}
    if source and source.get("examples"):
        out["source"] = {"basis": source["basis"], "pattern": (source.get("pattern") or {}).get("template"),
                         "examples": [{k: e.get(k) for k in ("opening", "on_screen", "visual", "hook_type", "beats", "proof", "ask")} for e in source["examples"]]}
    if words := reels.active_rules(conn, app, "words"):
        out["owner_rules"] = [{"n": r["n"], "text": r["text"]} for r in words]
    return out


def check_script(r: ScriptReel, brief: dict, chapters: dict, scenes: int) -> None:
    """Code disposes: a script outside the brief is refused in plain words, before anything is bought for it."""
    if (r.book or None) != (brief.get("book") or None):
        raise ValueError(f"the writer named another book: {r.book}" if brief.get("book") else f"this reel has no book, but the writer named one: {r.book}")
    if brief.get("book") and r.chapter not in chapters:
        raise ValueError(f"the writer named a chapter the book does not have: {r.chapter}")
    if not 3 <= len(r.scenes) <= scenes:
        raise ValueError(f"a reel needs 3 to {scenes} scenes, the writer gave {len(r.scenes)}")
    if missing := [c for c in brief.get("channels") or [] if c not in {p.channel for p in r.posts}]:
        raise ValueError(f"reel has no caption for {', '.join(missing)}")
    if any(not s.narration.strip() or not s.image_prompt.strip() or not s.on_screen.strip() for s in r.scenes):
        raise ValueError("every scene needs words on screen, narration and a picture description")
    if len(r.hook_text) > 120:
        raise ValueError("the hook is longer than 120 characters")
    if blank := next((t for t in [r.hook_text, *(x for sc in r.scenes for x in (sc.on_screen, sc.narration)), *(x.caption for x in r.posts)]
                      if re.search(r"\{[^{}]*\}", t)), None):
        raise ValueError(f"a pattern's blank was left unfilled: {blank[:80]!r}")


def _script_stand_in(brief: dict, cfg: dict, info: dict | None, n: int) -> ScriptBatch:
    """A rehearsal script: the right shape, the brief's book (or none), chapter and channels, plain words. Never shown as a real script."""
    chapter = None if info is None else brief.get("chapter") if brief.get("chapter") in info["chapters"] else next(iter(info["chapters"]))
    title, angle = reels.book_title(info) if info else (brief.get("topic") or "A reel of our own"), (brief.get("angle") or "one quiet choice changes everything").strip()
    scenes = [Scene(on_screen=f"Part {i} of {n}", narration=f"Rehearsal line {i}. {angle}"[:160],
                    image_prompt=f"Scene {i} of chapter {chapter} of {title}" if info else f"Scene {i} of a reel about {title}") for i in range(1, n + 1)]
    posts = [reels.Post(channel=c, caption=f"{angle[:90]} {cfg['ai_line']}", title=title[:60] if c == "youtube" else "") for c in brief.get("channels") or []]
    return ScriptBatch(reels=[ScriptReel(book=brief.get("book") or None, chapter=chapter, theme=brief.get("theme") or (info or {}).get("theme") or "drama",
                                         hook_text=angle[:100], scenes=scenes, posts=posts,
                                         tags=reels.Tags(hook_type=brief.get("hook") or "curiosity", pacing="medium", topic=title[:40], length_s=n * 4))])


def script_claims(conn, app: str, r: ScriptReel, cfg: dict, work: Path) -> list[str]:
    """The claims scan over every line the script will say or show, run while it is still text: a flagged word costs a rewrite, not the
    pictures and the voice bought for a reel the check would then refuse."""
    texts = [r.hook_text, *(x.on_screen for x in r.scenes), " ".join(x.narration for x in r.scenes), *(p.caption for p in r.posts), *(p.title for p in r.posts if p.title)]
    return checks.claims_ok(texts, cfg["allowed_claims"] + checks.facts_allowed(conn, app), cfg["claims_scan"], work)


def _script(c: Call) -> dict:
    rt, brief, n = c.rt, c.inp["brief"], c.params["scenes"]
    cfg, info = book(rt.app, brief["book"]) if brief.get("book") else (reels.rcfg(rt.app), None)
    payload = writer_brief(rt.conn, rt.app, brief, n, c.inp.get("source"))
    if rt.mission_id and (task := card_brief.stored(rt.conn, rt.app, rt.mission_id)) and task["source"]["area"]:
        payload["task_brief"] = card_brief.writer_context(task)
    prompt = prompt_of(rt.app, SCRIPT_PROMPT if info else TOPIC_PROMPT)
    for attempt in (1, 2):  # one rewrite when the claims scan flags a line: the writer is told which and why
        got = c.ask(stand_in=lambda: _script_stand_in(brief, cfg, info, n), prompt=prompt, payload=payload, schema=ScriptBatch,
                    label="reel script" if attempt == 1 else "reel script, rewritten")
        batch = got if isinstance(got, ScriptBatch) else ScriptBatch.model_validate(got)
        if not batch.reels:
            raise ValueError("the writer returned no reel")
        r = batch.reels[0]
        r.scenes = r.scenes[:n]
        check_script(r, brief, info["chapters"] if info else {}, n)
        reels._dress(cfg, r, info, reels.posting_id(getattr(c, "key", None)))
        flagged = script_claims(rt.conn, rt.app, r, cfg, c.work / "claims") if rt.mode == "live" else []
        if not flagged:
            break
        payload = {**payload, "rejected": {"why": "The claims scan refused these lines. Rewrite them without the flagged word, even where it is used in another sense.",
                                           "lines": flagged}}
    else:
        raise ValueError("the script was flagged by the claims scan twice: " + "; ".join(flagged)[:300])
    return {"book": r.book, "chapter": r.chapter, "format": "still", "theme": r.theme, "hook_text": r.hook_text,
            "on_screen_lines": [x.on_screen for x in r.scenes], "scenes": [x.model_dump() for x in r.scenes], "posts": [p.model_dump() for p in r.posts],
            "tags": {**r.tags.model_dump(), "format": "still"}}


# ---- split_scenes -----------------------------------------------------------------------------------------------------

def _split(c: Call) -> list[dict]:
    return [{"n": i, **s} for i, s in enumerate(c.inp["script"]["scenes"], 1)]


# ---- draw_picture, judge_picture ----------------------------------------------------------------------------------------

class PictureP(Params):
    quality: Literal["low", "medium", "high"] = Field("low", description="Picture quality (higher costs more)")
    size: Literal["1024x1536", "1024x1024"] = Field("1024x1536", description="Picture size; 1024x1536 is vertical")
    style: str = Field(DEFAULT_STYLE, min_length=10, max_length=400, description="Added to every picture description")


def picture_prompt(scene: dict, book_title: str | None, style: str) -> str:
    """The picture's description, the reel's subject and the style. `book_title` None: a reel with no book."""
    about = f"a reel about the book {book_title}" if book_title else "a short vertical reel"
    return f"{scene['image_prompt'].strip()} A scene for {about}. {style}"


def _picture(c: Call) -> dict:
    brief, scene, p = c.inp["brief"], c.inp["scene"], c.params
    prompt = picture_prompt(scene, title_of(c.rt.app, brief) if brief.get("book") else None, p["style"])
    out = c.work / f"picture-{c.variant + 1}.png"
    r = c.ask(prompt=prompt, out=str(out), size=p["size"], quality=p["quality"], label=f"picture, scene {scene.get('n', c.index + 1)}",
              seed=c.index + c.variant)
    return {"kind": "picture", "path": r["path"], "prompt": prompt}


class Pick(BaseModel):
    pick: int                              # the chosen candidate, counted from 0
    why: str = ""
    scores: list[float] = Field(default_factory=list)


def _judge(c: Call) -> dict:
    shots = c.inp["candidates"]
    payload = {"book": title_of(c.rt.app, c.inp["brief"]), "scene": c.inp["scene"], "candidates": len(shots),
               "ask": "Pick the picture that best shows this scene for a vertical reel: clear subject, no letters, strong light. Answer its number from 0."}
    got = c.ask(stand_in=lambda: Pick(pick=0, why="rehearsal: the first candidate"), prompt=prompt_of(c.rt.app, JUDGE_PROMPT), payload=payload,
                pictures=[s["path"] for s in shots], schema=Pick, label="pick the best picture")
    r = got if isinstance(got, Pick) else Pick.model_validate(got)
    if not 0 <= r.pick < len(shots):
        raise ValueError(f"the judge picked {r.pick}, which is not one of the {len(shots)} candidates")
    return r.model_dump()


# ---- pick_moment ------------------------------------------------------------------------------------------------------

class MomentP(Params):
    start_at: float = Field(0.2, ge=0.0, le=0.8, description="Where in the chapter film the first moment is taken (share of its length)")


def film_moments(info: dict, chapter: int, n: int, start_at: float, files=reels.clean_files) -> list[dict]:
    """n moments of the chapter's film, spread evenly from `start_at` of the way through it to near its end (never its first seconds)."""
    f = files(info, chapter)
    step = (0.85 - start_at) / max(n - 1, 1)
    return [{"kind": "film", "path": str(f["film"]), "at": reels._moment(f, start_at + k * step, 6.0)} for k in range(n)]


def _moment(c: Call) -> dict:
    script = c.inp["script"]
    _, info = book(c.rt.app, script["book"])
    return film_moments(info, script["chapter"], c.count, c.params["start_at"])[c.index]


# ---- speak ------------------------------------------------------------------------------------------------------------

class SpeakP(Params):
    voice_id: str = Field(adapters.DEFAULT_VOICE, pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", description="Cartesia voice id")


def _speak(c: Call) -> dict:
    scene = c.inp["scene"]
    text = (scene.get("narration") or "").strip()
    if not text:
        raise ValueError(f"scene {scene.get('n', c.index + 1)} has no narration to say")
    r = c.ask(text=text, out=str(c.work / "voice.mp3"), voice=c.params["voice_id"], label=f"narration, scene {scene.get('n', c.index + 1)}")
    return {"path": r["path"], "seconds": seconds(r["path"]), "text": text}


# ---- render_clip ------------------------------------------------------------------------------------------------------

class ClipP(Params):
    words_on_screen: bool = Field(True, description="Draw the scene's words on it")
    pad_s: float = Field(0.4, ge=0.0, le=1.5, description="Seconds held after the narration ends")
    min_s: float = Field(2.0, ge=1.0, le=6.0, description="Shortest a scene may be")


def clip_command(scene: dict, visual: dict, voice: dict | None, p: dict, work: Path) -> tuple[list[str], float]:
    """One scene to one clip with its own sound: the picture with a slow push-in (or the film moment, its last frame held if it runs out), the
    words read from a file (nothing in them can break the filter), the voice under it or silence. Every clip has the same size, rate and sound
    format, so the stitch joins them without surprises."""
    said = voice["seconds"] if voice else adapters.speech_seconds(scene.get("narration") or scene.get("on_screen") or "")
    dur = round(max(p["min_s"], said + p["pad_s"]), 3)
    frames = max(int(dur * FPS), 1)
    text = ""
    if p["words_on_screen"]:
        text = (f",drawtext=fontfile='{font()}':textfile='{work / 'words.txt'}':expansion=none:fontsize=64:fontcolor=white:line_spacing=12:"
                f"box=1:boxcolor=black@0.45:boxborderw=24:x=(w-text_w)/2:y=h*0.62")
    if visual["kind"] == "film":
        vin = ["-ss", f"{visual['at']:.3f}", "-t", f"{dur:.3f}", "-i", visual["path"]]
        vf = f"{FIT},fps={FPS},tpad=stop_mode=clone:stop_duration={dur:.3f}{text},format=yuv420p"
    else:
        vin = ["-i", visual["path"]]
        vf = (f"scale=1215:2160:force_original_aspect_ratio=increase,crop=1215:2160,zoompan=z='min(zoom+0.0008,1.12)':x='iw/2-(iw/zoom/2)':"
              f"y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps={FPS}{text},format=yuv420p")
    ain = ["-i", voice["path"]] if voice else ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
    return (["ffmpeg", "-y", "-v", "error", *vin, *ain, "-filter_complex",
             f"[0:v]{vf}[v];[1:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,apad[a]", "-map", "[v]", "-map", "[a]",
             "-t", f"{dur:.3f}", *VIDEO, *AUDIO, str(work / "clip.mp4")], dur)


def _clip(c: Call) -> dict:
    scene, visual, voice = c.inp["scene"], c.inp["visual"], c.inp.get("voice")
    cmd, dur = clip_command(scene, visual, voice, c.params, c.work)
    if c.params["words_on_screen"]:
        (c.work / "words.txt").write_text(wrap(scene.get("on_screen") or ""))
    ffmpeg(cmd)
    return {"path": str(c.work / "clip.mp4"), "seconds": dur, "voiced": bool(voice)}


# ---- stitch -----------------------------------------------------------------------------------------------------------

class StitchP(Params):
    poster_s: float = Field(1.2, ge=0.5, le=3.0, description="Seconds the book's poster opens the reel")
    min_s: int = Field(12, ge=5, le=60, description="Shortest reel that passes")
    max_s: int = Field(50, ge=10, le=180, description="Longest reel that passes")

    @model_validator(mode="after")
    def _range(self):
        if self.min_s >= self.max_s:
            raise ValueError("the shortest reel must be shorter than the longest")
        return self


def posters(rt: adapters.Rt, brief: dict, work: Path) -> tuple[str | None, str | None]:
    """The book's 9:16 and 3:4 posters. A rehearsal or try for a book this workspace does not have gets plain stand-ins; a card never does.
    A reel with no book has none: it opens on its first scene."""
    if not brief.get("book"):
        return None, None
    try:
        _, info = book(rt.app, brief["book"])
        return str(info["poster9"]), str(info["poster3"])
    except Exception:
        if rt.mode == "live":
            raise
    p9, p3 = work / "poster-9x16.png", work / "3x4" / "poster.png"
    adapters.rehearse_image(str(p9), "poster", size="1080x1920", seed=3)
    adapters.rehearse_image(str(p3), "poster", size="1080x1440", seed=3)
    return str(p9), str(p3)


def cover_command(reel: Path, out: Path) -> list[str]:
    """A reel with no book takes its cover (3:4) from its own first scene, half a second in, after the words are drawn."""
    return ["ffmpeg", "-y", "-v", "error", "-ss", "0.5", "-i", str(reel), "-frames:v", "1", "-vf", "crop=iw:iw*4/3", str(out)]


def stitch_commands(poster9: str, clips: list[dict], poster_s: float, work: Path) -> list[list[str]]:
    seg0 = work / "poster.mp4"
    return [["ffmpeg", "-y", "-v", "error", "-loop", "1", "-t", f"{poster_s:.3f}", "-i", poster9, "-f", "lavfi", "-t", f"{poster_s:.3f}",
             "-i", "anullsrc=r=44100:cl=stereo", "-vf", f"{FIT},fps={FPS},format=yuv420p", *VIDEO, *AUDIO, "-shortest", str(seg0)],
            ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(work / "clips.txt"), *VIDEO, *AUDIO, str(work / "reel.mp4")]]


def _stitch(c: Call) -> dict:
    clips, p = c.inp["clips"], c.params
    if not clips:
        raise ValueError("there are no scene clips to join")
    p9, p3 = posters(c.rt, c.inp["brief"], c.work)
    cmds = stitch_commands(p9 or "", clips, p["poster_s"], c.work)
    if p9:
        ffmpeg(cmds[0])
    (c.work / "clips.txt").write_text("".join(f"file '{f}'\n" for f in [*([c.work / "poster.mp4"] if p9 else []), *(x["path"] for x in clips)]))
    ffmpeg(cmds[1])
    final = c.work / "reel.mp4"
    if not p9 and final.is_file():  # no book: the cover is the reel's own first scene
        ffmpeg(cover_command(final, c.work / "cover-3x4.png"))
        p3 = str(c.work / "cover-3x4.png")
    why = checks.media_ok(final, p["min_s"], p["max_s"])
    return {"path": str(final), "length_s": seconds(final) if final.is_file() else None, "sha": checks.file_sha(final) if final.is_file() else None,
            "poster9": p9, "poster3": p3, "limits": [p["min_s"], p["max_s"]], "reasons": why}


# ---- check_reel -------------------------------------------------------------------------------------------------------

CHECK_NAMES = ["AI-disclosure line in every caption", "book poster as the first frame", "caption and title lengths",
               "claims scan over every line said or shown", "length inside the template's range", "not a re-upload"]
TOPIC_CHECK_NAMES = [("its own first scene as the first frame and the cover" if n == "book poster as the first frame" else n) for n in CHECK_NAMES]


def reel_reasons(conn, app: str, script: dict, video: dict, claims_dir: Path, asset_id: str | None = None) -> list[str]:
    """Why a reel may not go out (empty when it passes): its length, the poster first, every caption and title, every claim said or shown,
    and (in a card) that it is not a re-upload."""
    cfg = reels.rcfg(app)
    lo, hi = video.get("limits") or (StitchP().min_s, StitchP().max_s)
    why = checks.media_ok(video["path"], lo, hi)
    if script.get("book"):
        why += checks.poster_first_ok(video["path"], video["poster9"], video["poster3"])
    elif not (video.get("poster3") and Path(video["poster3"]).is_file()):  # no book: the cover cut from its first scene must exist
        why.append("the reel has no cover: its first scene could not be cut")
    for ch, text in reels.captions(script).items():
        why += checks.caption_ok(ch, text, reels.titles(script).get(ch), cfg["ai_line"], cfg["domains"], cfg["banned"])
    allowed = cfg["allowed_claims"] + checks.facts_allowed(conn, app)
    texts = [script["hook_text"], *script["on_screen_lines"], narration(script), *reels.captions(script).values(), *reels.titles(script).values()]
    why += checks.claims_ok(texts, allowed, cfg["claims_scan"], claims_dir)
    return why + (checks.not_reupload(conn, app, asset_id) if asset_id else [])


def _check(c: Call) -> dict:
    why = reel_reasons(c.rt.conn, c.rt.app, c.inp["script"], c.inp["video"], c.work / "claims")
    return {"passed": not why, "reasons": why}


# ---- the catalog ------------------------------------------------------------------------------------------------------

for _u in (
    Unit("decode_source", "Decode the source reel", "Reads how the market reels this card came from are built (opening, beats, proof, ask) from the "
         "Market tab's stored decode. No model call.", ("brief",), "source", _decode, DecodeP),
    Unit("write_script", "Write the film as text", "Writes one reel as a script: the hook, then scenes (words on screen, narration, a picture "
         "description) and a caption per channel. Code checks it against the brief before anything is bought for it.",
         ("brief",), "script", _script, ScriptP, uses=("source",), capability="text", prompt=SCRIPT_PROMPT),
    Unit("split_scenes", "Split into scenes", "Turns the script into its scenes, one item each, so the next steps can work scene by scene.",
         ("script",), "scenes", _split),
    Unit("draw_picture", "Draw the picture", "Draws one vertical picture for one scene from its description. Ask for 2 to 4 and a judge keeps the best.",
         ("scene", "brief"), "visual", _picture, PictureP, capability="image", judge="judge_picture"),
    Unit("pick_moment", "Pick a film moment", "Picks one moment of the book's own chapter film for one scene, spread through the chapter. No cost.",
         ("scene", "script"), "visual", _moment, MomentP),
    Unit("speak", "Say the narration", "Reads one scene's narration aloud.", ("scene",), "voice", _speak, SpeakP, capability="speech"),
    Unit("render_clip", "Render the scene", "Makes one scene's clip: its picture (slow push-in) or film moment, its words, its voice or silence. "
         "The scene lasts as long as its narration plus a pause.", ("scene", "visual"), "clip", _clip, ClipP, uses=("voice",)),
    Unit("stitch", "Join the reel", "Puts the book's poster first, then every scene clip in order: one 1080x1920 reel with sound.",
         ("clips", "brief"), "video", _stitch, StitchP),
    Unit("check_reel", "Check before booking", "Checks the length, the poster as the first frame, every caption and title, and every claim said or "
         "shown. A reel that fails is held with its reasons.", ("video", "script"), "checked", _check),
    Unit("judge_picture", "Pick the best picture", "Looks at a step's candidate pictures and picks the one that best shows the scene.",
         ("scene", "brief"), "pick", _judge, capability="vision", prompt=JUDGE_PROMPT, hidden=True),
):
    register(_u)
