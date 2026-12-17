"""Model slots. A unit asks for a capability; the step's settings say who answers it. No unit names a vendor in its code.

  text    anthropic (Claude) or openai (GPT)   llm.call: the prompt by name from Langfuse, the reply checked against the unit's schema
  vision  anthropic (Claude)                   llm.call with pictures: the judge that picks the best candidate
  image   openai (GPT image)                   images.generate, inside the card's openai quote
  speech  cartesia                             one text-to-speech call, inside the card's cartesia quote

Every slot answers in one of three modes, with the same contract, so a unit never knows which one ran it:
  live      the real provider: a card's step, or a paid try the owner accepted (spend recorded, inside the quote)
  rehearse  free stand-ins that make real files: a text unit's own stand-in reply, a plain picture with the scene's words, a tone as long as the
            narration would take to say. Code units run for real on them, so a whole flow runs end to end, locally, for $0.
  dry       nothing is called: `Would` is raised with the exact request and its worst cost
Adding a provider is one `Adapter` line in ADAPTERS with its call and worst-cost functions."""
import json
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

import httpx

from cc import config, images, jobs, llm, money, openai_api, pricing, proc

CAPABILITIES = {"text": "Writes or reads text (a script, an outline, a judgment)", "vision": "Looks at pictures and answers",
                "image": "Draws a picture", "speech": "Reads text aloud"}
Mode = Literal["live", "rehearse", "dry"]
SPEECH_MODEL = "sonic-3.6"
SPEECH_WORST = 0.02  # the most one narration call (one scene) may cost on Cartesia
DEFAULT_VOICE = "a0e99841-438c-4a64-b679-ae501e7d6091"


class Would(Exception):
    """A dry run reached a paid or model call: what would be sent, and its worst cost."""

    def __init__(self, capability: str, provider: str, model: str, request: dict, worst_usd: float):
        super().__init__(f"{capability} on {provider}")
        self.out = {"capability": capability, "provider": provider, "model": model, "request": request, "worst_usd": round(worst_usd, 4)}


class Refused(jobs.NotSent):
    """A provider answered no (HTTP 4xx other than a timeout): nothing was made or billed, so the step may run again once fixed."""
    not_billed = True


@dataclass
class Rt:
    """Where a unit runs: the workspace, the card and job (None for a try), the mode, and a folder for its files."""
    conn: Any
    app: str
    mode: Mode
    work: Path
    mission_id: str | None = None
    ctx: jobs.Ctx | None = None                       # in a card: external writes are made once, and the quote is the card's
    accept_usd: float = 0.0                           # a live try: the most the owner accepted for it
    spent: list[dict] = field(default_factory=list)  # what this run cost, per call

    @property
    def job_id(self) -> str | None:
        return self.ctx.job["id"] if self.ctx else None

    def left(self, provider: str) -> float:
        """What this provider may still cost: the card's quote less its spend, or what the owner accepted for a try."""
        if self.mission_id:
            from cc import reels
            return max(reels._quoted_left(self.conn, self.mission_id, provider), 0.0)
        return max(self.accept_usd - sum(s["usd"] for s in self.spent), 0.0)

    def once(self, key: str, do: Callable[[], dict], done: Callable[[], dict | None]) -> dict:
        """A paid call made once: in a card, through the job's external-write receipt (a retry never pays twice); in a try, straight."""
        if self.ctx is not None:
            return jobs.external_write(self.ctx, key, do, done)
        return done() or do()


@dataclass(frozen=True)
class Adapter:
    capability: str
    provider: str
    models: tuple[str, ...]                         # the choices, the default first
    source: str | None                              # the sources.yaml id whose quote it spends; None: inside the card's Claude limit
    worst: Callable[[str, dict], float]             # (model, request) -> the most one call may cost
    call: Callable[..., dict | Any]                 # (rt, model, key, **request) -> the result
    retired: tuple[str, ...] = ()                   # models the provider turned off: a saved step or card naming one gets the default


# ---- live calls ------------------------------------------------------------------------------------------------------------

@contextmanager
def _model(model: str):
    tok = llm.MODELS.set({**llm.MODELS.get(), "worker": model})
    try:
        yield
    finally:
        llm.MODELS.reset(tok)


def _text(rt: Rt, model: str, key: str, *, prompt: str, payload: dict, schema=None, label: str = "", max_tokens: int = 8000, **_):
    with _model(model):
        return llm.call("worker", user_content=json.dumps(payload, default=str), prompt_name=prompt, schema=schema, app=rt.app, mission_id=rt.mission_id,
                        job_id=rt.job_id, label=label or prompt, conn=rt.conn, max_tokens=max_tokens).parsed


def _vision(rt: Rt, model: str, key: str, *, prompt: str, payload: dict, pictures: list[str], schema=None, label: str = "", **_):
    shots = [("image/png" if p.endswith(".png") else "image/jpeg", Path(p).read_bytes()) for p in pictures]
    with _model(model):
        return llm.call("worker", user_content=json.dumps(payload, default=str), prompt_name=prompt, schema=schema, images=shots, app=rt.app,
                        mission_id=rt.mission_id, job_id=rt.job_id, label=label or prompt, conn=rt.conn, max_tokens=2000).parsed


def _image(rt: Rt, model: str, key: str, *, prompt: str, out: str, size: str, quality: str, label: str = "", **_):
    png = Path(out)

    def draw():
        try:
            r = images.generate(rt.conn, prompt, png, mission_id=rt.mission_id, max_usd=rt.left("openai"), size=size, quality=quality,
                                model=model or None, app=rt.app, job_id=rt.job_id, label=label or "picture")
        except openai_api.NotAllowed as e:
            raise jobs.PauseMission(f"the picture cannot be drawn: {e}") from None
        rt.spent.append({"provider": "openai", "usd": r["cost_usd"], "what": label})
        return {"path": r["path"], "usd": r["cost_usd"], "model": r["model"]}
    return rt.once(key, draw, lambda: {"path": str(png)} if png.is_file() else None)


def cartesia(text: str, out: Path, voice_id: str, model: str = SPEECH_MODEL, http=None) -> float:
    """One Cartesia text-to-speech call; returns the estimated cost: 1 credit a character, $0.05 per 1,000 on the $5 plan."""
    r = (http or httpx).post("https://api.cartesia.ai/tts/bytes",
                             headers={"Authorization": f"Bearer {config.secret('CARTESIA_API_KEY')}", "Cartesia-Version": "2026-08-14",
                                      "Content-Type": "application/json"},
                             json={"model_id": model, "transcript": text, "voice": voice_id,
                                   "output_format": {"container": "mp3", "bit_rate": 128000, "sample_rate": 44100}}, timeout=60)
    if 400 <= r.status_code < 500 and r.status_code != 408:  # 408: the request timed out, so it may have been made
        raise Refused(f"Cartesia refused the voice: HTTP {r.status_code}")
    if r.status_code >= 400:
        raise RuntimeError(f"Cartesia failed: HTTP {r.status_code}")
    if len(r.content) < 1000:
        raise RuntimeError("Cartesia answered with no audio")
    out.write_bytes(r.content)
    return round(max(0.01, len(text) / 1000 * 0.05), 4)


def _speech(rt: Rt, model: str, key: str, *, text: str, out: str, voice: str, label: str = "", **_):
    mp3 = Path(out)

    def say():
        if rt.left("cartesia") + 0.005 < SPEECH_WORST:
            raise jobs.PauseMission(f"a narration may cost up to ${SPEECH_WORST:.2f} and less than that is left for cartesia")
        with money.paid_call(rt.conn, "cartesia", SPEECH_WORST, app=rt.app, mission_id=rt.mission_id, job_id=rt.job_id, label=label or "narration") as t:
            usd = cartesia(text, mp3, voice, model)
            t.settle(usd, {"what": label or "narration"})
        rt.spent.append({"provider": "cartesia", "usd": usd, "what": label})
        return {"path": str(mp3), "usd": usd}
    return rt.once(key, say, lambda: {"path": str(mp3)} if mp3.is_file() else None)


def _picture_worst(model: str, req: dict) -> float:
    q = req.get("quality", "low")
    try:
        return round(pricing.estimate_image(model or "gpt-image-2.6-sunburst", 1200, q, 1), 4)
    except (KeyError, ValueError):
        return {"low": 0.05, "medium": 0.10, "high": 0.30}.get(q, 0.30)


def _openai_text_worst(model: str, req: dict) -> float:
    try:
        return openai_api._worst_text(model.removeprefix("openai:"), len(json.dumps(req.get("payload") or {})) + 6000, req.get("max_tokens", 8000), 0)
    except Exception:
        return 0.25


ADAPTERS: dict[tuple[str, str], Adapter] = {(a.capability, a.provider): a for a in (
    Adapter("text", "anthropic", ("claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"), None, lambda m, r: 0.0, _text),
    Adapter("text", "openai", ("openai:gpt-5.4", "openai:gpt-5.4-mini"), "openai", _openai_text_worst, _text),
    Adapter("vision", "anthropic", ("claude-sonnet-5-5", "claude-opus-5-5"), None, lambda m, r: 0.0, _vision),
    Adapter("image", "openai", ("gpt-image-2.6-sunburst", "gpt-image-2.6-flare", "gpt-image-2.5-sunburst", "gpt-image-2.5-flare", "gpt-image-2"), "openai",
            _picture_worst, _image),
    Adapter("speech", "cartesia", (SPEECH_MODEL,), "cartesia", lambda m, r: SPEECH_WORST, _speech, retired=("sonic-2",)),
)}


def choices(capability: str) -> list[dict]:
    """Who can answer a capability, and their models: the step's model picker."""
    return [{"provider": a.provider, "models": list(a.models), "source": a.source} for a in ADAPTERS.values() if a.capability == capability]


def resolve(capability: str, choice: dict | None) -> tuple[Adapter, str]:
    """The adapter and model a step chose (or the capability's first, by default). Raises ValueError in plain words."""
    choice = choice or {}
    provider = choice.get("provider") or next(a.provider for a in ADAPTERS.values() if a.capability == capability)
    a = ADAPTERS.get((capability, provider))
    if a is None:
        raise ValueError(f"{provider} cannot do {capability}. Choose one of: {', '.join(c['provider'] for c in choices(capability))}.")
    model = choice.get("model")
    if not model or model in a.retired:
        model = a.models[0]
    if model not in a.models:
        raise ValueError(f"{model} is not a {provider} model for {capability}. Choose one of: {', '.join(a.models)}.")
    return a, model


# ---- rehearsal stand-ins: free, local, real files ---------------------------------------------------------------------------

COLORS = ("0x2b4a6f", "0x6f4a2b", "0x2b6f4a", "0x5a2b6f", "0x6f2b3c", "0x3c6f2b")


def _ff(*args: str) -> None:
    proc.run(["ffmpeg", "-v", "error", "-y", *args], timeout=120)


def rehearse_image(out: str, prompt: str, size: str = "1024x1536", seed: int = 0, **_) -> dict:
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    _ff("-f", "lavfi", "-i", f"color=c={COLORS[seed % len(COLORS)]}:s={size}", "-frames:v", "1", out)
    return {"path": out, "usd": 0.0, "model": "rehearsal"}


def speech_seconds(text: str) -> float:
    """How long the words take to say at an easy pace (about 2.6 words a second)."""
    return round(max(1.2, len(text.split()) / 2.6), 2)


def rehearse_speech(out: str, text: str, **_) -> dict:
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    _ff("-f", "lavfi", "-i", f"sine=f=220:d={speech_seconds(text)}", "-af", "volume=0.15", out)
    return {"path": out, "usd": 0.0}


def ask(rt: Rt, capability: str, choice: dict | None, key: str, *, stand_in: Callable[[], Any] | None = None, **request) -> Any:
    """One call for a unit: live, rehearsed or dry, by the run's mode. `stand_in` is a text or vision unit's own rehearsal reply."""
    a, model = resolve(capability, choice)
    if rt.mode == "dry":
        shown = {k: (v if not isinstance(v, (dict, list)) or len(json.dumps(v, default=str)) < 4000 else f"({len(json.dumps(v, default=str))} characters)")
                 for k, v in request.items() if k != "schema"}
        raise Would(capability, a.provider, model, shown, a.worst(model, request))
    if rt.mode == "rehearse":
        if capability == "image":
            return rehearse_image(**request)
        if capability == "speech":
            return rehearse_speech(**request)
        if stand_in is None:
            raise ValueError(f"this unit has no rehearsal reply for {capability}")
        return stand_in()
    return a.call(rt, model, key, **request)
