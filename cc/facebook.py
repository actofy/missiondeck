"""Facebook Page videos from this Mac, through /{page-id}/videos with a scheduled publish time (the endpoint Postiz uses; the old
local Reels endpoint read 0 plays). Same Meta token names as cc/posts.py. `cc facebook app-mode` is GET only."""
import time
from datetime import datetime
from pathlib import Path

import httpx

from cc import config
from cc.posts import _Graph, _graph_error


def _graph(http: httpx.Client | None = None) -> tuple[_Graph, str]:
    version = config.secret_or_none("META_GRAPH_VERSION") or "v25.0"
    return _Graph(http or httpx.Client(timeout=httpx.Timeout(60, read=None, write=None)), version if version.startswith("v") else "v" + version,
                  config.secret("META_ACCESS_TOKEN")), config.secret("META_PAGE_ID")


def publish(conn, spec: dict, media: Path, when: datetime, store: Path, http: httpx.Client | None = None) -> dict:
    """Upload one Page video, published at `when` (Facebook accepts 10 minutes to 30 days ahead). Returns the receipt."""
    graph, page = _graph(http)
    token = graph.get(page, fields="access_token")["access_token"]
    fields = {"description": spec.get("caption", ""), "published": "false", "scheduled_publish_time": str(int(when.timestamp()))}
    if spec.get("title"):
        fields["title"] = spec["title"]
    try:
        with media.open("rb") as f:
            video = graph.post(f"{page}/videos", token=token, data=fields, files={"source": (media.name, f, "video/mp4")})
    except httpx.HTTPStatusError as e:
        raise RuntimeError("Facebook refused the video: " + _graph_error(e)) from None
    return {"video_id": str(video["id"]), "permalink": None, "when": when.isoformat()}


def app_mode(http: httpx.Client | None = None) -> dict:
    """Whether the Meta app is in Development or Live mode. The Application node has no such field, so this says so and
    reports what it can read (name and type) to prove the token and app id work."""
    graph, _ = _graph(http)
    app_id = config.secret("META_APP_ID")
    try:
        info = graph.get(app_id, fields="name,app_type")
    except httpx.HTTPStatusError as e:
        return {"mode": None, "why": "cannot read the app: " + _graph_error(e)}
    return {"mode": None, "app": info.get("name"), "why": "the Graph API has no Development/Live field; read the switch at the top of the app's page on developers.facebook.com"}
