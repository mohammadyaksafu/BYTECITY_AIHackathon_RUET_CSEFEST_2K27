"""The built-in facts and the f.* features (Rule Language 1.5, 1.6 and 2).

Every feature is computed from the night's history: every valid,
non-duplicate event already processed, in seq order. A past event counts
only if it shares the feature's key with the current event; if the current
event has no value at the key, the feature is missing (None). Windows are
inclusive at both ends: [t - W, t]. Minutes "since" are floored.
"""

from __future__ import annotations

import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

DHAKA = timezone(timedelta(hours=6))

MONEY_IN = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


def parse_ts(value: str) -> datetime:
    """An ISO timestamp, as a Dhaka-clock datetime."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=DHAKA)
    return dt.astimezone(DHAKA)


def get_path(event: Any, path: str) -> Any:
    cur = event
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def is_int(x: Any) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def same_type(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if is_int(a) or is_int(b):
        return is_int(a) and is_int(b)
    if isinstance(a, str) or isinstance(b, str):
        return isinstance(a, str) and isinstance(b, str)
    return False


def minutes_between(a: datetime, b: datetime) -> int:
    return int((b - a).total_seconds() // 60)


# ---------------------------------------------------------------------------
# Feature builders
# ---------------------------------------------------------------------------

Feature = Callable[[list, dict], Any]


def _window(history: list, ev: dict, types, key: str, w: int, current: bool, filt=None):
    k = get_path(ev, key)
    if k is None:
        return None
    t = ev["_ts"]
    out = []
    for e in history:
        if e["type"] in types:
            v = get_path(e, key)
            if v is not None and same_type(v, k) and v == k:
                dt = (t - e["_ts"]).total_seconds()
                if 0 <= dt <= w * 60 and (filt is None or filt(e)):
                    out.append(e)
    if current and ev["type"] in types and (filt is None or filt(ev)):
        out.append(ev)
    return out


def _latest(history: list, ev: dict, types, key: str, filt=None):
    """-> (event or None, missing_key)."""
    k = get_path(ev, key)
    if k is None:
        return None, True
    for e in reversed(history):
        if e["type"] in types:
            v = get_path(e, key)
            if v is not None and same_type(v, k) and v == k and (filt is None or filt(e)):
                return e, False
    return None, False


def count(types, key, w, current=False, filt=None) -> Feature:
    def f(history, ev):
        r = _window(history, ev, types, key, w, current, filt)
        return None if r is None else len(r)
    return f


def total(types, key, w, current=False, filt=None) -> Feature:
    def f(history, ev):
        r = _window(history, ev, types, key, w, current, filt)
        if r is None:
            return None
        return sum(e["amount"] for e in r if is_int(e.get("amount")))
    return f


def biggest(types, key, w, current=False) -> Feature:
    def f(history, ev):
        r = _window(history, ev, types, key, w, current)
        if r is None:
            return None
        vals = [e["amount"] for e in r if is_int(e.get("amount"))]
        return max(vals) if vals else None
    return f


def distinct(types, key, w, field, current=False) -> Feature:
    def f(history, ev):
        r = _window(history, ev, types, key, w, current)
        if r is None:
            return None
        vals = set()
        for e in r:
            v = get_path(e, field)
            if v is not None:
                vals.add((type(v).__name__, v))
        return len(vals)
    return f


def since(types, key, filt=None) -> Feature:
    def f(history, ev):
        e, missing = _latest(history, ev, types, key, filt)
        if missing or e is None:
            return None
        return minutes_between(e["_ts"], ev["_ts"])
    return f


def last_value(types, key, field) -> Feature:
    def f(history, ev):
        e, missing = _latest(history, ev, types, key)
        if missing or e is None:
            return None
        return get_path(e, field)
    return f


def _failed(e):
    return e.get("success") is False


def _ok_login(e):
    return e.get("success") is True


ACC, CUST, CARD, DEV, CP = "account_id", "customer.id", "card_id", "device_id", "counterparty.account_id"
T, MFS, CARDT, BILL, LOGIN = {"TRANSFER"}, {"MFS_CASHOUT"}, {"CARD_TXN"}, {"BILL_PAY"}, {"LOGIN"}
OUT4 = MONEY_OUT

FEATURES: dict[str, Feature] = {
    "f.agents_90m": distinct(MFS, ACC, 90, "agent_id", current=True),
    "f.bills_20m": count(BILL, ACC, 20),
    "f.card_30m": count(CARDT, CARD, 30),
    "f.card_cnt_5m": count(CARDT, CARD, 5),
    "f.card_count_10m": count(CARDT, CARD, 10),
    "f.card_max_120m": biggest(CARDT, CARD, 120, current=True),
    "f.card_max_30m": biggest(CARDT, CARD, 30),
    "f.card_txn_15m": count(CARDT, CARD, 15),
    "f.cash_count_60m": count(MFS, CUST, 60),
    "f.cash_max_45m": biggest(MFS, ACC, 45),
    "f.cashouts_10m": count(MFS, ACC, 10),
    "f.cp_senders_30m": distinct(T, CP, 30, "account_id", current=True),
    "f.cust_amt_60m": total({"TRANSFER", "LOGIN"}, CUST, 60),
    "f.dev_big_60m": count({"TRANSFER", "MFS_CASHOUT"}, DEV, 60,
                           filt=lambda e: is_int(e.get("amount")) and e["amount"] >= 10000),
    "f.dev_fail_30m": count(LOGIN, DEV, 30, filt=_failed),
    "f.dev_people_60m": distinct({"LOGIN", "TRANSFER"}, DEV, 60, "customer.id"),
    "f.devices_60m": distinct(LOGIN, CUST, 60, "device_id"),
    "f.failed_25m": count(LOGIN, CUST, 25, filt=_failed),
    "f.last_memo": last_value(T, ACC, "memo"),
    "f.last_out_memo": last_value({"TRANSFER", "MFS_CASHOUT"}, ACC, "memo"),
    "f.last_reset_method": last_value({"PASSWORD_RESET"}, CUST, "method"),
    "f.mins_since_device_change": since({"DEVICE_CHANGE"}, CUST),
    "f.mins_since_fail": since(LOGIN, CUST, _failed),
    "f.mins_since_login": since(LOGIN, CUST, _ok_login),
    "f.mins_since_out": since(OUT4, ACC),
    "f.mins_since_reset": since({"PASSWORD_RESET"}, CUST),
    "f.mins_since_sim_swap": since({"SIM_SWAP"}, CUST),
    "f.new_device": last_value({"DEVICE_CHANGE"}, CUST, "new_device_id"),
    "f.out_cnt_60m": count(OUT4, ACC, 60),
    "f.out_new_sum_90m": total(T, ACC, 90, filt=lambda e: get_path(e, "counterparty.first_seen") is None),
    "f.out_sum_30m_inc": total(OUT4, ACC, 30, current=True),
    "f.payers_60m": distinct(T, CP, 60, "account_id"),
    "f.senders_15m": distinct(T, CP, 15, "account_id", current=True),
    "f.senders_to_cp_60m": distinct(T, CP, 60, "account_id", current=True),
    "f.small_card_10m": count(CARDT, CARD, 10, filt=lambda e: is_int(e.get("amount")) and e["amount"] <= 100),
    "f.tr_max_60m": biggest(T, ACC, 60),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = count(LOGIN, CUST, _n, filt=_failed)
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = count(OUT4, ACC, _n)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = total(OUT4, ACC, _n)

BUILTINS = frozenset({
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
})
KNOWN = frozenset(FEATURES) | BUILTINS


# ---------------------------------------------------------------------------
# Operators (Rule Language 1.4): strict types, never an error
# ---------------------------------------------------------------------------


def leaf(value: Any, op: str, expected: Any) -> bool:
    if op == "is_missing":
        return value is None
    if value is None:
        return False
    if op in ("eq", "neq"):
        if not same_type(value, expected):
            return False
        return value == expected if op == "eq" else value != expected
    if op in ("gt", "gte", "lt", "lte"):
        if not (is_int(value) and is_int(expected)):
            return False
        return {"gt": value > expected, "gte": value >= expected,
                "lt": value < expected, "lte": value <= expected}[op]
    if op in ("in", "not_in"):
        if not isinstance(expected, list) or isinstance(value, (dict, list)):
            return False
        hit = any(same_type(x, value) and x == value for x in expected)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(value, str) or not isinstance(expected, list):
            return False
        s = unicodedata.normalize("NFC", value).lower()
        return any(isinstance(x, str) and unicodedata.normalize("NFC", x).lower() in s for x in expected)
    return False


def leaves(condition: dict, out: list) -> list:
    if "fact" in condition:
        out.append(condition["fact"])
    for k in ("all", "any"):
        for child in condition.get(k, []):
            leaves(child, out)
    if "not" in condition:
        leaves(condition["not"], out)
    return out


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None
