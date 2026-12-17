"""App Store Connect analytics reports, read in the engine: GET only, from report requests that already exist (it never creates one).

Each daily instance's segments are signed links fetched without the token and saved as `<out>/<report-slug>/<processing date>__<n>.csv`
(gunzipped when they come zipped). cc/collect.py asc() parses those folders. Nothing secret is printed or saved.

Apple lets only some keys read analytics. When the env file has ASC_REPORTS_KEY_ID, ASC_REPORTS_ISSUER_ID and ASC_REPORTS_KEY_PATH, that key
is used here; otherwise the store key (ASC_*)."""
import gzip
import re
from pathlib import Path

from cc import config, stores


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def key_prefix() -> str:
    return "ASC_REPORTS" if config.secret_or_none("ASC_REPORTS_KEY_ID") else "ASC"


def _data(http, path: str, **params) -> list[dict]:
    rows = stores.asc_get(http, path, _key=key_prefix(), **params).get("data") or []
    return [{"id": x["id"], **(x.get("attributes") or {})} for x in rows]


def download(http, app_store_id: str, out_dir: Path, days: int, names: tuple[str, ...]) -> dict[str, int]:
    """The last `days` daily instances of every report whose name holds one of `names`. Returns files saved per report name.
    A segment that fails is skipped (the files already saved still parse); a failure to list raises."""
    if not re.fullmatch(r"\d{5,15}", app_store_id or ""):
        raise RuntimeError("the workspace has no App Store id (ids.app_store_id)")
    out_dir.mkdir(parents=True, exist_ok=True)
    needles = [n.lower() for n in names]
    saved: dict[str, int] = {}
    for rq in _data(http, f"apps/{app_store_id}/analyticsReportRequests", limit=20):
        for rep in _data(http, f"analyticsReportRequests/{rq['id']}/reports", limit=200):
            name = rep.get("name") or ""
            if needles and not any(n in name.lower() for n in needles):
                continue
            inst = sorted(_data(http, f"analyticsReports/{rep['id']}/instances", **{"filter[granularity]": "DAILY", "limit": 200}),
                          key=lambda i: i.get("processingDate") or "")[-days:]
            folder = out_dir / slug(name)
            folder.mkdir(exist_ok=True)
            n = 0
            for i in inst:
                for idx, seg in enumerate(_data(http, f"analyticsReportInstances/{i['id']}/segments", limit=50)):
                    if not (url := seg.get("url")):
                        continue
                    try:
                        r = http.get(url, timeout=90)  # a signed link: no token
                        r.raise_for_status()
                    except Exception:  # noqa: BLE001  one lost segment must not stop the rest
                        continue
                    raw = r.content
                    try:
                        raw = gzip.decompress(raw)
                    except OSError:
                        pass  # already plain text
                    (folder / f"{i.get('processingDate')}__{idx}.csv").write_bytes(raw)
                    n += 1
            saved[name] = saved.get(name, 0) + n
    if not saved:
        raise RuntimeError(config.redact("App Store Connect listed no matching analytics reports"))
    return saved
