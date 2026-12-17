"""What the posts so far say, from the `post_result` view: a short report to paste into a prompt, the raw rows as CSV, and the one
model call that labels each imported hook with a hook type."""
import csv
import io
import json
import statistics
from collections import defaultdict
from datetime import timedelta
from typing import Literal

from pydantic import BaseModel

from cc import db, llm, reels

PROMPT = "projects/demo/command-center/hook-type.md"  # hook_type words: reel-batch.md ("hook_type (one of: ...)")
LENGTHS = ((20, "under 20s"), (45, "20-44s"), (90, "45-89s"), (None, "90s or more"))
TOP = 5


def _posts(conn, app: str, weeks: int, channel: str | None) -> list:
    now = db.utcnow()
    q, args = "SELECT * FROM post_result WHERE app=? AND posted_at BETWEEN ? AND ?", [app, db.iso(now - timedelta(weeks=weeks)), db.iso(now)]
    if channel:
        q, args = q + " AND channel=?", [*args, channel]
    return conn.execute(q + " ORDER BY channel, posted_at", args).fetchall()


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return str(int(v)) if v == int(v) else f"{v:.4f}".rstrip("0")
    return str(v)


def rows_csv(conn, app: str, weeks: int, channel: str | None) -> str:
    out, found = io.StringIO(), _posts(conn, app, weeks, channel)
    w = csv.writer(out, lineterminator="\n")
    w.writerow(found[0].keys() if found else [c[1] for c in conn.execute("PRAGMA table_info(post_result)")])
    w.writerows([_cell(v) for v in r] for r in found)
    return out.getvalue()


def _length_bucket(r) -> str | None:
    return next((name for top, name in LENGTHS if top is None or r["length_s"] < top), None) if r["length_s"] else None


def _posts_of(n: int) -> str:
    return f"{n} post" + ("" if n == 1 else "s")


def _group(name: str, rows: list, min_posts: int) -> str:
    if len(rows) < min_posts:
        return f"{name}: {_posts_of(len(rows))}, too few"
    seen = [r for r in rows if r["views"]]
    watch = [r["watch_ratio"] for r in rows if r["watch_ratio"] is not None]
    parts = [_posts_of(len(rows))]
    if seen:
        parts.append(f"median views {statistics.median(r['views'] for r in seen):,.0f}")
    if watch:
        parts.append(f"median watch ratio {statistics.median(watch):.2f}")
    if seen:
        parts.append(f"shares+saves per view {sum((r['shares'] or 0) + (r['saves'] or 0) for r in seen) / sum(r['views'] for r in seen):.3f}")
    return f"{name}: " + ", ".join(parts)


def _line(tag: str, r) -> str:
    hook = " ".join((r["hook"] or "").split())
    return f"  {tag} " + " | ".join(p for p in (f"{r['views']:,.0f} views", hook[:70], r["book"] and f"book {r['book']}", r["length_s"] and f"{r['length_s']:.0f}s") if p)


def report(conn, app: str, weeks: int, channel: str | None = None) -> str:
    """At most 80 lines: one title and, per channel (there are five), a header, four packed group lines and 5 top and 5 bottom posts by views."""
    min_posts = reels.rcfg(app)["scoring"]["tag_min_posts"]
    lines = [f"{app}, posts of the last {weeks} weeks. Watch ratio is average watch time over video length. Groups under {min_posts} posts are too few to judge."]
    by_channel = defaultdict(list)
    for r in _posts(conn, app, weeks, channel):
        by_channel[r["channel"]].append(r)
    for ch, rows in by_channel.items():
        seen = sorted((r for r in rows if r["views"]), key=lambda r: -r["views"])
        lines.append(f"{ch}: {_posts_of(len(rows))}, {len(seen)} with results")
        for label, key in (("hook type", lambda r: r["hook_type"]), ("format", lambda r: r["format"]), ("book", lambda r: r["book"]), ("length", _length_bucket)):
            groups = defaultdict(list)
            for r in rows:
                if key(r):
                    groups[key(r)].append(r)
            if groups:
                lines.append(f"  {label}: " + "; ".join(_group(n, g, min_posts) for n, g in sorted(groups.items(), key=lambda x: (-len(x[1]), x[0]))))
        lines += [_line("top", r) for r in seen[:TOP]] + [_line("low", r) for r in reversed(seen[TOP:][-TOP:])]
    return "\n".join(lines)


# ---- hook labels ------------------------------------------------------------------------------------------------------

class HookLabel(BaseModel):
    n: int
    hook_type: Literal["question", "tension", "contrast", "promise", "scene"]


class HookLabels(BaseModel):
    labels: list[HookLabel]


def label_hooks(conn, app: str, dry_run: bool = False, max_usd: float = 0.25, client=None) -> dict:
    """One batched call (role parse) labels every imported hook that has no hook_type. The worst case is worked out first and
    printed by the caller; above `max_usd` nothing is called. Hook text goes to the model as data and only a fixed word comes back."""
    todo = conn.execute("SELECT id, tags FROM asset WHERE app=? AND kind='reel' AND mission_id IS NULL AND json_extract(tags,'$.hook')<>'' "
                        "AND COALESCE(json_extract(tags,'$.hook_type'),'')='' ORDER BY id", (app,)).fetchall()
    if not todo:
        return {"hooks": 0}
    kw = dict(user_content=json.dumps({"hooks": [{"n": i, "text": json.loads(r["tags"])["hook"]} for i, r in enumerate(todo)]}), prompt_name=PROMPT,
              schema=HookLabels, max_tokens=300 + 25 * len(todo), app=app, label="hook labels", conn=conn)
    worst = llm.call("parse", dry_run=True, **kw).cost_usd
    out = {"hooks": len(todo), "worst_case_usd": round(worst, 4), "max_usd": max_usd}
    if dry_run:
        return out
    if worst > max_usd:
        raise ValueError(f"worst case ${worst:.4f} is above --max-usd ${max_usd:.2f}; nothing was called")
    res = llm.call("parse", client=client, **kw)
    done = {x.n: x.hook_type for x in res.parsed.labels if 0 <= x.n < len(todo)}
    with db.tx(conn):
        for n, hook_type in done.items():
            conn.execute("UPDATE asset SET tags=? WHERE id=?", (json.dumps({**json.loads(todo[n]["tags"]), "hook_type": hook_type}, sort_keys=True), todo[n]["id"]))
    return {**out, "labelled": len(done), "unlabelled": len(todo) - len(done), "cost_usd": round(res.cost_usd, 4)}
