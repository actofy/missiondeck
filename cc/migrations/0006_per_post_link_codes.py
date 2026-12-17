"""Saved reel link templates that still use the channel-wide campaign token gain a per-post `{code}`.

The prefix stays on the token (`yt-`, `fb-`), so the token still rolls up to its channel. A template that already
has `{code}`, or that the owner rewrote, is left as stored.
"""
NAME = "per-post codes in saved reel links"

_SWAP = (
    ("ct=social-youtube-video", "ct=yt-{code}"),
    ("ct=social-facebook-video", "ct=fb-{code}"),
)


def run(conn):
    import json

    from cc import workspaces

    lines = []
    rows = conn.execute("SELECT app, MAX(version) AS v FROM workspace_doc WHERE part='reels' GROUP BY app").fetchall()
    for row in rows:
        body = json.loads(conn.execute("SELECT body FROM workspace_doc WHERE app=? AND part='reels' AND version=?", (row["app"], row["v"])).fetchone()["body"])
        links = body.get("links") or {}
        changed = False
        for spec in links.values():
            if not isinstance(spec, dict):
                continue
            for kind, url in list(spec.items()):
                if not isinstance(url, str) or "{code}" in url:
                    continue
                new = url
                for old, repl in _SWAP:
                    new = new.replace(old, repl)
                if new != url:
                    spec[kind] = new
                    changed = True
        if changed:
            workspaces.save(conn, row["app"], "reels", body, note="per-post link code")
            lines.append(row["app"])
    return lines
