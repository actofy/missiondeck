"""Describe a block in words; a model proposes it; code checks it; the owner saves it.

The model sees every unit's contract (what it reads and makes, who does the work, its settings and their limits) and answers in a fixed shape:
either a block of one of those units, or "no unit does this" with the unit that would. A proposed block is checked exactly as a saved one is
(cc/blocks.py), and nothing is saved here: the Library opens it as a draft. A missing unit is code, so it can only become an engineering card
the owner approves (cc/product.py `quick_fix`), never something the model adds at run time."""
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from cc import blocks, config, flows, llm, product
from cc.units import TYPES, UNITS

KEY = "block-draft"           # the workspace may name its own prompt for this (config.prompt_name); else the product's default below
DEFAULT_PROMPT = "cc/block-draft.md"


class Setting(BaseModel):
    key: str = Field(max_length=40)
    value: str | float | bool


class DraftBlock(BaseModel):
    unit: str = Field(max_length=40)
    name: str = Field(max_length=60)
    note: str = Field("", max_length=400)
    tags: list[str] = Field(default_factory=list, max_length=6)
    settings: list[Setting] = Field(default_factory=list, max_length=12)
    candidates: int = Field(1, ge=1, le=4)


class MissingUnit(BaseModel):
    name: str = Field(min_length=3, max_length=40)       # snake_case, like the units
    label: str = Field(min_length=3, max_length=60)
    what: str = Field(min_length=10, max_length=400)
    reads: list[str] = Field(max_length=6)
    makes: str = Field(min_length=2, max_length=40)
    capability: Literal["text", "vision", "image", "speech", "video", "code"]
    settings: list[str] = Field(default_factory=list, max_length=8)  # the settings it would need, in words


class Proposal(BaseModel):
    fits: bool                                           # an existing unit can do it
    why: str = Field(max_length=600)
    block: DraftBlock | None = None
    missing: MissingUnit | None = None


def prompt_for(app: str) -> str:
    """The workspace's own prompt for drafting blocks when it has one, else the product's default."""
    name = config.prompt_name(app, KEY)
    try:
        llm.resolve_prompt(name)
        return name
    except llm.PromptUnavailable:
        return DEFAULT_PROMPT


def _value(v, schema: dict):
    """A setting as the unit's schema wants it: the model sends numbers as floats and may quote them."""
    t = schema.get("type")
    if t == "integer" and isinstance(v, (float, str)):
        try:
            f = float(v)
            return int(f) if f.is_integer() else v
        except ValueError:
            return v
    if t == "number" and isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return v
    if t == "boolean" and isinstance(v, str) and v.lower() in ("true", "false"):
        return v.lower() == "true"
    return v


def catalog(app: str) -> list[dict]:
    """What the model may choose from: the units a flow can place, with their settings' limits."""
    keep = ("name", "label", "what", "reads", "uses", "makes", "per", "capability", "judge", "params", "defaults")
    return [{k: c[k] for k in keep} for u in UNITS.values() if not u.hidden for c in [u.contract(app)]]


def draft(conn, app: str, ask: str) -> dict:
    """{kind: "block", block, why, problem?} (the block body the Library opens, not saved) or {kind: "missing", missing, why}.
    Raises ValueError for a description that is too short or too long."""
    ask = (ask or "").strip()
    if not 10 <= len(ask) <= 600:
        raise ValueError("Describe the block in 10 to 600 characters.")
    payload = {"ask": ask, "units": catalog(app), "data": TYPES,
               "blocks": [{"name": b["name"], "unit": b["unit"]} for b in blocks.listing(conn, app)]}
    res = llm.call("worker", user_content=json.dumps(payload), prompt_name=prompt_for(app), schema=Proposal, app=app, conn=conn,
                   label="draft a block", max_tokens=4000)
    p = res.parsed if isinstance(res.parsed, Proposal) else Proposal.model_validate(res.parsed)
    u = UNITS.get(p.block.unit) if p.block else None
    if p.fits and p.block and u and not u.hidden:
        props = u.params.model_json_schema().get("properties") or {}
        body = {"unit": u.name, "name": p.block.name.strip(), "note": p.block.note.strip(), "tags": p.block.tags,
                "params": {s.key: _value(s.value, props.get(s.key, {})) for s in p.block.settings},
                "candidates": p.block.candidates if u.judge else 1}
        try:
            spec = blocks.BlockSpec.model_validate(body)
            flows.settle(spec.unit, spec.params, None, spec.candidates, None, spec.name)
            return {"kind": "block", "block": spec.model_dump(exclude={"model", "judge"}), "why": p.why}
        except ValidationError as e:
            return {"kind": "block", "block": body, "why": p.why, "problem": flows.errors(e, "block")}
        except ValueError as e:
            return {"kind": "block", "block": body, "why": p.why, "problem": str(e)}
    if p.missing:
        return {"kind": "missing", "missing": p.missing.model_dump(), "why": p.why}
    raise ValueError("The model proposed neither a block nor a missing unit. Describe it another way.")


def engine_repo(app: str) -> str:
    """The workspace's repository that holds this engine: units are code there."""
    for r in product.repos_for(app):
        if r["path"] and Path(r["path"]).resolve() == config.ROOT.resolve():
            return r["id"]
    raise ValueError("No repository of this workspace is this engine's code. Add it under product.repos in the workspace file to ask for a unit.")


def propose_unit(conn, app: str, missing: dict) -> dict:
    """A waiting engineering card to build the missing unit (no model call). Units are code: the owner approves the work like any other."""
    try:
        m = MissingUnit.model_validate(missing)
    except ValidationError as e:
        raise ValueError(flows.errors(e, "unit")) from None
    if m.name in UNITS:
        raise ValueError(f"There is a unit called {m.name} already. Make a block of it instead.")
    reads = ", ".join(m.reads) or "nothing"
    return product.quick_fix(
        conn, app, kind="pipeline_fix", repo=engine_repo(app), title=f"Add the unit {m.label}"[:90],
        why=f"A block was asked for that no unit can make: {m.what}",
        root_cause=f"No unit reads {reads} and makes {m.makes} with a {m.capability} step.",
        files=["cc/units.py", "tests/test_units.py"],
        plan=[f"Register a unit {m.name} in cc/units.py: reads {reads}, makes {m.makes}, capability {m.capability}.",
              f"Give it settings with limits: {', '.join(m.settings) or 'none'}.",
              "Add any new data type to TYPES and a stand-in for rehearsals.",
              "Test its contract, a rehearsal and a try in tests/test_units.py."],
        severity="medium")
