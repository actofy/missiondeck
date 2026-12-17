"""Apple Ads, read in the engine. READ ONLY: the client refuses every call but GET, and POST to reports/ (Apple's report endpoints take
their selector in a POST body). It never changes a bid, budget, keyword, ad or status.

API: Apple Ads Campaign Management API 5 (https://api.searchads.apple.com/api/v5). An OAuth client-credentials token from
https://appleid.apple.com/auth/oauth2/token (scope searchadsorg) with a client secret JWT signed ES256 (kid key id, iss team id, sub client id,
aud https://appleid.apple.com), and the header X-AP-Context: orgId=<org id>. Apple says API 5 sunsets 2027-01-26.
Keys, by name, from the engine's env file: APPLE_ADS_CLIENT_ID, APPLE_ADS_TEAM_ID, APPLE_ADS_KEY_ID, APPLE_ADS_ORG_ID,
APPLE_ADS_PRIVATE_KEY_PATH. No value, token or key is printed, logged or written to the snapshot.

`snapshot()` returns what the Ads page and cc/collect.py parse_appleads() read; `write(cache, data)` keeps it as appleads-latest.json."""
import datetime as dt
import json
import os
import time
from pathlib import Path

import httpx

from cc import config, stores

API = "https://api.searchads.apple.com/api/v5"
TOKEN_URL = "https://appleid.apple.com/auth/oauth2/token"
AUDIENCE = "https://appleid.apple.com"
VARS = ("APPLE_ADS_CLIENT_ID", "APPLE_ADS_TEAM_ID", "APPLE_ADS_KEY_ID", "APPLE_ADS_ORG_ID", "APPLE_ADS_PRIVATE_KEY_PATH")
METRICS = ("impressions", "taps", "totalInstalls", "tapInstalls", "tapNewDownloads", "viewNewDownloads", "localSpend", "avgCPT",
           "totalAvgCPI", "tapInstallCPI")
SOURCE = "Apple Ads Campaign Management API 5 (read only)"


class ReadOnlyError(Exception):
    pass


class ApiError(Exception):
    pass


def creds() -> dict:
    """The five keys by name; Missing (cc/stores.py) names the first one that is not saved."""
    out = {}
    for k in VARS:
        if not (v := config.secret_or_none(k)):
            raise stores.Missing(f"{k} is not saved. Add it to the app's .env.")
        out[k] = v
    out["APPLE_ADS_PRIVATE_KEY_PATH"] = str(stores.resolve_key_file(out["APPLE_ADS_PRIVATE_KEY_PATH"], "APPLE_ADS_PRIVATE_KEY_PATH"))
    return out


class Client:
    def __init__(self, c: dict, http: httpx.Client | None = None, sleep=time.sleep):
        self.c, self.http, self.sleep = c, http or httpx.Client(timeout=60), sleep
        self._token: str | None = None

    def client_secret(self) -> str:
        now = int(time.time())
        head = stores._b64(json.dumps({"alg": "ES256", "kid": self.c["APPLE_ADS_KEY_ID"], "typ": "JWT"}).encode())
        body = stores._b64(json.dumps({"sub": self.c["APPLE_ADS_CLIENT_ID"], "iss": self.c["APPLE_ADS_TEAM_ID"], "aud": AUDIENCE,
                                       "iat": now, "exp": now + 3600}).encode())
        sig = stores._der_to_raw(stores._openssl_sign(Path(self.c["APPLE_ADS_PRIVATE_KEY_PATH"]), f"{head}.{body}".encode()))
        return f"{head}.{body}.{stores._b64(sig)}"

    def token(self) -> str:
        if self._token:
            return self._token
        r = self.http.post(TOKEN_URL, data={"grant_type": "client_credentials", "client_id": self.c["APPLE_ADS_CLIENT_ID"],
                                            "client_secret": self.client_secret(), "scope": "searchadsorg"})
        if r.status_code >= 400:
            raise ApiError(config.redact(f"token request failed ({r.status_code}): {r.text[:300]}"))
        if not (tok := (r.json() if r.content else {}).get("access_token")):
            raise ApiError("token response had no access_token")
        self._token = tok
        return tok

    def call(self, method: str, path: str, body=None, params=None) -> dict:
        m, p = method.upper(), path.strip("/")
        if not (m == "GET" or (m == "POST" and p.startswith("reports/"))):
            raise ReadOnlyError(f"BLOCKED {m} {p}: this client only reads")
        headers = {"Authorization": "Bearer " + self.token(), "X-AP-Context": "orgId=" + str(self.c["APPLE_ADS_ORG_ID"]),
                   "Accept": "application/json"}
        for wait in (2, 4, 8, 16, None):  # Apple's retry advice: back off 2, 4, 8, 16 seconds
            r = self.http.request(m, f"{API}/{p}", headers=headers, params=params, json=body)
            if r.status_code == 429 and wait:
                self.sleep(wait)
                continue
            break
        if r.status_code >= 400:
            raise ApiError(config.redact(f"{m} {p} failed ({r.status_code}): {r.text[:300]}"))
        return r.json() if r.content else {}

    def get_all(self, path: str) -> list:
        out, offset = [], 0
        while True:
            j = self.call("GET", path, params={"limit": 1000, "offset": offset})
            rows = j.get("data") or []
            out += rows
            total = (j.get("pagination") or {}).get("totalResults")
            offset += len(rows)
            if not rows or total is None or offset >= int(total):
                return out


def _money(x):
    return {"amount": x.get("amount"), "currency": x.get("currency")} if isinstance(x, dict) else None


def _metrics(total):
    if not isinstance(total, dict):
        return None
    return {k: (_money(total.get(k)) if isinstance(total.get(k), dict) else total.get(k)) for k in METRICS}


def windows(today: dt.date) -> dict:
    y = today - dt.timedelta(days=1)
    return {"yesterday": {"start": y.isoformat(), "end": y.isoformat()},
            "last_7_days": {"start": (today - dt.timedelta(days=7)).isoformat(), "end": y.isoformat()}}


def _report(client: Client, path: str, win: dict, order_field: str) -> dict:
    body = {"startTime": win["start"], "endTime": win["end"], "timeZone": "UTC",
            "selector": {"orderBy": [{"field": order_field, "sortOrder": "ASCENDING"}], "pagination": {"offset": 0, "limit": 1000}},
            "returnRecordsWithNoMetrics": True, "returnRowTotals": True, "returnGrandTotals": True}
    j = client.call("POST", path, body=body)
    d = (j.get("data") or j).get("reportingDataResponse") or {}
    rows = {}
    for r in d.get("row") or []:
        md = r.get("metadata") or {}
        key = md.get("adGroupId") if order_field == "adGroupId" else md.get("campaignId")
        if key is not None:
            rows[str(key)] = _metrics(r.get("total"))
    return rows


def snapshot(client: Client, today: dt.date | None = None) -> dict:
    """Everything the Ads page shows, read now. A section that fails keeps its error and stays empty."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    wins = windows(today)
    out = {"source": SOURCE, "read_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "time_zone": "UTC",
           "windows": wins, "org": None, "campaigns": [], "errors": []}
    try:
        for a in client.call("GET", "acls").get("data") or []:
            if str(a.get("orgId")) == str(client.c["APPLE_ADS_ORG_ID"]):
                out["org"] = {"name": a.get("orgName"), "currency": a.get("currency"), "time_zone": a.get("timeZone"), "roles": a.get("roleNames")}
    except (ApiError, ValueError) as e:
        out["errors"].append(f"acls: {e}")
    try:
        camps = client.get_all("campaigns")
    except (ApiError, ValueError) as e:
        out["errors"].append(f"campaigns: {e}")
        return out
    try:
        creatives = {str(c["id"]): c.get("productPageId") for c in client.get_all("creatives") if c.get("id")}
    except (ApiError, ValueError) as e:
        creatives = {}
        out["errors"].append(f"creative destinations: {e}")
    camp_reports = {}
    for wk, win in wins.items():
        try:
            camp_reports[wk] = _report(client, "reports/campaigns", win, "campaignId")
        except (ApiError, ValueError) as e:
            out["errors"].append(f"campaign report {wk}: {e}")
    for c in camps:
        cid = str(c.get("id"))
        row = {"id": cid, "name": c.get("name"), "status": c.get("status"), "serving_status": c.get("servingStatus"),
               "display_status": c.get("displayStatus"), "countries": c.get("countriesOrRegions"),
               "daily_budget": _money(c.get("dailyBudgetAmount")), "deleted": c.get("deleted"),
               "metrics": {wk: (camp_reports.get(wk) or {}).get(cid) for wk in wins}, "ad_groups": []}
        grp_reports = {}
        for wk, win in wins.items():
            try:
                grp_reports[wk] = _report(client, f"reports/campaigns/{cid}/adgroups", win, "adGroupId")
            except (ApiError, ValueError) as e:
                out["errors"].append(f"ad group report {c.get('name')} {wk}: {e}")
        try:
            groups = client.get_all(f"campaigns/{cid}/adgroups")
        except (ApiError, ValueError) as e:
            out["errors"].append(f"ad groups of {c.get('name')}: {e}")
            groups = []
        for g in groups:
            gid = str(g.get("id"))
            gr = {"id": gid, "name": g.get("name"), "status": g.get("status"), "serving_status": g.get("servingStatus"),
                  "display_status": g.get("displayStatus"), "search_match": g.get("automatedKeywordsOptIn"),
                  "default_bid": _money(g.get("defaultBidAmount")), "deleted": g.get("deleted"),
                  "metrics": {wk: (grp_reports.get(wk) or {}).get(gid) for wk in wins}, "keywords": None, "ads": None}
            try:
                gr["keywords"] = [{"text": k.get("text"), "match": k.get("matchType"), "status": k.get("status"), "bid": _money(k.get("bidAmount")),
                                   "deleted": k.get("deleted")} for k in client.get_all(f"campaigns/{cid}/adgroups/{gid}/targetingkeywords")]
            except (ApiError, ValueError) as e:
                out["errors"].append(f"keywords of {g.get('name')}: {e}")
            try:
                gr["ads"] = [{"id": a.get("id"), "name": a.get("name"), "creative_type": a.get("creativeType"), "status": a.get("status"),
                              "serving_status": a.get("servingStatus"), "product_page_id": creatives.get(str(a.get("creativeId")))}
                             for a in client.get_all(f"campaigns/{cid}/adgroups/{gid}/ads") if not a.get("deleted")]
            except (ApiError, ValueError) as e:
                out["errors"].append(f"ads of {g.get('name')}: {e}")
            row["ad_groups"].append(gr)
        out["campaigns"].append(row)
    return out


def write(cache_dir: Path, data: dict) -> Path:
    """Keep the snapshot as appleads-<stamp>.json and appleads-latest.json (each written whole, then moved into place)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    for name in (f"appleads-{stamp}.json", "appleads-latest.json"):
        p = cache_dir / name
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(text)
        os.replace(tmp, p)
    return cache_dir / "appleads-latest.json"
