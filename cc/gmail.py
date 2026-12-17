"""Gmail from this Mac: sign in once, send a message that was already on an approved card, and read that thread for a reply.

The OAuth client file is the same Desktop client as YouTube (`GOOGLE_OAUTH_CLIENT_PATH`). The refresh token is a different file
(`GMAIL_TOKEN_PATH`, default ~/.config/command-center/gmail-token.json, mode 0600). No token is printed."""
import base64
import hashlib
import json
import os
import secrets
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from cc import config

SCOPES = ["https://www.googleapis.com/auth/gmail.send", "https://www.googleapis.com/auth/gmail.readonly"]
API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_DEFAULT = "~/.config/command-center/gmail-token.json"


class NotSignedIn(Exception):
    """No token, no client file, or Google refused the refresh. The text is safe to show."""


def token_path() -> Path:
    return Path(config.secret_or_none("GMAIL_TOKEN_PATH") or TOKEN_DEFAULT).expanduser()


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
    if r.is_success:
        return r.json() if r.content else {}
    try:
        e = r.json()["error"]
        why = e if isinstance(e, str) else e.get("message", "")
    except (ValueError, KeyError, TypeError, AttributeError):
        why = ""
    raise RuntimeError(f"Gmail HTTP {r.status_code}: {why[:150]}")


def _token() -> dict:
    try:
        return json.loads(token_path().read_text())
    except (OSError, ValueError):
        raise NotSignedIn("Gmail is not signed in. Run cc outreach gmail-auth once.") from None


def access_token(http: httpx.Client) -> str:
    data = _token()
    c = _client()
    r = http.post(c["token_uri"], data={"client_id": c["client_id"], "client_secret": c.get("client_secret", ""),
                                        "refresh_token": data["refresh_token"], "grant_type": "refresh_token"})
    try:
        return _check(r)["access_token"]
    except (RuntimeError, KeyError):
        raise NotSignedIn("Gmail refused the saved sign-in. Run cc outreach gmail-auth again.") from None


def auth(http: httpx.Client | None = None, say=print, wait_s: float = 300) -> str:
    """Browser sign-in. Prints the URL, waits for Google to call back on 127.0.0.1, stores the refresh token, returns the address."""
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
    say("Open this address and sign in to the Gmail account that sends:\n" + c["auth_uri"] + "?" + urlencode(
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
        raise NotSignedIn("Google returned no refresh token. Remove this app at myaccount.google.com/permissions and sign in again.")
    _write_token({"refresh_token": data["refresh_token"]})
    address = _check(http.get(f"{API}/profile", headers={"Authorization": f"Bearer {data['access_token']}"})).get("emailAddress", "")
    say(f"Signed in to Gmail: {address}")
    return address


def deliver(to: str, subject: str, body: str, *, thread_id: str | None = None, http: httpx.Client | None = None, dry_run: bool = False) -> dict:
    """Send one message. Returns the Gmail message id and thread id. A dry run sends nothing."""
    if dry_run:
        return {"dry_run": True, "to": to, "thread_id": thread_id}
    http = http or httpx.Client(timeout=30)
    token = access_token(http)
    msg = EmailMessage()
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    payload: dict = {"raw": raw}
    if thread_id:
        payload["threadId"] = thread_id
    sent = _check(http.post(f"{API}/messages/send", headers={"Authorization": f"Bearer {token}"}, json=payload))
    return {"id": sent.get("id"), "thread_id": sent.get("threadId")}


def thread_message_ids(thread_id: str, *, http: httpx.Client | None = None) -> list[str]:
    """Ids in a thread this mission opened. Empty when there is no thread yet. Tests pass their own http or patch this."""
    if not thread_id:
        return []
    http = http or httpx.Client(timeout=30)
    token = access_token(http)
    data = _check(http.get(f"{API}/threads/{thread_id}", headers={"Authorization": f"Bearer {token}"}, params={"format": "minimal"}))
    return [m["id"] for m in data.get("messages", []) if m.get("id")]
