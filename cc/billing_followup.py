"""A bounded, read-only follow-up of a verified billing collector correction."""
import json
from datetime import timedelta, timezone
from uuid import uuid4

from cc import billing, collect, db, ledger, missions, product

MAX_ATTEMPTS = 7
MAX_DAYS = 7
# The routine collector must have a chance to reread each completed UTC day.
SETTLE_HOURS = 6
_STOPPED = {"stopped","killed","rejected","expired","declined","cancelled","canceled","failed"}


def _midnight(at):
    return at.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def _start(anchor):
    day = _midnight(anchor)
    return day if day == anchor else day + timedelta(days=1)


def _leg(state, summary, **details):
    return {"state":state, "summary":summary, **details}


def status(conn, app, mid):
    row = conn.execute("SELECT mission_id,scope,anchor_at,version,state,due_at,attempts,checked_at,result "
                       "FROM billing_followup WHERE app=? AND mission_id=?", (app, mid)).fetchone()
    if not row:
        return None
    d = dict(row)
    return {**{k:v for k,v in d.items() if k != "result"}, **json.loads(d["result"]), "max_attempts":MAX_ATTEMPTS}


def is_collector_repair(conn, m, card):
    eng = card.get("engineering") or {}
    if not (m["template"] == "pipeline.fix" and eng.get("repo") and
            eng.get("billing_check") == "posthog_paid_events" and m["parent_id"] and eng.get("billing_parent_id") == m["parent_id"]
            and m["approved_sig"] and m["approved_sig"] == missions.card_sig(card)):
        return False
    return bool(conn.execute("SELECT 1 FROM mission WHERE id=? AND app=? AND template='billing.reconcile'",
                             (m["parent_id"],m["app"])).fetchone())


def _historical_anchor(conn, app, mid):
    # The baseline must be this task's tagged, local backfill verification receipt and the app's provider fact.
    event = conn.execute("SELECT data FROM run_event WHERE mission_id=? AND kind='check' AND "
                         "json_extract(data,'$.review_kind')='billing_provider_review' AND "
                         "json_extract(data,'$.receipt')='billing-90-day-backfill-v1' ORDER BY id DESC LIMIT 1", (mid,)).fetchone()
    if not event:
        return None
    proof = json.loads(event[0]).get("review") or {}
    at = proof.get("checked_at")
    summary = (proof.get("posthog") or {}).get("local_collection") or {}
    if not at or not (proof.get("tracking_complete") and summary.get("matches") and summary.get("stored_rows",0)>0):
        return None
    fact = conn.execute("SELECT value FROM fact WHERE app=? AND subject='billing:reconciliation' AND "
                        "predicate='evidence' AND source='provider review' AND valid_from=? ORDER BY id DESC LIMIT 1",
                        (app,at)).fetchone()
    return at if fact and json.loads(fact[0]) == proof else None


def _plan_anchor(conn, m, card):
    from cc import billing_scope
    scope = billing_scope.scope_for(card) or {}
    if (m["status"] not in ("running","paused") or m["template"] != "billing.reconcile"
            or m["approved_sig"] != missions.card_sig(card) or scope.get("app") != m["app"]
            or scope.get("predicate") != billing_scope.TAG):
        return None
    job = conn.execute("SELECT output FROM job WHERE app=? AND mission_id=? AND type='billing.evidence' "
                       "AND dry_run=0 AND status='done' ORDER BY seq LIMIT 1", (m["app"],m["id"])).fetchone()
    evidence = json.loads(job[0] or "{}").get("evidence") if job else None
    local = ((evidence or {}).get("posthog") or {}).get("local_collection") or {}
    if (evidence and evidence.get("tracking_complete") is True and not evidence.get("repair_required") and not evidence.get("repair")
            and local.get("matches") is True and local.get("stored_rows",0)>0 and local.get("expected_rows")==local["stored_rows"]):
        return evidence.get("checked_at")
    return None


def attach(conn, app, mid):
    """Enroll one existing release or independently verified local correction. Does not change a signed card or its jobs."""
    with db.tx(conn):
        m = conn.execute("SELECT * FROM mission WHERE app=? AND id=?", (app,mid)).fetchone()
        if not m:
            raise ValueError("No such task in this workspace.")
        if old := status(conn,app,mid):
            return old
        if m["status"] in _STOPPED:
            raise ValueError("Cannot attach a check to stopped work.")
        card = json.loads(m["card"])
        version = None
        if is_collector_repair(conn,m,card):
            release = product.release_for(conn,app,mid)
            if not release or not (release.get("commit") or release.get("pr_url")):
                raise ValueError("Record the deployed collector release first.")
            anchor,version,scope = release["shipped_at"],release["version"],"collector_release"
        elif observed := _plan_anchor(conn,m,card):
            anchor,scope = observed,"billing_plan_observation"
        else:
            anchor,scope = _historical_anchor(conn,app,mid),"local_collector_verification"
        if not anchor or db.parse_iso(anchor) > db.utcnow():
            raise ValueError("This task has no trusted verification of a collector correction.")
        first = _start(db.parse_iso(anchor))
        due = db.iso(first + timedelta(days=1,hours=SETTLE_HOURS))
        initial = {"summary":"Waiting for a complete UTC day after verification and a routine collection.",
                   "window_start":db.iso(first), "window_end":None,
                   "collector":_leg("pending","The corrected historical totals are the baseline."),
                   "delivery":_leg("pending","A new paid transaction needs its own delivery evidence.")}
        conn.execute("INSERT INTO billing_followup(mission_id, app, anchor_at, version, scope, state, due_at, result) "
                     "VALUES(?,?,?,?,?,'pending',?,?)",(mid,app,anchor,version,scope,due,json.dumps(initial)))
        ledger.emit(conn,mid,"wait",f"Post-fix billing check scheduled for {due}. Both stages use aggregate evidence.",
                    data={"review_kind":"billing_followup","due_at":due,"anchor_at":anchor})
        return status(conn,app,mid)


def _provider_days(app, start, stop):
    cohort = collect._posthog_cohort(app)
    # An independent raw-event query. It does not read the collector's generated query or reference its output.
    query = (f"SELECT toString({collect.DAY}), uniqExact(person_id) FROM events WHERE "
             f"timestamp >= toDateTime('{start:%Y-%m-%d %H:%M:%S}','UTC') AND timestamp < toDateTime('{stop:%Y-%m-%d %H:%M:%S}','UTC') "
             "AND event IN ('rc_initial_purchase_event','rc_trial_converted_event') "
             f"AND {billing.RC_PAID} AND NOT {billing.RC_SANDBOX} AND person_id NOT IN COHORT {cohort} GROUP BY 1")
    dates = {(start.date()+timedelta(days=i)).isoformat():0 for i in range((stop-start).days)}
    for day,count in collect.scoped_hogql(app,query):
        if day not in dates or type(count) is not int or count < 0:
            raise ValueError("Unexpected daily billing query response.")
        dates[day] = count
    return dates


def _collector(conn,app,start,stop,previous):
    expected = _provider_days(app,start,stop)
    actual = {r["day"]:r for r in conn.execute("SELECT day,value,fetched_at FROM metric_daily WHERE app=? AND source='posthog' "
              "AND metric='first_purchases' AND dim='' AND day>=? AND day<?",(app,start.date().isoformat(),stop.date().isoformat()))}
    differences,missing = [],[]
    prior = {d["day"]:d for d in previous.get("differences",[])}
    repeated = False
    for day,number in expected.items():
        row = actual.get(day)
        end = db.parse_iso(day+"T00:00:00Z")+timedelta(days=1)
        if row is None or not row["fetched_at"] or row["fetched_at"] < db.iso(end):
            missing.append(day)
        elif row["value"] != number:
            delta = {"day":day,"posthog":number,"stored":row["value"],"collected_at":row["fetched_at"]}
            old = prior.get(day)
            if old and old["posthog"]==number and old["stored"]==row["value"] and old["collected_at"] < row["fetched_at"]:
                repeated = True
            differences.append(delta)
    detail = {"posthog_person_days":sum(expected.values()), "days_compared":len(expected)-len(missing),
              "missing_days":missing, "differences":differences}
    if repeated:
        return _leg("regressed","The same completed-day mismatch remained after another local collection.",**detail)
    if differences or missing:
        return _leg("missing","A local daily reading is missing, stale or differs. A later collection can distinguish lag from a regression.",**detail)
    if not sum(expected.values()):
        return _leg("missing","No eligible paid events were observed after the fix in these completed days.",**detail)
    return _leg("confirmed","New eligible paid activity was present. Each daily PostHog count matched the stored collector count.",**detail)


def _delivery(app,start,stop):
    from cc import billing_delivery
    return billing_delivery.observe(app,start,stop)


def _claim(conn, now):
    with db.tx(conn):
        row = conn.execute("SELECT f.*,m.status AS mission_status FROM billing_followup f JOIN mission m ON m.id=f.mission_id "
                           "AND m.app=f.app WHERE f.due_at<=? ORDER BY f.due_at LIMIT 1",(db.iso(now),)).fetchone()
        if not row:
            return None
        claim = uuid4().hex
        reason = ("Cancelled because the task was stopped." if row["mission_status"] in _STOPPED
                  else "The bounded check ended without a final provider response." if row["attempts"]>=MAX_ATTEMPTS else None)
        if reason:
            d = json.loads(row["result"])
            d["summary"] = reason
            state = "cancelled" if reason.startswith("Cancelled") else "inconclusive"
            conn.execute("UPDATE billing_followup SET state=?,due_at=NULL,claim=NULL,result=? WHERE mission_id=?",
                         (state,json.dumps(d),row["mission_id"]))
            ledger.emit(conn,row["mission_id"],"check",reason,data={"review_kind":"billing_followup","state":state})
            return None
        conn.execute("UPDATE billing_followup SET state='running',attempts=attempts+1,claim=?,due_at=? WHERE mission_id=?",
                     (claim,db.iso(now+timedelta(minutes=10)),row["mission_id"]))
        return dict(row),claim


def run_due(conn):
    """Lease at most one follow-up without blocking SQLite during provider reads. Each task has seven daily attempts at most."""
    if db.get_setting(conn,"stop")=="1":
        return
    now = db.utcnow()
    leased = _claim(conn,now)
    if not leased:
        return
    row,claim = leased
    first = _start(db.parse_iso(row["anchor_at"]))
    stop = _midnight(now - timedelta(hours=SETTLE_HOURS))
    start = max(first,stop - timedelta(days=MAX_DAYS))
    if start >= stop:
        raise ValueError("The scheduled observation window has not ended.")
    try:
        col = _collector(conn,row["app"],start,stop,json.loads(row["result"])["collector"])
    except Exception:
        col = _leg("missing","The scoped PostHog or local collector readings were unavailable.")
    try:
        delivery = _delivery(row["app"],start,stop)
    except Exception:
        delivery = _leg("missing","Scoped production transaction evidence was unavailable.")
    pair = {col["state"],delivery["state"]}
    state = ("regressed" if "regressed" in pair else "confirmed" if pair == {"confirmed"} else
             "inconclusive" if row["attempts"]+1>=MAX_ATTEMPTS else "waiting")
    label = {"regressed":"A post-fix check found a mismatch.", "confirmed":"Both checks passed for this observation window.",
             "inconclusive":"The observation period ended without full delivery evidence.", "waiting":"The follow-up is still waiting for sufficient evidence."}[state]
    result = {"collector":col,"delivery":delivery,"window_start":db.iso(start),"window_end":db.iso(stop),"summary":label}
    with db.tx(conn):
        current = conn.execute("SELECT status FROM mission WHERE app=? AND id=?",(row["app"],row["mission_id"])).fetchone()
        if not current or current["status"] in _STOPPED:
            state,label = "cancelled","The task was stopped during the billing check."
            result["summary"] = label
        due = db.iso(now + timedelta(days=1)) if state=="waiting" else None
        wrote = conn.execute("UPDATE billing_followup SET state=?,due_at=?,checked_at=?,claim=NULL,result=? "
                             "WHERE mission_id=? AND claim=?",
                             (state,due,db.iso(now),json.dumps(result),row["mission_id"],claim)).rowcount
        if wrote:
            ledger.emit(conn,row["mission_id"],"check",label,data={"review_kind":"billing_followup","state":state,"due_at":due,**result})
    return state if wrote else None

def _release_observation(conn,app,mid):
    check=status(conn,app,mid)
    leg=(check or {}).get("collector") or {}
    return {"passed":leg.get("state")=="confirmed","state":"collector_regressed" if leg.get("state")=="regressed" else "awaiting_collector",
            "view":{"billing_followup":check},"evidence":{"collector_check":leg} if leg else {}}


from cc import workflow
workflow.release_observer("purchase tracking",is_collector_repair,_release_observation,lambda conn,app,mid:attach(conn,app,mid))
workflow.timer("billing follow-ups",lambda conn:run_due(conn))
