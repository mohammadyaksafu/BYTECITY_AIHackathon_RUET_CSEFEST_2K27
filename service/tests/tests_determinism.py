"""Determinism: the same night, twice, must give the same answers.

Strategy 8.4: "Verify determinism: run the same night twice -> identical
outputs."

This is the property that makes the whole service trustworthy. The grader
grades a night field by field, and the rule is that a response is graded
against what a correct service would answer *given this service's earlier
answers*. So if the service is not deterministic, it is not even
self-consistent, and no amount of correctness elsewhere helps.

Three things could break it, and each is checked here:

  * the rule compiler - the same text must compile to the same rules, and
    the compile cache must not change the answer;
  * the delivery engine - the same deliveries in the same order must give
    the same responses, byte for byte;
  * the feature engine - the same history must give the same fact values.

Run it with:  python tests_determinism.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.compiler.parser import compile_rule_text  # noqa: E402
from app.main import app  # noqa: E402

# ---------------------------------------------------------------------------
# A night that exercises the whole service
# ---------------------------------------------------------------------------

BASE_TS = "2026-12-10T23:00:00+06:00"

RULE_TEXT = (
    "Hold it for the analysts as an account takeover when the amount is "
    "5000 Taka or more and the customer has failed to log in 2 or more "
    "times in the 45 minutes before this event, and keep checking the rest."
)


def ts(offset: int) -> str:
    from datetime import datetime, timedelta

    return (datetime.fromisoformat(BASE_TS) + timedelta(seconds=offset)).isoformat()


def customer():
    return {
        "id": "C-113",
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 1460,
        "last_active_days": 1,
        "avg_monthly_out": 30000,
        "home_geo": "Rajshahi",
    }


def build_night(session: str) -> list[dict]:
    """A night with a rule, some history, a hold, and a verdict."""
    rules = {
        "version": "R-DET",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-HOLD",
                "priority": 10,
                "enabled": True,
                "text": RULE_TEXT,
            }
        ],
    }

    return [
        {
            "session_id": session,
            "seq": 1,
            "type": "SESSION_START",
            "ts": ts(0),
            "received_at": ts(0),
            "config": {
                "night_start": BASE_TS,
                "night_end": "2026-12-11T04:00:00+06:00",
                "hold_capacity_per_hour": 5,
                "gap_timeout_ms": 1500,
                "accounts": [
                    {"account_id": "A-113", "customer_id": "C-113", "balance": 80000}
                ],
                "rules": rules,
            },
        },
        # Two failed logins, so f.failed_logins_45m is 2.
        {
            "session_id": session,
            "seq": 2,
            "type": "LOGIN",
            "ts": ts(60),
            "received_at": ts(60),
            "customer": customer(),
            "device_id": "D-ff02",
            "geo": "Dhaka",
            "success": False,
        },
        {
            "session_id": session,
            "seq": 3,
            "type": "LOGIN",
            "ts": ts(120),
            "received_at": ts(120),
            "customer": customer(),
            "device_id": "D-ff02",
            "geo": "Dhaka",
            "success": False,
        },
        # A transfer the rule holds.
        {
            "session_id": session,
            "seq": 4,
            "type": "TRANSFER",
            "ts": ts(180),
            "received_at": ts(180),
            "customer": customer(),
            "account_id": "A-113",
            "amount": 6000,
            "rail": "NPSB",
            "device_id": "D-ff02",
            "geo": "Dhaka",
            "counterparty": {
                "account_id": "X-771",
                "bank": "Eastern Bank",
                "name": "Rakib Traders",
                "first_seen": None,
            },
            "memo": "invest bonus",
        },
        # An analyst releases the hold.
        {
            "session_id": session,
            "seq": 5,
            "type": "ANALYST_VERDICT",
            "ts": ts(240),
            "received_at": ts(240),
            "ref_seq": 4,
            "verdict": "FRAUD",
        },
        # And a later transfer, to see the ledger and the facts again.
        {
            "session_id": session,
            "seq": 6,
            "type": "TRANSFER",
            "ts": ts(300),
            "received_at": ts(300),
            "customer": customer(),
            "account_id": "A-113",
            "amount": 7000,
            "rail": "NPSB",
            "device_id": "D-ff02",
            "geo": "Dhaka",
            "counterparty": {
                "account_id": "X-771",
                "bank": "Eastern Bank",
                "name": "Rakib Traders",
                "first_seen": None,
            },
            "memo": "invest bonus",
        },
    ]


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------


def run_night(session: str) -> list[tuple[int, dict]]:
    """Run the night and collect every (status, body)."""
    client = TestClient(app)
    answers = []
    for payload in build_night(session):
        response = client.post("/decide", json=payload)
        answers.append((response.status_code, response.json()))
    return answers


def test_service_is_deterministic() -> list[str]:
    """The same night, in two different sessions, gives the same answers."""
    first = run_night("T-DET-1")
    second = run_night("T-DET-2")

    problems = []
    for index, (left, right) in enumerate(zip(first, second)):
        seq = index + 1
        if left[0] != right[0]:
            problems.append(f"seq {seq}: status {left[0]} vs {right[0]}")
            continue
        if left[1] != right[1]:
            problems.append(
                f"seq {seq}: body\n"
                f"      first : {json.dumps(left[1], sort_keys=True)}\n"
                f"      second: {json.dumps(right[1], sort_keys=True)}"
            )
    return problems


def test_compiler_is_deterministic() -> list[str]:
    """The same rule text always compiles to the same rule."""
    problems = []
    first = compile_rule_text("R-1", RULE_TEXT)
    for attempt in range(20):
        again = compile_rule_text("R-1", RULE_TEXT)
        if again != first:
            problems.append(
                f"attempt {attempt} differed:\n"
                f"      first : {json.dumps(first, sort_keys=True)}\n"
                f"      again : {json.dumps(again, sort_keys=True)}"
            )
            break
    return problems


def test_cache_does_not_change_the_answer() -> list[str]:
    """A cached compile gives the same rule as a fresh one."""
    problems = []
    first = compile_rule_text("R-CACHE", RULE_TEXT)
    compile_rule_text("R-CACHE", RULE_TEXT)  # the second call is a cache hit
    third = compile_rule_text("R-CACHE", RULE_TEXT)
    if first != third:
        problems.append("the cache changed the compiled rule")
    return problems


def main() -> int:
    failed = 0

    for name, problems in (
        ("the service is deterministic", test_service_is_deterministic()),
        ("the compiler is deterministic", test_compiler_is_deterministic()),
        ("the cache does not change the answer", test_cache_does_not_change_the_answer()),
    ):
        if problems:
            failed += 1
            print(f"FAIL  {name}")
            for problem in problems:
                print(f"        {problem}")
        else:
            print(f"PASS  {name}")

    print()
    print("ALL PASS" if failed == 0 else "SOME FAILED")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
