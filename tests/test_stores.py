"""The stores, read: keys from an allowlist, ES256 signing, mocked App Store / Play / iTunes reads, the snapshot table, the view with no network."""
import base64
import json
import subprocess

import httpx
import pytest

from cc import config, db, stores

LIVE = {"id": "v1", "attributes": {"versionString": "1.6.9", "appStoreState": "READY_FOR_SALE", "createdDate": "2026-11-20T00:00:00Z"}}
EDIT = {"id": "v2", "attributes": {"versionString": "1.7.0", "appStoreState": "PREPARE_FOR_SUBMISSION", "createdDate": "2026-12-01T00:00:00Z"}}


def loc(id_, locale, **kw):
    return {"id": id_, "attributes": {"locale": locale, "keywords": "", "promotionalText": "", "description": "", "whatsNew": "", **kw}}


@pytest.fixture
def keys(conn, tmp_path, monkeypatch):
    """A real P-256 key file and a Play service-account file, saved in the app's .env."""
    p8 = tmp_path / "AuthKey.p8"
    pem = subprocess.run(["openssl", "ecparam", "-genkey", "-name", "prime256v1", "-noout"], capture_output=True, check=True).stdout
    p8.write_bytes(subprocess.run(["openssl", "pkcs8", "-topk8", "-nocrypt"], input=pem, capture_output=True, check=True).stdout)
    rsa = subprocess.run(["openssl", "genrsa", "2048"], capture_output=True, check=True).stdout.decode()
    sa = tmp_path / "play.json"
    sa.write_text(json.dumps({"client_email": "svc@x.iam", "private_key": rsa}))
    env = config.env_file_path()
    env.write_text(env.read_text() + f"ASC_KEY_ID=KID1\nASC_ISSUER_ID=ISS1\nASC_KEY_PATH={p8}\nPLAY_JSON_KEY_PATH={sa}\nPLAY_PACKAGE_NAME=ai.demo\n")
    stores._TOKENS.clear()
    return tmp_path


def router(routes, calls=None):
    def handle(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append((req.method, req.url.path))
        for (method, frag), body in routes.items():
            if req.method == method and frag in str(req.url):
                if isinstance(body, httpx.Response):
                    return body
                return httpx.Response(200, json=body(req) if callable(body) else body)
        return httpx.Response(404, json={"errors": [{"title": "no route"}]})
    return httpx.Client(transport=httpx.MockTransport(handle))


def asc_routes():
    return {
        ("GET", "/apps/6737353977/appStoreVersions"): {"data": [LIVE, EDIT]},
        ("GET", "/apps/6737353977/appInfos"): {"data": [{"id": "i1", "attributes": {"appStoreState": "READY_FOR_DISTRIBUTION"}}, {"id": "i2", "attributes": {"appStoreState": "PREPARE_FOR_SUBMISSION"}}]},
        ("GET", "appStoreVersions/v1/appStoreVersionLocalizations"): {"data": [loc("l1", "en-US", keywords="book,summary", promotionalText="Hi")]},
        ("GET", "appStoreVersions/v2/appStoreVersionLocalizations"): {"data": [loc("l2", "en-US", keywords="book,summary,ideas"), loc("l2d", "de-DE")]},
        ("GET", "appInfos/i1/appInfoLocalizations"): {"data": [{"id": "n1", "attributes": {"locale": "en-US", "name": "Demo", "subtitle": "Books as films"}}]},
        ("GET", "appInfos/i2/appInfoLocalizations"): {"data": [{"id": "n2", "attributes": {"locale": "en-US", "name": "Demo", "subtitle": "Books as films"}}]},
        ("GET", "/appCustomProductPages/p1/appCustomProductPageVersions"): {"data": [{"id": "pv1", "attributes": {"state": "APPROVED", "version": "1"}}]},
        ("GET", "/appCustomProductPageVersions/pv1/appCustomProductPageLocalizations"): {"data": [{"id": "pl1", "attributes": {"locale": "en-US", "promotionalText": "Money"}}]},
        ("GET", "/appCustomProductPageLocalizations/pl1/searchKeywords"): {"data": [{"type": "appKeywords", "id": "growth"}]},
        ("GET", "/apps/6737353977/appCustomProductPages"): {"data": [{"id": "p1", "attributes": {"name": "CPP-MONEY · Money", "visible": True, "url": "u"}}]},
        ("GET", "/apps/6737353977/appEvents"): {"data": [{"id": "e1", "attributes": {"referenceName": "New Year", "eventState": "PUBLISHED", "badge": "SPECIAL_EVENT",
                                                                                   "territorySchedules": [{"eventStart": "2026-12-15T00:00:00Z", "eventEnd": "2027-01-15T00:00:00Z"}]}}]},
        ("GET", "/apps/6737353977/customerReviews"): {"data": [{"id": "r1", "attributes": {"rating": 1, "title": "Meh", "body": "Too slow", "territory": "USA", "createdDate": "2026-12-01T10:00:00Z"},
                                                                 "relationships": {"response": {"data": None}}},
                                                                {"id": "r2", "attributes": {"rating": 5, "title": "Great", "body": "Love it", "territory": "USA", "createdDate": "2026-11-30T10:00:00Z"},
                                                                 "relationships": {"response": {"data": {"id": "x1", "type": "customerReviewResponses"}}}}],
                                                      "included": [{"id": "x1", "type": "customerReviewResponses", "attributes": {"responseBody": "Thank you"}}]},
    }


# ---- keys: by name from the app's .env; key files in config.ROOT or a key folder ------------------------------------------

def test_keys_come_only_from_the_apps_env(conn):
    assert stores.key("ASC_KEY_ID") == (None, None)
    env = config.env_file_path()
    env.write_text(env.read_text() + "ASC_KEY_ID=mine\n")
    assert stores.key("ASC_KEY_ID") == ("mine", "the app's .env")
    assert set(stores.ALLOWED) == {"ASC_KEY_ID", "ASC_ISSUER_ID", "ASC_KEY_PATH", "PLAY_JSON_KEY_PATH", "PLAY_PACKAGE_NAME"}


def test_a_relative_key_path_is_found_in_a_key_folder(conn, tmp_path, monkeypatch):
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "AuthKey_X.p8").write_text("k")
    env = config.env_file_path()
    env.write_text(env.read_text() + "ASC_KEY_PATH=AuthKey_X.p8\n")
    with pytest.raises(stores.Missing):
        stores.key_path("ASC_KEY_PATH")
    monkeypatch.setitem(config.cfg()["stores"], "key_dirs", [str(keys)])
    assert stores.key_path("ASC_KEY_PATH") == keys / "AuthKey_X.p8"


# ---- signing ----------------------------------------------------------------------------------------------------------------

def test_the_der_signature_becomes_the_64_raw_bytes_a_token_wants():
    r, s = b"\x00" + b"\xff" * 32, b"\x01" * 31
    der = b"\x30" + bytes([4 + len(r) + len(s)]) + b"\x02" + bytes([len(r)]) + r + b"\x02" + bytes([len(s)]) + s
    raw = stores._der_to_raw(der)
    assert raw == b"\xff" * 32 + b"\x00" + b"\x01" * 31 and len(raw) == 64


def test_the_app_store_token_is_a_three_part_es256_jwt(keys):
    tok = stores.asc_token()
    head, body, sig = tok.split(".")
    pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
    assert json.loads(base64.urlsafe_b64decode(pad(head))) == {"alg": "ES256", "kid": "KID1", "typ": "JWT"}
    claims = json.loads(base64.urlsafe_b64decode(pad(body)))
    assert claims["iss"] == "ISS1" and claims["aud"] == "appstoreconnect-v1" and claims["exp"] - claims["iat"] <= 1200
    assert len(base64.urlsafe_b64decode(pad(sig))) == 64


# ---- the reads --------------------------------------------------------------------------------------------------------------

def test_the_app_store_read_keeps_live_and_editable_text_pages_events_and_reviews(conn, keys):
    out = stores.refresh(conn, "demo", http=router(asc_routes()), only=["asc"])
    assert out["asc"]["state"] == "ok"
    assert out["asc"]["counts"] == {"languages": 2, "live_version": "1.6.9", "editable_version": "1.7.0", "pages": 1, "events": 1, "reviews": 2}
    v = stores.view(conn, "demo")["ios"]
    states = {(x["state"], x["locale"]) for x in v["listing"]}
    assert ("live", "en-US") in states and ("editable", "de-DE") in states
    en = next(x for x in v["listing"] if x["state"] == "editable" and x["locale"] == "en-US")
    assert en["fields"]["name"]["text"] == "Demo" and en["fields"]["keywords"]["bytes"] == len("book,summary,ideas") and en["fields"]["keywords"]["left"] == 100 - 18
    assert en["source"] == "api" and en["at"]
    assert v["summary"]["live_version"] == "1.6.9" and v["summary"]["editable_version"]["version"] == "1.7.0"
    assert v["pages"][0]["keywords"] == {"en-US": ["growth"]} and v["events"][0]["state"] == "PUBLISHED"
    unanswered = [r for r in v["reviews"] if not r["replied"]]
    assert [r["id"] for r in unanswered] == ["r1"] and v["reviews"][0]["id"] == "r1" and any(r["reply"] == "Thank you" for r in v["reviews"])


def test_the_asc_read_never_sends_anything_but_a_get(conn, keys):
    calls = []
    stores.refresh(conn, "demo", http=router(asc_routes(), calls), only=["asc"])
    assert calls and {m for m, _ in calls} == {"GET"}


def test_a_key_that_is_refused_is_said_in_words_and_offers_the_agent(conn, keys):
    out = stores.refresh(conn, "demo", http=router({("GET", "/appStoreVersions"): httpx.Response(403, json={"errors": []})}), only=["asc"])
    assert out["asc"]["state"] == "denied" and "refused (403)" in out["asc"]["reason"]
    v = stores.view(conn, "demo")
    s = next(x for x in v["sources"] if x["id"] == "asc")
    assert s["state"] == "denied" and s["offer"]["action"] == "fetch" and v["ios"]["listing"] == []  # nothing is made up


def test_a_missing_key_says_which_one(conn, monkeypatch):
    env = config.env_file_path()
    env.write_text("ANTHROPIC_API_KEY=sk-ant-test-0123456789abcdef\n")
    stores._TOKENS.clear()
    out = stores.refresh(conn, "demo", http=router({}), only=["asc", "play_api", "play_bucket"])
    assert out["asc"]["state"] == "missing" and "ASC_KEY_ID" in out["asc"]["reason"]
    assert out["play_api"]["state"] == "missing" and "PLAY_JSON_KEY_PATH" in out["play_api"]["reason"]
    assert out["play_bucket"]["state"] == "missing" and "bucket" in out["play_bucket"]["reason"]


def test_itunes_lookup_and_public_ranks(conn):
    def lookup(req):
        return {"results": [{"trackId": 6737353977, "trackName": "Demo", "version": "1.6.9", "averageUserRating": 4.5, "userRatingCount": 12, "primaryGenreName": "Education", "languageCodesISO2A": ["EN", "DE"]}]}

    def search(req):
        term = req.url.params["term"]
        return {"results": [{"trackId": 1}, {"trackId": 6737353977}] if term == "book summary" else [{"trackId": 1}]}
    http = router({("GET", "itunes.apple.com/lookup"): lookup, ("GET", "itunes.apple.com/search"): search})
    out = stores.refresh(conn, "demo", http=http, only=["itunes", "ranks"], sleep=lambda s: None)
    assert out["itunes"]["counts"] == {"countries": 5} and out["ranks"]["counts"]["ranked"] == 1
    v = stores.view(conn, "demo")["ios"]
    assert v["summary"]["rating"] == 4.5 and v["summary"]["rating_count"] == 12 and v["lookups"][0]["source"] == "public"
    r = next(x for x in v["ranks"] if x["keyword"] == "book summary")
    assert r["position"] == 2 and r["country"] == "us" and r["source"] == "public"
    stores.refresh(conn, "demo", http=router({("GET", "itunes.apple.com/search"): lambda req: {"results": [{"trackId": 6737353977}]}}), only=["ranks"], sleep=lambda s: None)
    r = next(x for x in stores.view(conn, "demo")["ios"]["ranks"] if x["keyword"] == "book summary")
    assert r["position"] == 1 and r["previous"] == 2  # the last reading is kept beside the new one


def test_play_reviews_and_listings_through_a_short_lived_edit(conn, keys):
    calls = []
    now = {"seconds": "1765000000"}
    http = router({("POST", "oauth2.googleapis.com/token"): {"access_token": "tok"},
                   ("GET", "/reviews"): {"reviews": [{"reviewId": "g1", "comments": [{"userComment": {"text": "Crashes", "starRating": 2, "lastModified": now, "reviewerLanguage": "en"}}]},
                                                     {"reviewId": "g2", "comments": [{"userComment": {"text": "Nice", "starRating": 5, "lastModified": now}}, {"developerComment": {"text": "Thanks"}}]}]},
                   ("POST", "/edits"): {"id": "ed1"}, ("DELETE", "/edits/ed1"): httpx.Response(204),
                   ("GET", "/edits/ed1/listings"): {"listings": [{"language": "en-US", "title": "Demo", "shortDescription": "Books as films", "fullDescription": "Long"}]}}, calls)
    out = stores.refresh(conn, "demo", http=http, only=["play_api"])
    assert out["play_api"]["counts"] == {"reviews": 2, "languages": 1}
    assert ("DELETE", "/androidpublisher/v3/applications/ai.demo/edits/ed1") in calls  # the edit is deleted, never committed
    assert not any(":commit" in p for _, p in calls)
    v = stores.view(conn, "demo")["android"]
    assert v["listing"][0]["fields"]["short_description"]["left"] == 80 - len("Books as films") and [r["id"] for r in v["reviews"]][0] == "g1"


def test_the_play_edit_read_can_be_switched_off(conn, keys, monkeypatch):
    monkeypatch.setitem(config.cfg()["stores"], "play_edit_read", False)
    calls = []
    out = stores.refresh(conn, "demo", http=router({("POST", "oauth2.googleapis.com/token"): {"access_token": "t"}, ("GET", "/reviews"): {}}, calls), only=["play_api"])
    assert out["play_api"]["state"] == "ok" and not any(p.endswith("/edits") for _, p in calls)


def test_the_public_play_page(conn, keys):
    html = '<title>Demo - Apps on Google Play</title><div itemprop="starRating"><div>4.3</div></div>... 50+ Downloads ...'
    out = stores.refresh(conn, "demo", http=router({("GET", "play.google.com/store/apps/details"): httpx.Response(200, text=html)}), only=["play_public"])
    assert out["play_public"]["state"] == "ok"
    s = stores.view(conn, "demo")["android"]["summary"]
    assert s["rating"] == 4.3 and s["installs_band"] == "50+" and s["source"] == "public"


def test_a_page_that_shows_nothing_is_an_error_not_a_guess(conn, keys):
    out = stores.refresh(conn, "demo", http=router({("GET", "play.google.com/store/apps/details"): httpx.Response(200, text="<html>nothing</html>")}), only=["play_public"])
    assert out["play_public"]["state"] == "error" and stores.view(conn, "demo")["android"]["summary"]["rating"] is None


def test_one_source_failing_does_not_stop_the_next(conn, keys):
    out = stores.refresh(conn, "demo", http=router({("GET", "itunes.apple.com/lookup"): httpx.Response(500, text="boom")}), only=["itunes", "play_bucket"])
    assert out["itunes"]["state"] == "error" and out["play_bucket"]["state"] == "missing"


# ---- the view makes no network call and few queries ------------------------------------------------------------------------

def test_the_view_touches_neither_the_network_nor_more_than_a_few_queries(conn, keys, monkeypatch):
    stores.refresh(conn, "demo", http=router(asc_routes()), only=["asc"])

    def no_net(*a, **k):
        raise AssertionError("the view must not use the network")
    monkeypatch.setattr(httpx.Client, "send", no_net)
    monkeypatch.setattr(httpx, "request", no_net)
    seen = []
    conn.set_trace_callback(seen.append)
    v = stores.view(conn, "demo")
    conn.set_trace_callback(None)
    assert len([q for q in seen if q.lstrip().upper().startswith("SELECT")]) <= 8
    assert v["ready"] and {s["id"] for s in v["sources"]} == set(stores.SOURCES)


def test_the_view_of_a_never_read_app_says_so(conn):
    v = stores.view(conn, "demo")
    assert all(s["state"] == "never" and "Read the stores now" in s["reason"] for s in v["sources"]) and v["ios"]["listing"] == [] and v["refreshed_at"] is None


def test_counts_use_bytes_for_the_keyword_field():
    c = stores.count("keywords", "büch,sum")
    assert c["chars"] == 8 and c["bytes"] == 9 and c["left"] == 100 - 9
    assert stores.count("name", "x" * 31)["left"] == -1


def test_the_single_flight_blocks_a_second_run(conn):
    stores.claim(conn, "demo", "refresh")
    with pytest.raises(stores.Busy):
        stores.claim(conn, "demo", "refresh")
    stores.finish_run(conn, "demo", "refresh", "done")
    stores.claim(conn, "demo", "refresh")


def test_one_app_store_id_is_read_by_the_stores_and_the_reviews_collect():
    assert config.apps()["demo"]["ids"]["app_store_id"] == "6737353977" and "app_store_id" not in stores.acfg("demo")
    assert stores.app_store_id("demo") == "6737353977"
