"""The keyword table (Rule Language Section 2).

Single source of truth for:
  - which facts a rule may read,
  - which feature names are legal,
  - what the response `facts` echo may contain.

Anything not listed here counts as missing (Rule Language 1.4 / 1.6 item 5).
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Event types
# ---------------------------------------------------------------------------

EVENT_TYPES = frozenset(
    {
        "SESSION_START",
        "SESSION_END",
        "LOGIN",
        "SIM_SWAP",
        "DEVICE_CHANGE",
        "PASSWORD_RESET",
        "BENEFICIARY_ADD",
        "TRANSFER",
        "MFS_CASHOUT",
        "CARD_TXN",
        "BILL_PAY",
        "SALARY_CREDIT",
        "REMITTANCE_IN",
        "ANALYST_VERDICT",
        "RULES_UPDATE",
    }
)

# Money coming in: always credited, never reaches the rule engine.
MONEY_IN_TYPES = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})

# Money out: everything else that carries an amount.
MONEY_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})

MONEY_TYPES = MONEY_IN_TYPES | MONEY_OUT_TYPES

# The four kinds the desk always names together when it means "outgoing payment".
OUTGOING_KINDS = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

# ---------------------------------------------------------------------------
# Event field paths (event.<path>)
# ---------------------------------------------------------------------------

EVENT_FIELD_PATHS = frozenset(
    {
        "event.type",
        "event.amount",
        "event.account_id",
        "event.customer.id",
        "event.customer.segment",
        "event.customer.age_band",
        "event.customer.account_age_days",
        "event.customer.last_active_days",
        "event.customer.avg_monthly_out",
        "event.customer.home_geo",
        "event.geo",
        "event.device_id",
        "event.rail",
        "event.memo",
        "event.counterparty.account_id",
        "event.counterparty.bank",
        "event.counterparty.name",
        "event.counterparty.first_seen",
        "event.agent_id",
        "event.card_id",
        "event.merchant.id",
        "event.merchant.category",
        "event.merchant.country",
        "event.entry_mode",
        "event.biller_category",
        "event.source",
        "event.source_country",
        "event.success",
        "event.old_device_id",
        "event.new_device_id",
        "event.method",
        "event.beneficiary.account_id",
        "event.beneficiary.bank",
        "event.beneficiary.name",
        "event.ref_seq",
        "event.verdict",
    }
)

# ---------------------------------------------------------------------------
# Built-in facts
# ---------------------------------------------------------------------------

BUILTIN_FACTS = frozenset(
    {
        "account.balance",
        "txn.hour",
        "txn.geo_is_home",
        "txn.amount_pct_of_monthly_avg",
        "counterparty.is_new",
        "counterparty.first_seen_days",
        "counterparty.confirmed_fraud",
        "counterparty.mins_since_beneficiary_add",
    }
)

# ---------------------------------------------------------------------------
# Features
# ---------------------------------------------------------------------------

# Explicit list, transcribed row by row from the keyword table.
# Each entry: name -> spec
#
# spec keys:
#   kind        'count' | 'distinct' | 'sum' | 'max' | 'mins_since' | 'last_value'
#   types       event types that count
#   key         grouping key field on the event ('account_id' | 'customer.id' |
#               'card_id' | 'device_id' | 'counterparty.account_id' | 'agent_id')
#   window      window in minutes (None for 'last_value' / 'mins_since')
#   current     whether the current event itself counts
#   amount      'sum' / 'max' need event.amount; 'skip_without_amount'
#   extra       extra filter predicate name, resolved in features.py
#   value_field for 'last_value': which event field to echo
#   missing_if_empty  True => missing when nothing counts (max), False => 0
FEATURE_SPECS: dict[str, dict] = {}


def _add(name: str, **spec) -> None:
    FEATURE_SPECS[name] = spec


# -- counts -----------------------------------------------------------------

_add(
    # "the number of different MFS agents who paid cash-outs from the same
    # account in the 90 minutes up to and including this one": grouped by the
    # account, counting distinct agents.
    "f.agents_90m",
    kind="distinct",
    types=("MFS_CASHOUT",),
    key="account_id",
    window=90,
    current=True,
    value_field="agent_id",
)
_add(
    "f.bills_20m",
    kind="count",
    types=("BILL_PAY",),
    key="account_id",
    window=20,
    current=False,
)
_add(
    "f.card_30m",
    kind="count",
    types=("CARD_TXN",),
    key="card_id",
    window=30,
    current=False,
)
_add(
    "f.card_cnt_5m",
    kind="count",
    types=("CARD_TXN",),
    key="card_id",
    window=5,
    current=False,
)
_add(
    "f.card_count_10m",
    kind="count",
    types=("CARD_TXN",),
    key="card_id",
    window=10,
    current=False,
)
_add(
    "f.card_txn_15m",
    kind="count",
    types=("CARD_TXN",),
    key="card_id",
    window=15,
    current=False,
)
_add(
    "f.cash_count_60m",
    kind="count",
    types=("MFS_CASHOUT",),
    key="customer.id",
    window=60,
    current=False,
)
_add(
    "f.cashouts_10m",
    kind="count",
    types=("MFS_CASHOUT",),
    key="account_id",
    window=10,
    current=False,
)
_add(
    "f.dev_fail_30m",
    kind="count",
    types=("LOGIN",),
    key="device_id",
    window=30,
    current=False,
    extra="success_is_false",
)
_add(
    "f.dev_big_60m",
    kind="count",
    types=("TRANSFER", "MFS_CASHOUT"),
    key="device_id",
    window=60,
    current=False,
    extra="amount_at_least_10000",
)
_add(
    "f.dev_people_60m",
    kind="distinct",
    types=("LOGIN", "TRANSFER"),
    key="device_id",
    window=60,
    current=False,
    value_field="customer.id",
)
_add(
    "f.devices_60m",
    kind="distinct",
    types=("LOGIN",),
    key="customer.id",
    window=60,
    current=False,
    value_field="device_id",
)
_add(
    "f.failed_25m",
    kind="count",
    types=("LOGIN",),
    key="customer.id",
    window=25,
    current=False,
    extra="success_is_false",
)
for _n in (20, 30, 45, 60):
    _add(
        f"f.failed_logins_{_n}m",
        kind="count",
        types=("LOGIN",),
        key="customer.id",
        window=_n,
        current=False,
        extra="success_is_false",
    )
_add(
    "f.out_cnt_60m",
    kind="count",
    types=OUTGOING_KINDS,
    key="account_id",
    window=60,
    current=False,
)
for _n in (10, 15, 20, 25, 30):
    _add(
        f"f.out_count_{_n}m",
        kind="count",
        types=OUTGOING_KINDS,
        key="account_id",
        window=_n,
        current=False,
    )
_add(
    "f.payers_60m",
    kind="distinct",
    types=("TRANSFER",),
    key="counterparty.account_id",
    window=60,
    current=False,
    value_field="account_id",
)
_add(
    "f.senders_15m",
    kind="distinct",
    types=("TRANSFER",),
    key="counterparty.account_id",
    window=15,
    current=True,
    value_field="account_id",
)
_add(
    "f.senders_to_cp_60m",
    kind="distinct",
    types=("TRANSFER",),
    key="counterparty.account_id",
    window=60,
    current=True,
    value_field="account_id",
)
_add(
    "f.cp_senders_30m",
    kind="distinct",
    types=("TRANSFER",),
    key="counterparty.account_id",
    window=30,
    current=True,
    value_field="account_id",
)
_add(
    "f.small_card_10m",
    kind="count",
    types=("CARD_TXN",),
    key="card_id",
    window=10,
    current=False,
    extra="amount_at_most_100",
)

# -- sums -------------------------------------------------------------------

_add(
    "f.cust_amt_60m",
    kind="sum",
    types=("TRANSFER", "LOGIN"),
    key="customer.id",
    window=60,
    current=False,
    skip_without_amount=True,
)
_add(
    "f.out_new_sum_90m",
    kind="sum",
    types=("TRANSFER",),
    key="account_id",
    window=90,
    current=False,
    skip_without_amount=True,
    extra="counterparty_first_seen_null",
)
_add(
    "f.out_sum_30m_inc",
    kind="sum",
    types=OUTGOING_KINDS,
    key="account_id",
    window=30,
    current=True,
    skip_without_amount=True,
)
for _n in (15, 30, 60, 90):
    _add(
        f"f.out_sum_{_n}m",
        kind="sum",
        types=OUTGOING_KINDS,
        key="account_id",
        window=_n,
        current=False,
        skip_without_amount=True,
    )

# -- max --------------------------------------------------------------------

_add(
    "f.tr_max_60m",
    kind="max",
    types=("TRANSFER",),
    key="account_id",
    window=60,
    current=False,
    missing_if_empty=True,
)
_add(
    "f.card_max_120m",
    kind="max",
    types=("CARD_TXN",),
    key="card_id",
    window=120,
    current=True,
    missing_if_empty=True,
)
_add(
    "f.card_max_30m",
    kind="max",
    types=("CARD_TXN",),
    key="card_id",
    window=30,
    current=False,
    missing_if_empty=True,
)
_add(
    "f.cash_max_45m",
    kind="max",
    types=("MFS_CASHOUT",),
    key="account_id",
    window=45,
    current=False,
    missing_if_empty=True,
)

# -- mins since -------------------------------------------------------------

_add(
    "f.mins_since_device_change",
    kind="mins_since",
    types=("DEVICE_CHANGE",),
    key="customer.id",
    window=None,
    current=False,
)
_add(
    "f.mins_since_fail",
    kind="mins_since",
    types=("LOGIN",),
    key="customer.id",
    window=None,
    current=False,
    extra="success_is_false",
)
_add(
    "f.mins_since_login",
    kind="mins_since",
    types=("LOGIN",),
    key="customer.id",
    window=None,
    current=False,
    extra="success_is_true",
)
_add(
    "f.mins_since_out",
    kind="mins_since",
    types=OUTGOING_KINDS,
    key="account_id",
    window=None,
    current=False,
)
_add(
    "f.mins_since_reset",
    kind="mins_since",
    types=("PASSWORD_RESET",),
    key="customer.id",
    window=None,
    current=False,
)
_add(
    "f.mins_since_sim_swap",
    kind="mins_since",
    types=("SIM_SWAP",),
    key="customer.id",
    window=None,
    current=False,
)

# -- last value -------------------------------------------------------------

_add(
    "f.last_memo",
    kind="last_value",
    types=("TRANSFER",),
    key="account_id",
    window=None,
    current=False,
    value_field="memo",
)
_add(
    "f.last_out_memo",
    kind="last_value",
    types=("TRANSFER", "MFS_CASHOUT"),
    key="account_id",
    window=None,
    current=False,
    value_field="memo",
)
_add(
    "f.last_reset_method",
    kind="last_value",
    types=("PASSWORD_RESET",),
    key="customer.id",
    window=None,
    current=False,
    value_field="method",
)
_add(
    "f.new_device",
    kind="last_value",
    types=("DEVICE_CHANGE",),
    key="customer.id",
    window=None,
    current=False,
    value_field="new_device_id",
)

# ---------------------------------------------------------------------------
# Aggregates
# ---------------------------------------------------------------------------

FEATURE_NAMES = frozenset(FEATURE_SPECS)

#: Every keyword a rule leaf may name (excluding event.*, handled separately).
ALL_FACT_NAMES = BUILTIN_FACTS | FEATURE_NAMES

#: Keywords whose value appears in the response `facts` echo.
#: event.* fields are deliberately excluded (Section 8.2: "Do not echo event.* fields").
ECHOED_FACT_NAMES = ALL_FACT_NAMES

#: Outcome reason codes (Problem Statement 8.3)
REASON_CODES = frozenset(
    {
        "ACCOUNT_TAKEOVER",
        "MULE_ACTIVITY",
        "SOCIAL_ENGINEERING_SCAM",
        "CARD_TESTING",
        "DORMANT_REACTIVATION",
        "NONE",
    }
)

#: System reason codes set by the pipeline, never by rules.
SYSTEM_REASON_CODES = frozenset(
    {"ACCOUNT_FROZEN", "INSUFFICIENT_FUNDS", "HOLD_CAPACITY_EXCEEDED"}
)

RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
SEGMENTS = frozenset(
    {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
)
AGE_BANDS = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})
ENTRY_MODES = frozenset({"ONLINE", "POS"})
VERDICTS = frozenset({"FRAUD", "LEGIT"})
DECISIONS = frozenset({"APPROVE", "HOLD", "DECLINE"})
OPERATORS = frozenset(
    {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
)


def is_known_fact(name: str) -> bool:
    """True when `name` is a keyword the table defines."""
    if name.startswith("event."):
        return name in EVENT_FIELD_PATHS
    return name in ALL_FACT_NAMES
