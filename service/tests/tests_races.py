"""The races, forced open.

The concurrency test drives the service the way the grader does, but the
scheduling there is whatever the event loop happens to pick. These tests
make the dangerous interleavings happen on purpose, so a race cannot slip
through because the timing was kind today.

Two races matter:

  * the same delivery arriving several times at once - the night must
    answer it once, and move the money once;
  * two different deliveries with the same seq arriving at once - the
    second one must be a PAYLOAD_MISMATCH, never a second debit.

Run it with:  python tests_races.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.delivery import DeliveryEngine, DeliveryError  # noqa: E402
from app.store import SessionStore  # noqa: E402

BASE_TS = "2026-12-10T23:00:00+06:00"


def transfer(seq: int, amount: int, session: str = "T-RACE", ts: str = BASE_TS):
    return {
        "session_id": session,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "customer": {
            "id": "C-113",
            "segment": "SALARIED",
            "age_band": "26-35",
            "account_age_days": 1460,
            "last_active_days": 1,
            "avg_monthly_out": 30000,
            "home_geo": "Rajshahi",
        },
        "account_id": "A-113",
        "amount": amount,
        "rail": "NPSB",
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": "X-771",
            "bank": "Eastern Bank",
            "name": "Rakib Traders",
            "first_seen": None,
        },
    }


def session_start(session: str = "T-RACE", balance: int = 100_000):
    return {
        "session_id": session,
        "seq": 1,
        "type": "SESSION_START",
        "ts": BASE_TS,
        "received_at": BASE_TS,
        "config": {
            "night_start": BASE_TS,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 10,
            "gap_timeout_ms": 1500,
            "accounts": [
                {"account_id": "A-113", "customer_id": "C-113", "balance": balance}
            ],
            "rules": {
                "version": "R-RACE",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [],
            },
        },
    }


class Report:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    def check(self, name: str, got, want) -> bool:
        if got == want:
            self.passed += 1
            return True
        self.failed += 1
        print(f"FAIL  {name}")
        print(f"        want: {want!r}")
        print(f"        got : {got!r}")
        return False

    def report(self) -> int:
        print()
        print(f"{self.passed} checks passed, {self.failed} failed")
        print("ALL PASS" if self.failed == 0 else "SOME FAILED")
        return 0 if self.failed == 0 else 1


def build_engine() -> DeliveryEngine:
    from app.compiler.facade import get_compiler

    return DeliveryEngine(get_compiler())


async def test_duplicate_burst(report: Report) -> None:
    """Twelve copies of one delivery, all released at the same moment."""
    store = SessionStore()
    engine = build_engine()
    session = await store.get_or_create("T-RACE")
    await engine.handle(session, session_start())

    payload = transfer(2, 7000)

    # A barrier, so every copy is inside handle() before any of them runs.
    ready = asyncio.Event()
    count = 0
    original = engine._process

    def counting_process(session_, validated):
        nonlocal count
        count += 1
        return original(session_, validated)

    engine._process = counting_process

    async def one():
        nonlocal ready
        await ready.wait()
        return await engine.handle(session, payload)

    tasks = [asyncio.create_task(one()) for _ in range(12)]
    await asyncio.sleep(0)
    ready.set()
    results = await asyncio.gather(*tasks)

    statuses = {status for status, _ in results}
    report.check("duplicate burst: every copy answered 200", statuses, {200})

    bodies = {json.dumps(body, sort_keys=True) for _, body in results}
    report.check("duplicate burst: every copy got the same answer", len(bodies), 1)

    report.check("duplicate burst: the event was processed once", count, 1)

    report.check(
        "duplicate burst: the money moved once",
        session.accounts["A-113"].balance,
        100_000 - 7000,
    )


async def test_same_seq_different_payload(report: Report) -> None:
    """Two deliveries with one seq and different payloads, at the same time."""
    store = SessionStore()
    engine = build_engine()
    session = await store.get_or_create("T-RACE")
    await engine.handle(session, session_start())

    first = transfer(2, 7000)
    second = transfer(2, 9000)

    ready = asyncio.Event()

    async def one(payload):
        await ready.wait()
        try:
            return await engine.handle(session, payload)
        except DeliveryError as exc:
            return exc.status, {"error": exc.code}

    tasks = [asyncio.create_task(one(first)), asyncio.create_task(one(second))]
    await asyncio.sleep(0)
    ready.set()
    results = await asyncio.gather(*tasks)

    statuses = sorted(status for status, _ in results)
    report.check("same seq: one is 200, one is 409", statuses, [200, 409])

    codes = sorted(body.get("error", "") for _, body in results)
    report.check("same seq: the second is a payload mismatch", codes, ["", "PAYLOAD_MISMATCH"])

    report.check(
        "same seq: the money moved once",
        session.accounts["A-113"].balance,
        100_000 - 7000,
    )


async def test_concurrent_gap(report: Report) -> None:
    """A wave of events, each arriving while the earlier one is waiting."""
    store = SessionStore()
    engine = build_engine()
    session = await store.get_or_create("T-RACE")
    await engine.handle(session, session_start())

    # seqs 5, 4, 3, 2 arrive at once. Only seq 2 may be processed first;
    # the others must wait for it and then follow in order.
    payloads = [transfer(seq, 1000) for seq in (5, 4, 3, 2)]

    async def one(payload):
        return await engine.handle(session, payload)

    results = await asyncio.gather(*[one(p) for p in payloads])

    statuses = {status for status, _ in results}
    report.check("concurrent gap: every event answered 200", statuses, {200})

    report.check(
        "concurrent gap: every event was processed",
        sorted(session.history_by_seq),
        [1, 2, 3, 4, 5],
    )

    report.check(
        "concurrent gap: the money moved four times",
        session.accounts["A-113"].balance,
        100_000 - 4000,
    )


async def main() -> int:
    report = Report()
    await test_duplicate_burst(report)
    await test_same_seq_different_payload(report)
    await test_concurrent_gap(report)
    return report.report()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
