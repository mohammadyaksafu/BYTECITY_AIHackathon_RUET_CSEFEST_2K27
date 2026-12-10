"""A strict, exact parser for the desk's canonical phrasing (Rule Language 1.7).

The desk's canonical way of speaking a rule is a closed, deterministic grammar:
a fixed phrase for every fact, a fixed shape for every operator, and explicit
`[...]` brackets around every grouped sub-condition. This module reverses that
grammar exactly, so a rule written in the canonical form compiles to precisely
the condition tree it came from.

It is the *primary* condition parser. When a rule is written more freely (as in
the practice night), this parser raises `CompileError` and the caller falls back
to the tolerant, pattern-based parser.

The phrase table below is a faithful transcription of the keyword table's
surface forms. `x.*` names are facts the table does not define: a rule may read
one, and it always evaluates as missing.
"""

from __future__ import annotations

import re
from typing import Any


class GrammarError(Exception):
    """The text is not in the canonical grammar."""


# ---------------------------------------------------------------------------
# The phrase table (keyword -> canonical English)
# ---------------------------------------------------------------------------

_OUTP = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"

PHRASES: dict[str, str] = {
    "event.amount": "the amount",
    "event.rail": "the transfer rail",
    "event.customer.segment": "the customer's segment",
    "event.customer.age_band": "the customer's age band",
    "event.customer.account_age_days": "the number of days since the customer's account was opened",
    "event.customer.last_active_days": "the number of days the customer had been inactive before tonight",
    "event.customer.avg_monthly_out": "the customer's average monthly outgoing amount",
    "event.customer.home_geo": "the customer's usual city or district",
    "event.memo": "the memo the customer wrote",
    "event.merchant.country": "the merchant's country",
    "event.merchant.category": "what the merchant sells",
    "event.entry_mode": "how the card was used",
    "event.biller_category": "the kind of bill",
    "event.geo": "the place the payment was made from",
    "event.counterparty.bank": "the payee's bank",
    "event.counterparty.name": "the payee's name",
    "event.agent_id": "the MFS agent who paid the cash out",
    "account.balance": "the balance the customer could still spend from the account just before this payment",
    "txn.hour": "the hour a clock in Dhaka showed when it happened",
    "txn.geo_is_home": "whether the payment was made from the customer's usual city or district",
    "txn.amount_pct_of_monthly_avg": "the amount as a whole-number percentage of the customer's average monthly outgoing amount",
    "counterparty.is_new": "whether this is a transfer to a payee the customer has never paid before",
    "counterparty.first_seen_days": "how many days ago the customer first paid this payee",
    "counterparty.confirmed_fraud": "whether the analysts have confirmed this payee as a fraudster",
    "counterparty.mins_since_beneficiary_add": "the minutes since the customer last saved this payee as a beneficiary",
    "f.out_cnt_60m": f"the number of {_OUTP} from the same account in the 60 minutes before this one",
    "f.out_sum_30m_inc": f"the total amount of {_OUTP} from the same account in the 30 minutes up to and including this one",
    "f.out_new_sum_90m": "the total amount of transfers from the same account to payees it had never paid before, in the 90 minutes before this one",
    "f.tr_max_60m": "the largest transfer from the same account in the 60 minutes before this one",
    "f.small_card_10m": "the number of card payments of 100 Taka or less with the same card in the 10 minutes before this one",
    "f.card_max_30m": "the largest card payment with the same card in the 30 minutes before this one",
    "f.card_max_120m": "the largest card payment with the same card in the 120 minutes up to and including this one",
    "f.cashouts_10m": "the number of MFS cash-outs from the same account in the 10 minutes before this one",
    "f.cash_count_60m": "the number of MFS cash-outs by the same customer in the 60 minutes before this one",
    "f.cash_max_45m": "the largest MFS cash-out from the same account in the 45 minutes before this one",
    "f.agents_90m": "the number of different MFS agents who paid cash-outs from the same account in the 90 minutes up to and including this one",
    "f.bills_20m": "the number of bill payments from the same account in the 20 minutes before this one",
    "f.failed_25m": "the number of failed logins by the customer in the 25 minutes before this event",
    "f.dev_fail_30m": "the number of failed logins on the same device in the 30 minutes before this event",
    "f.dev_big_60m": "the number of transfers or MFS cash-outs of at least 10000 Taka made on the same device in the 60 minutes before this one",
    "f.devices_60m": "the number of different devices the customer logged in on in the 60 minutes before this event",
    "f.dev_people_60m": "the number of different customers who logged in or made transfers on the same device in the 60 minutes before this event",
    "f.senders_15m": "the number of different accounts that sent transfers to this payee in the 15 minutes up to and including this one",
    "f.senders_to_cp_60m": "the number of different accounts that sent transfers to this payee in the 60 minutes up to and including this one",
    "f.payers_60m": "the number of different accounts that sent earlier transfers to this payee in the 60 minutes before this one, not counting this one",
    "f.cp_senders_30m": "the number of different accounts that sent transfers to this payee in the 30 minutes up to and including this one",
    "f.cust_amt_60m": "the total amount of the customer's transfers and logins in the 60 minutes before this one",
    "f.last_memo": "the memo of the same account's previous transfer",
    "f.last_out_memo": "the memo of the same account's previous transfer or MFS cash-out",
    "f.last_reset_method": "the method of the customer's latest password reset",
    "f.new_device": "the new device of the customer's latest device change",
    "f.mins_since_sim_swap": "the minutes since the customer's latest SIM swap",
    "f.mins_since_login": "the minutes since the customer's latest successful login",
    "f.mins_since_fail": "the minutes since the customer's latest failed login",
    "f.mins_since_out": "the minutes since the same account's latest outgoing payment (a transfer, MFS cash-out, card payment or bill payment)",
    "f.mins_since_reset": "the minutes since the customer's latest password reset",
    "f.mins_since_device_change": "the minutes since the customer's latest device change",
    # Deliberately undefined (always missing).
    "x.risk_score": "the customer's risk score",
    "x.out_count_7m": f"the number of {_OUTP} from the same account in the 7 minutes before this one",
}
for _N in (10, 15, 20, 25, 30):
    PHRASES[f"f.out_count_{_N}m"] = f"the number of {_OUTP} from the same account in the {_N} minutes before this one"
for _N in (15, 30, 60, 90):
    PHRASES[f"f.out_sum_{_N}m"] = f"the total amount of {_OUTP} from the same account in the {_N} minutes before this one"
for _N in (20, 30, 45, 60):
    PHRASES[f"f.failed_logins_{_N}m"] = f"the number of failed logins by the customer in the {_N} minutes before this event"
for _N, _k in ((5, "f.card_cnt_5m"), (10, "f.card_count_10m"), (15, "f.card_txn_15m"), (30, "f.card_30m")):
    PHRASES[_k] = f"the number of card payments with the same card in the {_N} minutes before this one"


# Inverse: phrase -> keyword. A collision would make the grammar ambiguous.
_FACT_OF: dict[str, str] = {}
for _fact, _phrase in PHRASES.items():
    if _phrase in _FACT_OF:  # pragma: no cover - guards the transcription
        raise RuntimeError(f"ambiguous phrase for {_fact!r} and {_FACT_OF[_phrase]!r}")
    _FACT_OF[_phrase] = _fact

# Longest phrases first, so a phrase that is a prefix of another never wins.
_PHRASES_BY_LEN = sorted(_FACT_OF, key=len, reverse=True)


# ---------------------------------------------------------------------------
# Value rendering, reversed
# ---------------------------------------------------------------------------

_ENUM_FACTS = {"event.rail", "event.customer.segment", "event.customer.age_band", "event.entry_mode"}
_ENUM_WORDS = {
    "60+": "60 or more",
    "ELDERLY": "elderly",
    "STUDENT": "student",
    "SALARIED": "salaried",
    "BUSINESS": "business",
    "EXPAT_FAMILY": "expat-family",
    "GENERAL": "general",
}
_ENUM_REVERSE = {word: value for value, word in _ENUM_WORDS.items()}
_STRF = {"f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.new_device"}


def _numeric(fact: str) -> bool:
    return (fact.startswith("f.") and fact not in _STRF) or fact in (
        "event.amount",
        "account.balance",
        "txn.hour",
    )


def _parse_value(fact: str, text: str) -> Any:
    """Reverse `speak.val`: the English of one value back to its JSON value."""
    text = text.strip()
    if text == "null":
        return None
    if text == "true":
        return True
    if text == "false":
        return False
    if text == "the boolean true":
        return True
    if text == "the boolean false":
        return False
    if text.startswith("the number "):
        return int(text[len("the number ") :].strip())
    m = re.fullmatch(r'the string "(.*)"', text, re.DOTALL)
    if m:
        return m.group(1)
    m = re.fullmatch(r'"(.*)"', text, re.DOTALL)
    if m:
        return m.group(1)
    if fact in _ENUM_FACTS:
        return _ENUM_REVERSE.get(text, text)
    m = re.fullmatch(r"(-?\d+)(?:\s+Taka)?", text)
    if m:
        return int(m.group(1))
    return text


def _split_list(text: str) -> list[str]:
    """Split a rendered value list on top-level ', ', respecting quotes."""
    items: list[str] = []
    depth_quote = False
    cur: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == '"':
            depth_quote = not depth_quote
            cur.append(ch)
            i += 1
            continue
        if not depth_quote and text.startswith(", ", i):
            items.append("".join(cur))
            cur = []
            i += 2
            continue
        cur.append(ch)
        i += 1
    if cur or not items:
        items.append("".join(cur))
    return [x for x in items]


def _parse_list(fact: str, text: str) -> list[Any]:
    return [_parse_value(fact, part) for part in _split_list(text)]


# ---------------------------------------------------------------------------
# Leaf parsing
# ---------------------------------------------------------------------------

# Operator suffixes, tried in this order. Each returns (op, value) from the
# remainder of the leaf (the part after the fact phrase).
_EMPTY_IN = " is one of an empty list of values, which is never true"
_EMPTY_NOT_IN = " is none of an empty list of values, which is always true"
_EMPTY_CONTAINS = " contains any of an empty list of values, which is never true"


def _parse_op_value(rem: str, fact: str) -> dict[str, Any] | None:
    if rem == " is missing or null":
        return {"fact": fact, "op": "is_missing", "value": None}
    if rem == _EMPTY_IN:
        return {"fact": fact, "op": "in", "value": []}
    if rem == _EMPTY_NOT_IN:
        return {"fact": fact, "op": "not_in", "value": []}
    if rem == _EMPTY_CONTAINS:
        return {"fact": fact, "op": "contains_any", "value": []}

    m = re.fullmatch(r" is one of these: (.+)", rem, re.DOTALL)
    if m:
        return {"fact": fact, "op": "in", "value": _parse_list(fact, m.group(1))}
    m = re.fullmatch(r" is none of these: (.+)", rem, re.DOTALL)
    if m:
        return {"fact": fact, "op": "not_in", "value": _parse_list(fact, m.group(1))}
    m = re.fullmatch(r" contains any of these, ignoring case: (.+)", rem, re.DOTALL)
    if m:
        return {"fact": fact, "op": "contains_any", "value": _parse_list(fact, m.group(1))}
    m = re.fullmatch(r" is something other than (.+)", rem, re.DOTALL)
    if m:
        return {"fact": fact, "op": "neq", "value": _parse_value(fact, m.group(1))}
    m = re.fullmatch(r" is more than (.+)", rem, re.DOTALL)
    if m:
        return {"fact": fact, "op": "gt", "value": _parse_value(fact, m.group(1))}
    m = re.fullmatch(r" is less than (.+)", rem, re.DOTALL)
    if m:
        return {"fact": fact, "op": "lt", "value": _parse_value(fact, m.group(1))}
    m = re.fullmatch(r" is (.+) or more", rem, re.DOTALL)
    if m:
        return {"fact": fact, "op": "gte", "value": _parse_value(fact, m.group(1))}
    m = re.fullmatch(r" is (.+) or less", rem, re.DOTALL)
    if m:
        return {"fact": fact, "op": "lte", "value": _parse_value(fact, m.group(1))}
    m = re.fullmatch(r" is (.+)", rem, re.DOTALL)
    if m:
        return {"fact": fact, "op": "eq", "value": _parse_value(fact, m.group(1))}
    return None


def _parse_leaf(text: str) -> dict[str, Any]:
    for phrase in _PHRASES_BY_LEN:
        if text.startswith(phrase):
            rem = text[len(phrase) :]
            result = _parse_op_value(rem, _FACT_OF[phrase])
            if result is not None:
                return result
    raise GrammarError(f"not a canonical leaf: {text!r}")


# ---------------------------------------------------------------------------
# Condition parsing
# ---------------------------------------------------------------------------

_EMPTY_ALL = "all of an empty list of conditions are met, which is always true"
_EMPTY_ANY = "any one of an empty list of conditions is met, which is never true"


def _bracket_groups(text: str) -> list[str]:
    """Every top-level `[...]` group's inner text, left to right."""
    groups: list[str] = []
    depth = 0
    start = -1
    for i, ch in enumerate(text):
        if ch == "[":
            if depth == 0:
                start = i + 1
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                groups.append(text[start:i])
            elif depth < 0:
                raise GrammarError(f"unbalanced brackets: {text!r}")
    if depth != 0:
        raise GrammarError(f"unbalanced brackets: {text!r}")
    return groups


def parse_condition(text: str) -> dict[str, Any]:
    """Parse a canonical condition string into a condition tree."""
    t = text.strip().strip(".").strip()

    if t == _EMPTY_ALL:
        return {"all": []}
    if t == _EMPTY_ANY:
        return {"any": []}

    if t.startswith("it is not the case that ["):
        groups = _bracket_groups(t)
        if len(groups) != 1:
            raise GrammarError(f"bad 'not' group: {t!r}")
        return {"not": parse_condition(groups[0])}

    if t.startswith("both ") or t.startswith("all of these:"):
        groups = _bracket_groups(t)
        if not groups:
            raise GrammarError(f"no groups in 'all': {t!r}")
        return {"all": [parse_condition(g) for g in groups]}

    if t.startswith("either ") or t.startswith("any one of these:"):
        groups = _bracket_groups(t)
        if not groups:
            raise GrammarError(f"no groups in 'any': {t!r}")
        return {"any": [parse_condition(g) for g in groups]}

    # A single leaf.
    if "[" in t or "]" in t:
        raise GrammarError(f"unexpected brackets in leaf: {t!r}")
    return _parse_leaf(t)
