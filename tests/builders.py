"""Helpers to build test events."""

from __future__ import annotations

import copy
from typing import Any

BASE_TIME = "2026-12-10T22:00:00+06:00"


def make_time(minutes: int = 0, hour: int = 22) -> str:
    """A timestamp the given number of minutes after the given hour."""
    total = hour * 60 + minutes
    day = 10 + total // (24 * 60)
    total = total % (24 * 60)
    return f"2026-12-{day:02d}T{total // 60:02d}:{total % 60:02d}:00+06:00"


CUSTOMER = {
    "id": "C-1",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 1460,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
}


def session_start(
    session_id: str = "S-1",
    rules_text: str = "Approve it with no fraud reason, and keep checking the rest.",
    balances: dict[str, int] | None = None,
    capacity: int = 5,
) -> dict:
    accounts = []
    for account_id, balance in (balances or {"A-1": 80000}).items():
        accounts.append(
            {"account_id": account_id, "customer_id": "C-1", "balance": balance}
        )
    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": BASE_TIME,
        "received_at": BASE_TIME,
        "config": {
            "night_start": BASE_TIME,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": capacity,
            "gap_timeout_ms": 1500,
            "accounts": accounts,
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-1",
                        "priority": 10,
                        "enabled": True,
                        "text": rules_text,
                    }
                ],
            },
        },
    }


def event(
    seq: int,
    event_type: str,
    ts: str = BASE_TIME,
    session_id: str = "S-1",
    **fields: Any,
) -> dict:
    body: dict[str, Any] = {
        "session_id": session_id,
        "seq": seq,
        "type": event_type,
        "ts": ts,
        "received_at": ts,
    }
    body.update(fields)
    return body


def transfer(
    seq: int,
    amount: int = 1000,
    ts: str = BASE_TIME,
    account_id: str = "A-1",
    counterparty_account_id: str = "X-1",
    first_seen: str | None = None,
    rail: str = "NPSB",
    memo: str | None = None,
    session_id: str = "S-1",
) -> dict:
    body: dict[str, Any] = {
        "customer": copy.deepcopy(CUSTOMER),
        "account_id": account_id,
        "amount": amount,
        "rail": rail,
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": counterparty_account_id,
            "bank": "Other Bank",
            "name": "Some Payee",
            "first_seen": first_seen,
        },
    }
    if memo is not None:
        body["memo"] = memo
    return event(seq, "TRANSFER", ts=ts, session_id=session_id, **body)


def login(
    seq: int,
    success: bool = False,
    ts: str = BASE_TIME,
    device_id: str = "D-1",
    geo: str = "Dhaka",
    session_id: str = "S-1",
) -> dict:
    return event(
        seq,
        "LOGIN",
        ts=ts,
        session_id=session_id,
        customer=copy.deepcopy(CUSTOMER),
        device_id=device_id,
        geo=geo,
        success=success,
    )


def sim_swap(seq: int, ts: str = BASE_TIME, session_id: str = "S-1") -> dict:
    return event(
        seq,
        "SIM_SWAP",
        ts=ts,
        session_id=session_id,
        customer=copy.deepcopy(CUSTOMER),
    )


def analyst_verdict(
    seq: int,
    ref_seq: int,
    verdict: str,
    ts: str = BASE_TIME,
    session_id: str = "S-1",
) -> dict:
    return event(
        seq,
        "ANALYST_VERDICT",
        ts=ts,
        session_id=session_id,
        ref_seq=ref_seq,
        verdict=verdict,
    )


def salary_credit(
    seq: int,
    amount: int = 5000,
    ts: str = BASE_TIME,
    account_id: str = "A-1",
    session_id: str = "S-1",
) -> dict:
    return event(
        seq,
        "SALARY_CREDIT",
        ts=ts,
        session_id=session_id,
        customer=copy.deepcopy(CUSTOMER),
        account_id=account_id,
        amount=amount,
        source="Acme Ltd",
    )


def session_end(seq: int = 99, ts: str = BASE_TIME, session_id: str = "S-1") -> dict:
    return event(seq, "SESSION_END", ts=ts, session_id=session_id)
