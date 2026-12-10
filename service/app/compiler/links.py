"""Semantic linking of an English phrase to a keyword of the table.

Rule Language 1.7 says the desk names everything *by its meaning*, and that
every such meaning fits exactly one keyword. The wording changes from rule to
rule, so this module matches on the *shape* of a meaning rather than on an
exact sentence.

Each pattern below is a regular expression over a normalised phrase. The first
match wins, so the more specific patterns come first.
"""

from __future__ import annotations

import re
from typing import Pattern

from ..keywords import FEATURE_NAMES


def _c(pattern: str) -> Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# ---------------------------------------------------------------------------
# Feature meanings
# ---------------------------------------------------------------------------

#: The four kinds the desk always names together for an outgoing payment.
_OUT = r"(?:outgoing\s+payments?|transfers?|mfs\s+cash-?outs?|card\s+payments?|bill\s+payments?)"

#: "in the last 45 minutes" / "in the 45 minutes before this one"
_WINDOW = re.compile(
    r"(?:in\s+the\s+(?:last|past|previous)\s+(\d+)\s+minutes?"
    r"|(?:in|within|during)\s+the\s+(\d+)\s+minutes?"
    r"|(?:over\s+the\s+last|past\s+the\s+last)\s+(\d+)\s+minutes?"
    r"|in\s+the\s+(\d+)\s+minutes?\s+before)",
    re.IGNORECASE,
)

#: "60 minutes ago or less" / "at least 60 minutes ago" - the SIM-swap style.
_AGO_WINDOW = re.compile(
    r"(\d+)\s+minutes?\s+ago\s+or\s+less"
    r"|(?:at\s+least|no\s+more\s+than|up\s+to)\s+(\d+)\s+minutes?\s+ago"
    r"|(?:within|less\s+than)\s+(\d+)\s+minutes?",
    re.IGNORECASE,
)


def _window_minutes(phrase: str) -> int | None:
    """The number of minutes a window clause names, if any."""
    for pattern in (_WINDOW, _AGO_WINDOW):
        m = pattern.search(phrase)
        if m:
            for group in m.groups():
                if group:
                    return int(group)
    return None


# ---------------------------------------------------------------------------
# Semantic patterns: (compiled regex, keyword template)
#
# A keyword template may contain {w}, filled with the window the phrase names.
# The window may also come from the keyword template itself (e.g. 45m).
# ---------------------------------------------------------------------------

_SEMANTIC_PATTERNS: list[tuple[Pattern[str], str]] = [
    # -- mins since -------------------------------------------------------
    # "the customer's SIM was swapped 60 minutes ago" -> f.mins_since_sim_swap
    (
        _c(
            r"sim\s+(?:card\s+)?(?:was\s+|has\s+been\s+|got\s+|been\s+)?"
            r"(?:swapped|replaced|changed)"
        ),
        "f.mins_since_sim_swap",
    ),
    (
        # "the customer's latest SIM swap was 60 minutes ago"
        _c(
            r"(?:latest|last|most\s+recent)\s+sim\s+(?:card\s+)?"
            r"(?:swap|replacement|change)"
            r"|sim\s+(?:card\s+)?(?:swap|replacement)\s+was"
        ),
        "f.mins_since_sim_swap",
    ),
    (
        _c(r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+|most\s+recent\s+)?sim\s+swap)"),
        "f.mins_since_sim_swap",
    ),
    # "the customer last logged in successfully"
    (
        _c(
            r"(?:customer\s+)?(?:last|latest)\s+logged\s+in"
            r"|(?:successful\s+)?login\s+(?:was|is)\s+(?:the\s+)?(?:latest|last)"
            r"|(?:latest|last)\s+(?:successful\s+)?login"
        ),
        "f.mins_since_login",
    ),
    (
        _c(r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+)?(?:successful\s+)?login)"),
        "f.mins_since_login",
    ),
    # "the last failed login"
    (
        _c(r"(?:failed|unsuccessful)\s+login"),
        "f.mins_since_fail",
    ),
    (
        _c(r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+)?failed\s+login)"),
        "f.mins_since_fail",
    ),
    # "the last password reset"
    (
        _c(r"password\s+(?:was\s+)?(?:reset|changed)"),
        "f.mins_since_reset",
    ),
    (
        _c(r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+)?password\s+reset)"),
        "f.mins_since_reset",
    ),
    # "the last device change"
    (
        _c(r"device\s+(?:was\s+)?(?:changed|swapped)"),
        "f.mins_since_device_change",
    ),
    (
        _c(r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+)?device\s+change)"),
        "f.mins_since_device_change",
    ),
    # "the last outgoing payment"
    (
        _c(r"(?:last|latest|previous)\s+outgoing\s+payment"),
        "f.mins_since_out",
    ),
    (
        _c(r"(?:minutes?\s+since\s+(?:the\s+)?(?:latest\s+|last\s+)?outgoing\s+payment)"),
        "f.mins_since_out",
    ),

    # -- failed logins (windowed) ----------------------------------------
    (
        _c(r"(?:failed\s+to\s+log\s+in|failed\s+logins?|unsuccessful\s+logins?|logins?\s+that\s+failed)"),
        "f.failed_logins_{w}m",
    ),

    # -- outgoing payment counts -----------------------------------------
    (
        _c(
            rf"(?:number\s+of|count\s+of|how\s+many)\s+(?:outgoing\s+payments?|{_OUT})"
        ),
        "f.out_count_{w}m",
    ),
    (
        # "the account has already sent 1 or more outgoing payments (...)"
        _c(
            rf"(?:has|have|had)?\s*(?:already\s+)?sent\s+\d+\s+or\s+more\s+"
            rf"(?:outgoing\s+payments?|{_OUT})"
        ),
        "f.out_count_{w}m",
    ),
    (
        # "the account has already sent 1 outgoing payments" - the same
        # meaning, with the boundary word left out.
        _c(
            rf"(?:has|have|had)?\s*(?:already\s+)?sent\s+\d+\s+"
            rf"(?:outgoing\s+payments?|{_OUT})"
        ),
        "f.out_count_{w}m",
    ),
    (
        # "this account already made at least 1 outgoing payment (...)"
        _c(
            rf"(?:has|have|had)?\s*(?:already\s+)?made\s+(?:at\s+least\s+)?\d+\s+"
            rf"(?:or\s+more\s+)?(?:outgoing\s+payments?|{_OUT})"
        ),
        "f.out_count_{w}m",
    ),
    (
        _c(
            rf"(?:has|have|had)?\s*(?:already\s+)?sent\s+\d+\s+or\s+more\s+"
            rf"(?:outgoing\s+payments?|{_OUT})"
        ),
        "f.out_cnt_60m",
    ),
    (
        _c(r"(?:number\s+of|count\s+of|how\s+many)\s+outgoing\s+payments?"),
        "f.out_cnt_60m",
    ),

    # -- outgoing sums ----------------------------------------------------
    (
        _c(rf"(?:sum|total(?:\s+amount)?)\s+(?:of\s+)?(?:the\s+)?{_OUT}"),
        "f.out_sum_{w}m",
    ),
    (
        _c(rf"(?:sum|total(?:\s+amount)?)\s+(?:of\s+)?(?:the\s+)?outgoing\s+payments?"),
        "f.out_sum_30m_inc",
    ),

    # -- card payments ----------------------------------------------------
    (
        _c(r"(?:number\s+of|count\s+of|how\s+many)\s+card\s+payments?"),
        "f.card_count_{w}m",
    ),
    (
        _c(r"(?:largest|highest|biggest|maximum)\s+card\s+(?:payment|amount)"),
        "f.card_max_{w}m",
    ),
    (
        _c(r"(?:number\s+of|count\s+of|how\s+many)\s+card\s+payments?\s+(?:of\s+)?(?:at\s+most|no\s+more\s+than)\s+100"),
        "f.small_card_10m",
    ),

    # -- cash-outs --------------------------------------------------------
    (
        _c(r"(?:number\s+of|count\s+of|how\s+many)\s+mfs\s+cash-?outs?"),
        "f.cashouts_{w}m",
    ),
    (
        _c(r"(?:largest|highest|biggest|maximum)\s+mfs\s+cash-?out(?:\s+amount)?"),
        "f.cash_max_45m",
    ),

    # -- bills ------------------------------------------------------------
    (
        _c(r"(?:number\s+of|count\s+of|how\s+many)\s+bill\s+payments?"),
        "f.bills_20m",
    ),

    # -- transfers --------------------------------------------------------
    (
        _c(r"(?:largest|highest|biggest|maximum)\s+transfer(?:\s+amount)?"),
        "f.tr_max_60m",
    ),
    (
        _c(r"(?:sum|total(?:\s+amount)?)\s+(?:of\s+)?(?:the\s+)?transfers?\s+to\s+(?:a\s+)?(?:payee|new\s+payee)"),
        "f.out_new_sum_90m",
    ),

    # -- device -----------------------------------------------------------
    (
        _c(r"(?:number\s+of|count\s+of|how\s+many)\s+(?:failed\s+)?logins?"),
        "f.dev_fail_30m",
    ),
    (
        _c(
            rf"(?:number\s+of|count\s+of|how\s+many)\s+(?:transfers?|mfs\s+cash-?outs?)"
            rf"(?:\s+(?:of|with|whose)\s+(?:at\s+least\s+)?10000|\s+of\s+at\s+least\s+10000)?"
        ),
        "f.dev_big_60m",
    ),
    (
        _c(r"(?:number\s+of|count\s+of|how\s+many)\s+(?:different|distinct)\s+(?:people|customers|persons)"),
        "f.dev_people_60m",
    ),
    (
        _c(r"(?:number\s+of|count\s+of|how\s+many)\s+(?:different|distinct)\s+devices?"),
        "f.devices_60m",
    ),

    # -- distinct senders / payers ---------------------------------------
    (
        _c(r"(?:number\s+of|count\s+of|how\s+many)\s+(?:different|distinct)\s+(?:senders?|people\s+sending)"),
        "f.senders_to_cp_{w}m",
    ),
    (
        _c(r"(?:number\s+of|count\s+of|how\s+many)\s+(?:different|distinct)\s+(?:payers?|accounts?\s+sending)"),
        "f.payers_60m",
    ),

    # -- agents -----------------------------------------------------------
    (
        _c(r"(?:number\s+of|count\s+of|how\s+many)\s+(?:different|distinct)\s+(?:mfs\s+)?agents?"),
        "f.agents_90m",
    ),

    # -- customer amount sum ---------------------------------------------
    (
        _c(r"(?:sum|total(?:\s+amount)?)\s+(?:of\s+)?(?:the\s+)?(?:transfers?|logins?)"),
        "f.cust_amt_60m",
    ),

    # -- last values ------------------------------------------------------
    (
        _c(
            r"(?:memo|note|reference|purpose)(?:\s+on\s+(?:the|this)\s+\w+)?"
            r"(?:\s+of\s+)?(?:the\s+)?(?:latest|last|previous)(?:\s+earlier)?\s+"
            r"(?:outgoing\s+payment|transfer|mfs\s+cash-?out)"
        ),
        "f.last_out_memo",
    ),
    (
        _c(
            r"(?:memo|note|reference|purpose)(?:\s+on\s+(?:the|this)\s+\w+)?"
            r"(?:\s+of\s+)?(?:the\s+)?(?:latest|last|previous)(?:\s+earlier)?\s+transfer"
        ),
        "f.last_memo",
    ),
    (
        _c(
            r"(?:method|way)(?:\s+of)?(?:\s+of\s+)?(?:the\s+)?(?:latest|last|previous)"
            r"(?:\s+earlier)?\s+password\s+reset"
        ),
        "f.last_reset_method",
    ),
    (
        _c(
            r"new\s+device(?:\s+(?:of|from)\s+(?:the\s+)?(?:latest|last|previous)"
            r"(?:\s+earlier)?\s+device\s+change)?"
        ),
        "f.new_device",
    ),

    # -- beneficiary ------------------------------------------------------
    (
        _c(
            r"(?:minutes?\s+since\s+(?:the\s+)?(?:last|latest|most\s+recent)?\s*beneficiary\s+add"
            r"|since\s+(?:the\s+)?customer\s+(?:last\s+)?added\s+(?:this\s+)?(?:payee|beneficiary)"
            r"|(?:added|last\s+added)\s+(?:this\s+)?(?:payee|beneficiary)\s+as\s+a\s+beneficiary)"
        ),
        "counterparty.mins_since_beneficiary_add",
    ),
]


# ---------------------------------------------------------------------------
# Built-in fact meanings
# ---------------------------------------------------------------------------

_BUILTIN_PATTERNS: list[tuple[Pattern[str], str]] = [
    (
        _c(
            r"(?:payee|beneficiary|counterparty)(?:\s+account)?\s+"
            r"(?:has\s+)?(?:never\s+(?:been\s+)?paid|they\s+have\s+never\s+paid|"
            r"has\s+never\s+paid\s+before|never\s+paid\s+before)"
        ),
        "counterparty.is_new",
    ),
    (
        _c(r"(?:a\s+)?(?:new|brand[-\s]new)\s+(?:payee|beneficiary|counterparty)"),
        "counterparty.is_new",
    ),
    (
        _c(r"(?:payee|beneficiary|counterparty)(?:\s+\w+){0,3}\s+never\s+(?:been\s+)?paid\s+before"),
        "counterparty.is_new",
    ),
    (
        _c(
            r"(?:payee|beneficiary|counterparty)\s+(?:that\s+)?(?:is\s+)?"
            r"(?:a\s+)?(?:confirmed\s+)?(?:fraudster|fraud)"
        ),
        "counterparty.confirmed_fraud",
    ),
    (
        _c(r"confirmed\s+fraud(?:ster)?\s+(?:payee|counterparty)"),
        "counterparty.confirmed_fraud",
    ),
    (
        _c(r"(?:how\s+many\s+days\s+ago|days\s+since)[^,]*?(?:first\s+paid|first\s+seen)"),
        "counterparty.first_seen_days",
    ),
    (
        _c(r"(?:percentage|percent)[^,]*?of[^,]*?(?:average|monthly)"),
        "txn.amount_pct_of_monthly_avg",
    ),
    (
        _c(
            r"(?:geo(?:graphy)?|city|location|district)[^,]*?"
            r"(?:is\s+(?:exactly\s+)?(?:the\s+)?(?:same\s+as\s+)?(?:the\s+)?home\s+(?:city|geo)"
            r"|is\s+(?:the\s+)?home\s+(?:city|geo)"
            r"|from\s+(?:the\s+)?(?:customer'?s?\s+)?home\s+(?:city|geo))"
        ),
        "txn.geo_is_home",
    ),
    (
        _c(
            r"(?:hour\s+of\s+the\s+day|hour\s+a\s+clock\s+in\s+Dhaka|clock\s*hour|"
            r"hour\s+it\s+was)"
        ),
        "txn.hour",
    ),
    (
        _c(r"(?:available\s+balance|balance\s+(?:of|from|left|available))"),
        "account.balance",
    ),
]


# ---------------------------------------------------------------------------
# Event field meanings
# ---------------------------------------------------------------------------

_EVENT_FIELD_PATTERNS: list[tuple[Pattern[str], str]] = [
    (_c(r"^amount$|the\s+amount|(?:payment|transfer|cash-?out)\s+amount"), "event.amount"),
    (_c(r"^rail$|transfer\s+rail|(?:sent|made)\s+by\s+(?:NPSB|BEFTN|RTGS|INTERNAL)"), "event.rail"),
    (_c(r"^memo$|^note$|reference|purpose\s+written"), "event.memo"),
    (_c(r"customer(?:'s)?\s+segment|^segment$"), "event.customer.segment"),
    (_c(r"age\s+band|age\s+group|age\s+range"), "event.customer.age_band"),
    (_c(r"account\s+age|days\s+since\s+the\s+account\s+was\s+opened"), "event.customer.account_age_days"),
    (_c(r"days\s+since\s+(?:the\s+customer\s+was\s+)?last\s+active"), "event.customer.last_active_days"),
    (_c(r"average\s+monthly\s+(?:outgoing|spend)"), "event.customer.avg_monthly_out"),
    (_c(r"home\s+(?:city|geo|location)|usual\s+city"), "event.customer.home_geo"),
    (_c(r"customer(?:'s)?\s+(?:id|identifier)|^customer$"), "event.customer.id"),
    (_c(r"^geo$|^city$|^district$|where\s+(?:this|the)\s+event\s+was\s+made"), "event.geo"),
    (_c(r"^device$|^device\s+id$|the\s+device\s+used"), "event.device_id"),
    (_c(r"^account$|^account\s+id$|the\s+customer'?s?\s+account"), "event.account_id"),
    (_c(r"^agent$|^agent\s+id$|the\s+(?:mfs\s+)?agent"), "event.agent_id"),
    (_c(r"^card$|^card\s+id$|the\s+card\s+used"), "event.card_id"),
    (_c(r"^merchant$|^merchant\s+id$"), "event.merchant.id"),
    (_c(r"merchant'?s?\s+categor|what\s+the\s+merchant\s+sells"), "event.merchant.category"),
    (_c(r"merchant'?s?\s+countr"), "event.merchant.country"),
    (_c(r"entry\s+mode|how\s+the\s+card\s+was\s+used"), "event.entry_mode"),
    (_c(r"biller'?s?\s+categor|kind\s+of\s+bill"), "event.biller_category"),
    (_c(r"who\s+paid\s+the\s+salary|^source$"), "event.source"),
    (_c(r"where\s+the\s+remittance\s+came\s+from|source\s+countr"), "event.source_country"),
    (_c(r"whether\s+(?:the\s+)?login\s+(?:worked|succeeded)|^success$"), "event.success"),
    (_c(r"old\s+device|device\s+before\s+the\s+change"), "event.old_device_id"),
    (_c(r"new\s+device|device\s+after\s+the\s+change"), "event.new_device_id"),
    (_c(r"^method$|how\s+the\s+password\s+was\s+reset"), "event.method"),
    (_c(r"beneficiary(?:'s)?\s+account|account\s+(?:saved|added)\s+as\s+a\s+(?:payee|beneficiary)"), "event.beneficiary.account_id"),
    (_c(r"beneficiary(?:'s)?\s+bank"), "event.beneficiary.bank"),
    (_c(r"beneficiary(?:'s)?\s+name"), "event.beneficiary.name"),
    (_c(r"payee(?:'s)?\s+account|recipient(?:'s)?\s+account"), "event.counterparty.account_id"),
    (_c(r"payee(?:'s)?\s+bank"), "event.counterparty.bank"),
    (_c(r"payee(?:'s)?\s+name"), "event.counterparty.name"),
    (_c(r"first\s+seen|first\s+paid|date\s+the\s+customer\s+first\s+paid"), "event.counterparty.first_seen"),
    (_c(r"seq(?:uence)?\s+of\s+the\s+earlier\s+event|^ref_seq$"), "event.ref_seq"),
    (_c(r"^verdict$"), "event.verdict"),
]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def link(phrase: str, window: int | None = None) -> str | None:
    """Link an English phrase to a keyword of the table, or None.

    `window` is the number of minutes the *whole clause* names. It is used
    when the phrase itself does not say it, because the desk often splits
    the name of a feature across the operator: "the customer has failed to
    log in 2 or more times in the 45 minutes before this event".
    """
    phrase = phrase.strip(" ,.;:")
    if not phrase:
        return None

    # Try the semantic patterns first - they are the ones that carry a window.
    for pattern, template in _SEMANTIC_PATTERNS:
        if not pattern.search(phrase):
            continue
        keyword = _resolve(template, phrase, window)
        if keyword is not None:
            return keyword

    for pattern, keyword in _BUILTIN_PATTERNS:
        if pattern.search(phrase):
            return keyword

    for pattern, keyword in _EVENT_FIELD_PATTERNS:
        if pattern.search(phrase):
            return keyword

    return None


def _resolve(template: str, phrase: str, window: int | None = None) -> str | None:
    """Fill in a template's {w} and check the keyword exists."""
    if "{w}" not in template:
        return template if template in FEATURE_NAMES or template.startswith("event.") else None

    if window is None:
        window = _window_minutes(phrase)
    if window is None:
        # Some keywords have one legal window; use it.
        fixed = _fixed_window(template)
        if fixed is None:
            return None
        return fixed

    keyword = template.replace("{w}", str(window))
    if keyword not in FEATURE_NAMES:
        # The window the desk named is not one the table defines.
        return None
    return keyword


def _fixed_window(template: str) -> str | None:
    """For templates whose only legal window is fixed by the table."""
    prefix = template.split("{w}")[0]
    for name in FEATURE_NAMES:
        if name.startswith(prefix):
            return name
    return None
