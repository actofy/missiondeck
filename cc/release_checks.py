"""Close an approved engineering task only after its release and scoped production check."""
import json
import os
import re
from datetime import timedelta

from cc import config, db, ledger, links, missions, product, workflow


def _time(raw):
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", raw):
        raise ValueError("Use a UTC timestamp in YYYY-MM-DDTHH:MM:SSZ format.")
    return db.parse_iso(raw)


def _eligible(conn, m, card):
    return bool(m["approved_sig"] and m["approved_sig"] == missions.card_sig(card) and
                product.requires_release(card) and missions.work_delivered(conn, m["id"], card))


def status(conn, app, mid):
    m = conn.execute("SELECT * FROM mission WHERE app=? AND id=?", (app, mid)).fetchone()
    if not m:
        return None
    card = json.loads(m["card"])
    if not product.requires_release(card):
        return None
    rec = product.release_for(conn, app, mid)
    acceptance = db.fact_at(conn, app, f"shipped:{mid}", "acceptance") if rec else None
    if acceptance and acceptance.get("version") != rec.get("version"):
        acceptance = None
    metric = card.get("target_metric")
    due = None
    if rec:
        shipped = _time(rec["shipped_at"])
        due = (shipped.replace(hour=0, minute=0, second=0) + timedelta(days=product.RELEASE_WINDOW_DAYS + 1)
               if metric else shipped + timedelta(hours=24))
        if card.get("decide_on"):
            due = max(due, _time(card["decide_on"] + "T00:00:00Z"))
    observations=workflow.observations(conn,m,card)
    pending=next((o for o in observations if not o["passed"]),None)
    if m["status"] == "done":
        state = "verified" if (json.loads(m["result"] or "{}").get("acceptance") or {}).get("passed") is True else "historical"
    elif not rec or not (rec.get("pr_url") or rec.get("commit")):
        state = "awaiting_release"
    elif not acceptance:
        state = "awaiting_acceptance"
    elif not acceptance["passed"]:
        state = "failed"
    elif pending:
        state = pending["state"]
    elif db.utcnow() < due:
        state = "observing"
    else:
        state = "awaiting_metrics" if metric else "ready"
    return {"release": rec, "acceptance": acceptance, "due_at": db.iso(due) if due else None, "metric": metric,
            "criterion": card.get("result") or m["title"], "state": state, "observations":observations,
            **{k:v for o in observations for k,v in o.get("view",{}).items()},
            "receipt_error": db.get_setting(conn, f"release-check.error.{mid}") or None}


def _validate_check(passed, summary, reference):
    if type(passed) is not bool or not isinstance(summary, str) or not 12 <= len(summary.strip()) <= 1500:
        raise ValueError("Describe the feature scenario tested in production and the actual result in 12 to 1500 characters.")
    try:
        links.https_ref(reference, 500)
    except ValueError:
        raise ValueError("Link the specific test run or report using HTTPS without credentials, a query or a fragment.") from None


def record(conn, mid, *, version, passed, summary, reference, source="owner", checked_at=None):
    with db.tx(conn):
        m = missions._get(conn, mid)
        card = json.loads(m["card"])
        rec = product.release_for(conn, m["app"], mid)
        if not rec or rec["version"] != version or not (rec.get("pr_url") or rec.get("commit")):
            raise ValueError("Record the deployed release and its implementation reference before verifying this version.")
        if m["status"] != "running" or not _eligible(conn, m, card):
            raise ValueError("Production acceptance requires a running task with its approved implementation complete.")
        _validate_check(passed, summary, reference)
        at = checked_at or db.iso()
        if not _time(rec["shipped_at"]) <= _time(at) <= db.utcnow():
            raise ValueError("The production check must be dated between deployment and now.")
        proof = {"version": version, "passed": passed, "summary": config.redact(summary.strip()), "reference": reference,
                 "source": source, "checked_at": at, "criterion": card.get("result") or m["title"]}
        existing = db.fact_at(conn, m["app"], f"shipped:{mid}", "acceptance")
        if existing and all(existing.get(k) == v for k, v in proof.items() if k != "checked_at") and (not checked_at or existing["checked_at"] == at):
            return existing
        if existing and existing["checked_at"] > at:
            return existing  # a late file must not supersede a newer check
        if existing and existing["checked_at"] == at and source == "local_ci" and existing != proof:
            raise ValueError("Conflicting production checks share a timestamp. Supply a newer check.")
        db.set_fact(conn, m["app"], f"shipped:{mid}", "acceptance", proof, db.iso(), source)
        ledger.emit(conn, mid, "check", f"Production acceptance {'passed' if passed else 'failed'} for {version}.", data=proof)
        return proof


def _import_ci(conn, m, card):
    """Optional receipt from the operator's private local deployment/CI integration."""
    mid = m["id"]
    if not re.fullmatch(r"m_[0-9a-f]{10}", mid):
        return
    directory = config.db_path().parent / "release-checks"
    path = directory / f"{mid}.json"
    if not path.exists():
        return
    if directory.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("Invalid CI receipt location.")
    if any(s.st_mode & 0o022 or s.st_uid not in (0, os.geteuid()) for s in (directory.stat(), path.stat())):
        raise ValueError("CI receipts must be owned by the local account or root and cannot be group- or world-writable.")
    with path.open("rb") as f:
        raw = f.read(16385)
    if len(raw) > 16384:
        raise ValueError("CI receipt exceeds 16 KiB.")
    try:
        data = json.loads(raw)
    except (UnicodeError, ValueError):
        raise ValueError("CI receipt is not valid JSON.") from None
    if not isinstance(data, dict):
        raise ValueError("Invalid CI receipt.")
    required = ("version", "pr_url", "commit", "shipped_at", "checked_at", "summary", "reference")
    if (not all(isinstance(data.get(k), str) and data[k] for k in required) or data.get("app") != m["app"]
            or data.get("mission_id") != mid or data.get("plan_signature") != m["approved_sig"]
            or data.get("criterion") != (card.get("result") or m["title"]) or data.get("environment") != "production"):
        raise ValueError("CI receipt must match the app, task, approved plan, feature criterion and production build.")
    _validate_check(data.get("passed"), data["summary"], data["reference"])
    if not _time(data["shipped_at"]) <= _time(data["checked_at"]) <= db.utcnow():
        raise ValueError("CI receipt has an invalid deployment or check time.")
    j = conn.execute("SELECT output,created_at FROM job WHERE mission_id=? AND type='agent.code' AND status='done' AND dry_run=0 ORDER BY seq DESC LIMIT 1", (mid,)).fetchone()
    proof = json.loads(j["output"] or "{}") if j else {}
    if (not proof.get("checks_passed") or data["pr_url"] != proof.get("pr_url") or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", data["commit"])
            or data["commit"] != proof.get("commit") or data["shipped_at"] < j["created_at"]):
        raise ValueError("CI receipt does not identify this task's checked commit and reviewed pull request.")
    rec = product.release_for(conn, m["app"], mid)
    if not rec:
        product.mark_shipped(conn, mid, version=data["version"], pr_url=data["pr_url"], _ci=data)
    elif rec["version"] != data["version"] or rec.get("pr_url") != data["pr_url"] or rec.get("commit") != data["commit"]:
        raise ValueError("CI receipt does not match the recorded release.")
    record(conn, mid, version=data["version"], passed=data["passed"], summary=data["summary"], reference=data["reference"],
           source="local_ci", checked_at=data["checked_at"])


def review_due(conn, app=None):
    """Release checks use saved receipts. They never launch a model, publish or deploy."""
    if db.get_setting(conn, "stop") == "1":
        return []
    closed = []
    for m in missions.list_running(conn, app):
        mid, card = m["id"], m["card"]
        if not product.requires_release(card) or not _eligible(conn, m, card):
            continue
        with db.tx(conn):
            current = missions._get(conn, mid)
            if current["status"] != "running" or current["approved_sig"] != m["approved_sig"]:
                continue
            key = f"release-check.error.{mid}"
            try:
                with db.tx(conn):
                    _import_ci(conn, current, card)
            except (OSError, ValueError) as exc:
                message = str(exc) if isinstance(exc, ValueError) else "Cannot read the local CI receipt."
                if db.get_setting(conn, key) != message:
                    db.set_setting(conn, key, message)
                    ledger.emit(conn, mid, "check", message)
                continue
            if db.get_setting(conn, key):
                db.set_setting(conn, key, "")
            released = product.release_for(conn,m["app"],mid)
            if released and (released.get("commit") or released.get("pr_url")):
                workflow.observations(conn,current,card,enroll=True)
            view = status(conn, m["app"], mid)
            if view["state"] not in ("ready", "awaiting_metrics"):
                continue
            evidence = {"release": view["release"], "acceptance": view["acceptance"], "verified_at": db.iso()}
            for observation in view["observations"]:
                evidence.update(observation.get("evidence",{}))
            if metric := view["metric"]:
                value, sample = product.post_release_measure(conn, m["app"], metric, view["release"]["shipped_at"])
                if value is None:
                    continue
                missions.judge(conn, mid, value, sample, evidence=evidence)
            else:
                version = view["release"]["version"]
                missions.finish(conn, mid, {**evidence, "summary": f"Production acceptance passed for {version}. No revenue impact was measured."})
            if missions._get(conn,mid)["status"]=="done":closed.append(mid)
    return closed

workflow.timer("release checks",review_due)
