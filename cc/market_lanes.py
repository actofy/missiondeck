"""Market lanes: the market split into the sources and angles it tracks, each run on its own, each keeping the cards its runs find.

A lane comes from the market settings (`lanes:` in apps/<app>.market.yaml or its saved version), never from code:
    - {id: big-ideas, name: Big ideas, source: youtube, phrases: [stoicism, psychology facts]}
    - {id: instagram, name: Instagram Reels, source: instagram}
With no `lanes`, there is one lane per source: YouTube with every phrase, and one for each paid source in `paid`.

Run live    YouTube: the lane's phrases are swept, gated, decoded and grouped (market.py's own steps, under the market's single flight and a
            spend cap); the kept reels it found that the lane has no card for become cards. A paid source: the priced card for that one
            source goes to the Queue, and its records become the lane's cards once it has run (market.ingest calls `paid_found`).
Suggest     one model call through the prompt brain (brain._ask with the Constitution, the prompt looked up by key) reads the lane's stored
            cards, their patterns and our gaps, and picks up to three reels to build, marking the best. Each pick is a card.
Cards are only added, never replaced. A find card points at the market reel; it never copies YouTube's fields (they are blanked after 30
days). Any card with a decoded source goes on to the Queue through market_make, as every Market card does."""
import hashlib
import json
import re
from typing import Literal

from pydantic import BaseModel, Field

from cc import brain, config, db, llm, market, youtube

KEY = "market-lane-suggest"     # the prompt's key: config.prompt_name gives the workspace's prompt for it
LABEL = "market lane suggest"
RUN_MAX_USD = 0.50              # product defaults when the market settings name none (`lane_run`, `suggest`)
SUGGEST = {"role": "worker", "max_usd": 0.15, "max_tokens": 3000}
LANE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
SOURCES = ("youtube", *market.PAID)
SOURCE_NAMES = {"youtube": "YouTube Shorts", "instagram": "Instagram Reels", "tiktok": "TikTok", "ad_library": "Meta Ad Library"}
CARDS_SHOWN = 48                # cards a lane sends to the screen, newest first; the rest are counted
FINDS_SENT = 30                 # decoded finds Suggest reads, the newest and strongest first
MAX_IDEAS = 3


class Declined(market.Declined):
    """A refusal in plain words."""


# ---- the lanes --------------------------------------------------------------------------------------------------------

def lanes(app: str) -> list[dict]:
    """The lanes in the settings' order: {id, name, source, phrases, paid}. Raises ValueError for a lane the settings get wrong."""
    cfg = market.mcfg(app)
    raw = cfg.get("lanes")
    if not raw:
        raw = [{"id": "youtube", "name": SOURCE_NAMES["youtube"], "source": "youtube", "phrases": market.phrases(cfg)}]
        raw += [{"id": s, "name": SOURCE_NAMES[s], "source": s} for s in market.PAID if ((cfg.get("paid") or {}).get(s) or {}).get("actor")]
    out, seen = [], set()
    for n, lane in enumerate(raw):
        lid, source = str(lane.get("id") or ""), lane.get("source") or "youtube"
        if not LANE_ID.fullmatch(lid) or lid in seen:
            raise ValueError(f"market settings, lane {n + 1}: an id of lower-case letters, digits, - and _ (up to 32), different from the others")
        if source not in SOURCES:
            raise ValueError(f"market settings, lane {lid}: the source is one of {', '.join(SOURCES)}")
        words = [str(q) for q in lane.get("phrases") or []]
        if source == "youtube" and not words:
            raise ValueError(f"market settings, lane {lid}: a YouTube lane needs its search phrases")
        seen.add(lid)
        out.append({"id": lid, "name": str(lane.get("name") or lid)[:60], "source": source, "phrases": words if source == "youtube" else [],
                    "paid": source != "youtube"})
    return out


def lane(app: str, lane_id: str) -> dict:
    for got in lanes(app):
        if got["id"] == lane_id:
            return got
    raise Declined("There is no such lane in the market settings.")


def run_cap(app: str) -> float:
    return float((market.mcfg(app).get("lane_run") or {}).get("max_usd", RUN_MAX_USD))


def suggest_cfg(app: str) -> dict:
    return {**SUGGEST, **(market.mcfg(app).get("suggest") or {})}


def _id(prefix: str, *parts: str) -> str:
    return prefix + hashlib.sha1("|".join(parts).encode()).hexdigest()[:10]


def _locked(src: str) -> str | None:
    """Why a lane cannot run yet, in words; None when it can. Names the key, never its value."""
    if src == "youtube":
        ok = config.secret_or_none("GOOGLE_API_KEY") is not None or youtube.token_path().is_file()
        return None if ok else "Needs a Google API key (GOOGLE_API_KEY) or the YouTube sign-in (cc youtube auth)"
    return None if config.secret_or_none("APIFY_TOKEN") is not None else "Needs an Apify key (APIFY_TOKEN); each run is then a priced card in the Queue"


# ---- runs and cards ---------------------------------------------------------------------------------------------------

def _new_run(conn, app: str, lane_id: str, kind: str, state: str, **fields) -> str:
    started = fields.pop("started_at", None) or db.iso()
    rid = _id("lr_", app, lane_id, kind, started, str(conn.execute("SELECT COUNT(*) FROM market_lane_run").fetchone()[0]))
    row = {"id": rid, "app": app, "lane": lane_id, "kind": kind, "state": state, "started_at": started, **fields}
    conn.execute(f"INSERT INTO market_lane_run({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
    return rid


def _finish(conn, rid: str, **fields) -> None:
    fields.setdefault("finished_at", db.iso())
    conn.execute(f"UPDATE market_lane_run SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?", (*fields.values(), rid))


def _add_finds(conn, app: str, lane_id: str, rid: str, item_ids: list[str]) -> int:
    """A find card for each reel the lane has none for. Returns how many were added."""
    now, added = db.iso(), 0
    for iid in item_ids:
        added += conn.execute("INSERT OR IGNORE INTO market_lane_card(id,app,lane,run_id,kind,source_kind,ref,created_at) VALUES(?,?,?,?,'find','reel',?,?)",
                              (_id("lc_", app, lane_id, "find", iid), app, lane_id, rid, iid, now)).rowcount
    return added


def _lane_items(conn, app: str, ln: dict, since: str | None = None) -> list[str]:
    """The reels that belong to a lane, strongest first: kept YouTube reels found by its phrases, or every record of its paid source."""
    when = " AND fetched_at>=?" if since else ""
    if ln["source"] == "youtube":
        q = f"SELECT id FROM market_item WHERE app=? AND platform='youtube' AND kept=1 AND query IN ({','.join('?' * len(ln['phrases']))}){when} ORDER BY outlier DESC, views DESC, id"
        args = (app, *ln["phrases"], *((since,) if since else ()))
    else:
        q = f"SELECT id FROM market_item WHERE app=? AND platform=?{when} ORDER BY COALESCE(outlier, 0) DESC, views DESC, id"
        args = (app, ln["source"], *((since,) if since else ()))
    return [r["id"] for r in conn.execute(q, args)]


def seed(conn, app: str, ln: dict) -> int:
    """A lane that has never run starts with what is already stored, as one "stored" run, so it does not open empty. Returns cards added."""
    if conn.execute("SELECT 1 FROM market_lane_run WHERE app=? AND lane=? AND kind IN ('stored','live','paid')", (app, ln["id"])).fetchone():
        return 0
    ids = _lane_items(conn, app, ln)
    if not ids:
        return 0
    first, last = conn.execute(f"SELECT MIN(first_seen), MAX(fetched_at) FROM market_item WHERE id IN ({','.join('?' * len(ids))})", ids).fetchone()
    rid = _new_run(conn, app, ln["id"], "stored", "done", started_at=first or db.iso(), finished_at=last or db.iso(), found=len(ids),
                   note="Stored before the lanes: the reels already kept for this lane")
    added = _add_finds(conn, app, ln["id"], rid, ids)
    conn.execute("UPDATE market_lane_run SET added=? WHERE id=?", (added, rid))
    return added


def seed_all(conn) -> list[str]:
    """Seed every lane of every workspace with market settings (the migration). The lines it changed."""
    lines = []
    for app in sorted(config.apps()):
        if not market.configured(app):
            continue
        try:
            mine = lanes(app)
        except ValueError as e:  # wrong lane settings never block the other migrations; the screen says what is wrong
            lines.append(f"{app}: lanes not seeded ({e})")
            continue
        for ln in mine:
            if n := seed(conn, app, ln):
                lines.append(f"{app}/{ln['id']}: {n} stored reels became the lane's first cards")
    return lines


def _running_lane(conn, app: str) -> str | None:
    """The lane whose live run is going now (the market's single flight), else None."""
    if not market.running(market.run_state(conn, app)):
        return None
    r = conn.execute("SELECT lane FROM market_lane_run WHERE app=? AND kind='live' AND state='running' ORDER BY started_at DESC LIMIT 1", (app,)).fetchone()
    return r["lane"] if r else None


def start_run(conn, app: str, lane_id: str) -> dict:
    """Run live. YouTube: claim the market's single flight, record the run and hand it to the worker; answers at once.
    A paid source: the priced card for that source, waiting in the Queue for the owner's yes."""
    ln = lane(app, lane_id)
    if why := _locked(ln["source"]):
        raise Declined(why + ".")
    if ln["paid"]:
        out = market.propose_pull(conn, app, only=ln["source"])
        if not out.get("ok"):
            raise Declined(out.get("reason") or "The priced card could not be made.")
        rid = _new_run(conn, app, ln["id"], "paid", "waiting", mission_id=out["id"], spent_usd=0.0,
                       note=f"A priced card waits for your yes in the Queue, at most ${out['max_usd']:.2f}")
        return {"ok": True, "state": "waiting", "run_id": rid, "mission_id": out["id"], "max_usd": out["max_usd"]}
    seed(conn, app, ln)
    market.claim(conn, app)
    rid = _new_run(conn, app, ln["id"], "live", "running")
    from cc import buttons
    return {"ok": True, "state": "running", "run_id": rid, "job": buttons.add_lane_run(app, ln["id"], rid), "max_usd": run_cap(app)}


def run(app: str, lane_id: str, rid: str) -> dict:
    """The worker's part of a YouTube lane run, on its own connection: sweep the lane's phrases, gate, decode the lane's new reels and group
    them, under one cap; then the kept reels found that the lane has no card for become cards. The run row always ends done or stopped."""
    conn = db.connect()
    try:
        ln, cap = lane(app, lane_id), run_cap(app)
        started = conn.execute("SELECT started_at FROM market_lane_run WHERE id=?", (rid,)).fetchone()["started_at"]
        spent = {"decode": 0.0}

        def decode(c, a):
            out = market.decode(c, a, max_usd=cap, queries=ln["phrases"])
            spent["decode"] = out["spent_usd"]
            return out
        steps = {"sweep": lambda c, a: market.sweep(c, a, only=ln["phrases"]), "gate": market.gate, "decode": decode,
                 "patterns": lambda c, a: market.patterns(c, a, max_usd=max(0.0, cap - spent["decode"]))}
        from cc import runstate
        out = runstate.run_steps(conn, market.RUN_KEY, app, steps, market._after(conn, app))
        found = (out.get("sweep") or {}).get("stored", 0)
        usd = round(sum((out.get(k) or {}).get("spent_usd", 0) for k in ("decode", "patterns")), 4)
        with db.tx(conn):
            added = _add_finds(conn, app, ln["id"], rid, _lane_items(conn, app, ln, since=started))
            note = out.get("note") or (out.get("sweep") or {}).get("stopped")
            _finish(conn, rid, state="stopped" if out["state"] == "stopped" else "done", found=found, added=added, spent_usd=usd,
                    note=(note or f"{added} new card{'s' if added != 1 else ''} from {found} reels searched")[:300])
        return {"state": out["state"], "found": found, "added": added, "spent_usd": usd}
    except Exception as e:  # noqa: BLE001 - the row must not stay "running"
        _finish(conn, rid, state="stopped", note=config.redact(f"{type(e).__name__}: {e}")[:300])
        raise
    finally:
        conn.close()


def paid_found(conn, app: str, platform: str, since: str, mission_id: str | None, usd: float) -> None:
    """A priced card stored records of one paid source: each lane of that source gets them as cards, on the run that made the card."""
    try:
        mine = [ln for ln in lanes(app) if ln["source"] == platform]
    except ValueError:
        return
    for ln in mine:
        r = conn.execute("SELECT id FROM market_lane_run WHERE app=? AND lane=? AND kind='paid' AND mission_id IS ? ORDER BY started_at DESC LIMIT 1",
                         (app, ln["id"], mission_id)).fetchone()
        rid = r["id"] if r else _new_run(conn, app, ln["id"], "paid", "running", mission_id=mission_id)
        ids = _lane_items(conn, app, ln, since=since)
        added = _add_finds(conn, app, ln["id"], rid, ids)
        _finish(conn, rid, state="done", found=len(ids), added=added, spent_usd=round(usd, 4), note=f"{added} new cards from {len(ids)} records bought")


# ---- suggest ----------------------------------------------------------------------------------------------------------

class Idea(BaseModel):
    kind: Literal["reel", "pattern", "gap"]
    ref: str = Field(max_length=40)
    title: str = Field(max_length=120)
    angle: str = Field(max_length=300)
    why: str = Field(max_length=400)


class Suggestions(BaseModel):
    ideas: list[Idea] = Field(max_length=6)
    best: int
    why_best: str = Field(max_length=400)


def _finds(conn, app: str, lane_id: str) -> list[dict]:
    rows = conn.execute("SELECT i.* FROM market_lane_card c JOIN market_item i ON i.id=c.ref WHERE c.app=? AND c.lane=? AND c.kind='find' AND i.dna IS NOT NULL "
                        "ORDER BY c.created_at DESC, i.outlier DESC, i.views DESC LIMIT ?", (app, lane_id, FINDS_SENT)).fetchall()
    out = []
    for r in rows:
        d = json.loads(r["dna"])
        out.append({"ref": r["id"], "account": r["account"], "views": r["views"], "outlier": r["outlier"], "pattern": r["pattern_id"],
                    **{k: d.get(k) for k in ("opening", "hook_type", "format", "template", "beats", "ask", "why")}})
    return out


def _patterns(conn, app: str, ids: set[str]) -> list[dict]:
    if not ids:
        return []
    from cc import api
    stats, made = api._pattern_stats(conn, app), market.pattern_cards(conn, app)
    rows = conn.execute(f"SELECT * FROM market_pattern WHERE app=? AND status<>'rejected' AND id IN ({','.join('?' * len(ids))})", (app, *sorted(ids))).fetchall()
    return [{"ref": p["id"], "template": p["template"], "hook_type": p["hook_type"], "format": p["format"], "status": p["status"],
             **{k: stats.get(p["id"], {}).get(k) for k in ("reels", "accounts", "median_outlier")}, "cards_in_queue": len(made.get(p["id"], []))} for p in rows]


def _gaps(conn, app: str, ids: set[str]) -> list[dict]:
    from cc import editing
    rows = conn.execute("SELECT hook_type, format, watch_ratio FROM post_result WHERE app=? AND COALESCE(posted_at, scheduled_at) IS NOT NULL", (app,)).fetchall()
    return [{"ref": f"{c['hook_type']}:{c['format']}", "hook_type": c["hook_type"], "format": c["format"], "our_posts": c["ours"]["posts"],
             **{k: c["market"][k] for k in ("reels", "accounts", "median_outlier")}, "why": c["why"]}
            for c in editing.matrix(conn, app, rows)["cells"] if c["gap"] and ids & set(c["market"]["pattern_ids"])]


def brief(conn, app: str, lane_id: str) -> dict:
    """What Suggest sends: the lane, its decoded finds, the patterns they belong to and the gaps those patterns fill. Stored rows only."""
    ln = lane(app, lane_id)
    finds = _finds(conn, app, ln["id"])
    pids = {f["pattern"] for f in finds if f["pattern"]}
    return {"lane": {k: ln[k] for k in ("name", "source", "phrases")}, "finds": finds, "patterns": _patterns(conn, app, pids), "gaps": _gaps(conn, app, pids),
            "count": MAX_IDEAS}


def suggest(conn, app: str, lane_id: str, client=None) -> dict:
    """One model call picks up to three reels to build from this lane and marks the best; each pick is added as a card. The worst case is
    priced first and the call is not made when it would pass the cap. Refs the model invents are dropped."""
    ln = lane(app, lane_id)
    content = brief(conn, app, ln["id"])
    if not content["finds"]:
        raise Declined("This lane has no decoded reels yet. Run it live first.")
    sc, name = suggest_cfg(app), config.prompt_name(app, KEY)
    kw = dict(rules=True, max_tokens=int(sc["max_tokens"]), label=LABEL, app=app)
    try:
        worst = brain._ask(sc["role"], name, content, Suggestions, conn, dry_run=True, **kw).cost_usd
        if worst > float(sc["max_usd"]):
            raise Declined(f"One suggestion could cost up to ${worst:.2f}, over this lane's cap of ${float(sc['max_usd']):.2f}. Raise `suggest.max_usd` in the market settings to allow it.")
        res = brain._ask(sc["role"], name, content, Suggestions, conn, client=client, **kw)
    except llm.Stopped:
        raise Declined("The stop switch is on.") from None
    except llm.CapExceeded:
        raise Declined("The monthly model budget is used up.") from None
    except llm.PromptUnavailable:
        raise Declined(f"The prompt {name} could not be read.") from None
    except (llm.Refused, llm.Truncated, RuntimeError, ValueError):
        raise Declined("The model's answer could not be used. Nothing was stored; try again.") from None
    got = res.parsed if isinstance(res.parsed, Suggestions) else Suggestions.model_validate(res.parsed)
    offered = {"reel": {f["ref"] for f in content["finds"]}, "pattern": {p["ref"] for p in content["patterns"]}, "gap": {g["ref"] for g in content["gaps"]}}
    keep = [(n, i) for n, i in enumerate(got.ideas) if i.ref in offered[i.kind]][:MAX_IDEAS]
    if not keep:
        raise Declined("The model picked nothing this lane holds. Nothing was stored; try again.")
    best = next((k for k, (n, _) in enumerate(keep) if n == got.best), 0)
    now = db.iso()
    with db.tx(conn):
        rid = _new_run(conn, app, ln["id"], "suggest", "done", finished_at=now, found=len(keep), added=len(keep), spent_usd=round(res.cost_usd, 4),
                       note=got.why_best.strip()[:300])
        conn.execute("UPDATE market_lane_card SET best=0 WHERE app=? AND lane=? AND kind='idea'", (app, ln["id"]))
        for k, (_, i) in enumerate(keep):
            conn.execute("INSERT INTO market_lane_card(id,app,lane,run_id,kind,source_kind,ref,best,title,data,created_at) VALUES(?,?,?,?,'idea',?,?,?,?,?,?)",
                         (_id("lc_", rid, str(k)), app, ln["id"], rid, i.kind, i.ref, int(k == best), i.title.strip(),
                          json.dumps({"angle": i.angle.strip(), "why": i.why.strip()}), now))
    return {"ok": True, "run_id": rid, "ideas": [i.model_dump() for _, i in keep], "best": best, "why_best": got.why_best, "usd": round(res.cost_usd, 4)}


def suggest_price(conn, app: str, lane_id: str) -> float | None:
    """The most one Suggest can cost now, from the prompt's size; None when there is nothing to send or the prompt cannot be read."""
    try:
        content = brief(conn, app, lane_id)
        if not content["finds"]:
            return None
        sc = suggest_cfg(app)
        return round(brain._ask(sc["role"], config.prompt_name(app, KEY), content, Suggestions, conn, app=app, dry_run=True, rules=True,
                                max_tokens=int(sc["max_tokens"]), label=LABEL).cost_usd, 4)
    except Exception:  # noqa: BLE001 - only the price is missing
        return None


# ---- the screen -------------------------------------------------------------------------------------------------------

def _card(r, items: dict, pats: dict, examples: dict) -> dict:
    data = json.loads(r["data"]) if r["data"] else {}
    out = {"id": r["id"], "kind": r["kind"], "source_kind": r["source_kind"], "ref": r["ref"], "run_id": r["run_id"], "created_at": r["created_at"],
           "best": bool(r["best"]), "title": r["title"], "angle": data.get("angle"), "why": data.get("why"), "thumb": None, "url": None, "account": None,
           "platform": None, "views": None, "outlier": None, "hook_type": None, "format": None, "opening": None, "pattern": None, "pattern_status": None,
           "expired": False, "make": None}
    if r["source_kind"] == "reel" and (i := items.get(r["ref"])):
        dna = json.loads(i["dna"]) if i["dna"] else None
        out.update(thumb=i["thumb"], url=i["url"], account=i["account"], platform=i["platform"], views=i["views"], outlier=i["outlier"],
                   hook_type=(dna or {}).get("hook_type"), format=(dna or {}).get("format"), expired=i["title"] is None and i["platform"] == "youtube",
                   make={"kind": "reel", "ref": i["id"]} if dna else None)
        out["title"] = out["title"] or i["title"] or (dna or {}).get("opening") or "A reel whose YouTube details expired after 30 days"
        out["opening"] = (dna or {}).get("opening")
    elif r["source_kind"] == "pattern" and (p := pats.get(r["ref"])):
        ex = examples.get(p["id"])
        out.update(hook_type=p["hook_type"], format=p["format"], thumb=ex["thumb"] if ex else None, make={"kind": "pattern", "ref": p["id"]},
                   pattern=p["template"], pattern_status=p["status"])
    elif r["source_kind"] == "gap":
        hook, _, fmt = r["ref"].partition(":")
        out.update(hook_type=hook, format=fmt, make={"kind": "gap", "ref": r["ref"]})
    return out


def view(conn, app: str) -> dict:
    """The lanes on the Market screen: each lane's state, last run and last suggestion, its costs and its cards, newest first. Reads stored rows."""
    if not market.configured(app):
        return {"app": app, "lanes": [], "error": None, "running": None}
    try:
        all_lanes = lanes(app)
    except ValueError as e:
        return {"app": app, "lanes": [], "error": str(e), "running": None}
    now_lane = _running_lane(conn, app)
    plan = {p["platform"]: p for p in market.pull_plan(app)}
    out = []
    for ln in all_lanes:
        runs = conn.execute("SELECT * FROM market_lane_run WHERE app=? AND lane=? ORDER BY started_at DESC", (app, ln["id"])).fetchall()
        live = next((r for r in runs if r["kind"] in ("live", "paid")), None)
        stored = next((r for r in runs if r["kind"] == "stored"), None)
        sug = next((r for r in runs if r["kind"] == "suggest"), None)
        rows = conn.execute("SELECT * FROM market_lane_card WHERE app=? AND lane=? ORDER BY best DESC, created_at DESC, rowid", (app, ln["id"])).fetchall()
        # the newest suggestion's picks first (its best leads), then the finds, newest run first and strongest first within a run
        ideas = [r for r in rows if r["kind"] == "idea" and sug and r["run_id"] == sug["id"]]
        newest = {r["id"] for r in ideas}
        older = [r for r in rows if r["kind"] == "idea" and r["id"] not in newest]
        refs = [r["ref"] for r in rows if r["source_kind"] == "reel"]
        items = {i["id"]: i for i in (conn.execute(f"SELECT * FROM market_item WHERE id IN ({','.join('?' * len(refs))})", refs).fetchall() if refs else [])}
        finds = sorted((r for r in rows if r["kind"] == "find"), key=lambda r: (r["created_at"], (items.get(r["ref"]) or {"outlier": 0})["outlier"] or 0), reverse=True)
        ordered = ideas + finds + older
        pids = [r["ref"] for r in ordered[:CARDS_SHOWN] if r["source_kind"] == "pattern"]
        pats = {p["id"]: p for p in (conn.execute(f"SELECT * FROM market_pattern WHERE id IN ({','.join('?' * len(pids))})", pids).fetchall() if pids else [])}
        examples = {}
        for pid in pids:
            examples[pid] = conn.execute("SELECT thumb FROM market_item WHERE app=? AND pattern_id=? AND thumb IS NOT NULL ORDER BY outlier DESC LIMIT 1", (app, pid)).fetchone()
        state = "running" if now_lane == ln["id"] else "locked" if _locked(ln["source"]) else "waiting" if live is not None and live["state"] == "waiting" else "ready"
        last = live if live is not None else stored
        if last is not None and last["state"] == "running" and state != "running":
            last = {**dict(last), "state": "stopped", "note": "The run ended without finishing."}
        out.append({**ln, "state": state, "note": _locked(ln["source"]),
                    "last_run": {k: last[k] for k in ("kind", "state", "started_at", "finished_at", "found", "added", "spent_usd", "mission_id", "note")} if last else None,
                    "last_suggest": {k: sug[k] for k in ("started_at", "spent_usd", "note")} if sug else None,
                    "runs": sum(1 for r in runs if r["kind"] in ("live", "paid")),
                    "price": {"run_max_usd": plan[ln["source"]]["max_usd"] if ln["paid"] and ln["source"] in plan else run_cap(app),
                              "run_free": not ln["paid"], "suggest_max_usd": float(suggest_cfg(app)["max_usd"])},
                    "counts": {"cards": len(rows), "finds": len(finds), "ideas": len(ideas) + len(older), "decoded": sum(1 for r in finds if (items.get(r["ref"]) or {"dna": None})["dna"])},
                    "cards": [_card(r, items, pats, examples) for r in ordered[:CARDS_SHOWN]]})
    return {"app": app, "lanes": out, "error": None, "running": now_lane}
