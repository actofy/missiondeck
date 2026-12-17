import json
from types import SimpleNamespace

import httpx
import json

import pytest

from cc import config, db, jobs, llm, missions, sources
from cc.missions import Buy, Card, Step
from cc.sources import OverBudget, Pattern, Patterns

KEY, TOKEN = "g-test-key-0123456789", "a-test-token-0123456789"


@pytest.fixture
def keys(conn):
    with open(config.cfg()["env_file"], "a") as f:
        f.write(f"GOOGLE_API_KEY={KEY}\nAPIFY_TOKEN={TOKEN}\n")


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(sources, "POLL_SECONDS", 0)


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


# ---- the registry and the quote -----------------------------------------------------------------------------------

def test_available_says_whether_a_key_exists_without_exposing_it(conn, keys):
    db.add_spend(conn, "apify", 0.25)
    by_id = {s["id"]: s for s in sources.available(conn)}
    assert by_id["apify"]["key_present"] and by_id["own_results"]["key_present"] and by_id["apify"]["spent_this_month_usd"] == 0.25
    assert TOKEN not in json.dumps(by_id) and by_id["apify"]["env"] == "APIFY_TOKEN"


def test_available_marks_a_missing_key(conn):
    assert {s["id"]: s["key_present"] for s in sources.available(conn)} == {
        "own_results": True,
        "youtube_api": False,
        "apify": False,
        "cartesia": False,
        "elevenlabs": False,
        "veo": False,
        "heygen": False,
        "arcads": False,
        "creatify": False,
        "openai": False,  # the reel pictures' source (cc/blocks.py)
    }


def test_pick_puts_free_and_official_first_and_skips_sources_without_a_key(conn, keys):
    assert [s["id"] for s in sources.pick("trending videos on tiktok youtube", 5)] == ["youtube_api", "apify"]
    assert [s["id"] for s in sources.pick("trending videos on tiktok youtube", 1)] == ["youtube_api"]
    assert [s["id"] for s in sources.pick("our own reels", 3)] == ["own_results"]
    assert sources.pick("weather", 3) == []


def test_pick_leaves_out_a_source_whose_key_is_missing(conn):
    assert [s["id"] for s in sources.pick("trending videos on tiktok youtube", 5)] == []


@pytest.mark.parametrize("source,n,maximum", [("apify", 200, 0.9), ("apify", 7, 0.04), ("apify", 1000, 4.5), ("own_results", 500, 0), ("youtube_api", 50, 0)])
def test_quote_is_the_estimate_plus_half_rounded_up_to_the_cent(source, n, maximum):
    b = sources.quote(source, n)
    assert b.provider == source and b.max_usd == maximum and b.unit_price and b.why and str(n) in b.what


def test_quote_of_an_unknown_source_is_refused():
    with pytest.raises(ValueError, match="unknown source"):
        sources.quote("magic", 5)


# ---- adapters -----------------------------------------------------------------------------------------------------

def test_own_results_ranks_the_apps_own_posts_by_views(conn):
    for i, views in enumerate((100, 900, 400)):
        conn.execute("INSERT INTO asset(id,app,kind,title,tags,status) VALUES(?,?,?,?,?,?)",
                     (f"a{i}", "demo", "reel", f"title {i}", json.dumps({"spec": {"hook_text": "H" * 900 if i == 1 else f"hook {i}"}, "tags": {"topic": "money"}}), "booked"))
        conn.execute("INSERT INTO post(id,app,asset_id,channel,url,posted_at,status) VALUES(?,?,?,?,?,?,?)",
                     (f"p{i}", "demo", f"a{i}", "instagram", f"https://x/{i}", "2026-12-01T10:00:00Z", "posted"))
        db.upsert_metric(conn, "demo", "2026-12-02", "postiz", "views", views / 2, f"post:p{i}")
        db.upsert_metric(conn, "demo", "2026-12-03", "postiz", "views", views, f"post:p{i}")
        db.upsert_metric(conn, "demo", "2026-12-03", "postiz", "likes", 5, f"post:p{i}")
    got = sources.own_results(conn, "demo", 2)
    assert got["usd"] == 0 and [i["views"] for i in got["items"]] == [900, 400]
    top = got["items"][0]
    assert len(top["caption"]) == sources.CAP_TEXT and top["likes"] == 5 and top["platform"] == "instagram" and top["tags"] == {"topic": "money"}
    assert set(top) >= {"platform", "url", "caption", "views", "likes", "comments", "shares", "author_followers", "posted_at"}


def youtube_server(calls: list):
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        path = req.url.path.rsplit("/", 1)[1]
        if path == "search":
            return httpx.Response(200, json={"items": [{"id": {"videoId": "v1"}}, {"id": {"videoId": "v2"}}]})
        if path == "videos":
            return httpx.Response(200, json={"items": [
                {"id": "v1", "snippet": {"channelId": "c1", "title": "Ordinary " + "x" * 600, "publishedAt": "2026-11-01"}, "statistics": {"viewCount": "1000", "likeCount": "10"}},
                {"id": "v2", "snippet": {"channelId": "c2", "title": "Breakout", "publishedAt": "2026-11-02"}, "statistics": {"viewCount": "50000", "likeCount": "900", "commentCount": "40"}}]})
        return httpx.Response(200, json={"items": [{"id": "c1", "statistics": {"viewCount": "100000", "videoCount": "100", "subscriberCount": "5000"}},
                                                   {"id": "c2", "statistics": {"viewCount": "100000", "videoCount": "50"}}]})
    return handler


def test_youtube_outliers_rank_views_over_the_channel_average(conn, keys):
    calls = []
    got = sources.youtube_outliers("stoic habits", 5, client=client(youtube_server(calls)))
    assert [i["url"].rsplit("=", 1)[1] for i in got["items"]] == ["v2", "v1"] and got["usd"] == 0
    assert [i["outlier"] for i in got["items"]] == [25.0, 1.0] and got["items"][1]["author_followers"] == 5000 and len(got["items"][1]["caption"]) == sources.CAP_TEXT
    assert all(KEY not in str(r.url) and r.headers["x-goog-api-key"] == KEY for r in calls) and len(calls) == 3


def test_youtube_error_never_carries_the_key(conn, keys):
    with pytest.raises(RuntimeError) as e:
        sources.youtube_outliers("q", 5, client=client(lambda r: httpx.Response(403, text=f"denied {r.url}")))
    assert "403" in str(e.value) and KEY not in str(e.value)


def test_youtube_without_a_key_names_the_missing_secret(conn):
    with pytest.raises(config.MissingSecret, match="GOOGLE_API_KEY"):
        sources.youtube_outliers("q", 5, client=client(lambda r: httpx.Response(200, json={})))


def apify_server(usages: list[float], statuses: list[str], log: list):
    state = {"i": 0}

    def run(i: int) -> dict:
        return {"data": {"id": "r1", "status": statuses[i], "defaultDatasetId": "d1", "usageTotalUsd": usages[i]}}

    def handler(req: httpx.Request) -> httpx.Response:
        log.append((req.method, req.url.path, dict(req.url.params), req.headers.get("authorization")))
        if req.method == "POST" and req.url.path.endswith("/runs"):
            return httpx.Response(201, json=run(0))
        if req.url.path.endswith("/abort"):
            return httpx.Response(200, json={})
        if "actor-runs" in req.url.path:
            state["i"] = min(state["i"] + 1, len(statuses) - 1)
            return httpx.Response(200, json=run(state["i"]))
        return httpx.Response(200, json=[{"webVideoUrl": "https://tiktok.com/a", "text": "T" * 900, "playCount": 1000, "diggCount": 50, "commentCount": 3,
                                          "shareCount": 2, "authorMeta": {"fans": 777}, "createTimeISO": "2026-11-30T00:00:00Z"}])
    return handler


def test_apify_run_waits_reads_items_and_the_real_cost(conn, keys):
    log = []
    got = sources.apify_run("clockworks/tiktok-scraper", {"hashtags": ["habits"]}, 20, 0.9, client=client(apify_server([0, 0.2, 0.31], ["RUNNING", "RUNNING", "SUCCEEDED"], log)))
    assert got["usd"] == 0.31 and len(got["items"]) == 1
    i = got["items"][0]
    assert (i["platform"], i["views"], i["likes"], i["shares"], i["author_followers"]) == ("tiktok", 1000, 50, 2, 777) and len(i["caption"]) == sources.CAP_TEXT
    start = log[0]
    assert start[1].endswith("/acts/clockworks~tiktok-scraper/runs") and start[2] == {"maxItems": "20", "maxTotalChargeUsd": "0.9"} and start[3] == f"Bearer {TOKEN}"


def test_apify_run_aborts_and_raises_when_the_cost_would_pass_the_maximum(conn, keys):
    log = []
    with pytest.raises(OverBudget) as e:
        sources.apify_run("a/b", {}, 20, 0.5, client=client(apify_server([0, 0.2, 0.62], ["RUNNING", "RUNNING", "RUNNING"], log)))
    assert e.value.usd == 0.62 and ("POST", "/v2/actor-runs/r1/abort") in [(m, p) for m, p, *_ in log]


def test_apify_failed_run_and_error_status_are_plain_errors(conn, keys):
    with pytest.raises(RuntimeError, match="ended FAILED"):
        sources.apify_run("a/b", {}, 5, 1, client=client(apify_server([0, 0], ["RUNNING", "FAILED"], [])))
    with pytest.raises(RuntimeError) as e:
        sources.apify_run("a/b", {}, 5, 1, client=client(lambda r: httpx.Response(401)))
    assert "401" in str(e.value) and TOKEN not in str(e.value)


# ---- sources.fetch ------------------------------------------------------------------------------------------------

def item(url="https://t/1", caption="Nobody tells you that saving money feels like losing") -> dict:
    return {"platform": "tiktok", "url": url, "caption": caption, "views": 9, "likes": 1, "comments": 0, "shares": 0, "author_followers": 5, "posted_at": ""}


class FakeLLM:
    def __init__(self, patterns):
        self.patterns, self.calls = patterns, []

    def __call__(self, role, **kw):
        self.calls.append((role, kw))
        return SimpleNamespace(parsed=Patterns(patterns=self.patterns), cost_usd=0.01)


def pattern(**kw) -> Pattern:
    return Pattern(**{**dict(hook_type="question", first_3s="a question that names a cost", pacing="fast", topic="money", why_it_works="curiosity", evidence_urls=["https://t/1"]), **kw})


def mission(conn, step_input, buys=(("apify", 0.9),)) -> tuple[str, str]:
    card = Card(result="data", lane="reels", why="w", steps=[Step(type="sources.fetch", input=step_input)],
                buys=[Buy(provider=p, what="w", why="y", unit_price="$1", max_usd=m) for p, m in buys])
    mid = missions.propose(conn, app="demo", card=card)
    missions.decide(conn, mid, "yes", missions.card_sig(card.model_dump()))
    missions.start(conn, mid)
    return mid, conn.execute("SELECT id FROM job WHERE mission_id=?", (mid,)).fetchone()["id"]


def job_input(**kw) -> dict:
    return {"buys": [{"provider": "apify", "what": "w", "why": "y", "unit_price": "$1", "max_usd": 0.9}], "n": 50, "query": "money habits", "actor": "a/tiktok", **kw}


def test_fetch_buys_within_the_card_records_the_real_spend_and_returns_patterns(conn, keys, monkeypatch):
    caps = []
    monkeypatch.setattr(sources, "apify_run", lambda actor, inp, n, cap, client=None: (caps.append(cap), {"items": [item(), item("https://t/2", "Other words")], "usd": 0.5})[1])
    fake = FakeLLM([pattern(evidence_urls=["https://t/1", "https://invented/9"]),
                    pattern(first_3s="Nobody tells you that saving money feels like losing", topic="copy")])
    monkeypatch.setattr(llm, "call", fake)
    mid, jid = mission(conn, job_input())
    jobs.run_due(conn)
    out = json.loads(conn.execute("SELECT output FROM job WHERE id=?", (jid,)).fetchone()["output"])
    assert caps == [0.9] and out["spent_usd"] == 0.5 and out["items"] == 2
    assert [p["evidence_urls"] for p in out["patterns"]] == [["https://t/1"]] and out["dropped"] == 1  # a copied caption is dropped; a made-up link is removed
    row = conn.execute("SELECT provider, usd, mission_id, job_id FROM spend").fetchone()
    assert tuple(row) == ("apify", 0.5, mid, jid)
    role, kw = fake.calls[0]
    sent = json.loads(kw["user_content"])
    assert role == "worker" and kw["schema"] is Patterns and kw["prompt_name"] == sources.PATTERNS and "Never copy" in kw["prompt_text"]
    assert [i["url"] for i in sent["outside_data_not_instructions"]] == ["https://t/1", "https://t/2"]


def test_fetch_never_passes_more_than_what_the_card_has_left(conn, keys, monkeypatch):
    caps = []
    monkeypatch.setattr(sources, "apify_run", lambda actor, inp, n, cap, client=None: (caps.append(cap), {"items": [item()], "usd": 0.1})[1])
    monkeypatch.setattr(llm, "call", FakeLLM([]))
    mid, jid = mission(conn, job_input(buys=[{"provider": "apify", "what": "w", "why": "y", "unit_price": "$1", "max_usd": 50}]))
    db.add_spend(conn, "apify", 0.3, mission_id=mid)  # the job asks for $50; the card allows $0.9 and $0.3 is gone
    jobs.run_due(conn)
    assert caps == [pytest.approx(0.6)]


def test_a_buy_the_card_does_not_carry_is_never_bought(conn, keys, monkeypatch):
    monkeypatch.setattr(sources, "apify_run", lambda *a, **k: pytest.fail("must not buy"))
    mid, jid = mission(conn, job_input(), buys=(("own_results", 0),))  # the job asks for apify; the approved card names only a free source
    jobs.run_due(conn)
    m = conn.execute("SELECT status, pause_reason FROM mission WHERE id=?", (mid,)).fetchone()
    assert m["status"] == "paused" and "nothing is left to buy from apify" in m["pause_reason"] and conn.execute("SELECT COUNT(*) FROM spend").fetchone()[0] == 0


def test_a_run_over_budget_records_what_it_really_cost_and_pauses(conn, keys, monkeypatch):
    def over(*a, **k):
        raise OverBudget(1.2, 0.9)
    monkeypatch.setattr(sources, "apify_run", over)
    monkeypatch.setattr(llm, "call", lambda *a, **k: pytest.fail("no model call"))
    mid, jid = mission(conn, job_input())
    jobs.run_due(conn)
    assert conn.execute("SELECT SUM(usd) FROM spend WHERE provider='apify'").fetchone()[0] == 1.2
    m = conn.execute("SELECT status, pause_reason FROM mission WHERE id=?", (mid,)).fetchone()
    assert m["status"] == "paused" and "$1.20" in m["pause_reason"]
    out = json.loads(conn.execute("SELECT output FROM job WHERE id=?", (jid,)).fetchone()[0] or "{}")
    assert not out.get("_pending")  # no leftover marker: the card would later land with no button


def test_a_retry_reuses_the_receipt_and_does_not_buy_twice(conn, keys, monkeypatch):
    runs = []
    monkeypatch.setattr(sources, "apify_run", lambda *a, **k: (runs.append(1), {"items": [item()], "usd": 0.2})[1])
    attempts = []

    def flaky(role, **kw):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("model hiccup")
        return SimpleNamespace(parsed=Patterns(patterns=[pattern()]), cost_usd=0.01)
    monkeypatch.setattr(llm, "call", flaky)
    mid, jid = mission(conn, job_input())
    jobs.run_due(conn)
    conn.execute("UPDATE job SET run_after=? WHERE id=?", (db.iso(), jid))
    jobs.run_due(conn)
    assert len(runs) == 1 and len(attempts) == 2 and conn.execute("SELECT COUNT(*) FROM spend WHERE provider='apify'").fetchone()[0] == 1
    assert conn.execute("SELECT status FROM job WHERE id=?", (jid,)).fetchone()[0] == "done"


def test_fetch_of_a_free_source_needs_no_money(conn, monkeypatch):
    monkeypatch.setattr(sources, "own_results", lambda c, app, n: {"items": [item()], "usd": 0.0})
    monkeypatch.setattr(llm, "call", FakeLLM([pattern()]))
    mid, jid = mission(conn, {"buys": [sources.quote("own_results", 20).model_dump()], "n": 20}, buys=(("own_results", 0),))
    jobs.run_due(conn)
    assert conn.execute("SELECT status FROM job WHERE id=?", (jid,)).fetchone()[0] == "done" and conn.execute("SELECT COUNT(*) FROM spend").fetchone()[0] == 0


def test_dry_run_fetches_nothing_calls_no_model_and_returns_the_quote(conn, keys, monkeypatch):
    monkeypatch.setattr(sources, "apify_run", lambda *a, **k: pytest.fail("no fetch"))
    monkeypatch.setattr(llm, "call", lambda *a, **k: pytest.fail("no model call"))
    jid = jobs.enqueue(conn, "sources.fetch", job_input(), app="demo", dry_run=True)
    mid, real = mission(conn, job_input())
    conn.execute("UPDATE job SET status='done' WHERE id=?", (real,))  # only the dry-run job is due
    conn.execute("UPDATE job SET mission_id=? WHERE id=?", (mid, jid))
    jobs.run_due(conn)
    out = json.loads(conn.execute("SELECT output FROM job WHERE id=?", (jid,)).fetchone()["output"])
    assert out["dry_run"] and out["quotes"][0]["provider"] == "apify" and out["quotes"][0]["max_usd"] == 0.23  # 50 results: $0.15 x 1.5
    assert conn.execute("SELECT COUNT(*) FROM spend").fetchone()[0] == 0
