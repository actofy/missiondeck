"""Keys the owner saves on the Whiteboard. The repo's `.env` is mounted read-only in the container, so a key saved in the app goes to a second
key file beside the database (`board-keys.env`, mode 600), which `config._env_pairs` reads after `.env`: a name `.env` sets is changed there.
A value comes in once and is never sent back: every function here answers with names, states and times only."""
import os
import re
import tempfile
from pathlib import Path

import httpx

from cc import config, connections, db

NAME = re.compile(r"[A-Z][A-Z0-9_]{2,60}")
VALUE = re.compile(r"[\x21-\x7e]{8,600}")  # printable, no spaces, quotes are refused below: a key, not a sentence
STAMP = "# saved "
QUOTES = "'\"`\\"


class Refused(ValueError):
    """Why a key was not saved, in words for the owner."""


def path() -> Path:
    return config.board_keys_path()


def allowed() -> set[str]:
    """The names the board may save: every key the connections list knows, except the ones that are a path to a file."""
    return (set(connections.KEYS) | {"ANTHROPIC_API_KEY"}) - set(connections.FILE_KEYS)


def _read() -> dict[str, tuple[str, str | None]]:
    """name -> (value, saved_at) from the board's key file."""
    out, at = {}, None
    try:
        lines = path().read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if line.startswith(STAMP):
            at = line[len(STAMP):].strip()
        elif line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = (v.strip(), at)
            at = None
    return out


def _write(pairs: dict[str, tuple[str, str | None]]) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{STAMP}{at or ''}\n{k}={v}\n" for k, (v, at) in sorted(pairs.items()))
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".board-keys.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(body)
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _in_env(name: str) -> bool:
    """Set by `.env` or a file named in `extra_env_files`: the files the owner keeps by hand, which are read first."""
    for raw in [config.cfg()["env_file"], *config.cfg().get("extra_env_files", [])]:
        try:
            lines = config._resolve_path(raw).read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            k, sep, v = line.strip().partition("=")
            if sep and k.strip().removeprefix("export ").strip() == name and v.strip().strip("'\""):
                return True
    return False


def origin(name: str) -> dict:
    """Where a key comes from, never what it is: {name, kind, origin: env|board|none, saved_at, can_save, testable}."""
    kind = "file" if name in connections.FILE_KEYS else "key"
    mine = _read().get(name)
    where = "env" if _in_env(name) else "board" if mine else "none"
    return {"name": name, "kind": kind, "what": connections.KEYS.get(name) or name, "origin": where, "saved_at": mine[1] if mine and where == "board" else None,
            "can_save": kind == "key" and name in allowed() and where != "env", "testable": name in TESTS}


def save(name: str, value: str) -> dict:
    if not NAME.fullmatch(name) or name not in allowed():
        raise Refused("That is not a key this app uses.")
    if name in connections.FILE_KEYS:
        raise Refused("That key is a file on this Mac. It is mounted when the app starts.")
    if _in_env(name):
        raise Refused(f"{name} is set in .env. Change it there.")
    value = value.strip()
    if not VALUE.fullmatch(value) or any(c in value for c in QUOTES):
        raise Refused("That does not look like a key: 8 to 600 characters, with no spaces or quotes.")
    pairs = _read()
    pairs[name] = (value, db.iso())
    _write(pairs)
    return origin(name)


def remove(name: str) -> dict:
    pairs = _read()
    if pairs.pop(name, None) is not None:
        _write(pairs)
    return origin(name)


# ---- testing a key: one free call the provider offers, and nothing else --------------------------------------------------

def _get(url: str, headers: dict, http: httpx.Client | None = None) -> httpx.Response:
    own = http or httpx.Client(timeout=15)
    try:
        return own.get(url, headers=headers)
    finally:
        if http is None:
            own.close()


def _openai(value: str, http=None) -> tuple[str, str]:
    r = _get("https://api.openai.com/v1/models", {"Authorization": f"Bearer {value}"}, http)
    return _verdict(r, lambda j: f"{len(j.get('data') or [])} models allowed")


def _anthropic(value: str, http=None) -> tuple[str, str]:
    r = _get("https://api.anthropic.com/v1/models", {"x-api-key": value, "anthropic-version": "2023-06-01"}, http)
    return _verdict(r, lambda j: f"{len(j.get('data') or [])} models listed")


def _verdict(r: httpx.Response, words) -> tuple[str, str]:
    if r.status_code in (401, 403):
        return "refused", f"The provider refused this key ({r.status_code})."
    if r.status_code >= 400:
        return "unreachable", f"The provider answered {r.status_code}. The key is saved and untested."
    try:
        return "ok", f"Works: {words(r.json())}."
    except ValueError:
        return "ok", "Works: the provider accepted the key."


TESTS = {"OPENAI_API_KEY": _openai, "ANTHROPIC_API_KEY": _anthropic}


def test(name: str, http: httpx.Client | None = None) -> dict:
    """{name, state: ok|refused|unreachable|no_test|missing, note}. The note never holds the key: it is built here, then redacted."""
    value = config.secret_or_none(name)
    if not value:
        return {"name": name, "state": "missing", "note": f"{name} is not saved."}
    fn = TESTS.get(name)
    if fn is None:
        return {"name": name, "state": "no_test", "note": "Saved. It will be tested on its first real use."}
    try:
        state, note = fn(value, http)
    except httpx.HTTPError:
        state, note = "unreachable", "Could not reach the provider. The key is saved and untested."
    return {"name": name, "state": state, "note": config.redact(note)}
