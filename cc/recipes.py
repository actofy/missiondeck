"""Reel templates built from units (cc/units.py, joined by cc/flows.py), and the bridge that runs them in a card.

Two kinds of template, one builder:
  built-in   `reels.still` (Images + voice): the `images_voice` flow, defined in code
  your own   rows of the `recipe` table, made in the Templates tab; each save is a new version. A reel flow is a template (cards made from it
             use `reels.recipe` and carry the flow's checked steps in their own signed steps, so a later edit never changes a card that has a
             yes); a part is a reusable piece a reel flow uses as one step.

In a card, every step is a job (`unit.<name>`, `unit.part` for a part). The first one makes the day's reels (one asset each, `{card}-d{day}-{i}`)
holding the brief; each step reads what it needs from the reel's stored data and adds what it makes, so a failed step re-runs alone and a
repeated step redoes only the items that failed. Paid calls stay inside the card's quote, one buy per paid source."""
import json
import re

from cc import adapters, blocks, config, db, flows, jobs, prefs, reels, sources, templates
from cc.flows import BLOCK, PART, FlowSpec
from cc.missions import Buy, Card, Publish, Step
from cc.templates import Draft, Template
from cc.units import CHECK_NAMES, TOPIC_CHECK_NAMES, UNITS, ScriptP, StitchP, reel_reasons

STILL = "reels.still"
CUSTOM = "reels.recipe"
FAMILIES = ("reels", "part")


# ---- the store ------------------------------------------------------------------------------------------------------

def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "template"


def _row(r) -> dict:
    spec = json.loads(r["spec"])
    return {"id": r["id"], "version": r["version"], "family": r["family"], "kind": spec.get("kind", "reel"), "name": r["name"], "note": r["note"] or "",
            "book": bool(spec.get("book")), "steps": spec.get("steps") or [], "archived": bool(r["archived"]), "created_at": r["created_at"]}


def get(conn, app: str, rid: str, version: int | None = None) -> dict | None:
    sql = "SELECT * FROM recipe WHERE app=? AND id=?" + (" AND version=?" if version else "") + " ORDER BY version DESC LIMIT 1"
    r = conn.execute(sql, (app, rid, version) if version else (app, rid)).fetchone()
    return _row(r) if r else None


def listing(conn, app: str, archived: bool = False, family: str | None = "reels") -> list[dict]:
    """The workspace's own flows, newest version of each: reel templates (`family` reels), parts, or both (None)."""
    rows = conn.execute("SELECT r.* FROM recipe r JOIN (SELECT id, MAX(version) v FROM recipe WHERE app=? GROUP BY id) m ON m.id=r.id AND m.v=r.version "
                        "WHERE r.app=? ORDER BY r.name", (app, app)).fetchall()
    return [_row(r) for r in rows if (archived or not r["archived"]) and (family is None or r["family"] == family)]


def versions(conn, app: str, rid: str) -> list[dict]:
    return [_row(r) for r in conn.execute("SELECT * FROM recipe WHERE app=? AND id=? ORDER BY version DESC", (app, rid))]


def part_lookup(conn, app: str):
    """`plan`'s view of the workspace's parts: a part's checked flow by id (its newest version that is not archived)."""
    def find(pid: str) -> dict | None:
        r = get(conn, app, pid)
        if r is None or r["family"] != "part" or r["archived"]:
            return None
        p = flows.plan(FlowSpec.model_validate({"name": r["name"], "kind": "part", "steps": r["steps"]}), blocks=blocks.lookup(conn, app))
        return {**p, "id": r["id"], "version": r["version"], "name": r["name"]}
    return find


def plan_of(conn, app: str, spec: FlowSpec) -> dict:
    """`flows.plan` with this workspace's parts and blocks."""
    return flows.plan(spec, part_lookup(conn, app), blocks.lookup(conn, app))


def planned(conn, app: str, r: dict) -> dict:
    """A stored flow, checked again against today's units, blocks (at the versions it is pinned to) and parts."""
    return plan_of(conn, app, FlowSpec.model_validate({"name": r["name"], "note": r["note"], "kind": r["kind"], "book": r["book"], "steps": r["steps"]}))


def pin(conn, app: str, spec: FlowSpec) -> FlowSpec:
    """Each block step pinned to a version (its newest when none is named), so a later version of the block changes nothing until the owner
    moves the flow to it. A block that is archived cannot be added."""
    find = blocks.lookup(conn, app)
    for n, s in enumerate(spec.steps, 1):
        if s.unit.startswith(BLOCK) and (b := find(s.unit[len(BLOCK):], s.version)) is not None:
            if b["archived"]:
                raise ValueError(f"Step {n}: the block {b['name']} is archived. Restore it in the library, or choose another block.")
            s.version = b["version"]
    return spec


def save(conn, app: str, body: dict, rid: str | None = None) -> dict:
    """Save a new flow (rid None) or a new version of one. It is checked first; nothing is saved when its steps do not fit.
    Raises ValueError (a problem in plain words) or KeyError (no such flow)."""
    spec = pin(conn, app, flows.spec_of(body))
    plan_of(conn, app, spec)  # raises before anything is written
    family = "part" if spec.kind == "part" else "reels"
    with db.tx(conn):
        if rid is None:
            base, rid, n = _slug(spec.name), _slug(spec.name), 2
            while conn.execute("SELECT 1 FROM recipe WHERE app=? AND id=?", (app, rid)).fetchone():
                rid, n = f"{base}-{n}", n + 1
            version = 1
        else:
            last = get(conn, app, rid)
            if last is None:
                raise KeyError(rid)
            if last["family"] != family:
                raise ValueError("A template cannot become a part, or a part a template: save it as a new one.")
            version = last["version"] + 1
        if any(x["name"].lower() == spec.name.lower() and x["id"] != rid for x in listing(conn, app, family=None)):
            raise ValueError(f"Another template or part is already called {spec.name!r}.")
        stored = {"kind": spec.kind, "book": spec.book, "steps": [s.model_dump(exclude_defaults=True) for s in spec.steps]}
        conn.execute("INSERT INTO recipe(id,app,version,family,name,note,spec,archived,created_at) VALUES(?,?,?,?,?,?,?,0,?)",
                     (rid, app, version, family, spec.name, spec.note, json.dumps(stored), db.iso()))
    return get(conn, app, rid)


def archive(conn, app: str, rid: str, archived: bool = True) -> dict:
    """Hide a flow from the lists (its versions stay, and cards made from it keep running). A part still used by a template stays."""
    r = get(conn, app, rid)
    if r is None:
        raise KeyError(rid)
    if archived and r["family"] == "part":
        users = [x["name"] for x in listing(conn, app) if any(s.get("unit") == f"{PART}{rid}" for s in x["steps"])]
        if users:
            raise ValueError(f"{r['name']} is used by {', '.join(users)}. Remove it there first.")
    conn.execute("UPDATE recipe SET archived=? WHERE app=? AND id=?", (int(archived), app, rid))
    return get(conn, app, rid)


def labels(conn, app: str) -> dict[str, str]:
    """Each unit's name in this workspace (the owner's rename, else the unit's own)."""
    own = {r["unit"]: r["name"] for r in conn.execute("SELECT unit, name FROM unit_label WHERE app=?", (app,))}
    return {k: own.get(k, u.label) for k, u in UNITS.items()}


def catalog(conn, app: str) -> dict:
    """What the builder offers: every unit's contract with the workspace's name for it, the data types, the model choices per capability,
    the presets, and the workspace's parts."""
    names = {r["unit"]: (r["name"], r["note"]) for r in conn.execute("SELECT unit, name, note FROM unit_label WHERE app=?", (app,))}
    out = []
    for u in UNITS.values():
        if u.hidden:
            continue
        name, note = names.get(u.name, (u.label, None))
        out.append({**u.contract(app), "type": f"unit.{u.name}", "label": name, "default_label": u.label, "note": note, "group": blocks.group_of(u.name)})
    parts = []
    for r in listing(conn, app, family="part"):
        try:
            p = planned(conn, app, r)
            parts.append({**r, "inputs": p["inputs"], "makes": p["makes"], "ok": True})
        except ValueError as e:
            parts.append({**r, "ok": False, "problem": str(e)})
    return {"units": out, "types": flows.TYPES, "lists": flows.ITEM, "capabilities": adapters.CAPABILITIES,
            "models": {c: adapters.choices(c) for c in adapters.CAPABILITIES},
            "presets": {k: {"name": v[0], "note": v[1], "book": v[2], "steps": v[3], "kind": "reel"} for k, v in flows.PRESETS.items()}
            | {k: {"name": v[0], "note": v[1], "book": False, "steps": v[2], "kind": "part"} for k, v in flows.PART_PRESETS.items()},
            "parts": parts, "blocks": blocks.shelf(conn, app), "groups": list(dict.fromkeys(blocks.GROUPS.values())), "checks": CHECK_NAMES}


def rename_unit(conn, app: str, unit: str, name: str, note: str | None = None) -> dict:
    """The workspace's own name for a unit (shown everywhere the unit is); an empty name goes back to the default."""
    if unit not in UNITS or UNITS[unit].hidden:
        raise KeyError(unit)
    name, note = (name or "").strip()[:60], (note or "").strip()[:300] or None
    if name and name != UNITS[unit].label:
        conn.execute("INSERT INTO unit_label(app,unit,name,note,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(app,unit) DO UPDATE SET name=excluded.name, "
                     "note=excluded.note, updated_at=excluded.updated_at", (app, unit, name, note, db.iso()))
    else:
        conn.execute("DELETE FROM unit_label WHERE app=? AND unit=?", (app, unit))
    return next(u for u in catalog(conn, app)["units"] if u["name"] == unit)


# ---- the card -------------------------------------------------------------------------------------------------------

def job_type(st: dict) -> str:
    return "unit.part" if st.get("part") else f"unit.{st['unit']}"


def quote_buys(p: dict, reels_n: int) -> list[Buy]:
    """The quoted purchases for `reels_n` reels: one buy per paid source, at the worst cost of every call the flow makes to it."""
    out = []
    for src, q in flows.quote(p, reels_n).items():
        unit = (sources.source(src) or {}).get("unit_price") or f"about ${q['usd'] / max(q['calls'], 1):.2f} a call"
        out.append(Buy(provider=src, what="; ".join(q["what"])[:300], why=f"{q['calls']} call(s) for {reels_n} reel(s), at their worst cost",
                       unit_price=unit, max_usd=max(round(q["usd"], 2), 0.01)))
    return out


def limits_of(p: dict) -> tuple[int, int]:
    s = next((x for x in flows.walk(p["steps"]) if x["unit"] == "stitch"), None)
    d = StitchP()
    return ((s or {}).get("params", {}).get("min_s", d.min_s), (s or {}).get("params", {}).get("max_s", d.max_s))


def build(conn, app: str, d: Draft, p: dict, recipe: dict) -> Card:
    """A card from a checked reel flow and a draft carrying the brief. `recipe` is {id, version, name} (id None for a built-in)."""
    cfg, hard = prefs.overlay_reels(conn, app, reels.rcfg(app)), prefs.limits(conn, app)
    channels = d.channels or cfg["default_channels"]
    no_book = d.params.get("no_book") is True  # a reel of its own subject: every line and picture new, nothing from a book
    books = [] if no_book else (d.books or [b["slug"] for b in cfg["books"]])[:1]
    if bad := [c for c in channels if c not in cfg["channels"]]:
        raise ValueError(f"unknown channels: {', '.join(bad)}")
    if no_book and (gap := reels.no_book_gap(cfg, channels)):
        raise ValueError(gap)
    if not no_book and (not books or books[0] not in {b["slug"] for b in cfg["books"]}):
        raise ValueError(f"book not eligible (needs a finished film and a 3:4 poster): {', '.join(books) or 'none named'}")
    per_day = d.per_day or 1
    slots = set.intersection(*(set(cfg["channels"][c]["slots"]) for c in channels))
    if not 1 <= per_day <= min(len(slots), hard["posts_per_platform_per_day"]):
        raise ValueError(f"per_day must be 1 to {min(len(slots), hard['posts_per_platform_per_day'])}")
    if not 1 <= d.days <= 14:
        raise ValueError("a reel card runs 1 to 14 days")
    chapter = d.params.get("chapter") if isinstance(d.params.get("chapter"), int) else None
    brief = {"book": books[0] if books else None, "chapter": None if no_book else chapter, "hook": d.hook_type, "angle": d.title, "theme": d.theme,
             "channels": channels, "per_day": per_day, "days": d.days}
    if no_book:
        brief["topic"] = str(d.params.get("topic") or "")[:300]
    if reels.post_from({"post_from": d.params.get("post_from")}):
        brief["post_from"] = d.params["post_from"]  # the first day its posts may go out (the slate's own day); none: the next free slot
    j = reels.judging(conn, app, cfg, channels, limits_of(p), d, per_day * d.days)
    out = []
    for n, st in enumerate(p["steps"]):
        inp = {"step": st, "index": n, "brief": brief, **({"name": st["name"]} if st["name"] else {}), **({"recipe": recipe} if n == 0 else {})}
        _register(job_type(st))
        out.append(Step(type=job_type(st), input=inp))
    if p["book"]:
        booking = {"brief": brief, "channels": channels, "count": per_day, **({"post_from": brief["post_from"]} if "post_from" in brief else {})}
        out += [Step(type="reels.book", input=booking, publishes=True),
                Step(type="reels.measure", input={"when": "end", "after_hours": reels.STAGES[0], "stage": 0}),
                Step(type="reels.result", input={"when": "end", "after_hours": reels.STAGES[-1] + 1})]
    name = recipe.get("name") or "a reel template"
    return Card(
        result=(f"{per_day} reel(s) a day for {d.days} day(s) made with {name}, on {', '.join(channels)}" +
                (f", measured on {j['judged']}" if p["book"] else ", for your review: nothing is booked")), lane="reels", theme=d.theme,
        why=d.why, cites=d.cites, buys=quote_buys(p, per_day * d.days), days=d.days, checks=TOPIC_CHECK_NAMES if no_book else CHECK_NAMES,
        lock_keys=[f"reels:{j['judged']}"] if p["book"] else [], steps=out,
        publishes=[Publish(channel=c, count=per_day) for c in channels] if p["book"] else [], target_metric=j["metric"],
        min_sample=j["min_sample"], decide_on=j["decide_on"], **j["lines"])


def pictures(app: str) -> dict | None:
    """Who draws the built-in template's scene pictures: the workspace reels settings' `pictures` ({provider, model, quality, candidates}), else the image
    capability's first adapter."""
    pic = reels.rcfg(app).get("pictures") or {}
    return pic if pic.get("provider") else None


def still_spec(app: str) -> FlowSpec:
    """The built-in template's flow with this workspace's picture and voice settings: what its cards run, and what its test runs."""
    spec = flows.preset("images_voice")
    if pic := pictures(app):
        for st in spec.steps:
            if st.unit == "draw_picture":
                st.model = {k: pic[k] for k in ("provider", "model") if pic.get(k)}
                st.candidates = pic.get("candidates") or st.candidates
                if pic.get("quality"):
                    st.params = {**st.params, "quality": pic["quality"]}
    if voice := reels.rcfg(app).get("voice_id"):  # the workspace's own Cartesia voice (a clone of the owner's, say); unset: the usual one
        for st in spec.steps:
            if st.unit == "speak":
                st.params = {**st.params, "voice_id": voice}
    return spec


def _still_card(conn, app: str, d: Draft) -> Card:
    return build(conn, app, d, flows.plan(still_spec(app)), {"id": None, "version": None, "name": "Images + voice"})


def _custom_card(conn, app: str, d: Draft) -> Card:
    rid = str(d.params.get("recipe") or "")
    r = get(conn, app, rid, d.params.get("version"))
    if r is None or r["archived"] or r["family"] != "reels":
        raise ValueError(f"there is no reel template {rid!r} in this workspace")
    return build(conn, app, d, planned(conn, app, r), {"id": r["id"], "version": r["version"], "name": r["name"]})


_PARAMS = ("theme", "books", "channels", "per_day", "days", "hook_type", "params", "target_metric", "baseline", "min_sample", "success_at", "kill_at", "decide_on")
templates.register(Template(
    STILL, "Image + voice reels from a book: the source reel decoded, the film written as text by a model, one picture and one narration per "
    "scene, each scene rendered and the reel joined and checked by code, booked and measured.",
    "Decoding the source reels, writing the scripts, buying the quoted pictures and voice, rendering and checking each reel, booking it on the listed "
    "channels inside the posting limits, reading its numbers for 7 days, and the result card. Nothing else.", _PARAMS, _still_card))
templates.register(Template(
    CUSTOM, "A reel template the owner built from units (Templates tab). The card carries the steps it runs.",
    "Running the card's own steps in order inside the quoted cost: what each step lists, and nothing else.", _PARAMS, _custom_card))


# ---- the bridge: a card's step runs its unit over each of the day's reels ---------------------------------------------

class AssetStore:
    """One reel's data in its asset row: `tags.art` (what each step made), `tags.items` (each finished item of a repeated step). What the rest of
    the engine reads (the spec the checks and booking use, the video path, the scene pictures) is written alongside, so nothing else changes."""

    def __init__(self, conn, asset_id: str):
        self.conn, self.id = conn, asset_id
        t = json.loads(conn.execute("SELECT tags FROM asset WHERE id=?", (asset_id,)).fetchone()["tags"] or "{}")
        self.art, self.items = t.get("art") or {}, t.get("items") or {}

    def put(self, name: str, value) -> None:
        self.art[name] = value
        extra, status = _project(name, value), None
        if name == "script":
            self.conn.execute("UPDATE asset SET title=?, theme=? WHERE id=?", (value["hook_text"], value["theme"], self.id))
        if name == "video":
            status = "held" if value["reasons"] else "rendered"
            self.conn.execute("UPDATE asset SET path=? WHERE id=?", (value["path"], self.id))
        reels._update(self.conn, self.id, status, art=self.art, **extra)

    def get_item(self, key: str):
        return self.items.get(key)

    def put_item(self, key: str, value) -> None:
        self.items[key] = value
        reels._update(self.conn, self.id, items=self.items)


def _project(name: str, v) -> dict:
    if name == "script":
        return {"spec": {k: v[k] for k in ("book", "chapter", "format", "theme", "hook_text", "on_screen_lines", "scenes", "posts")}, "tags": v["tags"]}
    if name == "visuals":
        return {"visuals": [{k: x.get(k) for k in ("kind", "path", "at")} for x in v]}
    if name == "voices":
        return {"voice": [x["path"] for x in v], "spoken": " ".join(x.get("text") or "" for x in v).strip()}
    if name == "video":
        return {k: v[k] for k in ("length_s", "sha", "poster3", "poster9", "limits", "reasons")}
    return {}


def _work(ctx, asset_id: str):
    return config.ROOT / reels.rcfg(ctx.job["app"])["render_dir"] / ctx.job["mission_id"] / asset_id


def day_reels(ctx, brief: dict) -> list:
    """The day's reels, made on first touch: one asset per reel a day, holding the brief (with the day and the reel's number for the writer)."""
    mid, app, day, n = ctx.job["mission_id"], ctx.job["app"], reels._day(ctx), max(int(brief.get("per_day") or 1), 1)
    for i in range(n):
        ctx.conn.execute("INSERT OR IGNORE INTO asset(id,app,kind,theme,mission_id,title,path,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         (f"{mid}-d{day}-{i}", app, "reel", brief.get("theme"), mid, brief.get("angle") or brief["book"], None,
                          json.dumps({"art": {"brief": {**brief, "day": day, "reel": i, "of": n}}}), "written", db.iso()))
    return reels._assets(ctx, "written", "rendered")


def _reasons(ctx, a) -> list[str]:
    art = json.loads(a["tags"]).get("art") or {}
    if not art.get("video") or not art.get("script"):
        return ["the reel has no video or script to check"]
    work = _work(ctx, a["id"]).parent / "claims"
    return reel_reasons(ctx.conn, ctx.job["app"], art["script"], {**art["video"], "path": a["path"] or art["video"]["path"]}, work, a["id"])


def run_card_step(ctx: jobs.Ctx) -> dict:
    """A card's step: its unit (or part) over each of the day's reels that has what it reads and lacks what it makes."""
    st, idx, brief = ctx.input["step"], ctx.input.get("index", 0), ctx.input["brief"]
    if st["unit"] == "check_reel":
        return reels.run_checks(ctx, lambda a: _reasons(ctx, a), "reel", "rendered", "checked")
    if ctx.dry_run:
        return {"would_run": st["label"], "for_each": st["for_each"], "model": st.get("model"), "candidates": st["candidates"],
                "paid_calls": flows.paid_calls([st], ScriptP().scenes)}
    app, mid, out = ctx.job["app"], ctx.job["mission_id"], []
    for a in day_reels(ctx, brief):
        store = AssetStore(ctx.conn, a["id"])
        if st["out"] in store.art or (a["status"] == "rendered" and "video" not in st["reads"]):
            continue
        rt = adapters.Rt(ctx.conn, app, "live", _work(ctx, a["id"]), mission_id=mid, ctx=ctx)
        run = flows.Run(rt, store)
        value = flows.run_step(run, st, store.art, f"{a['id']}:{idx + 1}", rt.work / f"{idx + 1}-{st['unit'].replace(':', '-')}")
        store.put(st["out"], value)
        out.append({"asset": a["id"], "made": st["out"], "result": flows.short(value), "spent": rt.spent})
    return {"reels": out}


def _register(t: str) -> None:
    if t not in jobs._HANDLERS:  # a unit registered after import gets its job type when a card first uses it
        jobs.handler(t, gated=True)(run_card_step)


for _name, _u in UNITS.items():
    if not _u.hidden:
        _register(f"unit.{_name}")
_register("unit.part")


def check(conn, app: str, body: dict) -> dict:
    """The builder's check without saving: the checked flow and what one reel would cost at most, or the first problem."""
    try:
        p = plan_of(conn, app, pin(conn, app, flows.spec_of(body)))
    except ValueError as e:
        return {"ok": False, "problem": str(e)}
    calls = flows.paid_calls(p["steps"], flows.scenes_of(p)) if p["kind"] == "reel" else []
    return {"ok": True, "plan": p, "calls": calls, "quote_one": flows.quote(p, 1) if p["kind"] == "reel" else {}}
