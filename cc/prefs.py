"""The owner's settings. A change is stored in the database with its date and a change log. config.yaml is never rewritten.
Caps and models are not here: they stay in config.yaml.

Groups: limits, lanes, routes, formats, scoring, and the two search engines (on or off).
"""
import json

from cc import config, db, lanes, reels

CHANGES = "prefs.changes"
KEEP = 40
LIMITS = {
    "cards_per_lane": (1, 8), "cards_total": (1, 30), "cards_per_round": (1, 12), "decisions_waiting": (1, 10),
    "ideas_per_lane": (1, 10), "ideas_total": (1, 40), "idea_days": (1, 30), "running_missions": (1, 10),
    "posts_per_platform_per_day": (1, 8), "min_hours_between_posts": (1, 24), "same_book_gap_days": (1, 14),
}
SCORES = {
    "min_views": (1, 100_000, int), "tag_min_posts": (1, 50, int), "tag_min_views": (1, 100_000, int),
    "winner_floor": (0.05, 0.95, float), "shrink": (0, 20, int), "default_baseline": (0.05, 0.95, float),
    "success_x": (1.0, 3.0, float), "kill_x": (0.1, 0.99, float), "decide_after_days": (1, 30, int),
}
GROUPS = ("limits", "lanes", "routes", "formats", "scoring", "search_engines")
ROUTES = ("local",)  # posts from this Mac only; cloud schedulers are not wired


def _key(app: str, group: str) -> str:
    return f"prefs.{app}.{group}"


def _load(conn, app: str, group: str) -> dict:
    try:
        raw = json.loads(db.get_setting(conn, _key(app, group)) or "{}")
    except ValueError:
        return {}
    return raw if isinstance(raw, dict) else {}


def _whole(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _num(v, kind) -> bool:
    if kind is int:
        return _whole(v)
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def known_lanes(app: str) -> list[str]:
    lc = lanes.lcfg(app)
    names = ["reels"] + [k for k, v in lc.items() if isinstance(v, dict)]
    return list(dict.fromkeys(names))


def limits(conn, app: str) -> dict:
    """config.yaml limits, with the owner's numbers on top. Caps are not in this dict."""
    base = dict(config.cfg()["limits"])
    over = _load(conn, app, "limits").get("values") or {}
    return {**base, **{k: over[k] for k in LIMITS if k in over}}


def lane_list(conn, app: str) -> list[str]:
    """The lanes that are on: the file's list, unless the owner stored one."""
    default = list(lanes.lcfg(app)["active"])
    over = _load(conn, app, "lanes").get("values")
    if not isinstance(over, list):
        return default
    known = set(known_lanes(app))
    return [n for n in over if n in known]


def overlay_reels(conn, app: str, cfg: dict) -> dict:
    """A copy of the reels config with routes, default formats, length ranges and scoring the owner changed."""
    cfg = json.loads(json.dumps(cfg))
    routes = _load(conn, app, "routes").get("values") or {}
    if routes:
        cfg["routes"] = {**cfg.get("routes", {}), **{k: v for k, v in routes.items() if k in cfg.get("channels", {})}}
    formats = _load(conn, app, "formats").get("values") or {}
    if isinstance(formats.get("default"), list):
        cfg["default_formats"] = [f for f in formats["default"] if f in cfg.get("formats", {})]
    for name, spec in (formats.get("ranges") or {}).items():
        if name in cfg.get("formats", {}) and isinstance(spec, dict):
            cfg["formats"][name] = {**cfg["formats"][name], **{k: spec[k] for k in ("min_s", "max_s") if k in spec}}
    scoring = _load(conn, app, "scoring").get("values") or {}
    if scoring:
        cfg["scoring"] = {**cfg["scoring"], **{k: scoring[k] for k in SCORES if k in scoring}}
    return cfg


def search_on(conn, name: str) -> bool:
    return db.get_setting(conn, f"search.engine.{name}") == "on"


def _check(app: str, group: str, values) -> dict:
    if group == "limits":
        if not isinstance(values, dict) or not values:
            raise ValueError("Say which limit to change.")
        unknown = [k for k in values if k not in LIMITS]
        if unknown:
            raise ValueError(f"{unknown[0].replace('_', ' ')} is not a limit you can change here.")
        out = {}
        for k, v in values.items():
            lo, hi = LIMITS[k]
            if not _whole(v) or not lo <= v <= hi:
                raise ValueError(f"{k.replace('_', ' ')} must be a whole number from {lo} to {hi}.")
            out[k] = v
        return out
    if group == "lanes":
        if not isinstance(values, list) or not values:
            raise ValueError("At least one lane stays on.")
        known = known_lanes(app)
        bad = [n for n in values if n not in known]
        if bad:
            raise ValueError(f"{bad[0]} is not a lane.")
        if len(set(values)) != len(values):
            raise ValueError("A lane is listed twice.")
        return list(values)
    if group == "routes":
        if not isinstance(values, dict) or not values:
            raise ValueError("Say which channel to change.")
        channels = reels.rcfg(app)["channels"]
        out = {}
        for k, v in values.items():
            if k not in channels:
                raise ValueError(f"{k} is not a channel.")
            if v not in ROUTES:
                raise ValueError("A route must be local (posts from this Mac).")
            out[k] = v
        return out
    if group == "formats":
        if not isinstance(values, dict):
            raise ValueError("That is not a format change.")
        known = reels.rcfg(app)["formats"]
        default = values.get("default")
        if default is not None:
            if not isinstance(default, list) or not default:
                raise ValueError("At least one format stays on.")
            bad = [f for f in default if f not in known]
            if bad:
                raise ValueError(f"{bad[0]} is not a format.")
        ranges = values.get("ranges") or {}
        if not isinstance(ranges, dict):
            raise ValueError("Length ranges are not in the right shape.")
        clean = {}
        for name, spec in ranges.items():
            if name not in known:
                raise ValueError(f"{name} is not a format.")
            if not isinstance(spec, dict) or not _whole(spec.get("min_s")) or not _whole(spec.get("max_s")):
                raise ValueError(f"{name} needs a shortest and a longest length, in whole seconds.")
            if not 1 <= spec["min_s"] < spec["max_s"] <= 180:
                raise ValueError(f"{name} must be between 1 and 180 seconds, shortest first.")
            clean[name] = {"min_s": spec["min_s"], "max_s": spec["max_s"]}
        if default is None and not clean:
            raise ValueError("Nothing was changed.")
        return {"default": list(default) if default is not None else None, "ranges": clean}
    if group == "scoring":
        if not isinstance(values, dict) or not values:
            raise ValueError("Say which score to change.")
        out = {}
        for k, v in values.items():
            if k not in SCORES:
                raise ValueError(f"{k.replace('_', ' ')} is not a score you can change here.")
            lo, hi, kind = SCORES[k]
            if not _num(v, kind) or not lo <= v <= hi:
                raise ValueError(f"{k.replace('_', ' ')} must be from {lo:g} to {hi:g}.")
            out[k] = int(v) if kind is int else float(v)
        return out
    if group == "search_engines":
        if not isinstance(values, dict) or not values:
            raise ValueError("Say which engine to switch.")
        out = {}
        for name in ("gemini", "chatgpt"):
            if name in values:
                if not isinstance(values[name], bool):
                    raise ValueError("On or off must be yes or no.")
                out[name] = values[name]
        if not out:
            raise ValueError("Gemini and ChatGPT are the engines you can switch here.")
        return out
    raise ValueError("That is not a setting you can change here.")


def _phrase(group: str, values) -> str:
    if group == "lanes":
        return "lanes on: " + ", ".join(values)
    if group == "routes":
        return ", ".join(f"{k} {v}" for k, v in values.items())
    if group == "formats":
        bits = []
        if values.get("default") is not None:
            bits.append("on: " + ", ".join(values["default"]))
        if values.get("ranges"):
            bits.append("lengths changed")
        return "; ".join(bits) or "formats"
    if group == "search_engines":
        return ", ".join(f"{k} {'on' if v else 'off'}" for k, v in values.items())
    return ", ".join(f"{k.replace('_', ' ')} {v:g}" if isinstance(v, float) else f"{k.replace('_', ' ')} {v}" for k, v in values.items())


def _log(conn, app: str, group: str, before: str, after: str) -> None:
    log = json.loads(db.get_setting(conn, CHANGES) or "[]")
    log.insert(0, {"at": db.iso(), "app": app, "group": group, "from": before, "to": after, "by": "owner"})
    db.set_setting(conn, CHANGES, json.dumps(log[:KEEP]))


def changes(conn, app: str) -> list[dict]:
    try:
        log = json.loads(db.get_setting(conn, CHANGES) or "[]")
    except ValueError:
        return []
    return [row for row in log if row.get("app") in (app, None)]


def set_(conn, app: str, group: str, values=None, reset: bool = False) -> dict:
    """Store one group, or put it back to the file. Raises ValueError in plain words."""
    if group not in GROUPS:
        raise ValueError("That is not a setting you can change here.")
    if reset and values is not None:
        raise ValueError("Go back to the file on its own.")
    if not reset and values is None:
        raise ValueError("Nothing was changed.")
    before = _load(conn, app, group)
    if reset:
        if not before:
            return describe(conn, app)[group]
        conn.execute("DELETE FROM setting WHERE key=?", (_key(app, group),))
        if group == "search_engines":
            for name in ("gemini", "chatgpt"):
                conn.execute("DELETE FROM setting WHERE key=?", (f"search.engine.{name}",))
        _log(conn, app, group, _phrase(group, before.get("values")), "back to the file")
        return describe(conn, app)[group]
    clean = _check(app, group, values)
    prev = before.get("values")
    if isinstance(prev, dict) and isinstance(clean, dict) and group in ("limits", "routes", "scoring", "search_engines"):
        clean = {**prev, **clean}
    if group == "formats" and isinstance(prev, dict):
        if clean.get("default") is None:
            clean["default"] = prev.get("default")
        clean["ranges"] = {**(prev.get("ranges") or {}), **(clean.get("ranges") or {})}
        if clean.get("default") is None:
            clean.pop("default", None)
    elif group == "formats" and clean.get("default") is None:
        clean = {**clean, "default": (before.get("values") or {}).get("default")}
        if clean["default"] is None:
            clean.pop("default")
    if group == "search_engines":
        for name, on in clean.items():
            if on and name == "gemini" and not config.secret_or_none("GOOGLE_API_KEY"):
                raise ValueError("Gemini needs a Google API key (GOOGLE_API_KEY) before it can be switched on.")
            if on and name == "chatgpt" and not config.secret_or_none("OPENAI_API_KEY"):
                raise ValueError("ChatGPT needs an OpenAI key (OPENAI_API_KEY) before it can be switched on.")
            db.set_setting(conn, f"search.engine.{name}", "on" if on else "off")
    db.set_setting(conn, _key(app, group), json.dumps({"values": clean, "at": db.iso()}))
    _log(conn, app, group, _phrase(group, before.get("values")) if before.get("values") else "the file", _phrase(group, clean))
    return describe(conn, app)[group]


def describe(conn, app: str) -> dict:
    """What the Settings screen shows for the editable groups: the value in force, when it was changed, and the file's value."""
    rc = reels.rcfg(app)
    stored_limits = _load(conn, app, "limits")
    stored_lanes = _load(conn, app, "lanes")
    stored_routes = _load(conn, app, "routes")
    stored_formats = _load(conn, app, "formats")
    stored_scores = _load(conn, app, "scoring")
    engines = {name: search_on(conn, name) for name in ("gemini", "chatgpt")}
    eng_row = _load(conn, app, "search_engines")
    return {
        "limits": {"values": {k: limits(conn, app)[k] for k in LIMITS}, "default": {k: config.cfg()["limits"][k] for k in LIMITS if k in config.cfg()["limits"]},
                   "changed_at": stored_limits.get("at"), "readonly": {k: config.cfg()["limits"][k] for k in ("job_max_attempts", "stale_lock_minutes") if k in config.cfg()["limits"]}},
        "lanes": {"values": lane_list(conn, app), "default": list(lanes.lcfg(app)["active"]), "known": known_lanes(app), "changed_at": stored_lanes.get("at")},
        "routes": {"values": overlay_reels(conn, app, rc).get("routes") or {}, "default": rc.get("routes") or {}, "changed_at": stored_routes.get("at")},
        "formats": {"default": overlay_reels(conn, app, rc)["default_formats"], "file_default": list(rc["default_formats"]),
                    "ranges": {k: {"min_s": v["min_s"], "max_s": v["max_s"]} for k, v in overlay_reels(conn, app, rc)["formats"].items()},
                    "file_ranges": {k: {"min_s": v["min_s"], "max_s": v["max_s"]} for k, v in rc["formats"].items()}, "changed_at": stored_formats.get("at")},
        "scoring": {"values": {k: overlay_reels(conn, app, rc)["scoring"][k] for k in SCORES if k in overlay_reels(conn, app, rc)["scoring"]},
                    "default": {k: rc["scoring"][k] for k in SCORES if k in rc["scoring"]}, "changed_at": stored_scores.get("at")},
        "search_engines": {"values": engines, "changed_at": eng_row.get("at"),
                           "gemini_key": config.secret_or_none("GOOGLE_API_KEY") is not None, "chatgpt_key": config.secret_or_none("OPENAI_API_KEY") is not None},
        "changes": changes(conn, app)[:12],
    }
