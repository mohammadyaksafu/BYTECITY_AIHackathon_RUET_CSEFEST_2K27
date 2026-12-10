"""The rule compiler: how the desk speaks.

Rule Language 1.7 says the wording is free and changes from rule to rule,
but the meaning is fixed. These tests cover the conventions the desk always
follows.
"""

from __future__ import annotations

import pytest

from nightwatch.rule_compiler import CompilationError, compile_ruleset


def compile_one(text: str) -> dict:
    ruleset = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R-1", "priority": 10, "enabled": True, "text": text}],
    }
    compiled = compile_ruleset(ruleset)
    assert len(compiled) == 1
    rule = compiled[0]
    return {"when": rule.when, "then": rule.then, "stop": rule.stop}


# ---------------------------------------------------------------------------
# The outcome
# ---------------------------------------------------------------------------


def test_outcome_words() -> None:
    compiled = compile_one(
        "Decline it as an account takeover and freeze the account, "
        "and don't check any further rules."
    )
    assert compiled["then"] == {
        "decision": "DECLINE",
        "reason": "ACCOUNT_TAKEOVER",
        "freeze": True,
    }
    assert compiled["stop"] is True


def test_hold_outcome() -> None:
    compiled = compile_one(
        "Hold it for the analysts as mule activity, and keep checking the rest."
    )
    assert compiled["then"]["decision"] == "HOLD"
    assert compiled["then"]["reason"] == "MULE_ACTIVITY"
    assert compiled["then"]["freeze"] is False
    assert compiled["stop"] is False


def test_approve_with_no_fraud_reason() -> None:
    compiled = compile_one(
        "Approve it with no fraud reason, and keep checking the rest."
    )
    assert compiled["then"] == {
        "decision": "APPROVE",
        "reason": "NONE",
        "freeze": False,
    }


def test_every_fraud_reason_is_recognised() -> None:
    for phrase, code in [
        ("an account takeover", "ACCOUNT_TAKEOVER"),
        ("mule activity", "MULE_ACTIVITY"),
        ("a social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
        ("card testing", "CARD_TESTING"),
        ("a dormant reactivation", "DORMANT_REACTIVATION"),
    ]:
        compiled = compile_one(
            f"Decline it as {phrase}, and don't check any further rules."
        )
        assert compiled["then"]["reason"] == code, phrase


# ---------------------------------------------------------------------------
# Boundaries
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "operator", "value"),
    [
        ("the amount is 50000 Taka or more", "gte", 50000),
        ("the amount is at least 50000 Taka", "gte", 50000),
        ("the amount is 50000 Taka or less", "lte", 50000),
        ("the amount is at most 50000 Taka", "lte", 50000),
        ("the amount is more than 50000 Taka", "gt", 50000),
        ("the amount is less than 50000 Taka", "lt", 50000),
        ("the amount is no more than 50000 Taka", "lte", 50000),
    ],
)
def test_boundaries(text: str, operator: str, value: int) -> None:
    compiled = compile_one(f"If {text}, decline it, and don't check any further rules.")
    leaf = compiled["when"]
    while "all" in leaf or "any" in leaf:
        leaf = leaf.get("all", leaf.get("any"))[0]
    assert leaf["op"] == operator
    assert leaf["value"] == value


# ---------------------------------------------------------------------------
# Grouping
# ---------------------------------------------------------------------------


def test_both_and_and() -> None:
    compiled = compile_one(
        "If both the amount is 50000 Taka or more and the memo is \"GROCERY\", "
        "decline it, and don't check any further rules."
    )
    children = compiled["when"]["all"]
    assert len(children) == 2


def test_either_or() -> None:
    compiled = compile_one(
        "If either the amount is 50000 Taka or more or the amount is 10 Taka "
        "or more, decline it, and don't check any further rules."
    )
    assert "any" in compiled["when"]
    assert len(compiled["when"]["any"]) == 2


def test_all_of_these() -> None:
    compiled = compile_one(
        "If all of these: the amount is 50000 Taka or more, "
        "the amount is 10 Taka or more, are met, decline it, "
        "and don't check any further rules."
    )
    assert "all" in compiled["when"]
    assert len(compiled["when"]["all"]) == 2


def test_any_one_of_these() -> None:
    compiled = compile_one(
        "If any one of these: the amount is 50000 Taka or more, "
        "the amount is 10 Taka or more, is true, decline it, "
        "and don't check any further rules."
    )
    assert "any" in compiled["when"]
    assert len(compiled["when"]["any"]) == 2


def test_nested_groups() -> None:
    compiled = compile_one(
        "If the amount is 50000 Taka or more and either the memo is "
        "\"GROCERY\" or the memo is \"FUEL\", decline it, "
        "and don't check any further rules."
    )
    children = compiled["when"]["all"]
    assert len(children) == 2
    assert "any" in children[1]


def test_not_covers_the_whole_group() -> None:
    compiled = compile_one(
        "If it is not the case that the amount is 50000 Taka or more, "
        "decline it, and don't check any further rules."
    )
    assert "not" in compiled["when"]


# ---------------------------------------------------------------------------
# Lists
# ---------------------------------------------------------------------------


def test_is_one_of() -> None:
    compiled = compile_one(
        "If the merchant category is one of \"GROCERY\", \"FUEL\", decline it, "
        "and don't check any further rules."
    )
    leaf = compiled["when"]
    while "all" in leaf or "any" in leaf:
        leaf = leaf.get("all", leaf.get("any"))[0]
    assert leaf["op"] == "in"
    assert leaf["value"] == ["GROCERY", "FUEL"]


def test_is_none_of() -> None:
    compiled = compile_one(
        "If the merchant category is none of \"GROCERY\", \"FUEL\", decline it, "
        "and don't check any further rules."
    )
    leaf = compiled["when"]
    while "all" in leaf or "any" in leaf:
        leaf = leaf.get("all", leaf.get("any"))[0]
    assert leaf["op"] == "not_in"


def test_is_not_equal_to() -> None:
    compiled = compile_one(
        "If the rail is not equal to RTGS, decline it, "
        "and don't check any further rules."
    )
    leaf = compiled["when"]
    while "all" in leaf or "any" in leaf:
        leaf = leaf.get("all", leaf.get("any"))[0]
    assert leaf["op"] == "neq"
    assert leaf["value"] == "RTGS"


def test_contains_any() -> None:
    compiled = compile_one(
        "If the memo contains any of these, ignoring case: \"bonus\", \"gift\", "
        "decline it, and don't check any further rules."
    )
    leaf = compiled["when"]
    while "all" in leaf or "any" in leaf:
        leaf = leaf.get("all", leaf.get("any"))[0]
    assert leaf["op"] == "contains_any"
    assert leaf["value"] == ["bonus", "gift"]


def test_is_missing_or_null() -> None:
    compiled = compile_one(
        "If the memo is missing or null, decline it, "
        "and don't check any further rules."
    )
    leaf = compiled["when"]
    while "all" in leaf or "any" in leaf:
        leaf = leaf.get("all", leaf.get("any"))[0]
    assert leaf["op"] == "is_missing"


# ---------------------------------------------------------------------------
# Ordering
# ---------------------------------------------------------------------------


def test_rules_are_ordered_by_priority_then_id() -> None:
    ruleset = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-B",
                "priority": 20,
                "enabled": True,
                "text": "Decline it, and don't check any further rules.",
            },
            {
                "id": "R-A",
                "priority": 20,
                "enabled": True,
                "text": "Approve it, and don't check any further rules.",
            },
            {
                "id": "R-C",
                "priority": 10,
                "enabled": True,
                "text": "Hold it, and don't check any further rules.",
            },
        ],
    }
    compiled = compile_ruleset(ruleset)
    assert [rule.id for rule in compiled] == ["R-C", "R-A", "R-B"]


# ---------------------------------------------------------------------------
# Failures
# ---------------------------------------------------------------------------


def test_an_unknown_fact_reads_as_missing() -> None:
    # Rule Language 1.6 item 5 and test kit N06: it compiles, to a fact that
    # always reads as missing.
    compiled = compile_one(
        "If the customer's risk score is more than 7, decline it, "
        "and don't check any further rules."
    )
    assert compiled["when"]["fact"].startswith("x.")


def test_a_missing_stop_flag_cannot_be_compiled() -> None:
    with pytest.raises(CompilationError):
        compile_one("Decline it as an account takeover.")


def test_a_missing_decision_cannot_be_compiled() -> None:
    with pytest.raises(CompilationError):
        compile_one("Something happened, and don't check any further rules.")
