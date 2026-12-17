import json
from datetime import timedelta
from urllib.error import HTTPError

import pytest

from cc import billing, collect, config, db


U1 = "11111111-1111-4111-8111-111111111111"
U2 = "22222222-2222-4222-8222-222222222222"
U3 = "33333333-3333-4333-8333-333333333333"
RCURL = "https://api.revenuecat.com/v2/projects/proj_test"
SBURL = "https://testproject.supabase.co/rest/v1"


def paid(sid, **kw):
    return dict({"id": sid, "environment": "production", "gives_access": True, "status": "active", "ownership": "purchased",
                 "store": "app_store", "total_revenue_in_usd": {"gross": 9}}, **kw)


@pytest.fixture
def providers(monkeypatch, tmp_path):
    (tmp_path / "billing.env").write_text("SUPABASE_URL=https://testproject.supabase.co\nSUPABASE_SERVICE_ROLE_KEY=never-print-service-key\n")
    spec = {"billing": {"collector_repo":"command-center", "supabase_host": "testproject.supabase.co", "supabase_env_file": "billing.env",
                        "revenuecat_project_name": "Bound", "posthog_internal_cohort": 42}, "ids": {"posthog_project": 123},
            "product": {"repos": {"app": {"path": str(tmp_path)}, "command-center": {"path": str(tmp_path)}}}}
    monkeypatch.setattr(config, "apps", lambda: {"demo": spec, "outreach": {}})
    monkeypatch.setattr(config, "secret", lambda name: "123" if name == "POSTHOG_PROJECT_ID" else "secret-never-log")
    ph = [["rc_initial_purchase_event", 5, 5, 0, 0, 5, 0, 0, 5, 5, 5]]
    store = {"projects": [{"name": "Other", "id": "proj_other"}, {"name": "Bound", "id": "proj_test"}],
             "active": 2, "candidates": [U1, U2, U3],
             "subs": {U1: [paid("sub_1")], U2: [paid("sub_2")], U3: [paid("sub_3", environment="sandbox")]},
             "internal": {U1: False, U2: True}, "ph": ph, "spec": spec}
    def read(url, headers, params=None):
        assert "profiles" not in url and "auth/" not in url
        if url == billing.RC:
            return {"items": store["projects"]}
        if url == RCURL + "/metrics/overview":
            return {"metrics": [{"id": "active_subscriptions", "value": store["active"]}]}
        if url == SBURL + "/subscriptions":
            assert params["select"] == "user_id" and params["status"] == "eq.active"
            return [{"user_id": u} for u in store["candidates"]]
        if url.endswith("/subscriptions") and url.startswith(RCURL + "/customers/"):
            assert params["environment"] == "production"
            return {"items": store["subs"][url.split("/")[-2]], "next_page": store.get("more", None)}
        if url == SBURL + "/rpc/is_internal_user":
            return store["internal"].get(params["p_user_id"])
        pytest.fail("Unexpected provider read")
    monkeypatch.setattr(billing, "_get", read)
    def hogql(sql):
        assert "IN COHORT 42" in sql and "uniqExact(person_id)" in sql
        if "GROUP BY event" in sql:
            return store["ph"]
        assert "uniqExact(person_id) FROM events" in sql and "GROUP BY 1" in sql
        return store.get("ph_days", [[db.utcnow().date().isoformat(), 5]])
    monkeypatch.setattr(collect, "_hogql", hogql)
    return store


def test_bounded_join_subscriptions_not_checkout_or_trials(providers):
    e = billing.billing_evidence(None, "demo")
    assert e["classification_complete"] and e["tracking_complete"] and e["next"] == []
    s = e["supabase"]
    assert (s["candidate_accounts"], s["matched_accounts"], s["external_paid_subscriptions"], s["internal_paid_subscriptions"]) == (3, 2, 1, 1)
    assert e["posthog"]["events"]["rc_trial_converted_event"]["events"] == 0
    assert all(v not in json.dumps(e) for v in [U1, U2, U3, "sub_1", "never-print-service-key", "secret-never-log"])


@pytest.mark.parametrize("sub", [paid("sub", environment="sandbox"), paid("sub", store="promotional"), paid("sub", status="trialing"),
                                  paid("sub", total_revenue_in_usd={"gross": 0}), paid("sub", ownership="family_shared"),
                                  paid("sub", status="expired"), paid("sub", gives_access=False)])
def test_paid_evidence_excludes_nonqualifying_entitlements(providers, sub):
    providers["subs"][U1] = [sub]
    e = billing.billing_evidence(None, "demo")
    assert not e["classification_complete"] and e["supabase"]["unclassified_active_subscriptions"] == 1 and e["next"]


def test_pagination_and_conflicting_aliases_are_inconclusive(providers):
    providers["more"] = "next"
    assert billing.billing_evidence(None, "demo")["classification_complete"] is False
    providers.pop("more")
    providers["subs"][U2] = [paid("sub_1")]
    e = billing.billing_evidence(None, "demo")
    assert not e["classification_complete"] and e["supabase"]["external_paid_subscriptions"] == 0


def test_no_guessing_when_project_cohort_or_candidate_scope_is_missing(providers, monkeypatch):
    providers["projects"].pop()
    providers["spec"]["ids"]["posthog_project"] = 999
    e = billing.billing_evidence(None, "demo")
    assert e["supabase"]["status"] == e["posthog"]["status"] == e["revenuecat"]["status"] == "unavailable"
    assert not e["tracking_complete"] and not e["classification_complete"]
    monkeypatch.setattr(billing, "_get", lambda *a: pytest.fail("unbound workspace must not contact the provider"))
    billing.billing_evidence(None, "outreach")


def test_large_candidate_set_and_misbound_credentials_are_rejected(providers):
    providers["candidates"] = [U1] * (billing.MAX_CANDIDATES + 1)
    e = billing.billing_evidence(None, "demo")
    assert not e["classification_complete"] and "limit" in e["supabase"]["reason"]
    providers["spec"]["billing"]["supabase_host"] = "other.supabase.co"
    assert "binding" in billing.billing_evidence(None, "demo")["supabase"]["reason"]


def test_provider_errors_do_not_leak_urls_or_customer_ids(monkeypatch):
    class Opener:
        def open(self, req, **kw):
            raise HTTPError(req.full_url, 403, "private", {}, None)
    monkeypatch.setattr(billing, "build_opener", lambda *args: Opener())
    with pytest.raises(billing.SourceError, match=r"^Provider returned HTTP 403\.$"):
        billing._get(RCURL + "/" + U1, {}, {"p_user_id": U2})


def test_no_events_is_not_proof_tracking_is_broken(providers):
    providers["ph"] = []
    e = billing.billing_evidence(None, "demo")
    assert e["classification_complete"] and not e["tracking_complete"] and e["next"]


def test_worker_checks_saved_daily_counts_before_reporting_tracking_complete(providers, conn, monkeypatch):
    from cc import db
    day = db.utcnow().date().isoformat()
    rows = {(day, "first_purchases", ""): 5, (day, "first_purchases_confirmed_production", ""): 0,
            (day, "first_purchases_unverified_environment", ""): 5, (day, "trial_conversions", ""): 0,
            (day, "billing_trial_starts", ""): 6}
    monkeypatch.setattr(collect, "posthog_billing_rows", lambda *a: rows)
    before = billing.billing_evidence(conn, "demo", 1)
    assert not before["tracking_complete"] and "Refresh the five local" in before["next"][0] and "repair" not in before
    collect._put(conn, "demo", "posthog", rows)
    after = billing.billing_evidence(conn, "demo", 1)
    assert after["tracking_complete"] and after["posthog"]["local_collection"]["matches"] and "repair" not in after
    assert after["posthog"]["local_collection"]["expected_totals"]["first_purchases"] == 5


def test_fresh_zero_despite_direct_eligible_people_yields_repair_not_a_backfill(providers, conn, monkeypatch):
    day = db.utcnow().date().isoformat()
    prior = (db.utcnow().date()-timedelta(days=1)).isoformat()
    providers["ph_days"] = [[prior,5]]
    rows = {(d, "first_purchases", ""): 0.0 for d in [day,prior]}
    monkeypatch.setattr(collect, "posthog_billing_rows", lambda *args: rows)
    collect._put(conn, "demo", "posthog", rows)  # even fully refreshed local zeros can reflect a collector bug
    ev = billing.billing_evidence(conn, "demo", 2)
    assert ev["posthog"]["local_collection"]["matches"] and ev["tracking_complete"]
    assert ev["repair"]["condition"] == "zero" and ev["repair"]["repo"] == "command-center" and prior in ev["repair"]["evidence"]
    # Excluded raw transactions alone cannot prove a fault. Nor can a collector response for a different date.
    providers["ph_days"] = []
    assert "repair" not in billing.billing_evidence(conn, "demo", 2)
    providers["ph_days"] = [[prior,5]]
    rows.clear()
    rows[("2001-01-01", "first_purchases", "")] = 0
    assert "repair" not in billing.billing_evidence(conn, "demo", 2)


def test_audit_and_collector_use_identical_bounds_and_cohort(providers, conn, monkeypatch):
    from datetime import datetime, timezone
    from cc import db
    fixed = datetime(2026, 12, 7, 0, 0, 0, 5000, tzinfo=timezone.utc)
    monkeypatch.setattr(db, "utcnow", lambda: fixed)
    calls = []
    def query(sql):
        calls.append(sql)
        if "GROUP BY event" in sql: return providers["ph"]
        return [["2026-12-06",5]] if "uniqExact(person_id) FROM events" in sql else []
    monkeypatch.setattr(collect, "_hogql", query)
    ev = billing.billing_evidence(conn, "demo", 2)
    assert ev["repair"]["confirmed"] and len(calls) == 3
    assert "uniqExact(person_id) FROM events" in calls[1] and "uniqExactIf" not in calls[1]
    assert "uniqExactIf" in calls[2]
    for sql in calls:
        assert "toDateTime('2026-12-06 00:00:00', 'UTC')" in sql and "toDateTime('2026-12-07 00:00:00', 'UTC')" in sql
        assert "person_id NOT IN COHORT 42" in sql and "rc_trial_converted_event" in sql and "toFloat(properties.revenue) > 0" in sql


def test_simulated_provider_defect_stages_personally_approved_agent_repair(providers, conn, monkeypatch):
    from types import SimpleNamespace
    from cc import billing_review, decision_work as dw, jobs, llm, missions, preflight, tplset
    tplset.save(conn, "pipeline.fix", {"agent": True})  # the coding agent is off by default (REVIEW R37); the owner has switched it on
    monkeypatch.setattr(preflight, "check", lambda *a: {"ok": True, "items": []})
    monkeypatch.setattr(llm, "call", lambda *a, **kw: SimpleNamespace(model="stub", trace_id=None,
        parsed=billing_review.Assessment(interpretation="A collector discrepancy needs a separate repair.", recommended_check="Replay the period.")))
    def query(sql):
        if "GROUP BY event" in sql: return providers["ph"]
        prior = (db.utcnow().date() - timedelta(days=1)).isoformat()
        return [[prior,5]] if "uniqExact(person_id) FROM events" in sql else []
    monkeypatch.setattr(collect, "_hogql", query)
    question = "Are the RevenueCat payers real customers?"
    original = missions.Card(lane="decision", result=question, question=question, why="Check billing", steps=[])
    parent = missions.propose(conn, app="demo", card=original)
    plan = dw.preview(conn, parent)
    dw.approve_route(conn, parent, plan["template_id"], plan["source_signature"], plan["plan_signature"])
    for _ in range(3):
        jobs.run_due(conn)
    r = json.loads(missions._get(conn, parent)["result"])
    assert r["analysis_complete"] and not r["repair_verified"] and r["evidence"]["repair"]["confirmed"]
    child = missions._get(conn, r["repair_task_id"])
    assert child["status"] == "waiting" and r["repair_plan_signature"] == child["card_sig"]
    assert not conn.execute("SELECT 1 FROM job WHERE mission_id=?", (child["id"],)).fetchone()
    missions.decide(conn, child["id"], "yes", child["card_sig"])
    missions.start(conn, child["id"])
    assert missions._get(conn, child["id"])["status"] == "paused" and missions._get(conn, child["id"])["pause_reason"] == "preview"  # the first agent run is looked at first, no exemption
    assert [r[0] for r in conn.execute("SELECT type FROM job WHERE mission_id=? ORDER BY seq", (child["id"],))] == ["product.handoff", "agent.code"]


@pytest.mark.parametrize(("provider", "fresh", "expected"), [
    ([3, 2, 1], [2, 2, 1], "partial"),
    ([3, 2, 1], [3, 2, 1], "match"),
    ([3, 2, 1], [2, 3, 1], "discrepancy"),  # identical total, different days
    ([3, 2, 1], [1, 3, 1], "discrepancy"),  # net deficit with a surplus on a neighbouring day
    ([3, 2, 1], [4, 2, 1], "discrepancy"),  # collector overcount
    ([0, 0, 1], [0, 0, 0], "discrepancy"),  # only the current UTC day differs
    ([3, 2, 1], [2, 2, 3], "discrepancy"),  # possible shift onto the current day
])
def test_distinct_paid_people_by_utc_day_before_authorizing_an_omission(providers, conn, monkeypatch, provider, fresh, expected):
    dates = [(db.utcnow().date() - timedelta(days=i)).isoformat() for i in (2,1,0)]
    # Initial and converted event populations can overlap. Only the independent daily union is comparable.
    providers["ph"].append(["rc_trial_converted_event", 5,5,0,0,5,0,0,5,5,5])
    providers["ph_days"] = list(zip(dates,provider))
    rows = {(d,"first_purchases",""):v for d,v in zip(dates,fresh)}
    monkeypatch.setattr(collect,"posthog_billing_rows",lambda *a:rows)
    collect._put(conn,"demo","posthog",rows)
    ev = billing.billing_evidence(conn,"demo",3)
    cov = ev["posthog"]["local_collection"]
    audit = cov["independent_audit"]
    assert cov["matches"]  # The SQLite cache can agree perfectly even when the collector itself is wrong.
    assert audit["matches"] == (expected == "match")
    assert audit["posthog_person_days"] == sum(provider) and audit["collector_person_days"] == sum(fresh)
    if expected == "partial":
        assert ev["repair_required"] and ev["repair"]["condition"] == "partial"
        assert audit["completed_days_with_shortfall"] == 1 and dates[0] in ev["repair"]["evidence"]
    else:
        assert "repair" not in ev and ev["tracking_complete"] == (expected == "match")


@pytest.mark.parametrize("daily", [[["2000-01-01",2]], [["today",1],["today",2]], [["today",1.5]], [["today",-1]]])
def test_bad_independent_date_coverage_is_unavailable(providers, conn, monkeypatch, daily):
    providers["ph_days"] = [[db.utcnow().date().isoformat() if d=="today" else d,v] for d,v in daily]
    monkeypatch.setattr(collect,"posthog_billing_rows",lambda *a:pytest.fail("Invalid audit cannot authorize a replay"))
    ev = billing.billing_evidence(conn,"demo",3)
    assert not ev["tracking_complete"] and "repair" not in ev and ev["posthog"]["local_collection"]["status"]=="unavailable"


def test_the_budget_pause_reads_as_a_money_pause():
    from cc import billing_review, states
    assert states.split(billing_review.NO_BUDGET)[0] == "plan" and "budget" in billing_review.NO_BUDGET
