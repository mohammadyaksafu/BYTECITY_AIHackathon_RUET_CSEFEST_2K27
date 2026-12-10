"""Request validation.

Problem Statement 8.4 fixes both the status and the code for every rejected
event. The order of the checks matters, because each invalid test event has
exactly one problem - but the general order is still:

    MALFORMED_JSON -> MISSING_FIELD -> INVALID_FIELD -> UNKNOWN_TYPE
    -> UNKNOWN_SESSION -> UNKNOWN_ACCOUNT

A 400 changes no state, is not stored, and does not take its seq's turn.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .keywords import (
    AGE_BANDS,
    ENTRY_MODES,
    EVENT_TYPES,
    RAILS,
    SEGMENTS,
    VERDICTS,
)
from .timeutil import parse_timestamp


class ValidationError(Exception):
    """A rejected event. `code` is the error code from Section 8.4."""

    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass
class ValidatedEvent:
    """A validated event, with the envelope fields pulled out."""

    payload: dict[str, Any]
    session_id: str
    seq: int
    type: str
    ts: Any  # datetime

    @property
    def is_money_out(self) -> bool:
        from .keywords import MONEY_OUT_TYPES

        return self.type in MONEY_OUT_TYPES

    @property
    def is_money_in(self) -> bool:
        from .keywords import MONEY_IN_TYPES

        return self.type in MONEY_IN_TYPES


# ---------------------------------------------------------------------------
# Envelope
# ---------------------------------------------------------------------------

_ENVELOPE_REQUIRED = ("session_id", "seq", "type", "ts", "received_at")


def validate_envelope(payload: Any) -> ValidatedEvent:
    """Validate the envelope and the fields of the event's type.

    Raises ValidationError with the right code.
    """
    if not isinstance(payload, dict):
        raise ValidationError("MALFORMED_JSON")

    # --- required envelope fields -----------------------------------------
    for field_name in _ENVELOPE_REQUIRED:
        if field_name not in payload or payload[field_name] is None:
            raise ValidationError("MISSING_FIELD")

    session_id = payload["session_id"]
    seq = payload["seq"]
    event_type = payload["type"]
    ts = payload["ts"]
    received_at = payload["received_at"]

    if not isinstance(session_id, str) or not session_id:
        raise ValidationError("INVALID_FIELD")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        raise ValidationError("INVALID_FIELD")
    if not isinstance(event_type, str):
        raise ValidationError("INVALID_FIELD")

    ts_dt = parse_timestamp(ts)
    if ts_dt is None:
        raise ValidationError("INVALID_FIELD")
    if parse_timestamp(received_at) is None:
        raise ValidationError("INVALID_FIELD")

    # --- known type --------------------------------------------------------
    # Checked after the envelope's own fields are well-formed, but before the
    # per-type field checks (the type decides which fields are required).
    if event_type not in EVENT_TYPES:
        raise ValidationError("UNKNOWN_TYPE")

    validator = _TYPE_VALIDATORS.get(event_type)
    if validator is not None:
        validator(payload)

    return ValidatedEvent(
        payload=payload,
        session_id=session_id,
        seq=seq,
        type=event_type,
        ts=ts_dt,
    )


# ---------------------------------------------------------------------------
# Field helpers
# ---------------------------------------------------------------------------


def _require(payload: dict[str, Any], name: str) -> Any:
    """A required field: absent or null is MISSING_FIELD."""
    if name not in payload or payload[name] is None:
        raise ValidationError("MISSING_FIELD")
    return payload[name]


def _require_str(payload: dict[str, Any], name: str) -> str:
    value = _require(payload, name)
    if not isinstance(value, str):
        raise ValidationError("INVALID_FIELD")
    return value


def _require_int(payload: dict[str, Any], name: str) -> int:
    value = _require(payload, name)
    # bool is a subclass of int in Python, but not in JSON semantics.
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValidationError("INVALID_FIELD")
    return value


def _require_positive_amount(payload: dict[str, Any]) -> int:
    amount = _require_int(payload, "amount")
    if amount <= 0:
        raise ValidationError("INVALID_FIELD")
    return amount


def _require_bool(payload: dict[str, Any], name: str) -> bool:
    value = _require(payload, name)
    if not isinstance(value, bool):
        raise ValidationError("INVALID_FIELD")
    return value


def _require_enum(payload: dict[str, Any], name: str, allowed: frozenset[str]) -> str:
    value = _require(payload, name)
    if not isinstance(value, str) or value not in allowed:
        raise ValidationError("INVALID_FIELD")
    return value


def _require_block(payload: dict[str, Any], name: str) -> dict[str, Any]:
    value = _require(payload, name)
    if not isinstance(value, dict):
        raise ValidationError("INVALID_FIELD")
    return value


# ---------------------------------------------------------------------------
# Per-type validators
# ---------------------------------------------------------------------------


def _validate_customer(payload: dict[str, Any]) -> None:
    customer = _require_block(payload, "customer")
    _require_str(customer, "id")
    _require_enum(customer, "segment", SEGMENTS)
    _require_enum(customer, "age_band", AGE_BANDS)
    _require_int(customer, "account_age_days")
    _require_int(customer, "last_active_days")
    # avg_monthly_out can be 0 (Problem Statement 7.5).
    avg = _require_int(customer, "avg_monthly_out")
    if avg < 0:
        raise ValidationError("INVALID_FIELD")
    _require_str(customer, "home_geo")


def _validate_account_id(payload: dict[str, Any]) -> str:
    return _require_str(payload, "account_id")


def _validate_counterparty(payload: dict[str, Any]) -> dict[str, Any]:
    counterparty = _require_block(payload, "counterparty")
    _require_str(counterparty, "account_id")
    _require_str(counterparty, "bank")
    _require_str(counterparty, "name")
    # first_seen is required as a key, but its value may be null.
    if "first_seen" not in counterparty:
        raise ValidationError("MISSING_FIELD")
    first_seen = counterparty["first_seen"]
    if first_seen is not None and not isinstance(first_seen, str):
        raise ValidationError("INVALID_FIELD")
    return counterparty


def _validate_beneficiary(payload: dict[str, Any]) -> None:
    beneficiary = _require_block(payload, "beneficiary")
    _require_str(beneficiary, "account_id")
    _require_str(beneficiary, "bank")
    _require_str(beneficiary, "name")


def _validate_merchant(payload: dict[str, Any]) -> None:
    merchant = _require_block(payload, "merchant")
    _require_str(merchant, "id")
    _require_str(merchant, "category")
    _require_str(merchant, "country")


def _v_session_start(payload: dict[str, Any]) -> None:
    config = _require_block(payload, "config")
    _require(config, "night_start")
    _require(config, "night_end")
    if parse_timestamp(config["night_start"]) is None:
        raise ValidationError("INVALID_FIELD")
    if parse_timestamp(config["night_end"]) is None:
        raise ValidationError("INVALID_FIELD")
    hold_capacity = _require_int(config, "hold_capacity_per_hour")
    if hold_capacity < 0:
        raise ValidationError("INVALID_FIELD")
    _require_int(config, "gap_timeout_ms")
    accounts = _require(config, "accounts")
    if not isinstance(accounts, list):
        raise ValidationError("INVALID_FIELD")
    for account in accounts:
        if not isinstance(account, dict):
            raise ValidationError("INVALID_FIELD")
        _require_str(account, "account_id")
        _require_str(account, "customer_id")
        balance = _require_int(account, "balance")
        if balance < 0:
            raise ValidationError("INVALID_FIELD")


def _v_session_end(payload: dict[str, Any]) -> None:
    return None


def _v_login(payload: dict[str, Any]) -> None:
    _validate_customer(payload)
    _require_str(payload, "device_id")
    _require_str(payload, "geo")
    _require_bool(payload, "success")


def _v_sim_swap(payload: dict[str, Any]) -> None:
    _validate_customer(payload)


def _v_device_change(payload: dict[str, Any]) -> None:
    _validate_customer(payload)
    _require_str(payload, "old_device_id")
    _require_str(payload, "new_device_id")


def _v_password_reset(payload: dict[str, Any]) -> None:
    _validate_customer(payload)
    _require_str(payload, "device_id")
    _require_str(payload, "method")


def _v_beneficiary_add(payload: dict[str, Any]) -> None:
    _validate_customer(payload)
    _validate_beneficiary(payload)


def _v_transfer(payload: dict[str, Any]) -> None:
    _validate_customer(payload)
    _validate_account_id(payload)
    _require_positive_amount(payload)
    _require_enum(payload, "rail", RAILS)
    _require_str(payload, "device_id")
    _require_str(payload, "geo")
    _validate_counterparty(payload)
    # memo is optional and may be null.
    if "memo" in payload and payload["memo"] is not None:
        if not isinstance(payload["memo"], str):
            raise ValidationError("INVALID_FIELD")


def _v_mfs_cashout(payload: dict[str, Any]) -> None:
    _validate_customer(payload)
    _validate_account_id(payload)
    _require_positive_amount(payload)
    _require_str(payload, "agent_id")
    _require_str(payload, "geo")
    if "memo" in payload and payload["memo"] is not None:
        if not isinstance(payload["memo"], str):
            raise ValidationError("INVALID_FIELD")


def _v_card_txn(payload: dict[str, Any]) -> None:
    _validate_customer(payload)
    _validate_account_id(payload)
    _require_positive_amount(payload)
    _require_str(payload, "card_id")
    _validate_merchant(payload)
    _require_enum(payload, "entry_mode", ENTRY_MODES)


def _v_bill_pay(payload: dict[str, Any]) -> None:
    _validate_customer(payload)
    _validate_account_id(payload)
    _require_positive_amount(payload)
    _require_str(payload, "biller_category")


def _v_salary_credit(payload: dict[str, Any]) -> None:
    _validate_customer(payload)
    _validate_account_id(payload)
    _require_positive_amount(payload)
    _require_str(payload, "source")


def _v_remittance_in(payload: dict[str, Any]) -> None:
    _validate_customer(payload)
    _validate_account_id(payload)
    _require_positive_amount(payload)
    _require_str(payload, "source_country")


def _v_analyst_verdict(payload: dict[str, Any]) -> None:
    ref_seq = _require_int(payload, "ref_seq")
    if ref_seq < 1:
        raise ValidationError("INVALID_FIELD")
    _require_enum(payload, "verdict", VERDICTS)


def _v_rules_update(payload: dict[str, Any]) -> None:
    ruleset = _require_block(payload, "rules")
    _require_str(ruleset, "version")
    default = _require_block(ruleset, "default")
    _require_enum(default, "decision", frozenset({"APPROVE", "HOLD", "DECLINE"}))
    _require_str(default, "reason")
    rules = _require(ruleset, "rules")
    if not isinstance(rules, list):
        raise ValidationError("INVALID_FIELD")
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValidationError("INVALID_FIELD")
        _require_str(rule, "id")
        _require_int(rule, "priority")
        _require_bool(rule, "enabled")
        _require_str(rule, "text")


_TYPE_VALIDATORS = {
    "SESSION_START": _v_session_start,
    "SESSION_END": _v_session_end,
    "LOGIN": _v_login,
    "SIM_SWAP": _v_sim_swap,
    "DEVICE_CHANGE": _v_device_change,
    "PASSWORD_RESET": _v_password_reset,
    "BENEFICIARY_ADD": _v_beneficiary_add,
    "TRANSFER": _v_transfer,
    "MFS_CASHOUT": _v_mfs_cashout,
    "CARD_TXN": _v_card_txn,
    "BILL_PAY": _v_bill_pay,
    "SALARY_CREDIT": _v_salary_credit,
    "REMITTANCE_IN": _v_remittance_in,
    "ANALYST_VERDICT": _v_analyst_verdict,
    "RULES_UPDATE": _v_rules_update,
}


# ---------------------------------------------------------------------------
# Account checks (need the session, so they live outside the type validators)
# ---------------------------------------------------------------------------


def check_account_known(session, payload: dict[str, Any]) -> None:
    """UNKNOWN_ACCOUNT for a money event's account_id, or an INTERNAL
    counterparty.account_id that is not one of the night's A- accounts."""
    if payload.get("account_id") is not None:
        account_id = payload["account_id"]
        if isinstance(account_id, str) and account_id not in session.accounts:
            raise ValidationError("UNKNOWN_ACCOUNT")

    if payload.get("type") == "TRANSFER":
        rail = payload.get("rail")
        if rail == "INTERNAL":
            counterparty = payload.get("counterparty")
            if isinstance(counterparty, dict):
                cp_account = counterparty.get("account_id")
                if isinstance(cp_account, str) and cp_account not in session.accounts:
                    raise ValidationError("UNKNOWN_ACCOUNT")
