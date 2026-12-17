"""Can this card run right now? Cheap: the stop switch, what its template needs (connections), each OpenAI model its steps call (allowed by the
key's project; the model list is cached), Claude money left this month for the card's maximum, and, as information only, room to run another card (a full limit makes the card wait, never refuses it). A card with no steps (a question) needs nothing."""
import re
from pathlib import Path

from cc import pricing, config, connections, db, tplset


def check(conn, card: dict, app: str | None = None) -> dict:
    """{ok, items: [{name, ok, fix}]}. `fix` is empty for an item that is fine."""
    if not card.get("steps"):
        return {"ok": True, "items": []}
    run = tplset.run_of(conn, card)
    items = []

    def add(name: str, ok: bool, fix: str = "") -> None:
        items.append({"name": name, "ok": ok, "fix": "" if ok else fix})

    add("Stop switch is off", db.get_setting(conn, "stop") != "1", "The stop switch is on. Turn it off in Settings when you want things to run.")
    units = [st for s in card["steps"] if str(s.get("type")).startswith("unit.") and (st := (s.get("input") or {}).get("step"))]
    groups = connections.needs(card.get("template"), run)
    rows = connections.listing(conn)
    names = {r["id"]: r["name"] for r in rows}
    bad = {b["name"]: b["fix"] for b in connections.failing(rows, groups)}
    for g in groups:
        label = " or ".join(names.get(i, i) for i in g)
        add(label, label not in bad, bad.get(label, ""))
    if not bad:
        openai_items(conn, units, add)
    if any(i in pricing.RATES["anthropic"]["text"] for g in groups for i in g) and run["claude_max_usd"] > 0:
        cap = pricing.cap_usd("anthropic", conn)
        room = cap - db.month_spend(conn, "anthropic")
        add("Claude money left this month", room >= run["claude_max_usd"],
            f"${max(room, 0):.2f} is left of this month's ${cap:.2f}, and this card may use up to ${run['claude_max_usd']:.2f}. Lower its Claude maximum, or change the provider budget in Settings.")
    if tplset.AGENT_STEP in [s.get("type") for s in card["steps"]]:
        agent_items(card, add, app)
    from cc import prefs  # late: prefs imports lanes
    limit = (prefs.limits(conn, app) if app else config.cfg()["limits"])["running_missions"]  # R26: the limit Settings shows
    running = conn.execute("SELECT COUNT(*) FROM mission WHERE status='running'").fetchone()[0]
    items.append({"name": "Room to run", "ok": True, "fix": "", "info": f"{running} of {limit} running slots in use."
                  + ("" if running < limit else " It starts by itself when one frees up.")})  # information only: a full limit never refuses a yes
    return {"ok": all(i["ok"] for i in items), "items": items}


def openai_items(conn, units: list[dict], add) -> None:
    """Each OpenAI model the card's steps call: its budget is on, it is priced, and the key's project allows it (the same words as the gate
    before each call, so a card that would stop at its first picture is stopped before the yes)."""
    from cc import adapters, flows, openai_api
    seen = set()
    for st in flows.walk(units):
        u = None if st.get("part") else flows.UNITS.get(st["unit"])
        if not (u and u.capability):
            continue
        try:
            a, model = adapters.resolve(u.capability, st.get("model"))
        except ValueError:  # a provider no longer offered: the flow check says so
            continue
        kind, model = ("image" if u.capability == "image" else "text"), model.removeprefix("openai:")
        if a.provider != "openai" or (kind, model) in seen:
            continue
        seen.add((kind, model))
        why = openai_api.can_call(conn, kind, model)
        add(f"OpenAI {model}", why is None, f"{why}." if why else "")


def agent_items(card: dict, add, app: str | None = None) -> None:
    """What a card the agent writes code for needs on this Mac: the repo folder, and the tools its checks use (the CLI and gh are connections)."""
    from cc import agent
    repo = agent.card_repo(card, app)
    add("Repo folder is there", bool(repo and repo["exists"]), "The agent works in a copy of the repo, and its folder was not found" + (f": {repo['path']}." if repo else "."))
    if repo and repo["exists"]:
        if agent.venv_pytest_args(repo["test_cmd"]) is not None:
            import os
            venv = Path(repo["path"]) / ".venv" / "bin"
            add("pytest for the repo's checks", all((venv / t).is_file() and os.access(venv / t, os.X_OK) for t in ("python", "pytest")),
                "Install the repo's test dependencies in its registered .venv. The isolated worktree runs its own code with that interpreter.")
            return
        tools = list(dict.fromkeys(seg.split()[0] for seg in re.split(r"&&|;", repo["test_cmd"]) if seg.split()))
        for t in tools:
            ok = bool(connections._which(t)) or (Path(repo["path"]) / t).is_file()
            add(f"{t} for the repo's checks", ok, f"Install it: brew install {t}." if t in connections.TOOLS else f"The checks run `{t}`, which was not found.")


def why_not(pf: dict) -> str | None:
    """The first thing that fails, as one plain sentence; None when all is well."""
    bad = next((i for i in pf["items"] if not i["ok"]), None)
    return f"{bad['name']}: {bad['fix']}" if bad else None
