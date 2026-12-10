"""Replay the practice night P-03 and compare every answer.

Night_Watch_Night_0.json carries the exact expected status and body for
every delivery of the practice night, so it is the ground truth for the
whole pipeline: ordering, idempotency, the rule engine, the money
mechanics and the facts.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nightwatch.service import NightWatchService

ROOT = Path(__file__).resolve().parents[1]
NIGHT_FILE = ROOT / "problem_set" / "Night_Watch_Night_0.json"


@pytest.fixture(scope="module")
def night_data() -> dict:
    return json.loads(NIGHT_FILE.read_text(encoding="utf-8"))


def _graded_fields(body: dict) -> dict:
    """The fields of a response that are graded (Problem Statement 11)."""
    result: dict = {
        "decision": body.get("decision"),
        "reason_codes": body.get("reason_codes"),
        "matched_rules": body.get("matched_rules"),
        "actions": body.get("actions"),
    }
    if "balance_after" in body:
        result["balance_after"] = body.get("balance_after")
    if "error" in body:
        result["error"] = body.get("error")
    return result


def _expected_graded(body: dict) -> dict:
    result: dict = {
        "decision": body.get("decision"),
        "reason_codes": body.get("reason_codes"),
        "matched_rules": body.get("matched_rules"),
        "actions": body.get("actions"),
    }
    if "balance_after" in body:
        result["balance_after"] = body.get("balance_after")
    if "error" in body:
        result["error"] = body.get("error")
    return result


def test_night_0_matches_expected(night_data: dict) -> None:
    """Every delivery of P-03 gets the expected status and body."""
    service = NightWatchService()
    failures: list[str] = []

    for delivery in night_data["deliveries"]:
        event = delivery["event"]
        status, body = service.decide(event)
        expected_status = delivery["status"]
        expected_body = delivery["body"]
        seq = event["seq"]

        if status != expected_status:
            failures.append(
                f"seq {seq}: status {status} != expected {expected_status} "
                f"(body {body})"
            )
            continue

        actual = _graded_fields(body)
        expected = _expected_graded(expected_body)
        if actual != expected:
            failures.append(
                f"seq {seq}: {actual} != expected {expected}"
            )
            continue

        # The facts are graded value by value.
        expected_facts = expected_body.get("facts")
        if expected_facts is not None:
            actual_facts = body.get("facts") or {}
            for name, value in expected_facts.items():
                if name not in actual_facts:
                    failures.append(f"seq {seq}: fact {name} missing")
                elif actual_facts[name] != value:
                    failures.append(
                        f"seq {seq}: fact {name} = {actual_facts[name]!r} "
                        f"!= expected {value!r}"
                    )
            # No extra facts beyond the graded ones.
            for name in actual_facts:
                if name not in expected_facts:
                    failures.append(f"seq {seq}: unexpected fact {name}")

    assert not failures, "\n".join(failures)


def test_night_0_money_decision(night_data: dict) -> None:
    """The one money event of P-03 is held by R-ATO-03."""
    service = NightWatchService()
    bodies = {}
    for delivery in night_data["deliveries"]:
        event = delivery["event"]
        _status, body = service.decide(event)
        bodies[event["seq"]] = body

    transfer = bodies[6]
    assert transfer["decision"] == "HOLD"
    assert transfer["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert transfer["matched_rules"] == ["R-ATO-03"]
    assert transfer["balance_after"] == 65000
    assert transfer["facts"]["f.mins_since_sim_swap"] == 15
    assert transfer["facts"]["counterparty.is_new"] is True
    assert transfer["facts"]["f.out_count_10m"] == 0
    assert transfer["facts"]["f.failed_logins_45m"] == 2


def test_duplicate_delivery_repeats_the_first_answer(night_data: dict) -> None:
    """A duplicate gets exactly the answer the first time gave."""
    service = NightWatchService()
    deliveries = night_data["deliveries"]

    first_status, first_body = service.decide(deliveries[0]["event"])
    again_status, again_body = service.decide(deliveries[0]["event"])

    assert first_status == again_status
    assert first_body == again_body


def test_out_of_order_wave(night_data: dict) -> None:
    """The ooo wave is delivered as seq 4 then seq 3 and both are answered."""
    service = NightWatchService()
    by_seq = {d["event"]["seq"]: d for d in night_data["deliveries"]}

    # Deliver in the order the grader sends them: the wave order is 4, 3.
    wave = next(w for w in night_data["waves"] if w["kind"] == "ooo")
    for seq in [d["event"]["seq"] for d in night_data["deliveries"]]:
        delivery = by_seq[seq]
        status, body = service.decide(delivery["event"])
        assert status == delivery["status"]
