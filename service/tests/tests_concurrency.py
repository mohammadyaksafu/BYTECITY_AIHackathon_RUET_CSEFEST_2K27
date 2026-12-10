"""The grader's chaos, at the grader's speed.

Problem Statement 6.2 gives the numbers:

  * rush hour: up to about 30 requests at once,
  * an out-of-order wave staggered by at most 100 ms,
  * a late copy of a dropped event at least 4 s after its slot was given up,
  * the same event arriving more than once.

Every one of those is a race in the service, so this file drives them
through the real HTTP surface with real concurrency and checks that the
service never answers two different things for one seq, never loses a
seq, and never lets one night touch another.

Run it with:  python tests_concurrency.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402

from app.main import app  # noqa: E402

BASE_TS = "2026-12-10T23:00:00+06:00"

#: The window the gap is given up after (config.gap_timeout_ms).
GAP_TIMEOUT_MS = 1500


def ts(offset_seconds: int) -> str:
    from datetime import datetime, timedelta

    start = datetime.fromisoformat(BASE_TS)
    return (start + timedelta(seconds=offset_seconds)).isoformat()


def customer(**overrides):
    block = {
        "id": "C-113",
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 1460,
        "last_active_days": 1,
        "avg_monthly_out": 30000,
        "home_geo": "Rajshahi",
    }
    block.update(overrides)
    return block


def event(seq: int, kind: str, offset: int = 0, session: str = "T-RUSH", **fields):
    payload = {
        "session_id": session,
        "seq": seq,
        "type": kind,
        "ts": ts(offset),
        "received_at": ts(offset),
    }
    payload.update(fields)
    return payload


def session_start(seq: int = 1, session: str = "T-RUSH", balance: int = 5_000_000):
    return event(
        seq,
        "SESSION_START",
        session=session,
        config={
            "night_start": BASE_TS,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 100,
            "gap_timeout_ms": GAP_TIMEOUT_MS,
            "accounts": [
                {"account_id": "A-113", "customer_id": "C-113", "balance": balance}
            ],
            "rules": {
                "version": "R-CONC",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-HUGE",
                        "priority": 10,
                        "enabled": True,
                        "text": (
                            "Decline it as card testing when the amount is 9000 Taka "
                            "or more, and don't check any further rules."
                        ),
                    }
                ],
            },
        },
    )


def transfer(seq: int, offset: int, amount: int, session: str = "T-RUSH"):
    return event(
        seq,
        "TRANSFER",
        offset,
        session=session,
        customer=customer(),
        account_id="A-113",
        amount=amount,
        rail="NPSB",
        device_id="D-ff02",
        geo="Dhaka",
        counterparty={
            "account_id": "X-771",
            "bank": "Eastern Bank",
            "name": "Rakib Traders",
            "first_seen": None,
        },
    )


class Report:
    """A tally of the checks."""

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


async def _post(ac: httpx.AsyncClient, payload: dict) -> tuple[int, dict]:
    response = await ac.post("/decide", json=payload)
    return response.status_code, response.json()


async def test_rush_hour(report: Report) -> None:
    """About 30 requests at once, all of them different seqs."""
    session = "T-RUSH"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as ac:
        status, _ = await _post(ac, session_start(session=session))
        report.check("rush hour: SESSION_START", status, 200)

        # 30 money-out events, all at once, all with different seqs.
        payloads = [
            transfer(seq, 60 + seq, 5000, session=session) for seq in range(2, 32)
        ]
        results = await asyncio.gather(*[_post(ac, p) for p in payloads])

        statuses = [s for s, _ in results]
        report.check("rush hour: every request answered 200", set(statuses), {200})

        # Every request must have got its own answer - no two seqs may
        # share one.
        balances = [b.get("balance_after") for _, b in results]
        report.check(
            "rush hour: every balance is distinct",
            len(set(balances)),
            len(balances),
        )

        # The balances must be the 30 successive ones, in some order: the
        # money went out exactly once per event.
        expected = sorted(5_000_000 - 5000 * i for i in range(1, 31))
        report.check("rush hour: the money went out once each", sorted(balances), expected)

        # The night advanced past all of them.
        status, body = await _post(ac, transfer(32, 120, 5000, session=session))
        report.check("rush hour: the night is still in order", status, 200)
        report.check(
            "rush hour: the balance carried on",
            body.get("balance_after"),
            5_000_000 - 5000 * 31,
        )


async def test_duplicate_race(report: Report) -> None:
    """The same event arriving several times at once."""
    session = "T-DUPRACE"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as ac:
        await _post(ac, session_start(session=session))

        payload = transfer(2, 60, 7000, session=session)
        # Eight copies of the same delivery, all in flight together.
        results = await asyncio.gather(*[_post(ac, payload) for _ in range(8)])

        statuses = {s for s, _ in results}
        report.check("duplicate race: all answered 200", statuses, {200})

        bodies = [json.dumps(b, sort_keys=True) for _, b in results]
        report.check(
            "duplicate race: every copy got the same answer",
            len(set(bodies)),
            1,
        )

        # The money went out once, not eight times.
        status, body = await _post(ac, transfer(3, 120, 1000, session=session))
        report.check(
            "duplicate race: the money went out once",
            body.get("balance_after"),
            5_000_000 - 7000 - 1000,
        )


async def test_out_of_order_wave(report: Report) -> None:
    """A wave of events delivered backwards, staggered like the grader."""
    session = "T-WAVE"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as ac:
        await _post(ac, session_start(session=session))

        # The wave arrives backwards: seq 6, 5, 4, 3, 2, each 100 ms after
        # the last. The later ones wait for the earlier ones.
        order = [6, 5, 4, 3, 2]
        tasks = []
        for seq in order:
            tasks.append(
                asyncio.create_task(
                    _post(ac, transfer(seq, 60 + seq, 3000, session=session))
                )
            )
            await asyncio.sleep(0.1)

        results = await asyncio.gather(*tasks)

        statuses = [s for s, _ in results]
        report.check("wave: every event answered 200", set(statuses), {200})

        # The decisions must follow the seq order, not the arrival order:
        # the night is ordered by seq, so the balance after each event is
        # the one of its own seq.
        by_seq = dict(zip(order, results))
        for index, seq in enumerate(sorted(order)):
            _, body = by_seq[seq]
            report.check(
                f"wave: seq {seq} has the balance of its own place",
                body.get("balance_after"),
                5_000_000 - 3000 * (index + 1),
            )


async def test_late_copy(report: Report) -> None:
    """A late copy of a dropped event, after its slot was given up."""
    session = "T-LATE"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as ac:
        await _post(ac, session_start(session=session))

        # Seq 2 is dropped. Seq 3 arrives and has to wait for it.
        status, body = await _post(ac, transfer(3, 120, 4000, session=session))
        report.check("late copy: the gap is given up", status, 200)

        # The late copy of the dropped event arrives at least 4 s later.
        await asyncio.sleep(4.0)
        status, body = await _post(ac, transfer(2, 60, 4000, session=session))
        report.check("late copy: status", status, 409)
        report.check("late copy: code", body, {"error": "STALE_SEQ"})

        # The night carried on without it.
        status, body = await _post(ac, transfer(4, 180, 4000, session=session))
        report.check("late copy: the night carried on", status, 200)


async def test_isolation_under_load(report: Report) -> None:
    """Several nights at once, each with its own state."""
    sessions = [f"T-ISO-{i}" for i in range(5)]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as ac:
        # Every night starts with its own balance.
        await asyncio.gather(
            *[_post(ac, session_start(session=s, balance=10_000 * (i + 1)))
              for i, s in enumerate(sessions)]
        )

        # Every night sends 10 payments at the same time.
        await asyncio.gather(
            *[
                _post(ac, transfer(seq, 60 + seq, 100, session=s))
                for i, s in enumerate(sessions)
                for seq in range(2, 12)
            ]
        )

        for i, s in enumerate(sessions):
            status, body = await _post(ac, transfer(12, 180, 100, session=s))
            report.check(
                f"isolation: {s} kept its own balance",
                body.get("balance_after"),
                10_000 * (i + 1) - 100 * 11,
            )


async def main() -> int:
    report = Report()
    await test_rush_hour(report)
    await test_duplicate_race(report)
    await test_out_of_order_wave(report)
    await test_late_copy(report)
    await test_isolation_under_load(report)
    return report.report()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
