"""The long button runs (search run, market run, one market lane's run, numbers refresh, store refresh, store fetch) as worker jobs.

They used to be threads inside the web process, so a web restart left them "running" for good and a hung one could not be seen or stopped.
Now the button claims the single flight, adds a job, and answers at once; the worker runs it under the watchdog, the ceilings and the stop
switch like any other step. Handlers are named `button.<kind>`; `jobs.run_due` loads this module when it first meets one.
"""
import json

from cc import config, db, jobs

KINDS = ("search_run", "market_run", "market_lane_run", "numbers_refresh", "stores_refresh", "stores_fetch", "posts_confirm")
# Longer than the default 20 minutes where the run is long; paid runs are never repeated by themselves after a stop.
jobs.CEILINGS_MIN.update({"button.search_run": 45, "button.market_run": 60, "button.market_lane_run": 45, "button.numbers_refresh": 15, "button.stores_refresh": 30, "button.stores_fetch": 15, "button.posts_confirm": 10})
jobs.NO_REQUEUE.update({"button.search_run", "button.market_run", "button.market_lane_run", "button.stores_fetch"})


def _add(kind: str, app: str, **extra) -> str:
    conn = db.connect()
    try:
        return jobs.enqueue(conn, f"button.{kind}", {"app": app, **extra}, app=app, idem_key=f"button:{kind}:{app}:{db.iso()}:{extra.get('topic', '')}")
    finally:
        conn.close()


def start_search(app: str) -> dict:
    from cc import search
    conn = db.connect()
    try:
        search.claim(conn, app)
    finally:
        conn.close()
    return {"ok": True, "state": "running", "job": _add("search_run", app)}


def start_market(app: str) -> dict:
    from cc import market
    conn = db.connect()
    try:
        market.claim(conn, app)
    finally:
        conn.close()
    return {"ok": True, "state": "running", "job": _add("market_run", app)}


def add_lane_run(app: str, lane: str, run_id: str) -> str:
    """The worker job of one lane's live run (cc/market_lanes.py), already claimed and recorded."""
    return _add("market_lane_run", app, lane=lane, run_id=run_id, topic=run_id)  # one job per run, even two in a second


def start_numbers(app: str) -> dict:
    from cc import market
    conn = db.connect()
    try:
        with db.tx(conn):
            if (cur := market.refresh_state(conn)) and cur["state"] == "running":
                return {"ok": True, "state": "running"}
            db.set_setting(conn, market.REFRESH_KEY, json.dumps({"state": "running", "started_at": (started := db.iso()), "finished_at": None, "errors": []}))
    finally:
        conn.close()
    return {"ok": True, "state": "running", "job": _add("numbers_refresh", app, started=started)}


def start_posts_confirm(app: str) -> dict:
    """The Whiteboard's "Confirm now": the posts read the measure step runs, once, now. Free (no model). One at a time per workspace."""
    conn = db.connect()
    try:
        if conn.execute("SELECT 1 FROM job WHERE type='button.posts_confirm' AND app=? AND status IN ('queued','running')", (app,)).fetchone():
            return {"ok": True, "state": "running"}
    finally:
        conn.close()
    return {"ok": True, "state": "running", "job": _add("posts_confirm", app)}


def start_stores_refresh(app: str) -> dict:
    from cc import stores
    conn = db.connect()
    try:
        stores.claim(conn, app, "refresh")
    finally:
        conn.close()
    return {"ok": True, "state": "running", "job": _add("stores_refresh", app)}


def start_stores_fetch(app: str, topic: str) -> dict:
    from cc import fetcher, stores
    if topic not in fetcher.TOPICS:
        raise fetcher.Failed(f"there is no fetch named {topic!r}; choose one of {', '.join(fetcher.TOPICS)}")
    conn = db.connect()
    try:
        stores.claim(conn, app, "fetch", topic)
    finally:
        conn.close()
    return {"ok": True, "state": "running", "topic": topic, "job": _add("stores_fetch", app, topic=topic)}


@jobs.handler("button.search_run")
def _search_run(ctx: jobs.Ctx) -> dict:
    from cc import search
    if ctx.dry_run:
        return {"would": "search run"}
    out = search.run(ctx.input["app"], True)  # it records its own state, including a failure
    return {"summary": f"Search run: {out['state']}"}


@jobs.handler("button.market_run")
def _market_run(ctx: jobs.Ctx) -> dict:
    from cc import market
    if ctx.dry_run:
        return {"would": "market run"}
    out = market.run(ctx.input["app"], True)
    return {"summary": f"Market run: {out['state']}"}


@jobs.handler("button.market_lane_run")
def _market_lane_run(ctx: jobs.Ctx) -> dict:
    from cc import market_lanes
    if ctx.dry_run:
        return {"would": "market lane run", "lane": ctx.input.get("lane")}
    out = market_lanes.run(ctx.input["app"], ctx.input["lane"], ctx.input["run_id"])  # it always ends its run row, done or stopped
    return {"summary": f"Lane {ctx.input['lane']}: {out['added']} new cards, ${out['spent_usd']:.2f}"}


@jobs.handler("button.numbers_refresh")
def _numbers_refresh(ctx: jobs.Ctx) -> dict:
    from cc import market
    if ctx.dry_run:
        return {"would": "numbers refresh"}
    market._refresh(ctx.input["app"], ctx.input["started"])  # it never leaves "running" behind
    return {"summary": "Numbers pulled"}


@jobs.handler("button.posts_confirm")
def _posts_confirm(ctx: jobs.Ctx) -> dict:
    """Receipts onto the post rows, then the platforms' numbers: the two reads `reels.measure` makes, for every post of the workspace."""
    from cc import hydrate, posts
    if ctx.dry_run:
        return {"would": "posts confirm"}
    app = ctx.input["app"]
    before = ctx.conn.execute("SELECT COUNT(*) FROM post WHERE app=? AND status='posted'", (app,)).fetchone()[0]
    hydrate.run(ctx.conn, app, "posts")
    ctx.conn.execute("UPDATE post SET platform_post_id=(SELECT h.platform_post_id FROM post h WHERE h.id=substr(post.id,4)), "
                     "url=COALESCE(url,(SELECT h.url FROM post h WHERE h.id=substr(post.id,4))) WHERE id LIKE 'cc:%' AND platform_post_id IS NULL AND app=?", (app,))
    out = posts.collect_posts(ctx.conn, app)
    after = ctx.conn.execute("SELECT COUNT(*) FROM post WHERE app=? AND status='posted'", (app,)).fetchone()[0]
    return {"summary": f"{after - before} more post(s) confirmed; numbers read for {out['posts']}", "confirmed": after - before, "errors": out["errors"]}


@jobs.handler("button.stores_refresh")
def _stores_refresh(ctx: jobs.Ctx) -> dict:
    from cc import stores
    if ctx.dry_run:
        return {"would": "stores refresh"}
    app, c = ctx.input["app"], db.connect()
    try:
        try:
            out = stores.refresh(c, app)
            bad = [f"{k}: {v['reason']}" for k, v in out.items() if v["state"] != "ok"]
            stores.finish_run(c, app, "refresh", "done", "; ".join(bad)[:250] or "Every source was read.", sources={k: v["state"] for k, v in out.items()})
        except Exception as e:  # noqa: BLE001 - a run that dies must say so, not stay "running"
            stores.finish_run(c, app, "refresh", "stopped", config.redact(f"{type(e).__name__}: {e}"))
    finally:
        c.close()
    return {"summary": "Stores read"}


@jobs.handler("button.stores_fetch")
def _stores_fetch(ctx: jobs.Ctx) -> dict:
    from cc import fetcher, llm, stores
    if ctx.dry_run:
        return {"would": "stores fetch", "topic": ctx.input.get("topic")}
    app, topic, c = ctx.input["app"], ctx.input["topic"], db.connect()
    try:
        try:
            out = fetcher.run_topic(c, app, topic)
            stores.finish_run(c, app, "fetch", "done", f"{topic}: read {len(out['sources'])} page(s)", topic=topic, cost_usd=out["cost_usd"])
        except (fetcher.Failed, llm.Stopped, llm.CapExceeded) as e:
            stores.finish_run(c, app, "fetch", "stopped", f"{topic}: {e}", topic=topic)
        except Exception as e:  # noqa: BLE001 - a run that dies must say so
            stores.finish_run(c, app, "fetch", "stopped", config.redact(f"{topic}: {type(e).__name__}: {e}"), topic=topic)
    finally:
        c.close()
    return {"summary": f"Fetch {topic} finished"}
