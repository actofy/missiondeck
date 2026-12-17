"""Read models for /api/v2. Words on the screen, ids only under the run."""
from cc.engine.lanes import MODE_WORD, catalog
from cc.engine.store import Engine


def _word(run: dict) -> str:
    if run.get("status") == "completed":
        return "Done"
    if run.get("status") == "failed":
        return "Problem"
    if run.get("hold") == "approval":
        return "Needs you"
    if run.get("status") == "running":
        return "Running"
    if run.get("status") == "waiting":
        return "Waiting"
    return "Waiting"


def lanes(engine: Engine, app: str) -> dict:
    rows = []
    for lane in catalog():
        state = engine.lanes[lane["slug"]]
        runs = [r for r in engine.runs.values() if r.get("flow") == lane["slug"]]
        last = runs[-1] if runs else None
        if not lane["built"]:
            nxt = "Not built yet. It stays with you until this lane is switched on."
        elif state["frozen"]:
            nxt = "Volume and spend increases are frozen."
        elif state["paused"]:
            nxt = "Paused."
        elif last and last.get("status") != "completed":
            nxt = _word(last)
        else:
            nxt = "Ready for its next Watch run." if lane["shape"] == "watch" else "Ready when a suggestion is started."
        rows.append({**lane, "mode": state["mode"], "mode_word": MODE_WORD[state["mode"]], "paused": state["paused"],
                     "why": state["why"], "last_result": last.get("status") if last else None, "next_step": nxt, "app": app})
    return {"app": app, "lanes": rows}


def queue(engine: Engine, app: str) -> dict:
    groups = {"needs_you": [], "running": [], "done": []}
    for run in engine.runs.values():
        word = _word(run)
        row = {"id": run["id"], "flow": run.get("flow"), "word": word, "hold": run.get("hold"), "stage": run.get("stage")}
        if word == "Done":
            groups["done"].append(row)
        elif word == "Running":
            groups["running"].append(row)
        else:
            groups["needs_you"].append(row)
    return {"app": app, **groups}


def run_page(engine: Engine, run_id: str) -> dict | None:
    run = engine.runs.get(run_id)
    if not run:
        return None
    steps = [s for s in engine.steps if s["run_id"] == run_id]
    return {"id": run_id, "word": _word(run), "run": run, "steps": steps, "measures": engine.measures}


def improve(engine: Engine, app: str) -> dict:
    rows = [{"id": s["id"], "flow": s["flow"], "target": s["target"], "status": s["status"]} for s in engine.suggestions]
    return {"app": app, "suggestions": rows, "empty": "No suggestion yet. A lane writes one after its Watch run." if not rows else ""}


def system(engine: Engine) -> dict:
    findings = list(engine.findings)
    empty = "" if engine.proofs or findings else "No proof has been recorded yet."
    return {"proofs": engine.proofs, "stopped": engine.stopped, "findings": findings, "project": engine.project, "empty": empty}
