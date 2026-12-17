"""Blocks: the library's reusable pieces. A block is one unit (cc/units.py) with its settings saved under a name: its params, its model, its
candidates and judge. "Warm painted pictures, 3 candidates", "Calm narrator", "Long reel, 40 to 50 s". Blocks are what templates and parts are
built from; the builder adds one as a step.

  versions   every save is a new version; nothing is ever edited in place. A block's unit is fixed for life (a new unit is a new block).
  pinned     a template or part names a block with the version it was saved with (`unit: "block:<id>", version: n`), so a later version
             changes nothing until the owner moves it there. `upgrade` moves every template and part on an older version to the newest one,
             each as a new version of its own, checked first; one that no longer fits is left as it was and named.
  checked    a block's settings are checked against its unit when saved, and again whenever it is listed (a unit's code can change).
  where used every template and part whose newest version uses a block, and the version it is on. A block in use cannot be archived.
  overrides  a step may change any of a block's settings for that flow alone (cc/flows.py: the step's own, then the block's, then the unit's).

Cards are never touched: a card carries the resolved steps it was made with, and changes only through a new yes."""
import json
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from cc import db, flows
from cc.units import UNITS

BLOCK = flows.BLOCK
GROUPS = {"source": "Read", "script": "Write", "scenes": "Write", "visual": "Picture", "voice": "Voice", "clip": "Video", "video": "Video",
          "checked": "Check"}  # the library's shelves, by what a unit makes
TAG = re.compile(r"^[a-z0-9][a-z0-9 -]{0,23}$")


class BlockSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=3, max_length=60)
    note: str = Field(default="", max_length=400)
    tags: list[str] = Field(default_factory=list, max_length=6)
    params: dict = Field(default_factory=dict)
    model: dict | None = None
    candidates: int = Field(1, ge=1, le=4)
    judge: dict | None = None

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        out = list(dict.fromkeys(t.strip().lower() for t in v if t.strip()))
        if bad := [t for t in out if not TAG.match(t)]:
            raise ValueError(f"a tag is a short word or two: {', '.join(bad)}")
        return out


def group_of(unit: str) -> str:
    u = UNITS.get(unit)
    return GROUPS.get(u.makes, "Other") if u else "Other"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "block"


def _row(r) -> dict:
    s = json.loads(r["settings"])
    return {"id": r["id"], "version": r["version"], "unit": r["unit"], "group": group_of(r["unit"]), "name": r["name"], "note": r["note"] or "",
            "tags": json.loads(r["tags"] or "[]"), "params": s.get("params") or {}, "model": s.get("model"), "candidates": s.get("candidates") or 1,
            "judge": s.get("judge"), "archived": bool(r["archived"]), "created_at": r["created_at"]}


def get(conn, app: str, bid: str, version: int | None = None) -> dict | None:
    sql = "SELECT * FROM block WHERE app=? AND id=?" + (" AND version=?" if version else "") + " ORDER BY version DESC LIMIT 1"
    r = conn.execute(sql, (app, bid, version) if version else (app, bid)).fetchone()
    return _row(r) if r else None


def versions(conn, app: str, bid: str) -> list[dict]:
    return [_row(r) for r in conn.execute("SELECT * FROM block WHERE app=? AND id=? ORDER BY version DESC", (app, bid))]


def listing(conn, app: str, archived: bool = False) -> list[dict]:
    """The newest version of each block, by name."""
    rows = conn.execute("SELECT b.* FROM block b JOIN (SELECT id, MAX(version) v FROM block WHERE app=? GROUP BY id) m ON m.id=b.id AND m.v=b.version "
                        "WHERE b.app=? ORDER BY b.name", (app, app)).fetchall()
    return [_row(r) for r in rows if archived or not r["archived"]]


def lookup(conn, app: str):
    """`plan`'s view of the blocks: a block's version by id (its newest when the version is None). An archived block still resolves, so a
    template saved before it was archived keeps checking; the builder offers only the ones in use."""
    def find(bid: str, version: int | None) -> dict | None:
        return get(conn, app, bid, version)
    return find


def settled(b: dict) -> dict:
    """A block's settings checked against its unit as it is today: {ok, problem?, params (all, defaults filled)}."""
    try:
        params, _, _ = flows.settle(b["unit"], b["params"], b["model"], b["candidates"], b["judge"], b["name"])
        return {"ok": True, "effective": params}
    except ValueError as e:
        return {"ok": False, "problem": str(e), "effective": b["params"]}


def _stored(spec: BlockSpec) -> dict:
    """What a version keeps: params that differ from the unit's defaults, and only the choices made. Checked first (raises ValueError)."""
    params, _, _ = flows.settle(spec.unit, spec.params, spec.model, spec.candidates, spec.judge, spec.name)
    defaults = UNITS[spec.unit].params().model_dump()
    out = {"params": {k: v for k, v in params.items() if defaults.get(k) != v}, "candidates": spec.candidates}
    if spec.model:
        out["model"] = spec.model
    if spec.candidates > 1 and spec.judge:
        out["judge"] = spec.judge
    return out


def save(conn, app: str, body: dict, bid: str | None = None) -> dict:
    """A new block (bid None) or a new version of one. Checked against its unit first; refused when nothing changed, when it would change
    the block's unit, or when another block has the name. Raises ValueError (in plain words) or KeyError (no such block)."""
    try:
        spec = BlockSpec.model_validate(body)
    except ValidationError as e:
        raise ValueError(flows.errors(e, "block")) from None
    settings = _stored(spec)
    with db.tx(conn):
        if bid is None:
            base, bid, n = _slug(spec.name), _slug(spec.name), 2
            while conn.execute("SELECT 1 FROM block WHERE app=? AND id=?", (app, bid)).fetchone():
                bid, n = f"{base}-{n}", n + 1
            version = 1
        else:
            last = get(conn, app, bid)
            if last is None:
                raise KeyError(bid)
            if last["unit"] != spec.unit:
                raise ValueError(f"{last['name']} is a block of {last['unit']}; a block keeps its unit. Save it as a new block.")
            same = {k: last[k] for k in ("name", "note", "tags")} == {"name": spec.name, "note": spec.note, "tags": spec.tags} and \
                {"params": last["params"], "candidates": last["candidates"], **({"model": last["model"]} if last["model"] else {}),
                 **({"judge": last["judge"]} if last["judge"] else {})} == settings
            if same:
                raise ValueError(f"Nothing changed: this is {last['name']} version {last['version']} already.")
            version = last["version"] + 1
        if any(x["name"].lower() == spec.name.lower() and x["id"] != bid for x in listing(conn, app, archived=True)):
            raise ValueError(f"Another block is already called {spec.name!r}.")
        conn.execute("INSERT INTO block(id,app,version,unit,name,note,tags,settings,archived,created_at) VALUES(?,?,?,?,?,?,?,?,0,?)",
                     (bid, app, version, spec.unit, spec.name, spec.note, json.dumps(spec.tags), json.dumps(settings), db.iso()))
    return get(conn, app, bid)


def usage(conn, app: str, bid: str | None = None) -> dict[str, list[dict]]:
    """Where each block is used: the templates and parts (their newest version, not archived) with a step on it, and the version each is on."""
    from cc import recipes
    out: dict[str, list[dict]] = {}
    newest = {b["id"]: b["version"] for b in listing(conn, app, archived=True)}
    for r in recipes.listing(conn, app, family=None):
        for n, s in enumerate(r["steps"], 1):
            ref = s.get("unit", "")
            if not ref.startswith(BLOCK) or (bid and ref[len(BLOCK):] != bid):
                continue
            b = ref[len(BLOCK):]
            on = s.get("version") or newest.get(b)
            out.setdefault(b, []).append({"id": r["id"], "name": r["name"], "kind": r["kind"], "version": r["version"], "step": n,
                                          "on": on, "behind": bool(on and newest.get(b) and on < newest[b])})
    return out


def archive(conn, app: str, bid: str, archived: bool = True) -> dict:
    """Hide a block from the library (its versions stay; templates saved with it keep checking). Refused while a template or part uses it."""
    b = get(conn, app, bid)
    if b is None:
        raise KeyError(bid)
    if archived and (users := usage(conn, app, bid).get(bid)):
        raise ValueError(f"{b['name']} is used by {', '.join(sorted({u['name'] for u in users}))}. Move them off it first.")
    conn.execute("UPDATE block SET archived=? WHERE app=? AND id=?", (int(archived), app, bid))
    return get(conn, app, bid)


def upgrade(conn, app: str, bid: str) -> dict:
    """Move every template and part on an older version of the block to its newest: each a new version of its own, checked before it is
    saved. One that no longer fits stays where it was and is named with the reason. Cards are not touched."""
    from cc import recipes
    b = get(conn, app, bid)
    if b is None:
        raise KeyError(bid)
    moved, kept = [], []
    for u in usage(conn, app, bid).get(bid, []):
        if not u["behind"] or any(x["id"] == u["id"] for x in moved + kept):
            continue
        r = recipes.get(conn, app, u["id"])
        steps = [{**s, "version": b["version"]} if s.get("unit") == f"{BLOCK}{bid}" else s for s in r["steps"]]
        try:
            new = recipes.save(conn, app, {"name": r["name"], "note": r["note"], "kind": r["kind"], "book": r["book"], "steps": steps}, r["id"])
            moved.append({"id": new["id"], "name": new["name"], "version": new["version"]})
        except ValueError as e:
            kept.append({"id": r["id"], "name": r["name"], "problem": str(e)})
    return {"block": b, "moved": moved, "kept": kept}


def shelf(conn, app: str) -> list[dict]:
    """The library's blocks for the catalog: each newest version with its history, where it is used, and whether it still checks."""
    used = usage(conn, app)
    out = []
    for b in listing(conn, app, archived=True):
        history = versions(conn, app, b["id"])
        out.append({**b, **settled(b), "used_by": used.get(b["id"], []),
                    "history": [{k: h[k] for k in ("version", "name", "note", "tags", "params", "model", "candidates", "judge", "created_at")} for h in history]})
    return out
