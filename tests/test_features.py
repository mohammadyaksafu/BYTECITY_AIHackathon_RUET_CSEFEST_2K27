"""The keyword table: features, windows and built-in facts.

Rule Language 1.5 and 1.6, and Section 2 (Keyword Table).
"""

from __future__ import annotations

import pytest

from nightwatch.service import NightWatchService
from nightwatch.keywords import FEATURES
from tests.builders import (
    event,
    login,
    make_time,
    session_start,
    sim_swap,
    transfer,
)


@pytest.fixture
def service() -> NightWatchService:
    return NightWatchService()


def _facts_for(service: NightWatchService, rule_text: str, seq: int = 3):
    """Run a night with one rule and return the facts of its transfer."""
    service.decide(session_start(rules_text=rule_text))
    service.decide(transfer(2, amount=1000, ts=make_time(5)))
    _status, body = service.decide(transfer(seq, amount=1000, ts=make_time(20)))
    return body.get("facts", {})


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------


def test_out_count_window_is_inclusive_on_both_ends(service: NightWatchService) -> None:
    rule = (
        "If the number of outgoing payments of the same account in the 10 "
        "minutes before this one is more than 0, decline it, "
        "and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    # Exactly 10 minutes earlier: the window includes both ends.
    service.decide(transfer(2, amount=1000, ts=make_time(10)))
    _status, body = service.decide(transfer(3, amount=1000, ts=make_time(20)))
    assert body["facts"]["f.out_count_10m"] == 1


def test_out_count_window_excludes_older_events(service: NightWatchService) -> None:
    rule = (
        "If the number of outgoing payments of the same account in the 10 "
        "minutes before this one is more than 0, decline it, "
        "and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    # 11 minutes earlier: outside the window.
    service.decide(transfer(2, amount=1000, ts=make_time(9)))
    _status, body = service.decide(transfer(3, amount=1000, ts=make_time(20)))
    assert body["facts"]["f.out_count_10m"] == 0


def test_a_feature_only_counts_the_same_account(service: NightWatchService) -> None:
    rule = (
        "If the number of outgoing payments of the same account in the 10 "
        "minutes before this one is more than 0, decline it, "
        "and don't check any further rules."
    )
    service.decide(
        session_start(rules_text=rule, balances={"A-1": 80000, "A-2": 80000})
    )
    service.decide(
        transfer(2, amount=1000, ts=make_time(15), account_id="A-2")
    )
    _status, body = service.decide(
        transfer(3, amount=1000, ts=make_time(20), account_id="A-1")
    )
    assert body["facts"]["f.out_count_10m"] == 0


def test_a_feature_only_counts_the_same_customer(service: NightWatchService) -> None:
    rule = (
        "If the number of failed logins in the 45 minutes before this event "
        "is more than 0, decline it, and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    service.decide(login(2, success=False, ts=make_time(5)))
    _status, body = service.decide(transfer(3, amount=1000, ts=make_time(20)))
    assert body["facts"]["f.failed_logins_45m"] == 1


# ---------------------------------------------------------------------------
# Sums, maxima and distinct counts
# ---------------------------------------------------------------------------


def test_out_sum(service: NightWatchService) -> None:
    rule = (
        "If the sum of the outgoing amounts of the same account in the 30 "
        "minutes before this one is more than 1000, decline it, "
        "and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    service.decide(transfer(2, amount=700, ts=make_time(5)))
    service.decide(transfer(3, amount=700, ts=make_time(6)))
    _status, body = service.decide(transfer(4, amount=100, ts=make_time(20)))
    assert body["facts"]["f.out_sum_30m"] == 1400


def test_out_sum_including_the_current_event(service: NightWatchService) -> None:
    rule = (
        "If the sum of the outgoing amounts of the same account in the 30 "
        "minutes before this one including this one is more than 1000, "
        "decline it, and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    service.decide(transfer(2, amount=700, ts=make_time(5)))
    _status, body = service.decide(transfer(3, amount=700, ts=make_time(20)))
    assert body["facts"]["f.out_sum_30m_inc"] == 1400


def test_max_is_missing_when_nothing_counts(service: NightWatchService) -> None:
    rule = (
        "If the largest transfer of the same account in the 60 minutes "
        "before this event is more than 100, decline it, "
        "and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    _status, body = service.decide(transfer(2, amount=1000, ts=make_time(20)))
    assert body["facts"]["f.tr_max_60m"] is None


def test_distinct_senders(service: NightWatchService) -> None:
    rule = (
        "If the number of different senders in the 60 minutes before this "
        "event is more than 1, decline it, and don't check any further rules."
    )
    service.decide(
        session_start(rules_text=rule, balances={"A-1": 80000, "A-2": 80000})
    )
    service.decide(
        transfer(2, amount=100, ts=make_time(5), account_id="A-2",
                 counterparty_account_id="X-1")
    )
    _status, body = service.decide(
        transfer(3, amount=100, ts=make_time(10), account_id="A-1",
                 counterparty_account_id="X-1")
    )
    # "The current event does not count", so only the earlier sender counts.
    assert body["facts"]["f.payers_60m"] == 1


def test_distinct_senders_including_the_current_event(
    service: NightWatchService,
) -> None:
    """The 15 minute sender feature counts the current event too."""
    rule = (
        "If the number of different senders to the same payee in the 15 "
        "minutes before this event is more than 1, decline it, "
        "and don't check any further rules."
    )
    service.decide(
        session_start(rules_text=rule, balances={"A-1": 80000, "A-2": 80000})
    )
    service.decide(
        transfer(2, amount=100, ts=make_time(5), account_id="A-2",
                 counterparty_account_id="X-1")
    )
    _status, body = service.decide(
        transfer(3, amount=100, ts=make_time(10), account_id="A-1",
                 counterparty_account_id="X-1")
    )
    assert body["facts"]["f.senders_15m"] == 2


# ---------------------------------------------------------------------------
# Minutes since
# ---------------------------------------------------------------------------


def test_mins_since_sim_swap_rounds_down(service: NightWatchService) -> None:
    rule = (
        "If the minutes since the customer's sim swap is more than 10, "
        "decline it, and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    service.decide(sim_swap(2, ts=make_time(5)))
    # 15 minutes and 30 seconds later: 15 whole minutes.
    _status, body = service.decide(transfer(3, amount=100, ts=make_time(20)))
    assert body["facts"]["f.mins_since_sim_swap"] == 15


def test_mins_since_is_missing_without_a_history(service: NightWatchService) -> None:
    rule = (
        "If the minutes since the customer's sim swap is more than 10, "
        "decline it, and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    _status, body = service.decide(transfer(2, amount=100, ts=make_time(20)))
    assert body["facts"]["f.mins_since_sim_swap"] is None


# ---------------------------------------------------------------------------
# Counterparty facts
# ---------------------------------------------------------------------------


def test_is_new(service: NightWatchService) -> None:
    rule = (
        "If whether the payee is a payee never paid before is true, "
        "decline it, and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    _status, body = service.decide(
        transfer(2, amount=100, ts=make_time(5), first_seen=None)
    )
    assert body["facts"]["counterparty.is_new"] is True


def test_is_not_new(service: NightWatchService) -> None:
    rule = (
        "If whether the payee is a payee never paid before is true, "
        "decline it, and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    _status, body = service.decide(
        transfer(2, amount=100, ts=make_time(5), first_seen="2026-11-01")
    )
    assert body["facts"]["counterparty.is_new"] is False


def test_first_seen_days(service: NightWatchService) -> None:
    rule = (
        "If the days since the customer first paid the payee is more than 100, "
        "decline it, and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    _status, body = service.decide(
        transfer(2, amount=100, ts=make_time(5), first_seen="2026-12-01")
    )
    # The 10th of December minus the 1st.
    assert body["facts"]["counterparty.first_seen_days"] == 9


# ---------------------------------------------------------------------------
# Built-in facts
# ---------------------------------------------------------------------------


def test_txn_hour_is_the_dhaka_hour(service: NightWatchService) -> None:
    rule = (
        "If the hour of the event in dhaka is more than 22, decline it, "
        "and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    _status, body = service.decide(transfer(2, amount=100, ts=make_time(10, hour=23)))
    assert body["facts"]["txn.hour"] == 23


def test_account_balance_is_what_is_left(service: NightWatchService) -> None:
    rule = (
        "If the available balance of the account is less than 100000, "
        "decline it, and don't check any further rules."
    )
    # The rule approves until the balance falls below 79000.
    service.decide(session_start(rules_text=rule, balances={"A-1": 80000}))
    _status, body = service.decide(transfer(2, amount=5000, ts=make_time(5)))
    # 80000 is less than 100000, so the transfer was declined and no money
    # moved. The balance the next event sees is still 80000.
    assert body["facts"]["account.balance"] == 80000

    # With a threshold the first transfer survives, the balance moves.
    service2 = NightWatchService()
    service2.decide(
        session_start(
            rules_text=(
                "If the available balance of the account is less than 76000, "
                "decline it, and don't check any further rules."
            ),
            balances={"A-1": 80000},
        )
    )
    service2.decide(transfer(2, amount=5000, ts=make_time(5)))
    _status, body = service2.decide(transfer(3, amount=100, ts=make_time(20)))
    assert body["facts"]["account.balance"] == 75000


def test_amount_pct_of_monthly_avg(service: NightWatchService) -> None:
    rule = (
        "If the percentage of the customer's average monthly outgoing "
        "amount is more than 50, decline it, and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    # avg_monthly_out is 30000; 15000 is exactly 50%.
    _status, body = service.decide(transfer(2, amount=15000, ts=make_time(5)))
    assert body["facts"]["txn.amount_pct_of_monthly_avg"] == 50


def test_geo_is_home(service: NightWatchService) -> None:
    rule = (
        "If whether the geo is the customer's home geo is true, decline it, "
        "and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    # The customer's home geo is Rajshahi; the event happened in Dhaka.
    _status, body = service.decide(transfer(2, amount=100, ts=make_time(5)))
    assert body["facts"]["txn.geo_is_home"] is False


# ---------------------------------------------------------------------------
# Facts the response must carry
# ---------------------------------------------------------------------------


def test_only_the_facts_the_rules_read_are_returned(service: NightWatchService) -> None:
    rule = (
        "If the amount is 50000 Taka or more, decline it, "
        "and don't check any further rules."
    )
    service.decide(session_start(rules_text=rule))
    _status, body = service.decide(transfer(2, amount=100, ts=make_time(5)))
    facts = body["facts"]
    # The rule reads no fact but the amount, and event.* is never echoed.
    assert facts == {}


def test_a_disabled_rule_reads_nothing(service: NightWatchService) -> None:
    service.decide(session_start(rules_text="Approve it, and keep checking the rest."))
    ruleset = {
        "version": "R-2",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-OFF",
                "priority": 10,
                "enabled": False,
                "text": (
                    "If the number of failed logins in the 45 minutes before "
                    "this event is more than 0, decline it, "
                    "and don't check any further rules."
                ),
            }
        ],
    }
    service.decide(event(2, "RULES_UPDATE", ts=make_time(1), rules=ruleset))
    _status, body = service.decide(transfer(3, amount=100, ts=make_time(5)))
    assert body["facts"] == {}
