"""The stores, read: what the App Store and Google Play show about the app right now, kept in the `store_snapshot` table.
Free and read-only. Every item keeps its `source` (`api` a store's own API with our key, `public` a page or API anyone can read, `agent` the
read-only agent fetcher, cc/fetcher.py) and when it was fetched. A source that cannot be reached (no key, no permission, no bucket) is recorded in
words, with what to do; nothing is ever made up. `view` answers from the table alone: no network on a request. `refresh` is the only reader, run by
the schedule (`stores.refresh`) or `POST /api/stores/refresh`. Writing to a store is cc/store_push.py, on an approved card only.
Keys: by name from the app's .env only. A *_KEY_PATH that is relative is looked for in config.ROOT, then in each folder of `stores.key_dirs`."""
import base64
import json
import re
import subprocess
import tempfile
import threading
import time
from datetime import timedelta
from pathlib import Path

import httpx

from cc import config, db

ALLOWED = ("ASC_KEY_ID", "ASC_ISSUER_ID", "ASC_KEY_PATH", "PLAY_JSON_KEY_PATH", "PLAY_PACKAGE_NAME")
DEFAULTS = {"key_dirs": [], "lookup_countries": ["us", "gb", "in", "ca", "au"], "rank_countries": ["us"], "rank_pause_s": 3.0,
            "rank_max_keywords": 40, "asc_pause_s": 0.15, "review_limit": 50, "play_edit_read": True, "play_bucket": None, "timeout_s": 40}
ASC = "https://api.appstoreconnect.apple.com/v1/"
PLAY = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications/"
ITUNES = "https://itunes.apple.com/"
EDITABLE = ("PREPARE_FOR_SUBMISSION", "DEVELOPER_REJECTED", "REJECTED", "METADATA_REJECTED")
LIVE_STATES = ("READY_FOR_SALE", "READY_FOR_DISTRIBUTION")
LIMITS = {"name": 30, "subtitle": 30, "keywords": 100, "promotional_text": 170, "description": 4000, "whats_new": 4000,
          "title": 30, "short_description": 80, "full_description": 4000}
SOURCES = {  # id: (store, what it reads, where it comes from)
    "itunes": ("ios", "Public App Store listing, rating and reviews count", "public"),
    "ranks": ("ios", "Where we rank for each keyword (public App Store search)", "public"),
    "asc": ("ios", "Listing text per language, versions, custom pages, events, reviews", "api"),
    "play_api": ("android", "Listing text per language and reviews", "api"),
    "play_public": ("android", "Public Play page: rating and installs band", "public"),
    "play_bucket": ("android", "Play Console stats export (installs, listing visitors)", "api")}
FETCH_FOR = {  # what the agent fetch can offer when a read cannot reach
    "asc": "Ask the agent to read the public App Store page instead.", "play_api": "Ask the agent to read the public Play page and what it shows.",
    "play_bucket": "Ask the agent to find Play store stats from public sources.", "play_public": "Ask the agent to read the Play page.",
    "tags": "Ask the agent to read the App Store tags Apple shows for the app (no API exposes them)."}


class Missing(Exception):
    """A read that cannot start: no key, no setting. The message says what to do."""


class Denied(Exception):
    """The store answered 401 or 403: the key cannot do this."""

    def __init__(self, status: int, what: str = ""):
        super().__init__(f"{status} from the store" + (f" ({what})" if what else ""))
        self.status = status


def scfg() -> dict:
    return {**DEFAULTS, **(config.cfg().get("stores") or {})}


def acfg(app: str) -> dict:
    """`aso:` in apps/<app>.yaml: ids, languages, target keywords, questions."""
    return (config.apps().get(app) or {}).get("aso") or {}


def configured(app: str) -> bool:
    return bool(acfg(app))


# ---- keys: by name from the app's .env ----------------------------------------------------------------------------------------

def key(name: str) -> tuple[str | None, str | None]:
    """(value, where it came from): the app's .env, or (None, None)."""
    if v := config.secret_or_none(name):
        return v, "the app's .env"
    return None, None


def key_source(name: str) -> str | None:
    return key(name)[1]


def _need(name: str) -> str:
    v, _ = key(name)
    if not v:
        raise Missing(f"{name} is not saved. Add it to the app's .env.")
    return v


def key_dirs() -> list[Path]:
    """Folders a relative *_KEY_PATH is looked for in, after config.ROOT (config.yaml `stores.key_dirs`)."""
    return [Path(d).expanduser() for d in (scfg().get("key_dirs") or []) if isinstance(d, str) and d]


def resolve_key_file(raw: str, name: str) -> Path:
    p = Path(raw).expanduser()
    for cand in ([p] if p.is_absolute() else [config.ROOT / p, *(d / p for d in key_dirs())]):
        if cand.is_file():
            return cand
    raise Missing(f"{name} points at a file that is not there.")


def key_path(name: str) -> Path:
    """The file a *_KEY_PATH name points at: absolute, or relative to config.ROOT or one of key_dirs()."""
    raw, _ = key(name)
    if not raw:
        raise Missing(f"{name} is not saved. Add it to the app's .env.")
    return resolve_key_file(raw, name)


# ---- signing (openssl: the venv has no crypto library) ------------------------------------------------------------------------

def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _der_to_raw(der: bytes, size: int = 32) -> bytes:
    """An ECDSA signature from openssl (DER) as the r||s bytes a JWT wants."""
    i = 2 + (der[1] - 0x80 if der[1] & 0x80 else 0)
    parts = []
    for _ in range(2):
        n = der[i + 1]
        parts.append(der[i + 2:i + 2 + n].lstrip(b"\x00").rjust(size, b"\x00"))
        i += 2 + n
    return b"".join(parts)


def _openssl_sign(key_file: Path, data: bytes) -> bytes:
    r = subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(key_file)], input=data, capture_output=True, timeout=20)
    if r.returncode:
        raise RuntimeError("could not sign with the key file")
    return r.stdout


_TOKENS: dict = {}


def asc_token(prefix: str = "ASC") -> str:
    """An App Store Connect token (ES256, 15 minutes, kept 10) from <prefix>_KEY_ID, <prefix>_ISSUER_ID and <prefix>_KEY_PATH."""
    now = int(time.time())
    if (t := _TOKENS.get(prefix)) and t[0] > now:
        return t[1]
    kid, iss, path = _need(f"{prefix}_KEY_ID"), _need(f"{prefix}_ISSUER_ID"), key_path(f"{prefix}_KEY_PATH")
    head = _b64(json.dumps({"alg": "ES256", "kid": kid, "typ": "JWT"}).encode())
    body = _b64(json.dumps({"iss": iss, "iat": now, "exp": now + 900, "aud": "appstoreconnect-v1"}).encode())
    sig = _der_to_raw(_openssl_sign(path, f"{head}.{body}".encode()))
    _TOKENS[prefix] = (now + 600, f"{head}.{body}.{_b64(sig)}")
    return _TOKENS[prefix][1]


def play_token(http, scope: str = "https://www.googleapis.com/auth/androidpublisher") -> str:
    """A Google access token for the Play service account (RS256 assertion, exchanged at Google; kept 50 minutes)."""
    now = int(time.time())
    if (t := _TOKENS.get(scope)) and t[0] > now:
        return t[1]
    try:
        info = json.loads(key_path("PLAY_JSON_KEY_PATH").read_text())
        pem, email = info["private_key"], info["client_email"]
    except (OSError, ValueError, KeyError):
        raise Missing("the Play service-account file cannot be read.") from None
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    body = _b64(json.dumps({"iss": email, "scope": scope, "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3000}).encode())
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "k.pem"
        f.write_text(pem)
        f.chmod(0o600)
        sig = _openssl_sign(f, f"{head}.{body}".encode())
    r = http.post("https://oauth2.googleapis.com/token", data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": f"{head}.{body}.{_b64(sig)}"})
    if r.status_code in (400, 401, 403):
        raise Denied(r.status_code, "Google did not accept the service account")
    r.raise_for_status()
    _TOKENS[scope] = (now + 3000, r.json()["access_token"])
    return _TOKENS[scope][1]


# ---- HTTP ----------------------------------------------------------------------------------------------------------------

def client() -> httpx.Client:
    return httpx.Client(timeout=scfg()["timeout_s"], follow_redirects=True)


def _call(http, method: str, url: str, *, headers=None, params=None, json_body=None) -> dict:
    """One call. 401 and 403 are `Denied`; any other failure is a RuntimeError with no key in it."""
    try:
        r = http.request(method, url, headers=headers, params=params, json=json_body)
    except httpx.HTTPError as e:
        raise RuntimeError(config.redact(f"{type(e).__name__}: {e}")) from None
    if r.status_code in (401, 403):
        raise Denied(r.status_code)
    if r.status_code >= 400:
        raise RuntimeError(config.redact(f"{r.status_code} from {url.split('?')[0].split('/v')[0]}: {r.text[:200]}"))
    return r.json() if r.content else {}


def asc_get(http, path: str, _key: str = "ASC", **params) -> dict:
    time.sleep(float(scfg()["asc_pause_s"]))
    return _call(http, "GET", ASC + path, headers={"Authorization": f"Bearer {asc_token(_key)}"}, params=params or None)


def play_get(http, path: str, **params) -> dict:
    return _call(http, "GET", PLAY + path, headers={"Authorization": f"Bearer {play_token(http)}"}, params=params or None)


# ---- the snapshot table --------------------------------------------------------------------------------------------------

def put(conn, app: str, store: str, kind: str, key_: str, value, source: str, *, status: str = "ok", note: str | None = None) -> None:
    conn.execute("INSERT INTO store_snapshot(app,store,kind,key,value,source,fetched_at,status,note) VALUES(?,?,?,?,?,?,?,?,?) "
                 "ON CONFLICT(app,store,kind,key) DO UPDATE SET value=excluded.value, source=excluded.source, fetched_at=excluded.fetched_at, status=excluded.status, note=excluded.note",
                 (app, store, kind, key_, json.dumps(value, default=str, sort_keys=True), source, db.iso(), status, note))


def keep_only(conn, app: str, store: str, kind: str, keys: set[str], source: str | None = None) -> None:
    """Drop the rows of a kind that this read did not return (a review that is gone, a language that was removed)."""
    for r in conn.execute("SELECT key FROM store_snapshot WHERE app=? AND store=? AND kind=?" + (" AND source=?" if source else ""), (app, store, kind, *([source] if source else ()))).fetchall():
        if r["key"] not in keys:
            conn.execute("DELETE FROM store_snapshot WHERE app=? AND store=? AND kind=? AND key=?", (app, store, kind, r["key"]))


def rows(conn, app: str) -> list[dict]:
    return [{**dict(r), "value": json.loads(r["value"])} for r in conn.execute("SELECT * FROM store_snapshot WHERE app=?", (app,))]


def _source_row(conn, app: str, sid: str, state: str, reason: str, counts: dict | None = None) -> None:
    store, what, tag = SOURCES[sid]
    put(conn, app, store, "source", sid, {"id": sid, "what": what, "state": state, "reason": reason, "counts": counts or {}}, tag, status=state, note=reason)


# ---- counts --------------------------------------------------------------------------------------------------------------

def count(field: str, text: str) -> dict:
    """The text with its length: characters, bytes (the keyword field is counted in bytes), the limit and what is left."""
    text = text or ""
    limit = LIMITS.get(field)
    used = len(text.encode()) if field == "keywords" else len(text)
    return {"text": text, "chars": len(text), "bytes": len(text.encode()), "limit": limit, "left": None if limit is None else limit - used}


# ---- iOS: public lookup and search ---------------------------------------------------------------------------------------

def app_store_id(app: str) -> str:
    sid = str(((config.apps().get(app) or {}).get("ids") or {}).get("app_store_id") or "")
    if not sid:
        raise Missing("the App Store id is not set (ids.app_store_id in the app's file).")
    return sid


def read_itunes(conn, app: str, http) -> dict:
    sid, n = app_store_id(app), 0
    seen = set()
    for country in scfg()["lookup_countries"]:
        d = _call(http, "GET", ITUNES + "lookup", params={"id": sid, "country": country})
        item = (d.get("results") or [None])[0]
        if not item:
            continue
        put(conn, app, "ios", "lookup", country, {"country": country, "name": item.get("trackName"), "version": item.get("version"), "rating": item.get("averageUserRating"),
                                                 "rating_count": item.get("userRatingCount"), "current_version_rating": item.get("averageUserRatingForCurrentVersion"),
                                                 "current_version_count": item.get("userRatingCountForCurrentVersion"), "released": item.get("currentVersionReleaseDate"),
                                                 "category": item.get("primaryGenreName"), "languages": len(item.get("languageCodesISO2A") or []), "url": item.get("trackViewUrl")}, "public")
        seen.add(country)
        n += 1
    keep_only(conn, app, "ios", "lookup", seen)
    if not n:
        raise Missing(f"the public App Store has no app with id {sid}.")
    return {"countries": n}


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[\w'&-]+", (text or "").lower()) if w]


def rank_terms(conn, app: str) -> list[str]:
    """Keywords to rank: the app's money terms and its target list first, then the live keyword field and the custom pages' keywords (saved facts), in that order, no repeats."""
    # the money terms, then the app's own targets, ahead of the keyword-field words: the slots are filled in this order, so a stray word ("te", "48") never pushes one out
    out: list[str] = [str(t) for t in acfg(app).get("money_terms") or []] + [str(t) for t in acfg(app).get("targets") or []]
    row = conn.execute("SELECT value FROM store_snapshot WHERE app=? AND store='ios' AND kind='listing' AND key='live:en-US'", (app,)).fetchone()
    if row:
        out += [w.strip() for w in (json.loads(row["value"]).get("keywords") or "").split(",") if w.strip()]
    for r in conn.execute("SELECT value FROM store_snapshot WHERE app=? AND store='ios' AND kind='page'", (app,)):
        for words in (json.loads(r["value"]).get("keywords") or {}).values():
            out += [str(w) for w in words]
    for r in conn.execute("SELECT value FROM fact WHERE app=? AND valid_to IS NULL AND subject LIKE 'cpp:%' AND predicate LIKE 'keywords:%'", (app,)):
        try:
            out += [str(w) for w in json.loads(r["value"])]
        except ValueError:
            pass
    return list(dict.fromkeys(w.lower() for w in out if w))[:int(scfg()["rank_max_keywords"])]


def read_ranks(conn, app: str, http, sleep=time.sleep) -> dict:
    """Our place in the public App Store search for each keyword and country (1 to 200; none when we are not in the first 200)."""
    sid = app_store_id(app)
    terms, n, found, seen = rank_terms(conn, app), 0, 0, set()
    if not terms:
        raise Missing("there is no keyword to rank: the live keyword field is not read yet and the app's file lists no targets.")
    for country in scfg()["rank_countries"]:
        for term in terms:
            d = _call(http, "GET", ITUNES + "search", params={"term": term, "country": country, "entity": "software", "limit": 200})
            pos = next((i + 1 for i, x in enumerate(d.get("results") or []) if str(x.get("trackId")) == sid), None)
            k = f"{country}:{term}"
            old = conn.execute("SELECT value FROM store_snapshot WHERE app=? AND store='ios' AND kind='rank' AND key=?", (app, k)).fetchone()
            prev = json.loads(old["value"]) if old else {}
            put(conn, app, "ios", "rank", k, {"keyword": term, "country": country, "position": pos, "results": len(d.get("results") or []),
                                              "previous": prev.get("position"), "previous_at": prev.get("at") or None, "at": db.iso()}, "public")
            seen.add(k)
            db.upsert_metric(conn, app, db.iso()[:10], "ranks", "ranked", 0.0 if pos is None else 1.0, f"rank:{k}")  # R74: history is kept; the snapshot above is overwritten daily
            if pos is not None:
                db.upsert_metric(conn, app, db.iso()[:10], "ranks", "position", float(pos), f"rank:{k}")
            n += 1
            found += pos is not None
            sleep(float(scfg()["rank_pause_s"]))
    keep_only(conn, app, "ios", "rank", seen)
    return {"keywords": len(terms), "checked": n, "ranked": found}


# ---- iOS: App Store Connect (GET only) -----------------------------------------------------------------------------------

def asc_versions(http, sid: str) -> list[dict]:
    d = asc_get(http, f"apps/{sid}/appStoreVersions", limit=20, **{"filter[platform]": "IOS"})
    return [{"id": v["id"], "version": v["attributes"].get("versionString"), "state": v["attributes"].get("appStoreState"), "created": (v["attributes"].get("createdDate") or "")[:10]}
            for v in d.get("data", [])]


def pick_versions(versions: list[dict]) -> tuple[dict | None, dict | None]:
    """(live, editable): the version for sale and the one whose text can still be changed."""
    live = next((v for v in versions if v["state"] in LIVE_STATES), None)
    edit = next((v for v in versions if v["state"] in EDITABLE), None)
    return live, edit


def asc_infos(http, sid: str) -> list[dict]:
    d = asc_get(http, f"apps/{sid}/appInfos", limit=10)
    return [{"id": i["id"], "state": i["attributes"].get("appStoreState") or i["attributes"].get("state")} for i in d.get("data", [])]


def pick_infos(infos: list[dict]) -> tuple[dict | None, dict | None]:
    live = next((i for i in infos if i["state"] in LIVE_STATES), None)
    edit = next((i for i in infos if i["state"] in EDITABLE), None)
    return live, edit


def read_asc(conn, app: str, http) -> dict:
    sid = app_store_id(app)
    token_ok = asc_token()  # raises Missing when a key is not saved
    del token_ok
    counts = {}
    versions = asc_versions(http, sid)
    live, edit = pick_versions(versions)
    infos_live, infos_edit = pick_infos(asc_infos(http, sid))
    put(conn, app, "ios", "versions", "all", {"versions": versions, "live": live, "editable": edit}, "api")
    texts, seen = {}, set()
    for state, ver, info in (("live", live, infos_live), ("editable", edit, infos_edit)):
        if not ver:
            continue
        for loc in asc_get(http, f"appStoreVersions/{ver['id']}/appStoreVersionLocalizations", limit=200).get("data", []):
            a = loc["attributes"]
            texts[(state, a["locale"])] = {"state": state, "version": ver["version"], "version_id": ver["id"], "locale": a["locale"], "localization_id": loc["id"],
                                           "keywords": a.get("keywords") or "", "promotional_text": a.get("promotionalText") or "", "description": a.get("description") or "",
                                           "whats_new": a.get("whatsNew") or "", "name": None, "subtitle": None, "info_id": info["id"] if info else None, "info_localization_id": None}
        if info:
            for loc in asc_get(http, f"appInfos/{info['id']}/appInfoLocalizations", limit=200).get("data", []):
                a, t = loc["attributes"], texts.get((state, loc["attributes"]["locale"]))
                if t is not None:
                    t.update(name=a.get("name"), subtitle=a.get("subtitle"), info_localization_id=loc["id"])
    for (state, locale), v in texts.items():
        put(conn, app, "ios", "listing", f"{state}:{locale}", v, "api")
        seen.add(f"{state}:{locale}")
    keep_only(conn, app, "ios", "listing", seen)
    counts["languages"] = len({loc for _, loc in texts})
    counts["live_version"] = live["version"] if live else None
    counts["editable_version"] = edit["version"] if edit else None
    counts["pages"], counts["events"], counts["reviews"] = _asc_pages(conn, app, http, sid), _asc_events(conn, app, http, sid), _asc_reviews(conn, app, http, sid)
    return counts


def _asc_pages(conn, app: str, http, sid: str) -> int:
    seen = set()
    for p in asc_get(http, f"apps/{sid}/appCustomProductPages", limit=50).get("data", []):
        versions = asc_get(http, f"appCustomProductPages/{p['id']}/appCustomProductPageVersions", limit=10).get("data", [])
        vers = [{"id": v["id"], "state": v["attributes"].get("state"), "version": v["attributes"].get("version")} for v in versions]
        top = next((v for v in vers if v["state"] in ("APPROVED", "READY_FOR_REVIEW", "WAITING_FOR_REVIEW", "IN_REVIEW", "PREPARE_FOR_SUBMISSION")), vers[0] if vers else None)
        promo, kws = "", {}
        if top:
            for l in asc_get(http, f"appCustomProductPageVersions/{top['id']}/appCustomProductPageLocalizations", limit=50).get("data", [])[:12]:
                loc = l["attributes"].get("locale")
                if loc == "en-US":
                    promo = l["attributes"].get("promotionalText") or ""
                words = [k["id"] for k in asc_get(http, f"appCustomProductPageLocalizations/{l['id']}/searchKeywords", limit=50).get("data", [])]
                if words:
                    kws[loc] = words
        put(conn, app, "ios", "page", p["id"], {"id": p["id"], "name": p["attributes"].get("name"), "visible": p["attributes"].get("visible"), "versions": vers, "promotional_text": promo, "keywords": kws, "url": p["attributes"].get("url")}, "api")
        seen.add(p["id"])
    keep_only(conn, app, "ios", "page", seen)
    return len(seen)


def _asc_events(conn, app: str, http, sid: str) -> int:
    seen = set()
    for e in asc_get(http, f"apps/{sid}/appEvents", limit=50).get("data", []):
        a = e["attributes"]
        sched = (a.get("territorySchedules") or [{}])[0]
        put(conn, app, "ios", "event", e["id"], {"id": e["id"], "name": a.get("referenceName"), "state": a.get("eventState"), "badge": a.get("badge"), "start": (sched.get("eventStart") or "")[:10], "end": (sched.get("eventEnd") or "")[:10]}, "api")
        seen.add(e["id"])
    keep_only(conn, app, "ios", "event", seen)
    return len(seen)


def _asc_reviews(conn, app: str, http, sid: str) -> int:
    d = asc_get(http, f"apps/{sid}/customerReviews", limit=int(scfg()["review_limit"]), sort="-createdDate", include="response")
    replies = {i["id"]: i["attributes"] for i in d.get("included", []) if i.get("type") == "customerReviewResponses"}
    seen = set()
    for r in d.get("data", []):
        a = r["attributes"]
        rid = ((r.get("relationships") or {}).get("response") or {}).get("data") or {}
        reply = replies.get(rid.get("id")) if rid else None
        put(conn, app, "ios", "review", r["id"], {"id": r["id"], "rating": a.get("rating"), "title": a.get("title"), "body": a.get("body"), "territory": a.get("territory"),
                                                  "at": (a.get("createdDate") or "")[:10], "replied": bool(rid), "reply": (reply or {}).get("responseBody")}, "api")
        seen.add(r["id"])
    keep_only(conn, app, "ios", "review", seen, "api")
    return len(seen)


# ---- Google Play ----------------------------------------------------------------------------------------------------------

def play_package(app: str) -> str:
    v, _ = key("PLAY_PACKAGE_NAME")
    pkg = v or acfg(app).get("play_package")
    if not pkg:
        raise Missing("PLAY_PACKAGE_NAME is not saved. Add it to the app's .env.")
    return pkg


def read_play_api(conn, app: str, http) -> dict:
    pkg, counts = play_package(app), {}
    play_token(http)
    d = play_get(http, f"{pkg}/reviews", maxResults=int(scfg()["review_limit"]))
    seen = set()
    for r in d.get("reviews", []):
        cs = r.get("comments") or []
        user = next((c["userComment"] for c in cs if "userComment" in c), {})
        dev = next((c["developerComment"] for c in cs if "developerComment" in c), None)
        put(conn, app, "android", "review", r["reviewId"], {"id": r["reviewId"], "rating": user.get("starRating"), "title": None, "body": user.get("text"), "territory": user.get("reviewerLanguage"),
                                                           "at": time.strftime("%Y-%m-%d", time.gmtime(int((user.get("lastModified") or {}).get("seconds") or 0))), "replied": dev is not None,
                                                           "reply": (dev or {}).get("text"), "version": user.get("appVersionName")}, "api")
        seen.add(r["reviewId"])
    keep_only(conn, app, "android", "review", seen, "api")
    counts["reviews"] = len(seen)
    if scfg()["play_edit_read"]:
        counts["languages"] = _play_listings(conn, app, http, pkg)
    else:
        counts["languages"] = "skipped: reading a listing needs a short-lived edit (config stores.play_edit_read)"
    return counts


def _play_listings(conn, app: str, http, pkg: str) -> int:
    """Listings can only be read inside an edit. The edit is opened, read and deleted at once; nothing is changed or committed."""
    h = {"Authorization": f"Bearer {play_token(http)}"}
    edit = _call(http, "POST", PLAY + f"{pkg}/edits", headers=h, json_body={})
    try:
        d = _call(http, "GET", PLAY + f"{pkg}/edits/{edit['id']}/listings", headers=h)
    finally:
        try:
            _call(http, "DELETE", PLAY + f"{pkg}/edits/{edit['id']}", headers=h)
        except (RuntimeError, Denied):
            pass
    seen = set()
    for l in d.get("listings", []):
        put(conn, app, "android", "listing", l["language"], {"locale": l["language"], "state": "live", "title": l.get("title") or "", "short_description": l.get("shortDescription") or "",
                                                            "full_description": l.get("fullDescription") or ""}, "api")
        seen.add(l["language"])
    keep_only(conn, app, "android", "listing", seen)
    return len(seen)


def parse_play_page(html: str) -> dict:
    """The rating and the installs band from the public Play page. Pages change; a field that is not found is left out, never guessed."""
    out = {}
    if m := re.search(r'<div[^>]*itemprop="starRating"[^>]*>\s*<div[^>]*>([\d.,]+)', html) or re.search(r'"ratingValue"\s*:\s*"?([\d.]+)', html) or re.search(r'aria-label="Rated ([\d.]+) stars', html):
        out["rating"] = float(m.group(1).replace(",", "."))
    if m := re.search(r'"ratingCount"\s*:\s*"?(\d+)', html) or re.search(r'([\d.,KkMm]+)\s*(?:reviews|ratings)\b', html):
        out["rating_count"] = m.group(1)
    if m := re.search(r'>\s*([\d.,]+[KMB]?\+)\s*</div>\s*<div[^>]*>\s*Downloads', html) or re.search(r'([\d,]+[KMB]?\+)\s*Downloads', html):
        out["installs_band"] = m.group(1)
    if m := re.search(r"<title[^>]*>([^<]+)</title>", html):
        out["title"] = re.sub(r"\s*-\s*Apps on Google Play\s*$", "", m.group(1)).strip()
    return out


def read_play_public(conn, app: str, http) -> dict:
    pkg = play_package(app)
    try:
        r = http.get("https://play.google.com/store/apps/details", params={"id": pkg, "hl": "en_US", "gl": "US"})
    except httpx.HTTPError as e:
        raise RuntimeError(config.redact(f"{type(e).__name__}: {e}")) from None
    if r.status_code == 404:
        raise Missing(f"Google Play has no public page for {pkg}.")
    r.raise_for_status()
    info = parse_play_page(r.text)
    if not info:
        raise RuntimeError("the public Play page was read but showed no rating or installs; its layout may have changed")
    put(conn, app, "android", "public", pkg, {"package": pkg, **info}, "public")
    return {k: v for k, v in info.items() if k != "title"} or {}


def read_play_bucket(conn, app: str, http) -> dict:
    """Play Console stats from the export bucket: the latest monthly installs overview. Needs `stores.play_bucket` and read access to it."""
    bucket = scfg().get("play_bucket")
    if not bucket:
        raise Missing("no Play stats bucket is set (stores.play_bucket). In Play Console, Download reports shows its name, and the service account needs read access.")
    pkg = play_package(app)
    tok = play_token(http, "https://www.googleapis.com/auth/devstorage.read_only")
    d = _call(http, "GET", f"https://storage.googleapis.com/storage/v1/b/{bucket}/o", headers={"Authorization": f"Bearer {tok}"}, params={"prefix": f"stats/installs/installs_{pkg}_", "maxResults": 24})
    names = sorted(i["name"] for i in d.get("items", []) if i["name"].endswith("_overview.csv"))
    if not names:
        raise Missing("the stats bucket has no installs report for this app yet.")
    r = http.get(f"https://storage.googleapis.com/storage/v1/b/{bucket}/o/{names[-1].replace('/', '%2F')}", headers={"Authorization": f"Bearer {tok}"}, params={"alt": "media"})
    r.raise_for_status()
    text = r.content.decode("utf-16", "ignore") if r.content[:2] in (b"\xff\xfe", b"\xfe\xff") else r.text
    lines = [ln.split(",") for ln in text.strip().splitlines()]
    head, data = lines[0], lines[1:]
    recent = [dict(zip(head, row)) for row in data[-28:]]
    put(conn, app, "android", "stats", "installs", {"file": names[-1], "days": recent}, "api")
    return {"days": len(recent)}


# ---- the refresh ---------------------------------------------------------------------------------------------------------

READERS = {"itunes": read_itunes, "asc": read_asc, "ranks": read_ranks, "play_api": read_play_api, "play_public": read_play_public, "play_bucket": read_play_bucket}
ORDER = ("itunes", "asc", "ranks", "play_api", "play_public", "play_bucket")  # asc before ranks: the keyword field feeds the ranks


def refresh(conn, app: str, http=None, only: list[str] | None = None, sleep=time.sleep) -> dict:
    """Read every source once (free, GET only). Each ends as ok, missing (a key or setting is not there), denied (the key cannot read it) or error.
    One source failing never stops the next. Returns {source: {state, reason, counts}}."""
    if not configured(app):
        raise Missing("this app has no stores setup (aso: in its file).")
    own = http is None
    http = http or client()
    out = {}
    try:
        for sid in ORDER:
            if only and sid not in only:
                continue
            try:
                fn = READERS[sid]
                counts = fn(conn, app, http, sleep) if sid == "ranks" else fn(conn, app, http)
                _source_row(conn, app, sid, "ok", "", counts)
                out[sid] = {"state": "ok", "reason": "", "counts": counts}
            except Missing as e:
                _source_row(conn, app, sid, "missing", str(e))
                out[sid] = {"state": "missing", "reason": str(e), "counts": {}}
            except Denied as e:
                why = f"The key was refused ({e.status}). It may not have the right to read this."
                _source_row(conn, app, sid, "denied", why)
                out[sid] = {"state": "denied", "reason": why, "counts": {}}
            except (RuntimeError, ValueError, KeyError, OSError, subprocess.SubprocessError) as e:
                why = config.redact(f"{type(e).__name__}: {e}")[:200]
                _source_row(conn, app, sid, "error", why)
                out[sid] = {"state": "error", "reason": why, "counts": {}}
        db.set_setting(conn, f"stores.refreshed.{app}", db.iso())
    finally:
        if own:
            http.close()
    return out


# ---- one run at a time, in the background ---------------------------------------------------------------------------------

RUN_STALE_S = 1800


class Busy(Exception):
    """A run of this kind is already going."""


def run_state(conn, app: str, kind: str) -> dict:
    try:
        v = json.loads(db.get_setting(conn, f"stores.run.{kind}.{app}") or "{}")
    except ValueError:
        v = {}
    if v.get("state") == "running" and (db.age_s(v.get("at")) or 0) > RUN_STALE_S:
        v = {**v, "state": "stopped", "note": "It stopped without finishing."}  # the process that started it is gone
    return v


def claim(conn, app: str, kind: str, note: str = "") -> None:
    """Take the single flight for a kind of run, or raise Busy. The check and the write are one statement, so two clicks cannot both start."""
    with db.tx(conn):
        if run_state(conn, app, kind).get("state") == "running":
            raise Busy(f"A {kind} is already running.")
        db.set_setting(conn, f"stores.run.{kind}.{app}", json.dumps({"state": "running", "at": db.iso(), "note": note}))


def finish_run(conn, app: str, kind: str, state: str, note: str = "", **more) -> None:
    db.set_setting(conn, f"stores.run.{kind}.{app}", json.dumps({"state": state, "at": db.iso(), "note": note[:300], **more}))


def start_refresh(app: str, sync: bool = False) -> dict:
    """The free read of every source, in a thread (the ranks alone take a couple of minutes). `sync` runs it here (tests, the schedule)."""
    conn = db.connect()
    try:
        claim(conn, app, "refresh")
    finally:
        conn.close()

    def go():
        c = db.connect()
        try:
            out = refresh(c, app)
            bad = [f"{k}: {v['reason']}" for k, v in out.items() if v["state"] != "ok"]
            finish_run(c, app, "refresh", "done", "; ".join(bad)[:250] or "Every source was read.", sources={k: v["state"] for k, v in out.items()})
            return "done"
        except Exception as e:  # noqa: BLE001 - a run that dies must say so, not stay "running"
            finish_run(c, app, "refresh", "stopped", config.redact(f"{type(e).__name__}: {e}"))
            return "stopped"
        finally:
            c.close()
    if sync:
        state = go()
        return {"ok": state == "done", "state": state}  # the schedule marks its day done only after success (REVIEW R14)
    else:
        threading.Thread(target=go, daemon=True, name="stores-refresh").start()
    return {"ok": True, "state": "running"}


def last_refresh(conn, app: str) -> str | None:
    return db.get_setting(conn, f"stores.refreshed.{app}")


# ---- the view: from the table, a few queries, no network ------------------------------------------------------------------

def _funnel(conn, app: str, days: int = 28) -> dict:
    since = (db.utcnow().date() - timedelta(days=days)).isoformat()
    m = {r["metric"]: (r["v"], r["at"]) for r in conn.execute("SELECT metric, SUM(value) v, MAX(fetched_at) at FROM metric_daily WHERE app=? AND source='asc' AND dim='' AND day>=? AND metric IN ('store_impressions','page_views','downloads') GROUP BY metric", (app, since))}
    if not m:
        return {"days": days, "source": "api", "at": None, "impressions": None, "page_views": None, "downloads": None, "tap_rate": None, "conversion": None, "note": "No App Store Connect numbers are stored for this window."}
    imp, views, dl = (m.get(k, (None, None))[0] for k in ("store_impressions", "page_views", "downloads"))
    return {"days": days, "source": "api", "at": max(v[1] for v in m.values() if v[1]), "impressions": imp, "page_views": views, "downloads": dl,
            "tap_rate": (views / imp) if imp and views is not None else None, "conversion": (dl / views) if views and dl is not None else None, "note": None}


def _listing_item(v: dict, store: str) -> dict:
    fields = ("name", "subtitle", "keywords", "promotional_text", "description", "whats_new") if store == "ios" else ("title", "short_description", "full_description")
    return {"locale": v["locale"], "state": v.get("state", "live"), "version": v.get("version"), "fields": {f: count(f, v.get(f) or "") for f in fields}}


def view(conn, app: str, now=None) -> dict:
    """The contract's object for `GET /api/v1/stores`. Reads the snapshot table (one query), the funnel (one), the saved page facts (one) and what the
    owner did with suggestions (one). Makes no network call."""
    allrows = rows(conn, app)
    by: dict[tuple, list[dict]] = {}
    for r in allrows:
        by.setdefault((r["store"], r["kind"]), []).append(r)

    def items(store, kind):
        return sorted(by.get((store, kind), []), key=lambda r: r["key"])

    def tag(r):
        return {"source": r["source"], "at": r["fetched_at"]}

    sources = []
    for sid, (store, what, tagname) in SOURCES.items():
        r = next((x for x in by.get((store, "source"), []) if x["key"] == sid), None)
        v = r["value"] if r else None
        state = v["state"] if v else "never"
        reason = v["reason"] if v else "Not read yet. Read the stores now."
        sources.append({"id": sid, "store": store, "what": what, "source": tagname, "state": state, "reason": reason, "counts": (v or {}).get("counts") or {}, "at": r["fetched_at"] if r else None,
                        "offer": None if state == "ok" else ({"action": "fetch", "what": FETCH_FOR[sid]} if sid in FETCH_FOR else None)})
    lookups = {r["key"]: r["value"] | tag(r) for r in items("ios", "lookup")}
    us = lookups.get("us") or next(iter(lookups.values()), None)
    vs = (items("ios", "versions") or [None])[0]
    versions = vs["value"] if vs else {"versions": [], "live": None, "editable": None}
    listing = [{**_listing_item(r["value"], "ios"), **tag(r)} for r in items("ios", "listing")]
    live_en = next((r["value"] for r in items("ios", "listing") if r["key"] == "live:en-US"), None)
    reviews_ios = _reviews(items("ios", "review"), tag)
    ranks = [{**r["value"], **tag(r)} for r in items("ios", "rank")]
    pages = [{**r["value"], **tag(r)} for r in items("ios", "page")]
    cpp_facts = {}
    for f in conn.execute("SELECT subject, predicate, value FROM fact WHERE app=? AND valid_to IS NULL AND subject LIKE 'cpp:%' AND predicate LIKE 'keywords:%'", (app,)):
        cpp_facts.setdefault(f["subject"][4:], {})[f["predicate"].split(":", 1)[1]] = json.loads(f["value"])
    play_pub = (items("android", "public") or [None])[0]
    play_listing = [{**_listing_item(r["value"], "android"), **tag(r)} for r in items("android", "listing")]
    reviews_play = _reviews(items("android", "review"), tag)
    agent = [{**r["value"], **tag(r)} for r in items("agent", "fact")]
    tags = next((a for a in agent if a.get("topic") == "tags"), None)
    answers = ai_answers(conn, app)
    out = {"app": app, "ready": configured(app), "refreshed_at": last_refresh(conn, app), "run": {"refresh": run_state(conn, app, "refresh"), "fetch": run_state(conn, app, "fetch")}, "sources": sources,
           "ios": {"summary": {"rating": us and us.get("rating"), "rating_count": us and us.get("rating_count"), "live_version": (versions.get("live") or {}).get("version"),
                               "editable_version": versions.get("editable"), "read_at": max((r["fetched_at"] for r in allrows if r["store"] == "ios" and r["kind"] != "source"), default=None),
                               "source": us["source"] if us else None},
                   "lookups": list(lookups.values()), "listing": listing, "ranks": ranks, "funnel": {**_funnel(conn, app), "source": "api"},
                   "pages": [{**p, "keywords": p.get("keywords") or cpp_facts.get(_page_key(p["name"]), {})} for p in pages], "events": [{**r["value"], **tag(r)} for r in items("ios", "event")],
                   "reviews": reviews_ios, "keyword_field": live_en and count("keywords", live_en.get("keywords") or "")},
           "android": {"summary": {"rating": play_pub and play_pub["value"].get("rating"), "installs_band": play_pub and play_pub["value"].get("installs_band"),
                                   "rating_count": play_pub and play_pub["value"].get("rating_count"), "read_at": max((r["fetched_at"] for r in allrows if r["store"] == "android" and r["kind"] != "source"), default=None),
                                   "source": "public" if play_pub else None},
                       "listing": play_listing, "reviews": reviews_play, "stats": next(({**r["value"], **tag(r)} for r in items("android", "stats")), None),
                       "keyword_listings": play_keyword_listings(app)},
           "tags": tags, "ai_answers": answers, "agent_facts": agent}
    return out


def _reviews(rows_: list[dict], tag) -> list[dict]:
    """Unanswered first, newest first inside each group."""
    out = sorted(({**r["value"], **tag(r)} for r in rows_), key=lambda x: x.get("at") or "", reverse=True)
    return sorted(out, key=lambda x: bool(x.get("replied")))


def play_keyword_listings(app: str) -> list[dict]:
    """The Play keyword (custom store) listings saved on the drive, and whether the app's file marks each one live. Play's API does not list them, so
    "live" is only what the owner wrote down (`aso.play_keyword_listings.live`); the source is `drive`."""
    c = acfg(app).get("play_keyword_listings") or {}
    d = Path(c.get("dir") or "")
    if not c.get("dir") or not d.is_dir():
        return []
    live = set(c.get("live") or [])
    return [{"key": p.name, "live": p.name in live, "source": "drive"} for p in sorted(d.iterdir()) if p.is_dir() and not p.name.startswith((".", "_"))]


def _page_key(name: str | None) -> str:
    return re.sub(r"^CPP-", "", (name or "").split(" · ")[0].strip())


def ai_answers(conn, app: str) -> dict:
    """Whether the AI answer panel names us for the app-type questions (the newest answer of each question and engine). Stored by cc/search.py."""
    from cc import search
    qs = [{**{"text": q}, "id": search.qid(q)} for q in acfg(app).get("app_questions") or []]
    if not qs:
        return {"questions": [], "asked": 0, "named": 0}
    ids = {q["id"]: q["text"] for q in qs}
    got = {}
    for r in conn.execute(f"SELECT question_id, engine, named, cited_us, names, at FROM search_answer WHERE app=? AND question_id IN ({','.join('?' * len(ids))}) ORDER BY id", (app, *ids)):
        got[(r["question_id"], r["engine"])] = {"engine": r["engine"], "named": bool(r["named"]), "cited_us": bool(r["cited_us"]), "names": json.loads(r["names"] or "[]"), "at": r["at"]}
    questions = [{"id": i, "text": t, "answers": [v for (qid, _), v in got.items() if qid == i]} for i, t in ids.items()]
    asked = [q for q in questions if q["answers"]]
    return {"questions": questions, "asked": len(asked), "named": sum(any(a["named"] for a in q["answers"]) for q in asked), "source": "agent" if asked else None}
