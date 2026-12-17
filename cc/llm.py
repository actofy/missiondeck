"""The only place that calls a model. Returns text or a validated pydantic object, never anything that acts.

Order: stop switch, prompt, monthly cap (before any network call), dry run, call, spend row, best-effort trace.
SDK usage follows the claude-api skill docs: output_config.format with local validation, adaptive thinking (thinking omitted),
explicit output_config.effort, stop_reason checks, streaming + get_final_message() for large max_tokens, and the
server-side refusal fallback (fallbacks="default", beta server-side-fallback-2026-07-01).
"""
import base64
import json
import logging
import sqlite3
import sys
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx
from pydantic import BaseModel, ValidationError

from cc import pricing, config, db, money

# Public aliases retained for callers that use the Anthropic client directly.
PRICES = {model: (inp, out, cached) for model, (inp, cached, out) in pricing.RATES["anthropic"]["text"].items()}
CHARS_PER_TOKEN = pricing.CHARS_PER_TOKEN
STREAM_ABOVE = 16000  # larger max_tokens go through streaming, as the docs advise
FALLBACK_BETA = "server-side-fallback-2026-07-01"
WEB_SEARCH_TOOL = "web_search_20260209"  # documented: shared/tool-use-concepts.md, Server-Side Tools
WEB_SEARCH_USD = pricing.search_rate("anthropic")
DEFAULT_MAX_USES = 10
MAX_PAUSES = 5  # pause_turn continuations per call (docs: set a max_continuations limit)
MAX_RESULT_CHARS = 30000


class Stopped(Exception): ...
CapExceeded = money.CapExceeded  # one class: cc.money raises it from the atomic reservation
class PromptUnavailable(Exception): ...
class Refused(Exception): ...
class Truncated(Exception): ...
class EmptyReply(RuntimeError): ...
class InvalidReply(RuntimeError): ...
class LocalDisabled(Exception): ...


@dataclass
class LLMResult:
    text: str | None
    parsed: BaseModel | None
    model: str
    usage: dict
    cost_usd: float
    trace_id: str | None
    dry_run: bool
    example: str | None = None  # path of the saved input/output file
    receipt_id: int | None = None  # last settled Claude request


@dataclass
class Tool:
    """A tool a model may call. Only read-only tools are accepted: the code enforces it, not the prompt."""
    name: str
    description: str
    input_schema: dict
    fn: Callable[[dict], str]
    read_only: bool = True


def _lf():
    """The prompts repo's Langfuse helpers, imported from the drive without writing bytecode there."""
    tools = config.cfg().get("prompts_tools") or ""
    if tools not in sys.path:
        sys.path.insert(0, tools)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        import langfuse_client
        import langfuse_get
    finally:
        sys.dont_write_bytecode = keep
    return langfuse_client, langfuse_get


def _from_langfuse(name: str) -> tuple[str, int | None]:
    if not config.drive_available():
        raise PromptUnavailable(f"{name}: drive not mounted")
    try:
        _, get = _lf()
        p = get.fetch(name)
    except (Exception, SystemExit) as e:
        raise PromptUnavailable(f"{name}: {config.redact(str(e))}") from None
    if not p:
        raise PromptUnavailable(f"{name}: not in Langfuse")
    return get.text_of(p), p.get("version")


def store_path(name: str) -> Path:
    drive = (config.cfg().get("drive_root") or "").strip() or "mock/drive"
    return config.resolve_path(drive) / "prompts" / name


def resolve_prompt(name: str, *, offline: bool = False) -> tuple[str, int | None, str]:
    """A prompt by its Langfuse name: (text, version, source). Tried in order: Langfuse (skipped when `offline`), the prompt store's file
    `<drive_root>/prompts/<name>`, then this repo's `prompts-draft/<name>`. The version is None for a file. Raises PromptUnavailable."""
    if (not isinstance(name,str) or not name or "\\" in name or any(ord(c)<32 for c in name)
            or any(part in ("",".","..") for part in name.split("/"))):
        raise PromptUnavailable("Invalid prompt name. Use a relative prompt catalog path.")
    tried = []
    if not offline:
        try:
            body, version = _from_langfuse(name)
            return body, version, "Langfuse"
        except PromptUnavailable as e:
            tried.append(str(e))
    for path, source in ((store_path(name), "Prompt store"), (config.ROOT / "prompts-draft" / name, "Repository draft")):
        try:
            return path.read_text(), None, source
        except OSError:
            tried.append(f"no file {path}")
    raise PromptUnavailable("; ".join(tried))


def prompt_text(name: str, *, offline: bool = False) -> tuple[str, int | None]:
    return resolve_prompt(name, offline=offline)[:2]


def _system_prompt(prompt_name: str | None, prompt_text_: str | None) -> tuple[str, int | None, str]:
    if prompt_text_ is not None:
        return prompt_text_, None, "Supplied by workflow"
    if not prompt_name:
        raise ValueError("call() needs prompt_name or prompt_text")
    return resolve_prompt(prompt_name)


cost_of = pricing.anthropic_cost


def worst_case_usd(model: str, chars: int, max_tokens: int) -> float:
    return pricing.estimate_text("anthropic", model, chars, max_tokens)


def _usage(msg) -> dict:
    u = msg.usage
    return {k: int(getattr(u, k, 0) or 0) for k in
            ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}


def trace_generation(role, model, usage, cost, prompt_name, prompt_version, meta, user_content, text, name=None) -> str | None:
    """Best-effort Langfuse trace (OTLP, as tools/langfuse_runs.py does). Never raises. Langfuse shows model, tokens and cost as its own
    fields when the generation carries `langfuse.observation.model.name`, `usage_details` with the keys `input`, `output`, `total`
    (a JSON string; the cache counts ride along under their own names) and `cost_details` with `total`; the prompt link needs
    `prompt.name` and an integer `prompt.version`; `metadata.<key>` attributes become metadata keys."""
    try:
        if not config.drive_available():
            return None
        lf, _ = _lf()
        trace_id, span_id, now = uuid.uuid4().hex, uuid.uuid4().hex[:16], str(int(db.utcnow().timestamp() * 1e9))
        label = name or meta.get("label") or "cc.llm"

        def a(key, value):
            return {"key": key, "value": {"stringValue": value if isinstance(value, str) else json.dumps(value)}}

        shown = {"input": usage["input_tokens"], "output": usage["output_tokens"], "total": sum(usage.values()),
                 "cache_read_input_tokens": usage["cache_read_input_tokens"], "cache_creation_input_tokens": usage["cache_creation_input_tokens"]}
        attrs = [a("langfuse.trace.name", label), a("langfuse.observation.type", "generation"),
                 a("langfuse.observation.model.name", model), a("langfuse.observation.usage_details", shown),
                 a("langfuse.observation.cost_details", {"total": cost}),
                 a("langfuse.observation.input", config.redact(user_content)[:2000]),
                 a("langfuse.observation.output", config.redact(text or "")[:2000]),
                 *(a(f"langfuse.observation.metadata.{k}", v) for k, v in (("app", meta.get("app")), ("mission_id", meta.get("mission_id")), ("role", role)) if v)]
        if prompt_name and prompt_version:
            attrs += [a("langfuse.observation.prompt.name", prompt_name), {"key": "langfuse.observation.prompt.version", "value": {"intValue": str(prompt_version)}}]
        body = {"resourceSpans": [{"resource": {"attributes": [a("service.name", "command-center")]},
                "scopeSpans": [{"scope": {"name": "cc/llm.py", "version": "1"}, "spans": [{
                    "traceId": trace_id, "spanId": span_id, "name": label, "kind": 1,
                    "startTimeUnixNano": now, "endTimeUnixNano": now, "attributes": attrs}]}]}]}
        lf.request("POST", "/api/public/otel/v1/traces", body, headers={"x-langfuse-ingestion-version": "4"})
        return trace_id
    except (Exception, SystemExit):
        return None


@contextmanager
def _conn(conn):
    if conn is not None:
        yield conn
        return
    own = db.connect()
    try:
        yield own
    finally:
        own.close()


JOB_ID: ContextVar[str | None] = ContextVar("active_job", default=None)
MODELS: ContextVar[dict] = ContextVar("card_models", default={})  # role -> model for the card whose job is running (set by jobs._run_one, never by a handler)


def _setup(conn, role: str, prompt_name, prompt_text) -> tuple[str, str, str, int | None, str]:
    """Stop switch, role lookup, system prompt. Returns model, effort, system, prompt version."""
    c = config.cfg()
    _check_stop(conn)
    if role not in c["models"] or role not in c["effort"]:
        raise ValueError(f"unknown role {role!r}")
    system, version, source = _system_prompt(prompt_name, prompt_text)
    return MODELS.get().get(role) or c["models"][role], c["effort"][role], system, version, source


def _check_stop(conn) -> None:
    if db.get_setting(conn, "stop") == "1":
        raise Stopped("stop switch is on")


def _chars(system: str, messages: list, schema=None, tools: list | None = None) -> int:
    return len(system) + len(json.dumps(messages, default=str)) + len(json.dumps(tools or [])) \
        + (len(json.dumps(schema.model_json_schema())) if schema else 0)


def _gate(conn, model: str, chars: int, max_tokens: int, searches: int = 0) -> float:
    """Before EVERY request: stop switch, then the monthly cap against spent + worst case. Returns the worst case."""
    _check_stop(conn)
    worst = worst_case_usd(model, chars, max_tokens) + searches * WEB_SEARCH_USD
    cap = pricing.cap_usd("anthropic", conn)
    spent = db.month_spend(conn, "anthropic")
    if cap <= 0 or spent + worst > cap:
        raise CapExceeded(f"anthropic cap ${cap:.2f}: spent ${spent:.2f} + worst case ${worst:.2f}")
    return worst


def _client(client):
    if client is not None:
        return client
    import anthropic
    return anthropic.Anthropic(api_key=config.secret("ANTHROPIC_API_KEY"))


def _send(client, model: str, kwargs: dict, allow_fallback: bool = True):
    api = client.messages
    # Server-side refusal fallback. Documented for Opus 5 and Sonnet 5.5 ("default"); Haiku 5.5 has none.
    # TODO: the docs have no explicit Opus 5.5 line for `fallbacks`; it inherits the Opus 5 section. Confirm on first live call.
    if allow_fallback and not model.startswith("claude-haiku"):
        api = client.beta.messages
        kwargs = {**kwargs, "betas": [FALLBACK_BETA], "fallbacks": "default"}
    try:
        if kwargs["max_tokens"] > STREAM_ABOVE:
            with api.stream(**kwargs) as stream:
                return stream.get_final_message()
        return api.create(**kwargs)
    except Exception as e:
        err = RuntimeError(config.redact(f"{type(e).__name__}: {e}"))
        err.not_billed = type(e).__name__ in NOT_BILLED
        raise err from None


def _searches(msg) -> int:
    # TODO: usage.server_tool_use.web_search_requests is not shown in the bundled Messages-API docs (only the Managed
    # Agents session.usage names it); confirm the field on the first live search.
    return int(getattr(getattr(msg.usage, "server_tool_use", None), "web_search_requests", 0) or 0)


NOT_BILLED = {"BadRequestError", "AuthenticationError", "PermissionDeniedError", "NotFoundError", "UnprocessableEntityError",
              "RateLimitError", "APIConnectionError"}  # the API answered "no" (or never answered): nothing was charged


def _reserve(conn, model: str, role: str, worst: float, meta: dict) -> int:
    """Before a paid call: a spend row at the worst case, marked provisional, written in the same transaction that checks the monthly cap (REVIEW R57),
    so callers at once cannot all pass. It counts against every cap until `_bill` replaces it with the real cost."""
    return money.reserve(conn, "anthropic", worst, app=meta.get("app"), mission_id=meta.get("mission_id"), job_id=meta.get("job_id"),
                         label=meta.get("label") or "", detail={"model": model, "role": role})


def _release(conn, rid: int, error: Exception) -> None:
    """The call failed. If the API certainly did not charge, the reservation goes; otherwise it stays at the worst case (an alarm shows it) until someone settles it."""
    if getattr(error, "not_billed", False):
        conn.execute("DELETE FROM spend WHERE id=?", (rid,))
    else:
        conn.execute("UPDATE spend SET detail=? WHERE id=?", (json.dumps({"provisional": True, "failed": str(error)[:200]}, sort_keys=True, separators=(",", ":")), rid))


def _paid_send(conn, client, model: str, role: str, worst: float, meta: dict, kwargs: dict, allow_fallback: bool = True):
    """`_send` with a provisional spend row around it. Returns the reply and the row to settle."""
    rid = _reserve(conn, model, role, worst, meta)
    try:
        return _send(client, model, kwargs, allow_fallback), rid
    except BaseException as e:
        _release(conn, rid, e)
        raise


def _bill(conn, model: str, role: str, msg, meta: dict, rid: int | None = None) -> tuple[dict, float, str]:
    """One spend row for one request (the reserved one, settled, when `rid` is given). Returns its usage, cost and the model that served it."""
    usage, n = _usage(msg), _searches(msg)
    served = msg.model if msg.model in PRICES else model
    # TODO: when a fallback ran, confirm usage covers the declined attempt too (docs: usage.iterations); not summed here.
    cost = cost_of(served, usage) + n * WEB_SEARCH_USD
    if n:
        usage["web_searches"] = n
    if rid is not None:
        conn.execute("UPDATE spend SET usd=?, detail=? WHERE id=?", (cost, db._dumps({"model": served, "role": role, "usage": usage}), rid))
    else:
        db.add_spend(conn, "anthropic", cost, detail={"model": served, "role": role, "usage": usage}, **meta)
    if meta.get("mission_id"):
        from cc import ledger
        ledger.emit(conn, meta["mission_id"], "model", f"{role} ({served}): {meta.get('label') or 'call'}, ${cost:.4f}",
                    job_id=meta.get("job_id"), cost=cost, data={"role": role, "model": served})
    return usage, cost, served


def _output_config(effort, schema):
    # SDK parse() validates even partial JSON before we can settle usage and inspect the stop reason.
    out = {"effort": effort}
    if schema:
        import anthropic
        out["format"] = {"type": "json_schema", "schema": anthropic.transform_schema(schema)}
    return out


def _validate_reply(text, schema):
    if not text.strip():
        raise EmptyReply("Claude returned an empty reply.")
    if schema:
        try:
            return schema.model_validate_json(text)
        except ValidationError as e:
            raise InvalidReply(f"Claude reply failed validation ({e.error_count()} errors).") from None
    return None


def annotate_receipt(conn, rid, key, data):
    """Optional statistics must never turn a billed response into a retry."""
    if rid is None:
        return
    try:
        conn.execute("UPDATE spend SET detail=json_set(detail, ?, json(?)) WHERE id=? AND provider='anthropic'",
                     ("$." + key, db._dumps(data), rid))
        # A reservation may have appeared on screen already. Its id doesn't change on settlement.
        db.set_setting(conn, "usage.last_update", uuid.uuid4().hex)
    except sqlite3.Error:
        logging.getLogger(__name__).warning("Could not annotate Claude receipt %s", rid)


@dataclass
class _Run:
    effort: str = ""
    rid: int | None = None
    steps: int = 0
    usd: float = 0
    outcome: str = "completed"

    def billed(self, rid, cost):
        self.rid = rid
        self.steps += 1
        self.usd += cost


@contextmanager
def _track_run(conn, kind, max_tokens, max_usd, max_steps=None):
    """Count a multi-request run once on its last settled receipt. Never duplicate spend or store content."""
    run = _Run()
    try:
        yield run
    except Exception as exc:
        if run.outcome == "completed":
            run.outcome = {EmptyReply: "empty_reply", InvalidReply: "invalid_reply", Truncated: "max_tokens",
                           Refused: "refusal", Stopped: "stop", CapExceeded: "monthly_cap"}.get(type(exc), "error")
        raise
    finally:
        if run.rid is not None:
            annotate_receipt(conn, run.rid, "run", {"kind": kind, "effort": run.effort, "outcome": run.outcome,
                             "steps": run.steps, "usd": run.usd, "max_tokens": max_tokens, "max_usd": max_usd, "max_steps": max_steps})


def _check_stop_reason(msg, max_tokens: int) -> None:
    if msg.stop_reason == "refusal":
        d = getattr(msg, "stop_details", None)
        raise Refused(f"refused ({getattr(d, 'category', None)}): {getattr(d, 'explanation', None)}")
    if msg.stop_reason == "max_tokens":
        raise Truncated(f"hit max_tokens={max_tokens}; output discarded")


def _text(msg) -> str:
    return "".join(b.text for b in msg.content if b.type == "text")


def _add(total: dict, usage: dict) -> None:
    for k, v in usage.items():
        total[k] = total.get(k, 0) + v


def _save_example(role, model, prompt_name, version, system, user_content, text, parsed, usage, cost, meta) -> str | None:
    """Full input and output of a real call, for replay and trials. Never raises."""
    try:
        folder = config.examples_dir() / role
        folder.mkdir(parents=True, exist_ok=True)
        now = db.utcnow()
        path = folder / f"{now:%Y-%m-%d}-{uuid.uuid4().hex[:8]}.json"
        path.write_text(json.dumps({
            "role": role, "model": model, "prompt_name": prompt_name, "prompt_version": version,
            "system_chars": len(system), "user_content": config.redact(user_content), "output_text": config.redact(text or ""),
            "parsed": parsed.model_dump(mode="json") if parsed is not None else None, "usage": usage, "cost_usd": cost,
            "label": meta.get("label", ""), "app": meta.get("app"), "mission_id": meta.get("mission_id"), "at": db.iso(now)},
            default=str))
        return str(path)
    except Exception:
        return None


def _finish(conn, source, role, model, usage, cost, text, parsed, prompt_name, version, system, user_content, meta, sys_payload=None) -> LLMResult:
    trace_id = trace_generation(role, model, usage, cost, prompt_name, version, meta, user_content, text)
    example = _save_example(role, model, prompt_name, version, system, user_content, text, parsed, usage, cost, meta)
    if prompt_name and meta.get("app"):
        from cc import prompt_log
        prompt_log.record(conn, meta, prompt_name, source, version, sys_payload or system, role, model, cost, trace_id)
    return LLMResult(text, parsed, model, usage, cost, trace_id, False, example)


def _user_blocks(user_content: str, images: list[tuple[str, bytes]] | None) -> str | list:
    """Text, or Anthropic image blocks (base64) followed by the text. `images` is (media type, bytes)."""
    if not images:
        return user_content
    blocks = [{"type": "image", "source": {"type": "base64", "media_type": media, "data": base64.standard_b64encode(data).decode()}}
              for media, data in images]
    blocks.append({"type": "text", "text": user_content})
    return blocks


def call(role: str, *, user_content: str, prompt_name: str | None = None, prompt_text: str | None = None,
         schema: type[BaseModel] | None = None, max_tokens: int = 16000, app: str | None = None,
         mission_id: str | None = None, job_id: str | None = None, label: str = "", dry_run: bool = False,
         client=None, conn=None, web_search: dict | None = None, images: list[tuple[str, bytes]] | None = None,
         max_usd: float | None = None) -> LLMResult:
    """`web_search` (e.g. {"max_uses": 10, "allowed_domains": [...]}) adds the server-side web search tool.
    `images` is a list of (media type, bytes) sent as documented base64 image blocks. For a local model `client` is an httpx.Client."""
    meta = dict(app=app, mission_id=mission_id, job_id=job_id or JOB_ID.get(), label=label)
    with _conn(conn) as conn, _track_run(conn, "call", max_tokens, max_usd) as run:
        model, effort, system, version, source = _setup(conn, role, prompt_name, prompt_text)
        if model.startswith("openai:"):
            if images:
                raise RuntimeError("OpenAI roles take text only here")
            return _openai(source, role, model, system, version, prompt_name, user_content, schema, max_tokens, meta, dry_run, client, conn, web_search, max_usd)
        if model.startswith("local:"):
            if images:
                raise RuntimeError("local models cannot read images")
            return _local(source, role, model, system, version, prompt_name, user_content, schema, max_tokens, meta, dry_run, client, conn)
        tools = [{"type": WEB_SEARCH_TOOL, "name": "web_search", **{"max_uses": DEFAULT_MAX_USES, **web_search}}] if web_search is not None else []
        uses = tools[0]["max_uses"] if tools else 0
        messages = [{"role": "user", "content": _user_blocks(user_content, images)}]
        worst = _gate(conn, model, _chars(system, messages, schema, tools), max_tokens, uses)
        if dry_run:
            return LLMResult(None, None, model, {"estimated_input_tokens": int(len(system + user_content) / CHARS_PER_TOKEN),
                                                 "max_output_tokens": max_tokens}, worst, None, True)
        run.effort = effort
        client = _client(client)
        base = dict(model=model, max_tokens=max_tokens, output_config=_output_config(effort, schema),
                    system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}])  # thinking omitted: adaptive
        if tools:
            base["tools"] = tools
        usage: dict = {}
        texts = []
        for hop in range(MAX_PAUSES + 1):
            if hop:
                worst = _gate(conn, model, _chars(system, messages, schema, tools), max_tokens, uses)
            if max_usd is not None:
                # Keep a signed per-run ceiling across continuations. Use encoded bytes as a
                # conservative token bound, including cache-write premiums and message overhead.
                raw = json.dumps([system, messages, schema.model_json_schema() if schema else {}, tools], default=str)
                upper = pricing.anthropic_run_bound(model, len(raw.encode()), max_tokens, uses)
                if run.usd + upper > max_usd:
                    run.outcome = "max_usd"
                    raise CapExceeded(f"The next model request could exceed the remaining ${max_usd-run.usd:.4f} approved for this run.")
            msg, rid = _paid_send(conn, client, model, role, worst, meta, {**base, "messages": messages}, allow_fallback=max_usd is None)
            u, c, served = _bill(conn, model, role, msg, meta, rid)
            run.billed(rid, c)
            _add(usage, u)
            _check_stop_reason(msg, max_tokens)
            texts.append(_text(msg))
            if msg.stop_reason != "pause_turn":
                break
            # docs: re-send the user message and the paused assistant turn; the server resumes (no "Continue." message)
            messages = [*messages, {"role": "assistant", "content": msg.content}]
        else:
            run.outcome = "max_pauses"
            raise Truncated(f"still paused after {MAX_PAUSES} continuations")
        parsed = _validate_reply(texts[-1], schema)
        result = _finish(conn, source, role, served, usage, run.usd, "".join(texts), parsed, prompt_name, version, system, user_content, meta)
        result.receipt_id = run.rid
        return result


def openai_choices(conn=None) -> list[str]:
    """`openai:<model>` for each allowed model in the rate catalog while the effective OpenAI budget is positive."""
    from cc import openai_api
    try:
        return [f"openai:{m}" for m in openai_api.usable_models("text", conn=conn)]
    except Exception:  # noqa: BLE001 - a broken list is no choices, never a failed screen
        return []


def _openai(source, role, model, system, version, prompt_name, user_content, schema, max_tokens, meta, dry_run, http, conn, web_search, max_usd=None) -> LLMResult:
    """A role named `openai:<model>`: Responses API, gated and billed under provider openai. A schema is asked for as JSON and validated here."""
    from cc import openai_api
    sys_text = system
    if schema:
        sys_text += "\n\nReply with only one JSON object that matches this JSON schema:\n" + json.dumps(schema.model_json_schema())
    r = openai_api.respond(conn, model, user_content=user_content, system=sys_text, max_tokens=max_tokens, web_search=web_search is not None,
                           max_searches=int((web_search or {}).get("max_uses") or 3), json_mode=bool(schema), dry_run=dry_run, client=http,
                           max_usd=max_usd, **meta)
    served = f"openai:{r['model']}"
    if dry_run:
        return LLMResult(None, None, served, {"estimated_input_tokens": int(len(system + user_content) / CHARS_PER_TOKEN), "max_output_tokens": max_tokens}, r["cost_usd"], None, True)
    parsed = None
    if schema:
        try:
            parsed = schema.model_validate_json(r["text"])
        except ValidationError as e:
            raise RuntimeError(f"openai reply failed validation: {e.error_count()} errors") from None
    usage = {"input_tokens": int(r["usage"].get("input_tokens") or 0), "output_tokens": int(r["usage"].get("output_tokens") or 0),
             "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    return _finish(conn, source, role, served, usage, r["cost_usd"], r["text"], parsed, prompt_name, version, system, user_content, meta, sys_payload=sys_text)


def _local(source, role, model, system, version, prompt_name, user_content, schema, max_tokens, meta, dry_run, http, conn) -> LLMResult:
    """OpenAI-compatible endpoint on localhost. No tools, no Anthropic cap; a spend row with provider `local`, usd 0."""
    lc = config.cfg().get("local") or {}
    if not lc.get("enabled"):
        raise LocalDisabled(f"role model {model!r} is local but config.yaml local.enabled is false")
    if dry_run:
        return LLMResult(None, None, model, {"estimated_input_tokens": int((len(system) + len(user_content)) / CHARS_PER_TOKEN),
                                             "max_output_tokens": max_tokens}, 0.0, None, True)
    body = {"model": model.removeprefix("local:"), "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user_content}]}
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema(), "strict": True}}
    http = http or httpx.Client(timeout=lc.get("timeout_s", 120))
    started, usage, text, parsed = time.monotonic(), {}, "", None
    try:
        for attempt in (0, 1):
            r = http.post(lc["url"].rstrip("/") + "/chat/completions", json=body)
            r.raise_for_status()
            data = r.json()
            text = data["choices"][0]["message"]["content"] or ""
            u = data.get("usage") or {}
            _add(usage, {"input_tokens": u.get("prompt_tokens", 0), "output_tokens": u.get("completion_tokens", 0)})
            if not schema:
                break
            try:
                parsed = schema.model_validate_json(text)
                break
            except ValidationError as e:
                if attempt:
                    raise RuntimeError(f"local reply failed validation twice: {e.error_count()} errors") from None
                body["messages"] += [{"role": "assistant", "content": text},
                                     {"role": "user", "content": f"Your reply failed validation:\n{e}\nReply again with only the corrected JSON."}]
    except (httpx.HTTPError, KeyError, ValueError) as e:
        raise RuntimeError(config.redact(f"local call failed: {type(e).__name__}: {e}")) from None
    finally:
        seconds = round(time.monotonic() - started, 2)
        db.add_spend(conn, "local", 0.0, detail={"model": model, "role": role, "seconds": seconds}, **meta)
    usage["seconds"] = seconds
    return _finish(conn, source, role, model, usage, 0.0, text, parsed, prompt_name, version, system, user_content, meta)


def _run_tool(tools: dict[str, Tool], block) -> tuple[str, bool]:
    t = tools.get(block.name)
    if t is None:
        return f"unknown tool {block.name!r}", True
    try:
        result = str(t.fn(dict(block.input)))
        if len(result) > MAX_RESULT_CHARS:
            result = result[:MAX_RESULT_CHARS] + f"\n[truncated: {len(result) - MAX_RESULT_CHARS} more characters]"
        return result, False
    except Exception as e:
        return config.redact(f"{type(e).__name__}: {e}")[:2000], True


def ask(role: str, *, user_content: str, tools: list[Tool], prompt_name: str | None = None, prompt_text: str | None = None,
        schema: type[BaseModel] | None = None, max_steps: int = 8, max_usd: float = 0.50, max_tokens: int = 8000,
        app: str | None = None, mission_id: str | None = None, label: str = "", dry_run: bool = False,
        client=None, conn=None) -> LLMResult:
    """A manual tool loop (the docs' choice when the caller needs per-request control: cap check, spend row, limits).
    Read-only tools only. Structured output and tools are combined by output_config.format (docs: python
    tool-use.md, "Structured Outputs > Using Both Together"); the final text is validated with pydantic."""
    if bad := [t.name for t in tools if not t.read_only]:
        raise ValueError(f"ask() takes read-only tools only, refused: {', '.join(bad)}")
    meta = dict(app=app, mission_id=mission_id, job_id=JOB_ID.get(), label=label)
    with _conn(conn) as conn, _track_run(conn, "ask", max_tokens, max_usd, max_steps) as run:
        model, effort, system, version, source = _setup(conn, role, prompt_name, prompt_text)
        if model.startswith(("local:", "openai:")):
            raise ValueError("local and OpenAI models take no tools")
        defs = [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools]
        by_name = {t.name: t for t in tools}
        messages: list = [{"role": "user", "content": user_content}]
        worst = _gate(conn, model, _chars(system, messages, schema, defs), max_tokens)
        if dry_run:
            return LLMResult(None, None, model, {"estimated_input_tokens": int(len(system + user_content) / CHARS_PER_TOKEN),
                                                 "max_output_tokens": max_tokens, "max_steps": max_steps}, min(worst * max_steps, max_usd), None, True)
        run.effort = effort
        client = _client(client)
        base = dict(model=model, max_tokens=max_tokens, output_config=_output_config(effort, schema), tools=defs, tool_choice={"type": "auto"},
                    system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}])
        usage: dict = {}
        text, calls, stopped, served = "", [], None, model
        for step in range(max_steps):
            worst = _gate(conn, model, _chars(system, messages, schema, defs), max_tokens)
            if run.usd + worst > max_usd:
                if not step:
                    raise CapExceeded(f"max_usd ${max_usd:.2f} is below one request's worst case ${worst:.2f}")
                stopped = "max_usd"
                break
            msg, rid = _paid_send(conn, client, model, role, worst, meta, {**base, "messages": messages})
            u, c, served = _bill(conn, model, role, msg, meta, rid)
            run.billed(rid, c)
            _add(usage, u)
            _check_stop_reason(msg, max_tokens)
            text = _text(msg)
            if msg.stop_reason == "pause_turn":
                messages = [*messages, {"role": "assistant", "content": msg.content}]
                continue
            if msg.stop_reason != "tool_use":
                break
            results = []  # every result of this turn goes back in ONE user message
            for b in (b for b in msg.content if b.type == "tool_use"):
                body, is_error = _run_tool(by_name, b)
                calls.append({"name": b.name, "input": b.input, "result_preview": body[:300], "error": is_error})
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": body, **({"is_error": True} if is_error else {})})
            messages = [*messages, {"role": "assistant", "content": msg.content}, {"role": "user", "content": results}]
        else:
            stopped = "max_steps"
        usage["tool_calls"] = calls
        if stopped:
            usage["stopped"] = stopped
            run.outcome = stopped
            text = None  # intermediate tool narration is never an answer
        parsed = None if stopped else _validate_reply(text, schema)
        result = _finish(conn, source, role, served, usage, run.usd, text, parsed, prompt_name, version, system, user_content, meta)
        result.receipt_id = run.rid
        return result
