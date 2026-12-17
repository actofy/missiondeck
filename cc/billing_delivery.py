"""Read-only, transaction-level evidence for a fresh mobile subscription purchase.

The sample starts with recent subscription activity in the bound Supabase workspace. Read only the
first positive store charge of an external account's purchased production subscription. Compare its
store transaction identifier, store and product against PostHog using a new random salt for each
query. Never persist row-level keys, their hashes, queries or provider errors. A match applies only
to the observed sample and cannot certify delivery for all customers or future purchases.
"""
import hashlib
import math
import re
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from cc import billing, collect, config, db

MAX_ACCOUNTS = 8
MAX_SUBSCRIPTIONS = 12
MAX_TRANSACTIONS = 20
MAX_DAYS = 31
_MOBILE = {"app_store", "play_store"}


class _Incomplete(Exception):
    pass


def _rows(response, limit=None):
    if (not isinstance(response, dict) or "items" not in response or not isinstance(response["items"], list)
            or response.get("next_page") or (limit is not None and len(response["items"]) > limit)
            or any(not isinstance(r, dict) for r in response["items"])):
        raise _Incomplete
    return response["items"]


def _opaque(value, max_length=255):
    # Components must be nonempty and cannot contain the tuple separator.
    if not isinstance(value, str) or not value or len(value) > max_length or any(ord(c) < 32 or c == "|" for c in value):
        raise _Incomplete
    return value


def _at(ms):
    if type(ms) is not int:
        raise _Incomplete
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def _charges(app, start, stop, salt):
    spec = config.apps().get(app) or {}
    sb, headers = billing._supabase(spec)
    # last_event_at is the latest activity on the mirror. A later event must not erase an eligible
    # purchase from this sample, so restrict the receipt time at RevenueCat, not the last-event upper bound.
    rows = billing._get(sb + "/subscriptions", headers, {"select": "user_id", "last_event_at": "gte." + db.iso(start),
                        "order": "last_event_at.asc", "limit": MAX_ACCOUNTS + 1})
    if not isinstance(rows, list) or len(rows) > MAX_ACCOUNTS:
        raise _Incomplete
    if not rows:
        return set()
    auth = {"Authorization": "Bearer " + config.app_secret(app,"REVENUECAT_API_KEY")}
    base = billing.RC + "/" + billing.project(spec, _rows(billing._get(billing.RC, auth)))
    digests, subscriptions, owners = set(), set(), set()
    for row in rows:
        uid = str(UUID(row["user_id"]))
        if uid in owners:
            continue
        owners.add(uid)
        internal = billing._get(sb + "/rpc/is_internal_user", headers, {"p_user_id": uid})
        if type(internal) is not bool:
            raise _Incomplete
        if internal:
            continue
        for sub in _rows(billing._get(f"{base}/customers/{uid}/subscriptions", auth,
                                      {"environment": "production", "limit": MAX_SUBSCRIPTIONS}), MAX_SUBSCRIPTIONS):
            if sub["environment"] != "production" or sub["ownership"] != "purchased" or sub["store"] not in _MOBILE:
                continue
            if _at(sub["starts_at"]) >= stop or _at(sub["current_period_starts_at"]) < start:
                continue
            # Transfers cannot certify that the account paying for the transaction was external.
            if sub.get("customer_id") != uid or sub.get("original_customer_id") != uid:
                raise _Incomplete
            sid = sub["id"]
            if not isinstance(sid, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,255}", sid) or sid in subscriptions:
                raise _Incomplete
            subscriptions.add(sid)
            if len(subscriptions) > MAX_SUBSCRIPTIONS:
                raise _Incomplete
            txs = _rows(billing._get(f"{base}/subscriptions/{sid}/transactions", auth,
                                    {"limit": MAX_TRANSACTIONS, "sort": "purchased_at", "direction": "asc"}), MAX_TRANSACTIONS)
            if not txs or any(t.get("object") != "subscription_transaction" for t in txs):
                raise _Incomplete
            times = [_at(t["purchased_at"]) for t in txs]
            if len(set(times)) != len(txs):
                raise _Incomplete
            for when, tx in sorted(zip(times, txs), key=lambda pair: pair[0]):
                money = tx["revenue_in_usd"]
                gross = money["gross"]
                if (type(gross) not in (int, float) or not math.isfinite(gross) or gross < 0
                        or money.get("currency") != "USD"):
                    raise _Incomplete
                if gross == 0:
                    continue
                # A renewal during the observation cannot prove that a new first purchase reached PostHog.
                if start <= when < stop:
                    parts = [salt, sub["store"], _opaque(tx["product_store_identifier"], 511), _opaque(tx["id"])]
                    token = hashlib.sha1("|".join(parts).encode(), usedforsecurity=False).hexdigest()
                    if token in digests:
                        raise _Incomplete
                    digests.add(token)
                break
    return digests


def _matches(app,cohort, start, stop, salt, wanted):
    # Only generated salt and digests enter SQL. Raw receipt keys never leave their own provider.
    token = (f"sha1(concat('{salt}|', lower(toString(properties.store)), '|', "
             "toString(properties.product_id), '|', toString(properties.transaction_id)))")
    first = start.strftime("%Y-%m-%d %H:%M:%S")
    end = stop.strftime("%Y-%m-%d %H:%M:%S")
    eligible = f"{billing.RC_PAID} AND NOT {billing.RC_SANDBOX} AND person_id NOT IN COHORT {cohort}"
    values = ", ".join(repr(t) for t in sorted(wanted))
    data = collect.scoped_hogql(app,f"SELECT {token}, count(), countIf({eligible}) FROM events WHERE "
                          f"timestamp >= toDateTime('{first}', 'UTC') AND timestamp < toDateTime('{end}', 'UTC') "
                          f"AND event IN ('rc_initial_purchase_event', 'rc_trial_converted_event') "
                          f"AND {token} IN ({values}) GROUP BY 1")
    matched = set()
    for digest, total, eligible_count in data:
        if digest not in wanted or digest in matched or type(total) is not int or type(eligible_count) is not int:
            raise _Incomplete
        if total != 1 or eligible_count != 1:
            raise _Incomplete  # duplicate or filtered match is ambiguous
        matched.add(digest)
    return len(matched)


def observe(app: str, start: datetime, stop: datetime) -> dict:
    """Return a minimized result; both bounds are UTC instants, start inclusive and stop exclusive."""
    def result(state, reason, summary, receipts=0, matches=0):
        return {"state": state, "reason": reason, "summary": summary, "sampled_receipts": receipts,
                "matched_receipts": matches, "checked_at": db.iso()}
    wanted = set()
    try:
        if not (isinstance(start, datetime) and isinstance(stop, datetime) and start.tzinfo and stop.tzinfo):
            raise _Incomplete
        start, stop = start.astimezone(timezone.utc), stop.astimezone(timezone.utc)
        if start.microsecond or stop.microsecond or not start < stop <= db.utcnow() or stop-start > timedelta(days=MAX_DAYS):
            raise _Incomplete
        if not (config.apps().get(app, {}).get("billing") or {}).get("revenuecat_project_name"):
            raise _Incomplete
        cohort = collect._posthog_cohort(app)
        salt = secrets.token_hex(16)
        wanted = _charges(app, start, stop, salt)
        if not wanted:
            return result("missing", "no_new_receipt", "No qualifying first paid transaction was found in the observed account sample.")
        matched = _matches(app,cohort, start, stop, salt, wanted)
        if matched != len(wanted):
            return result("missing", "event_not_matched",
                          f"Only {matched} of {len(wanted)} sampled production charges had an exact paid PostHog event match in the observed window.",
                          len(wanted), matched)
        return result("confirmed", "receipt_matched",
                      f"Each of {matched} sampled first paid production transactions matched one eligible PostHog purchase event.",
                      len(wanted), matched)
    except (_Incomplete, billing.SourceError, config.MissingSecret, RuntimeError, KeyError, IndexError,
            TypeError, ValueError, OverflowError, OSError, AttributeError):
        if wanted:
            return result("unsupported", "posthog_match_unverified",
                          f"Found {len(wanted)} qualifying production charges. PostHog did not supply an unambiguous, eligible match result.",
                          len(wanted))
        return result("unsupported", "incomplete_evidence",
                      "The transaction match could not be verified. Check scoped provider access, complete transaction history and unique event references.")
