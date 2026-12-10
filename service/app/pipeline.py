"""The decision pipeline.

Problem Statement 10.2 fixes the order of the seven steps, and the order is
part of the contract:

  1. money coming in  - credit, APPROVE, ["NONE"], no rules
  2. frozen account   - DECLINE, ["ACCOUNT_FROZEN"]
  3. funds            - DECLINE, ["INSUFFICIENT_FUNDS"]
  4. rule engine      - the live ruleset decides
  5. hold capacity    - a HOLD with no capacity left becomes APPROVE
  6. freeze           - a DECLINE with freeze:true freezes the account
  7. apply and store  - the money effect, balance_after, the response

Steps 2 and 3 end the pipeline. Steps 5, 6 and 7 always follow step 4.

Non-money events skip all of it and get a plain ACK.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .evaluator import evaluate_ruleset, facts_read_by
from .features import MISSING, fact_value
from .keywords import MONEY_IN_TYPES, MONEY_OUT_TYPES
from .store import Hold, Session
from .timeutil import dhaka_hour


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------


def ack_response() -> dict[str, Any]:
    """The response for a non-money event (Section 8.2)."""
    return {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


def error_body(code: str) -> dict[str, str]:
    """The body of an error response (Section 8.4)."""
    return {"error": code}


# ---------------------------------------------------------------------------
# The pipeline
# ---------------------------------------------------------------------------


def decide(session: Session, event: dict[str, Any], ts: datetime) -> dict[str, Any]:
    """Decide one event and apply its money effect.

    The caller has already validated the event and made sure it is this
    night's next seq. `decide` never raises for a valid event.
    """
    event_type = event["type"]

    if event_type in MONEY_IN_TYPES:
        return _money_in(session, event)
    if event_type in MONEY_OUT_TYPES:
        return _money_out(session, event, ts)
    return ack_response()


# -- step 1: money coming in -----------------------------------------------


def _money_in(session: Session, event: dict[str, Any]) -> dict[str, Any]:
    """Step 1: credit the amount, approve, no rules.

    Money coming in is always credited, even into a frozen account
    (Problem Statement 10.1).
    """
    account = session.accounts.get(event["account_id"])
    amount = event["amount"]

    if account is not None:
        account.balance += amount

    return {
        "decision": "APPROVE",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
        "balance_after": account.available if account is not None else amount,
        "facts": {},
        "explanation": _explain_money_in(event, amount),
    }


# -- steps 2 to 7: money going out -----------------------------------------


def _money_out(
    session: Session, event: dict[str, Any], ts: datetime
) -> dict[str, Any]:
    """Steps 2 to 7 for an event that takes money out."""
    account_id = event["account_id"]
    amount = event["amount"]
    account = session.accounts.get(account_id)

    # -- step 2: the account is frozen -----------------------------------
    if account is not None and account.frozen:
        return {
            "decision": "DECLINE",
            "reason_codes": ["ACCOUNT_FROZEN"],
            "matched_rules": [],
            "actions": [],
            "balance_after": account.available,
            "facts": {},
            "explanation": (
                f"The account {account_id} is frozen, so the payment of {amount} "
                "was declined."
            ),
        }

    # -- step 3: there is not enough money -------------------------------
    if account is not None and account.available < amount:
        return {
            "decision": "DECLINE",
            "reason_codes": ["INSUFFICIENT_FUNDS"],
            "matched_rules": [],
            "actions": [],
            "balance_after": account.available,
            "facts": {},
            "explanation": (
                f"The available balance of {account.available} is lower than the "
                f"amount {amount}, so the payment was declined."
            ),
        }

    # -- step 4: the rule engine -----------------------------------------
    outcome = evaluate_ruleset(session, event, session.compiled_rules, ts)
    decision = outcome["decision"]
    reason = outcome["reason"]
    matched = outcome["matched"]

    if decision is None:
        # No rule matched: the ruleset's own default applies.
        default = (session.ruleset or {}).get("default") or {}
        decision = default.get("decision", "APPROVE")
        reason = default.get("reason", "NONE")

    facts = _facts_echo(session, event, ts)

    # -- step 5: hold capacity -------------------------------------------
    hour = dhaka_hour(ts)
    if decision == "HOLD" and session.hold_capacity_used(hour) >= session.hold_capacity_per_hour:
        decision = "APPROVE"
        reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
    elif matched:
        # When several matched rules share the final decision, list each of
        # their reasons in evaluation order (Rule Language 9.11).
        codes = [r for d, r in outcome["outcomes"] if d == decision and r and r != "NONE"]
        reason_codes = codes or ["NONE"]
    else:
        reason_codes = [reason] if reason and reason != "NONE" else ["NONE"]

    # -- step 6: freeze ---------------------------------------------------
    actions: list[dict[str, Any]] = []
    if decision == "DECLINE" and outcome["freeze"]:
        actions.append({"type": "FREEZE", "account_id": account_id})
        if account is not None:
            account.frozen = True

    # -- step 7: apply the money effect and store ------------------------
    if account is not None:
        if decision == "APPROVE":
            account.balance -= amount
            _credit_internal_receiver(session, event)
        elif decision == "HOLD":
            account.reserved += amount
            session.holds[event["seq"]] = Hold(
                seq=event["seq"],
                account_id=account_id,
                amount=amount,
                hour=hour,
                ts=ts,
                open=True,
                event=event,
            )
            session.reserve_capacity(hour)

    return {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched,
        "actions": actions,
        "balance_after": account.available if account is not None else 0,
        "facts": facts,
        "explanation": _explain_money_out(
            event, decision, reason_codes, matched, facts, outcome
        ),
    }


def _credit_internal_receiver(session: Session, event: dict[str, Any]) -> None:
    """An approved INTERNAL transfer credits the receiving A- account at once.

    Problem Statement 10.1: "An approved INTERNAL transfer credits the
    receiving A- account immediately."
    """
    if event.get("type") != "TRANSFER" or event.get("rail") != "INTERNAL":
        return
    counterparty = event.get("counterparty")
    if not isinstance(counterparty, dict):
        return
    receiver = session.accounts.get(counterparty.get("account_id"))
    if receiver is not None:
        receiver.balance += event["amount"]


# ---------------------------------------------------------------------------
# The facts echo
# ---------------------------------------------------------------------------


def _facts_echo(
    session: Session, event: dict[str, Any], ts: datetime
) -> dict[str, Any]:
    """Every fact an enabled rule of the live ruleset reads.

    Section 8.2: the response carries the value of every feature and every
    built-in fact that an enabled rule reads, computed for this event, with
    null for a missing value. event.* fields are never echoed, and disabled
    rules' facts are not echoed either.
    """
    echo: dict[str, Any] = {}
    for name in facts_read_by(session.compiled_rules):
        value = fact_value(session, event, name, ts)
        echo[name] = None if value is MISSING else value
    return echo


# ---------------------------------------------------------------------------
# The explanation
# ---------------------------------------------------------------------------


def _explain_money_in(event: dict[str, Any], amount: int) -> str:
    return (
        f"{amount} was credited to {event['account_id']}. Money coming in is "
        "always credited, so the rules were not consulted."
    )


def _explain_money_out(
    event: dict[str, Any],
    decision: str,
    reason_codes: list[str],
    matched: list[str],
    facts: dict[str, Any],
    outcome: dict[str, Any],
) -> str:
    """A human-readable explanation of the decision.

    Not scored, but it has to be faithful to the rules and facts that
    produced the decision (Section 8.2).
    """
    amount = event["amount"]
    account_id = event["account_id"]

    if decision == "HOLD":
        return (
            f"The rules matched {', '.join(matched) or 'a rule'}, so the payment "
            f"of {amount} from {account_id} was held for the analysts. The "
            f"amount is reserved until an analyst decides."
        )
    if decision == "DECLINE":
        return (
            f"The rules matched {', '.join(matched) or 'a rule'}, so the payment "
            f"of {amount} from {account_id} was declined. Reason: "
            f"{', '.join(reason_codes)}."
        )
    if reason_codes == ["HOLD_CAPACITY_EXCEEDED"]:
        return (
            f"The rules matched {', '.join(matched) or 'a rule'} and asked for a "
            f"hold, but the analysts had no capacity left in that hour, so the "
            f"payment of {amount} from {account_id} was approved instead."
        )
    if matched:
        return (
            f"The rules matched {', '.join(matched)}, so the payment of {amount} "
            f"from {account_id} was approved."
        )
    return (
        f"No rule matched, so the ruleset's default approved the payment of "
        f"{amount} from {account_id}."
    )
