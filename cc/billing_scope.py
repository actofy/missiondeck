"""Optional authorization for one pre-priced, pre-specified collector repair in a billing investigation."""
import copy
import json
from datetime import timedelta

from cc import db, ledger, missions, product, workflow
from cc.missions import Card

CHECK = "posthog_paid_events"
TAG = "posthog.collector.omits_paid_events"
PARENT = "$approved_billing_task"
def repo_id(app):
    from cc.billing_review import collector_repo
    return collector_repo(app)

SERIES = ("billing_trial_starts", "first_purchases", "first_purchases_confirmed_production",
          "first_purchases_unverified_environment", "trial_conversions")
CACHE = {"source":"posthog", "series":list(SERIES), "max_days":90, "completed_days_only":True}


def _repo_binding(app):
    if repo_id(app) not in (product.pcfg(app).get("repos") or {}):
        return None
    repo = product.repo_info(app, repo_id(app))
    return {k:repo[k] for k in ("id", "path", "default_branch", "test_cmd")}


def scope_for(card):
    return next(((s.get("input") or {}).get("repair_scope") for s in card.get("steps",[]) if s.get("type") == "billing.evidence"), None)


def offer(conn, app):
    """Build the exact future code brief without granting authority. No live reads, jobs or model calls."""
    from cc import billing_review, config
    binding = _repo_binding(app)
    if not binding or not billing_review.available(app):
        return None
    finding = {"confirmed": True, "repo": repo_id(app), "title": "Fix omitted paid events in the PostHog collector",
               "evidence": "Only proceed when the scoped PostHog audit finds fewer eligible paying people in the fresh Command Center collector for a completed UTC day, with identical date boundaries and no offsetting surplus on another day. The worker will attach the dated diagnostic.",
               "check": "Replay the same UTC window. Count an eligible paid person once per day and exclude test receipts, internal accounts and zero-revenue events. Add a regression test and verify new production data after release."}
    card = billing_review.repair_card(conn, app, PARENT, finding)
    if not card:
        return None
    child = card.model_dump()
    model = child["run"].get("models", {}).get("worker") or config.cfg()["models"]["worker"]
    if not model.startswith("claude"):
        return None
    child["run"]["models"] = {**(child["run"].get("models") or {}), "worker":model}
    child["engineering"]["approved_repo_binding"] = binding
    if [s["type"] for s in child["steps"]] != ["product.handoff","agent.code"] or child["buys"] or child["publishes"]:
        return None
    return {"version":2,"local_cache":copy.deepcopy(CACHE),"predicate":TAG,"app":app,"max_repairs":1,"repo":repo_id(app), "model":model,
            "max_usd":child["run"]["claude_max_usd"], "plan":child}


def include(plan, scope):
    plan = copy.deepcopy(plan)
    step = next(s for s in plan["steps"] if s["type"]=="billing.evidence")
    step["input"]["repair_scope"] = scope
    step["input"]["permissions"] = ("Read aggregate billing evidence. Refresh stale local billing totals for completed days from the verified PostHog replay (five billing series, up to 90 days). If the independently verified omission matches the approved condition, "
                                    "start one repair in the Command Center checkout within its separate limit. Review the draft PR before merging or deploying.")
    plan["why"] += (f" This approval covers one conditional repair in {scope['repo']} with up to ${scope['max_usd']:.2f} "
                    "of additional model use. Merge and deployment require separate review.")
    plan["checks"] = [c for c in plan["checks"] if "separate approval" not in c] + [
        "Only the signed Command Center collector repair may start automatically. New repositories, provider settings, publishing and deployment are outside its scope.",
        "Track the repair and later provider checks on this task. Missing evidence leaves the relevant check open."]
    return plan


def frozen_child(conn,app,mid,ev):
    parent = missions._get(conn,mid)
    card = json.loads(parent["card"])
    s = scope_for(card) or {}
    finding = ev.get("repair") or {}
    if not (parent["app"]==app and parent["template"]=="billing.reconcile" and parent["status"] in ("running","paused")
            and parent["approved_sig"]==parent["card_sig"]==missions.card_sig(card)
            and (s.get("version")==2 or (s.get("version")==1 and finding.get("condition")=="zero"))
            and s.get("predicate")==TAG and s.get("app")==app and s.get("max_repairs")==1
            and finding.get("code")==TAG and finding.get("confirmed") is True and finding.get("repo")==repo_id(app)):
        return None
    child = copy.deepcopy(s.get("plan") or {})
    eng = child.get("engineering") or {}
    if not (eng.get("billing_parent_id")==PARENT and eng.get("billing_check")==CHECK and eng.get("repo")==repo_id(app)
            and eng.get("approved_repo_binding")==_repo_binding(app) and child.get("template")=="pipeline.fix"
            and child.get("run",{}).get("claude_max_usd")==s.get("max_usd") and child.get("run",{}).get("agent") is True
            and [j["type"] for j in child["steps"]]==["product.handoff","agent.code"] and not child["buys"] and not child["publishes"]):
        return None
    eng["billing_parent_id"] = mid
    return Card.model_validate(child)


def start_authorized(conn,app,mid,child_id):
    """Only the exact frozen child, proven by this parent's completed provider job, can use its original approval."""
    from cc import workflow
    row=conn.execute("SELECT id FROM job WHERE app=? AND mission_id=? AND type='billing.evidence' AND status='done' AND dry_run=0 ORDER BY seq LIMIT 1",(app,mid)).fetchone()
    if not row or conn.execute("SELECT COUNT(*) FROM mission WHERE app=? AND parent_id=? AND template='pipeline.fix'",(app,mid)).fetchone()[0]!=1:return False
    return workflow.start_authorized_child(conn,app,mid,child_id,row["id"],
            lambda c,a,m,out:frozen_child(c,a,m,out.get("evidence") or {}))


def handoff_evidence(conn,mid,app,card):
    eng = card.get("engineering") or {}
    if eng.get("billing_check")!=CHECK: return ""
    row = conn.execute("SELECT j.output FROM mission c JOIN job j ON j.mission_id=c.parent_id AND j.app=c.app "
                       "WHERE c.id=? AND c.app=? AND c.parent_id=? AND j.type='billing.evidence' AND j.status='done' AND j.dry_run=0",
                       (mid,app,eng.get("billing_parent_id"))).fetchone()
    if not row: return ""
    ev=json.loads(row["output"] or "{}").get("evidence") or {}
    return "\n\n## Observed collector fault\n" + str((ev.get("repair") or {}).get("evidence") or "")[:1500]


def reconcile_cache(ctx, report):
    """Apply only the local aggregate correction described by this running task's approval."""
    from cc import collect
    data = ctx.input
    scope = data.get("repair_scope") or {}
    app, mid = ctx.job["app"], ctx.job["mission_id"]
    local = (report.get("posthog") or {}).get("local_collection") or {}
    if (scope.get("version") != 2 or scope.get("local_cache") != CACHE or scope.get("app") != app
            or ctx.dry_run or ctx.job["type"] != "billing.evidence" or report.get("repair") or report.get("repair_required")
            or (report.get("posthog") or {}).get("status") != "ok" or local.get("status") != "ok"
            or local.get("matches") is not False or (local.get("independent_audit") or {}).get("matches") is not True
            or not local.get("replay_digest")):
        return report
    days = data.get("period_days")
    if type(days) != int or days != report.get("period_days") or not 1 <= days <= CACHE["max_days"]:
        return report

    def authorized():
        m = missions._get(ctx.conn, mid)
        signed = json.loads(m["card"])
        return (m["app"] == app and m["status"] == "running" and m["template"] == "billing.reconcile"
                and m["approved_sig"] == m["card_sig"] == missions.card_sig(signed)
                and db.get_setting(ctx.conn,"stop") != "1" and scope.get("predicate") == TAG
                and any(s["type"] == "billing.evidence" and s["input"] == data for s in signed["steps"]))

    if not authorized():
        return report
    cutoff = db.parse_iso(report["events_before"])
    if cutoff > db.utcnow():
        return report
    expected = collect.posthog_billing_rows(app, days, cutoff)
    dates = {(cutoff.date()-timedelta(days=i)).isoformat() for i in range(days)}
    keys = {(d,m,"") for d in dates for m in SERIES}
    if (set(expected) != keys or collect.billing_digest(expected) != local["replay_digest"]
            or any(type(n) not in (int,float) or not 0 <= n <= 2**53 or int(n) != n for n in expected.values())):
        return report
    placeholders = ",".join("?" for _ in SERIES)
    def read():
        rows = ctx.conn.execute("SELECT day,metric,dim,value,fetched_at FROM metric_daily WHERE app=? AND source='posthog' "
                                f"AND dim='' AND metric IN ({placeholders}) AND day BETWEEN ? AND ?",
                                (app,*SERIES,min(dates),max(dates)))
        return {(d,m,dim):(n,at) for d,m,dim,n,at in rows}
    with db.tx(ctx.conn):
        if not authorized():
            return report
        old = read()
        # Never overwrite a concurrent collection, or persist a partial day as a corrected historical value.
        updates = {k:n for k,n in expected.items() if k[0] < cutoff.date().isoformat()
                   and (k not in old or old[k][0] != n and (old[k][1] or "") < report["events_before"])}
        if not updates:
            return report
        collect._put(ctx.conn, app, "posthog", updates)
        actual = read()
        different = sum(k not in actual or actual[k][0] != n for k,n in expected.items())
        receipt = {"source":"posthog","scope":"local_daily_billing","rows_updated":len(updates),"rows_remaining":different,
                   "window_start":min(dates),"events_before":report["events_before"],"replay_digest":local["replay_digest"]}
        summary = f"Refreshed {len(updates)} stale local billing measurements for completed UTC days."
        remaining_steps = [line for line in report.get("next",[]) if not line.startswith("Refresh the five local billing series")]
        if different:
            remaining_steps.append(f"Recheck {different} local billing measurements after the next routine collection.")
        else:
            summary += f" All {len(expected)} stored measurements now match the audited PostHog replay."
        ctx.emit("check", summary, data={"local_billing_repair":receipt})
    prior = report.get("summary","")
    return {**report,"summary":f"{prior} {summary}".strip(),"next":remaining_steps,"local_repair":receipt,
            "tracking_complete":not different and local.get("expected_totals",{}).get("first_purchases",0)>0,
            "posthog":{**report["posthog"],"local_collection":{**local,"matches":not different,
                      "stored_rows":len(actual),"different_or_missing_rows":different}}}


workflow.handoff_note("billing.collector_evidence",lambda ctx,card:
    handoff_evidence(ctx.conn,ctx.job["mission_id"],ctx.job["app"],card))
