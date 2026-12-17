"""Outcomes and calibration: how often the agent's predictions held, and whether another model could do a role.
Pure code: no model is asked to judge anything here (trial replays stored calls through a candidate model)."""
import hashlib
import json
import statistics
import tempfile
import time

from pydantic import BaseModel

from cc import config, db, llm

EVENTS = ("proposed", "decided", "judged")
YES = {"yes", "approve", "approved", "ok"}
SCORE_THRESHOLD = 8.0  # the critic's pass mark (cc/brain.py MIN_SCORE); a "decision" from a score is score >= this
SOFT = (llm.Refused, llm.Truncated, llm.PromptUnavailable, RuntimeError, ValueError)


def _scores(event: str, data: dict) -> list[tuple[str, float, str]]:
    """(score name, value, comment) for an event; empty when the data has nothing numeric to score."""
    if event == "proposed" and data.get("score") is not None:
        return [("cc_critic_score", float(data["score"]), "card asked for by the owner: the score did not decide it" if data.get("asked_by_owner") else "")]
    if event == "decided" and data.get("answer") is not None:
        return [("cc_owner_yes", float(str(data["answer"]).lower() in YES), str(data.get("reason") or "")[:300])]
    if event == "judged":
        out = [("cc_verdict_scale", float(data.get("verdict") == "scale"), str(data.get("verdict")))]
        if isinstance(data.get("predicted"), (int, float)) and isinstance(data.get("actual"), (int, float)):
            out.append(("cc_prediction_gap", float(data["actual"]) - float(data["predicted"]), f"predicted {data['predicted']}, actual {data['actual']}"))
        return out
    return []


def log_outcome(conn, mission_id: str, event: str, **data) -> bool:
    """Keep the outcome as a dated fact (so it can be asked about) and send it to Langfuse as a score on the mission's
    trace, with a deterministic id so a repeat does not duplicate. Best effort, never raises; True when sent."""
    try:
        m = conn.execute("SELECT app, trace_id FROM mission WHERE id=?", (mission_id,)).fetchone()
        if event not in EVENTS or m is None:
            return False
        try:
            db.set_fact(conn, m["app"], f"mission:{mission_id}", f"outcome.{event}", data, db.iso(), "learn")
        except Exception:  # e.g. the caller holds a transaction; the score below does not depend on it
            pass
        if not m["trace_id"] or not config.drive_available():
            return False
        lf = llm._lf()[0]
        for name, value, comment in _scores(event, data):
            sid = hashlib.sha256(f"cc|{mission_id}|{name}".encode()).hexdigest()[:32]
            lf.request("POST", "/api/public/scores", {"id": sid, "traceId": m["trace_id"], "name": name, "value": value,
                                                      "dataType": "NUMERIC", **({"comment": comment} if comment else {})})
        return True
    except (Exception, SystemExit):
        return False


def calibration(conn, app: str) -> dict:
    """Judged missions that carried a prediction (success_at on the card). A hit is verdict `scale`;
    inconclusive ones are counted apart and are not in n."""
    out = {"n": 0, "hits": 0, "rate": None, "inconclusive": 0, "by_lane": {}}
    for m in conn.execute("SELECT lane, verdict, card FROM mission WHERE app=? AND status='done' AND verdict IS NOT NULL", (app,)):
        if json.loads(m["card"]).get("success_at") is None:
            continue
        if m["verdict"] == "inconclusive":
            out["inconclusive"] += 1
            continue
        lane = out["by_lane"].setdefault(m["lane"], {"n": 0, "hits": 0})
        hit = m["verdict"] == "scale"
        out["n"] += 1
        out["hits"] += hit
        lane["n"] += 1
        lane["hits"] += hit
    out["rate"] = out["hits"] / out["n"] if out["n"] else None
    return out


def examples(role: str, limit: int = 50) -> list[dict]:
    """The newest stored call files for a role, each with its `path`."""
    files = sorted((config.examples_dir() / role).glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for p in files[:limit]:
        try:
            out.append({**json.loads(p.read_text()), "path": str(p)})
        except (OSError, ValueError):
            continue
    return out


def _decision(d: dict | None):
    """A comparable decision in a stored or replayed output: a verdict, a score against the pass mark, or a list of them."""
    if not isinstance(d, dict):
        return None
    if "verdict" in d:
        return d["verdict"]
    if isinstance(d.get("scores"), list):
        return tuple(s.get("score", 0) >= SCORE_THRESHOLD for s in d["scores"] if isinstance(s, dict))
    if isinstance(d.get("score"), (int, float)):
        return d["score"] >= SCORE_THRESHOLD
    return None


def _as_dict(text: str) -> dict | None:
    try:
        v = json.loads(text)
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def trial(role: str, candidate_model: str, *, n: int = 30, dry_run: bool = False, client=None,
          schema: type[BaseModel] | None = None) -> dict:
    """Replay up to n stored examples of `role` through `candidate_model` (the role's model is overridden in memory for
    these calls only; nothing is written to config, and the replays are not saved as new examples).
    schema_valid: the reply parses against `schema` when one is given, else it is a JSON object holding the keys the
    stored output had (examples hold no schema class). Only examples that carry a prompt name can be replayed."""
    from cc import constitution  # late: constitution imports missions, which imports this module
    c = config.cfg()
    current = c["models"][role]
    ex = examples(role, n)
    report = {"current_model": current, "candidate_model": candidate_model}
    if dry_run:
        local = candidate_model.startswith("local:")
        worst = 0.0 if local else sum(llm.worst_case_usd(candidate_model, e["system_chars"] + len(e["user_content"]), 16000) for e in ex)
        return {**report, "n": len(ex), "worst_case_usd": worst, "dry_run": True}
    replay = [e for e in ex if e.get("prompt_name")]
    seconds, cost, valid, same, comparable, errors = [], 0.0, 0, 0, 0, 0
    c["models"][role] = candidate_model
    saved_dir = c.get("examples_dir")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            c["examples_dir"] = tmp
            for e in replay:
                t0 = time.monotonic()
                system = {"prompt_text": constitution.system_prompt(e["prompt_name"], rules=e["prompt_name"] in constitution.RULE_BOUND)} if role in ("ceo", "critic") else {}
                try:
                    r = llm.call(role, user_content=e["user_content"], prompt_name=e["prompt_name"], schema=schema,
                                 label="trial", client=client, **system)
                except SOFT:
                    errors += 1
                    continue
                seconds.append(time.monotonic() - t0)
                cost += r.cost_usd
                got = _as_dict(r.text or "")
                if schema:
                    valid += r.parsed is not None
                elif e["parsed"] is None:
                    valid += bool(r.text)
                else:
                    valid += got is not None and e["parsed"].keys() <= got.keys()
                want = _decision(e["parsed"])
                if want is not None and _decision(got) is not None:
                    comparable += 1
                    same += _decision(got) == want
    finally:
        c["models"][role] = current
        if saved_dir is None:
            c.pop("examples_dir", None)
        else:
            c["examples_dir"] = saved_dir
    done = len(seconds)
    return {**report, "n": len(replay), "replayed": done, "errors": errors, "skipped_no_prompt": len(ex) - len(replay),
            "schema_valid": valid / done if done else None, "same_decision": same / comparable if comparable else None,
            "median_seconds": statistics.median(seconds) if seconds else None, "total_cost_usd": cost}
