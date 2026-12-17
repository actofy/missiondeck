"""Publish: CPP Studio's designs onto the App Store's custom product pages (the Publish button on Search · Stores).

plan()     Code only, free, no network. For every App Store page a design family is mapped to: the design it gets (the family's current
           design, else its newest version), the en-US iPhone 6.7" and iPad 13" screenshot sets that replace the page's own, and what stays
           (promotional text, deep link, search keywords, page name). Pages it cannot change are listed with the reason.
make_card() The `store_pages.publish` card. The plan is inside the card, so the owner's yes binds exactly those pages and files.
Steps      `cpp.publish_brief` writes the brief and waits at "Needs a Claude session". From that session the owner's machine runs
           `cc cpp publish --card <id>` (a dry run, GET only), then the same with `--apply`. `cpp.publish_readback` reads every page back
           from App Store Connect (GET) and reports per page.
apply()    The writer behind that command. It makes a new page version only from an approved one (or edits the page's own draft), never
           creates an App Store version, never touches promotional text, deep links, keywords or names, and submits for App Review only
           with `submit=True`, which is a separate yes.
"""
import hashlib
import json
import time

from cc import config, cpp_studio, db, jobs, missions, states, stores, templates
from cc.missions import Card, Step
from cc.templates import Draft, Template

TEMPLATE = "store_pages.publish"
SETS = {"iphone": "APP_IPHONE_67", "ipad": "APP_IPAD_PRO_3GEN_129"}
DEVICE = {"APP_IPHONE_67": 'iPhone 6.7"', "APP_IPAD_PRO_3GEN_129": 'iPad 13"'}
SIZES = {"APP_IPHONE_67": ("1290x2796", "1320x2868"), "APP_IPAD_PRO_3GEN_129": ("2048x2732", "2064x2752")}  # Apple's accepted portrait sizes
MAX_SHOTS = 10  # Apple's limit per screenshot set
EDITABLE = ("PREPARE_FOR_SUBMISSION", "READY_FOR_REVIEW", "DEVELOPER_REJECTED")
IN_REVIEW = ("WAITING_FOR_REVIEW", "IN_REVIEW")
KEPT = ["promotional text", "deep link", "search keywords", "page name"]
CHECKS = ["every screenshot is one App Store Connect accepts for its device (size, at most ten a set)",
          "promotional text, deep links, search keywords and page names stay as they are",
          "nothing is submitted for App Review on this yes",
          "each page is read back from App Store Connect and its screenshots compared by checksum"]


# ---- the plan (code only) ---------------------------------------------------------------------------------------------------

def _chosen(model: dict, family: str) -> dict | None:
    """The family's current design, else the newest version that has it (as the studio's gallery shows)."""
    current = (model["current_designs"].get(family) or {}).get("version_id")
    have = [v for v in model["versions"] if family in v["payload"]["families"]]
    return next((v for v in have if v["id"] == current), None) or (have[-1] if have else None)


def _latest(page: dict) -> dict | None:
    vs = [v for v in page.get("versions") or [] if str(v.get("version") or "").isdigit()]
    return max(vs, key=lambda v: int(v["version"])) if vs else None


def _md5(lib, ident: str, cache: dict) -> str:
    if ident not in cache:
        path, _ = lib.asset_path(ident)
        cache[ident] = hashlib.md5(path.read_bytes()).hexdigest()
    return cache[ident]


def _main_page_reason(conn, app: str) -> str:
    row = next((r["value"] for r in stores.rows(conn, app) if (r["store"], r["kind"]) == ("ios", "versions")), {})
    live, edit = (row.get("live") or {}).get("version"), (row.get("editable") or {}).get("version")
    where = f"version {edit} is editable, and its screenshots are a separate change" if edit else f"{live or 'the live version'} is live and there is no editable version"
    return f"The app's main product page: its screenshots belong to an App Store version ({where}). Publish never creates or edits a version."


def plan(conn, app: str) -> dict:
    """{"pages", "skipped", "notes", "fingerprint"}: what Publish would send. Raises nothing; an empty plan says why in notes."""
    out: dict = {"app": app, "pages": [], "skipped": [], "notes": [], "fingerprint": ""}
    if app != cpp_studio.studio_app():
        out["notes"].append("Publish reads CPP Studio, which is this workspace's design library for another app.")
        return out
    lib = cpp_studio.serving()
    if lib is None:
        out["notes"].append("The design library has not been imported on this machine yet.")
        return out
    model = lib.model()
    asc = {r["key"]: r["value"] for r in stores.rows(conn, app) if (r["store"], r["kind"]) == ("ios", "page")}
    sums: dict = {}
    concept = False
    for fam in model["families"]:
        key = fam["key"]
        version = _chosen(model, key)
        if version is None:
            continue
        body = version["payload"]["families"][key]
        sets, problems = {}, []
        for device, typ in SETS.items():
            shots = body["sequences"].get(device) or []
            if not 1 <= len(shots) <= MAX_SHOTS:
                problems.append(f"{DEVICE[typ]}: {len(shots)} screenshots, App Store Connect takes 1 to {MAX_SHOTS}")
            bad = sorted({"x".join(map(str, s.get("dimensions") or [])) for s in shots} - set(SIZES[typ]))
            if bad:
                problems.append(f"{DEVICE[typ]}: size {', '.join(bad)} is not one App Store Connect accepts ({', '.join(SIZES[typ])})")
            try:
                sets[typ] = [{"id": s["id"], "md5": _md5(lib, s["id"], sums), "label": s.get("label") or "", "size": "x".join(map(str, s.get("dimensions") or []))} for s in shots]
            except (ValueError, OSError):
                problems.append(f"{DEVICE[typ]}: an image file is missing from the design library")
        design = {"version_id": version["id"], "label": version["label"],
                  "review": (model["reviews"].get(f"{version['id']}/{key}") or {}).get("status", "unreviewed"),
                  "current": (model["current_designs"].get(key) or {}).get("version_id") == version["id"]}
        for target in body.get("targets") or []:
            name = target.get("name") or "?"
            if not target.get("page_id"):
                out["skipped"].append({"name": name, "family": fam["name"], "why": _main_page_reason(conn, app)})
                continue
            page = asc.get(target["page_id"])
            latest = _latest(page) if page else None
            st = (latest or {}).get("state")
            why = ("not in App Store Connect's list of custom pages at the last read; read the stores again" if page is None else
                   "; ".join(problems) if problems else
                   f"version {latest['version']} is in App Review; publish again when Apple has decided" if st in IN_REVIEW else
                   f"version {latest['version']} was rejected; it needs a fix and the owner's call first" if st == "REJECTED" else "")
            if why:
                out["skipped"].append({"name": page.get("name") if page else name, "family": fam["name"], "why": why})
                continue
            concept |= version["payload"].get("publish_eligible") is not True
            action = ("new version" if st == "APPROVED" else "edit draft" if st in EDITABLE else "decided when it runs (no approved or draft version at the last read)")
            out["pages"].append({"page_id": target["page_id"], "name": page.get("name") or name, "family": fam["name"], "design": design,
                                 "store": {"version": (latest or {}).get("version"), "state": st}, "action": action, "sets": sets, "kept": KEPT})
    if concept:
        out["notes"].append("CPP Studio marks these designs as concepts (native implementation pending). A screen that shows something the app "
                            "does not do yet can be rejected in App Review (guideline 2.3).")
    if out["pages"]:
        out["notes"].append("Other languages on each new page version lose their own screenshot sets, so they show these en-US screenshots.")
        out["notes"].append("Nothing is submitted for App Review. That is a separate yes.")
    out["fingerprint"] = hashlib.sha256(json.dumps([(p["page_id"], {t: [s["id"] for s in v] for t, v in p["sets"].items()}) for p in out["pages"]],
                                                   sort_keys=True).encode()).hexdigest()[:16] if out["pages"] else ""
    return out


# ---- the card ---------------------------------------------------------------------------------------------------------------

def _build(conn, app: str, d: Draft) -> Card:
    p = plan(conn, app)
    if not p["pages"]:
        raise ValueError("there is nothing to publish: " + ("; ".join(p["notes"] + [f"{s['name']}: {s['why']}" for s in p["skipped"]]) or "no design family is mapped to a page"))
    want = (d.params or {}).get("fingerprint")
    if want and want != p["fingerprint"]:
        raise ValueError("the designs or the pages changed since Publish showed them. Open Publish again and check the new list.")
    n, shots = len(p["pages"]), sum(len(v) for pg in p["pages"] for v in pg["sets"].values())
    why = (f"{d.why}\n\n" if d.why else "") + "\n".join(f"{pg['name']}: {pg['action']}; {pg['family']} design {pg['design']['label']}; "
                                                       + ", ".join(f"{DEVICE[t]} {len(v)} screenshots" for t, v in pg["sets"].items()) for pg in p["pages"])
    card = Card(result=f"Publish {n} custom product page{'s' if n != 1 else ''} to App Store Connect from CPP Studio ({shots} screenshots; not submitted for review)",
                lane="store", theme="store_pages", why=why, checks=CHECKS, cooldown_days=1,
                steps=[Step(type="cpp.publish_brief", input={"pages": p["pages"], "skipped": p["skipped"], "notes": p["notes"], "fingerprint": p["fingerprint"]}),
                       Step(type="cpp.publish_readback", input={"fingerprint": p["fingerprint"]})])
    return card  # a task the owner asks for, judged by its read-back (CHECKS), not an experiment with a metric to move


templates.register(Template(
    TEMPLATE, "Sends CPP Studio's chosen designs to the custom product pages they are mapped to, through a Claude session, and reads them back.",
    "Replacing the en-US iPhone 6.7\" and iPad 13\" screenshots on the listed pages (a new page version where the page is approved). "
    "No App Review submission, no App Store version, no text, link or keyword change.", ("params",), _build))


def make_card(conn, app: str, fingerprint: str) -> dict:
    """A waiting card in the Queue for the plan the owner was shown. Raises ValueError in plain words.
    The owner asks for this card (the Publish button), so it is checked the way every owner-asked card is (inbox, product):
    one open card per subject and a free slot in its lane. The Constitution's review is for cards the engine proposes on its own;
    nothing here goes out before the owner's yes on the card and their written go in the Claude session."""
    d = Draft(template=TEMPLATE, title="Publish the custom product pages from CPP Studio", why="Asked for from Publish on Search · Stores.",
              params={"fingerprint": fingerprint}).from_source("Search · Stores", "cpp-publish")
    card = templates.build_card(conn, app, d)
    with db.tx(conn):  # R22: the duplicate and room checks and the insert are one transaction
        if dup := conn.execute("SELECT id FROM mission WHERE app=? AND template=? AND status IN ('waiting','approved','running','paused')", (app, TEMPLATE)).fetchone():
            raise ValueError(f"A publish card is already open ({dup['id']}). Answer or stop that one first.")
        if dup := missions.open_duplicate(conn, app, card):
            raise ValueError(f"A publish card is already open ({dup}). Answer or stop that one first.")
        if why := missions.Room(conn, app).why_not(card, round_cap=False):
            raise ValueError(f"The Store lane has no free slot, so no card was made: {why}. Answer or stop a waiting Store card, then try again.")
        mid = missions.propose(conn, app=app, card=card, critic={"by": "owner", "reasons": []})
    return {"ok": True, "id": mid, "title": card.result}


# ---- status for the screen --------------------------------------------------------------------------------------------------

def _receipt(conn, mid: str) -> dict | None:
    raw = db.get_setting(conn, f"cpp_publish.{mid}")
    return json.loads(raw) if raw else None


def last(conn, app: str) -> dict | None:
    """The newest publish card: its status, what it waits for, and the per-page results once it has them."""
    m = conn.execute("SELECT * FROM mission WHERE app=? AND template=? ORDER BY created_at DESC LIMIT 1", (app, TEMPLATE)).fetchone()
    if m is None:
        return None
    kind, arg = states.split(m["pause_reason"])
    result = json.loads(m["result"] or "{}")
    receipt = _receipt(conn, m["id"]) or {}
    return {"id": m["id"], "status": m["status"], "title": m["title"], "created_at": m["created_at"], "updated_at": m["updated_at"],
            "waits_for": kind if m["status"] == "paused" else None, "handoff": arg.strip() if kind == "handoff" else None,
            "pages": result.get("pages") or [{"name": p["name"], "result": "written" if not p.get("error") else "error", "detail": p.get("error") or p.get("mode") or ""}
                                              for p in receipt.get("pages") or []]}


def screen(conn, app: str) -> dict:
    return {"plan": plan(conn, app), "last": last(conn, app)}


def changes(card: dict) -> dict | None:
    """The publish card's changes in a few words per page, for the card's Task details (from the plan the yes binds). None for other cards."""
    if card.get("template") != TEMPLATE:
        return None
    inp = next((s.get("input") or {} for s in card.get("steps") or [] if s.get("type") == "cpp.publish_brief"), {})
    pages, screens = [], {}
    for p in inp.get("pages") or []:
        design = f"{p['family'].capitalize()} {p['design']['label']}"
        st = p.get("store") or {}
        how = f"new version from v{st['version']}" if p["action"] == "new version" and st.get("version") else p["action"]
        sets = [(t, p["sets"][t]) for t in SETS.values() if t in p["sets"]]
        pages.append({"name": p["name"], "change": f"{how}; screenshots replaced with {design}",
                      "screens": " · ".join(f"{DEVICE[t]} {len(v)}" for t, v in sets)})
        screens.setdefault(design, [s["label"] for s in (sets[0][1] if sets else [])])
    return {"pages": pages, "screens": [{"design": d, "labels": ls} for d, ls in screens.items()],
            "kept": f"Kept on every page: {', '.join(KEPT)}. Other languages show these en-US screenshots. Not submitted for App Review.",
            "skipped": [{"name": s["name"], "why": s["why"]} for s in inp.get("skipped") or []]}


# ---- the steps --------------------------------------------------------------------------------------------------------------

def _brief_text(mid: str, inp: dict) -> str:
    rows = "\n".join(f"- {p['name']} ({p['family']}, design {p['design']['label']}): {p['action']}; "
                     + ", ".join(f"{DEVICE[t]} {len(v)} screenshots" for t, v in p["sets"].items()) for p in inp["pages"])
    skipped = "\n".join(f"- {s['name']}: {s['why']}" for s in inp.get("skipped") or []) or "- none"
    notes = "\n".join(f"- {n}" for n in inp.get("notes") or [])
    return f"""# Publish custom product pages ({mid})

Needs a Claude session on the owner's Mac. The owner said yes to this card in the Command Center; that yes covers exactly the pages and
screenshots below. It does not cover an App Review submission.

The command reads the design files, the database and the App Store Connect key where the app runs. From the Command Center folder:

1. Dry run, GET only, writes nothing: `ops/container/live.sh cc cpp publish --card {mid}`
   (outside the container: `cc cpp publish --card {mid}`). Read what it prints. If a page is skipped or its state differs from the list
   below, stop and tell the owner.
2. Write: the same command with `--apply --owner-go="<the owner's words>"`. It replaces the en-US {DEVICE['APP_IPHONE_67']} and
   {DEVICE['APP_IPAD_PRO_3GEN_129']} screenshots on each page (a new page version where the page is approved, else its own draft) and
   removes the other languages' own screenshot sets on that version so they show the en-US ones. It is safe to run again: screenshots
   already there are kept.
3. Press "I ran it in a Claude session" on the card. The card reads every page back and shows the result per page on Search · Stores.

Never add `--submit` unless the owner says yes to sending these pages to App Review, separately. Never edit promotional text, deep links,
keywords or page names here.

## Pages ({len(inp['pages'])})
{rows}

## Not changed
{skipped}

## Notes
{notes}
"""


@jobs.handler("cpp.publish_brief", gated=True)
def brief(ctx: jobs.Ctx) -> dict:
    mid = ctx.job["mission_id"]
    path = config.handoffs_dir() / f"{mid}.md"
    if ctx.dry_run:
        return {"would_write": str(path), "pages": len(ctx.input["pages"])}
    got = _receipt(ctx.conn, mid)
    if got and got.get("applied"):
        return {"summary": f"{len(got['pages'])} page(s) written from a Claude session at {got['at']}"}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_brief_text(mid, ctx.input))
    raise jobs.PauseMission(states.make("handoff", str(path)))


def read_back(http, page_id: str) -> dict:
    """The page's newest version and its en-US screenshot checksums per display type (GET only)."""
    vs = stores.asc_get(http, f"appCustomProductPages/{page_id}/appCustomProductPageVersions", limit=20).get("data", [])
    if not vs:
        return {"version": None, "state": None, "sets": {}}
    v = max(vs, key=lambda x: int(x["attributes"].get("version") or 0))
    out = {"version": v["attributes"].get("version"), "state": v["attributes"].get("state"), "version_id": v["id"], "sets": {}}
    locs = stores.asc_get(http, f"appCustomProductPageVersions/{v['id']}/appCustomProductPageLocalizations", limit=50).get("data", [])
    us = next((l for l in locs if l["attributes"].get("locale") == "en-US"), None)
    if us:
        for s in stores.asc_get(http, f"appCustomProductPageLocalizations/{us['id']}/appScreenshotSets", limit=50).get("data", []):
            typ = s["attributes"].get("screenshotDisplayType")
            if typ in DEVICE:
                shots = stores.asc_get(http, f"appScreenshotSets/{s['id']}/appScreenshots", limit=20).get("data", [])
                out["sets"][typ] = [x["attributes"].get("sourceFileChecksum") for x in shots]
    return out


def judge_page(planned: dict, seen: dict) -> dict:
    want = {t: [s["md5"] for s in v] for t, v in planned["sets"].items()}
    have = {t: seen["sets"].get(t) for t in want}
    st = seen.get("state")
    if have == want:
        result = "in review" if st in IN_REVIEW else "live" if st == "APPROVED" else "ready, not submitted"
        detail = f"version {seen.get('version')} {st}"
    else:
        result = "not changed"
        detail = f"version {seen.get('version')} {st}: " + ", ".join(f"{DEVICE[t]} {sum(a == b for a, b in zip(have[t] or [], want[t]))} of {len(want[t])} match"
                                                                     for t in want)
    return {"page_id": planned["page_id"], "name": planned["name"], "result": result, "detail": detail}


@jobs.handler("cpp.publish_readback", gated=True)
def readback(ctx: jobs.Ctx, http=None) -> dict:
    app, mid = ctx.job["app"], ctx.job["mission_id"]
    card = json.loads(ctx.conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])
    planned = next(s["input"] for s in card["steps"] if s["type"] == "cpp.publish_brief")["pages"]
    if ctx.dry_run:
        return {"would_read": len(planned)}
    own = http is None
    http = http or stores.client()
    try:
        results = []
        for p in planned:
            try:
                results.append(judge_page(p, read_back(http, p["page_id"])))
            except (RuntimeError, stores.Denied, stores.Missing) as e:
                results.append({"page_id": p["page_id"], "name": p["name"], "result": "not read", "detail": config.redact(str(e))[:200]})
    finally:
        if own:
            http.close()
    done = sum(r["result"] in ("ready, not submitted", "in review", "live") for r in results)
    missions.finish(ctx.conn, mid, {"summary": f"{done} of {len(results)} pages carry the new screenshots", "pages": results})
    return {"summary": f"{done} of {len(results)} pages read back"}


# ---- the writer (run from a Claude session: `cc cpp publish --card <id>`) ----------------------------------------------------

class Refused(Exception):
    """The card cannot be written now (not approved, not waiting at its Claude session, or no owner's words)."""


def _send(http, method: str, path: str, body: dict | None = None) -> dict:
    time.sleep(float(stores.scfg()["asc_pause_s"]))
    return stores._call(http, method, stores.ASC + path, headers={"Authorization": f"Bearer {stores.asc_token()}"}, json_body=body)


def _upload(http, set_id: str, name: str, blob: bytes, sleep=time.sleep) -> str:
    new = _send(http, "POST", "appScreenshots", {"data": {"type": "appScreenshots", "attributes": {"fileName": name, "fileSize": len(blob)},
                                                          "relationships": {"appScreenshotSet": {"data": {"type": "appScreenshotSets", "id": set_id}}}}})["data"]
    for op in new["attributes"].get("uploadOperations") or []:
        headers = {h["name"]: h["value"] for h in op.get("requestHeaders") or []}
        r = http.request(op["method"], op["url"], headers=headers, content=blob[op["offset"]:op["offset"] + op["length"]], timeout=300)
        if r.status_code >= 400:
            raise RuntimeError(f"{name}: upload part refused ({r.status_code})")
    _send(http, "PATCH", f"appScreenshots/{new['id']}", {"data": {"type": "appScreenshots", "id": new["id"],
                                                                 "attributes": {"uploaded": True, "sourceFileChecksum": hashlib.md5(blob).hexdigest()}}})
    for _ in range(60):
        st = (stores.asc_get(http, f"appScreenshots/{new['id']}")["data"]["attributes"].get("assetDeliveryState") or {}).get("state")
        if st == "COMPLETE":
            return new["id"]
        if st == "FAILED":
            break
        sleep(3)
    _send(http, "DELETE", f"appScreenshots/{new['id']}")
    raise RuntimeError(f"{name}: App Store Connect did not accept the file")


def _replace_set(http, loc_id: str, typ: str, sets: dict, shots: list[dict], files: dict, sleep=time.sleep) -> list[str]:
    """The set holds exactly `shots`, in order. A screenshot already there from the same file is kept, so a rerun writes nothing twice."""
    sid = sets.get(typ) or _send(http, "POST", "appScreenshotSets", {"data": {"type": "appScreenshotSets", "attributes": {"screenshotDisplayType": typ},
                                 "relationships": {"appCustomProductPageLocalization": {"data": {"type": "appCustomProductPageLocalizations", "id": loc_id}}}}})["data"]["id"]
    want = [s["md5"] for s in shots]
    keep: dict = {}
    for x in stores.asc_get(http, f"appScreenshotSets/{sid}/appScreenshots", limit=20).get("data", []):
        m = x["attributes"].get("sourceFileChecksum")
        if m in want and m not in keep and (x["attributes"].get("assetDeliveryState") or {}).get("state") == "COMPLETE":
            keep[m] = x["id"]
        else:
            _send(http, "DELETE", f"appScreenshots/{x['id']}")
    ids = []
    for i, s in enumerate(shots, 1):
        if s["md5"] in keep and keep[s["md5"]] not in ids:
            ids.append(keep[s["md5"]])
        else:
            path = files[s["id"]]
            ids.append(_upload(http, sid, f"{typ.lower()}-{i:02d}{path.suffix}", path.read_bytes(), sleep))
    _send(http, "PATCH", f"appScreenshotSets/{sid}/relationships/appScreenshots", {"data": [{"type": "appScreenshots", "id": i} for i in ids]})
    return want


def _page(http, p: dict, apply: bool, files: dict, sleep=time.sleep) -> dict:
    vs = stores.asc_get(http, f"appCustomProductPages/{p['page_id']}/appCustomProductPageVersions", limit=20).get("data", [])
    v = max(vs, key=lambda x: int(x["attributes"].get("version") or 0)) if vs else None
    st = v["attributes"].get("state") if v else None
    rec = {"page_id": p["page_id"], "name": p["name"], "was": f"v{v['attributes'].get('version')} {st}" if v else "no version"}
    if st == "APPROVED":
        rec["mode"] = "new version"
    elif st in EDITABLE:
        rec["mode"] = "edit draft"
    else:
        return {**rec, "skipped": f"its newest version is {st or 'missing'}; only an approved page or its own draft is changed"}
    if not apply:
        return {**rec, "would": {DEVICE[t]: len(s) for t, s in p["sets"].items()}}
    vid = v["id"] if rec["mode"] == "edit draft" else _send(http, "POST", "appCustomProductPageVersions", {"data": {"type": "appCustomProductPageVersions",
                                                            "relationships": {"appCustomProductPage": {"data": {"type": "appCustomProductPages", "id": p["page_id"]}}}}})["data"]["id"]
    rec["version_id"] = vid
    locs = stores.asc_get(http, f"appCustomProductPageVersions/{vid}/appCustomProductPageLocalizations", limit=50).get("data", [])
    us = next((l for l in locs if l["attributes"].get("locale") == "en-US"), None)
    if us is None:
        return {**rec, "error": "the page has no en-US language"}
    cleared = []
    for loc in locs:
        sets = {s["attributes"]["screenshotDisplayType"]: s["id"] for s in stores.asc_get(http, f"appCustomProductPageLocalizations/{loc['id']}/appScreenshotSets", limit=50).get("data", [])}
        if loc is us:
            rec["sets"] = {t: _replace_set(http, us["id"], t, sets, shots, files, sleep) for t, shots in p["sets"].items()}
        elif sets:
            for sid in sets.values():
                _send(http, "DELETE", f"appScreenshotSets/{sid}")
            cleared.append(loc["attributes"].get("locale"))
    rec["other_languages_cleared"] = cleared
    return rec


def _submit(http, app: str, version_ids: list[str]) -> str:
    sid = stores.app_store_id(app)
    rs = _send(http, "POST", "reviewSubmissions", {"data": {"type": "reviewSubmissions", "attributes": {"platform": "IOS"},
                                                            "relationships": {"app": {"data": {"type": "apps", "id": sid}}}}})["data"]["id"]
    for vid in version_ids:
        _send(http, "POST", "reviewSubmissionItems", {"data": {"type": "reviewSubmissionItems", "relationships": {
            "reviewSubmission": {"data": {"type": "reviewSubmissions", "id": rs}},
            "appCustomProductPageVersion": {"data": {"type": "appCustomProductPageVersions", "id": vid}}}}})
    _send(http, "PATCH", f"reviewSubmissions/{rs}", {"data": {"type": "reviewSubmissions", "id": rs, "attributes": {"submitted": True}}})
    return rs


def apply(conn, mid: str, *, write: bool = False, owner_go: str = "", submit: bool = False, http=None, sleep=time.sleep, say=print) -> dict:
    """Run one publish card's plan against App Store Connect. Without `write`: GET only. With it: only for an approved card that waits at
    its Claude session, with the owner's words recorded. The receipt is kept for the card's read-back step."""
    m = conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()
    if m is None or m["template"] != TEMPLATE:
        raise Refused(f"{mid} is not a publish card")
    card = json.loads(m["card"])
    inp = next(s["input"] for s in card["steps"] if s["type"] == "cpp.publish_brief")
    if write:
        if not m["approved_at"] or m["status"] != "paused" or states.split(m["pause_reason"])[0] != "handoff":
            raise Refused(f"{mid} is {m['status']}; it writes only when approved and waiting for its Claude session")
        if len(owner_go.strip()) < 2:
            raise Refused("say whose yes this is: --owner-go=\"<the owner's words>\"")
        if submit and "review" not in owner_go.lower():
            raise Refused("an App Review submission needs the owner's own words about review in --owner-go")
    lib = cpp_studio.serving()
    if lib is None:
        raise Refused("the design library is not on this machine")
    files = {}
    for p in inp["pages"]:
        for shots in p["sets"].values():
            for s in shots:
                path, _ = lib.asset_path(s["id"])
                if hashlib.md5(path.read_bytes()).hexdigest() != s["md5"]:
                    raise Refused(f"{s['id'][:12]} changed since the yes; make a new card")
                files[s["id"]] = path
    own = http is None
    http = http or stores.client()
    out = {"card": mid, "applied": write, "owner_go": owner_go if write else "", "at": db.iso(), "pages": []}
    try:
        for p in inp["pages"]:
            try:
                rec = _page(http, p, write, files, sleep)
            except (RuntimeError, stores.Denied, stores.Missing, KeyError) as e:  # one page failing does not stop the others
                rec = {"page_id": p["page_id"], "name": p["name"], "error": config.redact(f"{type(e).__name__}: {e}")[:300]}
            out["pages"].append(rec)
            say(f"{p['name']}: " + (rec.get("error") or rec.get("skipped") or f"{rec.get('was')} -> {rec.get('mode')}" + (" (written)" if write else f" would send {rec.get('would')}")))
            if write:
                db.set_setting(conn, f"cpp_publish.{mid}", json.dumps(out))
                conn.commit()
        ready = [r["version_id"] for r in out["pages"] if r.get("version_id") and not r.get("error")]
        if write and submit and ready:
            out["review_submission"] = _submit(http, m["app"], ready)
            say(f"submitted {len(ready)} page version(s) for App Review: {out['review_submission']}")
    finally:
        if own:
            http.close()
    if write:
        db.set_setting(conn, f"cpp_publish.{mid}", json.dumps(out))
        conn.commit()
    else:
        say("DRY RUN: nothing written.")
    return out
