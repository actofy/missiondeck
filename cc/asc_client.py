"""App Store Connect for a workspace's own App Store scripts (the custom product page scripts on its drive).

A drop-in for the old outside client those scripts imported: the same `_request(method, path, *, params=None, json_body=None)`, which
returns the parsed JSON ({} for an empty answer) and raises AppStoreConnectError on a 4xx or 5xx. The token is the engine's own
(cc/stores.py asc_token, from ASC_KEY_ID, ASC_ISSUER_ID and ASC_KEY_PATH in the engine's env file). Nothing secret is printed or kept.

A script reaches it by running with the engine's Python from the engine's folder (cc/pages.py does), then `from cc.asc_client import
AppStoreConnectClient`. Whether a write may happen is the script's own guard's decision (its --apply and owner's words), not this file's."""
import time

import httpx

from cc import config, stores

BASE = "https://api.appstoreconnect.apple.com/v1"


class AppStoreConnectError(RuntimeError):
    pass


class AppStoreConnectClient:
    def __init__(self, http: httpx.Client | None = None, pause_s: float = 0.0) -> None:
        self._http = http or httpx.Client(timeout=60, follow_redirects=True)
        self._pause = pause_s

    def _request(self, method: str, path: str, *, params: dict | None = None, json_body: dict | None = None) -> dict:
        if self._pause:
            time.sleep(self._pause)
        url = f"{BASE}/{path.lstrip('/')}"
        headers = {"Authorization": f"Bearer {stores.asc_token()}", "Content-Type": "application/json"}
        try:
            r = self._http.request(method.upper(), url, headers=headers, params=params, json=json_body)
        except httpx.HTTPError as e:
            raise AppStoreConnectError(config.redact(f"ASC API {method} {path} could not be reached: {type(e).__name__}")) from None
        if r.status_code >= 400:
            raise AppStoreConnectError(config.redact(f"ASC API {method} {path} failed ({r.status_code}): {r.text[:800]}"))
        return r.json() if r.content else {}

    def get(self, path: str, **params) -> dict:
        return self._request("GET", path, params=params or None)
