"""The bank mechanics: money in, money out, holds, freezes and verdicts."""

from __future__ import annotations

import pytest

from nightwatch.service import NightWatchService
from tests.builders import (
    analyst_verdict,
    event,
    login,
    make_time,
    salary_credit,
    session_end,
    session_start,
    sim_swap,
    transfer,
)


@pytest.fixture
def service() -> NightWatchService:
    return NightWatchService()


def test_money_in_is_always_credited(service: NightWatchService) -> None:
    service.decide(session_start())
    status, body = service.decide(salary_credit(2, amount=5000, ts=make_time(10)))
    assert status == 200
    assert body["decision"] == "APPROVE"
    assert body["reason_codes"] == ["NONE"]
    assert body["balance_after"] == 85000


def test_money_out_debits_the_balance(service: NightWatchService) -> None:
    service.decide(session_start())
    status, body = service.decide(transfer(2, amount=15000, ts=make_time(10)))
    assert status == 200
    assert body["decision"] == "APPROVE"
    assert body["balance_after"] == 65000


def test_insufficient_funds_is_declined(service: NightWatchService) -> None:
    service.decide(session_start())
    status, body = service.decide(transfer(2, amount=200000, ts=make_time(10)))
    assert status == 200
    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert body["matched_rules"] == []
    assert body["balance_after"] == 80000


def test_hold_reserves_the_amount(service: NightWatchService) -> None:
    service.decide(
        session_start(
            rules_text=(
                "Hold it for the analysts with no fraud reason, "
                "and keep checking the rest."
            )
        )
    )
    status, body = service.decide(transfer(2, amount=15000, ts=make_time(10)))
    assert status == 200
    assert body["decision"] == "HOLD"
    # A hold reserves the money, so the available balance drops.
    assert body["balance_after"] == 65000

    # The reserved money is not spendable.
    _status, body = service.decide(transfer(3, amount=70000, ts=make_time(11)))
    assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"]


def test_legit_verdict_captures_the_hold(service: NightWatchService) -> None:
    service.decide(
        session_start(
            rules_text=(
                "Hold it for the analysts with no fraud reason, "
                "and keep checking the rest."
            )
        )
    )
    service.decide(transfer(2, amount=15000, ts=make_time(10)))
    status, body = service.decide(analyst_verdict(3, 2, "LEGIT", ts=make_time(20)))
    assert status == 200
    assert body["decision"] == "ACK"

    # The reservation became a final debit.
    _status, body = service.decide(transfer(4, amount=1000, ts=make_time(30)))
    assert body["balance_after"] == 64000


def test_fraud_verdict_releases_the_hold(service: NightWatchService) -> None:
    service.decide(
        session_start(
            rules_text=(
                "Hold it for the analysts with no fraud reason, "
                "and keep checking the rest."
            )
        )
    )
    service.decide(transfer(2, amount=15000, ts=make_time(10)))
    service.decide(analyst_verdict(3, 2, "FRAUD", ts=make_time(20)))

    # The reservation came back.
    _status, body = service.decide(transfer(4, amount=1000, ts=make_time(30)))
    assert body["balance_after"] == 79000


def test_freeze_blocks_later_money_out(service: NightWatchService) -> None:
    service.decide(
        session_start(
            rules_text=(
                "Decline it with no fraud reason and freeze the account, "
                "and don't check any further rules."
            )
        )
    )
    status, body = service.decide(transfer(2, amount=1000, ts=make_time(10)))
    assert body["decision"] == "DECLINE"
    assert body["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]

    # Every later money-out is declined at step 2.
    _status, body = service.decide(transfer(3, amount=1000, ts=make_time(11)))
    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert body["matched_rules"] == []
    assert body["actions"] == []


def test_money_in_is_credited_into_a_frozen_account(service: NightWatchService) -> None:
    service.decide(
        session_start(
            rules_text=(
                "Decline it with no fraud reason and freeze the account, "
                "and don't check any further rules."
            )
        )
    )
    service.decide(transfer(2, amount=1000, ts=make_time(10)))
    _status, body = service.decide(salary_credit(3, amount=5000, ts=make_time(20)))
    assert body["decision"] == "APPROVE"
    # The declined transfer changed nothing, so only the credit moved.
    assert body["balance_after"] == 85000


def test_hold_capacity_is_used_per_hour(service: NightWatchService) -> None:
    service.decide(
        session_start(
            capacity=1,
            rules_text=(
                "Hold it for the analysts with no fraud reason, "
                "and keep checking the rest."
            ),
        )
    )
    # The first hold in the hour uses the capacity.
    _status, body = service.decide(transfer(2, amount=1000, ts=make_time(10)))
    assert body["decision"] == "HOLD"

    # The second one in the same hour is turned into an approval.
    _status, body = service.decide(transfer(3, amount=1000, ts=make_time(11)))
    assert body["decision"] == "APPROVE"
    assert body["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    # "matched_rules does not change."
    assert body["matched_rules"] == ["R-1"]

    # A different hour has capacity again.
    _status, body = service.decide(transfer(4, amount=1000, ts=make_time(70, hour=23)))
    assert body["decision"] == "HOLD"


def test_internal_transfer_credits_the_receiver(service: NightWatchService) -> None:
    service.decide(
        session_start(
            balances={"A-1": 80000, "A-2": 1000},
        )
    )
    _status, body = service.decide(
        transfer(
            2,
            amount=5000,
            ts=make_time(10),
            rail="INTERNAL",
            counterparty_account_id="A-2",
        )
    )
    assert body["balance_after"] == 75000

    # The receiving account was credited.
    _status, body = service.decide(
        transfer(
            3,
            amount=100,
            ts=make_time(11),
            account_id="A-2",
            counterparty_account_id="X-9",
        )
    )
    assert body["balance_after"] == 5900


def test_confirmed_fraud_payee_is_remembered(service: NightWatchService) -> None:
    service.decide(
        session_start(
            rules_text=(
                "Hold it for the analysts with no fraud reason, "
                "and keep checking the rest."
            )
        )
    )
    service.decide(transfer(2, amount=15000, ts=make_time(10), counterparty_account_id="X-7"))
    service.decide(analyst_verdict(3, 2, "FRAUD", ts=make_time(20)))

    # The payee is now a confirmed fraudster.
    rule = (
        "If whether the payee was confirmed as a fraudster is true, "
        "decline it as mule activity, and don't check any further rules."
    )
    service.decide(
        event(
            4,
            "RULES_UPDATE",
            ts=make_time(30),
            rules={
                "version": "R-2",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-MULE",
                        "priority": 10,
                        "enabled": True,
                        "text": rule,
                    }
                ],
            },
        )
    )
    _status, body = service.decide(
        transfer(5, amount=1000, ts=make_time(40), counterparty_account_id="X-7")
    )
    assert body["decision"] == "DECLINE"
    assert body["matched_rules"] == ["R-MULE"]
    assert body["reason_codes"] == ["MULE_ACTIVITY"]
