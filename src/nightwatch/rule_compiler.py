"""Compile a spoken English rule into an exact condition tree.

Rule Language 1.1: a compiled rule is
    {"id", "when": condition, "then": {decision, reason, freeze}, "stop"}
and a condition is one of
    {"fact", "op", "value"} | {"all": [...]} | {"any": [...]} | {"not": c}

The desk's conventions (Rule Language 1.7) make the mapping deterministic:
  * names are given by meaning, never by code name;
  * numbers appear as digits;
  * open text values are in double quotes;
  * boundaries are spoken exactly ("X or more" = gte, "X or less" = lte,
    "more than X" = gt, "less than X" = lt);
  * "is one of" = in, "is none of" = not_in, "is not equal to" = neq;
  * grouping is spoken as "both ... and ...", "either ... or ...",
    "all of these: ...", "any one of these: ...".

Strategy: split the text into its three parts (when / then / stop), then parse
the condition part into a boolean tree by locating group keywords and
splitting on "and"/"or" boundaries.

The desk also brackets each condition inside a group: "both [A] and [B]",
"any one of these: [A]; [B]". The brackets are read as grouping punctuation
and stripped before the content is parsed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .keywords import ALL_REASONS, DECISIONS, FEATURES


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class CompilationError(Exception):
    """Raised when a rule text cannot be turned into an exact rule.

    The service answers 422 COMPILATION_FAILED (Rule Language 1.8).
    """


# ---------------------------------------------------------------------------
# Outcome vocabulary
# ---------------------------------------------------------------------------

_DECISION_WORDS = {
    "approve it": "APPROVE",
    "approve": "APPROVE",
    "hold it for the analysts": "HOLD",
    "hold it": "HOLD",
    "hold": "HOLD",
    "decline it": "DECLINE",
    "decline": "DECLINE",
}

_REASON_WORDS = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
}

_NO_REASON_WORDS = [
    "with no fraud reason",
    "with no reason",
    "no fraud reason",
]

_STOP_PHRASES = {
    "don't check any further rules": True,
    "do not check any further rules": True,
    "dont check any further rules": True,
    "stop checking rules": True,
    "keep checking the rest": False,
    "continue checking the rest": False,
    "keep checking other rules": False,
    "carry on checking the rest": False,
}

# The desk never uses these words for an outcome (Rule Language 1.7).
_FORBIDDEN_OUTCOME_WORDS = ("stop", "block", "reject", "flag", "allow")


# ---------------------------------------------------------------------------
# Condition vocabulary
# ---------------------------------------------------------------------------

_OPERATOR_PHRASES: list[tuple[str, str]] = [
    # (phrase, op) - longest first so "or more" wins over "more than".
    ("is not equal to", "neq"),
    ("is something other than", "neq"),
    ("is none of", "not_in"),
    ("is one of", "in"),
    ("is none of these", "not_in"),
    ("contains any of these, ignoring case", "contains_any"),
    ("contains any of these ignoring case", "contains_any"),
    ("contains any of these", "contains_any"),
    ("contains any of", "contains_any"),
    ("is missing or null", "is_missing"),
    ("or more", "gte"),
    ("or less", "lte"),
    ("or greater", "gte"),
    ("or fewer", "lte"),
    ("at least", "gte"),
    ("at most", "lte"),
    ("no more than", "lte"),
    ("no less than", "gte"),
    ("more than", "gt"),
    ("less than", "lt"),
    ("greater than", "gt"),
    ("fewer than", "lt"),
    ("equal to", "eq"),
    ("equals", "eq"),
    ("is exactly", "eq"),
    ("was", "eq"),
    ("were", "eq"),
    ("is", "eq"),
]

# Group openers the desk uses (Rule Language 1.7, "Grouping").
_GROUP_PATTERNS = [
    (re.compile(r"\ball of these\b\s*[:\-]?\s*", re.I), "all"),
    (re.compile(r"\bany one of these\b\s*[:\-]?\s*", re.I), "any"),
    # "both ... and ..." - but not "both of those", which refers back to
    # conditions already stated.
    (re.compile(r"\bboth\b(?!\s+of\s+(those|these|the))\s*", re.I), "all"),
    (re.compile(r"\beither\b\s*", re.I), "any"),
    (re.compile(r"\bany one of\b\s*", re.I), "any"),
    (re.compile(r"\ball of\b\s*", re.I), "all"),
    (re.compile(r"\bthree things\b\s*(?:come together)?\s*[:\-]?\s*", re.I), "all"),
    (re.compile(r"\btwo things\b\s*(?:come together)?\s*[:\-]?\s*", re.I), "all"),
]

# Phrases that introduce a condition that sits *on top of* the ones already
# stated: "and on top of both of those either C or D".
_ON_TOP_OF = re.compile(
    r"\band\s+on\s+top\s+of\s+(?:both\s+of\s+)?(?:those|these|the\s+one|it)\b",
    re.I,
)

# "it is not the case that ..." -> not
_NEGATION = re.compile(r"\b(?:it\s+is|it's)\s+not\s+the\s+case\s+that\b", re.I)


# ---------------------------------------------------------------------------
# Value literals
# ---------------------------------------------------------------------------


_UNIT_SUFFIXES = (
    r"\s*(?:taka|minutes?|hours?|days?|t)\s*$",
)


def _strip_unit_suffix(text: str) -> str:
    """Drop a trailing unit word ("50000 Taka", "60 minutes")."""
    for pattern in _UNIT_SUFFIXES:
        stripped = re.sub(pattern, "", text, flags=re.I)
        if stripped != text:
            text = stripped.strip()
            break
    return text


def _parse_literal(raw: str) -> Any:
    """Parse a spoken literal into a JSON value.

    Types are strict (Rule Language 1.4): the desk names the type when it
    differs from the fact's, e.g. "the number 1" or 'the string "7000"'.
    """
    text = raw.strip()
    if not text:
        raise CompilationError("empty literal")

    # The desk says an age band as "60 or more".
    if text.lower() in _ENUM_VALUES:
        return _ENUM_VALUES[text.lower()]

    # Strip a leading type marker: "the number ", "the string ", "the boolean ".
    type_marker = None
    marker_match = re.match(
        r"^the\s+(number|string|boolean|true|false)\s+", text, re.I
    )
    if marker_match:
        type_marker = marker_match.group(1).lower()
        text = text[marker_match.end():].strip()

    if text.startswith('"') and text.endswith('"') and len(text) >= 2:
        value: Any = text[1:-1]
        if type_marker == "number":
            raise CompilationError("string literal typed as number")
        return value

    lowered = text.lower()
    if type_marker == "boolean" or lowered in ("true", "false"):
        if lowered == "true":
            return True
        if lowered == "false":
            return False
        raise CompilationError(f"bad boolean literal: {text!r}")

    if type_marker == "string":
        return text

    # Numbers: digits, possibly negative, optionally with a unit word.
    number_text = _strip_unit_suffix(text)
    number_match = re.fullmatch(r"-?\d+(?:\.\d+)?", number_text)
    if number_match:
        number = float(number_text) if "." in number_text else int(number_text)
        if type_marker == "number":
            return number
        return number

    # A bare word enum value: rails, segments, age bands, entry modes, verdicts.
    enum_text = _strip_unit_suffix(text)
    if re.fullmatch(r"[A-Za-z0-9_+\-]+", enum_text):
        return _enum_value(enum_text)

    # A quoted value with trailing punctuation.
    raise CompilationError(f"unrecognised literal: {text!r}")


# The desk says an enum value in lower case, and says an age band as
# "60 or more". The keyword table keeps the code form.
_ENUM_VALUES = {
    "elderly": "ELDERLY",
    "student": "STUDENT",
    "salaried": "SALARIED",
    "business": "BUSINESS",
    "expat-family": "EXPAT_FAMILY",
    "general": "GENERAL",
    "60 or more": "60+",
}


def _enum_value(text: str) -> str:
    """Map a spoken enum value onto its code form."""
    return _ENUM_VALUES.get(text.lower(), text)


def _split_list_items(body: str) -> list[str]:
    """Split a spoken list body on commas, respecting double quotes."""
    items: list[str] = []
    current: list[str] = []
    in_quote = False
    for ch in body:
        if ch == '"':
            in_quote = not in_quote
            current.append(ch)
            continue
        if ch == "," and not in_quote:
            items.append("".join(current).strip())
            current = []
            continue
        current.append(ch)
    tail = "".join(current).strip()
    if tail:
        items.append(tail)
    return [item for item in items if item]


# ---------------------------------------------------------------------------
# Fact phrases -> keyword
#
# The desk names every fact by its meaning. Each phrase below maps to exactly
# one keyword of the keyword table. Phrases are matched longest-first.
#
# A phrase with a {W} placeholder is a template: it is expanded into one
# entry per window the keyword table actually has.
# ---------------------------------------------------------------------------

FACT_PHRASES: list[tuple[str, str]] = [
    # --- feature templates ---
    (
        "the number of outgoing payments (transfers, MFS cash-outs, card payments "
        "or bill payments) from the same account in the {W} minutes before this one",
        "f.out_count_{W}m",
    ),
    (
        "the total amount of outgoing payments (transfers, MFS cash-outs, card "
        "payments or bill payments) from the same account in the {W} minutes "
        "before this one",
        "f.out_sum_{W}m",
    ),
    (
        "the total amount of outgoing payments (transfers, MFS cash-outs, card "
        "payments or bill payments) from the same account in the {W} minutes up "
        "to and including this one",
        "f.out_sum_30m_inc",
    ),
    (
        "the number of card payments with the same card in the {W} minutes "
        "before this one",
        "f.card_{W}m",
    ),
    (
        "the number of failed logins by the customer in the {W} minutes before "
        "this event",
        "f.failed_logins_{W}m",
    ),
    (
        "the number of different accounts that sent transfers to this payee in "
        "the {W} minutes up to and including this one",
        "f.senders_{W}m",
    ),
    # --- fixed-window features ---
    ("the total amount of outgoing payments of the same account in the 30 minutes before this one including this one", "f.out_sum_30m_inc"),
    ("the total amount of outgoing payments of the same account in the 30 minutes up to and including this one", "f.out_sum_30m_inc"),
    ("the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes up to and including this one", "f.out_sum_30m_inc"),
    ("the total amount of outgoing payments from the same account in the 30 minutes up to and including this one", "f.out_sum_30m_inc"),
    ("the number of outgoing payments of the same account in the 10 minutes before this one", "f.out_count_10m"),
    ("the number of outgoing payments of the same account in the 15 minutes before this one", "f.out_count_15m"),
    ("the number of outgoing payments of the same account in the 20 minutes before this one", "f.out_count_20m"),
    ("the number of outgoing payments of the same account in the 25 minutes before this one", "f.out_count_25m"),
    ("the number of outgoing payments of the same account in the 30 minutes before this one", "f.out_count_30m"),
    ("the number of outgoing payments of the same account in the 60 minutes before this one", "f.out_cnt_60m"),
    ("the total amount of the outgoing payments of the same account in the 15 minutes before this one", "f.out_sum_15m"),
    ("the total amount of the outgoing payments of the same account in the 30 minutes before this one", "f.out_sum_30m"),
    ("the total amount of the outgoing payments of the same account in the 60 minutes before this one", "f.out_sum_60m"),
    ("the total amount of the outgoing payments of the same account in the 90 minutes before this one", "f.out_sum_90m"),
    ("the number of failed logins by the customer in the 20 minutes before this event", "f.failed_logins_20m"),
    ("the number of failed logins by the customer in the 25 minutes before this event", "f.failed_25m"),
    ("the number of failed logins by the customer in the 30 minutes before this event", "f.failed_logins_30m"),
    ("the number of failed logins by the customer in the 45 minutes before this event", "f.failed_logins_45m"),
    ("the number of failed logins by the customer in the 60 minutes before this event", "f.failed_logins_60m"),
    ("the number of failed logins on the same device in the 30 minutes before this event", "f.dev_fail_30m"),
    ("the number of different devices the customer logged in on in the 60 minutes before this event", "f.devices_60m"),
    ("the number of different customers who logged in or made transfers on the same device in the 60 minutes before this event", "f.dev_people_60m"),
    ("the number of transfers or MFS cash-outs of at least 10000 Taka made on the same device in the 60 minutes before this one", "f.dev_big_60m"),
    ("the number of card payments with the same card in the 5 minutes before this one", "f.card_cnt_5m"),
    ("the number of card payments with the same card in the 10 minutes before this one", "f.card_count_10m"),
    ("the number of card payments with the same card in the 15 minutes before this one", "f.card_txn_15m"),
    ("the number of card payments with the same card in the 30 minutes before this one", "f.card_30m"),
    ("the number of card payments of 100 Taka or less with the same card in the 10 minutes before this one", "f.small_card_10m"),
    ("the largest card payment with the same card in the 30 minutes before this one", "f.card_max_30m"),
    ("the largest card payment with the same card in the 120 minutes up to and including this one", "f.card_max_120m"),
    ("the number of MFS cash-outs from the same account in the 10 minutes before this one", "f.cashouts_10m"),
    ("the number of MFS cash-outs by the same customer in the 60 minutes before this one", "f.cash_count_60m"),
    ("the largest MFS cash-out from the same account in the 45 minutes before this one", "f.cash_max_45m"),
    ("the number of different MFS agents who paid cash-outs from the same account in the 90 minutes up to and including this one", "f.agents_90m"),
    ("the number of bill payments from the same account in the 20 minutes before this one", "f.bills_20m"),
    ("the number of different accounts that sent transfers to this payee in the 15 minutes up to and including this one", "f.senders_15m"),
    ("the number of different accounts that sent transfers to this payee in the 30 minutes up to and including this one", "f.cp_senders_30m"),
    ("the number of different accounts that sent transfers to this payee in the 60 minutes up to and including this one", "f.senders_to_cp_60m"),
    ("the number of different accounts that sent earlier transfers to this payee in the 60 minutes before this one, not counting this one", "f.payers_60m"),
    ("the total amount of the customer's transfers and logins in the 60 minutes before this one", "f.cust_amt_60m"),
    ("the largest transfer from the same account in the 60 minutes before this one", "f.tr_max_60m"),
    ("the total amount of transfers from the same account to payees it had never paid before, in the 90 minutes before this one", "f.out_new_sum_90m"),
    # --- "mins since" family ---
    ("the minutes since the customer's latest SIM swap", "f.mins_since_sim_swap"),
    ("the minutes since the customer's latest successful login", "f.mins_since_login"),
    ("the minutes since the customer's latest failed login", "f.mins_since_fail"),
    ("the minutes since the customer's latest password reset", "f.mins_since_reset"),
    ("the minutes since the customer's latest device change", "f.mins_since_device_change"),
    ("the minutes since the same account's latest outgoing payment (a transfer, MFS cash-out, card payment or bill payment)", "f.mins_since_out"),
    ("the minutes since the customer last saved this payee as a beneficiary", "counterparty.mins_since_beneficiary_add"),
    # --- latest-value features ---
    ("the memo of the same account's previous transfer", "f.last_memo"),
    ("the memo of the same account's previous transfer or MFS cash-out", "f.last_out_memo"),
    ("the method of the customer's latest password reset", "f.last_reset_method"),
    ("the new device of the customer's latest device change", "f.new_device"),
    # --- built-in facts ---
    ("the balance the customer could still spend from the account just before this payment", "account.balance"),
    ("the hour a clock in Dhaka showed when it happened", "txn.hour"),
    ("whether the payment was made from the customer's usual city or district", "txn.geo_is_home"),
    ("the amount as a whole-number percentage of the customer's average monthly outgoing amount", "txn.amount_pct_of_monthly_avg"),
    ("how many days ago the customer first paid this payee", "counterparty.first_seen_days"),
    ("whether this is a transfer to a payee the customer has never paid before", "counterparty.is_new"),
    ("whether the analysts have confirmed this payee as a fraudster", "counterparty.confirmed_fraud"),
    # --- event fields ---
    ("the amount", "event.amount"),
    ("the transfer rail", "event.rail"),
    ("the customer's segment", "event.customer.segment"),
    ("the customer's age band", "event.customer.age_band"),
    ("the number of days since the customer's account was opened", "event.customer.account_age_days"),
    ("the number of days the customer had been inactive before tonight", "event.customer.last_active_days"),
    ("the customer's average monthly outgoing amount", "event.customer.avg_monthly_out"),
    ("the customer's usual city or district", "event.customer.home_geo"),
    ("the memo the customer wrote", "event.memo"),
    ("the merchant's country", "event.merchant.country"),
    ("what the merchant sells", "event.merchant.category"),
    ("how the card was used", "event.entry_mode"),
    ("the kind of bill", "event.biller_category"),
    ("the place the payment was made from", "event.geo"),
    ("the payee's bank", "event.counterparty.bank"),
    ("the payee's name", "event.counterparty.name"),
    ("the MFS agent who paid the cash out", "event.agent_id"),
]

# The templates above carry a {W} window placeholder. Each one is expanded
# into one entry per window the keyword table actually has.
_WINDOW_KEYWORDS: dict[str, list[int]] = {
    "f.out_count_{W}m": [10, 15, 20, 25, 30],
    "f.out_sum_{W}m": [15, 30, 60, 90],
    "f.card_{W}m": [5, 10, 15, 30],
    "f.failed_logins_{W}m": [20, 30, 45, 60],
    "f.senders_{W}m": [15],
}


def _expand_templates() -> list[tuple[str, str]]:
    """Turn every {W} template into one entry per window."""
    expanded: list[tuple[str, str]] = []
    for phrase, keyword in FACT_PHRASES:
        if "{W}" not in phrase:
            expanded.append((phrase, keyword))
            continue
        windows = _WINDOW_KEYWORDS.get(keyword)
        if windows is None:
            continue
        for window in windows:
            concrete_keyword = keyword.replace("{W}", str(window))
            if concrete_keyword not in FEATURES:
                continue
            expanded.append((phrase.replace("{W}", str(window)), concrete_keyword))
    return expanded


def _expand_phrases(phrases: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Add the spellings the desk uses for the same fact.

    The desk says "this event" and "this one" for the same thing, "before
    this event" and "up to and including this one" for the two ends of a
    window, and "from"/"of the same account" interchangeably.
    """
    expanded: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(phrase: str, keyword: str) -> None:
        key = (phrase, keyword)
        if key in seen:
            return
        seen.add(key)
        expanded.append(key)

    for phrase, keyword in phrases:
        add(phrase, keyword)
        # "before this event" <-> "before this one"
        if "before this event" in phrase:
            add(phrase.replace("before this event", "before this one"), keyword)
        if "before this one" in phrase:
            add(phrase.replace("before this one", "before this event"), keyword)
        # "of the same account" <-> "from the same account"
        if "of the same account" in phrase:
            add(phrase.replace("of the same account", "from the same account"), keyword)
        if "from the same account" in phrase:
            add(phrase.replace("from the same account", "of the same account"), keyword)
        # "of the same card" <-> "from the same card"
        if "of the same card" in phrase:
            add(phrase.replace("of the same card", "from the same card"), keyword)
        if "from the same card" in phrase:
            add(phrase.replace("from the same card", "of the same card"), keyword)
        # "in the last N minutes" <-> "in the N minutes before this event"
        last = re.search(r"in the last (\d+) minutes?\b", phrase)
        if last:
            add(
                phrase.replace(
                    f"in the last {last.group(1)} minutes",
                    f"in the {last.group(1)} minutes before this event",
                ),
                keyword,
            )
        # The desk may drop the enumeration of what it counts.
        without = re.sub(r"\s*\([^)]*\)", " ", phrase).strip()
        if without != phrase:
            add(without, keyword)
            if "before this event" in without:
                add(without.replace("before this event", "before this one"), keyword)
            if "before this one" in without:
                add(without.replace("before this one", "before this event"), keyword)

    expanded.sort(key=lambda item: len(item[0]), reverse=True)
    return expanded


FACT_PHRASES = _expand_phrases(_expand_templates())


@dataclass
class CompiledRule:
    id: str
    priority: int
    enabled: bool
    when: dict
    then: dict
    stop: bool
    facts_used: set[str] = field(default_factory=set)


# ---------------------------------------------------------------------------
# Text normalisation
# ---------------------------------------------------------------------------


def _normalise(text: str) -> str:
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2013", "-").replace("\u2014", "-")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _lower(text: str) -> str:
    return text.lower()


# ---------------------------------------------------------------------------
# Splitting the text into when / then / stop
# ---------------------------------------------------------------------------


def _decision_occurrences(lowered: str) -> list[tuple[int, str]]:
    """Every whole-word occurrence of a decision word, with its decision."""
    found: list[tuple[int, str]] = []
    for phrase, decision in _DECISION_WORDS.items():
        start = 0
        while True:
            idx = lowered.find(phrase, start)
            if idx == -1:
                break
            end = idx + len(phrase)
            before = lowered[idx - 1] if idx > 0 else " "
            if (before.isalnum()) or (end < len(lowered) and lowered[end].isalnum()):
                start = end
                continue
            found.append((idx, decision))
            start = end
    found.sort()
    return found


# Markers that introduce the condition block in outcome-first phrasing.
_CONDITION_MARKERS = [
    re.compile(r"\bwhen three things come together\b", re.I),
    re.compile(r"\btwo things come together\b", re.I),
    re.compile(r"\bwhen all of these\b", re.I),
    re.compile(r"\bwhen any one of these\b", re.I),
    re.compile(r"\bwhen both\b", re.I),
    re.compile(r"\bwhen either\b", re.I),
    re.compile(r"\bwhen\b", re.I),
    re.compile(r"\bif\b", re.I),
    re.compile(r"\bwhenever\b", re.I),
]


def _strip_trailing_stop_sentence(text: str) -> str:
    """Drop a closing sentence that states the stop flag.

    "Once that matches, don't check any further rules." is the stop flag said
    in its own sentence, not part of the condition.
    """
    lowered = text.lower()
    for phrase in _STOP_PHRASES:
        idx = lowered.find(phrase)
        if idx == -1:
            continue
        # Cut back to the start of the sentence that holds the stop flag.
        head = text[:idx]
        cut = max(head.rfind("."), head.rfind("!"), head.rfind("?"))
        if cut != -1:
            return head[: cut + 1].strip()
        # "Once that matches, don't check any further rules" - drop the
        # leading clause too.
        comma = head.rfind(",")
        if comma != -1:
            return head[:comma].strip()
        return head.strip()
    return text


def _split_outcome(text: str) -> tuple[str, str]:
    """Return (condition_part, outcome_part).

    The desk may say the condition first ("If X, then decline it as ...") or
    the outcome first ("Decline it as ... when X"). Both are handled.
    """
    lowered = _lower(text)
    decisions = _decision_occurrences(lowered)
    if not decisions:
        raise CompilationError("no decision word in rule text")

    # Outcome-first: the text opens with a decision word, and the condition
    # follows a "when"/"if" marker later on.
    first_pos, first_decision = decisions[0]
    prefix = text[:first_pos].strip().rstrip(",").strip()
    if not prefix:
        marker_match = None
        marker_index = len(text)
        for pattern in _CONDITION_MARKERS:
            match = pattern.search(text)
            if match is None:
                continue
            if match.start() < marker_index:
                marker_match = match
                marker_index = match.start()
        if marker_match is not None:
            # Outcome = everything up to the marker (plus the decision word).
            outcome_part = text[:marker_index].strip().rstrip(",").strip()
            if not _lower(outcome_part).startswith(_lower(first_decision)):
                outcome_part = f"{first_decision} {outcome_part}".strip()
            # Condition = everything after the marker. The marker itself
            # ("three things come together") says the group is an all-group.
            marker_text = marker_match.group(0)
            condition_part = text[marker_index + len(marker_text):].strip()
            # The marker may name the group's kind: "when either ..." opens
            # an any-group, "when both ..." an all-group.
            marker_lower = marker_text.lower()
            if re.search(r"\beither\b", marker_lower):
                condition_part = f"either {condition_part}"
            elif re.search(r"\bboth\b", marker_lower):
                condition_part = f"both {condition_part}"
            condition_part = re.sub(
                r"\bcome together\b\s*:?", " ", condition_part, flags=re.I
            ).strip()
            condition_part = _strip_trailing_stop_sentence(condition_part)
            condition_part = condition_part.rstrip(",").strip()
            if re.search(r"\bthree things\b|\btwo things\b", marker_text, re.I):
                condition_part = f"all of these: {condition_part}"
            return condition_part, outcome_part

    # Condition-first: the last decision word starts the outcome.
    best_pos, _ = decisions[-1]
    condition_part = text[:best_pos].strip()
    outcome_part = text[best_pos:].strip()

    condition_part = re.sub(
        r"^(if|when|whenever|in the case that|in case)\b", "", condition_part,
        flags=re.I,
    ).strip()
    condition_part = re.sub(
        r"\bwhen three things come together\b\s*:?", "", condition_part,
        flags=re.I,
    ).strip()
    condition_part = re.sub(
        r"\btwo things come together\b\s*:?", "", condition_part, flags=re.I
    ).strip()
    condition_part = re.sub(
        r"\bcome together\b\s*:?", "", condition_part, flags=re.I
    ).strip()
    # The desk may close with a sentence of its own: "Once that matches,
    # don't check any further rules." That belongs to the stop flag.
    condition_part = _strip_trailing_stop_sentence(condition_part)
    condition_part = condition_part.rstrip(",").strip()
    # "it is not the case that ..." keeps its "it": the negation needs it.
    condition_part = re.sub(
        r"^that\b\s*", "", condition_part, flags=re.I).strip()
    # "..., then decline it as ..." - the "then" introduces the outcome.
    condition_part = re.sub(r"\bthen\b\s*$", "", condition_part, flags=re.I).strip()
    condition_part = condition_part.rstrip(",").strip()
    return condition_part, outcome_part


def _parse_outcome(outcome_part: str, full_text: str | None = None) -> tuple[dict, bool]:
    """Parse the outcome part into (then_dict, stop).

    The stop flag is always said (Rule Language 1.7), but the desk may say it
    before or after the condition, so the whole rule text is searched too.
    """
    lowered = _lower(outcome_part)
    haystack = lowered if not full_text else _lower(full_text)

    decision = None
    for phrase, value in _DECISION_WORDS.items():
        if phrase in lowered:
            decision = value
            break
    if decision is None:
        raise CompilationError("no decision in outcome")

    reason = "NONE"
    reason_found = False
    for phrase, value in _REASON_WORDS.items():
        if phrase in lowered:
            reason = value
            reason_found = True
            break
    if not reason_found:
        for phrase in _NO_REASON_WORDS:
            if phrase in lowered:
                reason = "NONE"
                reason_found = True
                break

    freeze = "freeze the account" in lowered

    stop: bool | None = None
    for phrase, value in _STOP_PHRASES.items():
        if phrase in lowered:
            stop = value
            break
    if stop is None and full_text is not None:
        for phrase, value in _STOP_PHRASES.items():
            if phrase in haystack:
                stop = value
                break
    if stop is None:
        raise CompilationError("no stop flag in outcome")

    then = {"decision": decision, "reason": reason, "freeze": freeze}
    return then, stop


# ---------------------------------------------------------------------------
# Condition parsing
# ---------------------------------------------------------------------------


def _strip_connectives(text: str) -> str:
    """Remove a leading "and" / "or" used to join groups."""
    return re.sub(r"^\s*(and|or)\b\s*", "", text, flags=re.I).strip()


def _strip_brackets(text: str) -> str:
    """Remove the square brackets the desk puts around each condition.

    "both [A] and [B]" -> "A and B". The brackets are grouping punctuation,
    not content.
    """
    return re.sub(r"[\[\]]", " ", text)


def _split_bracketed(text: str) -> list[str]:
    """Split a run of bracketed conditions into their parts.

    The desk writes a spoken list as "[A]; [B]; [C]" or "[A] and [B]". Each
    bracketed run is one condition; the separators between them are the
    list's punctuation, not a boolean join.

    Only the *outermost* brackets are split: a nested group ("either [A] or
    [B]") stays inside its parent condition.
    """
    parts: list[str] = []
    index = 0
    length = len(text)
    depth = 0
    start = -1
    while index < length:
        char = text[index]
        if char == "[":
            if depth == 0:
                start = index + 1
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0 and start != -1:
                parts.append(text[start:index])
                start = -1
        index += 1
    return [part.strip() for part in parts if part.strip()]


def _bracketed_run(text: str) -> list[str] | None:
    """The bracketed conditions of a leaf list, or None if there are none."""
    if "[" not in text:
        return None
    parts = _split_bracketed(text)
    return parts or None


def _bracketed_run_is_any(text: str) -> bool:
    """Is a bracketed run joined by "or" rather than listed?

    "either [A] or [B]" and "[A] or [B]" are an any-group; "[A]; [B]" is a
    spoken list, which is an all-group.

    Only the separator *between* two top-level brackets counts: an "or"
    inside a bracket belongs to that condition, and a nested group ("either
    [A] or [B]") brings its own kind.
    """
    # Walk the text, tracking the bracket depth. The separator between two
    # top-level brackets is what decides the kind.
    depth = 0
    separator = ""
    index = 0
    while index < len(text):
        char = text[index]
        if char == "[":
            if depth == 0 and separator.strip():
                if re.search(r"\bor\b", separator, re.I):
                    return True
            depth += 1
            separator = ""
        elif char == "]":
            depth -= 1
            separator = ""
        elif depth == 0:
            separator += char
        index += 1
    return False


def _find_top_level_group(text: str) -> tuple[str, str, str] | None:
    """Find an enclosing group opener.

    Returns (kind, body, remainder) where kind is "all"/"any" and body is the
    text inside the group, remainder is what follows the group.

    The *outermost* group wins: "three things come together: A, B and either
    C or D" is an all-group whose third child is an any-group, so the any
    opener inside it must not be taken as the top-level group.
    """
    best = None
    for pattern, kind in _GROUP_PATTERNS:
        match = pattern.search(text)
        if match is None:
            continue
        if best is None or match.start() < best[0].start():
            best = (match, kind)
    if best is None:
        return None
    match, kind = best
    body = text[match.end():]
    return kind, body, text[: match.start()]


def _split_top_level(text: str, separator: str) -> list[str]:
    """Split text on a separator that is not inside quotes or parentheses."""
    parts: list[str] = []
    current: list[str] = []
    in_quote = False
    depth = 0
    index = 0
    lowered = text.lower()
    sep_len = len(separator)
    while index < len(text):
        ch = text[index]
        if ch == '"':
            in_quote = not in_quote
            current.append(ch)
            index += 1
            continue
        if not in_quote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif depth == 0 and lowered.startswith(separator, index):
                parts.append("".join(current).strip())
                current = []
                index += sep_len
                continue
        current.append(ch)
        index += 1
    parts.append("".join(current).strip())
    return [part for part in parts if part]


def _fact_span(text: str) -> tuple[int, int] | None:
    """The span of the fact phrase in a leaf, if there is one.

    A join inside the fact phrase is part of the phrase, not a boolean join:
    "the customer's usual city or district" is one fact.
    """
    lowered = text.lower()
    found = _find_fact(lowered, text)
    if found is None:
        return None
    return found[1], found[2]


def _find_join_positions(text: str, protect: tuple[int, int] | None = None
                         ) -> list[tuple[int, str]]:
    """Locate top-level "and"/"or" joins, remembering the quoted span of the
    parenthetical enumerations the desk uses.

    `protect` is a span that must not be split: the fact phrase.
    """
    joins: list[tuple[int, str]] = []
    index = 0
    lowered = text.lower()
    in_quote = False
    depth = 0
    while index < len(text):
        ch = text[index]
        if ch == '"':
            in_quote = not in_quote
            index += 1
            continue
        if in_quote:
            index += 1
            continue
        if ch == "(":
            depth += 1
            index += 1
            continue
        if ch == ")":
            depth -= 1
            index += 1
            continue
        if protect is not None and protect[0] <= index < protect[1]:
            index += 1
            continue
        if depth == 0:
            for word in ("and", "or"):
                if lowered.startswith(word, index):
                    end = index + len(word)
                    before = text[index - 1] if index > 0 else " "
                    after = text[end] if end < len(text) else " "
                    if before.isalnum() or after.isalnum():
                        continue
                    # "or more" / "or less" are boundary phrases, not joins.
                    if word == "or":
                        tail = lowered[end:].lstrip()
                        if tail.startswith("more") or tail.startswith("less"):
                            index = end
                            continue
                        if tail.startswith("greater") or tail.startswith("fewer"):
                            index = end
                            continue
                        # "is missing or null" is one operator, not a join.
                        if tail.startswith("null"):
                            index = end
                            continue
                    # "up to and including" is one phrase, not a join.
                    if word == "and":
                        tail = lowered[end:].lstrip()
                        if tail.startswith("including"):
                            index = end
                            continue
                        # "the customer's transfers and logins" names one
                        # fact, not two conditions.
                        if tail.startswith("logins"):
                            index = end
                            continue
                    # "the previous transfer or MFS cash-out" names one fact.
                    if word == "or":
                        tail = lowered[end:].lstrip()
                        if tail.startswith("mfs cash-out"):
                            index = end
                            continue
                        # "transfers, MFS cash-outs, card payments or bill
                        # payments" is an enumeration, not a join.
                        if tail.startswith("bill payments"):
                            index = end
                            continue
                        if tail.startswith("card payments"):
                            index = end
                            continue
                    # "and" inside a leading phrase like "the amount of money
                    # and the time" is a real join, but "black and white" style
                    # hyphenated words are not: require a space on both sides.
                    if before != " " or after != " ":
                        index = end
                        continue
                    joins.append((index, word))
                    index = end
                    break
            else:
                index += 1
                continue
        index += 1
    return joins


def _parse_condition(text: str, depth: int = 0) -> dict:
    """Parse a condition subtree."""
    if depth > 6:
        raise CompilationError("condition nesting too deep")

    text = _normalise(text).strip()

    # "it is not the case that [X]" - the negation covers only X, even when
    # X sits inside a larger group. This is checked before the bracketed
    # run is split, because the negation binds tighter than the list.
    if text.lower().startswith("it is not the case that"):
        remainder = text[len("it is not the case that"):].strip()
        inner = _bracketed_run(remainder)
        if inner is not None and len(inner) == 1:
            return {"not": _parse_condition(inner[0], depth + 1)}
        if inner is not None and len(inner) > 1:
            return {
                "not": {
                    "all": [_parse_condition(child, depth + 1) for child in inner]
                }
            }

    # A spoken group names its own kind: "all of these: ..." is an all-group,
    # "any one of these: ..." is an any-group. The kind comes from the
    # marker, not from how the list is punctuated.
    group = _find_top_level_group(text)
    if group is not None:
        kind, body, head = group
        body = _strip_connectives(body)
        body = body.lstrip(":").strip()
        body = _strip_group_closer(body)
        # The body of "all of these: ..." is a list of conditions: the desk
        # brackets each one, and separates them with commas or semicolons.
        bracketed = _bracketed_run(body)
        if bracketed is not None:
            children = bracketed
        else:
            children = _split_group_body(body)
        if not children:
            parsed_group: dict = {"all": []} if kind == "all" else {"any": []}
        else:
            parsed_group = {
                kind: [_parse_condition(child, depth + 1) for child in children]
            }

        # Anything before the group is ANDed with it: "A and either B or C".
        head = head.strip().rstrip(",").strip()
        head = re.sub(r"\s*\b(?:and|or)\s*$", "", head, flags=re.I).strip()
        if head and _find_top_level_group(head) is None:
            return {
                "all": [
                    _parse_condition(head, depth + 1),
                    parsed_group,
                ]
            }
        return parsed_group

    # "either [A] or [B]" - the two brackets are the two arms of an any.
    # This is checked before the bracketed run is split, because the "or"
    # between the two brackets is the join of the any-group.
    either = re.match(r"^\s*either\b\s*", text, re.I)
    if either:
        rest = text[either.end():].strip()
        arms = _bracketed_run(rest)
        if arms is not None and len(arms) == 2:
            return {
                "any": [
                    _parse_condition(arms[0], depth + 1),
                    _parse_condition(arms[1], depth + 1),
                ]
            }

    # A bracketed run is a spoken list of conditions: "[A]; [B]". Each
    # bracket holds exactly one condition.
    bracketed = _bracketed_run(text)
    if bracketed is not None and len(bracketed) > 1:
        # A bracketed run joined by "or" is an any-group; otherwise it is a
        # spoken list of conditions.
        if _bracketed_run_is_any(text):
            return {"any": [_parse_condition(child, depth + 1) for child in bracketed]}
        return {"all": [_parse_condition(child, depth + 1) for child in bracketed]}
    if bracketed is not None and len(bracketed) == 1:
        text = _normalise(bracketed[0]).strip()
    text = _strip_brackets(text)
    text = _normalise(text).strip()
    text = _strip_connectives(text)
    text = text.rstrip(".").strip()
    if not text:
        # A rule with no condition always matches: an empty all is true.
        return {"all": []}

    # "it is not the case that [X]" - the negation covers only X, even when
    # X sits inside a larger group.
    if text.lower().startswith("it is not the case that"):
        remainder = text[len("it is not the case that"):].strip()
        inner = _bracketed_run(remainder)
        if inner is not None and len(inner) == 1:
            return {"not": _parse_condition(inner[0], depth + 1)}
        # The negation may cover a whole bracketed group.
        if inner is not None and len(inner) > 1:
            return {
                "not": {
                    "all": [_parse_condition(child, depth + 1) for child in inner]
                }
            }

    # A leading negation covers the whole group it introduces.
    negation = _NEGATION.search(text)
    if negation:
        inner = text[negation.end():].strip()
        return {"not": _parse_condition(inner, depth + 1)}

    # "and on top of both of those either C or D": the condition that sits
    # on top of the ones already stated is ANDed with them.
    on_top = _ON_TOP_OF.search(text)
    if on_top:
        head = text[: on_top.start()].strip().rstrip(",").strip()
        tail = text[on_top.end():].strip().lstrip(",").strip()
        head_condition = _parse_condition(head, depth + 1) if head else {"all": []}
        tail_condition = _parse_condition(tail, depth + 1)
        return {"all": [head_condition, tail_condition]}

    # "either ... or ..." -> any of two.
    joins = _find_join_positions(text, protect=_fact_span(text))
    if joins:
        # Take the shallowest split: split at the last top-level "or" first
        # (either/or), otherwise at the first top-level "and".
        or_joins = [pos for pos, word in joins if word == "or"]
        and_joins = [pos for pos, word in joins if word == "and"]
        if or_joins and (not and_joins or min(or_joins) < min(and_joins)):
            cut = min(or_joins)
            left = text[:cut]
            right = text[cut + 2:]
            return {"any": [
                _parse_condition(left, depth + 1),
                _parse_condition(right, depth + 1),
            ]}
        if and_joins:
            cut = min(and_joins)
            left = text[:cut]
            right = text[cut + 3:]
            return {"all": [
                _parse_condition(left, depth + 1),
                _parse_condition(right, depth + 1),
            ]}

    return _parse_leaf(text)


def _parse_condition_list(children: list[str], kind: str, depth: int) -> dict:
    """Build a group of the given kind from a list of conditions."""
    return {kind: [_parse_condition(child, depth + 1) for child in children]}


def _split_group_body(body: str) -> list[str]:
    """Split the inside of "all of these: ..." / "any one of these: ...".

    The desk says a spoken list: elements separated by commas or semicolons,
    sometimes with a final "and". Every element is one condition.
    """
    # "all of an empty list of conditions are met" - an empty all is true.
    if re.search(r"\ban?\s*empty\s+list\b", body, re.I):
        return []
    # "the amount is one of an empty list of values" - an empty list.
    if re.search(r"\ban?\s*empty\s+list\s+of\s+values\b", body, re.I):
        return [body]

    pieces = _split_top_level(body, ";")
    if len(pieces) == 1:
        pieces = _split_top_level(body, ",")
    children: list[str] = []
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        # A piece that opens its own group ("either ... or ...") keeps its
        # joins: they belong to the nested group, not to this list.
        if re.match(
            r"^\s*(and\s+|or\s+)?(either|both|any one of|all of these)\b",
            piece,
            re.I,
        ):
            children.append(piece)
            continue
        # "a, b and c": the trailing "and" joins the last two elements.
        joins = _find_join_positions(piece, protect=_fact_span(piece))
        if joins:
            cut, word = joins[-1]
            left = piece[:cut].strip()
            right = piece[cut + len(word):].strip()
            if left and right:
                children.append(left)
                children.append(right)
                continue
        children.append(piece)
    return [child for child in children if child]


def _parse_leaf(text: str) -> dict:
    """Parse a single comparison leaf.

    The desk names the fact by its meaning, and the fact can sit anywhere in
    the leaf. The comparison (operator and value) can sit on either side of
    it:

      "the amount is 50000 Taka or more"      -> event.amount gte 50000
      "the customer's latest SIM swap was 60 minutes ago or less"
                                              -> f.mins_since_sim_swap lte 60
      "the account has already sent 1 or more outgoing payments ...
       in the 10 minutes before this one"     -> f.out_count_10m gte 1
      "the customer has failed to log in 2 or more times in the 45 minutes"
                                              -> f.failed_logins_45m gte 2

    So: find the fact phrase, then find the operator and the number that go
    with it, wherever they are.
    """
    text = _normalise(text).strip().rstrip(".").strip()
    # The desk often enumerates the kinds it counts: "outgoing payments
    # (transfers, MFS cash-outs, card payments or bill payments)". Removing
    # the enumeration leaves the fact phrase intact.
    text = _strip_parenthetical(text)
    lowered = text.lower()

    found = _find_fact(lowered, text)
    if found is None:
        raise CompilationError(f"unknown fact: {text!r}")
    keyword, fact_start, fact_end = found

    before = text[:fact_start].strip().rstrip(",").strip()
    after = text[fact_end:].strip().rstrip(",").strip()

    operator, operator_offset, operator_len = _find_operator(after)
    value_text = ""
    prefix = ""
    if operator is not None:
        # The number may sit before the operator ("was 60 minutes ago or
        # less", "sent 1 or more"), so both sides are kept.
        prefix = after[:operator_offset].strip()
        value_text = after[operator_offset + operator_len:].strip()
        # A copula ("is") is not part of the value, but a type marker may
        # follow it: "the amount is the string "7000"".
        if prefix.lower() in ("is", "was", "were"):
            prefix = ""
        else:
            typed_prefix = re.match(
                r"^(is|was|were)\s+(the\s+(?:number|string|boolean)\s+.+)$",
                prefix,
                re.I,
            )
            if typed_prefix is not None:
                prefix = typed_prefix.group(2).strip()
        # The type marker may follow the copula instead of the fact:
        # "is the string "7000"".
        if not prefix:
            typed_value = re.match(
                r"^the\s+(number|string|boolean)\s+(.+)$", value_text, re.I
            )
            if typed_value is not None:
                prefix = typed_value.group(0).strip()
                value_text = ""
    else:
        # The comparison may live entirely before the fact phrase.
        operator, operator_offset, operator_len = _find_operator(before)
        if operator is not None:
            prefix = before[:operator_offset].strip()
            value_text = before[operator_offset + operator_len:].strip()
        else:
            # A boolean fact may be said without an operator at all:
            # "it's a transfer to a payee they have never paid before".
            if _is_boolean_fact(keyword):
                return {"fact": keyword, "op": "eq", "value": True}
            raise CompilationError(f"no operator in leaf: {text!r}")

    # The count may sit before the fact phrase itself: "the account has
    # already sent 1 or more outgoing payments ... in the 10 minutes".
    if not prefix and not value_text:
        lead = _leading_count(before)
        if lead is not None:
            prefix = lead

    if operator == "is_missing":
        return {"fact": keyword, "op": "is_missing", "value": None}

    if operator in ("in", "not_in", "contains_any"):
        # The list may be introduced with a colon:
        # "contains any of these, ignoring case: "a", "b"".
        # The operator phrase itself may carry the colon: "is one of these: A".
        value_text = re.sub(
            r"^\s*(?:,?\s*ignoring\s+case)?\s*:\s*", "", value_text, flags=re.I
        )
        value_text = re.sub(r"^\s*these\s*:\s*", "", value_text, flags=re.I)
        if re.search(r"\ban?\s*empty\s+list\s+of\s+values\b", value_text, re.I):
            return {"fact": keyword, "op": operator, "value": []}
        items = _split_list_items(value_text)
        values = [_parse_literal(item) for item in items]
        return {"fact": keyword, "op": operator, "value": values}

    # The desk may name the type of the value when it differs from the
    # fact's: "the amount is the string "7000"".
    typed = re.match(r"^\s*the\s+(number|string|boolean)\s+(.+)$", prefix, re.I)
    if typed is not None:
        marker = typed.group(1).lower()
        raw_value = typed.group(2).strip()
        if marker == "string":
            if raw_value.startswith('"') and raw_value.endswith('"'):
                return {"fact": keyword, "op": operator, "value": raw_value[1:-1]}
            return {"fact": keyword, "op": operator, "value": raw_value}
        if marker == "number":
            number = _extract_numeric_value(raw_value)
            if number is None:
                raise CompilationError(f"no value in leaf: {text!r}")
            return {"fact": keyword, "op": operator, "value": number}
        if marker == "boolean":
            lowered_value = raw_value.lower()
            if lowered_value in ("true", "false"):
                return {
                    "fact": keyword,
                    "op": operator,
                    "value": lowered_value == "true",
                }

    # The value is the number the operator compares against. The desk puts
    # it right before the operator ("was 60 minutes ago or less", "sent 1 or
    # more") or right after it ("is at least 50000").
    value = _extract_numeric_value(prefix)
    if value is None:
        value = _extract_numeric_value(value_text)
    if value is None:
        raise CompilationError(f"no value in leaf: {text!r}")
    return {"fact": keyword, "op": operator, "value": value}


def _extract_numeric_value(value_text: str) -> Any | None:
    """Pull the compared number out of the text around the operator.

    The first number in the segment is the compared one: the window that
    follows ("in the 10 minutes before this one") comes later.
    """
    text = value_text.strip()
    if not text:
        return None

    # The desk may put the window qualifier before the number:
    # "in the 45 minutes before this event 2 or more". Drop it.
    text = _strip_trailing_qualifier(text)
    text = _strip_leading_qualifier(text)

    # A quoted value: "the merchant category is "GROCERY"".
    if text.startswith('"'):
        closing = text.find('"', 1)
        if closing != -1:
            return text[1:closing]

    # Booleans: "whether the login succeeded is true".
    if text.lower() in ("true", "false"):
        return text.lower() == "true"

    # Numbers are always digits; the desk may add a unit word.
    number_match = re.search(r"-?\d+", text)
    if number_match:
        return _parse_literal(number_match.group(0))

    # A bare enum value: "the rail is RTGS".
    literal = _parse_literal(text)
    if isinstance(literal, str):
        return literal
    return None


def _strip_leading_qualifier(text: str) -> str:
    """Drop a window qualifier that sits in front of the compared number."""
    stripped = re.sub(
        r"^\s*(?:in|within|during)\s+the\s+\d+\s+minutes?\s+before\s+"
        r"(?:this\s+(?:event|one|payment|transaction)|it)\s*",
        "",
        text,
        flags=re.I,
    )
    if stripped != text:
        return stripped.strip()
    stripped = re.sub(
        r"^\s*(?:in|within|during)\s+the\s+last\s+\d+\s+minutes?\s*",
        "",
        text,
        flags=re.I,
    )
    return stripped.strip()


# Facts whose value is a boolean: the desk may state them without any
# operator ("it's a transfer to a payee they have never paid before").
_BOOLEAN_FACTS = {
    "counterparty.is_new",
    "counterparty.confirmed_fraud",
    "txn.geo_is_home",
    "event.success",
}


def _is_boolean_fact(keyword: str) -> bool:
    return keyword in _BOOLEAN_FACTS


def _leading_count(text: str) -> str | None:
    """Find a count that sits at the end of the text before the fact.

    "the account has already sent 1" -> "1"
    """
    match = None
    for candidate in re.finditer(r"-?\d+", text):
        match = candidate
    if match is None:
        return None
    return match.group(0)


def _strip_parenthetical(text: str) -> str:
    """Remove a parenthetical enumeration: "payments (a, b or c)".

    The removed text is replaced by a single space so that word boundaries
    stay intact and offsets after it do not shift.
    """
    return re.sub(r"\s+", " ", re.sub(r"\s*\([^)]*\)", " ", text)).strip()


# Closers the desk puts at the end of a spoken group.
_GROUP_CLOSERS = re.compile(
    r"\s*,?\s*\b(?:are\s+met|is\s+met|is\s+true|are\s+true|hold|holds)\b\s*$",
    re.I,
)


def _strip_group_closer(text: str) -> str:
    """Drop the closing words of a spoken group."""
    return _GROUP_CLOSERS.sub("", text).strip().rstrip(",").strip()


# Qualifiers the desk adds after a value that describe the window of the
# feature, not the comparison itself.
_TRAILING_QUALIFIERS = [
    re.compile(
        r"\s*\b(?:in|within|during)\s+the\s+\d+\s+minutes?\s+before\s+"
        r"(?:this\s+(?:event|one|payment|transaction)|it)\b.*$",
        re.I,
    ),
    re.compile(
        r"\s*\b(?:in|within|during)\s+the\s+last\s+\d+\s+minutes?\b.*$", re.I
    ),
    re.compile(r"\s*\btimes?\b\s*(?:in\s+.*)?$", re.I),
    re.compile(r"\s*\bago\b\s*$", re.I),
]


def _strip_trailing_qualifier(value_text: str) -> str:
    """Drop a window qualifier that follows the compared value."""
    for pattern in _TRAILING_QUALIFIERS:
        stripped = pattern.sub("", value_text).strip()
        if stripped != value_text and stripped:
            return stripped
    return value_text


def _find_operator(after: str) -> tuple[str | None, int, int]:
    """Locate the operator in the text that follows the fact.

    A trailing boundary ("50000 Taka or more") is the operator, not the
    copula in front of it. A bare copula ("is") is only the operator when
    nothing more specific follows it.

    Returns (operator, offset, length).
    """
    lowered = after.lower()

    # The list operators come first: "is one of these: 60 or more" is an `in`
    # over one value, not a `gte` on 60.
    for phrase, op in _LIST_OPERATOR_PHRASES:
        idx = lowered.find(phrase)
        if idx != -1:
            return op, idx, len(phrase)

    # A trailing boundary phrase wins over a copula in front of it.
    for pattern, op in _SUFFIX_BOUNDARIES:
        match = pattern.search(after)
        if match:
            return op, match.start(), match.end() - match.start()

    candidates: list[tuple[int, int, str]] = []
    for phrase, op in _OPERATOR_PHRASES:
        idx = lowered.find(phrase)
        if idx == -1:
            continue
        candidates.append((idx, -len(phrase), op))
    if not candidates:
        return None, 0, 0
    candidates.sort()
    pos, neg_len, operator = candidates[0]
    operator_len = -neg_len

    # At the same position the longest phrase wins: "is missing or null"
    # beats a bare "is".
    best_at_pos = [item for item in candidates if item[0] == pos]
    if len(best_at_pos) > 1:
        _p, neg_len, operator = best_at_pos[0]
        operator_len = -neg_len

    # A bare copula that is followed by a more specific operator is not the
    # operator: the specific one is.
    if operator == "eq" and lowered[pos: pos + operator_len] in ("is", "was", "were"):
        rest = lowered[pos + operator_len:]
        for phrase, op in _OPERATOR_PHRASES:
            if op in ("eq", "neq"):
                continue
            stripped = rest.lstrip()
            if stripped.startswith(phrase):
                skip = len(rest) - len(stripped)
                return op, pos + operator_len + skip, len(phrase)
    return operator, pos, operator_len


# The operators that take a list of values. They are looked for before the
# numeric boundaries, because a list may hold a boundary word as a value.
_LIST_OPERATOR_PHRASES: list[tuple[str, str]] = [
    ("contains any of these, ignoring case", "contains_any"),
    ("contains any of these ignoring case", "contains_any"),
    ("contains any of these", "contains_any"),
    ("contains any of", "contains_any"),
    ("is none of these", "not_in"),
    ("is none of", "not_in"),
    ("is one of these", "in"),
    ("is one of", "in"),
]


# Boundary phrases the desk may put *after* the number instead of before it.
_SUFFIX_BOUNDARIES = [
    (re.compile(r"\s*\bor\s+more\s*$", re.I), "gte"),
    (re.compile(r"\s*\bor\s+less\s*$", re.I), "lte"),
    (re.compile(r"\s*\band\s+above\s*$", re.I), "gte"),
    (re.compile(r"\s*\band\s+below\s*$", re.I), "lte"),
    (re.compile(r"\s*\bor\s+greater\s*$", re.I), "gte"),
    (re.compile(r"\s*\bor\s+fewer\s*$", re.I), "lte"),
]


def _find_fact(lowered: str, original: str) -> tuple[str, int, int] | None:
    """Locate the fact phrase inside a leaf.

    Returns (keyword, start_offset, end_offset) in the original text, or
    None when no keyword of the table fits.

    The desk names every fact by its meaning, with enough detail that exactly
    one keyword fits (Rule Language 1.7). Longer phrases win, so "the number
    of failed logins in the 45 minutes before this event" is not read as the
    shorter "the number of failed logins".

    The desk often enumerates the kinds it counts in brackets: "the number of
    outgoing payments (transfers, MFS cash-outs, card payments or bill
    payments) in the 10 minutes before this one". The phrase table stores
    both spellings, so both are tried.
    """
    best: tuple[int, str, int] | None = None  # (length, keyword, start)

    # The leaf text has already had its parenthetical enumeration removed,
    # so each stored phrase is tried in both forms: as written and with the
    # enumeration stripped.
    for phrase, keyword in FACT_PHRASES:
        for candidate in _phrase_forms(phrase):
            start = lowered.find(candidate)
            if start == -1:
                continue
            # A phrase must stand on its own: not glued to a word before or
            # after.
            end = start + len(candidate)
            before = lowered[start - 1] if start > 0 else " "
            after = lowered[end] if end < len(lowered) else " "
            if before.isalnum() or (after.isalnum() and after != "_"):
                continue
            if best is None or len(candidate) > best[0]:
                best = (len(candidate), keyword, start)

    if best is None:
        return None
    length, keyword, start = best
    return keyword, start, start + length


def _phrase_forms(phrase: str) -> list[str]:
    """The spellings of a stored phrase that may appear in a leaf.

    The desk may or may not enumerate the kinds a feature counts, so both
    "the number of outgoing payments (transfers, ...) from the same account"
    and "the number of outgoing payments from the same account" are tried.
    """
    forms: list[str] = []
    plain = re.sub(r"\s+", " ", phrase.strip())
    if plain:
        forms.append(plain.lower())
    stripped = re.sub(r"\s+", " ", _strip_parenthetical(plain)).strip()
    if stripped and stripped != plain:
        forms.append(stripped.lower())
    return forms


def _match_fact(text: str) -> str | None:
    """Map a spoken fact phrase to its keyword (whole-text match)."""
    lowered = _lower(_normalise(text)).strip().rstrip(",").strip()
    found = _find_fact(lowered, text)
    return found[0] if found else None


def _collect_facts(condition: dict, into: set[str]) -> None:
    if "fact" in condition:
        into.add(condition["fact"])
    elif "all" in condition:
        for child in condition["all"]:
            _collect_facts(child, into)
    elif "any" in condition:
        for child in condition["any"]:
            _collect_facts(child, into)
    elif "not" in condition:
        _collect_facts(condition["not"], into)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _compile_text(text: str) -> tuple[dict, dict, bool]:
    """English -> (when, then, stop), trying three readings in order.

    1. The structured reader (structured.py): the desk's bracketed
       conventions of Rule Language 1.7, every fact a keyword of the table.
    2. The free-prose reader of this module, for wordings such as Night 0's
       "three things come together: ...".
    3. The structured reading again, now allowing phrases the table does not
       define. They compile to x.* facts that always read as missing
       (Rule Language 1.6 item 5) instead of failing the whole ruleset.
    """
    from .structured import compile_structured  # noqa: PLC0415 - import cycle

    structured = None
    structured_error = ""
    try:
        compiled, undefined = compile_structured("", text)
        structured = (compiled["when"], compiled["then"], compiled["stop"])
        if not undefined:
            return structured
    except CompilationError as exc:
        structured_error = str(exc)

    try:
        condition_part, outcome_part = _split_outcome(text)
        then, stop = _parse_outcome(outcome_part, full_text=text)
        when = _parse_condition(condition_part)
        return when, then, stop
    except Exception as exc:  # noqa: BLE001 - any failure of the prose reader
        prose_error = str(exc)

    # The second prose reader, which knows Night 0's free wording ("the
    # customer's SIM was swapped 60 minutes ago or less", "three things come
    # together: ...").
    try:
        from .prose.parser import _compile_prose  # noqa: PLC0415

        rule = _compile_prose("", text)
        return rule["when"], rule["then"], rule["stop"]
    except Exception as exc:  # noqa: BLE001
        if structured is not None:
            return structured
        raise CompilationError(
            f"structured: {structured_error}; prose: {prose_error}; prose-2: {exc}"
        ) from exc


def compile_rule(rule: dict) -> CompiledRule:
    """Compile one rule dict into a CompiledRule.

    Raises CompilationError when the text cannot be turned into an exact rule.
    """
    rule_id = rule.get("id")
    if not isinstance(rule_id, str) or not rule_id:
        raise CompilationError("rule has no id")

    priority = rule.get("priority", 0)
    if not isinstance(priority, int) or isinstance(priority, bool):
        raise CompilationError("rule has a bad priority")

    enabled = rule.get("enabled", True)
    if not isinstance(enabled, bool):
        raise CompilationError("rule has a bad enabled flag")

    text = rule.get("text")
    if not isinstance(text, str) or not text.strip():
        raise CompilationError("rule has no text")

    when, then, stop = _compile_text(text)

    if then["decision"] not in DECISIONS:
        raise CompilationError("bad decision")
    if then["reason"] not in ALL_REASONS:
        raise CompilationError("bad reason")

    facts_used: set[str] = set()
    _collect_facts(when, facts_used)

    return CompiledRule(
        id=rule_id,
        priority=priority,
        enabled=enabled,
        when=when,
        then=then,
        stop=stop,
        facts_used=facts_used,
    )


def compile_ruleset(ruleset: dict) -> list[CompiledRule]:
    """Compile a whole ruleset, in evaluation order (priority, then id)."""
    if not isinstance(ruleset, dict):
        raise CompilationError("ruleset is not an object")
    rules = ruleset.get("rules")
    if not isinstance(rules, list):
        raise CompilationError("ruleset has no rules list")

    compiled = [compile_rule(rule) for rule in rules]
    compiled.sort(key=lambda rule: (rule.priority, rule.id))
    return compiled
