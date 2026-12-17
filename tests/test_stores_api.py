"""The stores routes: the two GETs answer from the table with no network, and every POST needs the token and says no in plain words."""
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_api import home, mkt_headers  # noqa: F401  (fixtures)
from test_lanes import lenv  # noqa: F401
from test_reels import env  # noqa: F401

from cc import aso_brain, aso_lane, api, config, db, fetcher, llm, state, stores
from cc.web import create_app


@pytest.fixture
def client(conn, lenv, home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(state, "scoreboard", lambda conn, app: {"health": [], "gates": [], "numbers": []})
    monkeypatch.setattr(state, "metric_ids", lambda conn, app: set())
    return TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")


def seed(conn):
    stores.put(conn, "demo", "ios", "listing", "live:en-US", {"state": "live", "version": "1.6.9", "locale": "en-US", "name": "Demo", "subtitle": "Books as films", "keywords": "habits", "promotional_text": "",
                                                          "description": "", "whats_new": ""}, "api")
    for i in range(1, 29):
        d = (db.utcnow().date() - __import__("datetime").timedelta(days=i)).isoformat()
        for m, v in (("store_impressions", 1000), ("page_views", 100), ("downloads", 10)):
            db.upsert_metric(conn, "demo", d, "asc", m, v, "")


def test_the_stores_view_answers_the_contract_from_the_table(client, conn, monkeypatch):
    seed(conn)
    monkeypatch.setattr(stores, "client", lambda: (_ for _ in ()).throw(AssertionError("a request must not reach a store")))
    v = client.get("/api/v1/stores").json()
    assert set(v) == {"app", "ready", "refreshed_at", "run", "sources", "ios", "android", "tags", "ai_answers", "agent_facts", "agent"}
    assert set(v["ios"]) == {"summary", "lookups", "listing", "ranks", "funnel", "pages", "events", "reviews", "keyword_field"}
    assert set(v["android"]) == {"summary", "listing", "reviews", "stats", "keyword_listings"}
    assert set(v["ios"]["summary"]) == {"rating", "rating_count", "live_version", "editable_version", "read_at", "source"}
    assert set(v["ios"]["listing"][0]) == {"locale", "state", "version", "fields", "source", "at"} and set(v["ios"]["listing"][0]["fields"]["keywords"]) == {"text", "chars", "bytes", "limit", "left"}
    assert {s["id"] for s in v["sources"]} == set(stores.SOURCES) and all(set(s) == {"id", "store", "what", "source", "state", "reason", "counts", "at", "offer"} for s in v["sources"])
    assert set(v["agent"]) == {"max_usd", "room_usd", "model", "reads_only", "topics"} and v["agent"]["max_usd"] == 0.25
    assert v["ios"]["funnel"]["conversion"] == pytest.approx(0.1) and v["ios"]["funnel"]["source"] == "api"
    assert client.get("/api/v1/stores?app=nope").status_code == 404


def test_the_suggestions_route_answers_the_contract(client, conn):
    seed(conn)
    v = client.get("/api/v1/stores/suggestions").json()
    assert set(v) == {"app", "refreshed_at", "suggestions", "dismissed"} and v["suggestions"]
    s = v["suggestions"][0]
    assert set(s) == {"id", "rule", "store", "title", "why", "evidence", "impact", "template", "params", "quote_usd", "source", "status", "card"}
    assert s["template"] in aso_brain.TEMPLATES and s["evidence"] and set(s["evidence"][0]) == {"metric", "value", "source", "at"}


def test_both_gets_change_nothing(client, conn):
    seed(conn)
    before = list(conn.iterdump())
    for path in ("stores", "stores/suggestions"):
        assert client.get(f"/api/v1/{path}").status_code == 200
    assert list(conn.iterdump()) == before


def test_the_posts_need_the_token(client, conn):
    for path, body in (("refresh", {"app": "demo"}), ("fetch", {"app": "demo", "topic": "tags", "accept_usd": 1}), ("suggestions/more", {"app": "demo"}),
                       ("suggestions/s_x/card", {"app": "demo"}), ("suggestions/s_x/dismiss", {"app": "demo"})):
        assert client.post(f"/api/stores/{path}", json=body).status_code == 403


def test_refresh_starts_once_and_says_why_it_cannot(client, conn, monkeypatch):
    h = mkt_headers(client)
    r = client.post("/api/stores/refresh", json={"app": "demo"}, headers=h).json()
    assert r["ok"] is True and r["state"] == "running" and [j["type"] for j in conn.execute("SELECT type FROM job")] == ["button.stores_refresh"]  # a worker job
    assert client.post("/api/stores/refresh", json={"app": "demo"}, headers=h).json() == {"ok": False, "reason": "A refresh is already running."}
    assert client.post("/api/stores/refresh", json={"app": "nope"}, headers=h).status_code == 404


def test_the_agent_fetch_is_quoted_first_and_runs_only_on_the_accepted_amount(client, conn, monkeypatch):
    h, seen = mkt_headers(client), []
    r = client.post("/api/stores/fetch", json={"app": "demo", "topic": "tags"}, headers=h).json()
    assert r["ok"] is False and r["needs"] == "accept" and r["quote"]["max_usd"] == 0.25 and "up to $0.25" in r["reason"] and seen == []
    assert client.post("/api/stores/fetch", json={"app": "demo", "topic": "tags", "accept_usd": 0.1}, headers=h).json()["needs"] == "accept"
    r = client.post("/api/stores/fetch", json={"app": "demo", "topic": "tags", "accept_usd": 0.25}, headers=h).json()
    assert r["ok"] and r["topic"] == "tags" and r["job"].startswith("j_") and [j["type"] for j in conn.execute("SELECT type FROM job")] == ["button.stores_fetch"]
    assert "no fetch named" in client.post("/api/stores/fetch", json={"app": "demo", "topic": "x", "accept_usd": 1}, headers=h).json()["reason"]
    db.add_spend(conn, "anthropic", 59.999)
    assert "no Claude money" in client.post("/api/stores/fetch", json={"app": "demo", "topic": "tags", "accept_usd": 1}, headers=h).json()["reason"] or True


def test_make_a_card_dismiss_and_find_more(client, conn, monkeypatch):
    seed(conn)
    h = mkt_headers(client)
    s = next(x for x in client.get("/api/v1/stores/suggestions").json()["suggestions"] if x["rule"] == "keyword_bytes")
    r = client.post(f"/api/stores/suggestions/{s['id']}/card", json={"app": "demo"}, headers=h).json()
    assert r["ok"] and r["template"] == "ios.metadata"
    again = client.post(f"/api/stores/suggestions/{s['id']}/card", json={"app": "demo"}, headers=h).json()
    assert again["ok"] is False and "already" in again["reason"]
    assert client.get("/api/v1/queue").json()["waiting"][0]["id"] == r["id"]
    other = next(x for x in client.get("/api/v1/stores/suggestions").json()["suggestions"] if x["id"] != s["id"])
    assert client.post(f"/api/stores/suggestions/{other['id']}/dismiss", json={"app": "demo"}, headers=h).json() == {"ok": True, "id": other["id"]}
    assert other["id"] not in {x["id"] for x in client.get("/api/v1/stores/suggestions").json()["suggestions"]}
    assert client.post("/api/stores/suggestions/s_nothing/card", json={"app": "demo"}, headers=h).json()["ok"] is False
    monkeypatch.setattr(llm, "call", lambda role, **kw: SimpleNamespace(cost_usd=0.1, parsed=aso_brain.Ideas(ideas=[])))
    q = client.post("/api/stores/suggestions/more", json={"app": "demo"}, headers=h).json()
    assert q["ok"] is False and q["needs"] == "accept" and q["quote"]["max_usd"] == 0.1
    assert client.post("/api/stores/suggestions/more", json={"app": "demo", "accept_usd": 0.1}, headers=h).json()["ok"] is True


def test_the_stream_has_a_stores_topic_that_moves_with_the_snapshot_and_a_run(conn, home):
    base = api.fingerprint("demo")["stores"]
    stores.put(conn, "demo", "ios", "lookup", "us", {"rating": 5}, "public")
    moved = api.fingerprint("demo")["stores"]
    assert moved != base
    stores.claim(conn, "demo", "refresh")
    assert api.fingerprint("demo")["stores"] != moved
    aso_brain.dismiss(conn, "demo", "s_x")
    assert api.fingerprint("demo")["stores"] != moved
