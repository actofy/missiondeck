"""OpenAI as a second provider: text with optional web search (Responses API), images (Images API), and the models the key's project allows.

Off while the effective OpenAI budget is zero. Every paid call goes through `_gate` first (stop switch, cap, price known,
month spend + worst case under the cap) and is billed into `spend` with provider `openai` from the shared provider rate catalog.
`GET /v1/models` is free and is the only call made without a gate. The key is read by name and never returned or logged.
No model is assumed available: the project's own list decides (a project key with no allowed models lists none)."""
import base64
import time

import httpx

from cc import pricing, config, db, llm

BASE = "https://api.openai.com/v1"
CACHE_S = 600
RECHECK_S = 30  # a model missing from the kept list is asked about again after this long (`allows`)
TIMEOUT = 120

_CACHE: dict = {"at": 0.0, "models": None, "error": None}


class NotAllowed(Exception):
    """OpenAI is off, or this model is unpriced or not allowed by the project. The sentence is for the owner."""


class RunMax(Exception):
    """The next call's worst case would pass the maximum the caller was given (a card's quote or a run's maximum)."""


def cap_usd(conn=None) -> float:
    return pricing.cap_usd("openai", conn)


def _http(client) -> httpx.Client:
    return client or httpx.Client(timeout=TIMEOUT)


def _headers() -> dict:
    return {"Authorization": f"Bearer {config.secret('OPENAI_API_KEY')}"}


def _fail(what: str, e: Exception) -> RuntimeError:
    return RuntimeError(config.redact(f"OpenAI {what} failed: {type(e).__name__}: {e}"))


# ---- the models this key's project allows ------------------------------------------------------------------------------

def allowed_models(client=None, *, refresh: bool = False) -> list[str]:
    """Model ids the project allows, kept 10 minutes. [] when the key is missing, the call fails or the project allows none
    (`models_error()` says which). Free call."""
    if not refresh and _CACHE["at"] and time.monotonic() - _CACHE["at"] < CACHE_S:
        return list(_CACHE["models"] or [])
    models, error = [], None
    if not config.secret_or_none("OPENAI_API_KEY"):
        error = "no OPENAI_API_KEY saved"
    else:
        try:
            r = _http(client).get(f"{BASE}/models", headers=_headers(), timeout=8)
            r.raise_for_status()
            models = sorted({m["id"] for m in r.json().get("data", []) if m.get("id")})
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            error = config.redact(f"could not read the list: {type(e).__name__}")
    _CACHE.update(at=time.monotonic(), models=models, error=error)
    return list(models)


def allows(model: str, client=None) -> bool:
    """Whether the key's project allows `model`. A model missing from the kept list is asked about again (at most every RECHECK_S), so a model
    the owner has just allowed in the dashboard counts at once, not after the list's 10 minutes."""
    if model in allowed_models(client):
        return True
    if time.monotonic() - _CACHE["at"] >= RECHECK_S:
        return model in allowed_models(client, refresh=True)
    return False


def forget() -> None:
    _CACHE.update(at=0.0, models=None, error=None)


def models_error() -> str | None:
    return _CACHE["error"]


def prices() -> dict:
    return pricing.RATES["openai"]


def priced_models(kind: str = "text") -> dict[str, list]:
    return {k: v for k, v in (prices().get(kind) or {}).items()}


def usable_models(kind: str = "text", client=None, *, conn=None) -> list[str]:
    """Allowed by the project AND priced here, in config order. Empty while the cap is 0."""
    if cap_usd(conn) <= 0:
        return []
    allowed = set(allowed_models(client))
    return [m for m in priced_models(kind) if m in allowed]


def pick(use: str, client=None, *, conn=None) -> str | None:
    """The model for `use` ("search" or "image"): the first of `openai_prefer.<use>` that is usable, else the cheapest usable one
    (for search, never a nano). None when nothing is usable."""
    kind = "image" if use == "image" else "text"
    ok = usable_models(kind, client, conn=conn)
    for m in (config.cfg().get("openai_prefer") or {}).get(use) or []:
        if m in ok:
            return m
    pool = [m for m in ok if not (use == "search" and "nano" in m)]
    return min(pool, key=lambda m: priced_models(kind)[m][-1]) if pool else None


def why_off(client=None, *, conn=None) -> str | None:
    """Why OpenAI cannot be used right now, in words; None when it can."""
    if not config.secret_or_none("OPENAI_API_KEY"):
        return "Needs an OpenAI key (OPENAI_API_KEY)"
    if cap_usd(conn) <= 0:
        return "OpenAI is off: its monthly limit in Settings is zero"
    allowed = allowed_models(client)
    if not allowed:
        return models_error() or ("The key works but its project allows no models: in the OpenAI dashboard, Project > Limits > allow models")
    if not usable_models("text", client, conn=conn) and not usable_models("image", client, conn=conn):
        return "The project allows models, but none has a price in the rate catalog"
    return None


# ---- the gate and the bill ----------------------------------------------------------------------------------------------

text_cost = pricing.openai_cost


def _worst_text(model: str, chars: int, max_tokens: int, searches: int) -> float:
    return pricing.estimate_text("openai", model, chars, max_tokens, searches)


def _worst_image(model: str, chars: int, quality: str, n: int) -> float:
    try:
        return pricing.estimate_image(model, chars, quality, n)
    except ValueError as e:
        raise NotAllowed(str(e)) from e


def model_problem(kind: str, model: str, client=None) -> str | None:
    """Why `model` cannot answer a `kind` ("text" or "image") call, in the owner's words; None when it can. The gate before every call and the
    check before a card's yes (cc/preflight.py) both ask this, so a card that cannot draw or write is stopped before it is approved."""
    if model not in priced_models(kind):
        return f"{model} has no price in the {kind} rate catalog, so it is refused"
    if not allows(model, client):
        return f"{model} is not allowed by the OpenAI project: in the dashboard, Project > Limits > allow it"
    return None


def can_call(conn, kind: str, model: str, client=None) -> str | None:
    """Why a card's step could not call `model` now (OpenAI's budget is zero, or `model_problem`), in words; None when it can."""
    if cap_usd(conn) <= 0:
        return "OpenAI is off: its monthly budget in Settings is zero"
    return model_problem(kind, model, client)


def gate(conn, kind: str, model: str, worst: float, max_usd: float | None = None, client=None) -> None:
    """Before EVERY paid call: stop switch, cap on, model priced, project allows it, month spend + worst case under the cap, and under `max_usd`."""
    if db.get_setting(conn, "stop") == "1":
        raise llm.Stopped("stop switch is on")
    cap = cap_usd(conn)
    if cap <= 0:
        raise llm.CapExceeded("openai cap $0.00: OpenAI is off until you set a positive OpenAI budget in Settings")
    if why := model_problem(kind, model, client):
        raise NotAllowed(why)
    spent = db.month_spend(conn, "openai")
    if spent + worst > cap:
        raise llm.CapExceeded(f"openai cap ${cap:.2f}: spent ${spent:.2f} + worst case ${worst:.2f}")
    if max_usd is not None and worst > max_usd:
        raise RunMax(f"the next call could cost ${worst:.2f}, over the ${max_usd:.2f} left")


def _bill(conn, model: str, usd: float, detail: dict, meta: dict) -> None:
    db.add_spend(conn, "openai", usd, detail={"model": model, **detail}, **meta)
    if meta.get("mission_id"):
        from cc import ledger
        ledger.emit(conn, meta["mission_id"], "model", f"openai ({model}): {meta.get('label') or 'call'}, ${usd:.4f}",
                    job_id=meta.get("job_id"), cost=usd, data={"model": model, "provider": "openai"})


def _post(client, path: str, body: dict) -> dict:
    try:
        r = _http(client).post(f"{BASE}{path}", headers=_headers(), json=body, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise _fail(path, e) from None


# ---- text ---------------------------------------------------------------------------------------------------------------

def respond(conn, model: str, *, user_content: str, system: str = "", max_tokens: int = 2000, web_search: bool = False, max_searches: int = 3,
            app=None, mission_id=None, job_id=None, label="", max_usd: float | None = None, dry_run: bool = False, json_mode: bool = False,
            client=None) -> dict:
    """One Responses API call. Returns {text, cited, usage, cost_usd, model, dry_run}; `cited` is [{url, title}] from the search annotations.
    Billed into `spend` (provider openai). `max_usd` is the most this call may cost in the worst case (a card's quote)."""
    model = model.removeprefix("openai:")
    meta = dict(app=app, mission_id=mission_id, job_id=job_id or llm.JOB_ID.get(), label=label)
    searches = max_searches if web_search else 0
    worst = _worst_text(model, len(system) + len(user_content), max_tokens, searches) if model in priced_models("text") else 0.0
    gate(conn, "text", model, worst, max_usd, client)
    if dry_run:
        return {"text": None, "cited": [], "usage": {}, "cost_usd": worst, "model": model, "dry_run": True}
    body: dict = {"model": model, "input": user_content, "max_output_tokens": max_tokens, "store": False}
    if system:
        body["instructions"] = system
    if web_search:
        body["tools"] = [{"type": "web_search"}]
        body["max_tool_calls"] = max_searches
    if json_mode:
        body["text"] = {"format": {"type": "json_object"}}
    data = _post(client, "/responses", body)
    usage = data.get("usage") or {}
    n_search = sum(1 for o in data.get("output") or [] if o.get("type") == "web_search_call")
    cost = text_cost(model, usage, n_search)
    served = data.get("model") or model
    _bill(conn, served, cost, {"usage": usage, "web_searches": n_search, "priced_model": model}, meta)
    if data.get("status") == "incomplete" and (data.get("incomplete_details") or {}).get("reason") == "max_output_tokens":
        raise llm.Truncated(f"hit max_tokens={max_tokens}; output discarded")
    text, cited = "", []
    for block in data.get("output") or []:
        for part in block.get("content") or []:
            if part.get("type") == "refusal":
                raise llm.Refused(f"refused: {str(part.get('refusal'))[:200]}")
            if part.get("text"):
                text += part["text"]
            for a in part.get("annotations") or []:
                if a.get("url"):
                    cited.append({"url": a["url"], "title": a.get("title") or ""})
    return {"text": text, "cited": cited, "usage": usage, "cost_usd": cost, "model": served, "dry_run": False}


# ---- images -------------------------------------------------------------------------------------------------------------

image_cost = pricing.image_cost


def draw(conn, model: str, prompt: str, *, size: str, quality: str, n: int = 1, app=None, mission_id=None, job_id=None, label="",
         max_usd: float | None = None, dry_run: bool = False, client=None) -> dict:
    """One Images API call. Returns {images: [bytes], usage, cost_usd, model, dry_run}. Gated and billed like text."""
    model = model.removeprefix("openai:")
    meta = dict(app=app, mission_id=mission_id, job_id=job_id or llm.JOB_ID.get(), label=label)
    worst = _worst_image(model, len(prompt), quality, n) if model in priced_models("image") else 0.0
    gate(conn, "image", model, worst, max_usd, client)
    if dry_run:
        return {"images": [], "usage": {}, "cost_usd": worst, "model": model, "dry_run": True}
    data = _post(client, "/images/generations", {"model": model, "prompt": prompt, "size": size, "quality": quality, "n": n})
    usage = data.get("usage") or {}
    cost = image_cost(model, usage, n)
    _bill(conn, model, cost, {"usage": usage, "size": size, "quality": quality, "n": n}, meta)
    try:
        images = [base64.b64decode(d["b64_json"]) for d in data.get("data") or []]
    except (KeyError, ValueError):
        raise RuntimeError("OpenAI image reply had no picture data") from None
    if not images:
        raise RuntimeError("OpenAI image reply had no picture data")
    return {"images": images, "usage": usage, "cost_usd": cost, "model": model, "dry_run": False}


def cached_model_count():
    """None before discovery or after an error. Reading the budget never calls the provider."""
    return len(_CACHE["models"]) if _CACHE["models"] is not None and not _CACHE["error"] and time.monotonic() - _CACHE["at"] < CACHE_S else None
