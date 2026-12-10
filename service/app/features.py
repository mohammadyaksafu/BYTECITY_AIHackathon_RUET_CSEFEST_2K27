"""Built-in facts and features.

Rule Language 1.6 spells out how a feature is computed:

1. History is every valid, non-duplicate event already processed in this night,
   in seq order, whatever decision it got.
2. A feature sees everything that already happened tonight, including events
   from before the RULES_UPDATE that first read it.
3. A past event counts only if it has the same value as the current event at
   the feature's key. If the current event has no value there, the feature is
   missing.
4. "In the W minutes before this event (both ends included)" means
   ts in [t - W, t]. Minutes "since" are whole minutes, rounded down.
5. A rule mentioning something the table does not define reads a missing fact.
6. Features are only computed for events that reach the rule engine.

Every feature's spec (which types count, the key, the window, whether the
current event counts) lives in keywords.py, transcribed row by row from the
keyword table.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .keywords import FEATURE_SPECS
from .store import Session
from .timeutil import (
    calendar_days_between,
    dhaka_hour,
    in_window,
    parse_date,
    whole_minutes_between,
)

#: A sentinel for "this fact has no value here" (missing).
MISSING = object()


# ---------------------------------------------------------------------------
# Event access helpers
# ---------------------------------------------------------------------------


def get_path(event: dict[str, Any], path: str) -> Any:
    """Read a dotted path off an event.

    A path that is absent or whose value is null is missing. An empty string
    is present.
    """
    current: Any = event
    for part in path.split("."):
        if not isinstance(current, dict):
            return MISSING
        if part not in current:
            return MISSING
        current = current[part]
    if current is None:
        return MISSING
    return current


def _get(event: dict[str, Any], field: str) -> Any:
    """Read a top-level field off an event; MISSING if absent or null."""
    value = event.get(field)
    if value is None:
        return MISSING
    return value


def _event_field(event: dict[str, Any], field: str) -> Any:
    """Read a field that may be nested (customer.id, counterparty.account_id)."""
    if "." in field:
        return get_path(event, field)
    return _get(event, field)


# ---------------------------------------------------------------------------
# Built-in facts
# ---------------------------------------------------------------------------


def builtin_facts(session: Session, event: dict[str, Any], ts: datetime) -> dict[str, Any]:
    """The built-in facts, each either a value or MISSING."""
    facts: dict[str, Any] = {}

    event_type = event.get("type")
    money_out = event_type in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

    # account.balance - money-out events only.
    if money_out:
        account_id = event.get("account_id")
        if isinstance(account_id, str) and account_id in session.accounts:
            facts["account.balance"] = session.accounts[account_id].available
        else:
            facts["account.balance"] = MISSING
    else:
        facts["account.balance"] = MISSING

    # txn.hour - money-out events only.
    facts["txn.hour"] = dhaka_hour(ts) if money_out else MISSING

    # txn.geo_is_home - money-out events that carry a geo; missing otherwise.
    geo = event.get("geo")
    home_geo = get_path(event, "customer.home_geo")
    if money_out and geo is not None and home_geo is not MISSING:
        facts["txn.geo_is_home"] = geo == home_geo
    else:
        facts["txn.geo_is_home"] = MISSING

    # txn.amount_pct_of_monthly_avg - money-out events only.
    if money_out:
        amount = event.get("amount")
        avg = get_path(event, "customer.avg_monthly_out")
        if isinstance(amount, int) and isinstance(avg, int):
            facts["txn.amount_pct_of_monthly_avg"] = (amount * 100) // max(1, avg)
        else:
            facts["txn.amount_pct_of_monthly_avg"] = MISSING
    else:
        facts["txn.amount_pct_of_monthly_avg"] = MISSING

    # The counterparty.* facts are transfers only.
    if event_type == "TRANSFER":
        cp = event.get("counterparty")
        cp = cp if isinstance(cp, dict) else {}
        first_seen = cp.get("first_seen")

        # counterparty.is_new - first_seen is null.
        if "first_seen" in cp:
            facts["counterparty.is_new"] = first_seen is None
        else:
            facts["counterparty.is_new"] = MISSING

        # counterparty.first_seen_days - missing if first_seen is null.
        if first_seen is None:
            facts["counterparty.first_seen_days"] = MISSING
        else:
            first_date = parse_date(first_seen)
            if first_date is None:
                facts["counterparty.first_seen_days"] = MISSING
            else:
                facts["counterparty.first_seen_days"] = calendar_days_between(
                    first_date, ts
                )

        # counterparty.confirmed_fraud - set by an analyst FRAUD verdict.
        cp_account = cp.get("account_id")
        if isinstance(cp_account, str):
            facts["counterparty.confirmed_fraud"] = cp_account in session.fraud_payees
        else:
            facts["counterparty.confirmed_fraud"] = MISSING

        # counterparty.mins_since_beneficiary_add - missing if never.
        facts["counterparty.mins_since_beneficiary_add"] = _mins_since_beneficiary_add(
            session, event, cp_account, ts
        )
    else:
        facts["counterparty.is_new"] = MISSING
        facts["counterparty.first_seen_days"] = MISSING
        facts["counterparty.confirmed_fraud"] = MISSING
        facts["counterparty.mins_since_beneficiary_add"] = MISSING

    return facts


def _mins_since_beneficiary_add(
    session: Session, event: dict[str, Any], cp_account: Any, ts: datetime
) -> Any:
    """Whole minutes since this customer last added this payee as a beneficiary.

    The beneficiary's account_id must equal the counterparty's account_id.
    Missing if the customer never added this payee.
    """
    if not isinstance(cp_account, str):
        return MISSING

    customer_id = get_path(event, "customer.id")
    if customer_id is MISSING:
        return MISSING

    latest: datetime | None = None
    for hist in session.history:
        if hist.type != "BENEFICIARY_ADD":
            continue
        hist_customer = get_path(hist.event, "customer.id")
        if hist_customer is MISSING or hist_customer != customer_id:
            continue
        hist_account = get_path(hist.event, "beneficiary.account_id")
        if hist_account is MISSING or hist_account != cp_account:
            continue
        if latest is None or hist.ts > latest:
            latest = hist.ts

    if latest is None:
        return MISSING
    return whole_minutes_between(latest, ts)


# ---------------------------------------------------------------------------
# Features
# ---------------------------------------------------------------------------


def _key_value(event: dict[str, Any], key: str) -> Any:
    """The current event's value at the feature's key. MISSING if it has none."""
    return _event_field(event, key)


def _passes_extra(event: dict[str, Any], extra: str | None) -> bool:
    """Apply a feature's extra filter (the table's 'whose ...' clause)."""
    if extra is None:
        return True
    if extra == "success_is_false":
        return event.get("success") is False
    if extra == "success_is_true":
        return event.get("success") is True
    if extra == "amount_at_least_10000":
        amount = event.get("amount")
        return isinstance(amount, int) and not isinstance(amount, bool) and amount >= 10000
    if extra == "amount_at_most_100":
        amount = event.get("amount")
        return isinstance(amount, int) and not isinstance(amount, bool) and amount <= 100
    if extra == "counterparty_first_seen_null":
        cp = event.get("counterparty")
        if not isinstance(cp, dict):
            return False
        first_seen = cp.get("first_seen")
        return first_seen is None or "first_seen" not in cp
    return True


def _candidate_events(
    session: Session, event: dict[str, Any], spec: dict[str, Any], ts: datetime
) -> tuple[list[Any], Any]:
    """The past events a feature counts, plus the current event's key value.

    Returns (candidates, current_key_value). `current_key_value` is MISSING when
    the current event has no value at the key, which makes the feature missing.
    """
    key = spec["key"]
    current_key = _key_value(event, key)
    if current_key is MISSING:
        return [], MISSING

    window = spec.get("window")
    types = spec["types"]

    candidates = []
    for hist in session.history:
        if hist.type not in types:
            continue
        hist_key = _key_value(hist.event, key)
        if hist_key is MISSING or hist_key != current_key:
            continue
        if window is not None and not in_window(hist.ts, ts, window):
            continue
        if not _passes_extra(hist.event, spec.get("extra")):
            continue
        # Candidates are always event dicts: the windowed features below only
        # read fields, and the current event (appended by the caller) is a dict
        # too, so the list must not mix dicts with HistoryEvent objects.
        candidates.append(hist.event)

    return candidates, current_key


def compute_feature(
    session: Session, event: dict[str, Any], name: str, ts: datetime
) -> Any:
    """Compute one feature. Returns the value, or MISSING."""
    spec = FEATURE_SPECS.get(name)
    if spec is None:
        return MISSING

    kind = spec["kind"]

    # -- 'last_value' and 'mins_since' have no window -----------------------
    if kind in ("last_value", "mins_since"):
        key = spec["key"]
        current_key = _key_value(event, key)
        if current_key is MISSING:
            return MISSING

        types = spec["types"]
        extra = spec.get("extra")

        matching = []
        for hist in session.history:
            if hist.type not in types:
                continue
            hist_key = _key_value(hist.event, key)
            if hist_key is MISSING or hist_key != current_key:
                continue
            if not _passes_extra(hist.event, extra):
                continue
            matching.append(hist)

        if not matching:
            return MISSING

        # "the latest earlier event" - history is in seq order, and ts rises
        # with seq, so the last match is the latest.
        latest = matching[-1]

        if kind == "mins_since":
            return whole_minutes_between(latest.ts, ts)

        # last_value: echo the field, which may itself be missing.
        value_field = spec["value_field"]
        value = _event_field(latest.event, value_field)
        if value is MISSING:
            return MISSING
        return value

    # -- windowed features --------------------------------------------------
    candidates, current_key = _candidate_events(session, event, spec, ts)
    if current_key is MISSING:
        return MISSING

    # "The current event also counts if it qualifies."
    if spec.get("current"):
        if event.get("type") in spec["types"] and _passes_extra(event, spec.get("extra")):
            candidates = candidates + [event]

    if kind == "count":
        return len(candidates)

    if kind == "distinct":
        values = set()
        for cand in candidates:
            value = _event_field(cand, spec["value_field"])
            if value is MISSING:
                continue
            # "values of different types differ"
            values.add((type(value).__name__, value))
        return len(values)

    if kind in ("sum", "max"):
        amounts = []
        for cand in candidates:
            if spec.get("skip_without_amount"):
                amount = cand.get("amount")
                if not isinstance(amount, int) or isinstance(amount, bool):
                    continue
                amounts.append(amount)
            else:
                amount = cand.get("amount")
                if isinstance(amount, int) and not isinstance(amount, bool):
                    amounts.append(amount)
        if kind == "sum":
            return sum(amounts)
        # max
        if not amounts:
            return MISSING if spec.get("missing_if_empty") else 0
        return max(amounts)

    return MISSING


def compute_all(
    session: Session, event: dict[str, Any], fact_names: list[str], ts: datetime
) -> dict[str, Any]:
    """Compute every fact the live rules read.

    Only the requested names are computed, so we never spend time on facts no
    rule reads - and we only ever echo those.
    """
    result: dict[str, Any] = {}

    builtins: dict[str, Any] | None = None
    for name in fact_names:
        if name.startswith("event."):
            # Event fields are not echoed in `facts` (Problem Statement 8.2),
            # but the evaluator still needs them.
            continue
        if name.startswith("f."):
            result[name] = compute_feature(session, event, name, ts)
        else:
            if builtins is None:
                builtins = builtin_facts(session, event, ts)
            result[name] = builtins.get(name, MISSING)

    return result


def fact_value(
    session: Session, event: dict[str, Any], name: str, ts: datetime
) -> Any:
    """Resolve a single fact name to its value (or MISSING).

    Used by the rule evaluator for every leaf it evaluates.
    """
    if name.startswith("event."):
        return get_path(event, name[len("event.") :])
    if name.startswith("f."):
        return compute_feature(session, event, name, ts)
    builtins = builtin_facts(session, event, ts)
    return builtins.get(name, MISSING)
