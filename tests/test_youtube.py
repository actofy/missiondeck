import json
import stat
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from cc import config, db, facebook, hydrate, jobs, posts, state, youtube

CLIENT = {"installed": {"client_id": "cid", "client_secret": "csecret", "auth_uri": "https://accounts.example/auth", "token_uri": "https://oauth.example/token"}}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    client = tmp_path / "client.json"
    client.write_text(json.dumps(CLIENT))
    names = {"GOOGLE_OAUTH_CLIENT_PATH": str(client), "YOUTUBE_TOKEN_PATH": str(tmp_path / "cfg" / "token.json")}
    monkeypatch.setattr(config, "secret_or_none", lambda n: names.get(n))
    return tmp_path


def google(calls: list, refuse=False, comment_ok=True):
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, request))
        p = request.url.path
        if p == "/token":
            if refuse:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "scope": "x"})
        if p == "/youtube/v3/channels":
            return httpx.Response(200, json={"items": [{"snippet": {"title": "Demo"}}]})
        if p == "/upload/youtube/v3/videos":
            return httpx.Response(200, headers={"Location": "https://up.example/session1"})
        if p == "/session1":
            return httpx.Response(200, json={"id": "VID123"})
        if p == "/upload/youtube/v3/thumbnails/set":
            return httpx.Response(200, json={})
        if p == "/youtube/v3/commentThreads":
            return httpx.Response(200, json={}) if comment_ok else httpx.Response(403, json={"error": {"message": "no comments on private videos"}})
        if p == "/v2/reports":
            return httpx.Response(200, json={"columnHeaders": [{"name": n} for n in ("views", "likes", "comments", "shares", "averageViewDuration", "averageViewPercentage")],
                                             "rows": [[100, 7, 2, 3, 12.5, 61.0]]})
        raise AssertionError(p)
    return httpx.Client(transport=httpx.MockTransport(handle))


def sign_in():
    youtube._write_token({"refresh_token": "rt"})


def test_auth_prints_url_stores_token_0600_and_names_the_channel(setup):
    calls, said = [], []

    def say(text):
        said.append(text)
        if "accounts.example" in text:
            q = parse_qs(urlparse(text.splitlines()[1]).query)
            assert q["code_challenge_method"] == ["S256"] and set(q["scope"][0].split()) == set(youtube.SCOPES) and q["access_type"] == ["offline"]
            threading.Thread(target=lambda: httpx.get(q["redirect_uri"][0], params={"code": "c1", "state": q["state"][0]})).start()
    assert youtube.auth(google(calls), say, wait_s=5) == "Demo"
    tok = youtube.token_path()
    assert stat.S_IMODE(tok.stat().st_mode) == 0o600 and json.loads(tok.read_text())["refresh_token"] == "rt"
    assert "Signed in to the channel: Demo" in said[-1]
    assert not str(tok).startswith(str(config.ROOT))


def test_auth_rejects_a_wrong_state(setup):
    def say(text):
        if "accounts.example" in text:
            q = parse_qs(urlparse(text.splitlines()[1]).query)
            threading.Thread(target=lambda: httpx.get(q["redirect_uri"][0], params={"code": "c1", "state": "forged"})).start()
    with pytest.raises(youtube.NotSignedIn):
        youtube.auth(google([]), say, wait_s=5)
    assert not youtube.token_path().exists()


def test_status_and_health_follow_the_sign_in(conn, setup):
    assert youtube.status(conn, google([]))["signed_in"] is False
    assert youtube.health(conn, False) is None and youtube.health(conn, True)["ok"] is False
    sign_in()
    out = youtube.status(conn, google([]))
    assert out["signed_in"] is True and out["channel"] == "Demo" and out["last_refresh"]
    assert youtube.health(conn, True)["ok"] is True
    assert youtube.status(conn, google([], refuse=True))["signed_in"] is False
    h = youtube.health(conn, True)
    assert h["ok"] is False and "cc youtube auth" in h["detail"]


def test_scoreboard_has_the_youtube_row_only_when_routed_local(conn, setup, monkeypatch):
    from cc import reels
    monkeypatch.setattr(reels, "rcfg", lambda app: {"routes": {"youtube": "local"}})
    assert any(h["key"] == "youtube_signin" for h in state.scoreboard(conn, "demo")["health"])
    monkeypatch.setattr(reels, "rcfg", lambda app: {"routes": {"youtube": "postiz"}})
    assert not any(h["key"] == "youtube_signin" for h in state.scoreboard(conn, "demo")["health"])


def test_dry_run_prints_the_metadata_and_needs_no_sign_in(conn, setup):
    f = setup / "v.mp4"
    f.write_bytes(b"x" * 10)
    out = youtube.upload(conn, f, "T", "D", "2026-12-08T09:00:00-05:00", tags=["a"], dry_run=True)
    assert out["metadata"]["status"] == {"privacyStatus": "private", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True, "publishAt": "2026-12-08T14:00:00Z"}
    assert out["metadata"]["snippet"]["tags"] == ["a"] and out["bytes"] == 10
    with pytest.raises(ValueError):
        youtube.upload(conn, f, "T", "D", dry_run=True)  # neither a publish time nor --private-test
    with pytest.raises(ValueError):
        youtube.upload(conn, f, "T", "D", "2026-12-08T09:00:00", dry_run=True)  # no time zone
    assert "publishAt" not in youtube.upload(conn, f, "T", "D", private_test=True, dry_run=True)["metadata"]["status"]


def test_upload_sets_the_thumbnail_and_queues_the_comment_for_after_the_slot(conn, setup):
    sign_in()
    f, t = setup / "v.mp4", setup / "t.jpg"
    f.write_bytes(b"video-bytes")
    t.write_bytes(b"jpg")
    calls = []
    r = youtube.upload(conn, f, "T", "D", "2026-12-08T09:00:00-05:00", t, "First!", http=google(calls))
    assert r["video_id"] == "VID123" and r["permalink"].endswith("v=VID123") and r["thumbnail"] == "set" and r["comment"] == "pending until 2026-12-08T14:02:00Z"
    assert "/youtube/v3/commentThreads" not in [c[1] for c in calls]  # never tried on a private video
    start = next(c[2] for c in calls if c[1] == "/upload/youtube/v3/videos")
    assert start.url.params["uploadType"] == "resumable" and json.loads(start.content)["status"]["publishAt"] == "2026-12-08T14:00:00Z"
    assert next(c[2] for c in calls if c[1] == "/session1").content == b"video-bytes"
    j = conn.execute("SELECT * FROM job").fetchone()
    assert (j["type"], j["run_after"]) == ("youtube.comment", "2026-12-08T14:02:00Z") and json.loads(j["input"])["comment"] == "First!"
    youtube.upload(conn, f, "T", "D", "2026-12-08T09:00:00-05:00", comment="First!", http=google([]))  # same video id: still one job
    assert conn.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 1
    r = youtube.upload(conn, f, "T", "D", private_test=True, comment="x", http=google([]))
    assert r["when"] is None and r["comment"] == youtube.COMMENT_NOT_ALLOWED and conn.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 1
    assert youtube.upload(conn, f, "T", "D", "2026-12-08T09:00:00-05:00", comment="x", dry_run=True)["comment"] == "pending until 2026-12-08T14:02:00Z"


def comment_env(conn, setup, monkeypatch, privacy="public", existing=None, post=200, tries=0):
    """A queued youtube.comment job plus a receipt file, with a fake YouTube. Returns (calls, receipt file, job id)."""
    sign_in()
    calls = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        p = request.url.path
        if p == "/token":
            return httpx.Response(200, json={"access_token": "at"})
        if p == "/youtube/v3/videos":
            items = [{"status": {"privacyStatus": privacy}, "snippet": {"channelId": "UCme"}}] if privacy else []
            return httpx.Response(200, json={"items": items})
        if p == "/youtube/v3/commentThreads" and request.method == "GET":
            return httpx.Response(200, json={"items": existing or []})
        if p == "/youtube/v3/commentThreads":
            return httpx.Response(post, json={"id": "CMT1"} if post == 200 else {"error": {"message": "boom"}})
        raise AssertionError(p)
    monkeypatch.setattr(youtube, "_http", lambda: httpx.Client(transport=httpx.MockTransport(handle)))
    rf = setup / "local-receipt.json"
    rf.write_text(json.dumps({"a:youtube": {"video_id": "VID123", "when": "W", "comment": "pending until X"}}))
    jid = jobs.enqueue(conn, "youtube.comment", {"video_id": "VID123", "comment": "First!", "receipt_file": str(rf), "receipt_key": "a:youtube", "tries": tries},
                       app="demo", run_after="2026-12-08T14:02:00Z", idem_key=f"k{id(calls)}")
    return calls, rf, jid


NOW = datetime(2026, 12, 8, 14, 5, tzinfo=timezone.utc)


def test_comment_job_posts_once_when_public_and_records_only_the_comment_field(conn, setup, monkeypatch):
    calls, rf, jid = comment_env(conn, setup, monkeypatch)
    assert jobs.run_due(conn, now=NOW)[0]["status"] == "done"
    assert json.loads(rf.read_text())["a:youtube"] == {"video_id": "VID123", "when": "W", "comment": "set"}
    assert json.loads(conn.execute("SELECT output FROM job WHERE id=?", (jid,)).fetchone()["output"])["comment_id"] == "CMT1"
    assert calls.count(("POST", "/youtube/v3/commentThreads")) == 1


def test_comment_job_does_not_post_again_when_the_comment_is_already_on_the_video(conn, setup, monkeypatch):
    mine = [{"id": "CMT0", "snippet": {"topLevelComment": {"snippet": {"authorChannelId": {"value": "UCme"}, "textOriginal": "First!"}}}}]
    calls, rf, jid = comment_env(conn, setup, monkeypatch, existing=mine)
    jobs.run_due(conn, now=NOW)
    assert ("POST", "/youtube/v3/commentThreads") not in calls and json.loads(rf.read_text())["a:youtube"]["comment"] == "set"
    assert json.loads(conn.execute("SELECT output FROM job WHERE id=?", (jid,)).fetchone()["output"])["comment_id"] == "CMT0"


def test_comment_job_looks_again_later_while_private_then_gives_up_with_a_reason(conn, setup, monkeypatch):
    calls, rf, jid = comment_env(conn, setup, monkeypatch, privacy="private")
    jobs.run_due(conn, now=NOW)
    nxt = conn.execute("SELECT * FROM job WHERE id<>?", (jid,)).fetchone()
    assert nxt["status"] == "queued" and nxt["run_after"] > db.iso() and json.loads(nxt["input"])["tries"] == 1
    assert ("POST", "/youtube/v3/commentThreads") not in calls and json.loads(rf.read_text())["a:youtube"]["comment"] == "pending until X"
    comment_env(conn, setup, monkeypatch, privacy="private", tries=youtube.COMMENT_TRIES)
    jobs.run_due(conn, now=NOW)
    assert json.loads(rf.read_text())["a:youtube"]["comment"].startswith("not set: the video was still not public 3 hours")


def test_comment_job_records_a_gone_video_and_a_refused_comment_after_the_last_try(conn, setup, monkeypatch):
    calls, rf, jid = comment_env(conn, setup, monkeypatch, privacy=None)
    jobs.run_due(conn, now=NOW)
    assert json.loads(rf.read_text())["a:youtube"]["comment"] == "not set: the video is gone"
    calls, rf, jid = comment_env(conn, setup, monkeypatch, post=403)
    now = NOW
    for _ in range(3):
        jobs.run_due(conn, now=now)
        now += timedelta(minutes=10)
    assert conn.execute("SELECT status FROM job WHERE id=?", (jid,)).fetchone()["status"] == "failed"
    assert json.loads(rf.read_text())["a:youtube"]["comment"].startswith("not set: YouTube HTTP 403")


def test_collector_reads_local_youtube_ids_from_analytics_and_leaves_postiz_ids_alone(conn, setup, monkeypatch):
    sign_in()
    monkeypatch.setattr(config, "secret", lambda n: (_ for _ in ()).throw(config.MissingSecret(n)))
    now = db.iso()
    conn.execute("INSERT INTO post(id,app,channel,platform_post_id,url,posted_at,status) VALUES('a:youtube','demo','youtube','VID123','https://www.youtube.com/watch?v=VID123',?,'posted')", (now,))
    conn.execute("INSERT INTO post(id,app,channel,platform_post_id,url,posted_at,status) VALUES('b:youtube','demo','youtube','pzid','https://www.youtube.com/watch?v=VID999',?,'posted')", (now,))
    out = posts.collect_posts(conn, "demo", http=google([]), pause=0)
    assert out["by_source"]["youtube"] == 1 and out["by_source"]["postiz"] == 0 and out["errors"] == 1  # the Postiz id has no Postiz key here
    r = {(x["source"], x["metric"]): x["value"] for x in conn.execute("SELECT * FROM metric_daily WHERE dim='post:a:youtube'")}
    assert r[("youtube", "avg_watch_time_ms")] == 12500 and r[("youtube", "views")] == 100 and r[("youtube", "shares")] == 3 and r[("youtube", "avg_view_percentage")] == 61
    v = conn.execute("SELECT views, avg_watch_time_ms, likes FROM post_result WHERE post_id='a:youtube'").fetchone()
    assert (v["views"], v["avg_watch_time_ms"], v["likes"]) == (100, 12500, 7)


def test_hydrate_reads_the_local_receipt(conn, tmp_path):
    week = tmp_path / "social/posts/2026/2026-W50"
    week.mkdir(parents=True)
    (tmp_path / "social/postiz-channels.json").write_text("{}")
    (week / "local-receipt.json").write_text(json.dumps({
        "a1:youtube": {"video_id": "VID123", "permalink": "https://www.youtube.com/watch?v=VID123", "when": "2026-12-01T14:00:00Z"},
        "a1:facebook": {"video_id": "555", "permalink": None, "when": "2999-01-01T00:00:00+00:00"}}))
    hydrate.import_posts(conn, "demo", tmp_path, Counter())
    p = {r["channel"]: r for r in conn.execute("SELECT * FROM post")}
    assert p["youtube"]["platform_post_id"] == "VID123" and p["youtube"]["status"] == "posted" and p["youtube"]["url"].endswith("v=VID123")
    assert p["facebook"]["platform_post_id"] == "555" and p["facebook"]["status"] == "scheduled"
    assert youtube.is_local_id(p["youtube"]["url"], "VID123") and not youtube.is_local_id(p["youtube"]["url"], "pzid")


def test_facebook_page_video_is_scheduled_and_app_mode_says_it_cannot_be_read(tmp_path, monkeypatch):
    names = {"META_ACCESS_TOKEN": "tok", "META_PAGE_ID": "PAGE", "META_APP_ID": "APP"}
    monkeypatch.setattr(config, "secret", lambda n: names[n])
    monkeypatch.setattr(config, "secret_or_none", lambda n: None)
    seen = {}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/PAGE"):
            return httpx.Response(200, json={"access_token": "page-token"})
        if request.method == "GET":
            return httpx.Response(200, json={"name": "Demo"})
        seen.update(path=request.url.path, token=request.url.params["access_token"], body=request.content)
        return httpx.Response(200, json={"id": 777})
    http = httpx.Client(transport=httpx.MockTransport(handle))
    f = tmp_path / "v.mp4"
    f.write_bytes(b"vid")
    when = datetime(2026, 12, 8, 14, tzinfo=timezone.utc)
    r = facebook.publish(None, {"caption": "cap", "title": "ttl"}, f, when, tmp_path, http)
    assert r["video_id"] == "777" and seen["path"].endswith("/PAGE/videos") and seen["token"] == "page-token"
    assert b'name="published"' in seen["body"] and b"false" in seen["body"] and str(int(when.timestamp())).encode() in seen["body"]
    out = facebook.app_mode(http)
    assert out["mode"] is None and out["app"] == "Demo" and "developers.facebook.com" in out["why"]
