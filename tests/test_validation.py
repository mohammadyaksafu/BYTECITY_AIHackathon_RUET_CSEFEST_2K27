"""Validation and error responses (Problem Statement 8.4)."""

from __future__ import annotations

import copy
import time

import pytest

from nightwatch.service import NightWatchService
from tests.builders import (
    event,
    login,
    make_time,
    session_start,
    transfer,
)


@pytest.fixture
def service() -> NightWatchService:
    service = NightWatchService()
    service.decide(session_start())
    return service


def test_unknown_session(service: NightWatchService) -> None:
    status, body = service.decide(transfer(2, session_id="S-999"))
    assert status == 400
    assert body == {"error": "UNKNOWN_SESSION"}


def test_unknown_type(service: NightWatchService) -> None:
    status, body = service.decide(event(2, "NOT_A_TYPE"))
    assert status == 400
    assert body == {"error": "UNKNOWN_TYPE"}


def test_missing_field(service: NightWatchService) -> None:
    body_event = transfer(2)
    del body_event["amount"]
    status, body = service.decide(body_event)
    assert status == 400
    assert body == {"error": "MISSING_FIELD"}


def test_null_field_is_missing(service: NightWatchService) -> None:
    body_event = transfer(2)
    body_event["amount"] = None
    status, body = service.decide(body_event)
    assert status == 400
    assert body == {"error": "MISSING_FIELD"}


def test_invalid_amount(service: NightWatchService) -> None:
    for amount in (0, -5, 100.5, "100"):
        body_event = transfer(2)
        body_event["amount"] = amount
        status, body = service.decide(body_event)
        assert status == 400, amount
        assert body == {"error": "INVALID_FIELD"}, amount


def test_unknown_rail(service: NightWatchService) -> None:
    body_event = transfer(2)
    body_event["rail"] = "CARRIER_PIGEON"
    status, body = service.decide(body_event)
    assert status == 400
    assert body == {"error": "INVALID_FIELD"}


def test_malformed_timestamp(service: NightWatchService) -> None:
    body_event = transfer(2)
    body_event["ts"] = "10 December 2026"
    status, body = service.decide(body_event)
    assert status == 400
    assert body == {"error": "INVALID_FIELD"}


def test_unknown_account(service: NightWatchService) -> None:
    body_event = transfer(2, account_id="A-999")
    status, body = service.decide(body_event)
    assert status == 400
    assert body == {"error": "UNKNOWN_ACCOUNT"}


def test_unknown_internal_counterparty(service: NightWatchService) -> None:
    body_event = transfer(2, rail="INTERNAL", counterparty_account_id="A-999")
    status, body = service.decide(body_event)
    assert status == 400
    assert body == {"error": "UNKNOWN_ACCOUNT"}


def test_invalid_login_success(service: NightWatchService) -> None:
    body_event = login(2)
    body_event["success"] = "yes"
    status, body = service.decide(body_event)
    assert status == 400
    assert body == {"error": "INVALID_FIELD"}


def test_invalid_counterparty_first_seen(service: NightWatchService) -> None:
    body_event = transfer(2)
    body_event["counterparty"]["first_seen"] = "10/12/2026"
    status, body = service.decide(body_event)
    assert status == 400
    assert body == {"error": "INVALID_FIELD"}


def test_counterparty_first_seen_key_is_required(service: NightWatchService) -> None:
    body_event = transfer(2)
    del body_event["counterparty"]["first_seen"]
    status, body = service.decide(body_event)
    assert status == 400
    assert body == {"error": "MISSING_FIELD"}


def test_invalid_event_changes_no_state(service: NightWatchService) -> None:
    """An invalid event is not stored and does not take its seq's turn."""
    body_event = transfer(2)
    body_event["amount"] = -1
    service.decide(body_event)

    # The same seq may still be delivered validly.
    status, body = service.decide(transfer(2, amount=500, ts=make_time(10)))
    assert status == 200
    assert body["decision"] == "APPROVE"
    assert body["balance_after"] == 79500


def test_duplicate_seq_with_a_different_payload(service: NightWatchService) -> None:
    service.decide(transfer(2, amount=500, ts=make_time(10)))
    status, body = service.decide(transfer(2, amount=900, ts=make_time(10)))
    assert status == 409
    assert body == {"error": "PAYLOAD_MISMATCH"}


def test_duplicate_delivery_repeats_the_answer(service: NightWatchService) -> None:
    first = service.decide(transfer(2, amount=500, ts=make_time(10)))
    again = service.decide(transfer(2, amount=500, ts=make_time(10)))
    assert first == again
    # The money moved only once.
    _status, body = service.decide(transfer(3, amount=1, ts=make_time(11)))
    assert body["balance_after"] == 79499


def test_stale_seq(service: NightWatchService) -> None:
    """An event that arrives after the night moved past its seq."""
    service.decide(transfer(5, amount=500, ts=make_time(10)))
    time.sleep(1.6)
    status, body = service.decide(transfer(3, amount=500, ts=make_time(11)))
    assert status == 409
    assert body == {"error": "STALE_SEQ"}


def test_malformed_json(service: NightWatchService) -> None:
    from nightwatch.service import parse_body
    from nightwatch.night import ApiError

    with pytest.raises(ApiError) as info:
        parse_body(b"{not json")
    assert info.value.status == 400
    assert info.value.code == "MALFORMED_JSON"


def test_json_that_is_not_an_object(service: NightWatchService) -> None:
    status, body = service.decide([1, 2, 3])
    assert status == 400
    assert body == {"error": "MALFORMED_JSON"}


def test_a_422_takes_its_seqs_turn(service: NightWatchService) -> None:
    """A ruleset that cannot be compiled answers 422 but takes the turn."""
    broken = {
        "version": "R-2",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-BAD",
                "priority": 10,
                "enabled": True,
                "text": "If the customer's risk score is above 7, decline it.",
            }
        ],
    }
    status, body = service.decide(
        event(2, "RULES_UPDATE", ts=make_time(5), rules=broken)
    )
    assert status == 422
    assert body == {"error": "COMPILATION_FAILED"}

    # A duplicate of it gets the same 422.
    status, body = service.decide(
        event(2, "RULES_UPDATE", ts=make_time(5), rules=broken)
    )
    assert status == 422
    assert body == {"error": "COMPILATION_FAILED"}

    # The previous ruleset stays in force.
    _status, body = service.decide(transfer(3, amount=500, ts=make_time(10)))
    assert body["decision"] == "APPROVE"


def test_unknown_keyword_reads_as_missing(service: NightWatchService) -> None:
    """A rule that mentions something the table does not define."""
    ruleset = {
        "version": "R-2",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-RISK",
                "priority": 10,
                "enabled": True,
                "text": (
                    "If the customer's risk score is more than 7, "
                    "decline it as card testing, and don't check any further rules."
                ),
            }
        ],
    }
    status, body = service.decide(
        event(2, "RULES_UPDATE", ts=make_time(5), rules=ruleset)
    )
    # It compiles (test kit N06, Rule Language 1.6 item 5): the risk score
    # reads as missing, so the rule never matches.
    assert status == 200
    assert body["decision"] == "ACK"
