"""The engine's local HTTP API: the read routes under /api/v1 and the write endpoints. Every request must come from the configured local host; every POST also
needs the secret token (data/web.token) and a matching Origin if the browser sent one. The request bodies are in cc/web_models.py."""
import hmac
import json
import os
import re
import secrets
from datetime import timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import ValidationError

from cc import ai_usage, money, pricing, api, appspec, aso_brain, aso_lane, brain, coding_findings, config, connections, cpp_publish, cpp_studio, db, editing, fetcher, inbox, ledger, llm, market, missions, mix, outreach, pages, product, registry, restart, scale, schedule, search, sources, stores, studio
from cc import templates as templates_mod
from cc import tplset
from cc.web_models import (MarketMake, KeySave, 
    BlockDraft, BlockSave, BlockUpgrade, BriefChange, FlowRun, FlowTest, PromptSave, RecipeArchive, RecipeSave, TemplateSwitch, UnitAsk, WorkspaceImport, WorkspaceRevert, WorkspaceSave, UnitName, UnitTry,
    AppOnly, AppScaffold, BOOK_SLUG, CHANNEL, Command,
    Decision, DecisionRoute, EditingComment, EditingGap, EditingRule, FindingReport,
    FindingRetry, MarkShipped, MarketDecide, MarketRun, MarketWrite, Mix,
    OutreachBrief, OutreachOutcome, OutreachPlaybook, PART_IDS, Pin, PlanChange, PrefsChange,
    ProductQuickFix, ProductionAcceptance, ProviderBudget, RaiseLimit, Reason, ReviewEvidence,
    ScheduleChange, SearchCard, SearchMention, SearchRun, StoresFetch, StoresMore,
    StoresRun, StudioPropose, TemplateChange, CppRefresh, CppPublish, CppReview, CppCurrent,
)

try:
    from cc import ads
except ImportError:  # the ads lane is optional
    ads = None

MODEL_ERRORS = (llm.CapExceeded, llm.Stopped, llm.PromptUnavailable, llm.Refused, llm.Truncated, RuntimeError, ValueError)
LLM_REASONS = {llm.CapExceeded: "The monthly model budget is used up, so no {task} was made.", llm.Stopped: "The stop switch is on, so no {task} was made.",
               llm.PromptUnavailable: "The prompt could not be loaded, so no {task} was made."}




































































































# ---- formatting (registered as template filters) --------------------------------------------------------------





























# ---- data for the pages ----------------------------------------------------------------------------------------









def products() -> dict[str, dict]:
    """The apps. config.apps() also returns the helper files beside them (demo.pages.yaml); an app id has no dot."""
    return {k: v for k, v in config.apps().items() if "." not in k}


























































def tweak_changes(card: dict, body: dict) -> dict:
    """The owner's friendly fields (per_day, channels, buy_max) turned into card fields; raw card fields pass through."""
    from cc.missions import Card
    ch = {k: v for k, v in body.items() if k in Card.model_fields}
    pubs = card.get("publishes", [])
    if "channels" in body or "per_day" in body:
        names = body.get("channels", [p["channel"] for p in pubs])
        names = [n.strip() for n in (names.split(",") if isinstance(names, str) else names) if str(n).strip()]
        ch["publishes"] = [{"channel": n, "count": int(body.get("per_day") or (pubs[0]["count"] if pubs else 1))} for n in names]
    if "buy_max" in body:
        if len(body["buy_max"]) != len(card.get("buys", [])):
            raise ValueError("one maximum is needed for each purchase")
        ch["buys"] = [{**b, "max_usd": float(x)} for b, x in zip(card["buys"], body["buy_max"])]
    return ch






def load_token(path: Path) -> str:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32))
    return path.read_text().strip()


def create_app() -> FastAPI:
    cfg = config.cfg()
    allowed_hosts = {f"127.0.0.1:{cfg['port']}", f"localhost:{cfg['port']}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}
    token = load_token(config.db_path().parent / "web.token")
    with db.connect() as conn:
        db.init_db(conn)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    registry.load()

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # Also blocks DNS-rebinding reads: a page served under another hostname never sees the token.
        host = request.headers.get("host")
        if host not in allowed_hosts:
            return JSONResponse({"error": "bad host"}, status_code=403)
        ledger.ACTOR.set(re.sub(r"[^a-zA-Z0-9_.:@-]", "", request.headers.get("x-cc-actor", ""))[:40] or "unattributed")
        return await call_next(request)

    def get_conn():
        conn = db.connect()
        try:
            yield conn
        finally:
            conn.close()

    def guard(request: Request) -> None:
        origin = request.headers.get("origin")
        if origin is not None and origin not in allowed_origins:
            raise HTTPException(403, "bad origin")
        if not hmac.compare_digest(request.headers.get("x-cc-token", "").encode(), token.encode()):
            raise HTTPException(403, "bad token")

    def known_app(app_id: str) -> dict:
        """The yaml plus the registry row. A file with no row yet still counts, so a request before seed does not 404 Demo."""
        from cc import identity
        spec = products().get(app_id)
        with db.connect() as look:
            found = identity.row(look, app_id)
        if found is None and spec is None:
            raise HTTPException(404, "no such app")
        found = found or {"user_id": identity.USER_ID, "kind": identity.kind_of_spec(spec), "name": (spec or {}).get("name", app_id)}
        return {**(spec or {}), "user_id": found["user_id"], "kind": found["kind"], "name": found.get("name") or (spec or {}).get("name", app_id)}

    def quiet(app_id: str, conn, fn):
        """Store-only screens. An outreach app, or a store app with no file yet, gets an empty payload instead of an error."""
        from cc import identity
        if identity.kind(conn, app_id) == "outreach":
            return {"app": app_id, "kind": "outreach", "ready": False}
        try:
            return fn()
        except FileNotFoundError:
            return {"app": app_id, "ready": False}

    def move(fn, *args, missing: str = "no such mission"):
        try:
            return fn(*args)
        except KeyError:
            raise HTTPException(404, missing)
        except ValidationError as e:
            raise HTTPException(422, "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()))
        except ValueError as e:
            raise HTTPException(409, str(e))

    def v1_app(app_id: str | None = Query(None, alias="app")) -> str:
        """The `app` query value; the first app when it is left out."""
        app_id = app_id or next(iter(products()), "")
        known_app(app_id)
        return app_id

    @app.get("/api/v1/status")
    def v1_status(conn=Depends(get_conn)):
        return api.status(conn)

    @app.get("/api/v2/lanes")
    def v2_lanes(app_id=Depends(v1_app)):
        from cc.engine.store import current
        from cc.engine.views import lanes
        return lanes(current(), app_id)

    @app.get("/api/v2/sources")
    def v2_sources(app_id=Depends(v1_app), conn=Depends(get_conn)):
        from cc import read_sources
        return read_sources.view(conn, app_id)

    @app.get("/api/v2/queue")
    def v2_queue(app_id=Depends(v1_app)):
        from cc.engine.store import current
        from cc.engine.views import queue
        return queue(current(), app_id)

    @app.get("/api/v2/runs/{run_id}")
    def v2_run(run_id: str):
        from cc.engine.store import current
        from cc.engine.views import run_page
        page = run_page(current(), run_id)
        if page is None:
            raise HTTPException(404, "no such run")
        return page

    @app.get("/api/v2/improve")
    def v2_improve(app_id=Depends(v1_app)):
        from cc.engine.store import current
        from cc.engine.views import improve
        return improve(current(), app_id)

    @app.get("/api/v2/system")
    def v2_system():
        from cc.engine.store import current
        from cc.engine.views import system
        return system(current())

    @app.get("/api/v1/flow")
    def v1_flow(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return api.flow(conn, app_id)

    @app.get("/api/v1/queue")
    def v1_queue(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return api.queue(conn, app_id)

    @app.get("/api/v1/history")
    def mission_history(app_id=Depends(v1_app), q: str = Query("", max_length=160), offset: int = Query(0, ge=0), conn=Depends(get_conn)):
        # The board is deliberately bounded. The archive includes ideas, declined work and imported records.
        title = "COALESCE(json_extract(d.intake,'$.title'), m.title)"
        where = (" FROM mission m LEFT JOIN mission_display d ON d.mission_id=m.id AND d.app=m.app AND d.card_sig=m.card_sig"
                 f" WHERE m.app=? AND (instr(lower({title}),lower(?)) OR instr(lower(m.id),lower(?)) OR instr(lower(m.status),lower(?)))")
        args = (app_id, q.strip(), q.strip(), q.strip())
        total = conn.execute("SELECT COUNT(*)" + where, args).fetchone()[0]
        rows = conn.execute(f"SELECT m.id,{title} AS title,m.lane,m.status,m.template,m.updated_at,m.verdict" + where + " ORDER BY updated_at DESC,id LIMIT 25 OFFSET ?", (*args, offset))
        return {"total": total, "items": [dict(r) for r in rows]}

    def scoped_mission(conn, mission_id: str, app_id: str):
        if not conn.execute("SELECT 1 FROM mission WHERE id=? AND app=?", (mission_id, app_id)).fetchone():
            raise HTTPException(404, "No such task in this workspace")

    @app.get("/api/v1/decision-work/{mission_id}")
    def decision_preview(mission_id: str, app_id=Depends(v1_app), template: str | None = None, include_repair: bool = False, conn=Depends(get_conn)):
        from cc import decision_work
        scoped_mission(conn, mission_id, app_id)
        result = move(decision_work.preview, conn, mission_id, template, include_repair)
        if result["plan"] and not result.get("tracking_id"):
            from cc import preflight
            result["preflight"] = preflight.check(conn, result["plan"], app_id)
        return result

    @app.post("/api/missions/{mission_id}/decision-work", dependencies=[Depends(guard)])
    def run_decision(mission_id: str, body: DecisionRoute, conn=Depends(get_conn)):
        from cc import decision_work
        scoped_mission(conn, mission_id, body.app)
        result = move(decision_work.approve_route, conn, mission_id, body.template_id, body.source_signature, body.plan_signature, body.include_repair)
        return {"ok": True, **result, "tracking_id": result["id"]}

    @app.post("/api/missions/{mission_id}/review-evidence", dependencies=[Depends(guard)])
    def submit_evidence(mission_id: str, body: ReviewEvidence, conn=Depends(get_conn)):
        from cc import decision_work
        scoped_mission(conn, mission_id, body.app)
        from cc import lanes
        reason=conn.execute("SELECT pause_reason FROM mission WHERE id=?", (mission_id,)).fetchone()[0]
        handler = lanes.record_web_delivery if reason == lanes.WEB_RECEIPT else decision_work.record_review
        return {"ok": True, **move(handler, conn, mission_id, body.summary, body.reference)}

    @app.get("/api/v1/runs/{mission_id}")
    def v1_runs(mission_id: str, after: int = 0, app: str | None = None, conn=Depends(get_conn)):
        if app and not conn.execute("SELECT 1 FROM mission WHERE app=? AND id=?", (app, mission_id)).fetchone():
            raise HTTPException(404, "no such mission")
        out = api.runs(conn, mission_id, after)
        if out is None:
            raise HTTPException(404, "no such mission")
        return out

    @app.get("/api/v1/runs/{mission_id}/workflow")
    def v1_workflow_history(mission_id: str, app: str, before: int | None = None, conn=Depends(get_conn)):
        from cc import workflow
        scoped_mission(conn,mission_id,app)
        return workflow.history_page(conn,app,mission_id,before)

    @app.get("/api/v1/learn/{mission_id}")
    def v1_learn(mission_id: str, conn=Depends(get_conn)):
        out = api.learn(conn, mission_id)
        if out is None:
            raise HTTPException(404, "no such mission")
        return out

    @app.get("/api/v1/prompts")
    def prompt_index(app_id=Depends(v1_app), conn=Depends(get_conn)):
        from cc import prompt_catalog
        return {"app": app_id, "items": prompt_catalog.listing(conn, app_id), "console": config.cfg().get("langfuse_ui_url")}

    @app.get("/api/v1/prompts/preview")
    def prompt_preview(name: str, app_id=Depends(v1_app), conn=Depends(get_conn)):
        from cc import prompt_catalog
        try:
            return prompt_catalog.inspect(conn, app_id, name)
        except KeyError:
            raise HTTPException(404, "No such prompt in this workspace")
        except llm.PromptUnavailable:
            raise HTTPException(503, "No copy available from Langfuse or the local stores")

    @app.get("/api/v1/prompts/uses")
    def prompt_uses(before: int | None = None, app_id=Depends(v1_app), conn=Depends(get_conn)):
        from cc import prompt_log
        return prompt_log.recent(conn, app_id, limit=26, before=before)

    @app.get("/api/v1/prompts/uses/{use_id}")
    def prompt_snapshot(use_id: int, app_id=Depends(v1_app), conn=Depends(get_conn)):
        from cc import prompt_log
        row = prompt_log.snapshot(conn, app_id, use_id)
        if row is None:
            raise HTTPException(404, "No such call in this workspace")
        return row

    @app.get("/api/v1/workspaces")
    def v1_workspaces(conn=Depends(get_conn)):
        """Every workspace, and for each of its documents whether it is saved in the database (and its version) or still only a seed file."""
        from cc import workspaces
        return {"workspaces": workspaces.listing(conn), "parts": list(workspaces.PARTS), "sections": workspaces.SECTIONS}

    @app.get("/api/v1/workspaces/{ws}/{part}")
    def v1_workspace_doc(ws: str, part: str, conn=Depends(get_conn)):
        from cc import workspaces
        found = move(workspaces.doc, conn, ws, part, missing="This workspace has no such settings")
        return {**found, "history": workspaces.history(conn, ws, part)}

    @app.get("/api/v1/workspaces/{ws}/{part}/{version}")
    def v1_workspace_version(ws: str, part: str, version: int, conn=Depends(get_conn)):
        from cc import workspaces
        return {"app": ws, "part": part, "version": version, "body": move(workspaces.version, conn, ws, part, version, missing="No such version")}

    @app.post("/api/workspaces/import", dependencies=[Depends(guard)])
    def workspace_import(body: WorkspaceImport, conn=Depends(get_conn)):
        """Copy seed files (apps/*.yaml) into the database where a part has no saved version yet. A saved part is never overwritten."""
        from cc import workspaces
        return {"ok": True, "imported": move(workspaces.import_files, conn, body.app)}

    @app.post("/api/workspaces/{ws}/{part}", dependencies=[Depends(guard)])
    def workspace_save(ws: str, part: str, body: WorkspaceSave, conn=Depends(get_conn)):
        from cc import workspaces
        return {"ok": True, "doc": move(workspaces.save, conn, ws, part, body.body, body.note, body.base, missing="Save the workspace's main settings first")}

    @app.post("/api/workspaces/{ws}/{part}/revert", dependencies=[Depends(guard)])
    def workspace_revert(ws: str, part: str, body: WorkspaceRevert, conn=Depends(get_conn)):
        from cc import workspaces
        return {"ok": True, "doc": move(workspaces.revert, conn, ws, part, body.version, missing="No such version")}

    @app.get("/api/v1/templates")
    def v1_templates(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return api.templates_view(conn, app_id)

    @app.get("/api/v1/connections")
    def v1_connections(conn=Depends(get_conn)):
        return api.connections_view(conn)

    @app.get("/api/v1/ideas")
    def v1_ideas(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return api.ideas_view(conn, app_id)

    @app.get("/api/v1/product")
    def v1_product(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return quiet(app_id, conn, lambda: api.product_view(conn, app_id))

    @app.get("/api/v1/posts")
    def v1_posts(app_id=Depends(v1_app), weeks: int | None = Query(None, ge=1, le=520), channel: str | None = None, conn=Depends(get_conn)):
        return api.posts(conn, app_id, weeks, channel)

    @app.get("/api/v1/parts")
    def v1_parts(app_id=Depends(v1_app), kind: str | None = Query(None, pattern="^(opening|story|ending)$"), book: str | None = Query(None, pattern=r"^\d{3}$"),
                 channel: str | None = Query(None, pattern="^[a-z0-9_]{1,20}$"), conn=Depends(get_conn)):
        return quiet(app_id, conn, lambda: api.parts_view(conn, app_id, kind, book, channel))

    @app.get("/api/v1/market")
    def v1_market(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return quiet(app_id, conn, lambda: api.market_view(conn, app_id))

    @app.get("/api/v1/market/lanes")
    def v1_market_lanes(app_id=Depends(v1_app), conn=Depends(get_conn)):
        from cc import market_lanes
        return quiet(app_id, conn, lambda: market_lanes.view(conn, app_id))

    @app.get("/api/v1/search")
    def v1_search(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return quiet(app_id, conn, lambda: search.view(conn, app_id))

    @app.get("/api/v1/stores")
    def v1_stores(app_id=Depends(v1_app), conn=Depends(get_conn)):
        """Answers from the snapshot table alone: no store, no model and no network is touched on a request."""
        return quiet(app_id, conn, lambda: {**stores.view(conn, app_id), "agent": fetcher.quote(conn)})

    @app.get("/api/v1/stores/suggestions")
    def v1_stores_suggestions(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return quiet(app_id, conn, lambda: aso_brain.suggestions(conn, app_id))

    def cpp_scope(app_id: str) -> str:
        known_app(app_id)
        if app_id != cpp_studio.studio_app():
            raise HTTPException(404, "CPP Studio is only Demo's design library.")
        return app_id

    def cpp_library():
        library = cpp_studio.serving()
        if library is None:
            raise HTTPException(404, "The design library has not been imported on this machine yet.")
        return library

    @app.get("/api/v1/cpp/publish")
    def v1_cpp_publish(app_id: str = Query(..., alias="app"), conn=Depends(get_conn)):
        """What Publish would send (code only, from the saved store read) and the newest publish card with its per-page results."""
        known_app(app_id)
        return cpp_publish.screen(conn, app_id)

    @app.get("/api/v1/cpp/state")
    def v1_cpp_state(app_id: str = Query(..., alias="app")):
        """Local design library only. No store credentials and no store or model call."""
        known_app(app_id)
        return cpp_studio.public_state(app_id)

    def cpp_file(path: Path, media: str, filename: str, *, download: bool, cache: str):
        disposition = "attachment" if download else "inline"
        return FileResponse(path, media_type=media, headers={
            "Cache-Control": cache, "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'{disposition}; filename="{filename}"',
        })

    @app.get("/api/v1/cpp/asset/{ident}")
    def v1_cpp_asset(ident: str, app_id: str = Query(..., alias="app"), download: int = Query(0)):
        cpp_scope(app_id)
        try:
            path, info = cpp_library().asset_path(ident)
        except ValueError:
            raise HTTPException(404, "Unknown image")
        media = "image/png" if info["ext"] == ".png" else "image/jpeg"
        return cpp_file(path, media, cpp_studio.attachment_name(info), download=download == 1, cache="private, max-age=31536000, immutable")

    @app.get("/api/v1/cpp/mascot/{pose}.png")
    def v1_cpp_mascot(pose: str, app_id: str = Query(..., alias="app")):
        cpp_scope(app_id)
        try:
            path, item = cpp_library().mascot_file(pose)
        except ValueError:
            raise HTTPException(404, "Unknown mascot")
        return cpp_file(path, "image/png", f"demo-mascot-{item['pose']}.png", download=True, cache="private, max-age=31536000, immutable")

    @app.get("/api/v1/cpp/mascots.zip")
    def v1_cpp_mascots(app_id: str = Query(..., alias="app")):
        cpp_scope(app_id)
        try:
            payload = cpp_library().mascot_zip()
        except ValueError:
            raise HTTPException(404, "Mascot library not registered")
        return Response(payload, media_type="application/zip", headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Content-Disposition": 'attachment; filename="demo-mascot-library.zip"',
        })

    @app.get("/api/v1/editing")
    def v1_editing(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return quiet(app_id, conn, lambda: editing.view(conn, app_id))

    @app.get("/api/v1/poster/{book}")
    def v1_poster(book: str, app_id=Depends(v1_app)):
        path = editing.poster_file(app_id, book)
        if path is None:
            raise HTTPException(404, "no poster")
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

    def _frames(asset_id: str, conn):
        src = editing.local_reel(conn, asset_id)
        if src is None:
            return []
        dest = config.db_path().parent / "shots" / asset_id
        return editing.shot_strip(src, dest)

    @app.get("/api/v1/shots/{asset_id}")
    def v1_shots(asset_id: str, conn=Depends(get_conn)):
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", asset_id):
            raise HTTPException(404, "no such reel")
        return {"shots": list(range(1, len(_frames(asset_id, conn)) + 1))}

    @app.get("/api/v1/shots/{asset_id}/{n}")
    def v1_shot(asset_id: str, n: int, conn=Depends(get_conn)):
        frames = _frames(asset_id, conn)
        if n < 1 or n > len(frames):
            raise HTTPException(404, "no such frame")
        return FileResponse(frames[n - 1], media_type="image/png")

    @app.get("/api/v1/patterns")
    def v1_patterns(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return quiet(app_id, conn, lambda: api.patterns_view(conn, app_id))

    @app.get("/api/v1/studio")
    def v1_studio(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return quiet(app_id, conn, lambda: api.studio_view(conn, app_id))

    @app.get("/api/v1/board")
    def v1_board(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return quiet(app_id, conn, lambda: api.board(conn, app_id))

    @app.get("/api/v1/whiteboard")
    def v1_whiteboard(app_id=Depends(v1_app), board: str = Query("posting", max_length=20), conn=Depends(get_conn)):
        """One lane's board: posting (the default), search, store or cpp. A board this workspace does not have is 404."""
        from cc import whiteboard
        page = whiteboard.view(conn, app_id, board=board)
        if page is None:
            raise HTTPException(404, "No such board in this workspace.")
        return page

    @app.get("/api/v1/whiteboard/card/{mission_id}")
    def v1_whiteboard_card(mission_id: str, app_id=Depends(v1_app), conn=Depends(get_conn)):
        from cc import whiteboard
        page = whiteboard.card_view(conn, app_id, mission_id)
        if page is None:
            raise HTTPException(404, "No such task in this workspace")
        return page

    @app.get("/api/v1/whiteboard/day/{day}")
    def v1_whiteboard_day(day: str, app_id=Depends(v1_app), conn=Depends(get_conn)):
        import re
        from cc import whiteboard
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                raise ValueError(day)
            return whiteboard.day_view(conn, app_id, day)
        except ValueError:
            raise HTTPException(422, "Not a calendar day") from None

    @app.get("/api/v1/whiteboard/part/{kind}")
    def v1_whiteboard_part(kind: str, app_id=Depends(v1_app), key: str | None = Query(None, max_length=40), conn=Depends(get_conn)):
        """One part of the board for its detail panel (engine, market, spend, provider, channel, memory, reels, lane, …)."""
        from cc import whiteboard
        try:
            page = whiteboard.part_view(conn, app_id, kind, key)
        except ValueError:
            raise HTTPException(422, "Not a key this part has") from None
        if page is None:
            raise HTTPException(404, "No such part on the board")
        return page

    @app.get("/api/v1/whiteboard/source/{slug}")
    def v1_whiteboard_source(slug: str, app_id=Depends(v1_app), conn=Depends(get_conn)):
        """One read source: its state and where its key comes from. Never the key."""
        from cc import whiteboard
        page = whiteboard.source_view(conn, app_id, slug)
        if page is None:
            raise HTTPException(404, "No such source")
        return page

    @app.get("/api/v1/mix/preview")
    def v1_mix_preview(app_id=Depends(v1_app), book: str = Query(pattern=BOOK_SLUG), chapter: int = Query(ge=1, le=99),
                       openings: str = Query(pattern=f"^{PART_IDS}(,{PART_IDS}){{0,{mix.MAX_PICKS - 1}}}$"), endings: str = Query(pattern=f"^{PART_IDS}(,{PART_IDS}){{0,{mix.MAX_PICKS - 1}}}$"),
                       format: str = Query(pattern="^[a-z_]{1,20}$"), channels: str | None = Query(None, pattern=f"^{CHANNEL}(,{CHANNEL}){{0,5}}$"), conn=Depends(get_conn)):
        """A read: the planned videos, when each would post and why, and the worst-case model cost of making the card. Nothing is created."""
        try:
            return move(lambda: mix.preview(conn, app_id, book=book, chapter=chapter, openings=openings.split(","), endings=endings.split(","), fmt=format,
                                            channels=channels.split(",") if channels else None))
        except MODEL_ERRORS as e:
            raise HTTPException(503, model_trouble(e, "estimate", "estimate that"))

    @app.get("/api/v1/ai-usage")
    def v1_ai_usage(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return ai_usage.view(conn, app_id)

    @app.get("/api/v1/settings")
    def v1_settings(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return api.settings(conn, app_id)

    @app.get("/api/v1/today")
    def v1_today(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return api.today(conn, app_id)

    @app.get("/api/v1/ads")
    def v1_ads(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return quiet(app_id, conn, lambda: api.ads_ladder(conn, app_id))

    @app.get("/api/v1/outreach")
    def v1_outreach(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return outreach.view(conn, app_id)

    @app.get("/api/v1/schedules")
    def v1_schedules(app_id=Depends(v1_app), conn=Depends(get_conn)):
        return schedule.view(conn, app_id)

    @app.get("/api/v1/stream")
    def v1_stream(app_id=Depends(v1_app)):
        return StreamingResponse(api.stream(app_id, api.STREAM_EVERY_S, api.HEARTBEAT_S), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/media/{asset_id}")
    def media(asset_id: str, conn=Depends(get_conn)):
        row = conn.execute("SELECT path FROM asset WHERE id=?", (asset_id,)).fetchone()
        path = api.media_file(row["path"]) if row else None
        if path is None:
            raise HTTPException(404, "no such file")
        return FileResponse(path)

    @app.get("/media/{asset_id}/poster")
    def poster(asset_id: str, conn=Depends(get_conn)):
        row = conn.execute("SELECT tags FROM asset WHERE id=?", (asset_id,)).fetchone()
        tags = json.loads(row["tags"] or "{}") if row else {}
        path = api.media_file(tags.get("poster9") or tags.get("poster3"))
        if path is None:
            raise HTTPException(404, "no such file")
        return FileResponse(path)

    @app.post("/api/missions/{mission_id}/decide", dependencies=[Depends(guard)])
    def decide(mission_id: str, body: Decision, conn=Depends(get_conn)):
        if body.action != "yes":
            return {"ok": True, "status": move(missions.decide, conn, mission_id, body.action, body.sig, body.reason)}
        # Keep the signed approval, locks and first jobs together if the service stops mid-request.
        with db.tx(conn):
            move(lambda *a: missions.decide(*a, stamp=True), conn, mission_id, "yes", body.sig, body.reason)  # REVIEW R36
            move(missions.start, conn, mission_id)
            row = conn.execute("SELECT status, pause_reason FROM mission WHERE id=?", (mission_id,)).fetchone()
            return {"ok": True, "status": row["status"], "reason": row["pause_reason"]}

    @app.post("/api/missions/{mission_id}/plan", dependencies=[Depends(guard)])
    def plan(mission_id: str, body: PlanChange, conn=Depends(get_conn)):
        """How a waiting card runs (show me first, ask before a step, tries, Claude at most, models). The card's signature changes, so the next yes
        must use the new one. Returns the card as the Queue shows it."""
        row = conn.execute("SELECT app FROM mission WHERE id=?", (mission_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "no such mission")
        move(missions.set_plan, conn, mission_id, body.run)
        m = conn.execute("SELECT * FROM mission WHERE id=?", (mission_id,)).fetchone()
        card = dict(m)
        card["card"], card["critic"] = json.loads(m["card"]), json.loads(m["critic"]) if m["critic"] else None
        return {"ok": True, "card": api._card(conn, card)}

    @app.post("/api/templates/{template_id}", dependencies=[Depends(guard)])
    def template_set(template_id: str, body: TemplateChange, conn=Depends(get_conn)):
        """A new version of a template's settings. New cards use it; cards already made keep the version they were made from."""
        t = templates_mod.TEMPLATES.get(template_id)
        if t is None or template_id not in tplset.PROFILE:
            raise HTTPException(404, "no such template")
        try:
            version = tplset.save(conn, template_id, body.settings, body.note)
        except ValueError as e:
            raise HTTPException(422, str(e))
        return {"ok": True, "version": version, "template": tplset.template_row(conn, t, connections.listing(conn))}

    # ---- reel templates: families, units, flows built from units, tries and rehearsals, a card's steps in and out --------------

    @app.get("/api/v1/families")
    def v1_families(app_id=Depends(v1_app), conn=Depends(get_conn)):
        from cc import pipelines
        return {"app": app_id, "families": pipelines.families(conn, app_id)}

    @app.get("/api/v1/units")
    def v1_units(app_id=Depends(v1_app), conn=Depends(get_conn)):
        from cc import recipes
        return {"app": app_id, **recipes.catalog(conn, app_id), "recipes": recipes.listing(conn, app_id, archived=True, family=None)}

    @app.get("/api/v1/recipes/{recipe_id}")
    def v1_recipe(recipe_id: str, app_id=Depends(v1_app), conn=Depends(get_conn)):
        from cc import recipes
        rows = recipes.versions(conn, app_id, recipe_id)
        if not rows:
            raise HTTPException(404, "No such template in this workspace")
        return {"recipe": rows[0], "versions": rows}

    @app.get("/api/v1/missions/{mission_id}/io")
    def v1_mission_io(mission_id: str, app_id=Depends(v1_app), conn=Depends(get_conn)):
        from cc import pipelines
        scoped_mission(conn, mission_id, app_id)
        return move(pipelines.step_io, conn, app_id, mission_id)

    @app.get("/media/{asset_id}/scene/{n}")
    def scene_picture(asset_id: str, n: int, conn=Depends(get_conn)):
        row = conn.execute("SELECT tags FROM asset WHERE id=?", (asset_id,)).fetchone()
        visuals = (json.loads(row["tags"] or "{}").get("visuals") or []) if row else []
        v = visuals[n - 1] if 1 <= n <= len(visuals) else None
        path = api.media_file(v["path"]) if v and v.get("kind") == "picture" else None
        if path is None:
            raise HTTPException(404, "no such picture")
        return FileResponse(path, media_type="image/png")

    @app.post("/api/missions/{mission_id}/template", dependencies=[Depends(guard)])
    def switch_template(mission_id: str, body: TemplateSwitch, conn=Depends(get_conn)):
        """Move a reel card to another template of its family. The brief carries over; the card needs a new yes."""
        from cc import pipelines
        known_app(body.app)
        return {"ok": True, **move(lambda: pipelines.rebuild(conn, body.app, mission_id, to=body.to))}

    @app.post("/api/missions/{mission_id}/brief", dependencies=[Depends(guard)])
    def change_brief(mission_id: str, body: BriefChange, conn=Depends(get_conn)):
        """Change a reel card's brief (book, chapter, hook, angle, channels...). The card is made again from it and needs a new yes."""
        from cc import pipelines
        known_app(body.app)
        return {"ok": True, **move(lambda: pipelines.rebuild(conn, body.app, mission_id, changes=body.brief))}

    @app.post("/api/recipes", dependencies=[Depends(guard)])
    def recipe_new(body: RecipeSave, conn=Depends(get_conn)):
        """A new reel template or part built from units. Its steps are checked against each other first; nothing is saved when they do not fit."""
        from cc import recipes
        known_app(body.app)
        return {"ok": True, "recipe": move(recipes.save, conn, body.app, body.recipe, missing="No such template in this workspace")}

    @app.post("/api/recipes/{recipe_id}", dependencies=[Depends(guard)])
    def recipe_edit(recipe_id: str, body: RecipeSave, conn=Depends(get_conn)):
        """A new version of a reel template or part. Cards already made keep the steps they were made with."""
        from cc import recipes
        known_app(body.app)
        return {"ok": True, "recipe": move(recipes.save, conn, body.app, body.recipe, recipe_id, missing="No such template in this workspace")}

    @app.post("/api/recipes/{recipe_id}/archive", dependencies=[Depends(guard)])
    def recipe_archive(recipe_id: str, body: RecipeArchive, conn=Depends(get_conn)):
        from cc import recipes
        known_app(body.app)
        return {"ok": True, "recipe": move(recipes.archive, conn, body.app, recipe_id, body.archived, missing="No such template in this workspace")}

    @app.post("/api/blocks", dependencies=[Depends(guard)])
    def block_new(body: BlockSave, conn=Depends(get_conn)):
        """A new block: one unit's settings saved under a name, checked against the unit first."""
        from cc import blocks
        known_app(body.app)
        return {"ok": True, "block": move(blocks.save, conn, body.app, body.block, missing="No such block in this workspace")}

    @app.post("/api/blocks/draft", dependencies=[Depends(guard)])
    def block_draft(body: BlockDraft, conn=Depends(get_conn)):
        """The owner describes a block; a model proposes one of the units with settings (checked here) or the unit that is missing. Not saved."""
        from cc import block_draft
        known_app(body.app)
        try:
            return {"ok": True, "draft": move(block_draft.draft, conn, body.app, body.ask)}
        except config.MissingSecret as e:
            raise HTTPException(409, f"Drafting needs the {e.name} key in this workspace's environment.") from None
        except (money.CapExceeded, llm.Stopped, llm.Refused, llm.Truncated, llm.PromptUnavailable, llm.EmptyReply, llm.InvalidReply) as e:
            raise HTTPException(409, f"The draft could not be made: {config.redact(str(e))}") from None

    @app.post("/api/units/ask", dependencies=[Depends(guard)])
    def unit_ask(body: UnitAsk, conn=Depends(get_conn)):
        """A waiting engineering card to build a unit the drafter found missing. No model call; the owner approves it like any card."""
        from cc import block_draft
        known_app(body.app)
        return move(block_draft.propose_unit, conn, body.app, body.missing)

    @app.post("/api/blocks/{block_id}", dependencies=[Depends(guard)])
    def block_edit(block_id: str, body: BlockSave, conn=Depends(get_conn)):
        """A new version of a block. Templates and parts stay on the version they were saved with until they are moved."""
        from cc import blocks
        known_app(body.app)
        return {"ok": True, "block": move(blocks.save, conn, body.app, body.block, block_id, missing="No such block in this workspace")}

    @app.post("/api/blocks/{block_id}/archive", dependencies=[Depends(guard)])
    def block_archive(block_id: str, body: RecipeArchive, conn=Depends(get_conn)):
        from cc import blocks
        known_app(body.app)
        return {"ok": True, "block": move(blocks.archive, conn, body.app, block_id, body.archived, missing="No such block in this workspace")}

    @app.post("/api/blocks/{block_id}/upgrade", dependencies=[Depends(guard)])
    def block_upgrade(block_id: str, body: BlockUpgrade, conn=Depends(get_conn)):
        """Move every template and part on an older version of the block to its newest, each as a new version, checked first."""
        from cc import blocks
        known_app(body.app)
        return {"ok": True, **move(blocks.upgrade, conn, body.app, block_id, missing="No such block in this workspace")}

    @app.post("/api/units/{unit}/name", dependencies=[Depends(guard)])
    def unit_name(unit: str, body: UnitName, conn=Depends(get_conn)):
        """The workspace's own name for a unit; an empty name goes back to the unit's own."""
        from cc import recipes
        known_app(body.app)
        return {"ok": True, "unit": move(recipes.rename_unit, conn, body.app, unit, body.name, body.note, missing="No such unit")}

    @app.post("/api/units/{unit}/try", dependencies=[Depends(guard)])
    def unit_try(unit: str, body: UnitTry, conn=Depends(get_conn)):
        """Run one unit on its own. Rehearse and dry cost nothing; live spends at most `accept_usd`, which must cover the unit's worst cost."""
        from cc import flows
        known_app(body.app)
        out = move(lambda: flows.try_unit(conn, body.app, unit, params=body.params, model=body.model, candidates=body.candidates, judge=body.judge,
                                          inputs=body.inputs, brief=body.brief, mode=body.mode, accept_usd=body.accept_usd), missing="No such unit")
        flows.clean_tries(body.app)
        return {"ok": True, "try": out}

    def _flow_plan(conn, body: FlowRun) -> dict:
        from cc import flows, recipes
        if body.builtin:  # the built-in template made of units, with this workspace's picture and voice settings, as its cards run it
            return move(lambda: flows.plan(recipes.still_spec(body.app)))
        if body.recipe:
            r = recipes.get(conn, body.app, body.recipe)
            if r is None:
                raise HTTPException(404, "No such template in this workspace")
            return move(lambda: recipes.planned(conn, body.app, r))
        if body.flow is None:
            raise HTTPException(422, "Send a flow or a saved template's id")
        return move(lambda: recipes.plan_of(conn, body.app, recipes.pin(conn, body.app, flows.spec_of(body.flow))))

    @app.post("/api/flows/check", dependencies=[Depends(guard)])
    def flow_check(body: FlowRun, conn=Depends(get_conn)):
        """Check a flow without saving it: the checked steps and the worst cost of one reel, or the first problem in plain words."""
        from cc import flows, recipes
        known_app(body.app)
        if body.flow is not None:
            return recipes.check(conn, body.app, body.flow)
        if not (body.recipe or body.builtin):
            raise HTTPException(422, "Send the flow to check")
        p = _flow_plan(conn, body)  # a saved or built-in template: checked again against today's units, with its worst cost
        reel = p["kind"] == "reel"
        return {"ok": True, "plan": p, "calls": flows.paid_calls(p["steps"], flows.scenes_of(p)) if reel else [], "quote_one": flows.quote(p, 1) if reel else {}}

    @app.post("/api/flows/rehearse", dependencies=[Depends(guard)])
    def flow_rehearse(body: FlowRun, conn=Depends(get_conn)):
        """Run a whole flow for $0: every model call answered by its stand-in, every code step for real, a real reel at the end."""
        from cc import flows
        known_app(body.app)
        p = _flow_plan(conn, body)
        out = move(lambda: flows.rehearse_flow(conn, body.app, p, body.brief))
        flows.clean_tries(body.app)
        return {"ok": True, "rehearsal": out}

    @app.post("/api/flows/test", dependencies=[Depends(guard)])
    def flow_test(body: FlowTest, conn=Depends(get_conn)):
        """Test a whole flow step by step, in the background: the brief and the source decode are stand-ins, booking is a stand-in that books
        nothing, and every step between runs on stand-ins for $0 or live for the capabilities named, inside `accept_usd`. Answers at once;
        its progress is read at /api/v1/flows/tests/{id}."""
        from cc import flows, recipes
        known_app(body.app)
        p = _flow_plan(conn, body)
        name = (body.flow or {}).get("name") if body.flow else ("Images + voice" if body.builtin else (recipes.get(conn, body.app, body.recipe) or {}).get("name"))
        out = move(lambda: flows.start_test(conn, body.app, p, body.brief, mode=body.mode, live=body.live, accept_usd=body.accept_usd, name=str(name or "")[:60]))
        flows.clean_tries(body.app)
        return {"ok": True, "test": out}

    @app.get("/api/v1/flows/tests/{test_id}")
    def v1_flow_test(test_id: str, app_id=Depends(v1_app)):
        """A test's progress: each step's state as it runs, what it made, its files, its time and cost."""
        from cc import flows
        return move(flows.test_state, app_id, test_id, missing="No such test in this workspace")

    @app.post("/api/flows/tests/{test_id}/stop", dependencies=[Depends(guard)])
    def flow_test_stop(test_id: str, body: AppOnly):
        """Stop a running test after the call running now."""
        from cc import flows
        known_app(body.app)
        return {"ok": True, "test": move(flows.stop_test, body.app, test_id, missing="No such test in this workspace")}

    @app.get("/media/try/{app_id}/{try_id}/{rel:path}")
    def try_media(app_id: str, try_id: str, rel: str):
        """A file a try or rehearsal made (pictures, voice, clips, the reel)."""
        from cc import flows
        known_app(app_id)
        try:
            f = flows.try_file(app_id, try_id, rel)
        except KeyError:
            raise HTTPException(404, "no such file")
        kind = {".png": "image/png", ".jpg": "image/jpeg", ".mp3": "audio/mpeg", ".mp4": "video/mp4", ".json": "application/json"}.get(f.suffix, "text/plain")
        return FileResponse(f, media_type=kind)

    @app.post("/api/prompts/save", dependencies=[Depends(guard)])
    def prompt_save(body: PromptSave, conn=Depends(get_conn)):
        """A new production version of a named prompt in Langfuse."""
        from cc import prompt_edit
        known_app(body.app)
        try:
            return {"ok": True, **prompt_edit.save(conn, body.app, body.name, body.body, body.note)}
        except KeyError:
            raise HTTPException(404, "No such prompt in this workspace")
        except ValueError as e:
            raise HTTPException(409, str(e))
        except prompt_edit.Unavailable as e:
            raise HTTPException(503, str(e))

    @app.post("/api/ideas/{mission_id}/promote", dependencies=[Depends(guard)])
    def promote_idea(mission_id: str, conn=Depends(get_conn)):
        row = conn.execute("SELECT app FROM mission WHERE id=?", (mission_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "no such idea")
        try:
            move(brain.promote, conn, row["app"], mission_id)
        except MODEL_ERRORS as e:
            raise HTTPException(503, model_trouble(e, "card", "score that idea"))
        return {"ok": True, "status": "waiting", "critic": brain.owner_critic(conn, mission_id)}

    @app.post("/api/mix", dependencies=[Depends(guard)])
    def make_mix(body: Mix, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            mid = move(lambda: mix.make(conn, body.app, book=body.book, chapter=body.chapter, openings=body.openings, endings=body.endings, fmt=body.format, channels=body.channels))
        except MODEL_ERRORS as e:
            raise HTTPException(503, model_trouble(e, "card", "score that card"))
        return {"ok": True, "status": "waiting", "id": mid, "critic": brain.owner_critic(conn, mid)}

    @app.post("/api/missions/{mission_id}/coding-finding", dependencies=[Depends(guard)])
    def record_finding(mission_id: str, body: FindingReport, conn=Depends(get_conn)):
        move(coding_findings.report_handoff, conn, mission_id, body.app, body.job_id, body.recorded_at, body.report)
        return {"ok": True, "status": "paused"}

    @app.post("/api/missions/{mission_id}/pin", dependencies=[Depends(guard)])
    def pin(mission_id: str, body: Pin, conn=Depends(get_conn)):
        """Pin a card to the top of its Queue column ({app, on: true}) or unpin it (on: false). Nothing about the card's run changes."""
        scoped_mission(conn, mission_id, body.app)
        return {"ok": True, "pinned_at": move(missions.pin, conn, mission_id, body.on)}

    @app.post("/api/missions/{mission_id}/resume", dependencies=[Depends(guard)])
    def resume(mission_id: str, conn=Depends(get_conn)):
        def go():
            with db.tx(conn):  # all or nothing: a start that refuses must not leave the card approved with no jobs
                return missions.resume(conn, mission_id)
        move(go)
        return {"ok": True, "status": conn.execute("SELECT status FROM mission WHERE id=?", (mission_id,)).fetchone()["status"]}

    @app.post("/api/missions/{mission_id}/raise_limit", dependencies=[Depends(guard)])
    def raise_limit(mission_id: str, body: RaiseLimit, conn=Depends(get_conn)):
        """The owner raises one card's Claude limit on purpose after a "Claude limit" pause (Resume gives no new allowance). Written into the card, signed again,
        with a ledger line and a recorded owner decision; the card then resumes."""
        return move(missions.raise_limit, conn, mission_id, float(body.to_usd))

    @app.post("/api/missions/{mission_id}/retry-finding", dependencies=[Depends(guard)])
    def retry_finding(mission_id: str, body: FindingRetry, conn=Depends(get_conn)):
        return {"ok": True, "status": move(coding_findings.retry, conn, mission_id, body.app, body.job_id, body.recorded_at, body.evidence)}

    @app.post("/api/missions/{mission_id}/adopt-pr", dependencies=[Depends(guard)])
    def adopt_pr(mission_id: str, body: dict, conn=Depends(get_conn)):
        """Use a pull request that already holds this card's change: body {app, pr_url, accept_scope: true}. Saves the request and queues the check; nothing runs here."""
        from cc import agent
        app_id = body.get("app")
        known_app(app_id if isinstance(app_id, str) else "")
        return move(agent.adopt_pr, conn, mission_id, app_id, body.get("pr_url"), body.get("accept_scope"))

    @app.post("/api/missions/{mission_id}/agent", dependencies=[Depends(guard)])
    def agent_version(mission_id: str, conn=Depends(get_conn)):
        """For a card paused on a handoff: the agent version of it, as a new waiting card (the old one closes as replaced). Returns the new card's id."""
        return {"ok": True, "mission_id": move(missions.agent_version, conn, mission_id)}

    @app.post("/api/missions/{mission_id}/stop", dependencies=[Depends(guard)])
    def stop(mission_id: str, body: Reason | None = None, conn=Depends(get_conn)):
        row = conn.execute("SELECT status FROM mission WHERE id=?", (mission_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "no such mission")
        if row["status"] not in ("running", "paused", "approved"):
            raise HTTPException(409, f"mission is {row['status']}, nothing to stop")
        move(missions.kill, conn, mission_id, (body or Reason()).reason)
        return {"ok": True, "status": "killed"}

    @app.post("/api/missions/{mission_id}/tweak", dependencies=[Depends(guard)])
    def tweak(mission_id: str, body: dict, conn=Depends(get_conn)):
        row = conn.execute("SELECT card FROM mission WHERE id=?", (mission_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "no such mission")
        new_id = move(lambda: missions.tweak(conn, mission_id, move(tweak_changes, json.loads(row["card"]), body)))
        return {"ok": True, "new_id": new_id}

    @app.post("/api/missions/{mission_id}/close", dependencies=[Depends(guard)])
    def close_card(mission_id: str, body: dict, conn=Depends(get_conn)):
        """Close an open card that need not run: already done, not needed, or a duplicate of another card. Not a Stop."""
        status = move(missions.close_as, conn, mission_id, body.get("app"), body.get("kind"), body.get("note"), body.get("duplicate_of"))
        return {"ok": True, "status": status}

    @app.post("/api/missions/{mission_id}/clear-hold", dependencies=[Depends(guard)])
    def clear_hold(mission_id: str, body: dict, conn=Depends(get_conn)):
        """The owner checked a step that was cut off mid-way and says it did not go through: it runs again."""
        move(missions.clear_hold, conn, mission_id, body.get("app"), body.get("job_id"))
        return {"ok": True, "status": conn.execute("SELECT status FROM mission WHERE id=?", (mission_id,)).fetchone()["status"]}

    @app.post("/api/pricing/{provider}/budget", dependencies=[Depends(guard)])
    def provider_budget(provider: str, body: ProviderBudget, conn=Depends(get_conn)):
        if provider not in pricing.RATES:
            raise HTTPException(404, "Unknown AI provider")
        try:
            return {"ok": True, "provider": provider, "cap_usd": pricing.set_cap(conn, provider, body.cap_usd)}
        except ValueError as e:  # a cap can only be lowered from here
            raise HTTPException(409, str(e))

    @app.post("/api/prefs/{group}", dependencies=[Depends(guard)])
    def prefs_set(group: str, body: PrefsChange, conn=Depends(get_conn)):
        """The owner's limits, lanes, routes, formats, scoring, or a search engine. Stored with a date. config.yaml is not rewritten."""
        known_app(body.app)
        from cc import prefs
        try:
            return {"ok": True, "group": prefs.set_(conn, body.app, group, body.values, body.reset), "settings": api.settings(conn, body.app)}
        except ValueError as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/schedules/{job_id}", dependencies=[Depends(guard)])
    def schedule_set(job_id: str, body: ScheduleChange, conn=Depends(get_conn)):
        """When a job runs, and nothing else: no cap, limit or model is changed here."""
        known_app(body.app)
        try:
            return {"ok": True, "job": schedule.set(conn, body.app, job_id, body.enabled, body.every, body.reset)}
        except ValueError as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/settings/stop", dependencies=[Depends(guard)])
    def set_stop(body: dict, conn=Depends(get_conn)):
        """"Stop everything" (on) / "Start again" (off): see inbox.stop_everything."""
        return {"ok": True, **inbox.stop_everything(conn, body.get("on") is True, actor=ledger.ACTOR.get() or "unattributed")}

    def model_trouble(e: Exception, task: str, failed: str) -> str:
        """The reason a model call failed, in plain words (secrets removed)."""
        if type(e) in LLM_REASONS:
            return LLM_REASONS[type(e)].format(task=task)
        return f"The model could not {failed}: " + config.redact(str(e))[:200]

    @app.post("/api/command", dependencies=[Depends(guard)])
    def command(body: Command, conn=Depends(get_conn)):
        known_app(body.app)
        if not body.text.strip():
            raise HTTPException(422, "say what you want")
        try:
            out = brain.command(conn, body.app, body.text.strip())
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "card", "make a card"), "cards": []}
        cards = [dict(conn.execute("SELECT id, title FROM mission WHERE id=?", (i,)).fetchone()) for i in out.get("proposed", [])]
        reason = None if cards else (out.get("stopped") or f"No card was created: {len(out.get('rejected', []))} idea(s) failed the review.")
        return {"ok": bool(cards), "reason": reason, "cards": cards, "rejected": len(out.get("rejected", []))}

    @app.post("/api/studio/propose", dependencies=[Depends(guard)])
    def studio_propose(body: StudioPropose, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return studio.propose(
                conn, body.app, channels=body.channels, engine=body.engine,
                archetype=body.archetype, count=body.count, focus=body.focus, confirm=body.confirm,
            )
        except MODEL_ERRORS as e:
            return {"ok": False, "confirm": body.confirm, "cards": [], "reason": model_trouble(e, "reel concepts", "propose reels")}

    @app.post("/api/product/quick-fix", dependencies=[Depends(guard)])
    def product_quick_fix(body: ProductQuickFix, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return product.quick_fix(
                conn, body.app, signal_id=body.signal_id, title=body.title, kind=body.kind,
                repo=body.repo, why=body.why, verify_metric=body.verify_metric,
            )
        except ValueError as e:
            return {"ok": False, "reason": str(e), "id": None}

    @app.post("/api/market/patterns/{pattern_id}/decide", dependencies=[Depends(guard)])
    def market_decide(pattern_id: str, body: MarketDecide, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return market.decide(conn, body.app, pattern_id, body.action)
        except market.Declined as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/market/pull", dependencies=[Depends(guard)])
    def market_pull(body: MarketRun, conn=Depends(get_conn)):
        """A priced card for Instagram, TikTok and the ad library. It waits in the Queue. Nothing is bought here."""
        known_app(body.app)
        try:
            return market.propose_pull(conn, body.app)
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "card", "score the card")}

    @app.post("/api/market/run", dependencies=[Depends(guard)])
    def market_run(body: MarketRun):
        known_app(body.app)
        try:
            from cc import buttons  # the run is a worker job, not a thread in this process
            return buttons.start_market(body.app)
        except market.Declined as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/market/lanes/{lane_id}/run", dependencies=[Depends(guard)])
    def market_lane_run(lane_id: str, body: MarketRun, conn=Depends(get_conn)):
        """Run one lane live. YouTube: a worker job under the market's single flight and the lane's cap, answering at once. A paid source: the
        priced card for that source, waiting in the Queue. Each run adds cards to the lane; none are replaced."""
        known_app(body.app)
        from cc import market_lanes
        try:
            return market_lanes.start_run(conn, body.app, lane_id)
        except (market.Declined, ValueError) as e:
            return {"ok": False, "reason": str(e)}
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "card", "score the card")}

    @app.post("/api/market/lanes/{lane_id}/suggest", dependencies=[Depends(guard)])
    def market_lane_suggest(lane_id: str, body: MarketRun, conn=Depends(get_conn)):
        """One model call through the prompt brain picks up to three reels to build from the lane's stored cards and marks the best."""
        known_app(body.app)
        from cc import market_lanes
        try:
            return market_lanes.suggest(conn, body.app, lane_id)
        except (market.Declined, ValueError) as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/market/patterns/{pattern_id}/write", dependencies=[Depends(guard)])
    def market_write(pattern_id: str, body: MarketWrite, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return market.write_openings(conn, body.app, pattern_id, body.book)
        except market.Declined as e:
            return {"ok": False, "reason": str(e)}
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "opening lines", "write opening lines")}

    @app.post("/api/whiteboard/posts/confirm", dependencies=[Depends(guard)])
    def whiteboard_posts_confirm(body: MarketRun):
        """The Whiteboard's "Confirm now": the posts read, once, now. Free. Answers at once; the posts change on the next read."""
        known_app(body.app)
        from cc import buttons
        return buttons.start_posts_confirm(body.app)

    @app.post("/api/keys/{name}", dependencies=[Depends(guard)])
    def key_save(name: str, body: KeySave):
        """Save a key typed on the Whiteboard. The answer names the key and where it is kept, never its value."""
        from cc import boardkeys
        try:
            return {"ok": True, **boardkeys.save(name, body.value)}
        except boardkeys.Refused as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/keys/{name}/remove", dependencies=[Depends(guard)])
    def key_remove(name: str):
        from cc import boardkeys
        if name not in boardkeys.allowed():
            raise HTTPException(404, "Not a key this app uses")
        return {"ok": True, **boardkeys.remove(name)}

    @app.post("/api/keys/{name}/test", dependencies=[Depends(guard)])
    def key_test(name: str):
        """One free call to the provider with the saved key: works, refused, unreachable, or no free test."""
        from cc import boardkeys
        if name not in boardkeys.allowed():
            raise HTTPException(404, "Not a key this app uses")
        return {"ok": True, **boardkeys.test(name)}

    @app.post("/api/numbers/refresh", dependencies=[Depends(guard)])
    def numbers_refresh(body: MarketRun):
        """Pull the app's number sources once (free). Answers at once; the state is in the patterns view."""
        known_app(body.app)
        from cc import buttons
        return buttons.start_numbers(body.app)

    @app.post("/api/market/patterns/{pattern_id}/card", dependencies=[Depends(guard)])
    def market_card(pattern_id: str, body: MarketRun, conn=Depends(get_conn)):
        """Seven reels, one a day, from one pattern; one card that waits in the Queue. The click ticks the pattern."""
        known_app(body.app)
        try:
            return market.pattern_card(conn, body.app, pattern_id)
        except market.Declined as e:
            return {"ok": False, "reason": str(e)}
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "reels card", "make the card")}

    @app.post("/api/market/make", dependencies=[Depends(guard)])
    def market_make(body: MarketMake, conn=Depends(get_conn)):
        """One new reel (Images + voice) from a gap cell, a pattern or a market reel: with `preview`, what the card would do and cost, nothing
        stored; else the card, waiting for the yes in the Queue."""
        known_app(body.app)
        from cc import market_make as mm
        if body.preview:
            return mm.preview(conn, body.app, body.kind, body.ref, body.channels, body.post_from)
        try:
            out = mm.make(conn, body.app, body.kind, body.ref, body.channels, body.post_from)
            return {**out, "critic": brain.owner_critic(conn, out["id"])} if out.get("ok") else out
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "reels card", "make the card")}

    @app.post("/api/search/run", dependencies=[Depends(guard)])
    def search_run(body: SearchRun):
        known_app(body.app)
        try:
            from cc import buttons
            return buttons.start_search(body.app)
        except search.Declined as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/search/mentions", dependencies=[Depends(guard)])
    def search_mention(body: SearchMention, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return search.mention_card(conn, body.app, body.domain)
        except search.Declined as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/search/questions/{question_id}/card", dependencies=[Depends(guard)])
    def search_card(question_id: str, body: SearchCard, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return search.card(conn, body.app, question_id, body.kind)
        except search.Declined as e:
            return {"ok": False, "reason": str(e)}
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "card", "judge the card")}

    @app.post("/api/search/propose", dependencies=[Depends(guard)])
    def search_propose(body: SearchRun, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return {"ok": True, **search.propose(conn, body.app)}
        except search.Declined as e:
            return {"ok": False, "reason": str(e)}
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "card plan", "plan the cards")}

    def cpp_write(app_id: str):
        cpp_scope(app_id)
        return cpp_library()

    @app.post("/api/cpp/review", dependencies=[Depends(guard)])
    def cpp_review(body: CppReview):
        library = cpp_write(body.app)
        try:
            saved = library.review({key: getattr(body, key) for key in ("version_id", "family", "status", "notes", "revision")})
        except FileExistsError as exc:
            raise HTTPException(409, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return {"ok": True, **saved}

    @app.post("/api/cpp/current-design", dependencies=[Depends(guard)])
    def cpp_current(body: CppCurrent):
        library = cpp_write(body.app)
        try:
            saved = library.set_current_design({"family": body.family, "version_id": body.version_id, "revision": body.revision})
        except FileExistsError as exc:
            raise HTTPException(409, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return {"ok": True, **saved}

    @app.post("/api/cpp/refresh", dependencies=[Depends(guard)])
    def cpp_refresh(body: CppRefresh):
        """Re-read registered concept manifests. The request cannot name a directory."""
        return {"ok": True, "results": cpp_write(body.app).refresh()}

    @app.post("/api/cpp/publish", dependencies=[Depends(guard)])
    def cpp_publish_card(body: CppPublish, conn=Depends(get_conn)):
        """A waiting publish card for the plan the owner saw. Nothing is written to App Store Connect here."""
        cpp_scope(body.app)
        try:
            return cpp_publish.make_card(conn, body.app, body.fingerprint)
        except ValueError as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/stores/refresh", dependencies=[Depends(guard)])
    def stores_refresh(body: StoresRun):
        """Reads every store source once (free, GET only) in the background."""
        known_app(body.app)
        if not stores.configured(body.app):
            return {"ok": False, "reason": "This app has no stores setup yet."}
        try:
            from cc import buttons
            return buttons.start_stores_refresh(body.app)
        except stores.Busy as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/stores/fetch", dependencies=[Depends(guard)])
    def stores_fetch(body: StoresFetch):
        """The read-only agent, one topic. Quoted first: nothing runs until `accept_usd` is at least the maximum of one fetch."""
        known_app(body.app)
        with db.connect() as conn:
            q = fetcher.quote(conn)
        if body.topic not in fetcher.TOPICS:
            return {"ok": False, "reason": f"There is no fetch named {body.topic!r}.", "topics": list(fetcher.TOPICS)}
        if body.accept_usd + 1e-9 < q["max_usd"]:
            return {"ok": False, "needs": "accept", "quote": q, "reason": f"One fetch costs up to ${q['max_usd']:.2f}. Accept that to run it."}
        if q["room_usd"] < 0.01:
            return {"ok": False, "reason": "There is no Claude money left this month for a fetch."}
        try:
            from cc import buttons
            return buttons.start_stores_fetch(body.app, body.topic)
        except stores.Busy as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/stores/suggestions/more", dependencies=[Depends(guard)])
    def stores_more(body: StoresMore, conn=Depends(get_conn)):
        """"Find more": the one model pass. Without the accepted quote it only returns the quote."""
        known_app(body.app)
        try:
            q = aso_brain.find_more_quote(conn, body.app)
            if body.accept_usd + 1e-9 < q["max_usd"]:
                return {"ok": False, "needs": "accept", "quote": q}
            return aso_brain.find_more(conn, body.app, body.accept_usd)
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "list of ideas", "find more ideas")}

    @app.post("/api/stores/suggestions/{suggestion_id}/card", dependencies=[Depends(guard)])
    def stores_card(suggestion_id: str, body: StoresRun, conn=Depends(get_conn)):
        """A waiting card in the Queue for one suggestion. No model is called; the owner's yes comes later, on the card."""
        known_app(body.app)
        try:
            return aso_lane.card_from(conn, body.app, suggestion_id)
        except ValueError as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/stores/suggestions/{suggestion_id}/dismiss", dependencies=[Depends(guard)])
    def stores_dismiss(suggestion_id: str, body: StoresRun, conn=Depends(get_conn)):
        known_app(body.app)
        return aso_brain.dismiss(conn, body.app, suggestion_id)

    @app.post("/api/today/held/{mission_id}/send", dependencies=[Depends(guard)])
    def today_held_send(mission_id: str, body: StoresRun, conn=Depends(get_conn)):
        """"Send it to me anyway": a card the critic held moves to Waiting on you, with a ledger line. It still needs his yes. No model, no spend."""
        known_app(body.app)
        try:
            return brain.release_held(conn, mission_id)
        except KeyError:
            raise HTTPException(404, "no such card")
        except ValueError as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/today/restart-posting", dependencies=[Depends(guard)])
    def today_restart_posting(body: StoresMore, conn=Depends(get_conn)):
        """One reels card for 7 days on every platform. Without the accepted price: the quote only (no model call). With it: the card, waiting for his yes."""
        known_app(body.app)
        try:
            return restart.make(conn, body.app, body.accept_usd)
        except (llm.CapExceeded, llm.Stopped, llm.PromptUnavailable, llm.Refused, llm.Truncated, llm.EmptyReply, llm.InvalidReply) as e:
            return {"ok": False, "reason": model_trouble(e, "card", "score that card")}
        except ValueError as e:  # not buildable, no free slot, or the review turned it down: said in plain words
            return {"ok": False, "reason": str(e)}

    @app.post("/api/editing/comment", dependencies=[Depends(guard)])
    def editing_comment(body: EditingComment, conn=Depends(get_conn)):
        known_app(body.app)
        return editing.comment(conn, body.app, asset_id=body.asset_id, post_id=body.post_id, at_s=body.at_s, text=body.text)

    @app.post("/api/editing/rules/{rule_id}", dependencies=[Depends(guard)])
    def editing_rule(rule_id: str, body: EditingRule, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return {"ok": True, "rule": editing.set_rule(conn, body.app, rule_id, active=body.active, text=body.text)}
        except ValueError as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/editing/gap", dependencies=[Depends(guard)])
    def editing_gap(body: EditingGap, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            out = editing.gap_card(conn, body.app, body.hook_type, body.format)
            return {**out, "critic": brain.owner_critic(conn, out["id"])} if out.get("ok") else out
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "reels card", "make the card")}

    @app.post("/api/missions/{mission_id}/shipped", dependencies=[Depends(guard)])
    def mission_shipped(mission_id: str, body: MarkShipped, conn=Depends(get_conn)):
        try:
            if body.app is not None:
                scoped_mission(conn, mission_id, body.app)
            return product.mark_shipped(conn, mission_id, version=body.version, pr_url=body.pr_url, checks=body.checks)
        except ValueError as e:
            raise HTTPException(409, str(e))
        except KeyError:
            raise HTTPException(404, "no such mission")

    @app.post("/api/missions/{mission_id}/cursor-edits", dependencies=[Depends(guard)])
    def mission_cursor_edits(mission_id: str, body: AppOnly, conn=Depends(get_conn)):
        from cc import agent
        scoped_mission(conn, mission_id, body.app)
        try:
            return agent.request_cursor_edits(conn, mission_id, body.app)
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/missions/{mission_id}/acceptance", dependencies=[Depends(guard)])
    def mission_acceptance(mission_id: str, body: ProductionAcceptance, conn=Depends(get_conn)):
        scoped_mission(conn, mission_id, body.app)
        try:
            return {"ok": True, "acceptance": product.record_acceptance(conn, mission_id, version=body.version,
                    passed=body.passed, summary=body.summary, reference=body.reference)}
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/alerts/snooze", dependencies=[Depends(guard)])
    def alerts_snooze(body: dict, conn=Depends(get_conn)):
        key, days = str(body.get("key") or ""), body.get("days")
        if not re.fullmatch(r"[a-zA-Z0-9:_. -]{1,80}", key) or not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 30:
            raise HTTPException(422, "key and days (1 to 30) are needed")
        until = db.iso(db.utcnow() + timedelta(days=days))
        db.set_setting(conn, f"alert.snooze.{key}", until)
        return {"ok": True, "until": until}

    @app.post("/api/apps/scaffold", dependencies=[Depends(guard)])
    def scaffold_app(body: AppScaffold, conn=Depends(get_conn)):
        try:
            made = appspec.create_app(conn, name=body.name, slug=body.slug, kind=body.kind or "store", posthog_project=body.posthog_project.strip(),
                                      app_store_id=body.app_store_id.strip(), repo_path=body.repo_path.strip(), linear_project=body.linear_project.strip())
        except ValueError as e:
            return {"ok": False, "reason": str(e)}
        return {**made, "slug": made["app_id"], "path": f"apps/{made['app_id']}.yaml", "url": f"/apps/{made['app_id']}"}

    @app.post("/api/outreach/run", dependencies=[Depends(guard)])
    def outreach_run(body: AppOnly, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return outreach.scout(conn, body.app)
        except (KeyError, ValueError) as e:
            return {"ok": False, "reason": str(e) if isinstance(e, ValueError) else "no such app"}
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "scout", "scout")}

    @app.post("/api/outreach/ideas/{idea_id}/push", dependencies=[Depends(guard)])
    def outreach_push(idea_id: str, body: AppOnly, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return outreach.push(conn, body.app, idea_id)
        except KeyError:
            raise HTTPException(404, "no such idea")
        except ValueError as e:
            return {"ok": False, "reason": str(e)}
        except MODEL_ERRORS as e:
            return {"ok": False, "reason": model_trouble(e, "series", "write the series")}

    @app.post("/api/outreach/brief", dependencies=[Depends(guard)])
    def outreach_brief(body: OutreachBrief, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return {"ok": True, "brief": outreach.save_brief(conn, body.app, offer=body.offer, who=body.who, ask=body.ask)}
        except (KeyError, ValueError) as e:
            return {"ok": False, "reason": str(e) if isinstance(e, ValueError) else "no such app"}

    @app.post("/api/outreach/playbook", dependencies=[Depends(guard)])
    def outreach_playbook(body: OutreachPlaybook, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return {"ok": True, "playbook": outreach.save_playbook(conn, body.app, {"hour": body.hour, "max_people": body.max_people, "steps": body.steps})}
        except (KeyError, ValueError) as e:
            return {"ok": False, "reason": str(e) if isinstance(e, ValueError) else "no such app"}

    @app.post("/api/outreach/touches/{touch_id}/log", dependencies=[Depends(guard)])
    def outreach_log(touch_id: str, body: OutreachOutcome, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return outreach.log_outcome(conn, body.app, touch_id, body.outcome)
        except KeyError:
            raise HTTPException(404, "no such note")
        except ValueError as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/outreach/touches/{touch_id}/release", dependencies=[Depends(guard)])
    def outreach_release(touch_id: str, body: AppOnly, conn=Depends(get_conn)):
        known_app(body.app)
        try:
            return outreach.release(conn, body.app, touch_id)
        except KeyError:
            raise HTTPException(404, "no such note")
        except ValueError as e:
            return {"ok": False, "reason": str(e)}

    @app.post("/api/outreach/{touch_id}/delivery", dependencies=[Depends(guard)])
    def outreach_delivery(touch_id: str, body: dict, conn=Depends(get_conn)):
        known_app(str(body.get("app") or ""))
        try:
            return outreach.mark_delivery(conn, body["app"], touch_id, body.get("sent"))
        except KeyError:
            raise HTTPException(404, "no such note")
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def crashed(request: Request, exc: Exception):
        return JSONResponse({"detail": "Something went wrong. The engine log has the details."}, status_code=500)

    return app


