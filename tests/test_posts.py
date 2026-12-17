import httpx
import pytest

from cc import config, db, posts

SECRETS = {"POSTIZ_API_KEY": "pz-key-123456", "META_ACCESS_TOKEN": "meta-token-123456", "META_PAGE_ID": "PAGE"}
NOW = "2026-12-01T12:00:00Z"


@pytest.fixture
def secrets(monkeypatch):
    def secret(name):
        if name not in SECRETS:
            raise config.MissingSecret(name)
        return SECRETS[name]
    monkeypatch.setattr(config, "secret", secret)


def add_post(conn, pid, channel, platform_id, posted_at=None):
    posted_at = posted_at or db.iso()
    conn.execute("INSERT INTO post(id,app,channel,platform_post_id,posted_at,status) VALUES(?,?,?,?,?,'posted')",
                 (pid, "demo", channel, platform_id, posted_at))


def handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if "/analytics/post/pz-bad" in path:
        return httpx.Response(500)
    if "/analytics/post/" in path:
        assert request.headers["authorization"] == SECRETS["POSTIZ_API_KEY"]
        return httpx.Response(200, json=[{"label": "Views", "data": [{"total": "41", "date": "d"}]}, {"label": "Likes", "data": [{"total": "2"}]},
                                         {"label": "Impressions", "data": [{"total": "999"}]}, {"label": "Clicks", "data": [{"total": "7"}]}])
    if path.endswith("/PAGE"):
        return httpx.Response(200, json={"access_token": "page-token"})
    if path.endswith("/insights"):
        return httpx.Response(200, json={"data": [{"name": "views", "values": [{"value": 100}]}, {"name": "reach", "values": [{"value": 80}]},
                                                  {"name": "ig_reels_avg_watch_time", "values": [{"value": 2078}]}, {"name": "saved", "values": [{"value": 1}]}]})
    if path.endswith("/video_insights"):
        assert request.url.params["access_token"] == "page-token"
        return httpx.Response(200, json={"data": [{"name": "fb_reels_total_plays", "values": [{"value": 12}]},
                                                  {"name": "post_video_likes_by_reaction_type", "values": [{"value": {"like": 2, "love": 1}}]},
                                                  {"name": "post_video_social_actions", "values": [{"value": {"COMMENT": 4}}]}]})
    return httpx.Response(200, json={"like_count": 5, "comments_count": 1})


def rows(conn):
    return {(r["source"], r["dim"], r["metric"]): r["value"] for r in conn.execute("SELECT * FROM metric_daily")}


def test_collects_each_source_and_survives_one_failure(conn, secrets):
    add_post(conn, "p1:tiktok", "tiktok", "pz-ok")
    add_post(conn, "p2:tiktok", "tiktok", "pz-bad")
    add_post(conn, "p3:instagram", "instagram", "1801")
    add_post(conn, "p4:facebook", "facebook", "9901")
    add_post(conn, "p5:youtube", "youtube", "pz-ok")
    add_post(conn, "old:tiktok", "tiktok", "pz-ok", posted_at="2026-01-01T00:00:00Z")
    out = posts.collect_posts(conn, "demo", 8, http=httpx.Client(transport=httpx.MockTransport(handler)), pause=0)
    assert (out["posts"], out["errors"], out["by_source"]) == (5, 1, {"postiz": 2, "meta": 2, "youtube": 0})
    r = rows(conn)
    assert r[("postiz", "post:p1:tiktok", "views")] == 41 and r[("postiz", "post:p1:tiktok", "likes")] == 2  # first Views/Impressions label wins
    assert ("postiz", "post:p2:tiktok", "views") not in r and ("postiz", "post:old:tiktok", "views") not in r
    assert r[("meta", "post:p3:instagram", "avg_watch_time_ms")] == 2078 and r[("meta", "post:p3:instagram", "likes")] == 5
    assert r[("meta", "post:p4:facebook", "views")] == 12 and r[("meta", "post:p4:facebook", "likes")] == 3 and r[("meta", "post:p4:facebook", "comments")] == 4


def test_postiz_maps_pinterest_clicks_and_youtube_watch_time():
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[
            {"label": "Outbound Clicks", "data": [{"total": "6"}]},
            {"label": "Pin Clicks", "data": [{"total": "4"}]},
            {"label": "Saves", "data": [{"total": "3"}]},
            {"label": "Average View Duration", "data": [{"total": "12.5"}]},
        ])
    out = posts._postiz(httpx.Client(transport=httpx.MockTransport(handle)), "https://api.postiz.com/public/v1", "k", "pz")
    assert out["clicks"] == 6 and out["pin_clicks"] == 4 and out["saves"] == 3
    assert out["avg_watch_time_ms"] == 12500  # 12.5 seconds


def test_same_day_rerun_overwrites_instead_of_duplicating(conn, secrets):
    add_post(conn, "p1:tiktok", "tiktok", "pz-ok")
    http = httpx.Client(transport=httpx.MockTransport(handler))
    posts.collect_posts(conn, "demo", http=http, pause=0)
    posts.collect_posts(conn, "demo", http=http, pause=0)
    assert conn.execute("SELECT COUNT(*) FROM metric_daily WHERE metric='views'").fetchone()[0] == 1


def test_missing_secret_is_named_and_counted(conn, monkeypatch):
    monkeypatch.setattr(config, "secret", lambda n: (_ for _ in ()).throw(config.MissingSecret(n)))
    add_post(conn, "p1:tiktok", "tiktok", "pz-ok")
    out = posts.collect_posts(conn, "demo", http=httpx.Client(transport=httpx.MockTransport(handler)), pause=0)
    assert out["errors"] == 1 and "POSTIZ_API_KEY" in out["missing_secrets"] and out["written"] == 0


def test_time_budget_stops_the_read_and_the_next_run_continues(conn, secrets):
    add_post(conn, "p1:tiktok", "tiktok", "pz-ok")
    http = httpx.Client(transport=httpx.MockTransport(handler))
    out = posts.collect_posts(conn, "demo", http=http, pause=0, budget_s=-1)
    assert "time budget" in out["stopped"] and out["written"] == 0
    assert "stopped" not in posts.collect_posts(conn, "demo", http=http, pause=0)


def test_a_post_deleted_on_the_platform_is_not_asked_again_for_a_week(conn, secrets):
    add_post(conn, "p1:tiktok", "tiktok", "pz-gone")
    gone = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(404)))
    first = posts.collect_posts(conn, "demo", http=gone, pause=0)
    assert first["errors"] == 1 and first["posts"] == 1
    second = posts.collect_posts(conn, "demo", http=gone, pause=0)
    assert second["posts"] == 0 and second["errors"] == 0


def test_a_post_with_no_numbers_is_named_and_not_asked_again_for_a_week(conn, secrets):
    add_post(conn, "p1:tiktok", "tiktok", "pz-empty")
    empty = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[])))
    first = posts.collect_posts(conn, "demo", http=empty, pause=0)
    assert first["errors"] == 1 and first["error_samples"] == ["tiktok: reply has no number we read; labels: none"]
    assert posts.collect_posts(conn, "demo", http=empty, pause=0)["posts"] == 0
    assert db.get_setting(conn, "posts.gone.p1:tiktok") is None  # not marked gone: the check still names it


def test_postiz_is_asked_how_far_back_to_read(conn, secrets):
    seen = []
    http = httpx.Client(transport=httpx.MockTransport(lambda req: seen.append(req.url.params["date"]) or httpx.Response(200, json=[{"label": "Views", "data": [{"total": "3"}]}])))
    add_post(conn, "p1:tiktok", "tiktok", "pz-ok", posted_at=db.iso(db.utcnow() - __import__("datetime").timedelta(days=20)))
    posts.collect_posts(conn, "demo", http=http, pause=0)
    assert seen == ["22"]
