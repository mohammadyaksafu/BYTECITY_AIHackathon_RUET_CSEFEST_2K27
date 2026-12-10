"""Validate an incoming event (Problem Statement 7 and 8.4).

Every invalid test event has exactly one problem, so the checks run in a
fixed order and the first failure decides the answer.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from .keywords import EVENT_TYPES
from .night import ApiError

# Fields every event carries, and the ones each type adds.
_ENVELOPE_FIELDS = ("session_id", "seq", "type", "ts", "received_at")

_TYPE_FIELDS: dict[str, tuple[str, ...]] = {
    "LOGIN": ("customer", "device_id", "geo", "success"),
    "DEVICE_CHANGE": ("customer", "old_device_id", "new_device_id"),
    "SIM_SWAP": ("customer",),
    "PASSWORD_RESET": ("customer", "device_id", "method"),
    "BENEFICIARY_ADD": ("customer", "beneficiary"),
    "TRANSFER": (
        "customer", "account_id", "amount", "rail", "device_id", "geo",
        "counterparty",
    ),
    "MFS_CASHOUT": ("customer", "account_id", "amount", "agent_id", "geo"),
    "CARD_TXN": (
        "customer", "account_id", "amount", "card_id", "merchant", "entry_mode",
    ),
    "BILL_PAY": ("customer", "account_id", "amount", "biller_category"),
    "SALARY_CREDIT": ("customer", "account_id", "amount", "source"),
    "REMITTANCE_IN": ("customer", "account_id", "amount", "source_country"),
    "ANALYST_VERDICT": ("ref_seq", "verdict"),
    "RULES_UPDATE": ("rules",),
    "SESSION_START": ("config",),
    "SESSION_END": (),
}

_RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
_ENTRY_MODES = {"ONLINE", "POS"}
_VERDICTS = {"FRAUD", "LEGIT"}
_SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
_AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}


def validate(event: Any) -> dict:
    """Check an event and return it, or raise ApiError."""
    if not isinstance(event, dict):
        raise ApiError(400, "MALFORMED_JSON")

    # The envelope.
    for field in _ENVELOPE_FIELDS:
        if field not in event or event[field] is None:
            raise ApiError(400, "MISSING_FIELD")

    if not isinstance(event["session_id"], str) or not event["session_id"]:
        raise ApiError(400, "INVALID_FIELD")
    seq = event["seq"]
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        raise ApiError(400, "INVALID_FIELD")
    if not isinstance(event["type"], str):
        raise ApiError(400, "INVALID_FIELD")

    for field in ("ts", "received_at"):
        _check_timestamp(event[field], field)

    event_type = event["type"]
    if event_type not in EVENT_TYPES:
        raise ApiError(400, "UNKNOWN_TYPE")

    # The fields of the type.
    for field in _TYPE_FIELDS[event_type]:
        if field not in event or event[field] is None:
            raise ApiError(400, "MISSING_FIELD")

    # The customer block, where the type has one. The control events and the
    # analyst verdict carry no customer block.
    if event_type not in (
        "SESSION_START", "RULES_UPDATE", "SESSION_END", "ANALYST_VERDICT",
    ):
        _check_customer(event.get("customer"))
    _check_type_specific(event, event_type)
    if event_type == "SESSION_START":
        _check_config(event.get("config"))
    if event_type == "RULES_UPDATE":
        _check_rules(event.get("rules"))

    return event


_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")


def _check_timestamp(value: Any, field: str) -> None:
    # ISO 8601 with a 'T' and an explicit offset, e.g. 2026-12-10T22:01:00+06:00.
    if not isinstance(value, str) or not _TS_RE.fullmatch(value):
        raise ApiError(400, "INVALID_FIELD")
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ApiError(400, "INVALID_FIELD") from None


def _check_customer(customer: Any) -> None:
    if not isinstance(customer, dict):
        raise ApiError(400, "MISSING_FIELD")
    if "id" not in customer or customer["id"] is None:
        raise ApiError(400, "MISSING_FIELD")
    if not isinstance(customer["id"], str):
        raise ApiError(400, "INVALID_FIELD")
    for field in (
        "segment", "age_band", "account_age_days", "last_active_days",
        "avg_monthly_out", "home_geo",
    ):
        if field not in customer or customer[field] is None:
            raise ApiError(400, "MISSING_FIELD")
    if customer["segment"] not in _SEGMENTS:
        raise ApiError(400, "INVALID_FIELD")
    if customer["age_band"] not in _AGE_BANDS:
        raise ApiError(400, "INVALID_FIELD")
    for field in ("account_age_days", "last_active_days", "avg_monthly_out"):
        value = customer[field]
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ApiError(400, "INVALID_FIELD")
    if not isinstance(customer["home_geo"], str):
        raise ApiError(400, "INVALID_FIELD")


def _check_amount(value: Any) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ApiError(400, "INVALID_FIELD")


def _check_type_specific(event: dict, event_type: str) -> None:
    if event_type in (
        "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT",
        "REMITTANCE_IN",
    ):
        _check_amount(event["amount"])
        if not isinstance(event["account_id"], str) or not event["account_id"]:
            raise ApiError(400, "INVALID_FIELD")

    if event_type == "TRANSFER":
        if event["rail"] not in _RAILS:
            raise ApiError(400, "INVALID_FIELD")
        if not isinstance(event["device_id"], str):
            raise ApiError(400, "INVALID_FIELD")
        if not isinstance(event["geo"], str):
            raise ApiError(400, "INVALID_FIELD")
        counterparty = event["counterparty"]
        if not isinstance(counterparty, dict):
            raise ApiError(400, "MISSING_FIELD")
        for field in ("account_id", "bank", "name"):
            if field not in counterparty or counterparty[field] is None:
                raise ApiError(400, "MISSING_FIELD")
            if not isinstance(counterparty[field], str):
                raise ApiError(400, "INVALID_FIELD")
        # "The key itself is required", even when its value is null.
        if "first_seen" not in counterparty:
            raise ApiError(400, "MISSING_FIELD")
        first_seen = counterparty["first_seen"]
        if first_seen is not None:
            if not isinstance(first_seen, str):
                raise ApiError(400, "INVALID_FIELD")
            try:
                datetime.strptime(first_seen, "%Y-%m-%d")
            except ValueError:
                raise ApiError(400, "INVALID_FIELD") from None
        if event.get("memo") is not None and not isinstance(event["memo"], str):
            raise ApiError(400, "INVALID_FIELD")

    if event_type == "MFS_CASHOUT":
        if not isinstance(event["agent_id"], str):
            raise ApiError(400, "INVALID_FIELD")
        if not isinstance(event["geo"], str):
            raise ApiError(400, "INVALID_FIELD")

    if event_type == "CARD_TXN":
        if not isinstance(event["card_id"], str):
            raise ApiError(400, "INVALID_FIELD")
        if event["entry_mode"] not in _ENTRY_MODES:
            raise ApiError(400, "INVALID_FIELD")
        merchant = event["merchant"]
        if not isinstance(merchant, dict):
            raise ApiError(400, "MISSING_FIELD")
        for field in ("id", "category", "country"):
            if field not in merchant or merchant[field] is None:
                raise ApiError(400, "MISSING_FIELD")
            if not isinstance(merchant[field], str):
                raise ApiError(400, "INVALID_FIELD")

    if event_type == "BILL_PAY":
        if not isinstance(event["biller_category"], str):
            raise ApiError(400, "INVALID_FIELD")

    if event_type == "SALARY_CREDIT":
        if not isinstance(event["source"], str):
            raise ApiError(400, "INVALID_FIELD")

    if event_type == "REMITTANCE_IN":
        if not isinstance(event["source_country"], str):
            raise ApiError(400, "INVALID_FIELD")

    if event_type == "LOGIN":
        if not isinstance(event["device_id"], str):
            raise ApiError(400, "INVALID_FIELD")
        if not isinstance(event["geo"], str):
            raise ApiError(400, "INVALID_FIELD")
        if not isinstance(event["success"], bool):
            raise ApiError(400, "INVALID_FIELD")

    if event_type == "DEVICE_CHANGE":
        for field in ("old_device_id", "new_device_id"):
            if not isinstance(event[field], str):
                raise ApiError(400, "INVALID_FIELD")

    if event_type == "PASSWORD_RESET":
        for field in ("device_id", "method"):
            if not isinstance(event[field], str):
                raise ApiError(400, "INVALID_FIELD")

    if event_type == "BENEFICIARY_ADD":
        beneficiary = event["beneficiary"]
        if not isinstance(beneficiary, dict):
            raise ApiError(400, "MISSING_FIELD")
        for field in ("account_id", "bank", "name"):
            if field not in beneficiary or beneficiary[field] is None:
                raise ApiError(400, "MISSING_FIELD")
            if not isinstance(beneficiary[field], str):
                raise ApiError(400, "INVALID_FIELD")

    if event_type == "ANALYST_VERDICT":
        ref_seq = event["ref_seq"]
        if not isinstance(ref_seq, int) or isinstance(ref_seq, bool) or ref_seq < 1:
            raise ApiError(400, "INVALID_FIELD")
        if event["verdict"] not in _VERDICTS:
            raise ApiError(400, "INVALID_FIELD")


def _check_config(config: Any) -> None:
    if not isinstance(config, dict):
        raise ApiError(400, "MISSING_FIELD")
    for field in ("night_start", "night_end", "accounts"):
        if field not in config or config[field] is None:
            raise ApiError(400, "MISSING_FIELD")
    _check_timestamp(config["night_start"], "night_start")
    _check_timestamp(config["night_end"], "night_end")
    if not isinstance(config["accounts"], list):
        raise ApiError(400, "INVALID_FIELD")
    for account in config["accounts"]:
        if not isinstance(account, dict):
            raise ApiError(400, "INVALID_FIELD")
        for field in ("account_id", "customer_id", "balance"):
            if field not in account or account[field] is None:
                raise ApiError(400, "MISSING_FIELD")
        if not isinstance(account["account_id"], str):
            raise ApiError(400, "INVALID_FIELD")
        balance = account["balance"]
        if not isinstance(balance, int) or isinstance(balance, bool) or balance < 0:
            raise ApiError(400, "INVALID_FIELD")
    if "hold_capacity_per_hour" in config and config["hold_capacity_per_hour"] is not None:
        capacity = config["hold_capacity_per_hour"]
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 0:
            raise ApiError(400, "INVALID_FIELD")


def _check_rules(rules: Any) -> None:
    """The ruleset itself is never validated (Rule Language 1.1)."""
    if not isinstance(rules, dict):
        raise ApiError(400, "MISSING_FIELD")
