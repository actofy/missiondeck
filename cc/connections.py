"""What the app uses from outside itself, and whether each is there right now: models, local models, tools, keys and sign-ins.
Cheap and offline: a key is looked for by NAME in the env files (the value is never read out or returned), a tool on the PATH or in the Homebrew folders, an Ollama model by
Ollama's local HTTP API (kept 60 s; `ollama list` is the fallback), a sign-in by its token file. States: live (there and a template needs it), idle (there, nothing needs it yet),
missing (not there), locked (there, but a switch the owner holds keeps it off)."""
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

from cc import config, envpath, tplset

OLLAMA_CACHE_S = 60
KEYS = {  # env name: what it is for (kept short; shown in Settings)
    "CARTESIA_API_KEY": "Cartesia voice", "ELEVENLABS_API_KEY": "ElevenLabs voice", "FREESOUND_API_KEY": "Freesound sound effects",
    "GOOGLE_API_KEY": "Google API (YouTube search, AI-answer panel)", "VERTEX_API_KEY": "Google Vertex (video models)", "LINEAR_API_KEY": "Linear tickets",
    "META_ACCESS_TOKEN": "Meta page posting", "META_ADS_TOKEN": "Meta Ads numbers", "POSTHOG_PERSONAL_API_KEY": "PostHog numbers",
    "REVENUECAT_API_KEY": "RevenueCat numbers", "APIFY_TOKEN": "Apify scrapers",
    "ASC_KEY_ID": "App Store Connect key id", "ASC_ISSUER_ID": "App Store Connect issuer id", "ASC_KEY_PATH": "App Store Connect key file",
    "PLAY_JSON_KEY_PATH": "Google Play service-account file", "PLAY_PACKAGE_NAME": "Google Play app id",
    "APPLE_ADS_CLIENT_ID": "Apple Ads client id", "APPLE_ADS_TEAM_ID": "Apple Ads team id", "APPLE_ADS_KEY_ID": "Apple Ads key id",
    "APPLE_ADS_ORG_ID": "Apple Ads org id", "APPLE_ADS_PRIVATE_KEY_PATH": "Apple Ads key file",
    "META_AD_ACCOUNT_ID": "Meta ad account", "META_PAGE_ID": "Meta page", "APOLLO_API_KEY": "Apollo people lookup",
    "OPENAI_API_KEY": "OpenAI (ChatGPT answers, images)"}
FILE_KEYS = {"ASC_KEY_PATH", "PLAY_JSON_KEY_PATH", "APPLE_ADS_PRIVATE_KEY_PATH"}  # the value is a path to a file: it must exist (the path is never returned)
TOOL_DIRS = envpath.TOOL_DIRS  # launchd gives a service a short PATH that misses Homebrew
TOOLS = {"ffmpeg": "makes and checks videos", "gh": "GitHub from the command line", "yt-dlp": "downloads reference videos", "flutter": "builds the phone app",
         "ollama": "runs local models", "claude": "the Claude Code command line (the agent worker runs it)", "npm": "builds and checks the website"}
FREE = ("ffmpeg", "gh", "yt-dlp", "flutter", "ollama", "npm")  # installing these costs nothing
SIGN_INS = {"signin:youtube": ("YouTube sign-in", "cc youtube auth"), "signin:search": ("Search Console sign-in", "cc search auth")}

_OLLAMA: dict = {"at": 0.0, "tags": None, "installed": False}
_GH: dict = {"at": 0.0, "ok": False}
AGENT_NEEDS = (("claude",), ("gh",), ("signin:gh",))  # what a card the agent writes code for needs besides its model (the repo's test tools are checked per card in preflight)


nvm_bin = envpath.nvm_bin


def tool_dirs() -> list[str]:
    return [*TOOL_DIRS, *([d] if (d := nvm_bin()) else [])]


def find_tool(name: str) -> str | None:
    """A tool's path: on the PATH, else in /opt/homebrew/bin or /usr/local/bin. One helper for connections and preflight."""
    if found := shutil.which(name):
        return found
    for d in tool_dirs():
        p = Path(d) / name
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


def gh_signed_in() -> bool:
    """`gh auth status` succeeds (kept 60 s). It reads GitHub's local sign-in file; nothing is sent to GitHub."""
    if _GH["at"] and time.monotonic() - _GH["at"] < OLLAMA_CACHE_S:
        return _GH["ok"]
    ok = False
    if gh := find_tool("gh"):
        try:
            ok = subprocess.run([gh, "auth", "status"], capture_output=True, timeout=5).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
    _GH.update(at=time.monotonic(), ok=ok)
    return ok


def ollama_tags_url() -> str:
    """Ollama's model list, on the server that config.yaml `local.url` names (the container's settings point it at this Mac)."""
    u = urllib.parse.urlsplit((config.cfg().get("local") or {}).get("url") or "")
    return f"{u.scheme}://{u.netloc}/api/tags"


def _ollama_probe() -> tuple[bool, list[str] | None]:
    """(installed, tags). Ollama's HTTP API first (1 s), then the binary; tags is None when Ollama is not running."""
    try:
        with urllib.request.urlopen(ollama_tags_url(), timeout=1) as r:
            return True, [m["name"] for m in json.load(r).get("models", []) if m.get("name")]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    if not _which("ollama"):
        return False, None
    try:
        r = subprocess.run(["ollama", "list"], capture_output=True, text=True, timeout=5)
        if r.returncode == 0:
            return True, [ln.split()[0] for ln in r.stdout.splitlines()[1:] if ln.strip()]
    except (OSError, subprocess.SubprocessError):
        pass
    return True, None


def ollama_state() -> tuple[bool, list[str] | None]:
    """(installed, tags), kept 60 s. Installed but not running is (True, None); not installed is (False, None)."""
    if _OLLAMA["at"] and time.monotonic() - _OLLAMA["at"] < OLLAMA_CACHE_S:
        return _OLLAMA["installed"], _OLLAMA["tags"]
    installed, tags = _ollama_probe()
    _OLLAMA.update(at=time.monotonic(), tags=tags, installed=installed)
    return installed, tags


def ollama_tags() -> list[str] | None:
    """Model tags Ollama has. None when Ollama is not running or not installed."""
    return ollama_state()[1]


def _which(name: str) -> str | None:
    return find_tool(name)


def _has_key(name: str) -> bool:
    from cc import stores
    if name in stores.ALLOWED:  # by name from the app's .env; a key file may sit in a key folder (cc/stores.py)
        try:
            return bool(stores.key_path(name)) if name in FILE_KEYS else bool(stores.key(name)[0])
        except stores.Missing:
            return False
    if name.endswith("*"):
        return any(k.startswith(name[:-1]) and v for k, v in config._env_pairs().items())
    value = config.secret_or_none(name)
    if value and name in FILE_KEYS:  # a path to a file: there only when the file is
        p = Path(value).expanduser()
        return p.is_file() or (not p.is_absolute() and (config.ROOT / p).is_file())
    return bool(value)


def _token_path(which: str) -> Path:
    if which == "signin:youtube":
        from cc import youtube
        return youtube.token_path()
    from cc import console
    return console.token_path()


def _referenced_local() -> list[str]:
    """Local models named in config.yaml roles and in the apps' files (`local:<tag>`)."""
    found = [v for v in config.cfg()["models"].values() if str(v).startswith("local:")]
    for p in sorted((config.ROOT / "apps").glob("*.yaml")):
        try:
            found += re.findall(r"local:([\w.\-:/]+)", p.read_text())
        except OSError:
            pass
    return [f.removeprefix("local:") for f in found]


def needs(template: str | None, run: dict | None = None) -> list[tuple[str, ...]]:
    """What a template needs, as groups of connection ids (any one of a group will do). Models come from its roles: the run's override or
    the config.yaml model for each role."""
    p, models = tplset.profile(template), (run or {}).get("models") or {}
    agent = bool((run or {}).get("agent")) and tplset.agent_capable(template)
    out: list[tuple[str, ...]] = []
    for role in (tplset.roles(template) if agent else p["roles"]):
        model = models.get(role) or config.cfg()["models"].get(role)
        if model:
            out.append((model,))  # a Claude model's id is its name; a local model's is `local:<tag>`
    out += [n if isinstance(n, tuple) else (n,) for n in p["needs"]]
    if agent:
        out += list(AGENT_NEEDS)
    return list(dict.fromkeys(out))


def _entry(id_: str, name: str, kind: str, check: str, ok: bool, missing: str, fix: str, locked: str | None = None) -> dict:
    return {"id": id_, "name": name, "kind": kind, "check": check, "_ok": ok, "_missing": missing, "fix": fix, "_locked": locked}


def _all(conn) -> list[dict]:
    cfg, tags = config.cfg(), ollama_tags()
    installed = tags is not None or bool(_which("ollama"))
    out = []
    for model in dict.fromkeys(v for v in cfg["models"].values() if not str(v).startswith(("local:", "openai:"))):
        out.append(_entry(model, model, "model", "ANTHROPIC_API_KEY saved", _has_key("ANTHROPIC_API_KEY"), "no ANTHROPIC_API_KEY saved", "Save ANTHROPIC_API_KEY in .env."))
    out.append(_entry("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY", "key", "key saved in the env file", _has_key("ANTHROPIC_API_KEY"), "no ANTHROPIC_API_KEY saved", "Save ANTHROPIC_API_KEY in .env."))
    out += [_entry(k, k, "key", "key saved in the env file", _has_key(k), f"no {k.rstrip('*')}{'…' if k.endswith('*') else ''} saved", f"Save {k.replace('*', '…')} in .env.") for k in KEYS]
    out += _openai_entries(conn)
    for t, what in TOOLS.items():
        out.append(_entry(t, t, "tool", f"{t} on the PATH", bool(_which(t)), "not installed" + (", free" if t in FREE else ""), f"Install it: brew install {t}."))
    local_on = bool(cfg.get("local", {}).get("enabled"))
    for tag in dict.fromkeys([*(tags or []), *_referenced_local()]):
        why_missing = ("Ollama is not running" if installed else "Ollama is not installed, free") if tags is None else "not installed, free"
        out.append(_entry(f"local:{tag}", tag, "local model", f"{tag} in `ollama list`", tags is not None and tag in tags, why_missing,
                          ("Start Ollama." if installed else "Install it: brew install ollama.") if tags is None else f"Install it: ollama pull {tag}.",
                          None if local_on else "installed, but local models are off. To switch them on, set local.enabled to true in config.yaml (yours to switch on)"))
    out.append(_entry("signin:gh", "GitHub sign-in", "sign-in", "`gh auth status` succeeds", gh_signed_in(), "not signed in: run `gh auth login`", "Sign in: run `gh auth login`."))
    for id_, (name, cmd) in SIGN_INS.items():
        try:
            path = _token_path(id_)
        except Exception:  # noqa: BLE001 - a sign-in module that cannot load is a missing sign-in
            path = Path("/nonexistent")
        out.append(_entry(id_, name, "sign-in", f"token file {str(path).replace(str(Path.home()), '~')}", path.is_file(), f"not signed in: run `{cmd}`", f"Sign in: run `{cmd}`."))
    return out


OPENAI_FIX = "the key works but its project allows no models: in the OpenAI dashboard, Project → Limits → allow models"


def _openai_entries(conn) -> list[dict]:
    """"OpenAI models allowed: N" (locked at 0, or while the cap is 0), and one model entry per allowed, priced model so a role named openai:<model> is checked."""
    from cc import openai_api
    has = _has_key("OPENAI_API_KEY")
    allowed = openai_api.allowed_models() if has else []
    cap = openai_api.cap_usd(conn)
    locked = (None if allowed and cap > 0 else
              (openai_api.models_error() or OPENAI_FIX) if not allowed else
              "OpenAI is off: its monthly budget in Settings is zero")
    out = [_entry("openai:models", f"OpenAI models allowed: {len(allowed)}", "key", "GET /v1/models lists models (a free call)", has,
                  "no OPENAI_API_KEY saved", "Save OPENAI_API_KEY in .env.", locked)]
    for m in openai_api.priced_models("text"):
        if m in allowed:
            out.append(_entry(f"openai:{m}", f"openai:{m}", "model", f"{m} allowed by the OpenAI project and listed in the rate catalog", has, "no OPENAI_API_KEY saved",
                              "Save OPENAI_API_KEY in .env.", None if cap > 0 else locked))
    return out


def _used_by(conn) -> dict[str, list[str]]:
    used: dict[str, list[str]] = {}
    for tid in tplset.PROFILE:
        _, run = tplset.current(conn, tid)
        groups = needs(tid, run)
        ids = {i for g in groups for i in g}
        if any(i in config.cfg()["models"].values() for i in ids):
            ids.add("ANTHROPIC_API_KEY")
        for i in ids:
            used.setdefault(i, []).append(tid)
    return used


def _state(e: dict, used: list[str]) -> tuple[str, str]:
    if not e["_ok"]:
        return "missing", e["_missing"]
    if e["_locked"]:
        return "locked", e["_locked"]
    return ("live", "ready") if used else ("idle", "ready; no template needs it yet")


def listing(conn) -> list[dict]:
    """Every connection: id, name, kind, check, state, note, used_by (template ids), fix."""
    from cc import stores
    used = _used_by(conn)
    rows = []
    for e in _all(conn):
        state, note = _state(e, used.get(e["id"], []))
        rows.append({"id": e["id"], "name": e["name"], "kind": e["kind"], "check": e["check"], "state": state, "note": note, "fix": e["fix"] if state == "missing" else "", "used_by": used.get(e["id"], [])})
    return rows


def summary(rows: list[dict], groups: list[tuple[str, ...]]) -> list[dict]:
    """The connections a template needs (from `listing`), as {id, name, state, note, any_of}. A group of several is flagged any_of."""
    by = {r["id"]: r for r in rows}
    return [{"id": i, "name": by[i]["name"], "state": by[i]["state"], "note": by[i]["note"], "any_of": len(g) > 1} for g in groups for i in g if i in by]


def failing(rows: list[dict], groups: list[tuple[str, ...]]) -> list[dict]:
    """One entry per group that nothing satisfies: {name, fix}. A connection that is live or idle counts as there; missing or locked does not."""
    by = {r["id"]: r for r in rows}
    out = []
    for g in groups:
        rows = [by[i] for i in g if i in by]
        if not rows or any(r["state"] in ("live", "idle") for r in rows):
            continue
        name = " or ".join(r["name"] for r in rows)
        out.append({"name": name, "fix": " Or: ".join(r["fix"] or r["note"] for r in rows)})
    return out
