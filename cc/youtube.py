"""YouTube from this Mac: sign-in, scheduled upload, per-video results, health. Uses Google's installed-app OAuth (loopback, PKCE).

    cc youtube auth | status | upload --file F --title T --description D --publish-at ISO [--thumb P] [--comment C] [--private-test] [--dry-run]

The OAuth client file is downloaded by the owner; its PATH is the secret-named setting GOOGLE_OAUTH_CLIENT_PATH. The refresh token is kept
outside the repo (YOUTUBE_TOKEN_PATH, default ~/.config/command-center/youtube-token.json, mode 0600). No value of either is ever printed."""
import base64
import hashlib
import json
import os
import secrets
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from cc import config, db, jobs

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",           # upload
          "https://www.googleapis.com/auth/youtube.readonly",         # read own videos and channel
          "https://www.googleapis.com/auth/youtube.force-ssl",        # post a comment (commentThreads.insert)
          "https://www.googleapis.com/auth/yt-analytics.readonly"]    # YouTube Analytics
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"
DEFAULT_CATEGORY = "27"  # Education
TOKEN_DEFAULT = "~/.config/command-center/youtube-token.json"
ANALYTICS_NAMES = {"views": "views", "likes": "likes", "comments": "comments", "shares": "shares",
                   "averageViewPercentage": "avg_view_percentage"}  # averageViewDuration (seconds) is added below as milliseconds


class NotSignedIn(Exception):
    """No token file, no client file, or Google refused the refresh token. The text is safe to show."""


def token_path() -> Path:
    return Path(config.secret_or_none("YOUTUBE_TOKEN_PATH") or TOKEN_DEFAULT).expanduser()


def _client() -> dict:
    raw = config.secret_or_none("GOOGLE_OAUTH_CLIENT_PATH")
    if not raw:
        raise NotSignedIn("GOOGLE_OAUTH_CLIENT_PATH is not set (the path of the OAuth client file from Google Cloud)")
    try:
        return json.loads(Path(raw).expanduser().read_text())["installed"]
    except (OSError, ValueError, KeyError):
        raise NotSignedIn("the OAuth client file at GOOGLE_OAUTH_CLIENT_PATH cannot be read as a Desktop app client") from None


def _write_token(data: dict) -> None:
    p = token_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.chmod(p, 0o600)


def _check(r: httpx.Response) -> dict:
    """Google's own error text (it holds no token), not the exception's, which carries the request URL."""
    if r.is_success:
        return r.json() if r.content else {}
    try:
        e = r.json()["error"]
        why = e if isinstance(e, str) else e.get("message", "")
    except (ValueError, KeyError, TypeError, AttributeError):
        why = ""
    raise RuntimeError(f"YouTube HTTP {r.status_code}: {why[:150]}")


# ---- sign-in -------------------------------------------------------------------------------------------------------

def auth(http: httpx.Client | None = None, say=print, wait_s: float = 300) -> str:
    """Browser sign-in. Prints the URL, waits for Google to call back on 127.0.0.1, stores the refresh token, returns the channel title."""
    c, http = _client(), http or httpx.Client(timeout=30)
    got: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            got.update({k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Signed in. You can close this tab.")

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = wait_s
    redirect, state = f"http://127.0.0.1:{server.server_port}", secrets.token_urlsafe(16)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    say("Open this address in your browser and sign in to the YouTube channel you post from:\n" + c["auth_uri"] + "?" + urlencode(
        {"client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": " ".join(SCOPES), "access_type": "offline",
         "prompt": "consent", "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}))
    try:
        server.handle_request()
    finally:
        server.server_close()
    if got.get("state") != state or "code" not in got:
        raise NotSignedIn("sign-in did not finish: " + (got.get("error") or "no answer before the timeout"))
    r = http.post(c["token_uri"], data={"client_id": c["client_id"], "client_secret": c.get("client_secret", ""), "code": got["code"], "code_verifier": verifier,
                                        "redirect_uri": redirect, "grant_type": "authorization_code"})
    data = _check(r)
    if "refresh_token" not in data:
        raise NotSignedIn("Google returned no refresh token; remove this app at myaccount.google.com/permissions and sign in again")
    _write_token({"refresh_token": data["refresh_token"], "scope": data.get("scope", "")})
    title = channel_title(http, data["access_token"])
    say(f"Signed in to the channel: {title}")
    return title


def access_token(conn, http: httpx.Client) -> str:
    """A fresh access token from the stored refresh token. A refusal is recorded (health goes red) and raised as NotSignedIn."""
    try:
        refresh = json.loads(token_path().read_text())["refresh_token"]
    except (OSError, ValueError, KeyError):
        db.set_setting(conn, "youtube.error", "not signed in: run cc youtube auth")
        raise NotSignedIn("not signed in: run cc youtube auth") from None
    try:
        c = _client()
        r = http.post(c["token_uri"], data={"client_id": c["client_id"], "client_secret": c.get("client_secret", ""), "refresh_token": refresh, "grant_type": "refresh_token"})
        if r.status_code in (400, 401):  # invalid_grant: revoked, or a "Testing" app's 7-day token has expired
            raise NotSignedIn("Google refused the saved sign-in (revoked or expired): run cc youtube auth")
        token = _check(r)["access_token"]
    except NotSignedIn as e:
        db.set_setting(conn, "youtube.error", str(e))
        raise
    db.set_setting(conn, "youtube.error", "")
    db.set_setting(conn, "youtube.last_refresh", db.iso())
    return token


def channel_title(http: httpx.Client, token: str) -> str:
    items = _check(http.get(f"{API}/channels", params={"part": "snippet", "mine": "true"}, headers={"Authorization": f"Bearer {token}"})).get("items") or []
    return items[0]["snippet"]["title"] if items else "(no channel on this Google account)"


def status(conn, http: httpx.Client | None = None) -> dict:
    http = http or httpx.Client(timeout=30)
    try:
        title = channel_title(http, access_token(conn, http))
    except NotSignedIn as e:
        return {"signed_in": False, "why": str(e), "last_refresh": db.get_setting(conn, "youtube.last_refresh")}
    return {"signed_in": True, "channel": title, "last_refresh": db.get_setting(conn, "youtube.last_refresh")}


def refresh_check(conn, http: httpx.Client | None = None) -> None:
    """Called by the posts collection: refreshes the sign-in so a revoked or expired token turns the health row red early."""
    if token_path().is_file():
        try:
            access_token(conn, http or httpx.Client(timeout=30))
        except (NotSignedIn, RuntimeError, httpx.HTTPError):
            pass  # access_token has recorded why


def health(conn, local: bool) -> dict | None:
    """The scoreboard row, only while YouTube is routed to this Mac."""
    if not local:
        return None
    err = db.get_setting(conn, "youtube.error") or ("" if token_path().is_file() else "not signed in: run cc youtube auth")
    last = db.get_setting(conn, "youtube.last_refresh")
    return {"key": "youtube_signin", "ok": not err, "detail": err or f"signed in, last refreshed {last or 'never'}"}


# ---- upload --------------------------------------------------------------------------------------------------------

def _utc(iso: str) -> str:
    d = datetime.fromisoformat(iso)
    if d.tzinfo is None:
        raise ValueError(f"publish time {iso!r} needs a time zone offset, e.g. 2026-12-08T09:00:00-05:00")
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def upload_plan(file: Path, title: str, description: str, publish_at: str | None, tags: list[str] | None, category: str, private_test: bool) -> dict:
    """The videos.insert body. Scheduled publish is status.publishAt on a private video; a private test has no publish time."""
    if not file.is_file():
        raise ValueError(f"file not found: {file}")
    if private_test == bool(publish_at):
        raise ValueError("give either --publish-at or --private-test")
    status_ = {"privacyStatus": "private", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}
    if publish_at:
        status_["publishAt"] = _utc(publish_at)
    return {"snippet": {"title": title, "description": description, "tags": tags or [], "categoryId": category}, "status": status_}


COMMENT_DELAY = timedelta(minutes=2)    # the first comment goes out this long after the slot
COMMENT_RETRY = timedelta(minutes=15)   # while the video is still private or scheduled, look again this often
COMMENT_TRIES = 12                      # ... this many times (3 hours), then give up and say why
COMMENT_NOT_ALLOWED = "skipped: a private video cannot take a comment"


def upload(conn, file: Path, title: str, description: str, publish_at: str | None = None, thumb: Path | None = None, comment: str | None = None,
           tags: list[str] | None = None, category: str = DEFAULT_CATEGORY, private_test: bool = False, dry_run: bool = False,
           http: httpx.Client | None = None, receipt_at: tuple[Path, str] | None = None) -> dict:
    """Resumable upload, then the custom thumbnail. The thumbnail is tried and its result recorded; a failure there never fails the upload.
    YouTube refuses a comment on a private video, so the comment is queued (job youtube.comment) for just after the slot, never tried here.
    `receipt_at` = (local-receipt.json, key): where that job records the comment's result."""
    body = upload_plan(file, title, description, publish_at, tags, category, private_test)
    at = datetime.fromisoformat(body["status"]["publishAt"].replace("Z", "+00:00")) + COMMENT_DELAY if publish_at else None
    note = (f"pending until {db.iso(at)}" if at else COMMENT_NOT_ALLOWED) if comment else "none"
    if dry_run:
        return {"dry_run": True, "would_upload": str(file), "bytes": file.stat().st_size, "metadata": body, "thumbnail": str(thumb) if thumb else None, "comment": note}
    http = http or httpx.Client(timeout=httpx.Timeout(60, read=None, write=None))
    head = {"Authorization": f"Bearer {access_token(conn, http)}"}
    start = http.post(f"{UPLOAD}/videos", params={"uploadType": "resumable", "part": "snippet,status"}, json=body,
                      headers={**head, "X-Upload-Content-Type": "video/*", "X-Upload-Content-Length": str(file.stat().st_size)})
    _check(start)
    with file.open("rb") as f:
        done = _check(http.put(start.headers["Location"], content=f, headers={**head, "Content-Type": "video/*", "Content-Length": str(file.stat().st_size)}))
    vid = done["id"]
    receipt = {"video_id": vid, "permalink": f"https://www.youtube.com/watch?v={vid}", "when": body["status"].get("publishAt"), "thumbnail": "none", "comment": note}
    if thumb:
        receipt["thumbnail"] = _try(lambda: http.post(f"{UPLOAD}/thumbnails/set", params={"videoId": vid}, content=thumb.read_bytes(), headers={
            **head, "Content-Type": "image/png" if thumb.suffix.lower() == ".png" else "image/jpeg"}))
    if comment and at:
        jobs.enqueue(conn, "youtube.comment", {"video_id": vid, "comment": comment, "receipt_file": str(receipt_at[0]) if receipt_at else None,
                                               "receipt_key": receipt_at[1] if receipt_at else None},
                     app=next(iter(config.apps())), run_after=db.iso(at), idem_key=f"youtube.comment:{vid}")
    return receipt


def _try(call) -> str:
    try:
        _check(call())
        return "set"
    except (RuntimeError, httpx.HTTPError, OSError) as e:
        return f"not set: {config.redact(str(e))[:150]}"


def _http() -> httpx.Client:
    return httpx.Client(timeout=30)


def _record_comment(ctx: jobs.Ctx, text: str) -> None:
    """Write the result into the receipt entry's `comment` field only; every other field stays as it was."""
    f, key = ctx.input.get("receipt_file"), ctx.input.get("receipt_key")
    if not f or not Path(f).is_file():
        return
    data = json.loads(Path(f).read_text())
    if key in data:
        data[key]["comment"] = text
        tmp = Path(f).with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n")
        tmp.replace(Path(f))


@jobs.handler("youtube.comment")
def comment_job(ctx: jobs.Ctx) -> dict:
    """Post the first comment once the video is public, exactly once: the video must read public first; the comment is looked for on
    the video before it is posted (so a retry after a timeout cannot double it); a video that is still private is looked at again later."""
    vid, text, tries = ctx.input["video_id"], ctx.input["comment"], ctx.input.get("tries", 0)
    http = _http()
    head = {"Authorization": f"Bearer {access_token(ctx.conn, http)}"}
    items = _check(http.get(f"{API}/videos", params={"part": "status,snippet", "id": vid}, headers=head)).get("items") or []
    if not items:
        _record_comment(ctx, "not set: the video is gone")
        return {"comment": "not set: the video is gone"}
    if items[0]["status"]["privacyStatus"] != "public":
        if tries >= COMMENT_TRIES:
            why = f"not set: the video was still not public {COMMENT_TRIES * COMMENT_RETRY.seconds // 3600} hours after the slot"
            _record_comment(ctx, why)
            return {"comment": why}
        jobs.enqueue(ctx.conn, ctx.job["type"], {**ctx.input, "tries": tries + 1}, app=ctx.job["app"], run_after=db.iso(db.utcnow() + COMMENT_RETRY),
                     idem_key=f"youtube.comment:{vid}:{tries + 1}")
        return {"comment": f"waiting: the video is {items[0]['status']['privacyStatus']}"}
    channel = items[0]["snippet"]["channelId"]

    def verify():
        threads = _check(http.get(f"{API}/commentThreads", params={"part": "snippet", "videoId": vid, "maxResults": 100, "order": "time"}, headers=head)).get("items") or []
        for t in threads:
            top = t["snippet"]["topLevelComment"]["snippet"]
            if top.get("authorChannelId", {}).get("value") == channel and top.get("textOriginal") == text:
                return {"id": t["id"]}

    def do():
        r = _check(http.post(f"{API}/commentThreads", params={"part": "snippet"}, headers=head, json={
            "snippet": {"videoId": vid, "topLevelComment": {"snippet": {"textOriginal": text}}}}))
        return {"id": r.get("id")}
    try:
        got = jobs.external_write(ctx, "comment", do, verify)
    except (RuntimeError, httpx.HTTPError, OSError) as e:
        if ctx.job["attempts"] + 1 >= ctx.config["limits"]["job_max_attempts"]:
            _record_comment(ctx, f"not set: {config.redact(str(e))[:150]}")
        raise  # the queue tries again, and gives up after job_max_attempts
    _record_comment(ctx, "set")
    return {"comment": "set", "comment_id": got.get("id")}


def publish(conn, spec: dict, media: Path, when: datetime, store: Path, receipt_at: tuple[Path, str] | None = None) -> dict:
    """The reels booking step's call: one slate entry's youtube channel, uploaded now, public at `when`."""
    thumb = store / spec["thumbnail"] if spec.get("thumbnail") else None
    return upload(conn, media, spec["title"], spec["caption"], when.isoformat(), thumb if thumb and thumb.is_file() else None, spec.get("comment"),
                  tags=spec.get("tags"), receipt_at=receipt_at)


# ---- results -------------------------------------------------------------------------------------------------------

def analytics(http: httpx.Client, token: str, video_id: str, start: str, end: str) -> dict[str, float]:
    """Totals for one video from `start` to `end` (YYYY-MM-DD). Names match what post_result reads; duration is milliseconds."""
    r = _check(http.get(ANALYTICS, headers={"Authorization": f"Bearer {token}"}, params={
        "ids": "channel==MINE", "filters": f"video=={video_id}", "startDate": start, "endDate": end,
        "metrics": "views,likes,comments,shares,averageViewDuration,averageViewPercentage"}))
    rows = r.get("rows") or []
    if not rows:
        return {}
    names = [h["name"] for h in r["columnHeaders"]]
    out: dict[str, float] = {}
    for name, value in zip(names, rows[0]):
        if name == "averageViewDuration":
            out["avg_watch_time_ms"] = float(value) * 1000
        elif name in ANALYTICS_NAMES:
            out[ANALYTICS_NAMES[name]] = float(value)
    return out


def is_local_id(url: str | None, platform_post_id: str) -> bool:
    """A YouTube post read from this Mac carries its watch URL ending in its own video id; a Postiz id never matches that."""
    return bool(url) and url.endswith("v=" + platform_post_id)
