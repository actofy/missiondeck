"""Google Search Console, read only.

`cc search auth` signs in with the scope webmasters.readonly and stores the refresh token the way YouTube does
(outside the repo, mode 0600). `pull` reads queries and pages for 28 days. Tests pass a fake HTTP client.
The token and the client secret are never printed.
"""
import base64
import hashlib
import json
import os
import secrets
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlparse

import httpx

from cc import config, db, youtube

SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
TOKEN_DEFAULT = "~/.config/command-center/search-console-token.json"
API = "https://www.googleapis.com/webmasters/v3"
DAYS = 28
ROW_LIMIT = 250


class NotSignedIn(youtube.NotSignedIn):
    """No token file, no client file, or Google refused the refresh token. The text is safe to show."""


def token_path() -> Path:
    return Path(config.secret_or_none("SEARCH_CONSOLE_TOKEN_PATH") or TOKEN_DEFAULT).expanduser()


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
    raise RuntimeError(f"Search Console HTTP {r.status_code}: {why[:150]}")


def auth(http: httpx.Client | None = None, say=print, wait_s: float = 300) -> str:
    """Browser sign-in for Search Console. Prints the address, stores the refresh token, returns the property it can read."""
    c, http = youtube._client(), http or httpx.Client(timeout=30)
    got: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the server calls this name
            got.update({k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Signed in. You can close this tab.")

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = wait_s
    redirect, state = f"http://127.0.0.1:{server.server_port}", secrets.token_urlsafe(16)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    say("Open this address and sign in to the Google account that owns the site in Search Console:\n" + c["auth_uri"] + "?" + urlencode(
        {"client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPE, "access_type": "offline",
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
    sites = _sites(http, data["access_token"])
    say("Signed in. Search Console properties: " + (", ".join(sites) or "(none)"))
    return sites[0] if sites else ""


def access_token(conn, http: httpx.Client) -> str:
    try:
        refresh = json.loads(token_path().read_text())["refresh_token"]
    except (OSError, ValueError, KeyError):
        db.set_setting(conn, "search.console.error", "not signed in: run cc search auth")
        raise NotSignedIn("not signed in: run cc search auth") from None
    try:
        c = youtube._client()
        r = http.post(c["token_uri"], data={"client_id": c["client_id"], "client_secret": c.get("client_secret", ""), "refresh_token": refresh, "grant_type": "refresh_token"})
        if r.status_code in (400, 401):
            raise NotSignedIn("Google refused the saved sign-in (revoked or expired): run cc search auth")
        token = _check(r)["access_token"]
    except NotSignedIn as e:
        db.set_setting(conn, "search.console.error", str(e))
        raise
    db.set_setting(conn, "search.console.error", "")
    db.set_setting(conn, "search.console.refresh", db.iso())
    return token


def _sites(http: httpx.Client, token: str) -> list[str]:
    rows = _check(http.get(f"{API}/sites", headers={"Authorization": f"Bearer {token}"})).get("siteEntry") or []
    return [r.get("siteUrl", "") for r in rows if r.get("permissionLevel") != "siteUnverifiedUser"]


def property_url(site: str) -> str:
    """A URL-prefix property ends with a slash. A sc-domain: property is left as written."""
    if site.startswith("sc-domain:"):
        return site
    return site if site.endswith("/") else site + "/"


def _query(http: httpx.Client, token: str, site: str, start: str, end: str, dimension: str) -> list[dict]:
    url = f"{API}/sites/{quote(property_url(site), safe='')}/searchAnalytics/query"
    body = {"startDate": start, "endDate": end, "dimensions": [dimension], "rowLimit": ROW_LIMIT}
    return _check(http.post(url, headers={"Authorization": f"Bearer {token}"}, json=body)).get("rows") or []


def pull(conn, app: str, site: str, http: httpx.Client | None = None) -> dict:
    """Queries and pages for the last 28 days, stored as search_console metrics. Safe to run twice."""
    http = http or httpx.Client(timeout=30)
    token = access_token(conn, http)
    end = db.utcnow().date()
    start = (end - timedelta(days=DAYS - 1)).isoformat()
    end_s = end.isoformat()
    queries, pages = _query(http, token, site, start, end_s, "query"), _query(http, token, site, start, end_s, "page")
    for row in queries:
        q = (row.get("keys") or [""])[0][:180]
        db.upsert_metric(conn, app, end_s, "search_console", "clicks", float(row.get("clicks") or 0), f"q:{q}")
        db.upsert_metric(conn, app, end_s, "search_console", "impressions", float(row.get("impressions") or 0), f"q:{q}")
        db.upsert_metric(conn, app, end_s, "search_console", "position", float(row.get("position") or 0), f"q:{q}")
    for row in pages:
        page = (row.get("keys") or [""])[0][:300]
        db.upsert_metric(conn, app, end_s, "search_console", "clicks", float(row.get("clicks") or 0), f"p:{page}")
        db.upsert_metric(conn, app, end_s, "search_console", "impressions", float(row.get("impressions") or 0), f"p:{page}")
    db.set_setting(conn, "search.console.pulled", db.iso())
    return {"queries": len(queries), "pages": len(pages), "start": start, "end": end_s}


def signed_in() -> bool:
    return token_path().is_file()


def numbers(conn, app: str) -> dict:
    """The latest stored pull: queries (clicks, impressions, position) and clicks by page address. Empty when nothing has been pulled."""
    day = conn.execute("SELECT MAX(day) FROM metric_daily WHERE app=? AND source='search_console'", (app,)).fetchone()[0]
    if not day:
        return {"day": None, "queries": [], "pages": {}}
    queries, pages = [], {}
    for r in conn.execute("SELECT metric, dim, value FROM metric_daily WHERE app=? AND source='search_console' AND day=?", (app, day)):
        if r["dim"].startswith("q:") and r["metric"] == "clicks":
            q = r["dim"][2:]
            queries.append({"query": q, "clicks": r["value"]})
        elif r["dim"].startswith("p:") and r["metric"] == "clicks":
            pages[r["dim"][2:]] = r["value"]
    by_q = {q["query"]: q for q in queries}
    for r in conn.execute("SELECT metric, dim, value FROM metric_daily WHERE app=? AND source='search_console' AND day=? AND dim LIKE 'q:%'", (app, day)):
        q = by_q.get(r["dim"][2:])
        if q is not None and r["metric"] in ("impressions", "position"):
            q[r["metric"]] = r["value"]
    return {"day": day, "queries": list(by_q.values()), "pages": pages}
