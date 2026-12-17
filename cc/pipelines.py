"""Template families: templates that make the same kind of thing in different ways, read one brief, and can be swapped on a card.

The reels family has three built-in templates (film + text `reels.daily`, images + voice `reels.still`, film + voice `studio.reel`) and every
template the workspace builds from units (cc/recipes.py), keyed `recipe:<id>`. Every one of them reads a `ReelBrief`: the book, chapter, hook,
angle, channels and how many a day. A card's brief is read back from its own steps (`brief_of`), so a card made in the Market tab, by the planner
or by hand can move to another template of its family (`rebuild`): code builds the new card from the same brief through the target template's
own builder, and the owner gives a fresh yes, because the plan changed.

`STEP_IO` says what each step reads and writes, which provider does the work and which prompt it uses: the template view draws the flow from
it, and `step_io` lays one card's real inputs and outputs (its jobs, the reels they made, what each cost) over the same steps."""
import json
from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from cc import card_brief, db, flows, ledger, missions, recipes, reels, sources, templates, tplset, units
from cc.units import TYPES, UNITS
from cc.templates import Draft


class ReelBrief(BaseModel):
    """What a reel card is about, whichever recipe makes it. The first step of every reel template reads this."""
    model_config = ConfigDict(extra="forbid")
    book: str | None = Field(default=None, min_length=1, max_length=120)  # None: a reel of its own subject, with no book (Images + voice only)
    topic: str = Field(default="", max_length=300)             # with no book: what the reel is about (the writer picks one when empty)
    chapter: int | None = Field(default=None, ge=1, le=99)
    hook: str | None = Field(default=None, max_length=40)       # the hook type the writer aims for: tension, curiosity, ...
    angle: str = Field(default="", max_length=300)             # what the reel says, in a line
    format: str | None = Field(default=None, max_length=40)    # the film cut (text_hook, promo, glimpse, list, clip): film + text only
    theme: str | None = Field(default=None, max_length=40)
    channels: list[str] = Field(default_factory=list, max_length=8)
    per_day: int = Field(default=1, ge=1, le=4)
    days: int = Field(default=1, ge=1, le=14)
    post_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")  # the first day its posts may go out (the slate's own day); none: the next free slot


FIELDS = {"book": "Book", "chapter": "Chapter", "hook": "Hook type", "angle": "Angle", "format": "Film cut", "theme": "Theme",
          "channels": "Channels", "per_day": "Reels a day", "days": "Days", "post_from": "Posts from", "topic": "Subject (no book)"}


@dataclass(frozen=True)
class Member:
    key: str                                   # the template id, or `recipe:<id>` for a template built from units
    template: str
    recipe: str                                # "Images + voice"
    makes: str                                 # one line: what comes out
    media: tuple[str, ...]                     # what the reel is made of
    providers: tuple[tuple[str, str], ...]     # (work, who does it): ("Writing", "Anthropic Claude")
    uses: tuple[str, ...]                      # the brief fields this recipe reads; the rest are carried and kept
    draft: Callable[[ReelBrief, str, str], Draft]


@dataclass(frozen=True)
class Family:
    id: str
    title: str
    what: str
    members: tuple[Member, ...]

    def member(self, template: str | None) -> Member | None:
        return next((m for m in self.members if m.template == template), None)


def _needs_book(b: ReelBrief, name: str) -> None:
    if not b.book:
        raise ValueError(f"{name} cuts a book's film, and this reel has no book: keep Images + voice, or name a book in the brief first")


def _daily(b: ReelBrief, title: str, why: str) -> Draft:
    _needs_book(b, "This template")
    return Draft(template="reels.daily", title=title, why=why, theme=b.theme, books=[b.book], formats=[b.format] if b.format else [],
                 channels=b.channels, per_day=b.per_day, days=b.days, hook_type=b.hook, params={"post_from": b.post_from} if b.post_from else {})


def _units_draft(template: str, rid: str | None = None):
    def draft(b: ReelBrief, title: str, why: str) -> Draft:
        params = {**({"chapter": b.chapter} if b.chapter else {}), **({"recipe": rid} if rid else {}), **({"post_from": b.post_from} if b.post_from else {}),
                  **({} if b.book else {"no_book": True, "topic": b.topic})}
        return Draft(template=template, title=b.angle or title, why=why, theme=b.theme, books=[b.book] if b.book else [], channels=b.channels, per_day=b.per_day,
                     days=b.days, hook_type=b.hook, params=params)
    return draft


def _studio(b: ReelBrief, title: str, why: str) -> Draft:
    _needs_book(b, "The studio")
    return Draft(template="studio.reel", title=b.angle or title, why=why, theme=b.theme, books=[b.book], channels=b.channels)


PROVIDERS = {"anthropic": "Anthropic Claude", "openai": "OpenAI", "cartesia": "Cartesia", "gemini": "Google Gemini"}
CODE_BY = {"decode_source": "code (stored Market decode)", "pick_moment": "code (the book's film)", "render_clip": "ffmpeg", "stitch": "ffmpeg"}


def by_of(st: dict) -> str:
    """Who does a planned step's work: the model it chose, or the code that runs it."""
    if st.get("part"):
        return "part: " + ", ".join(sorted({by_of(x) for x in st["part"]["steps"]}))
    if m := st.get("model"):
        return f"{PROVIDERS.get(m['provider'], m['provider'])} ({m['model'].removeprefix('openai:')})"
    return CODE_BY.get(st["unit"], "code")


def _providers(p: dict) -> tuple[tuple[str, str], ...]:
    return tuple((st["label"], by_of(st)) for st in p["steps"] if st.get("model") or st.get("part"))


_BRIEF_ALL = ("book", "topic", "chapter", "hook", "angle", "theme", "channels", "per_day", "days", "post_from")
REELS = Family("reels", "Reels", "Short vertical videos from a book. Every template reads the same brief, so a card can change template.", (
    Member("reels.daily", "reels.daily", "Film + text", "Cuts of the book's finished film with the hook drawn on screen, over a music bed.",
           ("film clips", "on-screen text", "music"), (("Writing", "Anthropic Claude"), ("Cutting", "ffmpeg"), ("Checking", "code + Claude vision")),
           ("book", "hook", "format", "theme", "channels", "per_day", "days", "post_from"), _daily),
    Member(recipes.STILL, recipes.STILL, "Images + voice", "The source reel decoded, the film written as text, one AI picture per scene with its words, "
           "under a narrated voice, opening on the book's poster.", ("AI pictures", "voiceover", "on-screen text"),
           _providers(flows.plan(flows.preset("images_voice"))), _BRIEF_ALL, _units_draft(recipes.STILL)),
    Member("studio.reel", "studio.reel", "Film + voice (creator)", "One creator-style reel: book film scenes with a spoken hook, body and call to action.",
           ("film clips", "voiceover", "overlays"), (("Writing", "Anthropic Claude"), ("Voice", "Cartesia"), ("Rendering", "ffmpeg"),
                                                     ("Checking", "code + Claude vision")), ("book", "angle", "channels"), _studio),
))
FAMILIES = {REELS.id: REELS}


def members(conn, app: str, fam: Family) -> list[Member]:
    """The family's built-in templates, then the workspace's own templates built from units (one that no longer checks is left out)."""
    own = []
    for r in recipes.listing(conn, app) if fam.id == "reels" else []:
        try:
            p = recipes.planned(conn, app, r)
        except ValueError:
            continue
        own.append(Member(f"recipe:{r['id']}", recipes.CUSTOM, r["name"], r["note"] or "A template you built from units.", (), _providers(p), _BRIEF_ALL,
                          _units_draft(recipes.CUSTOM, r["id"])))
    return [*fam.members, *own]


def key_of(card: dict) -> str | None:
    """A card's place in its family: its template, or `recipe:<id>` for a template built from units."""
    if card.get("template") == recipes.CUSTOM:
        rid = next(((s.get("input") or {}).get("recipe") or {} for s in card.get("steps") or [] if (s.get("input") or {}).get("recipe")), {}).get("id")
        return f"recipe:{rid}" if rid else None
    return card.get("template")


def family_of(template: str | None) -> Family | None:
    if template == recipes.CUSTOM:
        return REELS
    return next((f for f in FAMILIES.values() if f.member(template)), None)


# ---- what each step reads and writes -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class StepIO:
    reads: tuple[str, ...]
    writes: tuple[str, ...]
    provider: str              # who does the work
    prompt: str | None = None  # the named prompt the step sends (Langfuse first)


DATA_WORDS = {"brief": "the card's brief: book, chapter, hook, angle, channels, reels a day, days", "source": "the source reels' shape (opening, beats, proof, ask)",
              "script": "the film as text: hook, scenes (words on screen, narration, picture description), captions per channel",
              "visuals": "one picture or film moment per scene", "voice": "the narration read aloud", "video": "the 1080x1920 reel, the book's poster first",
              "checked": "passed or held, with the reasons", "posted": "a scheduled post per channel"}
_WRITE = ("brief: book, chapter, hook, angle, channels", "the book's chapters", "allowed claims and banned words", "your rules for words", "lessons from past cards")
STEP_IO: dict[str, StepIO] = {
    "sources.fetch": StepIO(("the card's quoted data buys",), ("patterns from bought posts",), "Apify (quoted) + Anthropic Claude"),
    "reels.write": StepIO((*_WRITE, "the winning mix of hooks and pacing"), ("per reel: hook, on-screen lines, captions and titles per channel, tags",),
                          "Anthropic Claude", reels.PROMPT),
    "reels.render": StepIO(("each written reel", "the book's film, poster and music"), ("one 1080x1920 video per reel",), "ffmpeg (this Mac)"),
    "reels.check": StepIO(("each video", "its captions and titles"), ("passed or held, with the reasons",), "code + Anthropic Claude vision", reels.VISION_PROMPT),
    "reels.book": StepIO(("each passed reel", "the card's channels"), ("a scheduled post per channel",), "Postiz scheduler"),
    "reels.measure": StepIO(("the posts",), ("views and watch numbers at 24 h, 72 h and 7 days",), "the platforms' numbers"),
    "reels.result": StepIO(("the measured numbers", "the card's pass and stop lines"), ("verdict and lesson",), "code"),
    "studio.render": StepIO(("the approved concept: hook, beats, call to action", "the book's film and poster"), ("voice track", "one 1080x1920 video"),
                            "Cartesia + ffmpeg (this Mac)"),
    "studio.check": StepIO(("the video", "its caption", "the spoken script"), ("passed or held, with the reasons",), "code + Anthropic Claude vision", reels.VISION_PROMPT),
    "studio.book": StepIO(("the passed reel", "channels"), ("a scheduled post per channel",), "Postiz scheduler"),
    **{f"unit.{u.name}": StepIO(tuple(TYPES[d] for d in (*u.reads, *u.uses)), (TYPES[u.makes],), CODE_BY.get(u.name, "code") if not u.capability
                                else u.capability) for u in UNITS.values() if not u.hidden},  # a unit's prompt is the workspace's: unit_flow names it
}


def flow(template: str, steps: list[str] | None = None) -> list[dict]:
    """The template's steps (or a block template's own `steps`) with what each reads and writes, who does it and its prompt."""
    rows = tplset.flow(template)
    if steps is not None:
        by = {r["type"]: r for r in rows}
        rows = [{**by[t], "order": n} for n, t in enumerate(steps, 1) if t in by]
    out = []
    for s in rows:
        io = STEP_IO.get(s["type"])
        out.append({**s, "reads": list(io.reads) if io else [], "writes": list(io.writes) if io else [], "provider": io.provider if io else None,
                    "prompt": io.prompt if io else None, "block": False})
    return out


def unit_flow(p: dict, names: dict[str, str], app: str) -> list[dict]:
    """A checked unit flow as the template view draws it: each step with what it reads and makes, who does it, its prompt, its settings, its
    model, what it repeats over and its candidates; the booking steps after when the flow books."""
    out = []
    for n, st in enumerate(p["steps"], 1):
        u = UNITS.get(st["unit"])
        reads = [TYPES.get(r, r) for r in (*st["reads"], *st["uses"])]
        out.append({"order": n, "type": recipes.job_type(st), "unit": st["unit"], "label": st["name"] or (names.get(st["unit"]) if u else None) or st["label"],
                    "what": u.what if u else f"Runs the part {st['part']['name']}: " + ", ".join(x["label"] for x in st["part"]["steps"]) + ".",
                    "reads": reads, "writes": [TYPES.get(st["out"], st["out"])], "provider": by_of(st), "prompt": units.prompt_of(app, u.prompt) if u else None,
                    "block": True, "settings": st["params"], "model": st.get("model"), "capability": u.capability if u else None,
                    "for_each": st["for_each"], "candidates": st["candidates"], "judge": st.get("judge"), "makes": st["out"],
                    "part": st["part"]["id"] if st.get("part") else None, "from_block": st.get("block"), "publishes": False, "when": "daily",
                    "gated": True})
    if p.get("book"):
        for t in ("reels.book", "reels.measure", "reels.result"):
            io = STEP_IO[t]
            out.append({"order": len(out) + 1, "type": t, "unit": None, "label": tplset.label(t), "what": tplset.STEP_WHAT.get(t) or "", "reads": list(io.reads),
                        "writes": list(io.writes), "provider": io.provider, "prompt": None, "block": False, "settings": {}, "model": None,
                        "publishes": t == "reels.book", "when": "end" if t != "reels.book" else "daily", "gated": True})
    return out


def families(conn, app: str) -> list[dict]:
    """Every family with its templates, the brief's fields and each template's flow: the Templates tab's reel section."""
    books, labels = [b["slug"] for b in _books(app)], recipes.labels(conn, app)
    out = []
    for f in FAMILIES.values():
        rows = []
        for m in members(conn, app, f):
            own = recipes.get(conn, app, m.key.removeprefix("recipe:")) if m.key.startswith("recipe:") else None
            if own:
                steps = unit_flow(recipes.planned(conn, app, own), labels, app)
            elif m.template == recipes.STILL:
                steps = unit_flow(flows.plan(flows.preset("images_voice")), labels, app)
            else:
                steps = flow(m.template)
            rows.append({"key": m.key, "template": m.template, "name": m.recipe if own else tplset.name_of(m.template), "recipe": m.recipe, "makes": m.makes,
                         "media": list(m.media), "providers": [{"work": w, "by": b} for w, b in m.providers], "uses": list(m.uses), "own": bool(own),
                         "version": own["version"] if own else None, "note": own["note"] if own else None, "flow": steps,
                         "ready": m.template in templates.TEMPLATES})
        out.append({"id": f.id, "title": f.title, "what": f.what, "fields": FIELDS, "books": books, "members": rows})
    return out


def _books(app: str) -> list[dict]:
    try:
        return reels.rcfg(app)["books"]
    except Exception:  # no reels yaml for this workspace: the book is typed by hand
        return []


# ---- a card's brief ------------------------------------------------------------------------------------------------------

def brief_of(card: dict) -> tuple[ReelBrief, list[str]]:
    """The brief a reel card was made from, read from its own steps, and what a one-book brief leaves out (other books, a fixed plan).
    Raises ValueError for a card that is not a reel card."""
    steps = {s["type"]: s.get("input") or {} for s in card.get("steps") or []}
    intake = card.get("intake") or {}
    facts, request = intake.get("facts") or {}, intake.get("request") or card.get("result") or ""
    dropped: list[str] = []
    if b := next((i["brief"] for i in steps.values() if isinstance(i.get("brief"), dict)), None):
        return ReelBrief.model_validate({k: v for k, v in b.items() if k in ReelBrief.model_fields}), dropped
    if "reels.write" in steps:
        i = steps["reels.write"]
        books, formats, plan = i.get("books") or [], i.get("formats") or [], i.get("plan") or []
        if len(books) > 1:
            dropped.append(f"{len(books) - 1} other book(s): a brief names one book")
        if plan:
            dropped.append(f"the fixed plan of {len(plan)} video(s)")
        book = (books or [facts.get("book")])[0]
        if not book:
            raise ValueError("this reel card names no book")
        return ReelBrief(book=book, chapter=i.get("chapter") or (plan[0].get("chapter") if plan else None), hook=i.get("hook_type") or facts.get("hook"),
                         angle=request, format=formats[0] if len(formats) == 1 else facts.get("format"), theme=i.get("theme"),
                         channels=i.get("channels") or [], per_day=max(1, int(i.get("per_day") or 1)), days=max(1, int(i.get("days") or card.get("days") or 1)),
                         post_from=(steps.get("reels.book") or {}).get("post_from")), dropped
    if "studio.render" in steps:
        c = steps["studio.render"].get("creative") or {}
        return ReelBrief(book=c.get("book") or facts.get("book") or "", chapter=c.get("chapter"), hook=facts.get("hook"), angle=c.get("hook") or request,
                         theme=c.get("theme"), channels=c.get("channels") or ([c["channel"]] if c.get("channel") else []), per_day=1, days=1), dropped
    raise ValueError("This card is not a reel card, so it has no reel brief.")


# ---- switch the recipe, or edit the brief --------------------------------------------------------------------------------

def _went_out(conn, mission_id: str) -> bool:
    return conn.execute("SELECT 1 FROM job WHERE mission_id=? AND type LIKE '%.book' AND status='done'", (mission_id,)).fetchone() is not None


def plan_of(card: dict) -> tuple:
    """What a card would do, buy and be judged on: each step's type and spec (unit, model, params), each buy, and its locks (the channel it measures
    on). Two cards with the same plan run the same."""
    return ([(s["type"], (s.get("input") or {}).get("step")) for s in card.get("steps") or []],
            sorted((b["provider"], b["max_usd"]) for b in card.get("buys") or []), sorted(card.get("lock_keys") or []))


def rebuild(conn, app: str, mission_id: str, *, to: str | None = None, changes: dict | None = None) -> dict:
    """Make the card again from its brief: with another template of its family (`to`: a template id or `recipe:<id>`), with brief fields
    changed (`changes`), both, or neither: then from the workspace's settings as they are now (a card made before a setting changed, such as who
    draws the pictures, keeps its old plan until it is made again). Refused only when nothing would change. A waiting card changes in place; an approved or paused one is replaced by a new waiting card (the old one
    closes as replaced, its waiting steps are canceled and its locks released). Either way the plan changed, so it needs the owner's yes again.
    Returns {id, replaced, key, brief, dropped}. Raises KeyError (no such card) or ValueError in plain words."""
    with db.tx(conn):
        m = missions.get(conn, mission_id)
        if m["app"] != app:
            raise KeyError(mission_id)
        card = json.loads(m["card"])
        fam, now = family_of(card.get("template")), key_of(card)
        if fam is None or now is None:
            raise ValueError("This card's template has no family, so there is nothing to switch to.")
        target = to or now
        member = next((x for x in members(conn, app, fam) if x.key == target), None)
        if member is None:
            raise ValueError(f"{target} is not a {fam.title.lower()} template of this workspace.")
        if member.template not in templates.TEMPLATES:
            raise ValueError(f"{member.template} is not registered on this engine.")
        if m["status"] == "running":
            raise ValueError("It is running now. Wait for this step to finish or stop the card, then change it.")
        if m["status"] not in ("waiting", "draft", "approved", "paused"):
            raise ValueError(f"The card is {m['status']}: only an open card can change.")
        if _went_out(conn, mission_id):
            raise ValueError("Posts from this card already went out. Let it finish, and make a new card for the other template.")
        was_brief, dropped = brief_of(card)
        brief = was_brief
        if changes:
            try:
                brief = ReelBrief.model_validate({**brief.model_dump(), **changes})
            except ValidationError as e:
                raise ValueError("; ".join(f"{'.'.join(map(str, x['loc'])) or 'brief'}: {x['msg']}" for x in e.errors())) from None
        if m["status"] in ("approved", "paused"):  # it is replaced: its own locks must not steer its replacement off the channel it measures on
            conn.execute("DELETE FROM mission_lock WHERE mission_id=?", (mission_id,))  # (in this transaction: a refusal below puts them back)
        draft = member.draft(brief, m["title"], card.get("why") or "")
        if card.get("intake"):
            draft = draft.model_copy(update={"intake": card_brief.Intake.model_validate(card["intake"])})
        new = templates.build_card(conn, app, draft).model_dump()
        if target == now and brief == was_brief and plan_of(new) == plan_of(card):
            raise ValueError("Nothing changed: the same template, the same brief and the same settings.")
        for b in new.get("buys") or []:
            src = sources.source(b["provider"])
            if src is None:
                raise ValueError(f"{b['provider']} is not a listed source, so the card's quote cannot pass review.")
            if not sources.has_key(src):
                raise ValueError(f"{b['provider']} needs {src['env']}, which is not saved. Add it in Settings first.")
        name = member.recipe if target.startswith("recipe:") else tplset.name_of(member.template)
        said = (f"You switched the template to {name}: the brief carried over" if target != now else "You changed the brief" if brief != was_brief else
                "Made again from the workspace's settings, which changed since the card was made (who draws or speaks, the quote)") + \
            ", so the card needs your yes again."
        if m["status"] in ("waiting", "draft"):
            conn.execute("UPDATE mission SET card=?, card_sig=?, template=?, template_inferred=0, lane=?, theme=?, updated_at=? WHERE id=?",
                         (missions.canonical(new), missions.card_sig(new), member.template, new["lane"], new.get("theme"), db.iso(), mission_id))
            ledger.emit(conn, mission_id, "you", said)
            return {"id": mission_id, "replaced": False, "key": target, "brief": brief.model_dump(), "dropped": dropped}
        # the same close as a tweak: a new version of the card, not a no (lessons and declines skip 'tweaked')
        conn.execute("UPDATE mission SET status='declined', decline_reason='tweaked', updated_at=? WHERE id=?", (db.iso(), mission_id))
        conn.execute("UPDATE job SET status='canceled', updated_at=? WHERE mission_id=? AND status IN ('queued','paused')", (db.iso(), mission_id))
        conn.execute("DELETE FROM mission_lock WHERE mission_id=?", (mission_id,))
        ledger.emit(conn, mission_id, "you", f"Replaced by a new card with the {name} template")
        new_id = missions.create(conn, app=app, lane=new["lane"], title=m["title"], card=new, theme=new.get("theme"), parent_id=mission_id)
        ledger.emit(conn, new_id, "you", f"Made from {mission_id}. " + said)
        return {"id": new_id, "replaced": True, "key": target, "brief": brief.model_dump(), "dropped": dropped}


# ---- one card's inputs and outputs, step by step ------------------------------------------------------------------------

def _trim(v, depth: int = 0):
    """A job's input or output, small enough to show: long text cut, long lists shortened, deep nesting summarized."""
    if isinstance(v, str):
        return v if len(v) <= 1500 else v[:1500] + f"… ({len(v)} characters)"
    if isinstance(v, list):
        out = [_trim(x, depth + 1) for x in v[:40]]
        return out + ([f"… {len(v) - 40} more"] if len(v) > 40 else [])
    if isinstance(v, dict):
        return {k: (_trim(x, depth + 1) if depth < 6 else "…") for k, x in list(v.items())[:60]}
    return v


def _day(key: str | None, mission_id: str) -> str | None:
    parts = (key or "").removeprefix(f"{mission_id}:").split(":")
    return parts[0] if parts and parts[0] else None


def _asset(a) -> dict:
    t = json.loads(a["tags"] or "{}")
    spec = t.get("spec") or {}
    return {"id": a["id"], "status": a["status"], "video": bool(a["path"]), "day": a["id"].rsplit("-d", 1)[-1].split("-")[0],
            "hook": spec.get("hook_text"), "format": spec.get("format"), "book": spec.get("book"), "chapter": spec.get("chapter"),
            "on_screen": spec.get("on_screen_lines") or [], "scenes": spec.get("scenes") or [], "captions": reels.captions(spec) if spec.get("posts") else {},
            "pictures": len(t.get("images") or []) or sum(1 for v in t.get("visuals") or [] if v.get("kind") == "picture"),
            "visuals": [{"n": n, "kind": v.get("kind"), "at": v.get("at")} for n, v in enumerate(t.get("visuals") or [], 1)], "voice": bool(t.get("voice")),
            "spoken": t.get("spoken") or t.get("spoken_script"), "reasons": t.get("reasons") or [],
            "length_s": t.get("length_s"), "poster": bool(t.get("poster9") or t.get("poster3"))}


def step_io(conn, app: str, mission_id: str) -> dict:
    """What went into each step of one card and what came out: the planned input, then every run of it (one per day) with its input, output,
    error, spend and the prompts it sent, and the reels the card made. The first step's input is the card's brief."""
    m = missions.get(conn, mission_id)
    if m["app"] != app:
        raise KeyError(mission_id)
    card = json.loads(m["card"])
    fam = family_of(card.get("template"))
    try:
        brief, dropped = brief_of(card) if fam else (None, [])
    except ValueError:
        brief, dropped = None, []
    jobs = conn.execute("SELECT id, type, seq, idem_key, status, input, output, error, attempts, created_at, updated_at FROM job WHERE mission_id=? "
                        "ORDER BY seq, created_at, id", (mission_id,)).fetchall()
    spend: dict[str, dict[str, float]] = {}
    for r in conn.execute("SELECT job_id, provider, SUM(usd) s FROM spend WHERE mission_id=? GROUP BY job_id, provider", (mission_id,)):
        spend.setdefault(r["job_id"] or "", {})[r["provider"]] = round(r["s"] or 0, 4)
    prompts: dict[str, list] = {}
    for r in conn.execute("SELECT id, job_id, name, version, source, model, cost_usd FROM prompt_use WHERE app=? AND mission_id=? ORDER BY id", (app, mission_id)):
        prompts.setdefault(r["job_id"] or "", []).append({"use_id": r["id"], "name": r["name"], "version": r["version"], "source": r["source"],
                                                           "model": r["model"], "cost_usd": round(r["cost_usd"] or 0, 4)})
    labels = recipes.labels(conn, app)
    steps = []
    for seq, st in enumerate(card.get("steps") or []):
        io = STEP_IO.get(st["type"])
        planned = (st.get("input") or {}).get("step")
        runs = [{"job_id": j["id"], "day": _day(j["idem_key"], mission_id), "status": j["status"], "attempts": j["attempts"] or 0,
                 "input": _trim(json.loads(j["input"] or "{}")), "output": _trim(json.loads(j["output"] or "null")), "error": j["error"],
                 "spend": spend.get(j["id"], {}), "prompts": prompts.get(j["id"], []), "at": j["updated_at"]}
                for j in jobs if j["seq"] == seq and j["type"] == st["type"]]
        if planned:  # a unit step: everything about it is in the card's own signed step
            row = unit_flow({"steps": [planned]}, labels, app)[0]
            steps.append({"seq": seq, **{k: row[k] for k in ("type", "unit", "label", "what", "reads", "writes", "provider", "prompt", "model", "capability",
                                                              "for_each", "candidates", "judge", "makes", "part")},
                          "block": True, "settings": planned["params"], "planned_input": _trim(st.get("input") or {}), "publishes": bool(st.get("publishes")),
                          "runs": runs})
            continue
        steps.append({"seq": seq, "type": st["type"], "label": (st.get("input") or {}).get("name") or tplset.label(st["type"]),
                      "what": tplset.STEP_WHAT.get(st["type"]), "block": False, "settings": {},
                      "reads": list(io.reads) if io else [], "writes": list(io.writes) if io else [], "provider": io.provider if io else None,
                      "prompt": io.prompt if io else None, "planned_input": _trim(st.get("input") or {}), "publishes": bool(st.get("publishes")), "runs": runs})
    assets = [_asset(a) for a in conn.execute("SELECT id, status, path, tags FROM asset WHERE mission_id=? ORDER BY id", (mission_id,))]
    now = key_of(card)
    return {"mission_id": mission_id, "status": m["status"], "template": card.get("template"), "key": now,
            "template_name": next((x.recipe for x in members(conn, app, fam) if x.key == now and x.key.startswith("recipe:")), None) if fam else None,
            "family": fam.id if fam else None, "brief": brief.model_dump() if brief else None, "dropped": dropped, "fields": FIELDS,
            "books": [b["slug"] for b in _books(app)] if fam else [],
            "switch_to": [{"key": x.key, "recipe": x.recipe, "name": x.recipe if x.key.startswith("recipe:") else tplset.name_of(x.template), "makes": x.makes}
                          for x in members(conn, app, fam) if x.key != now and x.template in templates.TEMPLATES] if fam else [],
            "can_change": m["status"] in ("waiting", "draft", "approved", "paused") and not _went_out(conn, mission_id) if fam else False,
            "steps": steps, "assets": assets, "spent_usd": round(sum(sum(v.values()) for v in spend.values()), 4)}
