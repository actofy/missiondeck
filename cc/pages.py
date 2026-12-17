"""The store-page lane: diagnose the App Store custom pages, propose which to keep, and improve one page per keyword group.
Models write the plan (pages.brief); code checks it, hands the owner's scripts their edit, submits only on the owner's yes,
and measures page conversion. The owner's scripts hold their inputs inside themselves, so this lane never edits them: it writes a
handoff and pauses. Importing this module registers the `store_pages.review` and `store_page.improve` templates and the handlers."""
import json
import sys
import os
import re
import struct
from datetime import date, timedelta
from pathlib import Path

from pydantic import BaseModel

from cc import checks, coding_findings, collect, config, db, hydrate, jobs, llm, missions, pricewords, proc, states, templates
from cc.missions import Card, Publish, Step
from cc.templates import Draft, Template

PROMPT = "projects/demo/command-center/store-page-brief.md"
REVIEW = ("READY_FOR_REVIEW", "WAITING_FOR_REVIEW", "IN_REVIEW")
CHECK_NAMES = ["no price, trial, free or discount wording in the promo text or in any screenshot's name or metadata",
               "every screenshot exists on disk at an allowed pixel size for its device slot",
               "nothing the app does not do (claims scan and the owner's never-say list)",
               "keywords are single words inside Apple's field limit and not on another page",
               "the page is not locked by another mission", "a review slot is free"]


class Keywords(BaseModel):
    locale: str
    words: list[str]


class PageBrief(BaseModel):
    page_key: str
    promise: str
    order: list[str]
    promo_text: str
    keywords: list[Keywords]
    needs_new_art: list[str]


def pcfg(app: str) -> dict:
    """The workspace's pages settings. Its App Store scripts run with the engine's own Python from the engine's folder unless the settings
    name another (`scripts.python`, `scripts.client_dir`); there they import the engine's App Store client (cc/asc_client.py)."""
    cfg = dict(config.app_yaml(app, "pages"))
    s = dict(cfg.get("scripts") or {})
    s.setdefault("python", sys.executable)
    s.setdefault("client_dir", str(config.ROOT))
    for key in ("release", "manifest", "keyword_links"):
        if s.get(key):
            s[key] = str(config.resolve_path(s[key]))
    cfg["scripts"] = s
    for key in ("custom_pages", "manager", "claims_scan"):
        if cfg.get(key):
            cfg[key] = str(config.resolve_path(cfg[key]))
    return cfg


def _key(name: str) -> str:
    return name.removeprefix("CPP-")


# ---- diagnosis (code only) ----------------------------------------------------------------------------------------------

def _facts(conn, app: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in conn.execute("SELECT subject, predicate, value FROM fact WHERE app=? AND valid_to IS NULL AND subject LIKE 'cpp:%'", (app,)):
        out.setdefault(r["subject"][4:], {})[r["predicate"]] = json.loads(r["value"])
    return out


def _sum(conn, app: str, source: str, dim: str, since: str) -> dict[str, float]:
    rows = conn.execute("SELECT metric, SUM(value) v FROM metric_daily WHERE app=? AND source=? AND dim=? AND day>=? GROUP BY metric", (app, source, dim, since))
    return {r["metric"]: r["v"] for r in rows}


def _rates(m: dict) -> dict:
    views, downloads = m.get("page_views", 0), m.get("downloads", 0)
    return {"impressions": m.get("store_impressions", 0), "page_views": views, "downloads": downloads, "conversion": downloads / views if views else None}


def diagnose(conn, app: str, days: int = 28) -> dict:
    """Per page: its App Store numbers over `days`, against the default page, its keywords, its ad groups and whether the sample is big enough."""
    cfg, facts = pcfg(app), _facts(conn, app)
    since = (db.utcnow().date() - timedelta(days=days)).isoformat()
    default, pages = _rates(_sum(conn, app, "asc", "page:Default product page", since)), {}
    for key, f in sorted(facts.items()):
        if "state" not in f:
            continue  # the default page only carries its ad groups
        name = f.get("name") or f"CPP-{key}"
        r = _rates(_sum(conn, app, "asc", f"page:{name}", since))
        groups = [{"id": g["ad_group_id"], "name": g["ad_group"], **{k: _sum(conn, app, "appleads", f"adgroup:{g['ad_group_id']}", since).get(k, 0) for k in ("taps", "installs")}}
                  for g in f.get("ad_groups", [])]
        taps = sum(g["taps"] for g in groups)
        pages[key] = {"key": key, "name": name, "state": f.get("state"), "version": f.get("version"), "theme": cfg["theme"].get(key), **r,
                      "default_conversion": default["conversion"],
                      "gap": None if r["conversion"] is None or default["conversion"] is None else r["conversion"] - default["conversion"],
                      "keywords": {k.split(":", 1)[1]: v for k, v in f.items() if k.startswith("keywords:")}, "ad_groups": groups, "taps": taps,
                      "installs": sum(g["installs"] for g in groups),
                      "enough": r["page_views"] >= cfg["floors"]["page_views"] or taps >= cfg["floors"]["taps"]}
    owners: dict[tuple[str, str], list[str]] = {}
    for key, p in pages.items():
        for loc, words in p["keywords"].items():
            for w in words:
                owners.setdefault((loc, w), []).append(key)
    return {"app": app, "days": days, "default": default, "pages": pages,
            "overlaps": [{"locale": loc, "word": w, "pages": ks} for (loc, w), ks in sorted(owners.items()) if len(ks) > 1],
            "idle": [k for k, p in pages.items() if not p["keywords"] and not p["ad_groups"]]}


def _rank(p: dict) -> tuple:
    return (bool(p["ad_groups"]), p["conversion"] if p["enough"] and p["conversion"] is not None else -1.0,
            sum(map(len, p["keywords"].values())), p["page_views"], p["impressions"], p["key"])


def consolidation(conn, app: str) -> dict:
    """Which pages to keep, merge or drop so fewer pages share the traffic. Pages of one theme serve one audience: the one with the ad
    group, then the better conversion (when the sample is enough), then the most keywords, keeps it. Returns {"roles", "reasons"} by page."""
    d = diagnose(conn, app)
    pages, roles, reasons = d["pages"], {}, {}
    for theme in {p["theme"] for p in pages.values()}:
        keys = [k for k, p in pages.items() if p["theme"] == theme]
        used = sorted((k for k in keys if pages[k]["state"] != "NOT_LISTED" and (pages[k]["ad_groups"] or pages[k]["keywords"] or pages[k]["impressions"] or pages[k]["page_views"])), key=lambda k: _rank(pages[k]), reverse=True)
        keeper = used[0] if used else None
        for k in keys:
            p = pages[k]
            seen = f"{int(p['page_views'])} page views in {d['days']} days"
            if p["state"] == "NOT_LISTED":
                roles[k], reasons[k] = "drop", "Apple's newest list of custom pages no longer has it"
            elif k == keeper:
                roles[k], reasons[k] = "keep", f"carries {len(p['ad_groups'])} ad group(s) and {sum(map(len, p['keywords'].values()))} keyword(s); {seen}"
            elif keeper:
                roles[k] = f"merge_into:{keeper}"
                reasons[k] = (f"same audience as {keeper}, which ranks higher; its own keywords, ad groups and art move there; {seen}"
                              if p["keywords"] or p["ad_groups"] else f"no keyword, no ad group, and {keeper} already serves this audience; {seen}")
            else:
                roles[k], reasons[k] = "drop", f"no keyword, no ad group, no views, and no other page serves this audience; {seen}"
    return {"roles": dict(sorted(roles.items())), "reasons": reasons}


def _words(role: str) -> str:
    return "Keep" if role == "keep" else "Drop" if role == "drop" else f"Merge into {role.split(':', 1)[1]}"


def _review_card(conn, app: str, d: Draft) -> Card:
    c = consolidation(conn, app)
    table = "\n".join(f"{k}: {_words(r)}. {c['reasons'][k]}." for k, r in c["roles"].items())
    keep = sum(r == "keep" for r in c["roles"].values())
    return _measured(conn, app, Card(result=f"Use {keep} store pages from now on (of {len(c['roles'])}); the rest merge into them or are dropped", lane="store", theme=d.theme,
                why=f"{d.why}\n\n{table}\n\nYes records this as the set to use from now on. It writes nothing to App Store Connect." if d.why else table,
                cites=d.cites, steps=[Step(type="pages.record", input={"roles": c["roles"]})], cooldown_days=1))


templates.register(Template(
    "store_pages.review", "Proposes which custom product pages to keep, merge or drop, computed from their traffic, keywords and ad groups.",
    "Recording the decision as facts (role of each page). Nothing is written to App Store Connect.", ("theme",), _review_card))


def _improve_card(conn, app: str, d: Draft) -> Card:
    cfg, key = pcfg(app), _key(d.page_key or "")
    page = diagnose(conn, app)["pages"].get(key)
    if page is None or key not in cfg["improvable"]:
        raise ValueError(f"{d.page_key!r} cannot be improved here; choose one of {', '.join(cfg['improvable'])}")
    if not d.keywords:
        raise ValueError("name the keyword group this page must answer")
    role = db.fact_at(conn, app, f"cpp:{key}", "role") or "keep"
    if role != "keep":
        raise ValueError(f"the owner set {key} to {role}; improve the page it merges into instead")
    if held := missions.locked(conn, [f"cpp:{key}"]):
        raise ValueError(f"locked by another mission: {', '.join(held)}")
    sure_default = diagnose(conn, app)["default"]
    base = d.baseline if d.baseline is not None else page["conversion"] if page["enough"] else sure_default["conversion"] if sure_default["page_views"] >= cfg["floors"]["page_views"] else None
    sc, hours = cfg["scoring"], cfg["lock_days"] * 24
    return Card(
        result=f"Rebuild store page {key} for {', '.join(d.keywords)}: first screenshots and promo text answer that search, submitted for review, judged on page conversion",
        lane="store", theme=d.theme or page["theme"], why=d.why, cites=d.cites or [f"asc.page_views|page:{page['name']}"], days=1, checks=CHECK_NAMES,
        lock_keys=[f"cpp:{key}"], cooldown_days=cfg["lock_days"],
        steps=[Step(type="pages.brief", input={"page_key": key, "keywords": d.keywords}), Step(type="pages.build", input={"page_key": key}),
               Step(type="pages.check", input={"page_key": key}),
               Step(type="pages.submit", input={"page_key": key, "channels": ["app_store"], "count": 1}, publishes=True),
               Step(type="pages.measure", input={"page_key": key, "when": "end", "after_hours": hours}),
               Step(type="pages.result", input={"page_key": key, "when": "end", "after_hours": hours + 1})],
        publishes=[Publish(channel="app_store", count=1)], target_metric="pages.conversion", baseline=base, min_sample=d.min_sample or cfg["floors"]["page_views"],
        success_at=d.success_at if d.success_at is not None else round(base * sc["success_x"], 4) if base else None,  # no lines from a zero baseline
        kill_at=d.kill_at if d.kill_at is not None else round(base * sc["kill_x"], 4) if base else None,
        decide_on=d.decide_on or (date.fromisoformat(db.iso()[:10]) + timedelta(days=cfg["lock_days"] + 3)).isoformat())


templates.register(Template(
    "store_page.improve", "Rebuilds one custom product page for one keyword group: a model plans from existing art, code checks, the owner's script submits it.",
    "Planning, checking and submitting that page (one App Store review submission) and measuring its conversion for the lock period. Nothing else.",
    ("theme", "page_key", "keywords", "baseline", "min_sample", "success_at", "kill_at", "decide_on"), _improve_card))


# ---- the page's files on the drive (read only) ---------------------------------------------------------------------------

def png_size(path: Path) -> tuple[int, int] | None:
    with open(path, "rb") as f:
        head = f.read(24)
    return struct.unpack(">II", head[16:24]) if head[:8] == b"\x89PNG\r\n\x1a\n" else None


def png_text(path: Path) -> str:
    """The text chunks of a PNG (its metadata), up to the image data."""
    out, data = [], path.read_bytes()
    pos = 8
    while pos + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        if kind == b"IDAT":
            break
        if kind in (b"tEXt", b"iTXt"):
            out.append(data[pos + 8:pos + 8 + n].decode("utf-8", "ignore").replace("\x00", " "))
        pos += 12 + n
    return " ".join(out)


def existing_assets(cfg: dict, key: str) -> dict[str, str]:
    """name -> file, for art that exists: the page's slots in the manager file (by slot key) and newer art (v06 to v08) made for it (by path under custom_pages)."""
    cp = Path(cfg["custom_pages"])
    mgr = json.loads(Path(cfg["manager"]).read_text()) if Path(cfg["manager"]).is_file() else {"pages": []}
    out = {s["key"]: s["file"] for p in mgr["pages"] if p["short"] == key for s in p["slots"] if s["file"] and Path(s["file"]).is_file()}
    theme = cfg["theme"].get(key, "")
    for v in sorted(cp.glob("v0[6-9]*")):
        for root, dirs, files in os.walk(v):
            dirs[:] = [d for d in dirs if d not in (".venv", "inputs", "superseded", "_build") and not d.startswith("outputs-try")]
            out.update({str((Path(root) / f).relative_to(cp)): str(Path(root) / f) for f in files
                        if f.endswith(".png") and (f"-{key.lower()}-" in f.lower() or (Path(root).parent.name == "outputs" and Path(root).name == theme))})
    return out


def _resolve(cfg: dict, assets: dict[str, str], name: str) -> Path | None:
    for p in (assets.get(name), Path(cfg["custom_pages"]) / name, name):
        if p and Path(p).is_file():
            return Path(p)
    return None


def _banned(cfg: dict, text: str) -> list[str]:
    parts = [rf"(?<!\w){re.escape(w)}(?!\w)" if re.fullmatch(r"[\w ]+", w) else re.escape(w) for w in cfg["banned_words"]]
    return sorted({m.group(0) for m in re.finditer("|".join(parts) + r"|\d+[- ]?days?", text.lower())} | set(pricewords.scan(text)))  # price words always (REVIEW R55)


def _run(cmd: list[str], cwd: Path | None = None, timeout: int = 1200) -> str:
    """Run one command and return its redacted output (cc/proc.py). Nothing runs without a timeout (20 minutes by default, the render ceiling); a hung child is killed."""
    return config.redact(proc.run(cmd, cwd, timeout=timeout).stdout)


# ---- job helpers ---------------------------------------------------------------------------------------------------------

def _asset(ctx):
    return ctx.conn.execute("SELECT * FROM asset WHERE id=?", (f"{ctx.job['mission_id']}-page",)).fetchone()


def _set(conn, mid: str, status: str, **tags) -> None:
    row = conn.execute("SELECT tags FROM asset WHERE id=?", (f"{mid}-page",)).fetchone()
    conn.execute("UPDATE asset SET status=?, tags=? WHERE id=?", (status, json.dumps({**json.loads(row["tags"]), **tags}), f"{mid}-page"))


def _brief(ctx) -> PageBrief:
    row = _asset(ctx)
    if row is None:
        raise ValueError("no brief yet")
    return PageBrief.model_validate(json.loads(row["tags"])["brief"])


def _ask(conn, app: str, mid: str, payload: dict):
    kw = dict(user_content=json.dumps(payload, default=str), schema=PageBrief, app=app, mission_id=mid, label=PROMPT, conn=conn)
    return llm.call("worker", prompt_name=PROMPT, **kw)


def _data(cfg: dict, *parts: str) -> Path:
    return config.ROOT / cfg["data_dir"] / Path(*parts)


def _release_cmd(cfg: dict, key: str) -> list[str]:
    return [cfg["scripts"]["python"], cfg["scripts"]["release"], f"CPP-{key}"]


# ---- pages.record, pages.brief, pages.build -----------------------------------------------------------------------------

@jobs.handler("pages.record", gated=True)
def record(ctx: jobs.Ctx) -> dict:
    roles = ctx.input["roles"]
    if ctx.dry_run:
        return {"would_record": roles}
    for key, role in roles.items():
        db.set_fact(ctx.conn, ctx.job["app"], f"cpp:{key}", "role", role, db.iso(), "store_pages.review")
    missions.finish(ctx.conn, ctx.job["mission_id"], {"roles": roles})
    return {"recorded": len(roles)}


@jobs.handler("pages.brief", gated=True)
def brief(ctx: jobs.Ctx) -> dict:
    app, mid, key, cfg = ctx.job["app"], ctx.job["mission_id"], ctx.input["page_key"], pcfg(ctx.job["app"])
    if _asset(ctx):
        return {"note": "already written"}
    diag = diagnose(ctx.conn, app)["pages"][key]
    assets = {n: {"size": "x".join(map(str, png_size(Path(f)) or ())), "file": f} for n, f in existing_assets(cfg, key).items()}
    payload = {"page": diag, "keywords": ctx.input["keywords"], "assets": assets, "banned": cfg["banned_words"], "promo_max": cfg["promo_max"], "order_len": cfg["order_len"]}
    if ctx.dry_run:
        return {"would_call": PROMPT, "role": "worker", "brief": payload}
    b = _ask(ctx.conn, app, mid, payload).parsed
    if b.page_key != key:
        raise ValueError(f"the brief is for {b.page_key}, not {key}")
    ctx.conn.execute("INSERT OR IGNORE INTO asset(id,app,kind,theme,mission_id,title,path,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (f"{mid}-page", app, "cpp_brief", diag["theme"], mid, b.promise, None,
                      json.dumps({"brief": b.model_dump(), "version_before": int(diag["version"] or 0), "keywords_before": diag["keywords"]}), "written", db.iso()))
    return {"written": key}


def _handoff(cfg: dict, key: str, b: PageBrief, files: list[Path], keywords_before: dict, plan: Path) -> str:
    """The exact edits for a Claude session: the owner's scripts read their inputs from inside themselves, so nothing here edits them."""
    s, listing = cfg["scripts"], ",\n        ".join(f'pathlib.Path("{f}")' for f in files)
    new_kw = {k.locale: k.words for k in b.keywords}
    art = "\n".join(f"- {x}" for x in b.needs_new_art) or "- none: the plan uses only art that exists"
    return f"""# Store page {key}: edits the scripts need

{coding_findings.REPORT_INSTRUCTIONS}

Plan (machine-readable): `{plan}`. Promise of the first screenshot: {b.promise}

## 1. `{s['release']}`: the `PAGES["CPP-{key}"]` entry
Keep its `page=` id and `ipad=`; give it exactly these five iPhone files in this order and this promo text, then keep the asserts passing:
```python
    iphone=[
        {listing}],
    promo={json.dumps(b.promo_text, ensure_ascii=False)},
```
(the entry now reads `iphone=` as a list of paths, not `ph(...)`.) Do not touch other pages, `BANNED`, or the `--apply` path.

## 2. `{s['keyword_links']}`: only if the keywords changed
Now linked: `{json.dumps(keywords_before)}`. Plan: `{json.dumps(new_kw)}`. Edit `MAP` for CPP-{key} to the plan (a word is on one page only; each word must be in the live keyword field). Run it only after the page is approved.

## 3. Art that does not exist
{art}

## Check it (GET only, writes nothing)
`cd {s['client_dir']} && {s['python']} "{s['release']}" CPP-{key}` must print `CPP-{key}: ... -> new version` and `DRY RUN`. Never run it with `--apply`: the mission does that after the owner's yes.
Then resume the mission in the Command Center. Known stale: `PAGES["CPP-WALL"]` still has the old removed page id (407eccfd).
"""


@jobs.handler("pages.build", gated=True)
def build(ctx: jobs.Ctx) -> dict:
    app, mid, key, cfg = ctx.job["app"], ctx.job["mission_id"], ctx.input["page_key"], pcfg(ctx.job["app"])
    b, assets = _brief(ctx), existing_assets(cfg, key)
    files = [_resolve(cfg, assets, n) for n in b.order]
    if None in files:
        raise ValueError(f"the brief names files that do not exist: {[n for n, f in zip(b.order, files) if f is None]}")
    src = Path(cfg["scripts"]["release"]).read_text()
    done = json.dumps(b.promo_text, ensure_ascii=False)[1:-1] in src and all(str(f) in src for f in files)  # the script already holds this plan
    command = _release_cmd(cfg, key)
    if ctx.dry_run:
        return {"would_write": str(_data(cfg, "pages", mid, "order.json")), "script_ready": done, "command": command}
    plan = _data(cfg, "pages", mid, "order.json")
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(json.dumps({"page": f"CPP-{key}", "iphone": [str(f) for f in files], "promo": b.promo_text, "keywords": [k.model_dump() for k in b.keywords],
                                "command": command}, indent=1))
    if done:
        _set(ctx.conn, mid, "built", command=command)
        return {"ready": True, "command": command}
    handoff = config.handoffs_dir() / f"{mid}.md"
    handoff.parent.mkdir(parents=True, exist_ok=True)
    handoff.write_text(_handoff(cfg, key, b, files, json.loads(_asset(ctx)["tags"])["keywords_before"], plan))
    raise jobs.PauseMission(states.make("handoff", str(handoff)))


# ---- pages.check ---------------------------------------------------------------------------------------------------------

def check_page(conn, app: str, key: str, mid: str, b: PageBrief) -> list[str]:
    """Reasons the brief cannot go to the store (empty: it can). Applies core/rules/store-media-no-price.md and store/brain/facts.md "Never"."""
    cfg, why, facts = pcfg(app), [], _facts(conn, app)
    assets = existing_assets(cfg, key)
    why += [f"promo text says {w!r}" for w in _banned(cfg, b.promo_text)]
    if len(b.promo_text) > cfg["promo_max"]:
        why.append(f"promo text is {len(b.promo_text)} characters, limit {cfg['promo_max']}")
    if len(b.order) != cfg["order_len"]:
        why.append(f"{len(b.order)} screenshots in the plan, the store set takes exactly {cfg['order_len']}")
    for name in b.order:
        f = _resolve(cfg, assets, name)
        if f is None:
            why.append(f"{name}: file not found")
            continue
        size = png_size(f)
        if size is None or "x".join(map(str, size)) not in cfg["iphone_sizes"]:
            why.append(f"{name}: size {'x'.join(map(str, size or ()))} is not an iPhone size ({', '.join(cfg['iphone_sizes'])})")
        found, readable = pricewords.scan_image(f)  # text inside the picture (REVIEW R55: the 2.3.7 rejection)
        why += [f"{name}: the picture itself says {w!r}" for w in found]
        if not readable:
            why.append(f"{name}: the text inside the picture could not be read, so it was not checked for prices")
        why += [f"{name}: its name or metadata says {w!r}" for w in _banned(cfg, f"{f.relative_to(cfg['custom_pages']) if f.is_relative_to(cfg['custom_pages']) else f.name} {png_text(f)}")]
    why += checks.claims_ok([b.promo_text], [], cfg["claims_scan"], _data(cfg, "pages", mid, "claims"))  # store media allows no claim, not even "start free"
    for k in b.keywords:
        bad = [w for w in k.words if not re.fullmatch(r"[\w'-]+", w)]
        taken = {w: o for o, f in facts.items() if o != key for w in f.get(f"keywords:{k.locale}", []) if w in k.words}
        if bad or len(set(k.words)) != len(k.words) or len(",".join(k.words)) > cfg["keyword_field_chars"] or taken:
            why.append(f"{k.locale} keywords: single words only ({bad or 'ok'}), no repeats, at most {cfg['keyword_field_chars']} characters, none on another page ({taken or 'ok'})")
    if conn.execute("SELECT 1 FROM mission_lock WHERE lock_key=? AND mission_id!=? AND until>?", (f"cpp:{key}", mid, db.iso())).fetchone():
        why.append(f"cpp:{key} is locked by another mission")
    return why


@jobs.handler("pages.check", gated=True)
def check(ctx: jobs.Ctx) -> dict:
    app, mid, key, cfg = ctx.job["app"], ctx.job["mission_id"], ctx.input["page_key"], pcfg(ctx.job["app"])
    why = check_page(ctx.conn, app, key, mid, _brief(ctx))
    have = [f.get("state") for f in _facts(ctx.conn, app).values()]
    busy = sum(s in REVIEW for s in have) >= cfg["review_slots"] or db.fact_at(ctx.conn, app, f"cpp:{key}", "state") in REVIEW
    slots = f"{states.REVIEW_SLOTS} or {key} is itself in review ({sum(s in REVIEW for s in have)} pages in review); resume when one is decided"
    if ctx.dry_run:
        return {"passed": not why and not busy, "reasons": why, "review": slots if busy else None}
    if why or busy:
        _set(ctx.conn, mid, "held", reasons=why)
        raise jobs.PauseMission("page failed its checks: " + "; ".join(why)[:400] if why else slots)
    _set(ctx.conn, mid, "checked", reasons=[])
    return {"passed": True}


# ---- pages.submit, pages.measure, pages.result --------------------------------------------------------------------------

@jobs.handler("pages.submit", gated=True)
def submit(ctx: jobs.Ctx) -> dict:
    app, mid, key, cfg = ctx.job["app"], ctx.job["mission_id"], ctx.input["page_key"], pcfg(ctx.job["app"])
    s, cmd = cfg["scripts"], _release_cmd(cfg, key)
    client = Path(s["client_dir"])
    at = ctx.conn.execute("SELECT approved_at FROM mission WHERE id=?", (mid,)).fetchone()["approved_at"]
    go = f"{mid} approved {at}"
    if ctx.dry_run:  # the script's own dry run: GET only
        return {"would_run": [*cmd, "--apply", f"--owner-go={go}"], "script_dry_run": _run(cmd, client)[-2000:]}
    before = json.loads(_asset(ctx)["tags"])["version_before"]

    def verify():
        _run([s["python"], s["manifest"]], client)
        rec = next(p for p in json.loads(Path(cfg["manager"]).read_text())["pages"] if p["short"] == key)
        return {"state": rec["state"], "version": rec["version"]} if rec["state"] in REVIEW and int(rec["version"]) > before else None

    def do():
        plan = _run(cmd, client)
        if re.search(rf"CPP-{key}:.*SKIP", plan):
            raise RuntimeError(f"release_next.py would skip {key}: {plan[-300:]}")
        _run([*cmd, "--apply", f"--owner-go={go}"], client)
        return verify() or {"ran": True}

    receipt = jobs.external_write(ctx, f"submit:{key}", do, verify)
    _set(ctx.conn, mid, "submitted", submitted_at=db.iso(), receipt=receipt)
    return {"submitted": receipt}


@jobs.handler("pages.measure", gated=True)
def measure(ctx: jobs.Ctx) -> dict:
    if ctx.dry_run:
        return {"would_collect": ["asc", "appleads"], "then": "hydrate pages"}
    out = collect.run(ctx.conn, ctx.job["app"], ["asc", "appleads"], days=30)
    return {"collected": {k: v["rows"] for k, v in out.items()}, "pages": hydrate.run(ctx.conn, ctx.job["app"], "pages")}


@jobs.handler("pages.result", gated=True)
def result(ctx: jobs.Ctx) -> dict:
    app, mid, key = ctx.job["app"], ctx.job["mission_id"], ctx.input["page_key"]
    row = _asset(ctx)
    since = json.loads(row["tags"]).get("submitted_at", db.iso())[:10]
    state = db.fact_at(ctx.conn, app, f"cpp:{key}", "state")
    if ctx.dry_run:
        return {"would_finish": mid, "since": since, "state": state}
    if state in REVIEW:  # Apple has not decided yet: look again tomorrow
        jobs.enqueue(ctx.conn, "pages.result", ctx.input, app=app, mission_id=mid, run_after=db.iso(db.utcnow() + timedelta(days=1)), idem_key=f"{mid}:end:result-wait-{db.iso()[:10]}")
        return {"waiting": f"{key} is still in review"}
    tags, name = json.loads(row["tags"]), db.fact_at(ctx.conn, app, f"cpp:{key}", "name")
    now, default = _rates(_sum(ctx.conn, app, "asc", f"page:{name}", since)), _rates(_sum(ctx.conn, app, "asc", "page:Default product page", since))
    value, sample = now["conversion"], int(now["page_views"])
    verdict = missions.judge(ctx.conn, mid, value, sample) if value is not None else "inconclusive"
    missions.finish(ctx.conn, mid, {"conversion": value, "page_views": sample, "downloads": now["downloads"], "baseline": json.loads(ctx.conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])["baseline"], "default_conversion": default["conversion"],
                                    "since": since, "state": state, "version_before": tags["version_before"], "version_after": db.fact_at(ctx.conn, app, f"cpp:{key}", "version"),
                                    "changed": {"promise": tags["brief"]["promise"], "order": tags["brief"]["order"], "promo_text": tags["brief"]["promo_text"],
                                                "keywords": tags["brief"]["keywords"]}}, verdict)
    return {"verdict": verdict, "conversion": value, "page_views": sample}


def _measured(conn, app: str, card: Card) -> Card:
    """The review card's measurement (REVIEW R82): the default page's conversion today is the baseline, read again after the lock period."""
    cfg, dg = pcfg(app), diagnose(conn, app)
    base = dg["default"]["conversion"] if dg["default"]["page_views"] >= cfg["floors"]["page_views"] and dg["default"]["conversion"] is not None else 0.0
    sc = cfg["scoring"]
    return card.model_copy(update=dict(target_metric="pages.conversion", baseline=base, min_sample=cfg["floors"]["page_views"], success_at=round(max(base * sc["success_x"], 0.0001), 4),
                                       kill_at=round(base * sc["kill_x"], 4), decide_on=(date.fromisoformat(db.iso()[:10]) + timedelta(days=cfg["lock_days"] + 3)).isoformat()))
