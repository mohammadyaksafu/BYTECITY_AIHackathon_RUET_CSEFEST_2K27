"""Concurrency, isolation and out-of-order handling.

Problem Statement 12 (Time Limits and Reliability) and 11 (Scoring):
several nights run at the same time, with bursts of up to about 30
requests, and the events of a night may arrive out of order.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from nightwatch.service import NightWatchService
from tests.builders import (
    event,
    make_time,
    salary_credit,
    session_start,
    transfer,
)


@pytest.fixture
def service() -> NightWatchService:
    return NightWatchService()


def test_concurrent_transfers_never_overspend(service: NightWatchService) -> None:
    """Many requests for the same account: the money is spent only once."""
    service.decide(session_start(balances={"A-1": 10000}))

    # 30 concurrent requests of 1000 Taka on a 10000 Taka balance.
    def send(index: int):
        return service.decide(
            transfer(100 + index, amount=1000, ts=make_time(10))
        )

    with ThreadPoolExecutor(max_workers=30) as pool:
        results = list(pool.map(send, range(30)))

    approved = [body for status, body in results if body.get("decision") == "APPROVE"]
    declined = [body for status, body in results if body.get("decision") == "DECLINE"]

    assert len(approved) == 10
    assert len(declined) == 20
    assert all(body["reason_codes"] == ["INSUFFICIENT_FUNDS"] for body in declined)

    # The balance is exactly what is left, never below zero.
    night = service._nights["S-1"]
    assert night.balances["A-1"] == 0


def test_nights_are_isolated(service: NightWatchService) -> None:
    """One night's money never touches another night."""
    service.decide(session_start(session_id="S-1", balances={"A-1": 10000}))
    service.decide(session_start(session_id="S-2", balances={"A-1": 10000}))

    service.decide(
        transfer(2, amount=4000, ts=make_time(10), session_id="S-1")
    )
    _status, body = service.decide(
        transfer(2, amount=1000, ts=make_time(10), session_id="S-2")
    )
    assert body["balance_after"] == 9000

    night_1 = service._nights["S-1"]
    night_2 = service._nights["S-2"]
    assert night_1.balances["A-1"] == 6000
    assert night_2.balances["A-1"] == 9000


def test_nights_run_at_the_same_time(service: NightWatchService) -> None:
    """Several nights in flight at once stay correct."""
    session_ids = [f"S-{index}" for index in range(8)]
    for session_id in session_ids:
        service.decide(session_start(session_id=session_id, balances={"A-1": 5000}))

    def work(item: tuple[int, str]) -> None:
        index, session_id = item
        for step in range(10):
            service.decide(
                transfer(
                    100 + step,
                    amount=500,
                    ts=make_time(10 + step),
                    session_id=session_id,
                )
            )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(work, list(enumerate(session_ids))))

    for session_id in session_ids:
        night = service._nights[session_id]
        assert night.balances["A-1"] == 0


def test_out_of_order_events_are_ordered_by_seq(service: NightWatchService) -> None:
    """Events that arrive out of order are put back in order."""
    service.decide(session_start())
    # Sent the way the grader sends a wave: 3, then 2, then 4, while 3 waits.
    with ThreadPoolExecutor(max_workers=3) as pool:
        waves = []
        for seq, amount, minute in ((3, 1000, 12), (2, 2000, 11), (4, 3000, 13)):
            waves.append(pool.submit(service.decide, transfer(seq, amount=amount, ts=make_time(minute))))
            time.sleep(0.05)
        assert all(w.result()[0] == 200 for w in waves)

    night = service._nights["S-1"]
    assert [item["seq"] for item in night.history] == [1, 2, 3, 4]
    # 1000 + 2000 + 3000 was spent, in seq order.
    assert night.balances["A-1"] == 80000 - 6000


def test_a_late_copy_of_a_dropped_event_is_stale(service: NightWatchService) -> None:
    """seq 4 waits the gap timeout for seq 3, then the night gives seq 3 up:
    its late copy is 409 STALE_SEQ (test kit N09)."""
    service.decide(session_start())
    service.decide(transfer(2, amount=1000, ts=make_time(10)))
    # seq 3 is lost; seq 4 arrives.
    service.decide(transfer(4, amount=2000, ts=make_time(12)))
    # A late copy of seq 3 arrives.
    status, body = service.decide(transfer(3, amount=500, ts=make_time(11)))
    assert status == 409
    assert body == {"error": "STALE_SEQ"}


def test_an_event_after_a_gap_is_stale(service: NightWatchService) -> None:
    """The night gave up on seq 3, so seq 3 arriving later is stale."""
    service.decide(session_start())
    service.decide(transfer(4, amount=2000, ts=make_time(12)))

    # seq 4 already waited out the gap and was processed: seq 3 is stale.
    status, _body = service.decide(transfer(3, amount=500, ts=make_time(11)))
    assert status == 409


def test_a_seq_arriving_after_the_gap_timeout_is_stale(
    service: NightWatchService,
) -> None:
    """Once the gap timeout has passed, the missing seq is stale."""
    service.decide(session_start())
    service.decide(transfer(4, amount=2000, ts=make_time(12)))

    # Wait out the gap timeout (1500 ms in every night).
    time.sleep(1.6)

    status, body = service.decide(transfer(3, amount=500, ts=make_time(11)))
    assert status == 409
    assert body == {"error": "STALE_SEQ"}


def test_concurrent_duplicates_move_the_money_once(service: NightWatchService) -> None:
    """The same event delivered many times at once is acted on once."""
    service.decide(session_start())

    def send(_index: int):
        return service.decide(transfer(2, amount=1000, ts=make_time(10)))

    with ThreadPoolExecutor(max_workers=30) as pool:
        results = list(pool.map(send, range(30)))

    # Every answer is the same.
    assert len({str(result) for result in results}) == 1

    night = service._nights["S-1"]
    assert night.balances["A-1"] == 79000
