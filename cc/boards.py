"""The other lanes' whiteboards: Search, App Store and CPP (docs/architecture.md, "Whiteboards for every lane").

cc/whiteboard.py draws the agents that are job steps. This module answers what is not a job step:
- a run with phases (the search loop) lights its phase agents from its own run state and event lines;
- free rules (the store suggestions) and CPP Studio's designs show what they last found, and are never "working";
- each board's own panels, its outlet (where its work leaves: a pull request, the stores, App Store pages), its status and its pauses.
Everything here reads stored tables and files only: no store, model or network is touched.
"""
import time

from cc import db

QUIET_DAYS = 7
ROWS = 6
_MEMO: dict[tuple, tuple[float, dict]] = {}
MEMO_S = 600  # the Search screen's full read takes about a second; the board reuses it until its tables move or ten minutes pass


def _memo(key: tuple, fn):
    hit = _MEMO.get(key)
    if hit and time.monotonic() - hit[0] < MEMO_S:
        return hit[1]
    for k in [k for k in _MEMO if k[:2] == key[:2]]:
        _MEMO.pop(k, None)
    v = fn()
    _MEMO[key] = (time.monotonic(), v)
    return v


def _latest(*ats):
    xs = [a for a in ats if a]
    return max(xs) if xs else None


def _phase(a: dict, now, *, running: bool, at: str | None, note: str, title: str, step: str, line: str | None = None, started: str | None = None) -> None:
    """Set a phase agent in place: working while its phase runs, done when it finished within the board's day, idle before that."""
    a["phase"] = True
    a["note"] = note
    if at:
        a["last"] = {"title": title, "mission_id": None, "step": step, "status": "done", "at": at}
    if running:
        a["working"] = [{"mission_id": None, "title": title, "state": "running", "step": step, "job_id": None, "started_at": started, "heartbeat_s": None,
                         "stalled": False, "line": {"kind": "phase", "text": line or note, "at": started}}]
        a["state"] = "working"
    elif a["state"] == "idle" and at and (db.age_s(at, now) or 1e9) < 86400:
        a["state"] = "done"
        a["done_24h"] = max(a["done_24h"], 1)


def _stat(label, value, tip=None, **more) -> dict:
    return {"label": label, "value": value, "tip": tip or f"{label}: {value}", **more}


def _row(text, meta=None, **more) -> dict:
    return {"text": text, "meta": meta, **{k: v for k, v in more.items() if v is not None}}


def _panel(pid: str, title: str, kind: str, empty: str = "", href: str | None = None, **body) -> dict:
    return {"id": pid, "title": title, "kind": kind, "empty": empty, "href": href, **body}


def _open_cards(conn, app: str, types: list[str]) -> list[dict]:
    q = ",".join("?" * len(types))
    rows = conn.execute(f"SELECT DISTINCT m.id, m.title, m.status, m.updated_at FROM mission m JOIN job j ON j.mission_id=m.id WHERE m.app=? AND j.type IN ({q})"
                        " AND m.status NOT IN ('done','failed','declined','cancelled') ORDER BY m.updated_at DESC LIMIT ?", (app, *types, ROWS)).fetchall()
    return [_row(r["title"] or r["id"], r["status"], mission_id=r["id"]) for r in rows]


# ---- the tabs' dots: is a board working, and when did it last move ----------------------------------------------------

def light(conn, app: str, board: str) -> dict:
    from cc import search, stores
    if board == "search":
        rs = search.run_state(conn, app)
        last = conn.execute("SELECT MAX(at) FROM search_event WHERE app=?", (app,)).fetchone()[0]
        return {"working": 1 if search.running(rs) else 0, "last_at": _latest(last, rs.get("finished_at"))}
    if board == "store":
        runs = [stores.run_state(conn, app, k) for k in ("refresh", "fetch")]
        return {"working": sum(1 for r in runs if r.get("state") == "running"), "last_at": _latest(*[r.get("at") for r in runs])}
    if board == "cpp":
        from cc import cpp_studio
        st = cpp_studio.public_state(app)
        return {"working": 0, "last_at": _latest(*[(h.get("at") or "")[:19] + "Z" for h in (st.get("history") or [])[:1] if h.get("at")])}
    return {"working": 0, "last_at": None}


# ---- one board's extras -----------------------------------------------------------------------------------------------

def extra(conn, app: str, board: str, agents: list[dict], now) -> dict:
    by = {a["id"]: a for a in agents}
    return {"search": _search, "store": _store, "cpp": _cpp}[board](conn, app, by, now)


def _search(conn, app: str, by: dict, now) -> dict:
    from cc import search
    rs = search.run_state(conn, app)
    run_on, step = search.running(rs), rs.get("step") if search.running(rs) else None
    st = search.status(conn, app)
    pages_at = conn.execute("SELECT MAX(fetched_at) FROM search_page WHERE app=?", (app,)).fetchone()[0]
    ev = {r["title"]: (r["at"], r["text"]) for r in conn.execute(
        "SELECT title, at, text FROM search_event WHERE app=? AND id IN (SELECT MAX(id) FROM search_event WHERE app=? GROUP BY title)", (app, app))}
    sig = (app, "search", conn.execute("SELECT MAX(id) FROM search_event WHERE app=?", (app,)).fetchone()[0], st["answers"], st["pages"], st["cards"], pages_at, rs.get("finished_at"))
    v = _memo(sig, lambda: search.view(conn, app))
    steps = {s["n"]: s for s in v.get("steps") or []}
    started = rs.get("started_at")
    _phase(by["search_pages"], now, running=step == "crawl", at=pages_at, note=f"{st['pages']} pages read", title="Our own pages", step="crawl", started=started,
           line=(ev.get("Our pages read") or (None, None))[1])
    _phase(by["search_ask"], now, running=step == "panel", at=st["last_answer"], note=f"{st['answers']} answers · {st['named']} name us", title="The AI engines", step="panel", started=started,
           line=(ev.get("Engines asked") or (None, None))[1])
    _phase(by["search_visits"], now, running=step == "console", at=None, note=(steps.get(3) or {}).get("stat", "not collected"), title="Site visits", step="console", started=started)
    _phase(by["search_gaps"], now, running=step == "gaps", at=(ev.get("Gaps found") or (None,))[0], note=(steps.get(4) or {}).get("stat", "no gaps read"), title="Gaps", step="gaps", started=started)
    _phase(by["search_winners"], now, running=step == "cited", at=(ev.get("Pages that win") or (None,))[0], note=(steps.get(5) or {}).get("stat", "none read yet"), title="The pages that win", step="cited", started=started)
    _phase(by["search_cards"], now, running=False, at=(ev.get("Card made") or (None,))[0], note=f"{st['cards']} cards made", title="Cards", step="plan")
    _phase(by["search_measure"], now, running=False, at=None, note=(steps.get(8) or {}).get("stat", "needs Search Console"), title="Search Console clicks", step="measure")
    by["search_loop"]["note"] = ("running: " + (step or "")) if run_on else f"last run {(rs.get('finished_at') or v['totals'].get('last_run') or 'never')[:10]}"
    if run_on and not by["search_loop"]["working"]:
        _phase(by["search_loop"], now, running=True, at=None, note=f"step: {step}", title="The search loop", step=step or "run", started=started)

    t = v.get("totals") or {}
    share = t.get("named_share")
    vis = v.get("visits") or {}
    inputs = [{"id": s["id"], "label": s["label"], "state": s["state"], "note": s.get("note")} for s in v.get("sources") or []]
    cards = _open_cards(conn, app, ["web.write", "web.handoff", "web.result", "aeo.panel"])
    waiting = sum(1 for c in cards if c["meta"] in ("paused", "waiting"))
    return {
        "inputs": inputs,
        "tools": ["anthropic", "google", "openai", "posthog", "github"],
        "engine_line": f"> running step {step}" if run_on else (f"> {t.get('questions', 0)} questions watched · last run {(t.get('last_run') or 'never')[:10]}"),
        "context": [
            {"title": "Questions", "items": [_stat("questions", t.get("questions", 0)), _stat("answers", t.get("answers", 0)),
                                            _stat("name us", f"{round(share * 100)}%" if share is not None else "—", "Share of stored answers that name us")], "href": "/search"},
            {"title": "Our site", "items": [_stat("pages read", t.get("pages", 0)), _stat("cited domains", t.get("cited_domains", 0))], "href": "/search"},
            {"title": "Visits · 28 days", "items": [_stat(k, vis.get(k) or 0, f"{vis.get(k) or 0} visits from {k} in 28 days") for k in ("search", "ai", "social", "direct")], "href": "/search"},
        ],
        "outlet": {"title": "Hand off · pull request", "lines": [
            _row("Approved pages become a page entry and a handoff brief", "you merge; nothing goes live from here"),
            _row(f"{waiting} card{'s wait' if waiting != 1 else ' waits'} for your yes", None, href="/queue")]},
        "status": {"cmd": "$ cc search status", "rows": [
            _stat("questions · answers", f"{t.get('questions', 0)} · {t.get('answers', 0)}"), _stat("answers that name us", f"{st['named']} of {st['answers']}"),
            _stat("pages read", t.get("pages", 0)), _stat("cards made", st["cards"]),
            _stat("last run", (t.get("last_run") or "never")[:16].replace("T", " "))]},
        "pauses": [
            {"text": "You haven't said yes to a card", "on": waiting > 0, "small": f"{waiting} waiting"},
            {"text": "An engine key is missing or off", "on": any(s["state"] in ("locked", "off") for s in inputs), "small": f"{sum(1 for s in inputs if s['state'] in ('locked', 'off'))} off"},
            {"text": "The run's spend cap", "on": bool(rs.get("note") and "cap" in (rs.get("note") or "")), "small": f"${(v.get('run') or {}).get('max_usd', 0):.2f} a run"},
            {"text": "The stop switch", "on": db.get_setting(conn, "stop") == "1", "small": "on" if db.get_setting(conn, "stop") == "1" else "off"}],
        "actions": [{"op": "search_run", "label": "Run the search loop", "cost": f"up to ${(v.get('run') or {}).get('max_usd', 0):.2f}, inside the monthly cap"}],
        "link": {"href": "/search", "label": "Open Search"},
        "rails": {
            "left": [
                _panel("trace", "Loop trace", "log", "Lines appear as the loop runs.", "/search", lines=[{"at": r["at"], "title": r["title"], "text": r["text"]} for r in (v.get("trace") or [])[:8]]),
                _panel("asked", "Questions asked", "rows", "No questions yet.", "/search", rows=[
                    _row(q["text"], q.get("verdict"), state="ok" if q.get("verdict") == "named" else "warn" if q.get("verdict") == "absent" else None) for q in (v.get("questions") or [])[:ROWS]]),
            ],
            "right": [
                _panel("engines", "Engines", "rows", "", "/search", rows=[_row(s["label"], s["state"], state="ok" if s["state"] == "live" else "warn" if s["state"] == "locked" else None) for s in inputs]),
                _panel("cited", "Who gets cited", "rows", "No answers stored yet.", "/search", rows=[
                    _row(d["domain"], f"{d['answers']} answers · {d['kind']}", url=(d.get("examples") or [None])[0]) for d in (v.get("domains") or [])[:ROWS]]),
                _panel("cards", "Search cards", "rows", "No search cards open.", "/queue", rows=cards),
            ],
        },
    }


def _store(conn, app: str, by: dict, now) -> dict:
    from cc import aso_brain, stores
    v = stores.view(conn, app)
    runs = v.get("run") or {}
    ref, fet = runs.get("refresh") or {}, runs.get("fetch") or {}
    srcs = v.get("sources") or []
    ok = sum(1 for s in srcs if s["state"] == "ok")
    _phase(by["aso_read"], now, running=ref.get("state") == "running", at=ref.get("at"), note=f"{ok} of {len(srcs)} reads ok", title="Both stores", step="refresh", started=ref.get("at"))
    _phase(by["aso_fetch"], now, running=fet.get("state") == "running", at=fet.get("at"), note=fet.get("note") or "no fact fetched", title=f"Fact: {fet.get('topic') or '—'}", step="fetch", started=fet.get("at"))
    sug = aso_brain.suggestions(conn, app)
    items = sug.get("suggestions") or []
    _phase(by["aso_rules"], now, running=False, at=sug.get("refreshed_at"), note=f"{len(items)} suggestions open", title="Free rules", step="rules")

    ios, android = v.get("ios") or {}, v.get("android") or {}
    ranks = [r for r in ios.get("ranks") or [] if r.get("keyword")]
    top10 = sum(1 for r in ranks if r.get("position") and r["position"] <= 10)
    mid = sum(1 for r in ranks if r.get("position") and 10 < r["position"] <= 50)
    f = ios.get("funnel") or {}
    si, sa = ios.get("summary") or {}, android.get("summary") or {}
    cards = _open_cards(conn, app, ["aso.ask", "aso.cards", "aso.write", "aso.check", "store.push", "store.handoff", "aso.measure", "aso.result"])
    waiting = sum(1 for c in cards if c["meta"] in ("paused", "waiting"))
    missing = [s for s in srcs if s["state"] not in ("ok",)]
    pct = lambda x: f"{x * 100:.1f}%" if isinstance(x, (int, float)) else "—"  # noqa: E731
    return {
        "inputs": [{"id": s["id"], "label": s["id"].replace("_", " "), "state": "live" if s["state"] == "ok" else "locked" if s["state"] == "missing" else s["state"], "note": s.get("reason") or s.get("what")} for s in srcs],
        "tools": ["apple", "google", "anthropic"],
        "engine_line": "> refreshing the stores" if ref.get("state") == "running" else f"> last read {(ref.get('at') or 'never')[:16].replace('T', ' ')}",
        "context": [
            {"title": "App Store", "items": [_stat("rating", si.get("rating") if si.get("rating") is not None else "—"), _stat("ratings", si.get("rating_count") or 0), _stat("live", si.get("live_version") or "—")], "href": "/search#stores"},
            {"title": "Google Play", "items": [_stat("rating", sa.get("rating") if sa.get("rating") is not None else "—"), _stat("installs", sa.get("installs_band") or "—")], "href": "/search#stores"},
            {"title": f"Funnel · {f.get('days', 28)} days", "items": [_stat("impressions", int(f.get("impressions") or 0)), _stat("page views", int(f.get("page_views") or 0)),
                                                                     _stat("downloads", int(f.get("downloads") or 0)), _stat("conversion", pct(f.get("conversion")))], "href": "/search#stores"},
        ],
        "outlet": {"title": "Push · both stores", "lines": [
            _row(f"App Store {si.get('live_version') or '—'} live", "an editable version takes the push" if si.get("editable_version") else "no editable version: pushes wait"),
            _row(f"{waiting} listing card{'s wait' if waiting != 1 else ' waits'} for your yes", None, href="/queue")]},
        "status": {"cmd": "$ cc stores status", "rows": [
            _stat("store reads ok", f"{ok} of {len(srcs)}"), _stat("keywords 1-10 · 11-50", f"{top10} · {mid}"), _stat("suggestions open", len(items)),
            _stat("tap rate · conversion", f"{pct(f.get('tap_rate'))} · {pct(f.get('conversion'))}"), _stat("last read", (ref.get("at") or "never")[:16].replace("T", " "))]},
        "pauses": [
            {"text": "You haven't said yes to a card", "on": waiting > 0, "small": f"{waiting} waiting"},
            {"text": "A store read is missing a key", "on": bool(missing), "small": f"{len(missing)} missing"},
            {"text": "No editable App Store version", "on": not si.get("editable_version"), "small": si.get("live_version") or "—"},
            {"text": "The stop switch", "on": db.get_setting(conn, "stop") == "1", "small": "on" if db.get_setting(conn, "stop") == "1" else "off"}],
        "actions": [{"op": "stores_refresh", "label": "Refresh the stores", "cost": "free: no model, no spend"}],
        "link": {"href": "/search#stores", "label": "Open Stores"},
        "rails": {
            "left": [
                _panel("reads", "Store reads", "rows", "", "/search#stores", rows=[_row(s["id"].replace("_", " "), s["state"] if s["state"] == "ok" else (s.get("reason") or s["state"])[:60],
                                                                                         state="ok" if s["state"] == "ok" else "warn") for s in srcs]),
                _panel("ranks", "Keyword ranks", "rows", "No ranks read yet.", "/search#stores", rows=[
                    _row(r["keyword"], f"{r['country'].upper()} {r['position'] or '—'}" + (f" (was {r['previous']})" if r.get("previous") else ""),
                         state="ok" if r.get("position") and r["position"] <= 10 else None) for r in sorted(ranks, key=lambda r: (r.get("position") or 999))[:ROWS]]),
            ],
            "right": [
                _panel("sugg", "Suggestions", "rows", "No suggestions open.", "/search#stores", rows=[_row(s["title"], s.get("impact"), state="warn" if s.get("impact") == "high" else None) for s in items[:ROWS]]),
                _panel("funnel", "Funnel", "stats", "", "/search#stores", items=[_stat("impressions", int(f.get("impressions") or 0)), _stat("page views", int(f.get("page_views") or 0)),
                                                                                 _stat("downloads", int(f.get("downloads") or 0)), _stat("tap rate", pct(f.get("tap_rate")))]),
                _panel("cards", "Store cards", "rows", "No store cards open.", "/queue", rows=cards),
            ],
        },
    }


def _cpp(conn, app: str, by: dict, now) -> dict:
    from cc import cpp_publish, cpp_studio, pages
    st = cpp_studio.public_state(app)
    reviews = list((st.get("reviews") or {}).values())
    count = {k: sum(1 for r in reviews if r.get("status") == k) for k in ("unreviewed", "changes-requested", "design-approved")}
    hist = st.get("history") or []
    last_at = (hist[0].get("at") or "")[:19] + "Z" if hist and hist[0].get("at") else None
    _phase(by["cpp_design"], now, running=False, at=last_at, note=f"{len(st.get('versions') or [])} versions · {count['design-approved']} approved", title="CPP Studio designs", step="design")
    screen = cpp_publish.screen(conn, app)
    plan, last = screen.get("plan") or {}, screen.get("last")
    diag = pages.diagnose(conn, app)
    live = list((diag.get("pages") or {}).values())
    if not by["cpp_diagnose"]["last"] and live:
        by["cpp_diagnose"]["note"] = f"{len(live)} pages read"
    studio = "/search?view=cpp&device=iphone#stores"
    cards = _open_cards(conn, app, ["pages.record", "pages.brief", "pages.build", "pages.check", "pages.submit", "pages.measure", "pages.result", "cpp.publish_brief", "cpp.publish_readback"])
    waiting = sum(1 for c in cards if c["meta"] in ("paused", "waiting"))
    views = sum(int(p.get("page_views") or 0) for p in live)
    return {
        "inputs": [{"id": "studio", "label": "CPP Studio", "state": "live" if st.get("ready") else "locked", "note": st.get("message") or st.get("status")},
                   {"id": "asc", "label": "App Store Connect", "state": "live" if live else "idle", "note": f"{len(live)} pages read" if live else "no pages read"},
                   {"id": "ads", "label": "Apple Ads", "state": "live" if any(p.get("ad_groups") for p in live) else "idle", "note": "ad groups per page"}],
        "tools": ["apple", "anthropic"],
        "engine_line": f"> {len(plan.get('pages') or [])} pages ready to publish" if plan.get("pages") else "> nothing to publish",
        "context": [
            {"title": "Designs", "items": [_stat("approved", count["design-approved"]), _stat("changes", count["changes-requested"]), _stat("not reviewed", count["unreviewed"])], "href": studio},
            {"title": "On the store", "items": [_stat("pages", len(live)), _stat("page views", views, f"{views} page views in {diag.get('days', 28)} days")], "href": "/search#stores"},
            {"title": "Studio", "items": [_stat("versions", len(st.get("versions") or [])), _stat("families", len(st.get("families") or []))], "href": studio},
        ],
        "outlet": {"title": "Publish · App Store", "lines": [
            _row(f"{len(plan.get('pages') or [])} page{'s' if len(plan.get('pages') or []) != 1 else ''} in the publish plan", "nothing is submitted for App Review: a separate yes"),
            _row(f"Last publish card: {last['status']}" if last else "No publish card yet", (last or {}).get("created_at", "")[:10] or None, mission_id=(last or {}).get("id"))]},
        "status": {"cmd": "$ cc cpp status", "rows": [
            _stat("designs approved", f"{count['design-approved']} of {len(reviews)}"), _stat("pages on the store", len(live)), _stat("in the publish plan", len(plan.get("pages") or [])),
            _stat("page views", views), _stat("publish eligible", "yes" if st.get("publish_eligible") else "concepts only")]},
        "pauses": [
            {"text": "You haven't said yes to a card", "on": waiting > 0, "small": f"{waiting} waiting"},
            {"text": "Designs are concepts only", "on": not st.get("publish_eligible"), "small": "native pending" if not st.get("publish_eligible") else "ok"},
            {"text": "A design waits for review", "on": count["unreviewed"] > 0, "small": f"{count['unreviewed']} unreviewed"},
            {"text": "The stop switch", "on": db.get_setting(conn, "stop") == "1", "small": "on" if db.get_setting(conn, "stop") == "1" else "off"}],
        "actions": [],
        "link": {"href": studio, "label": "Open CPP Studio"},
        "rails": {
            "left": [
                _panel("pages", "Pages on the store", "rows", "No pages read yet.", "/search#stores", rows=[
                    _row(p["name"], f"{p.get('state', '').lower()} · v{p.get('version', '?')} · {int(p.get('page_views') or 0)} views") for p in live[:ROWS]]),
                _panel("history", "Design history", "log", "No design changes yet.", studio, lines=[
                    {"at": (h.get("at") or "")[:19] + "Z", "title": h.get("kind", "").replace("_", " "), "text": (h.get("detail") or {}).get("summary") or h.get("family") or ""} for h in hist[:8]]),
            ],
            "right": [
                _panel("plan", "Publish plan", "rows", "Nothing to publish.", studio, rows=[
                    _row(p["name"], f"{p['action']} · {p['design']['label']} · {p['design']['review'].replace('-', ' ')}", state="ok" if p["design"]["review"] == "design-approved" else "warn")
                    for p in (plan.get("pages") or [])[:ROWS]]),
                _panel("reviews", "Designs by review", "stats", "", studio, items=[_stat("approved", count["design-approved"]), _stat("changes asked", count["changes-requested"]),
                                                                                     _stat("not reviewed", count["unreviewed"])]),
                _panel("cards", "CPP cards", "rows", "No CPP cards open.", "/queue", rows=cards),
            ],
        },
    }


def fingerprint(conn, app: str) -> tuple:
    """What moves the other boards and is not a job, a ledger line or a card: search events, store run states, suggestions, the Studio's library."""
    from cc import cpp_studio
    one = lambda sql, *a: tuple(conn.execute(sql, a).fetchone())  # noqa: E731
    try:
        lib = cpp_studio.public_state(app).get("built_at")
    except Exception:  # noqa: BLE001 - a missing library must not stop the stream
        lib = None
    return (one("SELECT MAX(id) FROM search_event WHERE app=?", app), one("SELECT COUNT(*), MAX(fetched_at) FROM search_page WHERE app=?", app),
            one("SELECT COUNT(*) FROM search_answer WHERE app=?", app), one("SELECT MAX(value) FROM setting WHERE key LIKE ?", f"stores.run.%.{app}"),
            one("SELECT MAX(value) FROM setting WHERE key='search.run'"), one("SELECT COUNT(*), MAX(at) FROM aso_suggestion WHERE app=?", app), lib)

