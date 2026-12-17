"""Writing to the stores: `store.push`, the one step that changes anything at App Store Connect or Google Play. It runs only on an approved card (the
yes covers the steps on the card, release.md), writes only the text the checked proposal holds, and goes through `jobs.external_write`, so a retry
reads the store first and never writes twice.
What it never does: create an App Store version, submit one for review, or send one anywhere. Name, subtitle, keywords, description and What's New
go into the EDITABLE version's own language entry only; with no editable version it stops with `look: create the next version in App Store
Connect, then Retry`. Promotional text may go live at once (Apple lets it change on the live version). A language that is not set up is never
created. On Google Play it opens an edit, updates the listing and commits it (Google then reviews it); nothing else is touched.
A 401 or 403 stops the card with `look:` and says the key cannot write. Review replies are written one by one, and the card always shows the exact
text first (cc/missions.py `_needs_preview`)."""
import json

from cc import agent, aso_lane, db, jobs, stores

VERSION_FIELDS = {"keywords": "keywords", "promotional_text": "promotionalText", "description": "description", "whats_new": "whatsNew"}
INFO_FIELDS = {"name": "name", "subtitle": "subtitle"}
PLAY_FIELDS = {"title": "title", "short_description": "shortDescription", "full_description": "fullDescription"}


class NoEditableVersion(Exception):
    """Text that belongs to a version, with no version to put it in."""


def asc_send(http, method: str, path: str, body: dict) -> dict:
    stores.time.sleep(float(stores.scfg()["asc_pause_s"]))
    return stores._call(http, method, stores.ASC + path, headers={"Authorization": f"Bearer {stores.asc_token()}"}, json_body=body)


def _look(why: str):
    return agent.Look(why)


# ---- iOS metadata ----------------------------------------------------------------------------------------------------------

def ios_targets(http, app: str, edits: list[dict]) -> list[dict]:
    """For each edit, the record to change: its kind (version or info), its id and the field's current text, found fresh from App Store Connect.
    Raises NoEditableVersion, or ValueError for a language that is not set up."""
    sid = stores.app_store_id(app)
    live, edit = stores.pick_versions(stores.asc_versions(http, sid))
    infos_live, infos_edit = stores.pick_infos(stores.asc_infos(http, sid))
    cache: dict = {}

    def version_locs(ver):
        k = ("v", ver["id"])
        if k not in cache:
            cache[k] = {l["attributes"]["locale"]: l for l in stores.asc_get(http, f"appStoreVersions/{ver['id']}/appStoreVersionLocalizations", limit=200).get("data", [])}
        return cache[k]

    def info_locs(info):
        k = ("i", info["id"])
        if k not in cache:
            cache[k] = {l["attributes"]["locale"]: l for l in stores.asc_get(http, f"appInfos/{info['id']}/appInfoLocalizations", limit=200).get("data", [])}
        return cache[k]
    out = []
    for e in edits:
        f, loc = e["field"], e["locale"]
        if f in INFO_FIELDS:
            if not infos_edit:
                raise NoEditableVersion(f"{f} can only change in the next version, and there is none")
            rec, kind, attr = info_locs(infos_edit).get(loc), "appInfoLocalizations", INFO_FIELDS[f]
        elif f in VERSION_FIELDS:
            ver = edit or (live if f == "promotional_text" else None)
            if not ver:
                raise NoEditableVersion(f"{f} can only change in the next version, and there is none")
            rec, kind, attr = version_locs(ver).get(loc), "appStoreVersionLocalizations", VERSION_FIELDS[f]
        else:
            raise ValueError(f"{f} is not a field this step writes")
        if rec is None:
            raise ValueError(f"the language {loc} is not set up for {f}. Add it in App Store Connect first; nothing was created.")
        out.append({"kind": kind, "id": rec["id"], "attr": attr, "field": f, "locale": loc, "current": rec["attributes"].get(attr) or "", "text": e["text"]})
    return out


def ios_apply(http, targets: list[dict]) -> None:
    by: dict[tuple, dict] = {}
    for t in targets:
        if t["current"] != t["text"]:
            by.setdefault((t["kind"], t["id"]), {})[t["attr"]] = t["text"]
    for (kind, id_), attrs in by.items():
        asc_send(http, "PATCH", f"{kind}/{id_}", {"data": {"type": kind, "id": id_, "attributes": attrs}})


def push_ios(ctx, http, app: str, edits: list[dict]) -> dict:
    def targets():
        return ios_targets(http, app, edits)

    def verify():
        t = targets()
        return {"store": "ios", "written": [{"locale": x["locale"], "field": x["field"]} for x in t], "already": True} if all(x["current"] == x["text"] for x in t) else None

    def do():
        t = targets()
        ios_apply(http, t)
        again = verify()
        if not again:
            raise RuntimeError("App Store Connect accepted the write but still shows other text")
        return {**again, "already": False}
    return jobs.external_write(ctx, "push:ios", do, verify)


def reply_ios(ctx, http, review_id: str, text: str) -> dict:
    def verify():
        try:
            d = stores.asc_get(http, f"customerReviews/{review_id}/response")
        except RuntimeError:
            return None  # no response yet answers 404
        got = ((d.get("data") or {}).get("attributes") or {}).get("responseBody")
        return {"store": "ios", "review": review_id, "replied": True} if got == text else None

    def do():
        asc_send(http, "POST", "customerReviewResponses", {"data": {"type": "customerReviewResponses", "attributes": {"responseBody": text},
                                                                    "relationships": {"review": {"data": {"type": "customerReviews", "id": review_id}}}}})
        return {"store": "ios", "review": review_id, "replied": True}
    return jobs.external_write(ctx, f"reply:ios:{review_id}", do, verify)


# ---- Google Play -----------------------------------------------------------------------------------------------------------

def _play(http, method: str, path: str, body=None) -> dict:
    return stores._call(http, method, stores.PLAY + path, headers={"Authorization": f"Bearer {stores.play_token(http)}"}, json_body=body)


def play_current(http, pkg: str) -> dict[str, dict]:
    """The listings now, by language, read inside an edit that is deleted straight away."""
    edit = _play(http, "POST", f"{pkg}/edits", {})
    try:
        d = _play(http, "GET", f"{pkg}/edits/{edit['id']}/listings")
    finally:
        try:
            _play(http, "DELETE", f"{pkg}/edits/{edit['id']}")
        except (RuntimeError, stores.Denied):
            pass
    return {l["language"]: l for l in d.get("listings", [])}


def _play_overview_gate(ctx) -> None:
    """REVIEW R56: committing a Play edit sends whatever else is saved in the Console with it (9 custom listings were waiting). Play has no read for its
    publishing overview, so the first push of a card stops once and tells the owner to look; his Retry is the look, recorded in the job so it asks once."""
    out = jobs._output(ctx.conn, ctx.job["id"])
    if out.get("play_overview_seen"):
        return
    out["play_overview_seen"] = db.iso()
    jobs._set_output(ctx, out)
    raise _look("open Google Play Console, Publishing overview, and check which changes are saved but not yet sent. This push commits an edit and Google reviews "
                "everything waiting with it, such as saved custom listings. Nothing was written. When the overview shows only what you expect, press Retry.")


def push_play(ctx, http, app: str, edits: list[dict]) -> dict:
    pkg = stores.play_package(app)
    want: dict[str, dict] = {}
    for e in edits:
        if e["field"] not in PLAY_FIELDS:
            raise ValueError(f"{e['field']} is not a Play listing field")
        want.setdefault(e["locale"], {})[PLAY_FIELDS[e["field"]]] = e["text"]

    def verify():
        now = play_current(http, pkg)
        done = all(loc in now and all((now[loc].get(a) or "") == t for a, t in attrs.items()) for loc, attrs in want.items())
        return {"store": "android", "written": [{"locale": l, "field": a} for l, attrs in want.items() for a in attrs], "already": True} if done else None

    def do():
        edit = _play(http, "POST", f"{pkg}/edits", {})
        for loc, attrs in want.items():
            _play(http, "PATCH", f"{pkg}/edits/{edit['id']}/listings/{loc}", {"language": loc, **attrs})
        _play(http, "POST", f"{pkg}/edits/{edit['id']}:commit")
        return {"store": "android", "written": [{"locale": l, "field": a} for l, attrs in want.items() for a in attrs], "already": False}
    if not ctx.dry_run and not verify():
        _play_overview_gate(ctx)
    return jobs.external_write(ctx, "push:play", do, verify)


def reply_play(ctx, http, app: str, review_id: str, text: str) -> dict:
    pkg = stores.play_package(app)

    def verify():
        try:
            d = _play(http, "GET", f"{pkg}/reviews/{review_id}")
        except RuntimeError:
            return None
        dev = next((c["developerComment"] for c in d.get("comments", []) if "developerComment" in c), None)
        return {"store": "android", "review": review_id, "replied": True} if dev and dev.get("text") == text else None

    def do():
        _play(http, "POST", f"{pkg}/reviews/{review_id}:reply", {"replyText": text})
        return {"store": "android", "review": review_id, "replied": True}
    return jobs.external_write(ctx, f"reply:android:{review_id}", do, verify)


# ---- the step --------------------------------------------------------------------------------------------------------------

@jobs.handler("store.push", gated=True)
def push(ctx: jobs.Ctx) -> dict:
    """Writes the checked text to the store, once: name, subtitle, keywords or promotional text into the editable App Store version, a Play listing, or one review reply at a time. Never creates or submits a version."""
    prop = aso_lane.proposal(ctx)
    if prop is None or prop["status"] != "checked":
        raise agent.Look("there is no checked text to push yet")
    p, store = prop["proposal"], (ctx.input or {}).get("store") or prop["params"].get("store")
    if ctx.dry_run:
        return {"would_write": {"edits": p.get("edits"), "replies": [{"review": r["review_id"], "chars": len(r["text"])} for r in p.get("replies") or []]}, "store": store, "creates_version": False}
    http = stores.client()
    try:
        receipts = []
        try:
            if p.get("replies"):
                for r in p["replies"]:
                    receipts.append((reply_ios if store == "ios" else lambda c, h, rid, t: reply_play(c, h, ctx.job["app"], rid, t))(ctx, http, r["review_id"], r["text"]))
                    ctx.emit("note", f"Replied to review {r['review_id']}.")
            if p.get("edits"):
                receipts.append((push_ios if store == "ios" else push_play)(ctx, http, ctx.job["app"], p["edits"]))
        except stores.Denied as e:
            raise agent.Look(f"the {'App Store Connect' if store == 'ios' else 'Google Play'} key cannot write ({e.status}). Nothing was changed. Give the key the right to edit listings, then Retry.") from None
        except NoEditableVersion as e:
            raise agent.Look(f"{e}. Create the next version in App Store Connect, then Retry.") from None
        except stores.Missing as e:
            raise agent.Look(str(e)) from None
        except ValueError as e:
            raise agent.Look(str(e)) from None
    finally:
        http.close()
    aso_lane.set_status(ctx.conn, ctx.job["mission_id"], "pushed", receipts=receipts, pushed_at=db.iso())
    ctx.emit("note", f"Written to the {'App Store' if store == 'ios' else 'Play'}: {json.dumps(receipts, default=str)[:300]}")
    return {"summary": "Written to the store", "receipts": receipts}
