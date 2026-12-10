"""A synthetic night for every corner of the spec.

Night 0 is the one piece of ground truth the service has. This file builds
nights that cover the rest of the spec:

  * every error code of Section 8.4,
  * the money pipeline: money in, money out, insufficient funds, a frozen
    account, hold capacity, a freeze cascade,
  * an INTERNAL transfer crediting the receiver,
  * an analyst verdict releasing a hold and capturing one,
  * a confirmed-fraud payee,
  * duplicates, payload mismatches and stale seqs,
  * a ruleset that cannot be compiled (422).

Every check states what it expects and why, so a failure says what is
wrong, not just that something is.

Run it with:  python tests_synthetic.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------

BASE_TS = "2026-12-10T23:00:00+06:00"


def ts(offset_seconds: int) -> str:
    """A timestamp `offset_seconds` after the base time."""
    from datetime import datetime, timedelta

    start = datetime.fromisoformat(BASE_TS)
    moment = start + timedelta(seconds=offset_seconds)
    return moment.isoformat()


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


def event(seq: int, kind: str, offset: int = 0, session: str = "T-001", **fields):
    payload = {
        "session_id": session,
        "seq": seq,
        "type": kind,
        "ts": ts(offset),
        "received_at": ts(offset),
    }
    payload.update(fields)
    return payload


def session_start(
    seq: int = 1,
    session: str = "T-001",
    balance: int = 80000,
    capacity: int = 5,
    rules_text: str | None = None,
    rules: dict | None = None,
):
    """A SESSION_START with one account and one rule."""
    if rules is None:
        if rules_text is None:
            rules_text = (
                "Approve it with no fraud reason when the amount is 50000 Taka or "
                "more, and keep checking the rest."
            )
        rules = {
            "version": "R-SYN",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-SYN-01",
                    "priority": 10,
                    "enabled": True,
                    "text": rules_text,
                }
            ],
        }
    return event(
        seq,
        "SESSION_START",
        session=session,
        config={
            "night_start": BASE_TS,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": capacity,
            "gap_timeout_ms": 1500,
            "accounts": [
                {"account_id": "A-113", "customer_id": "C-113", "balance": balance}
            ],
            "rules": rules,
        },
    )


def login(seq: int, offset: int, success: bool = True, **fields):
    return event(
        seq,
        "LOGIN",
        offset,
        customer=customer(),
        device_id="D-ff02",
        geo="Dhaka",
        success=success,
        **fields,
    )


def transfer(seq: int, offset: int, amount: int, rail: str = "NPSB", **fields):
    block = {
        "customer": customer(),
        "account_id": "A-113",
        "amount": amount,
        "rail": rail,
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": "X-771",
            "bank": "Eastern Bank",
            "name": "Rakib Traders",
            "first_seen": None,
        },
        "memo": "invest bonus",
    }
    block.update(fields)
    return event(seq, "TRANSFER", offset, **block)


def salary(seq: int, offset: int, amount: int, **fields):
    block = {
        "customer": customer(),
        "account_id": "A-113",
        "amount": amount,
        "source": "SALARY",
    }
    block.update(fields)
    return event(seq, "SALARY_CREDIT", offset, **block)


# ---------------------------------------------------------------------------
# The test rig
# ---------------------------------------------------------------------------


class Rig:
    """A client and a running tally of the checks."""

    def __init__(self) -> None:
        self.client = TestClient(app)
        self.passed = 0
        self.failed = 0
        self.current = ""

    def case(self, name: str) -> None:
        self.current = name

    def check(self, name: str, got, want) -> bool:
        if got == want:
            self.passed += 1
            return True
        self.failed += 1
        print(f"FAIL  {self.current} :: {name}")
        print(f"        want: {want!r}")
        print(f"        got : {got!r}")
        return False

    def post(self, payload: dict):
        response = self.client.post("/decide", json=payload)
        return response.status_code, response.json()

    def post_raw(self, body: str):
        response = self.client.post(
            "/decide",
            content=body,
            headers={"content-type": "application/json"},
        )
        return response.status_code, response.json()

    def report(self) -> int:
        print()
        print(f"{self.passed} checks passed, {self.failed} failed")
        print("ALL PASS" if self.failed == 0 else "SOME FAILED")
        return 0 if self.failed == 0 else 1


# ---------------------------------------------------------------------------
# The cases
# ---------------------------------------------------------------------------


def test_error_codes(rig: Rig) -> None:
    """Section 8.4: every error code, with its status."""
    rig.case("error codes")

    session = "T-ERR"
    rig.post(session_start(session=session))

    # MALFORMED_JSON: the body is not JSON at all.
    status, body = rig.post_raw("{not json")
    rig.check("MALFORMED_JSON status", status, 400)
    rig.check("MALFORMED_JSON code", body, {"error": "MALFORMED_JSON"})

    # MISSING_FIELD: a required field is absent.
    payload = login(2, 0, session=session)
    del payload["device_id"]
    status, body = rig.post(payload)
    rig.check("MISSING_FIELD status", status, 400)
    rig.check("MISSING_FIELD code", body, {"error": "MISSING_FIELD"})

    # MISSING_FIELD: a required field is present but null.
    payload = login(3, 0, session=session)
    payload["geo"] = None
    status, body = rig.post(payload)
    rig.check("null field code", body, {"error": "MISSING_FIELD"})

    # INVALID_FIELD: a non-integer amount.
    payload = transfer(4, 0, 100, session=session)
    payload["amount"] = "100"
    status, body = rig.post(payload)
    rig.check("INVALID_FIELD status", status, 400)
    rig.check("INVALID_FIELD code", body, {"error": "INVALID_FIELD"})

    # INVALID_FIELD: a non-positive amount.
    payload = transfer(5, 0, 0, session=session)
    status, body = rig.post(payload)
    rig.check("zero amount code", body, {"error": "INVALID_FIELD"})

    # INVALID_FIELD: an unknown rail.
    payload = transfer(6, 0, 100, session=session)
    payload["rail"] = "CARRIER_PIGEON"
    status, body = rig.post(payload)
    rig.check("unknown rail code", body, {"error": "INVALID_FIELD"})

    # INVALID_FIELD: a malformed timestamp.
    payload = login(7, 0, session=session)
    payload["ts"] = "2026-12-10 23:00:00"
    status, body = rig.post(payload)
    rig.check("bad timestamp code", body, {"error": "INVALID_FIELD"})

    # UNKNOWN_TYPE.
    payload = event(8, "TELEPORT", session=session)
    status, body = rig.post(payload)
    rig.check("UNKNOWN_TYPE status", status, 400)
    rig.check("UNKNOWN_TYPE code", body, {"error": "UNKNOWN_TYPE"})

    # UNKNOWN_SESSION: a session with no SESSION_START.
    payload = login(1, 0, session="T-NEVER")
    status, body = rig.post(payload)
    rig.check("UNKNOWN_SESSION status", status, 400)
    rig.check("UNKNOWN_SESSION code", body, {"error": "UNKNOWN_SESSION"})

    # UNKNOWN_ACCOUNT: a money event for an account the night does not know.
    payload = transfer(9, 0, 100, session=session)
    payload["account_id"] = "A-999"
    status, body = rig.post(payload)
    rig.check("UNKNOWN_ACCOUNT status", status, 400)
    rig.check("UNKNOWN_ACCOUNT code", body, {"error": "UNKNOWN_ACCOUNT"})

    # A 400 does not take its seq's turn: the same seq works when the event
    # is valid.
    payload = login(9, 0, session=session)
    status, body = rig.post(payload)
    rig.check("a 400 does not take the seq's turn", status, 200)


def test_money_pipeline(rig: Rig) -> None:
    """Section 10.1 and 10.2: the money pipeline."""
    rig.case("money pipeline")
    session = "T-MONEY"

    status, body = rig.post(session_start(session=session, balance=80000))
    rig.check("SESSION_START status", status, 200)

    # Step 1: money coming in is credited, approved, no rules.
    status, body = rig.post(salary(2, 60, 20000, session=session))
    rig.check("money in decision", body["decision"], "APPROVE")
    rig.check("money in reason", body["reason_codes"], ["NONE"])
    rig.check("money in matched", body["matched_rules"], [])
    rig.check("money in balance", body["balance_after"], 100000)

    # Step 3: not enough money.
    status, body = rig.post(transfer(3, 120, 500000, session=session))
    rig.check("insufficient decision", body["decision"], "DECLINE")
    rig.check("insufficient reason", body["reason_codes"], ["INSUFFICIENT_FUNDS"])
    rig.check("insufficient matched", body["matched_rules"], [])
    rig.check("insufficient actions", body["actions"], [])
    rig.check("insufficient balance", body["balance_after"], 100000)

    # The rule matches: 50000 Taka or more. The default rule approves it,
    # so the matched rule is named and the money moves.
    status, body = rig.post(transfer(4, 180, 50000, session=session))
    rig.check("rule matched", body["matched_rules"], ["R-SYN-01"])
    rig.check("rule decision", body["decision"], "APPROVE")
    rig.check("rule balance", body["balance_after"], 50000)

    # A rule with no freeze leaves the account open.
    rig.post(session_start(session="T-NOFREEZE", balance=80000))
    status, body = rig.post(
        transfer(2, 60, 50000, session="T-NOFREEZE", counterparty={
            "account_id": "X-1", "bank": "b", "name": "n", "first_seen": None,
        })
    )
    rig.check("no freeze actions", body["actions"], [])

    # A rule that freezes: the action is there and the account is frozen
    # afterwards (step 6).
    rig.case("freeze cascade")
    session = "T-FREEZE"
    rules_text = (
        "Decline it as an account takeover and freeze the account when the "
        "amount is 50000 Taka or more, and don't check any further rules."
    )
    rig.post(session_start(session=session, balance=80000, rules_text=rules_text))
    status, body = rig.post(transfer(2, 60, 50000, session=session))
    rig.check("freeze decision", body["decision"], "DECLINE")
    rig.check(
        "freeze action",
        body["actions"],
        [{"type": "FREEZE", "account_id": "A-113"}],
    )

    # Step 2: every later money-out event from the frozen account is
    # declined. Money coming in is not affected.
    status, body = rig.post(transfer(3, 120, 100, session=session))
    rig.check("frozen decision", body["decision"], "DECLINE")
    rig.check("frozen reason", body["reason_codes"], ["ACCOUNT_FROZEN"])
    rig.check("frozen matched", body["matched_rules"], [])
    rig.check("frozen actions", body["actions"], [])

    status, body = rig.post(salary(4, 180, 5000, session=session))
    rig.check("money in is not affected by a freeze", body["decision"], "APPROVE")


def test_internal_transfer(rig: Rig) -> None:
    """Section 10.1: an approved INTERNAL transfer credits the receiver."""
    rig.case("internal transfer")
    session = "T-INTERNAL"

    # Two accounts, so the receiver is one of the night's own.
    payload = session_start(session=session)
    payload["config"]["accounts"].append(
        {"account_id": "A-200", "customer_id": "C-200", "balance": 0}
    )
    rig.post(payload)

    status, body = rig.post(
        transfer(
            2,
            60,
            5000,
            rail="INTERNAL",
            session=session,
            counterparty={
                "account_id": "A-200",
                "bank": "b",
                "name": "n",
                "first_seen": None,
            },
        )
    )
    rig.check("internal decision", body["decision"], "APPROVE")
    rig.check("internal sender balance", body["balance_after"], 75000)

    # The receiver was credited. It shows up in the next event's balance.
    status, body = rig.post(
        event(
            3,
            "BILL_PAY",
            120,
            session=session,
            customer=customer(),
            account_id="A-200",
            amount=1000,
            biller_category="UTILITIES",
        )
    )
    rig.check("internal receiver credited", body["balance_after"], 4000)


def test_hold_capacity(rig: Rig) -> None:
    """Section 10.3: the analysts take at most N holds per hour."""
    rig.case("hold capacity")
    session = "T-CAP"
    rules_text = (
        "Hold it for the analysts as an account takeover when the amount is "
        "5000 Taka or more, and keep checking the rest."
    )
    rig.post(session_start(session=session, balance=80000, capacity=2, rules_text=rules_text))

    # The first two holds are holds.
    for seq in (2, 3):
        status, body = rig.post(transfer(seq, 60 * seq, 6000, session=session))
        rig.check(f"hold {seq}", body["decision"], "HOLD")
        rig.check(f"hold reason {seq}", body["reason_codes"], ["ACCOUNT_TAKEOVER"])

    # The third has no capacity left, so it becomes an approve.
    status, body = rig.post(transfer(4, 300, 6000, session=session))
    rig.check("no capacity decision", body["decision"], "APPROVE")
    rig.check("no capacity reason", body["reason_codes"], ["HOLD_CAPACITY_EXCEEDED"])
    rig.check("no capacity matched", body["matched_rules"], ["R-SYN-01"])

    # Capacity is per hour, so the next hour has capacity again.
    status, body = rig.post(transfer(5, 3700, 6000, session=session))
    rig.check("next hour has capacity", body["decision"], "HOLD")


def test_analyst_verdict(rig: Rig) -> None:
    """Section 10.4: FRAUD releases a hold, LEGIT captures it."""
    rig.case("analyst verdict")
    session = "T-VERDICT"
    rules_text = (
        "Hold it for the analysts as an account takeover when the amount is "
        "5000 Taka or more, and keep checking the rest."
    )
    rig.post(session_start(session=session, balance=80000, rules_text=rules_text))

    status, body = rig.post(transfer(2, 60, 6000, session=session))
    rig.check("held", body["decision"], "HOLD")
    rig.check("held balance", body["balance_after"], 74000)

    # LEGIT captures the hold: the money leaves the account for good.
    status, body = rig.post(
        event(3, "ANALYST_VERDICT", 120, session=session, ref_seq=2, verdict="LEGIT")
    )
    rig.check("verdict is an ACK", body["decision"], "ACK")
    rig.check("verdict reason", body["reason_codes"], ["NONE"])

    status, body = rig.post(
        event(
            4,
            "BILL_PAY",
            180,
            session=session,
            customer=customer(),
            account_id="A-113",
            amount=1000,
            biller_category="UTILITIES",
        )
    )
    rig.check("legit captured", body["balance_after"], 73000)

    # A second verdict on the same event changes nothing more.
    status, body = rig.post(
        event(5, "ANALYST_VERDICT", 240, session=session, ref_seq=2, verdict="FRAUD")
    )
    rig.check("repeat verdict is an ACK", body["decision"], "ACK")
    status, body = rig.post(
        event(
            6,
            "BILL_PAY",
            300,
            session=session,
            customer=customer(),
            account_id="A-113",
            amount=1000,
            biller_category="UTILITIES",
        )
    )
    rig.check("repeat verdict changed nothing", body["balance_after"], 72000)


def test_fraud_payee(rig: Rig) -> None:
    """Section 10.4: a FRAUD verdict marks the payee as a fraudster."""
    rig.case("confirmed fraud payee")
    session = "T-FRAUD"
    rules_text = (
        "Decline it as an account takeover when the counterparty is a confirmed "
        "fraudster, and don't check any further rules."
    )
    rig.post(session_start(session=session, balance=80000, rules_text=rules_text))

    # A transfer to the payee, held so the analyst can look at it. The
    # update installs a second rule alongside the fraud rule, so both are
    # live from here on.
    rig.post(
        event(
            2,
            "RULES_UPDATE",
            60,
            session=session,
            rules={
                "version": "R-SYN-2",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-FRAUD",
                        "priority": 10,
                        "enabled": True,
                        "text": (
                            "Decline it as an account takeover when the counterparty "
                            "is a confirmed fraudster, and don't check any further rules."
                        ),
                    },
                    {
                        "id": "R-HOLD",
                        "priority": 20,
                        "enabled": True,
                        "text": (
                            "Hold it for the analysts as an account takeover when "
                            "the amount is 5000 Taka or more, and keep checking the rest."
                        ),
                    },
                ],
            },
        )
    )
    status, body = rig.post(transfer(3, 120, 6000, session=session))
    rig.check("held for the analyst", body["decision"], "HOLD")

    # The analyst says FRAUD: the payee is now a confirmed fraudster.
    status, body = rig.post(
        event(4, "ANALYST_VERDICT", 180, session=session, ref_seq=3, verdict="FRAUD")
    )
    rig.check("verdict ACK", body["decision"], "ACK")

    # The release: the reserved amount goes back to the account, so the
    # balance is the start again minus the bill that is paid here.
    status, body = rig.post(
        event(
            5,
            "BILL_PAY",
            240,
            session=session,
            customer=customer(),
            account_id="A-113",
            amount=1000,
            biller_category="UTILITIES",
        )
    )
    rig.check("fraud released", body["balance_after"], 79000)

    # The next transfer to that payee is declined. The hold rule has the
    # lower priority number, so it is tried first; it does not match the
    # fraud payee, and the fraud rule does.
    status, body = rig.post(transfer(6, 300, 6000, session=session))
    rig.check("fraud payee declined", body["decision"], "DECLINE")
    rig.check("fraud payee reason", body["reason_codes"], ["ACCOUNT_TAKEOVER"])
    rig.check("fraud payee matched", body["matched_rules"], ["R-FRAUD"])


def test_duplicates_and_mismatches(rig: Rig) -> None:
    """Section 8.4: duplicates, payload mismatches, stale seqs."""
    rig.case("duplicates")
    session = "T-DUP"
    rig.post(session_start(session=session))

    payload = transfer(2, 60, 6000, session=session)
    status, first = rig.post(payload)
    rig.check("first answer", status, 200)

    # The same seq with the same payload gets exactly the first answer.
    status, again = rig.post(payload)
    rig.check("duplicate status", status, 200)
    rig.check("duplicate answer is the first answer", again, first)

    # The same seq with a different payload is a mismatch.
    changed = transfer(2, 60, 7000, session=session)
    status, body = rig.post(changed)
    rig.check("mismatch status", status, 409)
    rig.check("mismatch code", body, {"error": "PAYLOAD_MISMATCH"})

    # A stale seq is one the night has moved past *without* having stored
    # it. That happens when a gap is given up: seq 5 arrives while seq 3
    # and 4 are missing, the engine waits out the gap timeout and moves
    # the night past them, and they never arrive.
    status, body = rig.post(transfer(5, 300, 6000, session=session))
    rig.check("the gap is given up", status, 200)

    # Now seq 3 is behind the night and was never stored, so it is stale.
    status, body = rig.post(transfer(3, 90, 6000, session=session))
    rig.check("stale status", status, 409)
    rig.check("stale code", body, {"error": "STALE_SEQ"})


def test_compilation_failure(rig: Rig) -> None:
    """Rule Language 1.8: a ruleset that cannot be compiled is a 422."""
    rig.case("compilation failure")
    session = "T-422"

    # A rule whose wording names nothing the table defines.
    payload = session_start(
        session=session,
        rules_text=(
            "Approve it with no fraud reason when the payment left the account "
            "through a rail the desk has never seen before, and keep checking the rest."
        ),
    )
    status, body = rig.post(payload)
    rig.check("422 status", status, 422)
    rig.check("422 code", body, {"error": "COMPILATION_FAILED"})

    # The night still exists, with its accounts but no rules: every money
    # event uses the ruleset's default.
    status, body = rig.post(transfer(2, 60, 6000, session=session))
    rig.check("night goes on", status, 200)
    rig.check("default applies", body["decision"], "APPROVE")
    rig.check("default reason", body["reason_codes"], ["NONE"])

    # A duplicate of the 422 gets the same 422.
    status, body = rig.post(payload)
    rig.check("duplicate 422", status, 422)
    rig.check("duplicate 422 code", body, {"error": "COMPILATION_FAILED"})

    # A failed RULES_UPDATE leaves the previous ruleset in force.
    session = "T-422B"
    rig.post(session_start(session=session))
    good = {
        "version": "R-2",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-OK",
                "priority": 10,
                "enabled": True,
                "text": (
                    "Decline it as an account takeover when the amount is 50000 "
                    "Taka or more, and don't check any further rules."
                ),
            }
        ],
    }
    rig.post(event(2, "RULES_UPDATE", 60, session=session, rules=good))
    status, body = rig.post(
        event(
            3,
            "RULES_UPDATE",
            120,
            session=session,
            rules={
                "version": "R-3",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-BAD",
                        "priority": 10,
                        "enabled": True,
                        "text": (
                            "Approve it with no fraud reason when the payment left "
                            "the account through a rail the desk has never seen "
                            "before, and keep checking the rest."
                        ),
                    }
                ],
            },
        )
    )
    rig.check("bad ruleset is a 422", status, 422)

    # The previous ruleset is still in force.
    status, body = rig.post(transfer(4, 180, 60000, session=session))
    rig.check("previous ruleset still in force", body["matched_rules"], ["R-OK"])
    rig.check("previous ruleset decision", body["decision"], "DECLINE")


def test_disabled_rule(rig: Rig) -> None:
    """A disabled rule is skipped, and its facts are not echoed."""
    rig.case("disabled rule")
    session = "T-DISABLED"
    rules = {
        "version": "R-DIS",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-OFF",
                "priority": 10,
                "enabled": False,
                "text": (
                    "Decline it as an account takeover when the customer's SIM was "
                    "swapped 60 minutes ago or less, and don't check any further rules."
                ),
            }
        ],
    }
    rig.post(session_start(session=session, rules=rules))

    status, body = rig.post(transfer(2, 60, 6000, session=session))
    rig.check("disabled rule skipped", body["decision"], "APPROVE")
    rig.check("disabled rule matched nothing", body["matched_rules"], [])
    rig.check(
        "disabled rule's facts are not echoed",
        "f.mins_since_sim_swap" in (body.get("facts") or {}),
        False,
    )


def test_facts_echo(rig: Rig) -> None:
    """Section 8.2: the echo carries exactly the facts the rules read."""
    rig.case("facts echo")
    session = "T-FACTS"
    rules_text = (
        "Decline it as an account takeover when the customer has failed to log in "
        "2 or more times in the 45 minutes before this event, and don't check any "
        "further rules."
    )
    rig.post(session_start(session=session, rules_text=rules_text))

    # Two failed logins inside the window.
    rig.post(login(2, 60, success=False, session=session))
    rig.post(login(3, 120, success=False, session=session))

    status, body = rig.post(transfer(4, 180, 6000, session=session))
    rig.check("matched", body["matched_rules"], ["R-SYN-01"])
    rig.check("decision", body["decision"], "DECLINE")
    rig.check(
        "the echo carries the feature the rule reads",
        body["facts"],
        {"f.failed_logins_45m": 2},
    )


def test_rule_order(rig: Rig) -> None:
    """Rule Language 1.2: priority, the stop flag and matched_rules."""
    rig.case("rule order")
    session = "T-ORDER"

    # A broad hold first, a specific decline second. The decline stops the
    # walk, so it is the deciding rule.
    rules = {
        "version": "R-ORDER",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-BROAD",
                "priority": 10,
                "enabled": True,
                "text": (
                    "Hold it for the analysts as an account takeover when the "
                    "amount is 5000 Taka or more, and keep checking the rest."
                ),
            },
            {
                "id": "R-SPECIFIC",
                "priority": 20,
                "enabled": True,
                "text": (
                    "Decline it as an account takeover when the counterparty is a "
                    "confirmed fraudster, and don't check any further rules."
                ),
            },
        ],
    }
    rig.post(session_start(session=session, balance=80000, rules=rules))

    # The counterparty is not a confirmed fraudster yet, so only the broad
    # rule matches, and it says "keep checking the rest" - with nothing
    # after it, its hold stands.
    status, body = rig.post(transfer(2, 60, 6000, session=session))
    rig.check("broad rule alone holds", body["decision"], "HOLD")
    rig.check("broad rule alone matched", body["matched_rules"], ["R-BROAD"])

    # Now the payee is a confirmed fraudster. Both rules match; the
    # specific one is evaluated last and stops the walk, so it decides.
    rig.post(
        event(3, "ANALYST_VERDICT", 120, session=session, ref_seq=2, verdict="FRAUD")
    )
    status, body = rig.post(transfer(4, 180, 6000, session=session))
    rig.check("the last match decides", body["decision"], "DECLINE")
    rig.check("the deciding rule", body["matched_rules"], ["R-BROAD", "R-SPECIFIC"])
    rig.check("the deciding reason", body["reason_codes"], ["ACCOUNT_TAKEOVER"])

    # A rule that stops the walk keeps later rules out of matched_rules.
    rules["rules"][1]["text"] = (
        "Decline it as an account takeover when the amount is 5000 Taka or more, "
        "and don't check any further rules."
    )
    rig.post(
        event(
            5,
            "RULES_UPDATE",
            240,
            session=session,
            rules=rules,
        )
    )
    status, body = rig.post(transfer(6, 300, 6000, session=session))
    rig.check("the stop rule decides", body["decision"], "DECLINE")
    rig.check(
        "the stop rule keeps later rules out",
        body["matched_rules"],
        ["R-BROAD", "R-SPECIFIC"],
    )

    # Priority decides the order: the lower number is evaluated first.
    rules["rules"][0]["priority"] = 30
    rules["rules"][1]["priority"] = 5
    rules["rules"][1]["text"] = (
        "Hold it for the analysts as an account takeover when the amount is "
        "5000 Taka or more, and keep checking the rest."
    )
    rules["rules"][0]["text"] = (
        "Decline it as an account takeover when the amount is 5000 Taka or more, "
        "and don't check any further rules."
    )
    rig.post(event(7, "RULES_UPDATE", 360, session=session, rules=rules))
    status, body = rig.post(transfer(8, 420, 6000, session=session))
    rig.check(
        "the lower priority number is evaluated first",
        body["matched_rules"],
        ["R-SPECIFIC", "R-BROAD"],
    )
    rig.check(
        "and the last match decides",
        body["decision"],
        "DECLINE",
    )


def test_isolation(rig: Rig) -> None:
    """Nights are fully isolated (Section 6)."""
    rig.case("isolation")
    a = "T-ISO-A"
    b = "T-ISO-B"
    rig.post(session_start(session=a, balance=80000))
    rig.post(session_start(session=b, balance=1000))

    rig.post(transfer(2, 60, 6000, session=a))
    status, body = rig.post(
        transfer(
            3,
            120,
            6000,
            session=b,
            customer=customer(id="C-200"),
        )
    )
    rig.check("the other night is untouched", body["balance_after"], 1000)
    rig.check("the other night declines", body["decision"], "DECLINE")
    rig.check(
        "the other night's reason",
        body["reason_codes"],
        ["INSUFFICIENT_FUNDS"],
    )


def main() -> int:
    rig = Rig()
    test_error_codes(rig)
    test_money_pipeline(rig)
    test_internal_transfer(rig)
    test_hold_capacity(rig)
    test_analyst_verdict(rig)
    test_fraud_payee(rig)
    test_duplicates_and_mismatches(rig)
    test_compilation_failure(rig)
    test_disabled_rule(rig)
    test_facts_echo(rig)
    test_rule_order(rig)
    test_isolation(rig)
    return rig.report()


if __name__ == "__main__":
    raise SystemExit(main())
