"""Analyst verdicts.

Problem Statement 10.4:

  An ANALYST_VERDICT names an earlier event by ref_seq. If the stored
  decision for that event was HOLD and the hold is still open:
    FRAUD returns the reserved amount to the sender (released);
    LEGIT turns the reservation into a final debit (captured), and on an
    INTERNAL transfer credits the receiving account.

  In every other case the verdict has no money effect: the event was not a
  HOLD, was already resolved, was never processed, was given up, is still in
  the future, or is not a money event.

  A FRAUD verdict on a TRANSFER also tells you that its payee
  (counterparty.account_id) is a fraudster, whatever you decided about that
  transfer. From then on, counterparty.confirmed_fraud is true for every
  transfer to that payee. A repeated verdict changes nothing more.

A verdict is itself a non-money event, so it gets a plain ACK.
"""

from __future__ import annotations

from typing import Any

from .store import Session


def apply_verdict(session: Session, event: dict[str, Any]) -> dict[str, Any]:
    """Apply an ANALYST_VERDICT to the night.

    Returns the ACK response. The verdict's own response is always a plain
    ACK - the verdict is not a money event.
    """
    ref_seq = event["ref_seq"]
    verdict = event["verdict"]

    hold = session.holds.get(ref_seq)
    if hold is not None and hold.open:
        held = session.history_by_seq.get(ref_seq)
        if held is not None:
            if verdict == "FRAUD":
                _release(session, hold)
            else:  # LEGIT
                _capture(session, hold, held.event)

    # A FRAUD verdict on a TRANSFER marks the payee as a fraudster, whatever
    # was decided about that transfer. A repeated verdict changes nothing
    # more.
    if verdict == "FRAUD":
        held = session.history_by_seq.get(ref_seq)
        if held is not None and held.event.get("type") == "TRANSFER":
            counterparty = held.event.get("counterparty")
            if isinstance(counterparty, dict):
                account_id = counterparty.get("account_id")
                if isinstance(account_id, str) and account_id:
                    session.fraud_payees.add(account_id)

    return {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


def _release(session: Session, hold) -> None:
    """FRAUD: the reserved amount goes back to the sender."""
    account = session.accounts.get(hold.account_id)
    if account is not None:
        account.reserved -= hold.amount
        if account.reserved < 0:
            account.reserved = 0
    hold.open = False
    hold.verdict = "FRAUD"


def _capture(session: Session, hold, held_event: dict[str, Any]) -> None:
    """LEGIT: the reservation becomes a final debit.

    On an INTERNAL transfer, the receiving account is credited now
    (Problem Statement 10.1).
    """
    account = session.accounts.get(hold.account_id)
    if account is not None:
        account.reserved -= hold.amount
        if account.reserved < 0:
            account.reserved = 0
        account.balance -= hold.amount

    if held_event.get("type") == "TRANSFER" and held_event.get("rail") == "INTERNAL":
        counterparty = held_event.get("counterparty")
        if isinstance(counterparty, dict):
            receiver = session.accounts.get(counterparty.get("account_id"))
            if receiver is not None:
                receiver.balance += hold.amount

    hold.open = False
    hold.verdict = "LEGIT"
