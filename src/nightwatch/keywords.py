"""Keyword table from Night Watch Rule Language Section 2.

Every fact, feature and outcome word a rule may use. Nothing outside this
table exists: anything else reads as a missing fact.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Event types (keyword table, "Event types")
# ---------------------------------------------------------------------------

EVENT_TYPES = {
    "LOGIN",
    "DEVICE_CHANGE",
    "SIM_SWAP",
    "PASSWORD_RESET",
    "BENEFICIARY_ADD",
    "TRANSFER",
    "MFS_CASHOUT",
    "CARD_TXN",
    "BILL_PAY",
    "SALARY_CREDIT",
    "REMITTANCE_IN",
    "ANALYST_VERDICT",
    # The control events of the night.
    "SESSION_START",
    "RULES_UPDATE",
    "SESSION_END",
}

# Types that carry money out of the customer's account (Problem Statement 10.1).
MONEY_OUT_TYPES = {
    "TRANSFER",
    "MFS_CASHOUT",
    "CARD_TXN",
    "BILL_PAY",
}

# Types that bring money in (Problem Statement 10.1).
MONEY_IN_TYPES = {"SALARY_CREDIT", "REMITTANCE_IN"}

# The four kinds of outgoing payment the desk always names together.
OUT_PAYMENT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}

# ---------------------------------------------------------------------------
# Event fields (keyword table, "Event fields") -> dotted path
# ---------------------------------------------------------------------------

EVENT_FIELD_KEYWORDS = {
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

# ---------------------------------------------------------------------------
# Built-in facts (keyword table, "Built-in facts")
# ---------------------------------------------------------------------------

BUILTIN_FACT_KEYWORDS = {
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}

# ---------------------------------------------------------------------------
# Features (keyword table, "Features")
#
# Each entry describes how to compute the feature:
#   types    -> event types that count
#   key      -> the shared key field ("account_id", "customer.id", "card_id",
#               "device_id", "counterparty.account_id")
#   window   -> window in minutes, inclusive both ends
#   current_counts -> whether the current event counts when it qualifies
#   aggregate -> "count" | "sum" | "max" | "distinct"
#   filter   -> optional predicate name applied to the past event
# ---------------------------------------------------------------------------

MONEY_OUT_SET = "money_out"

FEATURES: dict[str, dict] = {
    "f.agents_90m": {
        "types": {"MFS_CASHOUT"},
        "key": "account_id",
        "window": 90,
        "current_counts": True,
        "aggregate": "distinct",
        "value_field": "agent_id",
    },
    "f.bills_20m": {
        "types": {"BILL_PAY"},
        "key": "account_id",
        "window": 20,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.card_30m": {
        "types": {"CARD_TXN"},
        "key": "card_id",
        "window": 30,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.card_cnt_5m": {
        "types": {"CARD_TXN"},
        "key": "card_id",
        "window": 5,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.card_count_10m": {
        "types": {"CARD_TXN"},
        "key": "card_id",
        "window": 10,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.card_max_120m": {
        "types": {"CARD_TXN"},
        "key": "card_id",
        "window": 120,
        "current_counts": True,
        "aggregate": "max",
        "value_field": "amount",
    },
    "f.card_max_30m": {
        "types": {"CARD_TXN"},
        "key": "card_id",
        "window": 30,
        "current_counts": False,
        "aggregate": "max",
        "value_field": "amount",
    },
    "f.card_txn_15m": {
        "types": {"CARD_TXN"},
        "key": "card_id",
        "window": 15,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.cash_count_60m": {
        "types": {"MFS_CASHOUT"},
        "key": "customer.id",
        "window": 60,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.cash_max_45m": {
        "types": {"MFS_CASHOUT"},
        "key": "account_id",
        "window": 45,
        "current_counts": False,
        "aggregate": "max",
        "value_field": "amount",
    },
    "f.cashouts_10m": {
        "types": {"MFS_CASHOUT"},
        "key": "account_id",
        "window": 10,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.cp_senders_30m": {
        "types": {"TRANSFER"},
        "key": "counterparty.account_id",
        "window": 30,
        "current_counts": True,
        "aggregate": "distinct",
        "value_field": "account_id",
    },
    "f.cust_amt_60m": {
        "types": {"TRANSFER", "LOGIN"},
        "key": "customer.id",
        "window": 60,
        "current_counts": False,
        "aggregate": "sum",
        "value_field": "amount",
    },
    "f.dev_big_60m": {
        "types": {"TRANSFER", "MFS_CASHOUT"},
        "key": "device_id",
        "window": 60,
        "current_counts": False,
        "aggregate": "count",
        "filter": "amount_at_least_10000",
    },
    "f.dev_fail_30m": {
        "types": {"LOGIN"},
        "key": "device_id",
        "window": 30,
        "current_counts": False,
        "aggregate": "count",
        "filter": "login_failed",
    },
    "f.dev_people_60m": {
        "types": {"LOGIN", "TRANSFER"},
        "key": "device_id",
        "window": 60,
        "current_counts": False,
        "aggregate": "distinct",
        "value_field": "customer.id",
    },
    "f.devices_60m": {
        "types": {"LOGIN"},
        "key": "customer.id",
        "window": 60,
        "current_counts": False,
        "aggregate": "distinct",
        "value_field": "device_id",
    },
    "f.failed_25m": {
        "types": {"LOGIN"},
        "key": "customer.id",
        "window": 25,
        "current_counts": False,
        "aggregate": "count",
        "filter": "login_failed",
    },
    "f.failed_logins_20m": {
        "types": {"LOGIN"},
        "key": "customer.id",
        "window": 20,
        "current_counts": False,
        "aggregate": "count",
        "filter": "login_failed",
    },
    "f.failed_logins_30m": {
        "types": {"LOGIN"},
        "key": "customer.id",
        "window": 30,
        "current_counts": False,
        "aggregate": "count",
        "filter": "login_failed",
    },
    "f.failed_logins_45m": {
        "types": {"LOGIN"},
        "key": "customer.id",
        "window": 45,
        "current_counts": False,
        "aggregate": "count",
        "filter": "login_failed",
    },
    "f.failed_logins_60m": {
        "types": {"LOGIN"},
        "key": "customer.id",
        "window": 60,
        "current_counts": False,
        "aggregate": "count",
        "filter": "login_failed",
    },
    "f.last_memo": {
        "types": {"TRANSFER"},
        "key": "account_id",
        "window": None,
        "current_counts": False,
        "aggregate": "latest",
        "value_field": "memo",
    },
    "f.last_out_memo": {
        "types": {"TRANSFER", "MFS_CASHOUT"},
        "key": "account_id",
        "window": None,
        "current_counts": False,
        "aggregate": "latest",
        "value_field": "memo",
    },
    "f.last_reset_method": {
        "types": {"PASSWORD_RESET"},
        "key": "customer.id",
        "window": None,
        "current_counts": False,
        "aggregate": "latest",
        "value_field": "method",
    },
    "f.mins_since_device_change": {
        "types": {"DEVICE_CHANGE"},
        "key": "customer.id",
        "window": None,
        "current_counts": False,
        "aggregate": "mins_since",
    },
    "f.mins_since_fail": {
        "types": {"LOGIN"},
        "key": "customer.id",
        "window": None,
        "current_counts": False,
        "aggregate": "mins_since",
        "filter": "login_failed",
    },
    "f.mins_since_login": {
        "types": {"LOGIN"},
        "key": "customer.id",
        "window": None,
        "current_counts": False,
        "aggregate": "mins_since",
        "filter": "login_succeeded",
    },
    "f.mins_since_out": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": None,
        "current_counts": False,
        "aggregate": "mins_since",
    },
    "f.mins_since_reset": {
        "types": {"PASSWORD_RESET"},
        "key": "customer.id",
        "window": None,
        "current_counts": False,
        "aggregate": "mins_since",
    },
    "f.mins_since_sim_swap": {
        "types": {"SIM_SWAP"},
        "key": "customer.id",
        "window": None,
        "current_counts": False,
        "aggregate": "mins_since",
    },
    "f.new_device": {
        "types": {"DEVICE_CHANGE"},
        "key": "customer.id",
        "window": None,
        "current_counts": False,
        "aggregate": "latest",
        "value_field": "new_device_id",
    },
    "f.out_cnt_60m": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": 60,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.out_count_10m": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": 10,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.out_count_15m": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": 15,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.out_count_20m": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": 20,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.out_count_25m": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": 25,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.out_count_30m": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": 30,
        "current_counts": False,
        "aggregate": "count",
    },
    "f.out_new_sum_90m": {
        "types": {"TRANSFER"},
        "key": "account_id",
        "window": 90,
        "current_counts": False,
        "aggregate": "sum",
        "value_field": "amount",
        "filter": "counterparty_first_seen_null",
    },
    "f.out_sum_30m_inc": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": 30,
        "current_counts": True,
        "aggregate": "sum",
        "value_field": "amount",
    },
    "f.out_sum_15m": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": 15,
        "current_counts": False,
        "aggregate": "sum",
        "value_field": "amount",
    },
    "f.out_sum_30m": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": 30,
        "current_counts": False,
        "aggregate": "sum",
        "value_field": "amount",
    },
    "f.out_sum_60m": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": 60,
        "current_counts": False,
        "aggregate": "sum",
        "value_field": "amount",
    },
    "f.out_sum_90m": {
        "types": OUT_PAYMENT_TYPES,
        "key": "account_id",
        "window": 90,
        "current_counts": False,
        "aggregate": "sum",
        "value_field": "amount",
    },
    "f.payers_60m": {
        "types": {"TRANSFER"},
        "key": "counterparty.account_id",
        "window": 60,
        "current_counts": False,
        "aggregate": "distinct",
        "value_field": "account_id",
    },
    "f.senders_15m": {
        "types": {"TRANSFER"},
        "key": "counterparty.account_id",
        "window": 15,
        "current_counts": True,
        "aggregate": "distinct",
        "value_field": "account_id",
    },
    "f.senders_to_cp_60m": {
        "types": {"TRANSFER"},
        "key": "counterparty.account_id",
        "window": 60,
        "current_counts": False,
        "aggregate": "distinct",
        "value_field": "account_id",
    },    "f.small_card_10m": {
        "types": {"CARD_TXN"},
        "key": "card_id",
        "window": 10,
        "current_counts": False,
        "aggregate": "count",
        "filter": "amount_at_most_100",
    },
    "f.tr_max_60m": {
        "types": {"TRANSFER"},
        "key": "account_id",
        "window": 60,
        "current_counts": False,
        "aggregate": "max",
        "value_field": "amount",
    },
}

# ---------------------------------------------------------------------------
# Outcome words (keyword table, "Outcome words")
# ---------------------------------------------------------------------------

DECISIONS = {"APPROVE", "HOLD", "DECLINE"}

FRAUD_REASONS = {
    "ACCOUNT_TAKEOVER",
    "MULE_ACTIVITY",
    "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING",
    "DORMANT_REACTIVATION",
}

ALL_REASONS = FRAUD_REASONS | {"NONE"}

SYSTEM_REASONS = {
    "ACCOUNT_FROZEN",
    "INSUFFICIENT_FUNDS",
    "HOLD_CAPACITY_EXCEEDED",
}

# Every keyword that may appear in `facts` of a response.
ALL_FACTS = (
    EVENT_FIELD_KEYWORDS | BUILTIN_FACT_KEYWORDS | set(FEATURES.keys())
)


def is_feature(keyword: str) -> bool:
    return keyword in FEATURES


def is_known_fact(keyword: str) -> bool:
    return keyword in ALL_FACTS
