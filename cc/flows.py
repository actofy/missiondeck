"""Flows: units joined in order, checked by code, run the same way at every size.

A step is a unit, a block or a part, plus its name, params, model ({provider, model}), `for_each` (repeat it for every item of a list:
scenes, visuals, voices, clips) and `candidates` (make 2 to 4 and let the unit's judge keep the best). A block (cc/blocks.py) is a saved,
versioned set of those settings for one unit: a step names it as `unit: "block:<id>"` with the `version` it is pinned to, and may change any
of its settings for this flow alone (the step's own wins, then the block's, then the unit's defaults). Two kinds of flow:

  reel   starts from the brief and must end in a checked video; `book` adds booking, measuring and the result in a card
  part   a reusable piece: what it reads and no step before it makes are its inputs, its last step's result is its output.
         A flow uses it as one step (`unit: "part:<id>"`), once or for each item: e.g. "scene clip" = draw_picture, speak, render_clip

`plan` checks a flow before it is saved or used: every read is made earlier (or is the item being repeated over), each thing is made once,
params fit their limits, the model can do the unit's capability. `run_flow` runs a checked flow over a store (memory for a try, the reel's
asset row in a card); a repeated step caches each item, so a retry redoes only the items that failed. `quote` is the worst cost per provider
for n reels: the card's buys."""
import json
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from cc import adapters, config, db, reels
from cc.units import ITEM, LIST, TYPES, UNITS, Call, ScriptP

PART = "part:"
BLOCK = "block:"
MAX_STEPS = 16


class StepSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str = Field(min_length=1, max_length=80)   # a unit, "block:<id>" or "part:<id>"
    version: int | None = Field(None, ge=1)  # the block's version this step is pinned to; none: its newest (pinned when saved)
    name: str | None = Field(default=None, max_length=60)
    params: dict = Field(default_factory=dict)
    model: dict | None = None            # {provider, model}; none: the block's, else the capability's first
    for_each: str | None = None          # a list type; a reel flow repeats an item unit over its list by itself
    candidates: int | None = Field(None, ge=1, le=4)  # none: the block's, else 1
    judge: dict | None = None            # the judge's {provider, model}


class FlowSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=3, max_length=60)
    note: str = Field(default="", max_length=400)
    kind: Literal["reel", "part"] = "reel"
    book: bool = False                   # a reel card books its passed reels on the card's channels, then measures them
    steps: list[StepSpec] = Field(min_length=1, max_length=MAX_STEPS)


def errors(e: ValidationError, what: str = "flow") -> str:
    return "; ".join(f"{'.'.join(map(str, x['loc'])) or what}: {x['msg']}" for x in e.errors())


def spec_of(body: dict) -> FlowSpec:
    try:
        return FlowSpec.model_validate(body)
    except ValidationError as e:
        raise ValueError(errors(e)) from None


PRESETS = {  # starting points in the builder; `images_voice` is the built-in reels.still template
    "images_voice": ("Images + voice", "One picture per scene, narrated, opening on the book's poster.", True,
                     ["decode_source", "write_script", "split_scenes", "draw_picture", "speak", "render_clip", "stitch", "check_reel"]),
    "film_voice": ("Film + voice", "One moment of the book's film per scene, narrated.", True,
                   ["decode_source", "write_script", "split_scenes", "pick_moment", "speak", "render_clip", "stitch", "check_reel"]),
    "images_silent": ("Images + words, review only", "Pictures with their words, no voice, nothing booked.", False,
                      ["write_script", "split_scenes", "draw_picture", "render_clip", "stitch", "check_reel"]),
}
PART_PRESETS = {"scene_clip": ("Scene clip", "One scene: its picture, its narration, its clip. Use it for each scene.",
                               ["draw_picture", "speak", "render_clip"])}


def preset(key: str) -> FlowSpec:
    if key in PART_PRESETS:
        name, note, steps = PART_PRESETS[key]
        return FlowSpec(name=name, note=note, kind="part", steps=[StepSpec(unit=u) for u in steps])
    name, note, books, steps = PRESETS[key]
    return FlowSpec(name=name, note=note, book=books, steps=[StepSpec(unit=u) for u in steps])


# ---- the check ---------------------------------------------------------------------------------------------------------

def _choice(a: adapters.Adapter, model: str) -> dict:
    return {"provider": a.provider, "model": model, "source": a.source}


def settle(unit: str, params: dict, model: dict | None, candidates: int, judge: dict | None, where: str) -> tuple[dict, dict | None, dict | None]:
    """One unit's settings, checked: params against its schema (defaults filled), the model against its capability, candidates only with a
    judge. Returns (params, model, judge) resolved; raises ValueError in the builder's words. Used by every step and by a block when saved."""
    u = UNITS.get(unit)
    if u is None or u.hidden:
        raise ValueError(f"{where}: there is no unit {unit!r}. Choose one of: {', '.join(k for k, v in UNITS.items() if not v.hidden)}.")
    try:
        params = u.params.model_validate(params).model_dump()
    except ValidationError as e:
        raise ValueError(f"{where}: {errors(e, 'settings')}") from None
    chosen = judged = None
    if u.capability:
        try:
            chosen = _choice(*adapters.resolve(u.capability, model))
        except ValueError as e:
            raise ValueError(f"{where}: {e}") from None
    elif model:
        raise ValueError(f"{where}: this unit is code and calls no model.")
    if candidates > 1:
        if not u.judge:
            raise ValueError(f"{where}: only a unit with a judge can make several candidates.")
        try:
            judged = _choice(*adapters.resolve(UNITS[u.judge].capability, judge))
        except ValueError as e:
            raise ValueError(f"{where} judge: {e}") from None
    elif judge:
        raise ValueError(f"{where}: a judge needs 2 to 4 candidates to pick from.")
    return params, chosen, judged


def plan(spec: FlowSpec, parts: Callable[[str], dict | None] = lambda _: None,
         blocks: Callable[[str, int | None], dict | None] = lambda _id, _v: None) -> dict:
    """The checked flow: each step with its validated params, resolved model, repeat and the type it adds. Raises ValueError naming the
    first problem, in words the builder shows. `parts(id)` gives a saved part's checked flow (with id, version, name); `blocks(id, version)`
    a saved block's version (its newest when version is None). A block step comes out as its unit's step, with `block` saying where from."""
    have: set[str] = {"brief"} if spec.kind == "reel" else set()
    inputs: list[str] = []
    made: dict[str, int] = {}
    out = []

    def need(t: str, where: str, label: str) -> None:
        if t in have:
            return
        if spec.kind == "part" and t not in made:
            inputs.append(t)
            have.add(t)
            return
        makers = sorted({u.label for u in UNITS.values() if not u.hidden and (u.makes == t or LIST.get(u.makes) == t)})
        raise ValueError(f"{where}: {label} needs {t} ({TYPES.get(t, t)}), which no step before it makes."
                         + (f" Put {' or '.join(makers)} before it." if makers else ""))

    for n, s in enumerate(spec.steps, 1):
        where = f"Step {n}"
        model = judge = part = block = None
        params: dict = {}
        name = (s.name or "").strip() or None
        candidates = s.candidates or 1
        unit = s.unit
        if s.version is not None and not s.unit.startswith(BLOCK):
            raise ValueError(f"{where}: only a block step is pinned to a version.")
        if s.unit.startswith(PART):
            if spec.kind == "part":
                raise ValueError(f"{where}: a part cannot hold another part. Add its steps instead.")
            p = parts(s.unit[len(PART):])
            if p is None:
                raise ValueError(f"{where}: there is no part {s.unit[len(PART):]!r} in this workspace.")
            if s.params or s.model or s.candidates or s.judge:
                raise ValueError(f"{where}: a part's settings live in its own steps. Edit the part.")
            reads, uses, makes, label = tuple(p["inputs"]), (), p["makes"], p["name"]
            per = "item" if makes in LIST else "reel"
            part = {"id": p["id"], "version": p["version"], "name": p["name"], "steps": p["steps"], "makes": p["makes"]}
        else:
            raw_params, raw_model, raw_judge = s.params, s.model, s.judge
            if s.unit.startswith(BLOCK):
                bid = s.unit[len(BLOCK):]
                b = blocks(bid, s.version)
                if b is None:
                    raise ValueError(f"{where}: there is no block {bid!r}{f' version {s.version}' if s.version else ''} in this workspace.")
                unit = b["unit"]
                raw_params = {**b["params"], **s.params}   # the step's own settings over the block's
                candidates = s.candidates or b["candidates"]
                raw_model = s.model or b["model"]
                raw_judge = s.judge or (b["judge"] if candidates > 1 else None)  # a step that asks for one picture drops the block's judge
                name = name or b["name"]
                block = {"id": b["id"], "version": b["version"], "name": b["name"], "changed": sorted(s.params) +
                         [k for k in ("model", "candidates", "judge") if getattr(s, k)]}
            u = UNITS.get(unit)
            label = name or (u.label if u else unit)
            params, model, judge = settle(unit, raw_params, raw_model, candidates, raw_judge, f"{where} ({label})")
            reads, uses, makes, per = u.reads, u.uses, u.makes, u.per
        fe = s.for_each
        if per == "reel" and fe:
            raise ValueError(f"{where}: {label} makes one {makes} for the whole reel, so it cannot repeat for each item.")
        if per == "item" and fe is None and spec.kind == "reel":
            fe = next((LIST[r] for r in reads if r in LIST), None)
            if fe is None:
                raise ValueError(f"{where}: {label} works on one item; say which list it repeats over.")
        if fe is not None:
            if fe not in ITEM:
                raise ValueError(f"{where}: {fe} is not a list. Repeat over one of: {', '.join(ITEM)}.")
            need(fe, where, label)
            for r in reads:
                if r in LIST and r != ITEM[fe]:
                    need(LIST[r], where, label)
                elif r not in LIST:
                    need(r, where, label)
            result = LIST[makes]
        else:
            for r in reads:
                need(r, where, label)
            result = makes
        if result in made:
            raise ValueError(f"{where}: {result} is already made by step {made[result]}. A flow makes each thing once: remove one.")
        if result == "brief":
            raise ValueError(f"{where}: the brief is the flow's input; no step makes it.")
        made[result] = n
        have.add(result)
        out.append({"unit": unit, "name": name, "label": name or label, "params": params,
                    "model": model, "for_each": fe, "candidates": candidates, "judge": judge, "reads": list(reads), "uses": list(uses),
                    "makes": makes, "out": result, **({"part": part} if part else {}), **({"block": block} if block else {})})
    if spec.kind == "reel":
        if "video" not in made:
            raise ValueError("The flow never makes a video: add Join the reel (stitch) after the scene clips.")
        if "checked" not in made:
            raise ValueError("Nothing is checked: add Check before booking after the video.")
        return {"kind": "reel", "book": spec.book, "steps": out, "inputs": ["brief"], "makes": "checked"}
    if spec.book:
        raise ValueError("A part does not book posts; the reel flow that uses it does.")
    return {"kind": "part", "book": False, "steps": out, "inputs": inputs, "makes": out[-1]["out"]}


def scenes_of(p: dict) -> int:
    s = next((x for x in walk(p["steps"]) if x["unit"] == "write_script"), None)
    return (s or {}).get("params", {}).get("scenes") or ScriptP().scenes


def walk(steps: list[dict]):
    for s in steps:
        yield s
        if s.get("part"):
            yield from walk(s["part"]["steps"])


# ---- the cost ---------------------------------------------------------------------------------------------------------

def _request(unit: str, st: dict) -> dict:
    if UNITS[unit].capability == "image":
        return {"quality": st["params"].get("quality", "low")}
    return {"payload": {}, "max_tokens": 8000}


def paid_calls(steps: list[dict], scenes: int, mult: int = 1) -> list[dict]:
    """Every call a reel makes to a model, per step: who answers, how many calls (scenes x candidates) and the most each may cost."""
    out = []
    for st in steps:
        k = mult * (scenes if st["for_each"] else 1)
        if st.get("part"):
            out += paid_calls(st["part"]["steps"], scenes, k)
            continue
        u = UNITS[st["unit"]]
        if u.capability:
            a, m = adapters.resolve(u.capability, st["model"])
            out.append({"step": st["label"], "capability": u.capability, "provider": a.provider, "model": m, "source": a.source,
                        "calls": k * st["candidates"], "each_usd": round(a.worst(m, _request(st["unit"], st)), 4)})
        if st["candidates"] > 1 and st.get("judge"):
            a, m = adapters.resolve("vision", st["judge"])
            out.append({"step": f"{st['label']}: judge", "capability": "vision", "provider": a.provider, "model": m, "source": a.source,
                        "calls": k, "each_usd": round(a.worst(m, {}), 4)})
    return out


def quote(p: dict, reels_n: int) -> dict[str, dict]:
    """The worst cost of `reels_n` reels per paid source (openai, cartesia ...): the card's buys. Claude calls stay inside the card's Claude limit."""
    out: dict[str, dict] = {}
    for c in paid_calls(p["steps"], scenes_of(p)):
        if not c["source"]:
            continue
        q = out.setdefault(c["source"], {"calls": 0, "usd": 0.0, "what": []})
        q["calls"] += c["calls"] * reels_n
        q["usd"] = round(q["usd"] + c["calls"] * reels_n * c["each_usd"], 4)
        q["what"].append(f"{c['calls'] * reels_n} x {c['step']} ({c['model']})")
    return out


# ---- the runner -------------------------------------------------------------------------------------------------------

class MemoryStore:
    """A reel's data in memory: a try or a rehearsal."""

    def __init__(self, art: dict | None = None):
        self.art = dict(art or {})
        self.items: dict[str, Any] = {}

    def put(self, name: str, value) -> None:
        self.art[name] = value

    def get_item(self, key: str):
        return self.items.get(key)

    def put_item(self, key: str, value) -> None:
        self.items[key] = value


@dataclass
class Run:
    rt: adapters.Rt
    store: Any
    trace: list[dict] = field(default_factory=list)
    live: frozenset[str] | None = None  # a live test: the capabilities that call their provider; the rest get their stand-ins (None: all)


def _rt(run: Run, capability: str | None) -> adapters.Rt:
    """Where a unit runs: the run's own place, or its rehearsal twin (same folder, same spend list) for a capability a live test answers with
    stand-ins. Code units always run for real."""
    if run.live is None or capability is None or capability in run.live or run.rt.mode != "live":
        return run.rt
    return replace(run.rt, mode="rehearse")


def short(v, depth: int = 0):
    """A value small enough to show: long text cut, long lists shortened."""
    if isinstance(v, str):
        return v if len(v) <= 600 else v[:600] + f"… ({len(v)} characters)"
    if isinstance(v, list):
        return [short(x, depth + 1) for x in v[:12]] + ([f"… {len(v) - 12} more"] if len(v) > 12 else [])
    if isinstance(v, dict):
        return {k: (short(x, depth + 1) if depth < 5 else "…") for k, x in list(v.items())[:40]}
    if isinstance(v, BaseModel):
        return short(v.model_dump(), depth)
    return v


def _unit(run: Run, st: dict, scope: dict, key: str, work: Path, i: int, n: int):
    u = UNITS[st["unit"]]
    try:
        inp = {r: scope[r] for r in u.reads}
    except KeyError as e:
        raise ValueError(f"{st['label']}: {e.args[0]} is missing") from None
    inp.update({r: scope[r] for r in u.uses if scope.get(r) is not None})
    work.mkdir(parents=True, exist_ok=True)
    t0, spent0 = time.monotonic(), len(run.rt.spent)
    rt = _rt(run, u.capability)

    def call(v: int, k: str):
        return u.run(Call(u, rt, st["params"], inp, k, work, st.get("model"), i, n, v))
    entry = {"step": st["label"], "unit": u.name, "item": i if st.get("for_each") or n > 1 else None, **({"stand_in": True} if rt.mode != run.rt.mode else {})}
    try:
        if st.get("candidates", 1) > 1:
            cands = [call(v, f"{key}~{v + 1}") for v in range(st["candidates"])]
            j = UNITS[u.judge]
            pick = j.run(Call(j, _rt(run, j.capability), {}, {**inp, "candidates": cands}, f"{key}~judge", work, st.get("judge"), i, n))
            out = {**cands[pick["pick"]], "candidates": [c.get("path") for c in cands], "picked": pick}
        else:
            out = call(0, key)
    except adapters.Would as w:
        run.trace.append({**entry, "would": w.out})
        raise
    except Exception as e:
        run.trace.append({**entry, "error": str(e)[:300], "ms": int((time.monotonic() - t0) * 1000)})
        raise
    run.trace.append({**entry, "ms": int((time.monotonic() - t0) * 1000), "out": short(out),
                      "usd": round(sum(s["usd"] for s in run.rt.spent[spent0:]), 4)})
    return out


def _one(run: Run, st: dict, scope: dict, key: str, work: Path, i: int, n: int):
    if not st.get("part"):
        return _unit(run, st, scope, key, work, i, n)
    sub = dict(scope)
    for j, inner in enumerate(st["part"]["steps"]):
        sub[inner["out"]] = run_step(run, inner, sub, f"{key}/{j + 1}", work / f"{j + 1}-{inner['unit']}")
    return sub[st["part"]["makes"]]


def run_step(run: Run, st: dict, scope: dict, key: str, work: Path):
    """One step over a reel's data: once, or for each item of its list (each item cached, so a retry redoes only the missing ones). An item
    step reads the item it repeats over and the same item of every other list it reads (the third scene's visual with the third scene)."""
    if not st.get("for_each"):
        return _one(run, st, scope, key, work, 0, 1)
    items = scope.get(st["for_each"])
    if not isinstance(items, list) or not items:
        raise ValueError(f"{st['label']}: there are no {st['for_each']} to work on")
    item, out = ITEM[st["for_each"]], []
    for i, it in enumerate(items):
        sub = {**scope, item: it}
        for r in (*st["reads"], *st["uses"]):
            if r in LIST and r != item and isinstance(scope.get(LIST[r]), list):
                if i >= len(scope[LIST[r]]):
                    raise ValueError(f"{st['label']}: {LIST[r]} has {len(scope[LIST[r]])}, {st['for_each']} has {len(items)}")
                sub[r] = scope[LIST[r]][i]
        k = f"{key}:{i + 1}"
        got = run.store.get_item(k)
        if got is None:
            got = _one(run, st, sub, k, work / f"{i + 1}", i, len(items))
            run.store.put_item(k, got)
        out.append(got)
    return out


def run_flow(run: Run, p: dict, key: str, upto: int | None = None) -> dict:
    """Every step of a checked flow, in order, over the run's store; a step whose result is already stored is skipped."""
    for n, st in enumerate(p["steps"][:upto]):
        if st["out"] in run.store.art:
            continue
        run.store.put(st["out"], run_step(run, st, run.store.art, f"{key}:{n + 1}", run.rt.work / f"{n + 1}-{st['unit'].replace(':', '-')}"))
    return run.store.art


# ---- try a unit, rehearse a flow ----------------------------------------------------------------------------------------

def tries_dir(app: str) -> Path:
    return config.db_path().parent / "tries" / re.sub(r"[^a-z0-9_-]", "", app.lower())


def default_brief(app: str, brief: dict | None = None) -> dict:
    """A brief for a try: the one given, filled from the workspace (its first book and chapter, default channels). `book: None` given outright
    stays: a reel with no book."""
    b = dict(brief or {})
    try:
        cfg = reels.rcfg(app)
    except Exception:
        cfg = {"books": [], "default_channels": []}
    no_book = "book" in b and b["book"] is None  # asked for outright: a reel of its own subject
    if not b.get("book") and not no_book and cfg["books"]:
        b["book"] = cfg["books"][0]["slug"]
    if not b.get("book") and not no_book:
        raise ValueError("Name a book: this workspace has none with a finished film and poster.")
    b.setdefault("channels", list(cfg.get("default_channels") or []))
    b.setdefault("angle", "")
    return {"day": 1, "reel": 0, "of": 1, **b}


def _new_try(app: str, what: str) -> tuple[str, Path]:
    tid = f"{time.strftime('%Y%m%d-%H%M%S')}-{what}-{uuid.uuid4().hex[:6]}"
    return tid, tries_dir(app) / tid


def files_of(work: Path, app: str, tid: str) -> list[dict]:
    root = tries_dir(app) / tid
    return [{"path": str(f.relative_to(root)), "bytes": f.stat().st_size} for f in sorted(work.rglob("*"))
            if f.is_file() and f.suffix in (".png", ".jpg", ".mp3", ".mp4", ".txt", ".json")][:200]


def examples(conn, app: str, name: str, brief: dict, work: Path) -> dict:
    """Inputs for a unit tried on its own: a free rehearsal of the built-in flow (the film flow for a film unit) up to what the unit reads,
    the first item of every list as the item."""
    u = UNITS[name]
    base = plan(preset("film_voice" if name == "pick_moment" else "images_voice"))
    run = Run(adapters.Rt(conn, app, "rehearse", work), MemoryStore({"brief": brief}))
    want = {LIST.get(r, r) for r in (*u.reads, *u.uses)} - {"brief"}
    for n, st in enumerate(base["steps"]):
        if want <= set(run.store.art):
            break
        run_flow(run, base, "example", n + 1)
    art = run.store.art
    out = {r: art[r] for r in (*u.reads, *u.uses) if r in art}
    out.update({r: art[LIST[r]][0] for r in (*u.reads, *u.uses) if r in LIST and art.get(LIST[r])})
    return out


def try_unit(conn, app: str, name: str, *, params: dict | None = None, model: dict | None = None, candidates: int = 1, judge: dict | None = None,
             inputs: dict | None = None, brief: dict | None = None, mode: str = "rehearse", accept_usd: float = 0.0) -> dict:
    """Run one unit on its own: `rehearse` (free stand-ins, real files), `dry` (the exact request it would send and its worst cost, nothing
    called) or `live` (the real provider, only when `accept_usd` covers its worst cost). Inputs default to a rehearsal of the built-in flow.
    Raises KeyError (no such unit) or ValueError in plain words."""
    u = UNITS.get(name)
    if u is None or u.hidden:
        raise KeyError(name)
    if mode not in ("rehearse", "dry", "live"):
        raise ValueError("mode is rehearse, dry or live")
    step = plan(FlowSpec(name="try", kind="part", steps=[StepSpec(unit=name, params=params or {}, model=model, candidates=candidates, judge=judge)]))["steps"][0]
    tid, work = _new_try(app, name)
    b = default_brief(app, brief or (inputs or {}).get("brief"))
    given = {**(inputs or {}), "brief": b}
    if missing := [r for r in u.reads if r not in given]:
        given = {**examples(conn, app, name, b, work / "inputs"), **given}
        missing = [r for r in u.reads if r not in given]
    if missing:
        raise ValueError(f"{u.label} needs {', '.join(missing)}")
    worst = sum(c["calls"] * c["each_usd"] for c in paid_calls([step], 1))
    if mode == "live" and accept_usd + 1e-9 < worst:
        raise ValueError(f"This try may cost up to ${worst:.2f}. Accept that amount to run it live.")
    run = Run(adapters.Rt(conn, app, mode, work / "run", accept_usd=accept_usd), MemoryStore(given))
    out = {"id": tid, "unit": name, "label": u.label, "mode": mode, "worst_usd": round(worst, 4), "inputs": short(given), "step": step}
    try:
        out["output"] = short(_one(run, step, given, f"try:{tid}", work / "run", 0, 1))
    except adapters.Would as w:
        out["would"] = w.out
    except Exception as e:  # a try is a sandbox: whatever went wrong is shown, in its own words
        out["error"] = str(e)[:600] or type(e).__name__
    return {**out, "trace": run.trace, "spent": run.rt.spent, "files": files_of(work, app, tid)}


def rehearse_flow(conn, app: str, p: dict, brief: dict | None = None) -> dict:
    """A whole checked flow for $0, in one go: the test below on stand-ins, every code unit run for real, so the reel at the end is a real video
    the checks can read. Shows what each step made, how long it took, and the reel."""
    t, root = new_test(conn, app, p, brief)
    art = run_test(conn, app, t, p, root)
    return {"id": t["id"], "kind": p["kind"], "brief": t["brief"], **({"error": t["error"]} if t["error"] else {}),
            "art": short({k: v for k, v in art.items() if k != "brief"}), "trace": t["trace"], "files": files_of(root, app, t["id"]),
            "video": t["video"], "checked": t["checked"], "rows": t["rows"]}


# ---- test a whole flow, step by step, as it happens ---------------------------------------------------------------------
# A test runs a checked flow from a brief to its checked reel and shows each step as it starts, as each item of a repeated step finishes, and
# as it ends: what it made (the script, each picture, each narration, each clip, the reel), how long it took, what it cost. Its first and last
# steps are stand-ins: the source decode answers with a plain example (a test does not read the Market tab) and booking says where the reel
# would go, books nothing and posts nothing. Every step between runs on stand-ins ($0), or live for the capabilities the owner picks, inside
# the amount they accepted. It runs in the background, one at a time per workspace, and writes its progress to `test.json` in its own try
# folder, where the media route serves its files.

TEST_FILE = "test.json"
MEDIA = (".png", ".jpg", ".mp3", ".mp4")
_TESTS: dict[str, tuple[str, threading.Thread]] = {}  # the tests this engine is running: id -> (workspace, thread)
_LOCK = threading.Lock()


class Stopped(Exception):
    """The owner stopped a test: it ends after the call running now, and nothing after it runs."""


def mock_source(brief: dict) -> dict:
    """A test's stand-in for the market decode: one plain example of the shape the writer is given, so a test checks what the template makes
    from a brief and never depends on what the Market tab holds."""
    return {"pattern": None, "basis": "a test stand-in: the Market tab is not read", "mock": True,
            "examples": [{"item": "stand-in", "platform": "instagram", "url": "", "views": 0, "length_s": 20, "hook_type": brief.get("hook") or "curiosity",
                          "format": "still", "opening": "a question on screen in the first second", "on_screen": "a few words a scene",
                          "visual": "one clear picture a scene", "beats": ["the question", "the turn", "the answer"], "proof": "one concrete example",
                          "ask": "follow for the next one", "ask_type": "follow", "why": "a stand-in example"}]}


MOCKS: dict[str, Callable[[dict], dict]] = {"source": mock_source}  # what a test answers with a stand-in instead of running the step that makes it


def mock_booking(art: dict, brief: dict) -> dict:
    """A test's stand-in for booking: where the reel would go, with which caption. Nothing is booked, posted or measured."""
    script, checked = art.get("script") or {}, art.get("checked") or {}
    if not checked.get("passed") or not script.get("posts"):
        return {"would_book": [], "note": "Nothing would be booked: the check held the reel."}
    caps, heads = reels.captions(script), reels.titles(script)
    return {"would_book": [{"channel": c, "caption": caps.get(c), **({"title": heads[c]} if heads.get(c) else {})} for c in brief.get("channels") or []],
            "note": "A stand-in: nothing was booked or posted, and nothing will be measured."}


def _caps(st: dict) -> list[str]:
    """The capabilities a step asks for (every step of its part, and its judge when it makes candidates)."""
    out = set()
    for x in walk([st]):
        if x.get("part"):
            continue
        u = UNITS[x["unit"]]
        out |= {u.capability} if u.capability else set()
        out |= {UNITS[u.judge].capability} if u.judge and (x.get("candidates") or 1) > 1 else set()
    return sorted(out)


def _rows(p: dict, mode: str, live: set[str]) -> list[dict]:
    """A row for each thing the test shows, in run order: the brief it is given, each step, and booking when the flow books."""
    rows = [{"key": "input", "label": "The brief" if p["kind"] == "reel" else "What the part is given", "runs": "mock", "state": "waiting"}]
    for n, st in enumerate(p["steps"], 1):
        caps = _caps(st)
        on = [c for c in caps if mode == "live" and c in live]
        runs = "mock" if st["out"] in MOCKS else "code" if not caps else "live" if on == caps else "part live" if on else "stand-in"
        rows.append({"key": f"step-{n}", "n": n, "label": st["label"], "unit": st["unit"], "makes": st["out"], "for_each": st["for_each"],
                     "caps": caps, "live": on, "runs": runs, "dir": f"{n}-{st['unit'].replace(':', '-')}", "state": "waiting"})
    if p["kind"] == "reel" and p["book"]:
        rows.append({"key": "book", "label": "Book on the card's channels", "unit": "reels.book", "runs": "mock", "state": "waiting"})
    return rows


def _media(value, root: Path) -> list[dict]:
    """The files a step's result points at inside the test's folder, in order, each with its item and its words (a narration, a prompt)."""
    out: list[dict] = []
    base = root.resolve()

    def look(v, item):
        if isinstance(v, list):
            for i, x in enumerate(v):
                look(x, i if item is None else item)
        elif isinstance(v, dict) and isinstance(v.get("path"), str) and v["path"].endswith(MEDIA):
            f = Path(v["path"]).resolve()
            if base in f.parents and f.is_file():
                words = v.get("text") or v.get("prompt")
                out.append({"path": str(f.relative_to(base)), "item": item, **({"text": words[:400]} if isinstance(words, str) else {})})
    look(value, None)
    return out[:60]


def _save(root: Path, t: dict) -> None:
    tmp = root / f".{TEST_FILE}"
    tmp.write_text(json.dumps(t, default=str))
    tmp.replace(root / TEST_FILE)  # a reader sees the whole old state or the whole new one


def new_test(conn, app: str, p: dict, brief: dict | None = None, *, mode: str = "rehearse", live: list[str] | None = None,
             accept_usd: float = 0.0, name: str = "") -> tuple[dict, Path]:
    """A test set up and checked, not started: its folder, its brief, a row for each step and the most a live one may cost. `live` names the
    capabilities that call their provider in a live test (none given: all the flow uses). Raises ValueError in plain words."""
    if mode not in ("rehearse", "live"):
        raise ValueError("A test runs on stand-ins ($0) or live.")
    caps = sorted({c for st in p["steps"] for c in _caps(st)})
    chosen: set[str] = set()
    if mode == "live":
        chosen = set(caps if live is None else live)
        if bad := sorted(chosen - set(adapters.CAPABILITIES)):
            raise ValueError(f"{', '.join(bad)} is not something a step asks a model for.")
        chosen &= set(caps)
        if not chosen:
            raise ValueError("Choose at least one step to run live, or test it on stand-ins for $0.")
        if db.get_setting(conn, "stop") == "1":
            raise ValueError("The stop switch is on, so nothing live starts. Test it on stand-ins for $0, or turn the switch off.")
    calls = [c for c in paid_calls(p["steps"], scenes_of(p) if p["kind"] == "reel" else 1) if c["capability"] in chosen]
    worst = round(sum(c["calls"] * c["each_usd"] for c in calls), 4)
    if mode == "live" and accept_usd + 1e-9 < worst:
        raise ValueError(f"This test may cost up to ${worst:.2f}. Accept that amount to run it live.")
    b = default_brief(app, brief)
    tid, root = _new_try(app, "test")
    root.mkdir(parents=True)
    t = {"id": tid, "app": app, "name": name, "kind": p["kind"], "book": bool(p["book"]), "mode": mode, "live": sorted(chosen),
         "accept_usd": round(accept_usd, 4), "worst_usd": worst, "state": "running", "started_at": db.iso(), "finished_at": None, "brief": b,
         "rows": _rows(p, mode, chosen), "spent_usd": 0.0, "error": None, "video": None, "checked": None, "trace": []}
    _save(root, t)
    return t, root


class _Watched(MemoryStore):
    """A test's store: says when each item of a repeated step is finished, so the test can show it."""

    def __init__(self, art: dict, on_item: Callable[[], None]):
        super().__init__(art)
        self.on_item = on_item

    def put_item(self, key: str, value) -> None:
        super().put_item(key, value)
        self.on_item()


def run_test(conn, app: str, t: dict, p: dict, root: Path) -> dict:
    """Run a set-up test to its end, writing its progress to the test's file as it goes: a step starts, each item of a repeated step finishes,
    a step ends (what it made, its files, how long it took, what it cost). A step that fails ends the test there, with its reason. Returns
    what the flow made."""
    rows = {r["key"]: r for r in t["rows"]}
    rt = adapters.Rt(conn, app, "live" if t["mode"] == "live" else "rehearse", root, accept_usd=t["accept_usd"])
    at: dict = {}  # the step running now: its row and the key its items are cached under

    def save() -> None:
        t["spent_usd"] = round(sum(s["usd"] for s in rt.spent), 4)
        t["trace"] = list(run.trace)  # each call; its output is already cut short
        _save(root, t)

    def item_done() -> None:
        if row := at.get("row"):
            row["items"]["done"] += 1
            row["media"] = _media([v for k, v in store.items.items() if k.startswith(f"{at['key']}:")], root)
            row["usd"] = round(sum(s["usd"] for s in rt.spent[at["spent"]:]), 4)
            save()
        if (root / "stop").exists():
            raise Stopped()

    store = _Watched({"brief": t["brief"]}, item_done)
    run = Run(rt, store, live=frozenset(t["live"]) if t["mode"] == "live" else None)
    try:
        if p["kind"] == "part":
            got = examples(conn, app, "render_clip" if "clip" in p["makes"] else "stitch", t["brief"], root / "inputs")
            store.art.update({k: v for k, v in got.items() if k in p["inputs"]})
            if missing := [x for x in p["inputs"] if x not in store.art]:
                raise ValueError(f"no example for {', '.join(missing)}")
        rows["input"].update(state="done", out=short(store.art), media=_media(list(store.art.values()), root))
        save()
        for n, st in enumerate(p["steps"], 1):
            if (root / "stop").exists():
                raise Stopped()
            row, t0 = rows[f"step-{n}"], time.monotonic()
            at.update(row=row if st["for_each"] else None, key=f"test:{t['id']}:{n}", spent=len(rt.spent))
            row.update(state="running", started_at=db.iso(), **({"items": {"done": 0, "of": len(store.art.get(st["for_each"]) or [])}} if st["for_each"] else {}))
            save()
            try:
                value = MOCKS[st["out"]](t["brief"]) if st["out"] in MOCKS else run_step(run, st, store.art, at["key"], root / row["dir"])
            except Stopped:
                row.update(state="stopped", ms=int((time.monotonic() - t0) * 1000))
                raise
            except Exception as e:
                row.update(state="error", error=config.redact(str(e))[:600] or type(e).__name__, ms=int((time.monotonic() - t0) * 1000))
                raise
            store.put(st["out"], value)
            row.update(state="done", out=short(value), media=_media(value, root), ms=int((time.monotonic() - t0) * 1000),
                       usd=round(sum(s["usd"] for s in rt.spent[at["spent"]:]), 4))
            save()
        if "book" in rows:
            rows["book"].update(state="done", out=mock_booking(store.art, t["brief"]))
        t["state"] = "done"
    except Stopped:
        t.update(state="stopped", error="Stopped before the end, as you asked.")
    except Exception as e:  # a test is a sandbox: whatever went wrong is shown on its step, in its own words
        t.update(state="stopped", error=config.redact(str(e))[:600] or type(e).__name__)
    for r in t["rows"]:
        if r["state"] in ("waiting", "running"):
            r["state"] = "skipped" if r["state"] == "waiting" else "stopped"
    art = store.art
    video = art.get("video")
    t.update(finished_at=db.iso(), checked=art.get("checked"),
             video=_media(video, root)[0]["path"] if isinstance(video, dict) and _media(video, root) else None)
    save()
    return art


def _background(app: str, t: dict, p: dict, root: Path) -> None:
    conn = db.connect()
    try:
        run_test(conn, app, t, p, root)
    except Exception as e:  # never leave a test saying it runs
        t.update(state="stopped", error=f"{type(e).__name__}: {config.redact(str(e))[:300]}", finished_at=db.iso())
        _save(root, t)
    finally:
        conn.close()
        with _LOCK:
            _TESTS.pop(t["id"], None)


def start_test(conn, app: str, p: dict, brief: dict | None = None, *, mode: str = "rehearse", live: list[str] | None = None,
               accept_usd: float = 0.0, name: str = "") -> dict:
    """Set up a test and run it in the background, one at a time per workspace. Answers at once with its first state; `test_state` reads its
    progress. Raises ValueError in plain words."""
    with _LOCK:
        if any(a == app and th.is_alive() for a, th in _TESTS.values()):
            raise ValueError("A test is already running in this workspace. Wait for it to end, or stop it.")
        t, root = new_test(conn, app, p, brief, mode=mode, live=live, accept_usd=accept_usd, name=name)
        first = json.loads(json.dumps(t, default=str))
        th = threading.Thread(target=_background, args=(app, t, p, root), daemon=True, name=f"test-{t['id']}")
        _TESTS[t["id"]] = (app, th)
        th.start()
    return first


def _test_root(app: str, tid: str) -> Path:
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-test-[0-9a-f]{6}", tid):
        raise KeyError(tid)
    root = tries_dir(app) / tid
    if not (root / TEST_FILE).is_file():
        raise KeyError(tid)
    return root


def test_state(app: str, tid: str) -> dict:
    """A test's progress as last written. One that says it runs but is not running in this engine stopped with it (a restart)."""
    root = _test_root(app, tid)
    t = json.loads((root / TEST_FILE).read_text())
    if t.get("state") == "running" and tid not in _TESTS:
        t.update(state="stopped", error="The engine stopped while this test ran (a restart?). Start it again.")
        for r in t["rows"]:
            if r["state"] in ("waiting", "running"):
                r["state"] = "skipped" if r["state"] == "waiting" else "stopped"
    return t


def stop_test(app: str, tid: str) -> dict:
    """Ask a running test to stop: it ends after the call running now (a model call is not cut off half way) and runs nothing after it."""
    root = _test_root(app, tid)
    (root / "stop").write_text(db.iso())
    return test_state(app, tid)


def try_file(app: str, tid: str, rel: str) -> Path:
    """A file a try made, for the media route: only inside that try's folder."""
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-z_]+-[0-9a-f]{6}", tid):
        raise KeyError(tid)
    root = (tries_dir(app) / tid).resolve()
    f = (root / rel).resolve()
    if root not in f.parents or not f.is_file():
        raise KeyError(rel)
    return f


def clean_tries(app: str, keep: int = 30) -> int:
    """Remove all but the newest `keep` tries of a workspace."""
    root = tries_dir(app)
    old = sorted((d for d in root.iterdir() if d.is_dir() and d.name not in _TESTS), reverse=True)[keep:] if root.is_dir() else []  # a running test stays
    for d in old:
        shutil.rmtree(d, ignore_errors=True)
    return len(old)
