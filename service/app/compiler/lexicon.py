"""The desk's vocabulary.

Rule Language 1.7: the wording is free, but the *meaning* is fixed. Every
meaning maps to exactly one keyword of the table. This module holds the
deterministic phrase -> keyword mapping used by the linker.

Each entry is (keyword, matcher). A matcher is either a regex string (compiled
case-insensitively) or a callable taking the normalised text.

Order matters: the first entry that matches wins, so more specific patterns
come first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Pattern

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

#: The four kinds the desk always names together for an outgoing payment.
_OUTGOING = r"(?:transfers?|mfs cash-?outs?|card payments?|bill payments?)"


@dataclass(frozen=True)
class Phrase:
    """One meaning the desk can express, and the keyword it means."""

    keyword: str
    pattern: Pattern[str]
    #: When set, the keyword's window is fixed by the phrase (e.g. "in the last
    #: 45 minutes"), overriding the keyword's own window.
    window: int | None = None
    #: Optional named capture for the numeric threshold, e.g. "60 minutes ago
    #: or less" -> 60.
    threshold: str | None = None


def _re(pattern: str) -> Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


def _phrase(keyword: str, pattern: str, window: int | None = None, threshold: str | None = None) -> Phrase:
    return Phrase(keyword=keyword, pattern=_re(pattern), window=window, threshold=threshold)


# ---------------------------------------------------------------------------
# Feature phrases
#
# Ordered most-specific first: a phrase that names a window (e.g. "45 minutes")
# must beat the generic "failed logins" phrase, because the window is part of
# the keyword.
# ---------------------------------------------------------------------------

FEATURE_PHRASES: list[Phrase] = [
    # -- outgoing payment counts / sums ------------------------------------
    _phrase(
        "f.out_count_{w}m",
        rf"(?:number of|count of|how many)\s+(?:outgoing payments?|{_OUTGOING})\b",
        threshold="window",
    ),
    _phrase(
        "f.out_sum_{w}m",
        rf"(?:sum|total(?: amount)?)\s+(?:of\s+)?(?:the\s+)?(?:outgoing payments?|{_OUTGOING})",
        threshold="window",
    ),
    _phrase("f.out_sum_30m_inc", rf"(?:sum|total(?: amount)?)\s+(?:of\s+)?(?:the\s+)?(?:outgoing payments?|{_OUTGOING})"),
    _phrase("f.out_new_sum_90m", rf"(?:sum|total(?: amount)?)\s+(?:of\s+)?(?:the\s+)?(?:transfers?)"),
    _phrase("f.out_cnt_60m", rf"(?:number of|count of|how many)\s+(?:outgoing payments?|{_OUTGOING})"),
    # -- card payments -----------------------------------------------------
    _phrase("f.card_count_10m", r"(?:number of|count of|how many)\s+(?:card payments?)"),
    _phrase("f.card_cnt_5m", r"(?:number of|count of|how many)\s+(?:card payments?)"),
    _phrase("f.card_txn_15m", r"(?:number of|count of|how many)\s+(?:card payments?)"),
    _phrase("f.card_30m", r"(?:number of|count of|how many)\s+(?:card payments?)"),
    _phrase("f.card_max_120m", r"(?:largest|highest|biggest)\s+(?:card payment(?: amount)?)"),
    _phrase("f.card_max_30m", r"(?:largest|highest|biggest)\s+(?:card payment(?: amount)?)"),
    _phrase("f.small_card_10m", r"(?:number of|count of|how many)\s+(?:card payments?)\s+of\s+at\s+most\s+100"),
    # -- cash-outs ---------------------------------------------------------
    _phrase("f.cashouts_10m", r"(?:number of|count of|how many)\s+(?:mfs cash-?outs?)"),
    _phrase("f.cash_count_60m", r"(?:number of|count of|how many)\s+(?:mfs cash-?outs?)"),
    _phrase("f.cash_max_45m", r"(?:largest|highest|biggest)\s+(?:mfs cash-?out(?: amount)?)"),
    # -- bills -------------------------------------------------------------
    _phrase("f.bills_20m", r"(?:number of|count of|how many)\s+(?:bill payments?)"),
    # -- failed logins -----------------------------------------------------
    _phrase(
        "f.failed_logins_{w}m",
        r"(?:failed to log in|failed logins?|unsuccessful logins?|logins? that failed)",
        threshold="window",
    ),
    _phrase("f.failed_25m", r"(?:failed to log in|failed logins?|unsuccessful logins?)"),
    # -- device ------------------------------------------------------------
    _phrase("f.dev_fail_30m", r"(?:number of|count of|how many)\s+(?:failed logins?|logins?)"),
    _phrase("f.dev_big_60m", r"(?:number of|count of|how many)\s+(?:transfers?|mfs cash-?outs?)"),
    _phrase("f.dev_people_60m", r"(?:number of|count of|how many)\s+(?:different|distinct)\s+(?:people|customers|persons)"),
    _phrase("f.devices_60m", r"(?:number of|count of|how many)\s+(?:different|distinct)\s+devices?"),
    # -- distinct senders / payers -----------------------------------------
    _phrase("f.senders_15m", r"(?:number of|count of|how many)\s+(?:different|distinct)\s+(?:senders?|accounts?)"),
    _phrase("f.senders_to_cp_60m", r"(?:number of|count of|how many)\s+(?:different|distinct)\s+(?:senders?|accounts?)"),
    _phrase("f.payers_60m", r"(?:number of|count of|how many)\s+(?:different|distinct)\s+(?:payers?|accounts?)"),
    _phrase("f.cp_senders_30m", r"(?:number of|count of|how many)\s+(?:different|distinct)\s+(?:senders?|accounts?)"),
    # -- agents ------------------------------------------------------------
    _phrase("f.agents_90m", r"(?:number of|count of|how many)\s+(?:different|distinct)\s+(?:mfs )?agents?"),
    # -- other sums --------------------------------------------------------
    _phrase("f.cust_amt_60m", r"(?:sum|total(?: amount)?)\s+(?:of\s+)?(?:the\s+)?(?:transfers?|logins?)"),
    # -- transfer max ------------------------------------------------------
    _phrase("f.tr_max_60m", r"(?:largest|highest|biggest)\s+(?:transfer(?: amount)?)"),
    # -- mins since --------------------------------------------------------
    _phrase("f.mins_since_sim_swap", r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+)?sim\s+swap)"),
    _phrase("f.mins_since_login", r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+)?(?:successful\s+)?login)"),
    _phrase("f.mins_since_fail", r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+)?failed\s+login)"),
    _phrase("f.mins_since_out", r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+)?outgoing payment)"),
    _phrase("f.mins_since_reset", r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+)?password\s+reset)"),
    _phrase("f.mins_since_device_change", r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+)?device\s+change)"),
    # -- last values -------------------------------------------------------
    _phrase("f.last_memo", r"(?:memo|note|reference|purpose)\s+(?:of\s+)?(?:the\s+)?(?:latest|last|previous)\s+(?:earlier\s+)?transfer"),
    _phrase("f.last_out_memo", r"(?:memo|note|reference|purpose)\s+(?:of\s+)?(?:the\s+)?(?:latest|last|previous)\s+(?:earlier\s+)?(?:outgoing payment|transfer|mfs cash-?out)"),
    _phrase("f.last_reset_method", r"(?:method|way)\s+(?:of\s+)?(?:the\s+)?(?:latest|last|previous)\s+(?:earlier\s+)?password\s+reset"),
    _phrase("f.new_device", r"(?:new\s+device)(?:\s+(?:of|from)\s+(?:the\s+)?(?:latest|last|previous)\s+(?:earlier\s+)?device\s+change)?"),
]


# ---------------------------------------------------------------------------
# Built-in fact phrases
# ---------------------------------------------------------------------------

BUILTIN_PHRASES: list[Phrase] = [
    _phrase("counterparty.mins_since_beneficiary_add", r"(?:minutes?\s+since\s+(?:the\s+)?(?:last|latest|most\s+recent)?\s*beneficiary\s+add)"),
    _phrase("counterparty.mins_since_beneficiary_add", r"(?:since\s+(?:the\s+)?customer\s+(?:last\s+)?added\s+(?:this\s+)?(?:payee|beneficiary))"),
    _phrase("counterparty.confirmed_fraud", r"(?:payee|beneficiary|counterparty)\s+(?:is\s+)?(?:a\s+)?(?:confirmed\s+)?(?:fraudster|fraud)"),
    _phrase("counterparty.confirmed_fraud", r"(?:confirmed\s+fraud(?:ster)?\s+(?:payee|counterparty))"),
    _phrase("counterparty.first_seen_days", r"(?:how\s+many\s+days\s+ago.*?(?:first\s+paid|first\s+seen))"),
    _phrase("counterparty.first_seen_days", r"(?:days\s+since.*?(?:first\s+paid|first\s+seen))"),
    _phrase("counterparty.is_new", r"(?:payee|beneficiary|counterparty)\s+(?:this\s+customer\s+)?(?:has\s+never\s+been\s+paid|they\s+have\s+never\s+paid|has\s+never\s+paid)"),
    _phrase("counterparty.is_new", r"(?:never\s+paid\s+(?:this\s+|that\s+)?(?:payee|beneficiary))"),
    _phrase("counterparty.is_new", r"(?:payee|beneficiary)\s+.*?never\s+(?:been\s+)?paid\s+before"),
    _phrase("counterparty.is_new", r"(?:a\s+)?(?:payee|beneficiary)\s+(?:this\s+customer\s+)?(?:has\s+never\s+paid\s+before|never\s+paid\s+before)"),
    _phrase("counterparty.is_new", r"(?:is\s+)?(?:a\s+)?new\s+payee"),
    _phrase("txn.amount_pct_of_monthly_avg", r"(?:amount\s+as\s+a\s+(?:percentage|percent)\s+of.*?monthly)"),
    _phrase("txn.amount_pct_of_monthly_avg", r"(?:percentage\s+of.*?average\s+monthly)"),
    _phrase("txn.geo_is_home", r"(?:geo(?:graphy)?\s+is\s+(?:exactly\s+)?(?:the\s+)?(?:same\s+as\s+)?(?:the\s+)?home\s+(?:city|geo))"),
    _phrase("txn.geo_is_home", r"(?:made\s+from\s+(?:the\s+)?(?:customer'?s?\s+)?home\s+(?:city|geo))"),
    _phrase("txn.geo_is_home", r"(?:in\s+(?:the\s+)?home\s+geo)"),
    _phrase("txn.hour", r"(?:hour\s+of\s+the\s+day|hour\s+a\s+clock\s+in\s+Dhaka|clock\s*hour)"),
    _phrase("account.balance", r"(?:available\s+balance|balance\s+(?:of|from|left))"),
]


# ---------------------------------------------------------------------------
# Event-field phrases (event.<path>)
# ---------------------------------------------------------------------------

EVENT_FIELD_PHRASES: list[Phrase] = [
    _phrase("event.amount", r"(?:the\s+)?amount(?:\s+of\s+(?:the|this)\s+(?:payment|transfer|cash-?out))?"),
    _phrase("event.rail", r"(?:transfer\s+)?rail"),
    _phrase("event.rail", r"(?:sent|made)\s+by\s+(?:NPSB|BEFTN|RTGS|INTERNAL)"),
    _phrase("event.memo", r"(?:memo|note|reference|purpose)(?:\s+on\s+(?:the|this)\s+(?:payment|transfer))?"),
    _phrase("event.customer.id", r"(?:the\s+)?customer(?:'s)?\s+(?:id|identifier)"),
    _phrase("event.customer.segment", r"(?:customer'?s?\s+)?segment"),
    _phrase("event.customer.age_band", r"(?:age\s+band|age\s+group|age\s+range)"),
    _phrase("event.customer.account_age_days", r"(?:account\s+age|days\s+since\s+the\s+account\s+was\s+opened)"),
    _phrase("event.customer.last_active_days", r"(?:days\s+since\s+(?:the\s+customer\s+was\s+)?last\s+active)"),
    _phrase("event.customer.avg_monthly_out", r"(?:average\s+monthly\s+(?:outgoing|spend)(?:\s+amount)?)"),
    _phrase("event.customer.home_geo", r"(?:home\s+(?:city|geo|location)|usual\s+city)"),
    _phrase("event.geo", r"(?:geo(?:graphy)?|city|district)\s+(?:where\s+(?:this|the)\s+event\s+was\s+made)"),
    _phrase("event.device_id", r"(?:device(?:\s+id)?)(?:\s+used)?"),
    _phrase("event.account_id", r"(?:the\s+)?(?:customer'?s?\s+)?account(?:\s+id)?"),
    _phrase("event.agent_id", r"(?:mfs\s+)?agent(?:\s+id)?(?:\s+who\s+paid\s+the\s+cash\s+out)?"),
    _phrase("event.card_id", r"(?:card(?:\s+id)?)(?:\s+used)?"),
    _phrase("event.merchant.id", r"(?:the\s+)?merchant(?:\s+id)?"),
    _phrase("event.merchant.category", r"(?:merchant'?s?\s+)?category(?:\s+of\s+what\s+the\s+merchant\s+sells)?"),
    _phrase("event.merchant.country", r"(?:merchant'?s?\s+)?countr(?:y|ies)"),
    _phrase("event.entry_mode", r"(?:entry\s+mode|how\s+the\s+card\s+was\s+used)"),
    _phrase("event.biller_category", r"(?:biller'?s?\s+)?categor(?:y|ies)\s+of\s+the\s+bill"),
    _phrase("event.source", r"(?:who\s+paid\s+the\s+salary|source)"),
    _phrase("event.source_country", r"(?:where\s+the\s+remittance\s+came\s+from|source\s+countr(?:y|ies))"),
    _phrase("event.success", r"(?:whether\s+(?:the\s+)?login\s+(?:worked|succeeded)|login\s+succeeded)"),
    _phrase("event.old_device_id", r"(?:old\s+device|device\s+before\s+the\s+change)"),
    _phrase("event.new_device_id", r"(?:new\s+device|device\s+after\s+the\s+change)"),
    _phrase("event.method", r"(?:method|how\s+the\s+password\s+was\s+reset)"),
    _phrase("event.beneficiary.account_id", r"(?:beneficiary'?s?\s+)?account(?:\s+id)?(?:\s+added\s+as\s+a\s+(?:payee|beneficiary))?"),
    _phrase("event.beneficiary.bank", r"(?:beneficiary'?s?\s+)?bank"),
    _phrase("event.beneficiary.name", r"(?:beneficiary'?s?\s+)?name"),
    _phrase("event.counterparty.account_id", r"(?:payee'?s?\s+)?account(?:\s+id)?(?:\s+of\s+the\s+payee)?"),
    _phrase("event.counterparty.bank", r"(?:payee'?s?\s+)?bank"),
    _phrase("event.counterparty.name", r"(?:payee'?s?\s+)?name"),
    _phrase("event.counterparty.first_seen", r"(?:first\s+seen|first\s+paid)(?:\s+date)?"),
    _phrase("event.ref_seq", r"(?:seq(?:uence)?\s+(?:of\s+the\s+)?earlier\s+event)"),
    _phrase("event.verdict", r"(?:verdict)"),
]


# ---------------------------------------------------------------------------
# Outcome vocabulary
# ---------------------------------------------------------------------------

#: Decision words -> decision.
DECISION_WORDS: list[tuple[Pattern[str], str]] = [
    (_re(r"\bhold\s+it\b|\bhold\s+the\s+(?:payment|transaction)\b|\bput\s+it\s+on\s+hold\b"), "HOLD"),
    (_re(r"\bdecline\s+it\b|\bdecline\s+the\s+(?:payment|transaction)\b|\bdecline\b"), "DECLINE"),
    (_re(r"\bapprove\s+it\b|\bapprove\s+the\s+(?:payment|transaction)\b|\bapprove\b"), "APPROVE"),
]

#: Reason phrases -> reason code.
REASON_WORDS: list[tuple[Pattern[str], str]] = [
    (_re(r"\bas\s+an?\s+account\s+takeover\b|\baccount\s+takeover\b"), "ACCOUNT_TAKEOVER"),
    (_re(r"\bas\s+mule\s+activity\b|\bmule\s+activity\b"), "MULE_ACTIVITY"),
    (
        _re(r"\bas\s+a\s+social\s+engineering\s+scam\b|\bsocial\s+engineering\s+scam\b"),
        "SOCIAL_ENGINEERING_SCAM",
    ),
    (_re(r"\bas\s+card\s+testing\b|\bcard\s+testing\b"), "CARD_TESTING"),
    (
        _re(r"\bas\s+dormant\s+reactivation\b|\bdormant\s+reactivation\b"),
        "DORMANT_REACTIVATION",
    ),
    (_re(r"\bwith\s+no\s+fraud\s+reason\b|\bno\s+fraud\s+reason\b"), "NONE"),
]

#: "freeze the account" -> freeze is true.
FREEZE_PHRASE = _re(r"\bfreeze\s+the\s+account\b")

#: "don't check any further rules" -> stop is true.
#:
#: The desk often introduces it with a lead-in that names the match
#: ("once that matches, don't check any further rules"). The lead-in belongs
#: to the stop phrase, not to the condition.
STOP_PHRASE = _re(
    r"\bonce\s+that\s+matches\s*,?\s*don'?t\s+check\s+any\s+further\s+rules\b"
    r"|\bonce\s+that\s+matches\s*,?\s*do\s+not\s+check\s+any\s+further\s+rules\b"
    r"|\bdon'?t\s+check\s+any\s+further\s+rules\b"
    r"|\bdo\s+not\s+check\s+any\s+further\s+rules\b"
)

#: "keep checking the rest" -> stop is false.
#:
#: Like the stop phrase, the desk may introduce it with a lead-in that names
#: the match ("whether or not it matches, keep checking the rest"). The lead-in
#: belongs to the continue phrase, not to the condition.
CONTINUE_PHRASE = _re(
    r"\bwhether\s+or\s+not\s+it\s+matches\s*,?\s*keep\s+checking\s+the\s+rest\b"
    r"|\bkeep\s+checking\s+the\s+rest\b"
    r"|\bcontinue\s+checking\b"
)

# ---------------------------------------------------------------------------
# Condition vocabulary
# ---------------------------------------------------------------------------

#: "is missing or null" -> is_missing.
IS_MISSING_PHRASE = _re(r"\bis\s+missing\s+or\s+null\b|\bis\s+missing\b|\bis\s+null\b")

#: "contains any of these, ignoring case: ..." -> contains_any.
CONTAINS_ANY_PHRASE = _re(
    r"\bcontains\s+any\s+of\s+these\s*,?\s*ignoring\s+case\s*:?|\bcontains\s+any\s+of\s+these\s*:?"
)

#: "is one of ..." -> in.   "is none of ..." -> not_in.
IN_PHRASE = _re(r"\bis\s+one\s+of\b")
NOT_IN_PHRASE = _re(r"\bis\s+none\s+of\b")

#: "is not equal to" / "is something other than" -> neq.
NEQ_PHRASE = _re(r"\bis\s+not\s+equal\s+to\b|\bis\s+something\s+other\s+than\b")

#: "it is not the case that ..." -> not, said once over the group it covers.
NOT_PHRASE = _re(r"\bit\s+is\s+not\s+the\s+case\s+that\s+")

#: Grouping openers.
ALL_PHRASES = [
    _re(r"\bboth\b"),
    _re(r"\ball\s+of\s+these\s*:"),
    _re(r"\ball\s+of\s+the\s+following\s*:"),
]
ANY_PHRASES = [
    _re(r"\beither\b"),
    _re(r"\bany\s+one\s+of\s+these\s*:"),
    _re(r"\bany\s+of\s+the\s+following\s*:"),
    _re(r"\bone\s+of\s+the\s+following\s*:"),
]

#: "on top of both of those" - adds one more condition to the group the desk
#: is already in, rather than opening a new group.
CONTINUATION_PHRASE = _re(
    r"\bon\s+top\s+of\s+(?:both|all)\s+of\s+those\b"
    r"|\bin\s+addition\s+to\s+(?:both|all)\s+of\s+those\b"
    r"|\bas\s+well\s+as\s+(?:both|all)\s+of\s+those\b"
)

#: Words that end a clause without ending the whole group.
CLAUSE_BREAKS = [
    _re(r"\bon\s+top\s+of\s+(?:both|all)\s+of\s+those\b"),
    _re(r"\bin\s+addition\s+to\s+(?:both|all)\s+of\s+those\b"),
    _re(r"\bboth\s+of\s+those\b"),
    _re(r"\ball\s+of\s+those\b"),
]

#: "three things come together:" / "two things:" -> all.
COUNTED_GROUP_PHRASE = _re(r"\b(?:two|three|four|five)\s+things\b[^:]*:")

#: Boundary phrases -> comparison operator. Never vague words.
BOUNDARY_OPS: list[tuple[Pattern[str], str]] = [
    (_re(r"\bor\s+more\b|\bat\s+least\b"), "gte"),
    (_re(r"\bor\s+less\b|\bno\s+more\s+than\b"), "lte"),
    (_re(r"\bmore\s+than\b"), "gt"),
    (_re(r"\bless\s+than\b"), "lt"),
    (_re(r"\bis\s+equal\s+to\b|\bequals\b"), "eq"),
]

#: "is one of" / "is none of" handled separately (list values).
#: "was sent by RTGS" style - a plain equality on an enum value.
EQUALS_PHRASE = _re(r"\b(?:is|was|were|are|equals?|equal\s+to)\b")

#: A quoted open-text value: "Cash", "GROCERY".
QUOTED_VALUE = _re(r'"([^"]*)"')

#: A plain word value, used for enum values said in plain words.
PLAIN_ENUM_VALUES: dict[str, str] = {
    "NPSB": "NPSB",
    "BEFTN": "BEFTN",
    "RTGS": "RTGS",
    "INTERNAL": "INTERNAL",
    "STUDENT": "STUDENT",
    "SALARIED": "SALARIED",
    "BUSINESS": "BUSINESS",
    "ELDERLY": "ELDERLY",
    "EXPAT_FAMILY": "EXPAT_FAMILY",
    "GENERAL": "GENERAL",
    "18-25": "18-25",
    "26-35": "26-35",
    "36-45": "36-45",
    "46-59": "46-59",
    "60+": "60+",
    "ONLINE": "ONLINE",
    "POS": "POS",
}

#: Plain words that mean a published enum value.
ENUM_SYNONYMS: dict[str, str] = {
    # rails
    "sent by rtgs": "RTGS",
    "sent by beftn": "BEFTN",
    "sent by npsb": "NPSB",
    "sent internally": "INTERNAL",
    "internal transfer": "INTERNAL",
    "rtgs": "RTGS",
    "beftn": "BEFTN",
    "npsb": "NPSB",
    "internal": "INTERNAL",
    # segments
    "students": "STUDENT",
    "student customers": "STUDENT",
    "salaried customers": "SALARIED",
    "salaried people": "SALARIED",
    "salaried": "SALARIED",
    "business customers": "BUSINESS",
    "business": "BUSINESS",
    "elderly customers": "ELDERLY",
    "elderly": "ELDERLY",
    "expat families": "EXPAT_FAMILY",
    "expat family": "EXPAT_FAMILY",
    "general customers": "GENERAL",
    "general": "GENERAL",
    # age bands
    "18 to 25": "18-25",
    "aged 18 to 25": "18-25",
    "26 to 35": "26-35",
    "aged 26 to 35": "26-35",
    "36 to 45": "36-45",
    "aged 36 to 45": "36-45",
    "46 to 59": "46-59",
    "aged 46 to 59": "46-59",
    "60 or more": "60+",
    "aged 60 or more": "60+",
    "60 or older": "60+",
    # entry modes
    "online": "ONLINE",
    "in a store": "POS",
    "in person": "POS",
    "at a point of sale": "POS",
    "point of sale": "POS",
    "pos": "POS",
}

#: "aged 60 or more" -> "60+"; handled above, but keep the raw form too.
AGE_BAND_RE = _re(r"\baged\s+(18-25|26-35|36-45|46-59|60\+)\b")
