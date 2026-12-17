"""Assess aggregate billing evidence and follow scoped repairs through release and production checks."""
import json

from pydantic import BaseModel, Field

from cc import config, db, jobs, llm, missions, states, templates, tplset, workflow
from cc.missions import Buy, Card, Step

TEMPLATE = "billing.reconcile"
PROMPT = "core/command-center/billing-reconcile.md"
WAIT = "review evidence: Record the remaining billing check and a reference to its evidence."
TRACK = "billing follow-up: Waiting for implementation or production delivery evidence."
NO_BUDGET = "There is no approved model allowance (budget) remaining for this assessment."  # a money word, so the card is shown as a limit pause
BLOCKED = {"unassigned","declined","killed","rejected","expired","missing_child","scope_changed","failed","missing_release_proof","preflight",
           "regressed","inconclusive","cancelled","missing_baseline"}
# States where the linked repair or its follow-up ended without confirming delivery. The card says so plainly (Resume re-reads it; Stop or a new plan
# are the owner's other moves) instead of showing a managed "blocked" pause. A later confirming check still closes it.
ENDING = BLOCKED - {"preflight", "unassigned", "missing_baseline", "failed"}
PROVIDERS = {
    "RevenueCat": "Check production subscriptions, payment environment and purchase history.",
    "Supabase": "Cross-check subscription links and the app's internal-user rule.",
    "PostHog": "Compare purchase event names and counts with the collector's filter.",
    "Client events": "Read aggregate checkout telemetry in the scoped PostHog project.",
}


def _waiting_reason(report) -> str:
    return states.BILLING_ENDED + report["next"] if report.get("repair_state") in ENDING else TRACK


def _watching(reason) -> bool:
    return reason == TRACK or str(reason).startswith(states.BILLING_ENDED)


def available(app):
    spec=config.apps().get(app,{})
    billing=spec.get("billing") or {}
    return bool(billing.get("revenuecat_project_name") and billing.get("supabase_host") and
                billing.get("posthog_internal_cohort") and (spec.get("ids") or {}).get("posthog_project"))


def collector_repo(app):
    return (config.apps().get(app,{}).get("billing") or {}).get("collector_repo")


def prompt_for(app):
    return (config.apps().get(app,{}).get("billing") or {}).get("assessment_prompt") or PROMPT


def _prior(conn, app):
    row = conn.execute("SELECT value,valid_from FROM fact WHERE app=? AND subject='billing:reconciliation' "
                       "AND predicate='evidence' AND source='provider review' AND valid_to IS NULL "
                       "ORDER BY recorded_at DESC,id DESC LIMIT 1", (app,)).fetchone()
    if not row:
        return None
    try:
        prior = json.loads(row["value"])
    except (ValueError, TypeError):
        return None
    if not isinstance(prior,dict) or not prior.get("checked_at") or prior["checked_at"] != row["valid_from"]:
        return None
    # Frozen provider facts only. Never import arbitrary model/user facts, raw subjects or additional fields.
    keys = ("checked_at","period_days","classification_complete","tracking_complete","summary","next","limitations",
            "revenuecat","supabase","posthog","client")
    return {k:prior[k] for k in keys if k in prior}


def _build(conn, app, d):
    if not available(app):
        raise ValueError("Billing reconciliation needs billing sources configured for this workspace.")
    rows = conn.execute("""SELECT day,source,metric,value FROM (
         SELECT day,source,metric,value,ROW_NUMBER() OVER (PARTITION BY source,metric ORDER BY day DESC) AS n
         FROM metric_daily WHERE app=? AND dim='' AND source IN ('revenuecat','posthog','supabase')
         AND metric IN ('payers','mrr','first_purchases','trial_starts','trials','trial_to_paid'))
         WHERE n=1 ORDER BY source,metric""", (app,))
    snapshot = [dict(r) for r in rows]
    _, run = tplset.current(conn, TEMPLATE)
    model = (run["models"] or {}).get("worker") or config.cfg()["models"]["worker"]
    cap = run["claude_max_usd"] if not model.startswith("local:") else 0
    ctx = {"question":d.title, "title":d.title, "why":d.why, "citations":d.cites, "observations":[]}
    previous = _prior(conn, app)
    scope = {"sources":PROVIDERS, "local_snapshot":snapshot, "period_days":90, "previous_evidence":previous,
             "missing_proof":"Refresh the dated provider reconciliation and verify current coverage." if previous else
                 "Stored totals do not identify owner/test accounts or show whether store transactions reached PostHog.",
             "permissions":"The model reviews the approved question and aggregate provider data. No repository writes, deployments or publishing."}
    return Card(result=d.title, why=d.why, lane="product", cites=d.cites, template=TEMPLATE,
                steps=[Step(type="decision.collect", input={"context":ctx}), Step(type="billing.evidence", input=scope),
                       Step(type="billing.assess", input={"model":model, "max_usd":cap, "prompt_name":prompt_for(app)})],
                buys=[Buy(provider="openai",what="Billing review",why="Read the collected evidence",
                          unit_price="per token",max_usd=cap)] if model.startswith("openai:") else [],
                checks=["Classify payers only where production charges and account evidence agree.",
                        "Separate evidence of purchase events from proof that tracking is correct.",
                        "State any missing proof and give the owner a concrete next step. Any code repair needs separate approval."])


templates.register(templates.Template(TEMPLATE, "Gather billing evidence and review it with the configured model.",
    "Read Demo's billing, account, analytics and client evidence. Review aggregate findings within the signed model limit. No production changes.",
    (), _build))


class Assessment(BaseModel):
    interpretation: str = Field(min_length=1, max_length=2000)
    recommended_check: str = Field(min_length=1, max_length=1200)


@jobs.handler("billing.evidence", gated=True)
def evidence(ctx):
    from cc import billing
    if not available(ctx.job["app"]):
        raise jobs.PauseMission("Billing evidence is not configured for this workspace.")
    if ctx.dry_run:
        return {"dry_run":True, "sources":list(PROVIDERS)}
    report = billing.billing_evidence(ctx.conn, ctx.job["app"], days=ctx.input["period_days"])
    from cc import billing_scope
    report = billing_scope.reconcile_cache(ctx, report)
    if report.get("checked_at"):
        db.set_fact(ctx.conn, ctx.job["app"], "billing:reconciliation","evidence",report,report["checked_at"],"provider review")
    ctx.emit("check", report["summary"], data={"limitations":report["limitations"],"next":report["next"]})
    return {"summary":report["summary"], "evidence":report}


def _output(conn, mid, step):
    row = conn.execute("SELECT output FROM job WHERE mission_id=? AND type=? ORDER BY seq LIMIT 1",(mid,step)).fetchone()
    return json.loads(row["output"] or "{}") if row else {}


def repair_card(conn, app, mid, finding):
    """Build a candidate only for a confirmed provider fault and the configured collector repository."""
    from cc import product
    if not isinstance(finding,dict) or finding.get("confirmed") is not True:
        return None
    if any(not isinstance(finding.get(k),str) or not finding[k].strip() for k in ("repo","title","evidence","check")):
        return None
    if finding["repo"] != collector_repo(app) or finding["repo"] not in (product.pcfg(app).get("repos") or {}):
        return None
    repo = product.repo_info(app,finding["repo"])
    card = product.build_engineering_card(conn, app, kind="pipeline_fix", repo_id=repo["id"],title=finding["title"],
        why=finding["evidence"],root_cause=finding["evidence"],files=["cc/collect.py","cc/billing.py","tests/test_collect.py","tests/test_billing.py"],
        cites=["first_purchases","payers"],tests=[repo["test_cmd"]],verify_metric="first_purchases",
        success_note=finding["check"],rollback="Revert the scoped change if purchase events are lost or counted twice.",
        plan=["Reproduce the dated mismatch in this checkout with a regression test. If the checked-out collector differs from the observed build, report that discrepancy.",
              "Correct the collector and run the repository checks.", finding["check"]])
    eng = dict(card.engineering, verifiers=["purchase tracking"], verify_metric="first_purchases", baseline=0 if finding.get("condition")=="zero" else None, billing_check="posthog_paid_events", billing_parent_id=mid)
    eng["agent_prompt"] = product.render_agent_prompt(app=app, title=finding["title"],kind=eng["kind"],repo=repo,
        root_cause=finding["evidence"], evidence=eng["evidence"],files=eng["files"],plan=eng["plan"],tests=eng["tests"],
        verify_metric=eng["verify_metric"],success_note=finding["check"],rollback=eng["rollback"])
    checks = [finding["check"], *(c for c in card.checks if not c.startswith("Post-release verification tracked on ")),
              "Verify the deployed change with release evidence and fresh collector counts. The parent also checks delivery of a subsequent production purchase."]
    card = templates.stamp_card(conn, card.model_copy(update={"engineering":eng, "checks":checks}))
    # A proposal to implement a verified defect needs an executable agent step and budget. Respect the saved
    # per-template owner settings; a handoff or an exhausted cap cannot be presented as a working repair.
    if not any(s.type == "agent.code" for s in card.steps) or card.run["claude_max_usd"] <= 0.01:
        return None
    return card


def _repair_proposal(conn, app, mid, ev):
    finding = ev.get("repair")
    if not isinstance(finding,dict) or finding.get("confirmed") is not True or not finding.get("repo") or finding.get("repo") != collector_repo(app):
        return None
    existing = conn.execute("SELECT id FROM mission WHERE app=? AND parent_id=? AND template='pipeline.fix' LIMIT 1",
                            (app,mid)).fetchone()
    if existing:
        return existing["id"]
    from cc import billing_scope
    card = billing_scope.frozen_child(conn, app, mid, ev) or repair_card(conn, app, mid, finding)
    if not card:
        return None
    return missions.create(conn,app=app,lane=card.lane,title=card.result,card=card.model_dump(),theme=finding["repo"],parent_id=mid)


def _repair_required(r):
    ev = r.get("evidence") or {}
    return bool(r.get("repair_task_id") or ev.get("repair_required") or (ev.get("repair") or {}).get("confirmed") is True)


def _followup_needed(m, result):
    from cc import billing_scope
    return _repair_required(result) or bool(billing_scope.scope_for(json.loads(m["card"])))


def _follow_snapshot(conn, m, source):
    """A clean historical replay can anchor verification. It cannot confirm subsequent delivery."""
    from cc import billing_followup
    mid, app = m["id"], m["app"]
    monitor = billing_followup.status(conn, app, mid)
    if not monitor:
        try:
            monitor = billing_followup.attach(conn, app, mid)
        except ValueError:
            monitor = None  # this provider evidence cannot anchor a post-assessment check
    state = (monitor or {}).get("state")
    if state == "confirmed":
        nxt = "The scheduled check confirmed the collector totals and a sampled production purchase reached PostHog."
    elif state in {"regressed","inconclusive","cancelled"}:
        nxt = "The scheduled check could not confirm purchase tracking. Review its collector and delivery evidence."
    elif monitor:
        nxt = "The historical readings are available. Waiting for a subsequent production purchase and collector check."
    else:
        nxt = "A matching provider reading is needed before a post-assessment delivery check can start."
    return {**source, "repair_state":state if state in {"confirmed","regressed","inconclusive","cancelled"} else
            ("awaiting_delivery" if monitor else "missing_baseline"),
            "delivery_verified":state == "confirmed","repair_verified":False,"followup":monitor, "next":nxt}


def _store(conn, mid, jid, report):
    conn.execute("UPDATE mission SET result=?,updated_at=? WHERE id=?", (json.dumps(report),db.iso(),mid))
    conn.execute("UPDATE job SET output=? WHERE id=?", (json.dumps({"report":report}),jid))


def _track(conn, m, jid, original):
    """Persist the child transition and proofs without modifying either signed card."""
    from cc import billing_scope, ledger, product
    report = dict(original)
    app, mid = m["app"], m["id"]
    if not _repair_required(report):
        report = _follow_snapshot(conn,m,report)
        if report != original:
            _store(conn,mid,jid,report)
            ledger.emit(conn,mid,"check",report["next"],job_id=jid,step="billing.assess",
                        data={"repair_state":report["repair_state"], "delivery_verified":report["delivery_verified"]})
        return report
    if not report.get("repair_task_id"):
        if cid := _repair_proposal(conn,app,mid,report["evidence"]):
            child = missions._get(conn,cid)
            report.update(repair_task_id=cid, repair_plan_signature=child["card_sig"])
            _store(conn,mid,jid,report)
    cid = report.get("repair_task_id")
    child = conn.execute("SELECT * FROM mission WHERE id=? AND app=? AND parent_id=? AND template='pipeline.fix'",
                         (cid,app,mid)).fetchone() if cid else None
    if child and child["status"] == "waiting" and child["card_sig"] == report.get("repair_plan_signature"):
        if billing_scope.start_authorized(conn,app,mid,cid):
            child = missions._get(conn,cid)
    state, next_step, proof = "unassigned", "A confirmed collector fault needs a configured repository, coding agent and usable repair budget.", None
    if cid and not child:
        state, next_step = "missing_child", "The linked repair is unavailable in this workspace. Its result cannot be verified."
    elif child:
        plan = json.loads(child["card"])
        signed = report.get("repair_plan_signature")
        cs = child["status"]
        if not signed or child["card_sig"] != signed or missions.card_sig(plan) != signed or (child["approved_sig"] and child["approved_sig"] != signed):
            state, next_step = "scope_changed", "The linked repair plan changed. Review its scope and evidence before closing this investigation."
        elif cs in ("declined","killed","rejected","expired"):
            state, next_step = cs, "The linked repair was " + cs + ". The purchase tracking issue remains unresolved."
        elif cs == "waiting":
            why = db.get_setting(conn, f"workflow.preflight.{cid}")
            if why:
                state, next_step = "preflight", f"The approved repair cannot start yet. {why}"
            else:
                state, next_step = "awaiting_approval", "The proposed repair is waiting for approval."
        else:
            verification = product.verification_for(conn,app,cid) or {}
            if cs == "done":
                result = json.loads(child["result"] or "{}")
                rec, check = result.get("release"), result.get("acceptance")
                if (child["approved_sig"] != signed or not missions.work_delivered(conn,cid,plan) or not rec or not check
                        or not result.get("verified_at") or rec != verification.get("release") or check != verification.get("acceptance")
                        or not (rec.get("pr_url") or rec.get("commit")) or check.get("passed") is not True
                        or not rec.get("version") or rec["version"] != check.get("version")
                        or check.get("criterion") != plan.get("result") or not check.get("reference")):
                    state, next_step = "missing_release_proof", "The repair closed without matching release and feature-check evidence."
                else:
                    from cc import billing_followup
                    monitor = billing_followup.status(conn,app,cid) or {}
                    outcome = monitor.get("state")
                    proof = {"task_id":cid, "release":rec, "acceptance":check, "verified_at":result["verified_at"],
                             "billing_followup":monitor}
                    if outcome == "confirmed":
                        state, next_step = "verified", "The released collector passed its feature check and the payment delivery follow-up."
                    elif outcome in {"regressed","inconclusive","cancelled"}:
                        state, next_step = outcome, "The release was recorded. Review the unresolved payment delivery check on the linked repair."
                    else:
                        state, next_step = "awaiting_delivery", "The collector release was recorded. Waiting for evidence of a production purchase reaching PostHog."
            elif verification.get("state") == "failed" or conn.execute("SELECT 1 FROM job WHERE mission_id=? AND status='failed' LIMIT 1",(cid,)).fetchone():
                state, next_step = "failed", "A linked repair check failed. The issue stays open."
            elif verification.get("state") == "collector_regressed":
                state, next_step = "regressed", "The deployed collector failed its production check. The repair remains open."
            elif cs == "paused":
                state, next_step = "paused", "The linked repair is paused. Open it to see the required action."
            elif verification.get("release"):
                state, next_step = verification["state"], "Follow the linked repair through its production checks and observation window."
            else:
                state, next_step = "implementing", "Follow the linked repair through implementation, code review and release."
    if state == "verified" and report.get("needs_evidence"):
        next_step += " The original investigation still needs its remaining account or tracking evidence."
    report.update(repair_state=state, repair_verified=state=="verified", delivery_verified=state=="verified", repair_proof=proof, next=next_step)
    if report != original:
        _store(conn, mid, jid, report)
        ledger.emit(conn,mid,"check",next_step,job_id=jid,step="billing.assess",
                    data={"repair_state":state,"repair_task_id":cid})
    return report


def refresh_linked(conn, app=None):
    """Called by the existing release-review timer, including the fallback tick. Never starts a model for assessment."""
    if db.get_setting(conn,"stop") == "1":
        return []
    closed = []
    rows = conn.execute("SELECT m.id,j.id AS jid FROM mission m JOIN job j ON m.id=j.mission_id AND j.app=m.app "
                        "WHERE m.status='paused' AND m.template=? AND (m.pause_reason=? OR m.pause_reason LIKE ?) AND j.type='billing.assess' "
                        "AND j.status='paused' AND (j.error=? OR j.error LIKE ?) AND j.dry_run=0 AND (? IS NULL OR m.app=?)",
                        (TEMPLATE,TRACK,states.BILLING_ENDED+"%",TRACK,states.BILLING_ENDED+"%",app,app)).fetchall()
    for row in rows:
        mid, jid = row["id"], row["jid"]
        with db.tx(conn):
            m=missions._get(conn,mid)
            if m["status"] != "paused" or not _watching(m["pause_reason"]) or m["approved_sig"] != missions.card_sig(json.loads(m["card"])):
                continue
            report = _output(conn,mid,"billing.assess").get("report")
            if not report or not _followup_needed(m,report):
                continue
            report = _track(conn,m,jid,report)
            if not report["delivery_verified"]:
                if (why := _waiting_reason(report)) != m["pause_reason"]:
                    conn.execute("UPDATE job SET error=?,updated_at=? WHERE id=?", (why,db.iso(),jid))
                    missions.pause(conn,mid,why)
                continue
            if report["needs_evidence"] and not db.get_setting(conn, f"decision.receipt.{mid}"):
                conn.execute("UPDATE job SET error=?,updated_at=? WHERE id=?", (WAIT,db.iso(),jid))
                missions.pause(conn,mid,WAIT)
                continue
            _finish_report(conn,mid,jid,report)
            closed.append(mid)
    return closed


def _finish_report(conn, mid, jid, report):
    from cc import ledger
    result = dict(report)
    receipt = json.loads(db.get_setting(conn, f"decision.receipt.{mid}", "{}"))
    if receipt:
        result.update(operator_receipt=receipt)
    if result.get("repair_verified"):
        result["summary"] = result["evidence"]["summary"] + " The linked repair subsequently shipped and passed its production checks."
        result["code_changed"] = True
    elif result.get("delivery_verified"):
        result["summary"] = result["evidence"]["summary"] + " A later check confirmed collector totals and sampled production delivery. No code change was required."
    if receipt:
        result["summary"] += f" Operator recorded: {receipt['summary']} ({receipt['reference']})."
    _store(conn,mid,jid,result)
    # When the timer closes the parent there is no active job lease to finish the assessment.
    if conn.execute("UPDATE job SET status='done',error=NULL,locked_at=NULL,updated_at=? WHERE id=? AND status='paused' AND (error=? OR error LIKE ?)",
                    (db.iso(),jid,TRACK,states.BILLING_ENDED+"%")).rowcount:
        conn.execute("UPDATE mission SET status='running',pause_reason=NULL,updated_at=? WHERE id=? AND status='paused' AND (pause_reason=? OR pause_reason LIKE ?)", (db.iso(),mid,TRACK,states.BILLING_ENDED+"%"))
        ledger.emit(conn,mid,"done","Production purchase tracking verified.",job_id=jid,step="billing.assess")
    missions.finish(conn,mid,result,verdict=None if result["analysis_complete"] else "inconclusive")
    conn.execute("UPDATE mission SET pause_reason=NULL WHERE id=? AND status='done' AND (pause_reason IN (?,?) OR pause_reason LIKE ?)",(mid,WAIT,TRACK,states.BILLING_ENDED+"%"))
    return result


@jobs.handler("billing.assess", gated=True)
def assess(ctx):
    prompt=ctx.input["prompt_name"]
    if ctx.dry_run:
        return {"dry_run":True,"prompt_name":prompt}
    conn, mid, jid = ctx.conn, ctx.job["mission_id"], ctx.job["id"]
    upstream={r["type"]:r["output"] for r in ctx.previous_outputs()}
    ev = upstream.get("billing.evidence",{}).get("evidence")
    if not ev:
        raise jobs.PauseMission("Collect billing evidence before reviewing the payer question.")
    # Save the advisory result before pausing. An operator receipt resumes without paying for a second analysis.
    result = _output(conn, mid, "billing.assess").get("report")
    if not result:
        source = upstream.get("decision.collect",{}).get("source", {})
        budget = float(ctx.input["max_usd"])
        spent = conn.execute("SELECT COALESCE(SUM(usd),0) FROM spend WHERE mission_id=?", (mid,)).fetchone()[0]
        model = ctx.input["model"]
        if not model.startswith("local:") and spent >= budget:
            raise jobs.PauseMission(NO_BUDGET)
        content = json.dumps({"question":config.redact(str(source.get("question") or "")),
                              "requested_checks":source.get("checks",[]), "cited_metrics":source.get("citations",[]),
                              "prior_run":source.get("prior_run"),
                              "aggregate_evidence":ev}, ensure_ascii=False)
        token = llm.MODELS.set({**llm.MODELS.get(),"worker":model})
        try:
            from cc.openai_api import RunMax
            try:
                reply = llm.call("worker", prompt_name=prompt, user_content=content, schema=Assessment, max_tokens=1100,
                                 job_id=jid, mission_id=mid, app=ctx.job["app"], label="Read-only billing review",
                                 conn=conn, max_usd=max(0, budget-spent))
            except (llm.CapExceeded, RunMax, llm.LocalDisabled, llm.Stopped) as exc:
                text = config.redact(str(exc))
                raise jobs.PauseMission(states.CLAUDE_LIMIT + text if (states.CLAUDE_LIMIT + text).startswith(states.MONTH_CAP_RAW) else text) from exc  # the month's cap reads as the month cap
        finally:
            llm.MODELS.reset(token)
        complete = ev["classification_complete"] and ev["tracking_complete"]
        result = {"summary":ev["summary"], "next":" ".join(ev["next"]) or "Monitor the reconciled purchase counts. No client repair was verified.",
                  "evidence":ev, "review":reply.parsed.model_dump(),
                  "model":reply.model,"prompt_name":prompt,"trace_id":reply.trace_id,"analysis_complete":bool(complete),
                  "needs_evidence":not complete,"code_changed":False, "repair_verified":False,
                  "assessment_scope":"Historical reconciliation of the measured period. A fresh production transaction requires separate delivery evidence."}
        with db.tx(conn):
            _store(conn,mid,jid,result)
            ctx.emit("check", result["summary"], data={"next":result["next"],"review":result["review"]})
    if _followup_needed(missions._get(conn,mid),result):
        with db.tx(conn):
            result = _track(conn,missions._get(conn,mid),jid,result)
        if not result["delivery_verified"]:
            raise jobs.PauseMission(_waiting_reason(result))
    if result["needs_evidence"] and not db.get_setting(conn, f"decision.receipt.{mid}"):
        raise jobs.PauseMission(WAIT)
    with db.tx(conn):
        result = _finish_report(conn,mid,jid,result)
    return {"summary":result["summary"],"report":result}

def _pause(m,card):
    if card.get("template")!=TEMPLATE:return None
    raw=m["result"]
    report=raw if isinstance(raw,dict) else json.loads(raw or "{}")
    return {"phase":"blocked" if report.get("repair_state") in BLOCKED else "results",
            "why":report.get("next") or "Following the linked purchase tracking repair.","step":"billing.assess",
            "resume_error":"This investigation follows a linked repair or scheduled billing check automatically. See its latest evidence for the next step."}

workflow.timer("billing investigations",lambda conn:refresh_linked(conn))
workflow.pause_view("billing follow-up: ",_pause)

