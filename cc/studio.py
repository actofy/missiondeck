"""E2E UGC & Winning Reels Studio: Langfuse-backed Creative Strategist -> approval cards with full
Thought/Hook/Beats/CTA blueprint -> pluggable video rendering (Hybrid Local, Google Veo Hybrid,
HeyGen UGC, Arcads UGC, Creatify UGC) -> safety/claims/vision checks -> owner video preview ->
Postiz auto-scheduling -> modular Hook x Body x CTA Meta Ads Matrix."""
import json
import re
import shutil
import subprocess
import textwrap
import time
from datetime import date, timedelta
from pathlib import Path

import httpx
from pydantic import BaseModel

from cc import adapters, brain, checks, config, constitution, db, jobs, llm, missions, money, pricing, reels, sources, state, templates
from cc.missions import Buy, Card, Publish, Step
from cc.templates import Draft, Template

PROMPT = "projects/demo/command-center/ugc-studio.md"
STUDIO_CHECKS = [
    "AI-disclosure line in every caption",
    "links only to demo domains, tagged watch link on YouTube",
    "caption and title lengths",
    "claims only from the facts list (captions, hook, beats and spoken script)",
    "four frames: text legible, right book, on brand",
    "1080x1920 with audio, length 10-90 seconds",
    "posting limits: 3 a day, 3 h apart, same book 4 days",
    "owner watches rendered video preview before anything schedules",
]

ARCHETYPES = [
    {"id": "auto", "label": "Auto — Brain picks highest-converting angle"},
    {"id": "ugc_confession", "label": "UGC Confession (creator hook → Demo payoff)"},
    {"id": "problem_visual_demo", "label": "Problem → Visual Book Demo (fast agitation + proof)"},
    {"id": "competitor_contrast", "label": "Category Contrast (why visual films beat text summaries)"},
    {"id": "curiosity_book_hook", "label": "Curiosity Book Hook (1 surprising idea → watch more)"},
]

MAX_COUNT = 3  # concepts one propose call may ask for

ENGINES = [
    {
        "id": "hybrid_local",
        "label": "Hybrid Demo Studio (Cartesia + Real Book Film)",
        "short": "Hybrid Studio",
        "best_for": "Fastest & cheapest modular Hook × Body × CTA testing using your real Demo book films",
        "cost_label": "~$0.05–$0.08 / reel",
        "providers_any": ("cartesia",),
        "providers_all": (),
        "max_usd": 0.10,
    },
    {
        "id": "veo_hybrid",
        "label": "Google Veo AI Hook + Demo Visual Proof",
        "short": "Google Veo Hybrid",
        "best_for": "Scroll-stopping AI UGC/B-roll 5s hook stitched seamlessly into Demo book visuals",
        "cost_label": "~$1.85 / reel",  # Veo is priced per second: a 5 s clip is $1.75 (REVIEW R45)
        "providers_any": ("cartesia",),
        "providers_all": ("veo",),
        "max_usd": 1.85,
    },
    {
        "id": "arcads_ugc",
        "label": "Arcads AI UGC Creator (Meta Ads Specialist)",
        "short": "Arcads UGC",
        "best_for": "Handheld talking-head creator UGC built specifically to scale 100s of Meta/FB ads",
        "cost_label": "~$2.00 / reel",
        "providers_any": (),
        "providers_all": ("arcads",),
        "max_usd": 2.50,
    },
    {
        "id": "heygen_ugc",
        "label": "HeyGen AI UGC Talking-Head Avatar",
        "short": "HeyGen UGC",
        "best_for": "Studio-grade realistic talking-head UGC presenter + Demo cutaway proof",
        "cost_label": "~$1.50 / reel",
        "providers_any": (),
        "providers_all": ("heygen",),
        "max_usd": 1.80,
    },
    {
        "id": "creatify_ugc",
        "label": "Creatify AI UGC Ad Generator",
        "short": "Creatify UGC",
        "best_for": "Script-to-UGC social ad videos optimized for Instagram Reels & Facebook Feeds",
        "cost_label": "~$1.50 / reel",
        "providers_any": (),
        "providers_all": ("creatify",),
        "max_usd": 1.80,
    },
]


class Beat(BaseModel):
    sec: str
    visual: str
    spoken: str
    overlay: str


class StudioConcept(BaseModel):
    thought: str
    archetype: str
    angle: str
    channel: str
    book: str
    chapter: int
    hook: str
    beats: list[Beat]
    cta: str
    caption: str
    title: str
    hook_id: str
    body_id: str
    cta_id: str


class StudioBatch(BaseModel):
    concepts: list[StudioConcept]


# ---- prompt management (Langfuse-first + editable override) ------------------------------------------------------------

def _prompt_key(app: str) -> str:
    return f"studio.prompt.{app}"


def prompt_info(conn, app: str, *, offline: bool = False) -> dict:
    """Resolve the Creative Studio prompt: owner override if saved, else live Langfuse prompt, else repo draft."""
    override = db.get_setting(conn, _prompt_key(app))
    base_text, version, base_source = "", None, "draft"
    try:
        base_text, version = llm.prompt_text(PROMPT, offline=offline)
        base_source = "langfuse" if version is not None else "draft"
    except llm.PromptUnavailable:
        base_text = ""
    if override and override.strip():
        return {"name": PROMPT, "text": override, "source": "custom", "base_source": base_source,
                "version": version, "has_override": True}
    return {"name": PROMPT, "text": base_text, "source": base_source, "base_source": base_source,
            "version": version, "has_override": False}




# ---- pluggable video engine catalog & quotes ---------------------------------------------------------------------------

def _engine_spec(engine_id: str) -> dict:
    spec = next((e for e in ENGINES if e["id"] == engine_id), None)
    if spec is None:
        raise ValueError(f"unknown video engine {engine_id!r}")
    return spec


def engine_catalog() -> list[dict]:
    """All supported video engines with live key-readiness status (env var names only, never secret values)."""
    out = []
    for e in ENGINES:
        missing: list[str] = []
        for pid in e["providers_all"]:
            s = sources.source(pid)
            if s and not sources.has_key(s):
                missing.append(s["env"])
        any_ok = True
        if e["providers_any"]:
            any_sources = [sources.source(pid) for pid in e["providers_any"]]
            any_ok = any(s and sources.has_key(s) for s in any_sources)
            if not any_ok:
                missing.append(" or ".join(s["env"] for s in any_sources if s and s.get("env")))
        out.append({**e, "ready": not missing and any_ok, "missing_keys": missing})
    return out


def engine_buys(engine_id: str) -> list[Buy]:
    """Exact quoted Buy entries for one reel rendered with `engine_id`."""
    _engine_spec(engine_id)
    buys: list[Buy] = []
    if engine_id in ("hybrid_local", "veo_hybrid"):
        vs = sources.source("cartesia") or {"unit_price": "about $0.05 a reel"}
        buys.append(Buy(provider="cartesia", what="voiceover narration for 1 UGC reel",
                        why="Natural spoken hook, body and CTA voiceover", unit_price=vs["unit_price"], max_usd=0.10))
    if engine_id == "veo_hybrid":
        s = sources.source("veo") or {"unit_price": "about $1.75 a 5s hook clip"}
        buys.append(Buy(provider="veo", what="1 AI UGC/B-roll hook clip (5s)",
                        why="Scroll-stopping opening hook stitched into Demo book visuals", unit_price=s["unit_price"], max_usd=pricing.veo_clip_usd(5)))  # priced per second (REVIEW R45)
    elif engine_id in ("heygen_ugc", "arcads_ugc", "creatify_ugc"):
        pid = engine_id.split("_")[0]
        s = sources.source(pid) or {"unit_price": "about $1.50 a reel"}
        buys.append(Buy(provider=pid, what=f"1 talking-head AI UGC reel via {pid}",
                        why="Realistic UGC creator video modeled on converting Meta/IG ads",
                        unit_price=s["unit_price"], max_usd=_engine_spec(engine_id)["max_usd"]))
    return buys


# ---- strategy brief & card builder -------------------------------------------------------------------------------------

def _slug(text: str, fallback: str = "item") -> str:
    clean = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (clean[:36] or fallback)


def studio_brief(conn, app: str, *, channels: list[str], engine: str, archetype: str, count: int, focus: str) -> dict:
    """Live context fed to the Creative Strategist brain so proposals target real funnel drops and winners."""
    cfg = reels.rcfg(app)
    books = []
    for b in cfg["books"]:
        try:
            info = reels.book_info(cfg, b["slug"])
            books.append({"slug": b["slug"], "theme": info["theme"], "chapters": info["chapters"]})
        except Exception:
            books.append({"slug": b["slug"], "theme": "habits", "chapters": {1: b["slug"]}})
    sb = state.scoreboard(conn, app)
    return {
        "app": app,
        "count": count,
        "channels": channels,
        "video_engine": engine,
        "requested_archetype": archetype,
        "owner_focus": focus,
        "funnel": state.funnel(conn, app),
        "scoreboard_numbers": [{"key": n["key"], "label": n["label"], "value": n["value"]} for n in sb["numbers"]],
        "winning_tags": reels.next_mix(conn, app, count),
        "lessons": missions.lessons(conn, app, 8),
        "upcoming_seasons": brain.seasons_near(app),
        "competitors": brain.competitor_watch(conn, app),
        "books": books,
        "allowed_claims": cfg["allowed_claims"] + checks.facts_allowed(conn, app),
        "ai_line": cfg["ai_line"],
        "banned": cfg["banned"],
    }


def build_studio_card(conn, app: str, concept: StudioConcept, *, engine: str, channels: list[str] | None = None) -> Card:
    """Turn one Creative Strategist concept into a reviewable, approval-gated Command Center Card."""
    cfg = reels.rcfg(app)
    ch_list = channels or [concept.channel if concept.channel in cfg["channels"] else "instagram"]
    ch_list = [c for c in ch_list if c in cfg["channels"]] or ["instagram"]
    judged = cfg["judged_channel"] if cfg["judged_channel"] in ch_list else ch_list[0]
    eligible = {b["slug"] for b in cfg["books"]}
    book_slug = concept.book if concept.book in eligible else next(iter(eligible))
    dressed_caption = reels.dress_caption(cfg, ch_list[0], concept.caption, book_slug.split("-", 1)[1] if "-" in book_slug else book_slug)
    theme = "habits"
    try:
        theme = reels.book_info(cfg, book_slug).get("theme") or "habits"
    except Exception:
        pass
    hook_id = _slug(concept.hook_id or concept.angle, "hook")
    body_id = _slug(concept.body_id or book_slug, "body")
    cta_id = _slug(concept.cta_id or concept.cta, "cta")
    tracking_slug = f"{hook_id[:16]}-{body_id[:12]}"
    creative = {
        "thought": concept.thought.strip(),
        "archetype": concept.archetype.strip(),
        "angle": concept.angle.strip(),
        "engine": engine,
        "engine_label": _engine_spec(engine)["short"],
        "book": book_slug,
        "chapter": max(1, int(concept.chapter or 1)),
        "theme": theme,
        "channel": ch_list[0],
        "channels": ch_list,
        "hook": concept.hook.strip(),
        "beats": [b.model_dump() for b in concept.beats],
        "cta": concept.cta.strip(),
        "caption": dressed_caption,
        "title": (concept.title or concept.hook)[:95],
        "matrix": {
            "hook_id": hook_id,
            "body_id": body_id,
            "cta_id": cta_id,
            "utm_content": f"{hook_id}__{body_id}__{cta_id}",
            "ct": f"meta-{tracking_slug}",
        },
    }
    sc = cfg["scoring"]
    lines = reels.watch_lines(conn, app, cfg["judged_channel"], *reels.format_range(app, cfg["default_formats"]), sc["default_baseline"])
    last = date.fromisoformat(db.iso()[:10]) + timedelta(days=sc["decide_after_days"])
    buys = engine_buys(engine)
    return Card(
        result=f"UGC Reel ({_engine_spec(engine)['short']}): {concept.angle[:72]}",
        lane="reels",
        theme=theme,
        why=concept.thought.strip(),
        cites=[],
        buys=buys,
        days=1,
        show_me_first=True,
        checks=STUDIO_CHECKS,
        lock_keys=[f"studio:{judged}:{hook_id[:20]}"],
        steps=[
            Step(type="studio.render", input={"creative": creative}),
            Step(type="studio.check"),
            Step(type="studio.book", input={"channels": ch_list, "count": 1}, publishes=True),
            Step(type="reels.measure", input={"when": "end", "after_hours": reels.STAGES[0], "stage": 0}),
            Step(type="reels.result", input={"when": "end", "after_hours": reels.STAGES[-1] + 1}),
        ],
        publishes=[Publish(channel=c, count=1) for c in ch_list],
        target_metric="reels.watch_ratio",
        min_sample=sc["min_views"],
        **lines,
        decide_on=last.isoformat(),
        creative=creative,
        template="studio.reel",
    )


def _template_card(conn, app: str, d: Draft) -> Card:
    """Allows the CEO agent to also pick studio.reel directly if desired."""
    cfg = reels.rcfg(app)
    book = (d.books or [cfg["books"][0]["slug"]])[0]
    ch = (d.channels or ["instagram"])[0]
    concept = StudioConcept(
        thought=d.why,
        archetype="ugc_confession",
        angle=d.title,
        channel=ch,
        book=book,
        chapter=1,
        hook=d.title,
        beats=[
            Beat(sec="0-3s", visual="Direct-to-camera hook", spoken=d.title, overlay=d.title),
            Beat(sec="3-16s", visual=f"Demo visual film scenes from {book}", spoken="See the core idea visually instead of skimming 300 pages.", overlay="Watch ideas stick visually"),
            Beat(sec="16-22s", visual="Demo app preview end-card", spoken="Start free with a preview in Demo.", overlay="Start free with a preview"),
        ],
        cta="Start free with a preview in Demo.",
        caption=f"{d.title}. Start free with a preview in Demo.",
        title=d.title,
        hook_id=_slug(d.title, "hook"),
        body_id=_slug(book, "body"),
        cta_id="start-free-preview",
    )
    return build_studio_card(conn, app, concept, engine="hybrid_local", channels=d.channels or [ch])


templates.register(Template(
    "studio.reel",
    "One high-converting UGC/hybrid reel proposed with full Thought, Hook, Storyboard and CTA; renders on Yes, previews video before posting, schedules via Postiz.",
    "Rendering that one reel inside the quoted cost, running claims and vision checks, showing you the preview, and scheduling to the listed channels after you approve the preview.",
    ("theme", "books", "channels", "title"),
    _template_card,
))


def propose(conn, app: str, *, channels: list[str] | None = None, engine: str = "hybrid_local",
            archetype: str = "auto", count: int = 2, focus: str = "", confirm: bool = False) -> dict:
    """Two-step cost-quoted Creative Strategist call that creates waiting approval cards with full blueprints."""
    count = max(1, min(MAX_COUNT, int(count or 1)))
    cfg = reels.rcfg(app)
    ch_list = [c for c in (channels or ["instagram"]) if c in cfg["channels"]] or ["instagram"]
    eng = next((e for e in engine_catalog() if e["id"] == engine), None)
    if eng is None:
        return {"ok": False, "confirm": confirm, "cards": [], "reason": f"Unknown video engine {engine!r}."}
    if not eng["ready"]:
        keys = ", ".join(eng["missing_keys"])
        return {"ok": False, "confirm": confirm, "cards": [],
                "reason": f"{eng['short']} needs {keys} in your env file first. Pick Hybrid Studio or Google Veo Hybrid to generate today, or add {keys}."}
    pinfo = prompt_info(conn, app, offline=not confirm)
    brief = studio_brief(conn, app, channels=ch_list, engine=engine, archetype=archetype, count=count, focus=focus.strip())
    if not confirm:
        model = config.cfg()["models"]["worker"]
        est = llm.worst_case_usd(model, len(pinfo["text"]) + len(json.dumps(brief, default=str)), 4000)
        return {"ok": True, "confirm": False, "worst_case_usd": round(est, 4), "cards": [],
                "prompt_source": pinfo["source"], "prompt_version": pinfo["version"],
                "reason": f"Brainstorming {count} full reel blueprint(s) costs at most ${est:.2f} (Claude). Press again to confirm."}
    r = llm.call("worker", user_content=json.dumps(brief, default=str), prompt_text=pinfo["text"],
                 prompt_name=PROMPT, schema=StudioBatch, app=app, label="studio.propose", conn=conn, max_tokens=4000)
    sb, known = state.scoreboard(conn, app), state.metric_ids(conn, app)
    proposed, rejected = [], []
    for concept in r.parsed.concepts[:count]:
        card = build_studio_card(conn, app, concept, engine=engine, channels=ch_list).from_source("Market", request=concept.angle, focus=focus, engine=engine)
        reasons = constitution.review(conn, app, card, sb, known)
        if reasons:
            missions.propose(conn, app=app, card=card, critic={"by": "code", "reasons": reasons}, status="rejected")
            rejected.append(reasons[0])
        else:
            mid = missions.propose(conn, app=app, card=card, critic={"by": "code", "reasons": []})
            proposed.append({"id": mid, "title": card.result})
    if not proposed:
        return {"ok": False, "confirm": True, "cards": [], "reason": rejected[0] if rejected else "No concept passed review."}
    return {"ok": True, "confirm": True, "cards": proposed, "cost_usd": round(r.cost_usd, 4),
            "prompt_source": pinfo["source"], "prompt_version": pinfo["version"], "reason": None}


# ---- pluggable video provider renderers --------------------------------------------------------------------------------

def _spoken_script(creative: dict) -> str:
    parts = [b.get("spoken", "").strip() for b in creative.get("beats") or [] if b.get("spoken")]
    if not parts:
        parts = [creative.get("hook", ""), creative.get("cta", "")]
    return " ".join(p for p in parts if p).strip()


def _veo_hook_clip(prompt_text: str, out_mp4: Path, client=None) -> float:
    """Generate a 5s vertical UGC/B-roll hook clip using Google Veo API (`GOOGLE_API_KEY`)."""
    key = config.secret("GOOGLE_API_KEY")
    base = "https://generativelanguage.googleapis.com/v1beta"
    with (client or httpx.Client(timeout=60)) as c:
        r = c.post(
            f"{base}/models/veo-2.0-generate-001:predictLongRunning",
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            json={"instances": [{"prompt": prompt_text}], "parameters": {"aspectRatio": "9:16", "durationSeconds": 5}},
        )
        if r.status_code >= 400:
            raise RuntimeError(f"Google Veo start returned {r.status_code}")
        op = r.json().get("name")
        if not op:
            raise RuntimeError("Google Veo returned no operation name")
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            st = c.get(f"{base}/{op}", headers={"x-goog-api-key": key})
            if st.status_code >= 400:
                raise RuntimeError(f"Google Veo poll returned {st.status_code}")
            body = st.json()
            if body.get("done"):
                samples = ((body.get("response") or {}).get("generateVideoResponse") or {}).get("generatedSamples") or []
                uri = (samples[0].get("video") or {}).get("uri") if samples else None
                if not uri:
                    raise RuntimeError("Google Veo finished without a video URI")
                vid = c.get(uri, headers={"x-goog-api-key": key}, follow_redirects=True)
                if vid.status_code >= 400:
                    raise RuntimeError(f"Google Veo download returned {vid.status_code}")
                out_mp4.write_bytes(vid.content)
                return pricing.veo_clip_usd(5)
            time.sleep(5)
    raise RuntimeError("Google Veo timed out after 300s")


def _external_ugc_render(provider: str, script: str, creative: dict, out_mp4: Path, client=None) -> float:
    """Pluggable talking-head AI UGC renderer for HeyGen, Arcads, or Creatify."""
    with (client or httpx.Client(timeout=60)) as c:
        if provider == "heygen":
            key = config.secret("HEYGEN_API_KEY")
            hdr = {"X-Api-Key": key, "Content-Type": "application/json"}
            r = c.post("https://api.heygen.com/v2/video/generate", headers=hdr, json={
                "video_inputs": [{"character": {"type": "avatar", "avatar_id": "default"},
                                  "voice": {"type": "text", "input_text": script}}],
                "dimension": {"width": 1080, "height": 1920},
            })
            if r.status_code >= 400:
                raise RuntimeError(f"HeyGen generate returned {r.status_code}")
            vid_id = (r.json().get("data") or {}).get("video_id")
            deadline = time.monotonic() + 600
            while time.monotonic() < deadline:
                st = c.get("https://api.heygen.com/v1/video_status.get", headers=hdr, params={"video_id": vid_id})
                data = st.json().get("data") or {}
                if data.get("status") == "completed" and data.get("video_url"):
                    out_mp4.write_bytes(c.get(data["video_url"], follow_redirects=True).content)
                    return 1.50
                if data.get("status") == "failed":
                    raise RuntimeError(f"HeyGen failed: {data.get('error')}")
                time.sleep(5)
            raise RuntimeError("HeyGen timed out")
        if provider == "arcads":
            key = config.secret("ARCADS_API_KEY")
            hdr = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
            r = c.post("https://api.arcads.ai/v1/videos", headers=hdr, json={
                "script": script, "aspect_ratio": "9:16", "title": creative.get("angle", "Demo UGC"),
            })
            if r.status_code >= 400:
                raise RuntimeError(f"Arcads returned {r.status_code}")
            body = r.json()
            url = body.get("video_url") or (body.get("data") or {}).get("video_url")
            if not url:
                raise RuntimeError("Arcads response did not contain a completed video_url")
            out_mp4.write_bytes(c.get(url, follow_redirects=True).content)
            return 2.00
        if provider == "creatify":
            key = config.secret("CREATIFY_API_KEY")
            hdr = {"X-API-KEY": key, "Content-Type": "application/json"}
            r = c.post("https://api.creatify.ai/api/lipsyncs/", headers=hdr, json={
                "text": script, "aspect_ratio": "9x16",
            })
            if r.status_code >= 400:
                raise RuntimeError(f"Creatify returned {r.status_code}")
            body = r.json()
            url = body.get("output") or body.get("video_url")
            if not url:
                raise RuntimeError("Creatify response did not contain an output video URL")
            out_mp4.write_bytes(c.get(url, follow_redirects=True).content)
            return 1.50
    raise ValueError(f"unsupported UGC provider {provider!r}")


def _compose_hybrid(cfg: dict, info: dict, creative: dict, voice_mp3: Path, final: Path, hook_clip: Path | None = None) -> None:
    """Build a crisp 1080x1920 vertical reel: optional Veo hook clip + real Demo book film visual proof + voiceover + burned-in hook/CTA captions."""
    spec = {
        "book": info["slug"],
        "chapter": creative.get("chapter", 1) if creative.get("chapter", 1) in info["chapters"] else next(iter(info["chapters"])),
        "format": "text_hook",
        "hook_text": creative["hook"],
        "on_screen_lines": [b.get("overlay") or b.get("spoken", "")[:60] for b in (creative.get("beats") or [])[1:4]] or [creative["cta"]],
    }
    base_video = final.parent / "base.mp4"
    cut = reels._cut_spec(cfg, info, spec, base_video)
    spec_path = final.parent / "spec.json"
    spec_path.write_text(json.dumps(cut, indent=1))
    reels._run(["python3", cfg["tools"]["promo_cut"], str(spec_path)])
    if hook_clip and hook_clip.is_file():
        concat_list = final.parent / "concat.txt"
        norm_hook = final.parent / "hook_norm.mp4"
        reels._run(["ffmpeg", "-y", "-i", str(hook_clip),
                    "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30",
                    "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(norm_hook)])
        concat_list.write_text(f"file '{norm_hook}'\nfile '{base_video}'\n")
        merged = final.parent / "merged.mp4"
        reels._run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c:v", "libx264", "-an", str(merged)])
        src_video = merged
    else:
        src_video = base_video
    reels._run(["ffmpeg", "-y", "-i", str(src_video), "-i", str(voice_mp3),
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-shortest", str(final)])


@jobs.handler("studio.render", gated=True)
def render_studio(ctx: jobs.Ctx) -> dict:
    """Render one approved Studio blueprint into a vertical 1080x1920 MP4 using the selected pluggable provider."""
    app, mid = ctx.job["app"], ctx.job["mission_id"]
    cfg = reels.rcfg(app)
    creative = ctx.input["creative"]
    engine = creative.get("engine", "hybrid_local")
    script = _spoken_script(creative)
    asset_id = f"{mid}-d1-0"
    work = config.ROOT / cfg["render_dir"] / mid / asset_id
    final = config.ROOT / cfg["render_dir"] / mid / f"{asset_id}.mp4"
    if ctx.dry_run:
        return {"would_render": asset_id, "engine": engine, "buys": [b.model_dump() for b in engine_buys(engine)], "script_chars": len(script)}
    info = reels.book_info(cfg, creative["book"])
    work.mkdir(parents=True, exist_ok=True)
    ctx.conn.execute(
        "INSERT OR IGNORE INTO asset(id,app,kind,theme,mission_id,title,path,tags,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (asset_id, app, "reel", creative.get("theme"), mid, creative["hook"], None,
         json.dumps({
             "spec": {
                 "book": creative["book"], "chapter": creative["chapter"], "format": engine,
                 "theme": creative.get("theme") or "habits", "hook_text": creative["hook"],
                 "on_screen_lines": [b.get("overlay", "") for b in creative.get("beats") or [] if b.get("overlay")],
                 "posts": [{"channel": c, "caption": reels.dress_caption(cfg, c, creative.get("caption") or "", creative["book"].split("-", 1)[1] if creative.get("book") and "-" in creative["book"] else None, asset_id), "title": creative["title"]} for c in creative.get("channels") or [creative["channel"]]],
             },
             "tags": {
                 "hook_type": creative.get("archetype", "ugc"),
                 "pacing": "ugc",
                 "topic": creative.get("angle", ""),
                 "archetype": creative.get("archetype", "ugc"),
                 "engine": engine,
                 "matrix": creative.get("matrix") or {},
             },
             "creative": creative,
             "spoken_script": script,
         }), "written", db.iso()),
    )
    if engine in ("hybrid_local", "veo_hybrid"):
        voice_mp3 = work / "voice.mp3"
        def do_voice():
            with money.paid_call(ctx.conn, "cartesia", 0.10, app=app, mission_id=mid, job_id=ctx.job["id"], label="studio voice") as t:
                usd = adapters.cartesia(script, voice_mp3, adapters.DEFAULT_VOICE)
                t.settle(usd, {"what": "studio voice"})
            return {"file": str(voice_mp3), "usd": usd}
        jobs.external_write(ctx, f"studio:voice:{asset_id}", do_voice, lambda: {"file": str(voice_mp3)} if voice_mp3.is_file() else None)
        hook_clip = None
        if engine == "veo_hybrid":
            hook_clip = work / "veo_hook.mp4"
            hook_prompt = f"Vertical 9:16 handheld UGC reel opening scene: {(creative.get('beats') or [{}])[0].get('visual', creative['hook'])}. Natural lighting, authentic modern creator feel."
            def do_veo():
                with money.paid_call(ctx.conn, "veo", pricing.veo_clip_usd(5), app=app, mission_id=mid, job_id=ctx.job["id"], label="studio veo hook") as t:
                    usd = _veo_hook_clip(hook_prompt, hook_clip)  # a clip that fails or times out may still be billed: its reservation stays
                    t.settle(usd, {"what": "studio veo hook"})
                return {"file": str(hook_clip), "usd": usd}
            jobs.external_write(ctx, f"studio:veo:{asset_id}", do_veo, lambda: {"file": str(hook_clip)} if hook_clip.is_file() else None)
        _compose_hybrid(cfg, info, creative, voice_mp3, final, hook_clip=hook_clip)
    else:
        pid = engine.split("_")[0]
        def do_ugc():
            with money.paid_call(ctx.conn, pid, float(_engine_spec(engine)["max_usd"]), app=app, mission_id=mid, job_id=ctx.job["id"], label=f"studio {pid}") as t:
                usd = _external_ugc_render(pid, script, creative, final)
                t.settle(usd, {"what": f"studio {pid}"})
            return {"file": str(final), "usd": usd}
        jobs.external_write(ctx, f"studio:{pid}:{asset_id}", do_ugc, lambda: {"file": str(final)} if final.is_file() else None)

    made_ok = final.is_file()
    why = checks.media_ok(final, 10, 90)
    reels._update(
        ctx.conn, asset_id, "held" if why else "rendered",
        reasons=why,
        length_s=round(checks.probe(final)["duration"], 2) if made_ok else None,
        sha=checks.file_sha(final) if made_ok else None,
        poster3=str(info["poster3"]), poster9=str(info["poster9"]),
    )
    ctx.conn.execute("UPDATE asset SET path=? WHERE id=?", (str(final), asset_id))
    return {"asset": asset_id, "engine": engine, "status": "held" if why else "rendered", "file": str(final)}


@jobs.handler("studio.check", gated=True)
def check_studio(ctx: jobs.Ctx) -> dict:
    """Verify video quality, captions, claims on spoken script + beats + hook, 4-frame vision, and no re-uploads."""
    app, cfg = ctx.job["app"], reels.rcfg(ctx.job["app"])

    def one(a) -> list[str]:
        t = json.loads(a["tags"])
        spec = t["spec"]
        why = checks.media_ok(a["path"], 10, 90)
        for ch, text in reels.captions(spec).items():
            why += checks.caption_ok(ch, text, reels.titles(spec).get(ch), cfg["ai_line"], cfg["domains"], cfg["banned"])
        allowed = cfg["allowed_claims"] + checks.facts_allowed(ctx.conn, app)
        texts = [spec["hook_text"], *spec.get("on_screen_lines", []), *reels.captions(spec).values(), *reels.titles(spec).values()]
        said = (t.get("spoken_script") or "").strip()
        if said:
            texts.append(said)
        else:
            why.append("no spoken script to check claims")
        why += checks.claims_ok(texts, allowed, cfg["claims_scan"], config.ROOT / cfg["render_dir"] / a["mission_id"] / "claims")
        if not ctx.dry_run and a["path"] and Path(a["path"]).is_file():
            why += reels._vision(ctx.conn, app, a["mission_id"], Path(a["path"]), spec)
        return why + checks.not_reupload(ctx.conn, app, a["id"])

    return reels.run_checks(ctx, one, "studio reel", "rendered", "checked")


@jobs.handler("studio.book", gated=True)
def book_studio(ctx: jobs.Ctx) -> dict:
    """Schedule the preview-approved Studio reel on the connected channels via Postiz."""
    cfg, channels = reels.rcfg(ctx.job["app"]), ctx.input["channels"]
    plan = reels.plan_booking(ctx.conn, ctx.job["app"], cfg, channels, reels._assets(ctx, "checked"), reels._now())
    if ctx.dry_run:
        return reels.dry_booking(cfg, plan)
    return {"booked": len(plan), "ids": reels.commit(ctx, cfg, plan, channels)} if plan else {"booked": 0}
