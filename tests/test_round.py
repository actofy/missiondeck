"""The pieces finished on 2026-12-04: per-app runs, usual views, paid rows, Search Console, engines, cited pages, notes, verdicts, settings, today and the ads ladder."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from cc import api, config, console, db, market, prefs, search

NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


def test_each_app_keeps_its_own_market_run(conn):
    market._patch(conn, "demo", state="idle", started_at="2026-12-01T00:00:00Z", finished_at="2026-12-01T01:00:00Z", note=None, spent_usd=0.1)
    market._patch(conn, "other", state="stopped", started_at="2026-12-02T00:00:00Z", note="stopped", spent_usd=0)
    assert market.run_state(conn, "demo")["state"] == "idle"
    assert market.run_state(conn, "other")["note"] == "stopped"
    db.set_setting(conn, "stop", "0")
    market.claim(conn, "demo")
    assert market.run_state(conn, "demo")["state"] == "running" and market.run_state(conn, "other")["state"] == "stopped"


def test_a_kept_candidates_usual_views_are_the_median_of_recent_uploads(conn, monkeypatch):
    monkeypatch.setattr(market, "mcfg", lambda app: {"phrases": ["a"], "pages_per_phrase": 1, "min_views": 20000, "published_within_days": 90,
                                                      "max_length_s": 180, "language": None, "region": None, "keep_days": 30})
    monkeypatch.setattr("cc.youtube.token_path", lambda: Path("/no/such/youtube-token.json"))

    def handler(r: httpx.Request) -> httpx.Response:
        path, part = r.url.path.rsplit("/", 1)[1], dict(r.url.params).get("part", "")
        if path == "search":
            return httpx.Response(200, json={"items": [{"id": {"videoId": "v1"}}]})
        if path == "channels":
            return httpx.Response(200, json={"items": [{"id": "c1", "statistics": {"viewCount": "2000000", "videoCount": "10", "subscriberCount": "5"},
                                                        "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]})
        if path == "playlistItems":
            return httpx.Response(200, json={"items": [{"contentDetails": {"videoId": f"u{i}"}} for i in range(5)]})
        if path == "videos" and part == "statistics":
            return httpx.Response(200, json={"items": [{"id": f"u{i}", "statistics": {"viewCount": str((i + 1) * 10000)}} for i in range(5)]})
        if path == "videos":
            return httpx.Response(200, json={"items": [{"id": "v1", "snippet": {"title": "T", "description": "D", "channelId": "c1", "channelTitle": "C",
                                                                                "publishedAt": "2026-11-01T00:00:00Z", "thumbnails": {}},
                                                       "statistics": {"viewCount": "1000000"}, "contentDetails": {"duration": "PT30S"}}]})
        raise AssertionError(path)

    with open(config.cfg()["env_file"], "a") as f:
        f.write("GOOGLE_API_KEY=g-test-key-0123456789\n")
    market.sweep(conn, "demo", client=httpx.Client(transport=httpx.MockTransport(handler)))
    row = conn.execute("SELECT account_usual_views FROM market_item WHERE video_id='v1'").fetchone()
    assert row["account_usual_views"] == 30000  # median of 10k, 20k, 30k, 40k, 50k, not 2_000_000 / 10


def test_paid_rows_keep_the_platform_days_live_and_a_transcript(conn, monkeypatch):
    monkeypatch.setattr(db, "utcnow", lambda: NOW)
    n = market.store_paid(conn, "demo", "ad_library", [{"url": "https://facebook.com/ads/1", "caption": "A long running ad", "started_at": "2026-11-01T00:00:00Z", "views": 10, "transcript": "words spoken here"}])
    row = conn.execute("SELECT platform, kind, days_live, transcript FROM market_item").fetchone()
    assert n == 1 and row["platform"] == "ad_library" and row["kind"] == "ad" and row["days_live"] == 34 and row["transcript"] == "words spoken here"
    plan = market.pull_plan("demo")
    assert [p["platform"] for p in plan] == ["instagram", "tiktok", "ad_library"] and all(p["max_usd"] > 0 for p in plan)


def test_search_console_pull_fills_demand_position_and_clicks(conn, monkeypatch):
    monkeypatch.setattr(db, "utcnow", lambda: NOW)
    site = "https://www.demo.ai/"

    def handler(r: httpx.Request) -> httpx.Response:
        if r.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "a"})
        body = json.loads(r.content)
        if body["dimensions"] == ["query"]:
            return httpx.Response(200, json={"rows": [{"keys": ["blinkist alternatives"], "clicks": 12, "impressions": 80, "position": 4.2}]})
        return httpx.Response(200, json={"rows": [{"keys": [f"{site}learn/blinkist-alternatives"], "clicks": 9, "impressions": 40}]})

    path = Path(config.cfg()["env_file"]).parent / "gsc.json"
    path.write_text(json.dumps({"refresh_token": "r", "scope": console.SCOPE}))
    monkeypatch.setattr(console, "token_path", lambda: path)
    monkeypatch.setattr(console.youtube, "_client", lambda: {"client_id": "id", "client_secret": "secret", "token_uri": "https://oauth.test/token"})
    out = console.pull(conn, "demo", site, http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert out["queries"] == 1 and out["pages"] == 1
    conn.execute("INSERT INTO search_page(app,url,title) VALUES('demo',?,'Blinkist alternatives')", (f"{site}learn/blinkist-alternatives",))
    q = next(x for x in search.questions("demo") if x["query"] == "blinkist alternatives")
    row = next(x for x in search.view(conn, "demo")["questions"] if x["id"] == q["id"])
    page = search.view(conn, "demo")["pages"][0]
    google = next(c for c in search.view(conn, "demo")["matrix"]["cols"] if c["id"] == "google")
    assert row["demand"] == 12 and row["google_position"] == 4.2 and page["clicks"] == 9 and google["state"] == "live"


def test_gemini_and_chatgpt_stay_off_until_the_key_exists_and_the_owner_switches_them_on(conn, monkeypatch):
    from cc import openai_api
    monkeypatch.setitem(config.cfg(), "caps_monthly_usd", {"anthropic": 60, "openai": 5})  # ChatGPT also needs its cap on and an allowed, priced model
    monkeypatch.setattr(openai_api, "allowed_models", lambda client=None, refresh=False: ["gpt-5.4-mini"])
    assert search.engine_enabled(conn, "gemini") is False
    with __import__("pytest").raises(ValueError, match="GOOGLE_API_KEY"):
        prefs.set_(conn, "demo", "search_engines", {"gemini": True})
    with open(config.cfg()["env_file"], "a") as f:
        f.write("GOOGLE_API_KEY=g-test-key-0123456789\nOPENAI_API_KEY=sk-test-openai\n")
    prefs.set_(conn, "demo", "search_engines", {"gemini": True, "chatgpt": True})
    assert search._engines(conn, {"engines": ["claude"]}) == ["claude", "gemini", "chatgpt"]


def test_cited_pages_are_one_per_domain_and_at_most_thirty(conn, monkeypatch):
    q = search.questions("demo")[0]["id"]
    cited = [{"url": f"https://winner.example/p", "title": "W"}, {"url": "https://winner.example/other", "title": "O"}, {"url": "http://insecure.example/x", "title": "no"},
             {"url": "https://127.0.0.1/secret", "title": "no"}]
    conn.execute("INSERT INTO search_answer(app,run_id,engine,question_id,repeat,at,named,cited_us,names,cited,answer,usd) VALUES('demo','sr','claude',?,1,?,0,0,'[]',?, 'A.',0)",
                 (q, db.iso(), json.dumps(cited)))
    seen = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(str(r.url))
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<html><head><title>Won</title></head><body><main><h1>Won</h1><p>A page with enough words about books and learning for the count.</p></main></body></html>")

    out = search.read_cited(conn, "demo", http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert out["pages"] == 1 and len(seen) == 1 and "winner.example" in seen[0]
    row = conn.execute("SELECT domain, words FROM search_cited").fetchone()
    assert row["domain"] == "winner.example" and row["words"] > 5


def test_the_weekly_radar_writes_at_most_three_notes(conn):
    q = search.questions("demo")[0]
    conn.execute("INSERT INTO search_answer(app,run_id,engine,question_id,repeat,at,named,cited_us,names,cited,answer,usd) VALUES('demo','sr','claude',?,1,?,1,0,'[]','[]','Demo.',0)", (q["id"], db.iso()))
    first = search.weekly_notes(conn, "demo")
    again = search.weekly_notes(conn, "demo")
    assert len(first) <= 3 and again == [] and len(search.latest_notes(conn, "demo")) == len(first) <= 3


def test_a_page_card_is_judged_from_search_clicks_after_28_days(conn, monkeypatch):
    now = db.utcnow()
    monkeypatch.setattr(db, "utcnow", lambda: now)
    assert search.page_verdict(conn, "demo", "https://www.demo.ai/learn/x", db.iso())[0] == "inconclusive"
    monkeypatch.setattr(db, "utcnow", lambda: now + timedelta(days=29))
    assert search.page_verdict(conn, "demo", "https://www.demo.ai/learn/x", db.iso(now))[0] == "inconclusive"  # no pull yet
    db.upsert_metric(conn, "demo", now.date().isoformat(), "search_console", "clicks", 99, "p:https://www.demo.ai/learn/x")
    assert search.page_verdict(conn, "demo", "https://www.demo.ai/learn/x", db.iso(now))[0] == "inconclusive"  # this pull includes time before delivery
    db.upsert_metric(conn, "demo", db.utcnow().date().isoformat(), "search_console", "clicks", 12, "p:https://www.demo.ai/learn/x")
    assert search.page_verdict(conn, "demo", "https://www.demo.ai/learn/x", db.iso(now)) == ("scale", {"clicks": 12, "days": 28})


def test_an_owners_limit_is_stored_and_the_file_is_not_rewritten(conn):
    before = (config.ROOT / "config.yaml").read_text()
    prefs.set_(conn, "demo", "limits", {"cards_per_lane": 4})
    assert prefs.limits(conn, "demo")["cards_per_lane"] == 4
    assert prefs.limits(conn, "demo")["cards_total"] == config.cfg()["limits"]["cards_total"]
    prefs.set_(conn, "demo", "limits", {"running_missions": 5})
    assert prefs.limits(conn, "demo")["cards_per_lane"] == 4 and prefs.limits(conn, "demo")["running_missions"] == 5
    assert (config.ROOT / "config.yaml").read_text() == before
    assert prefs.changes(conn, "demo")[0]["by"] == "owner"
    prefs.set_(conn, "demo", "limits", reset=True)
    assert prefs.limits(conn, "demo")["cards_per_lane"] == config.cfg()["limits"]["cards_per_lane"]


def test_a_book_without_a_poster_gets_a_stand_in_and_a_shot_strip_comes_from_the_local_file(conn, tmp_path, monkeypatch):
    from cc import editing, reels
    stories = tmp_path / "stories"
    (stories / "016-book").mkdir(parents=True)
    monkeypatch.setattr(reels, "rcfg", lambda app: {"stories": str(stories)})
    made = editing.poster_file("demo", "016")
    assert made is not None and made.read_bytes()[:4] == b"\x89PNG" and editing.poster_file("demo", "999") is None
    video = tmp_path / "reel.mp4"
    video.write_bytes(b"not a video")
    conn.execute("INSERT INTO asset(id,app,kind,path,status,created_at) VALUES('a_reel','demo','reel',?,'rendered',?)", (str(video), db.iso()))
    frames = editing.shot_strip(video, tmp_path / "frames", run=lambda src, dest: [dest.joinpath("s1.png").write_bytes(b"\x89PNG")] and [dest / "s1.png"])
    assert editing.local_reel(conn, "a_reel") == video and len(frames) == 1


def test_today_and_the_ads_ladder_are_plain_reads(conn):
    today, ads = api.today(conn, "demo"), api.ads_ladder(conn, "demo")
    assert set(today) == {"app", "goals", "funnel", "installs", "alerts", "alarms", "held", "posting", "restart", "your_turn", "gate", "payers"} and [s["id"] for s in ads["stages"]] == ["test", "repeat", "ad_candidate", "paid_test", "scale"]
    assert ads["stages"][3]["locked"] and ads["stages"][4]["locked"] and "None" not in json.dumps(today) and "None" not in json.dumps(ads)
