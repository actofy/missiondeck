import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

from cc import billing, billing_delivery as proof, collect, config, db


START = datetime(2026, 12, 8, tzinfo=timezone.utc)
STOP = START + timedelta(days=1)
UID = "11111111-1111-4111-8111-111111111111"
PRODUCT = "private.product"
SID = "sub_private"
TXID = "GPA.private-receipt"
SALT = "6a" * 16
SB = "https://example.supabase.co/rest/v1"


def ms(dt):
    return int(dt.timestamp() * 1000)


def tx(identifier=TXID, day=START, gross=8.50):
    return {"object": "subscription_transaction", "id": identifier, "purchased_at": ms(day),
            "product_store_identifier": PRODUCT, "revenue_in_usd": {"currency": "USD", "gross": gross}}


def digest(txid=TXID):
    return hashlib.sha1(f"{SALT}|app_store|{PRODUCT}|{txid}".encode()).hexdigest()


@pytest.fixture
def source(monkeypatch):
    spec = {"billing": {"revenuecat_project_name": "Bound", "posthog_internal_cohort": 42},
            "ids": {"posthog_project": "123"}}
    monkeypatch.setattr(config, "apps", lambda: {"app": spec})
    monkeypatch.setattr(config, "secret", lambda name: "123" if name == "POSTHOG_PROJECT_ID" else "secret-marker")
    monkeypatch.setattr(billing, "_supabase", lambda _: (SB, {"Authorization": "local"}))
    monkeypatch.setattr(db, "utcnow", lambda: STOP + timedelta(days=2))
    monkeypatch.setattr(proof.secrets, "token_hex", lambda n: SALT)
    sub = {"id": SID, "environment": "production", "ownership": "purchased", "store": "app_store",
           "customer_id": UID, "original_customer_id": UID,
           "starts_at": ms(START - timedelta(days=2)), "current_period_starts_at": ms(START)}
    s = dict(spec=spec, rows=[{"user_id": UID}], subscriptions=[sub], internal=False, history={SID: [tx()]},
             events=[[digest(), 1, 1]], calls=[], queries=[])
    def get(url, headers, params=None):
        s["calls"].append(url)
        if url == SB + "/subscriptions":
            assert params["select"] == "user_id" and params["last_event_at"].startswith("gte.")
            return s["rows"]
        if url == billing.RC:
            return {"items": [{"name": "Bound", "id": "proj_bound"}]}
        if url == SB + "/rpc/is_internal_user":
            assert params == {"p_user_id": UID}
            return s["internal"]
        base = billing.RC + "/proj_bound"
        if url == f"{base}/customers/{UID}/subscriptions":
            assert params["environment"] == "production"
            return {"items": s["subscriptions"], "next_page": s.get("next_sub")}
        for key, history in s["history"].items():
            if url == f"{base}/subscriptions/{key}/transactions":
                assert params == {"limit": proof.MAX_TRANSACTIONS, "sort": "purchased_at", "direction": "asc"}
                return {"items": history, "next_page": s.get("next_tx")}
        pytest.fail("unexpected destination")
    def hogql(q):
        s["queries"].append(q)
        # In HogQL sha1 already returns lowercase hex, matching Python's hexdigest directly.
        assert q.startswith("SELECT sha1(concat(") and "lower(toString(properties.store))" in q
        for marker in (UID, SID, PRODUCT, TXID, "secret-marker"):
            assert marker not in q
        assert "properties.transaction_id" in q and "original_transaction_id" not in q
        assert digest() in q and "properties.product_id" in q and "properties.store" in q
        assert "IN COHORT 42" in q and billing.RC_PAID in q and billing.RC_SANDBOX in q
        assert "rc_trial_converted_event" in q and "rc_initial_purchase_event" in q
        assert "2026-12-08 00:00:00" in q and "2026-12-09 00:00:00" in q
        return s["events"]
    monkeypatch.setattr(billing, "_get", get)
    monkeypatch.setattr(collect, "_hogql", hogql)
    return s


def observe():
    result = proof.observe("app", START, STOP)
    for marker in (UID, SID, TXID, PRODUCT, digest(), SALT, "secret-marker"):
        assert marker not in json.dumps(result)
    return result


@pytest.mark.parametrize("trial", [False, True])
def test_exact_first_paid_charge_matches_once_with_opaque_key(source, trial):
    if trial:
        source["history"][SID].append(tx("trial", START - timedelta(days=1), 0))
    r = observe()
    assert (r["state"], r["sampled_receipts"], r["matched_receipts"]) == ("confirmed", 1, 1)
    assert len(source["queries"]) == 1


def test_partial_matches_are_reported_without_certifying_delivery(source):
    source["subscriptions"].append({**source["subscriptions"][0], "id": "sub_second"})
    source["history"]["sub_second"] = [tx("another-private-charge")]
    r = observe()
    assert (r["state"], r["reason"], r["sampled_receipts"], r["matched_receipts"]) == ("missing", "event_not_matched", 2, 1)


@pytest.mark.parametrize("case", ["no_accounts", "sandbox", "internal", "trial_only", "prior_paid", "at_end", "family"])
def test_nonqualifying_records_never_certify_delivery(source, case):
    sub = source["subscriptions"][0]
    if case == "no_accounts": source["rows"] = []
    if case == "sandbox": sub["environment"] = "sandbox"
    if case == "internal": source["internal"] = True
    if case == "trial_only": source["history"][SID] = [tx(gross=0)]
    if case == "prior_paid": source["history"][SID].append(tx("prior", START - timedelta(seconds=1)))
    if case == "at_end": source["history"][SID] = [tx(day=STOP)]
    if case == "family": sub["ownership"] = "family_shared"
    assert observe()["reason"] == "no_new_receipt"
    assert not source["queries"]


def test_no_comparable_event_is_an_unverified_delivery(source):
    source["events"] = []
    r = observe()
    assert (r["state"], r["reason"], r["sampled_receipts"], r["matched_receipts"]) == ("missing", "event_not_matched", 1, 0)


@pytest.mark.parametrize("case", ["no_ownership", "transfer", "ambiguous_times", "no_money", "missing_tx", "empty_history",
                                   "wrong_currency", "malformed_reference", "pagination", "too_many", "unclassified_account",
                                   "duplicate_event", "ineligible_event", "unknown_digest", "empty_cohort", "unbound_project"])
def test_incomplete_or_ambiguous_evidence_never_passes(source, case):
    history = source["history"][SID]
    if case == "no_ownership": source["subscriptions"][0].pop("ownership")
    if case == "transfer": source["subscriptions"][0]["original_customer_id"] = "someone-else"
    if case == "ambiguous_times": history.append(tx("other"))
    if case == "no_money": history[0]["revenue_in_usd"] = None
    if case == "missing_tx": history[0].pop("id")
    if case == "empty_history": history.clear()
    if case == "wrong_currency": history[0]["revenue_in_usd"]["currency"] = "EUR"
    if case == "malformed_reference": history[0]["id"] = "a|b"
    if case == "pagination": source["next_tx"] = "more"
    if case == "too_many": source["rows"] *= proof.MAX_ACCOUNTS + 1
    if case == "unclassified_account": source["internal"] = None
    if case == "duplicate_event": source["events"] = [[digest(), 2, 2]]
    if case == "ineligible_event": source["events"] = [[digest(), 1, 0]]
    if case == "unknown_digest": source["events"] = [["other", 1, 1]]
    if case == "empty_cohort": source["spec"]["billing"]["posthog_internal_cohort"] = 0
    if case == "unbound_project": source["spec"]["ids"]["posthog_project"] = "other"
    assert observe()["state"] == "unsupported"
    if case in ("empty_cohort", "unbound_project"):
        assert not source["calls"]


def test_no_provider_error_details_escape(source, monkeypatch):
    def unavailable(_):
        raise RuntimeError(f"secret-marker /customers/{UID}/{PRODUCT}/{TXID}")
    monkeypatch.setattr(collect, "_hogql", unavailable)
    assert observe()["state"] == "unsupported"


def test_invalid_window_and_unbound_workspace_never_read_customers(source):
    assert proof.observe("app", START, START)["state"] == "unsupported"
    assert proof.observe("app", START, STOP + timedelta(days=3))["state"] == "unsupported"
    assert proof.observe("app", START.replace(tzinfo=None), STOP)["state"] == "unsupported"
    assert proof.observe("outreach", START, STOP)["state"] == "unsupported"
    assert not source["calls"]
