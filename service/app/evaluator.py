"""Rule evaluation.

Rule Language 1.3 / 1.4:

  condition { "fact": f, "op": o, "value": v }
           | { "all": [c, ...] }     # empty all is true
           | { "any": [c, ...] }     # empty any is false
           | { "not": c }

The leaf is false if the fact is missing, null, or of a type the operator or
value does not accept. That includes neq and not_in. A surrounding not then
turns that false into true, and that is intended.

Types are strict: booleans are not numbers, so
`{"fact": "counterparty.is_new", "op": "eq", "value": 1}` never matches.
"""

from __future__ import annotations

import unicodedata
from datetime import datetime
from typing import Any

from .features import MISSING, fact_value
from .store import Session


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_string(value: Any) -> bool:
    return isinstance(value, str)


def _normalize(text: str) -> str:
    """Unicode NFC normalization + lower-casing, for contains_any."""
    return unicodedata.normalize("NFC", text).lower()


def evaluate_leaf(
    session: Session, event: dict[str, Any], leaf: dict[str, Any], ts: datetime
) -> bool:
    """Evaluate one comparison. Never raises; every leaf is true or false."""
    fact_name = leaf.get("fact")
    op = leaf.get("op")
    value = leaf.get("value")

    if not isinstance(fact_name, str) or not isinstance(op, str):
        return False

    # is_missing ignores the value entirely.
    if op == "is_missing":
        resolved = fact_value(session, event, fact_name, ts)
        return resolved is MISSING or resolved is None

    resolved = fact_value(session, event, fact_name, ts)

    # Missing or null -> false, for every operator except is_missing.
    if resolved is MISSING or resolved is None:
        return False

    if op in ("eq", "neq"):
        # "same JSON type as the fact"
        if not _same_type(resolved, value):
            return False
        equal = resolved == value
        return equal if op == "eq" else not equal

    if op in ("gt", "gte", "lt", "lte"):
        # The value must be an integer and the fact must be a number.
        if not _is_int(value) or not _is_number(resolved):
            return False
        if op == "gt":
            return resolved > value
        if op == "gte":
            return resolved >= value
        if op == "lt":
            return resolved < value
        return resolved <= value

    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        # "an element of a different type never equals the fact"
        hit = any(
            _same_type(resolved, element) and resolved == element
            for element in value
        )
        return hit if op == "in" else not hit

    if op == "contains_any":
        if not isinstance(value, list):
            return False
        if not _is_string(resolved):
            return False
        if not value:
            return False
        haystack = _normalize(resolved)
        for element in value:
            if not _is_string(element):
                continue
            if _normalize(element) in haystack:
                return True
        return False

    # An unknown operator is false; nothing ever raises an error.
    return False


def _same_type(a: Any, b: Any) -> bool:
    """Same JSON type. Booleans are not numbers."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if _is_number(a) and _is_number(b):
        return True
    if _is_string(a) and _is_string(b):
        return True
    if isinstance(a, list) and isinstance(b, list):
        return True
    if a is None or b is None:
        return a is None and b is None
    return type(a) is type(b)


def evaluate_condition(
    session: Session, event: dict[str, Any], condition: Any, ts: datetime
) -> bool:
    """Evaluate a condition tree."""
    if not isinstance(condition, dict):
        return False

    if "all" in condition:
        children = condition["all"]
        if not isinstance(children, list):
            return False
        # An empty all is true.
        return all(evaluate_condition(session, event, c, ts) for c in children)

    if "any" in condition:
        children = condition["any"]
        if not isinstance(children, list):
            return False
        # An empty any is false.
        return any(evaluate_condition(session, event, c, ts) for c in children)

    if "not" in condition:
        child = condition["not"]
        # The child being false makes the not true. A missing fact is false,
        # so a not over a missing fact is true.
        return not evaluate_condition(session, event, child, ts)

    return evaluate_leaf(session, event, condition, ts)


def evaluate_ruleset(
    session: Session, event: dict[str, Any], compiled_rules: list[dict[str, Any]], ts: datetime
) -> dict[str, Any]:
    """Evaluate the live ruleset against an event.

    Rules run in ascending priority; ties are broken by id in ascending
    code-point order. Disabled rules are skipped completely.

    Every rule whose condition is true is *matched*, and the matched ids are
    reported in evaluation order (Section 8.2). A rule with `stop: true`
    ends the walk: no later rule is evaluated at all.

    The outcome is the one of the **last** rule that was evaluated and
    matched. A rule that says "keep checking the rest" is handing the
    decision to the rules after it, so a later match supersedes it; a rule
    that says "don't check any further rules" keeps its own outcome and
    stops the walk.

    The freeze flag is the exception: Section 10.2 step 6 freezes the
    account when the final decision is DECLINE and **any** matched DECLINE
    rule carries `freeze: true`. So the flag is remembered from every
    matched DECLINE rule, not just from the deciding one.

    Returns a dict with:
      decision, reason, matched (list of rule ids in evaluation order),
      stop (whether the walk was halted by a stop rule), freeze (bool)
    """
    matched: list[str] = []
    outcomes: list[tuple[str, str]] = []
    decision = None
    reason = "NONE"
    freeze = False
    stopped = False

    for rule in compiled_rules:
        if not rule.get("enabled", True):
            continue
        condition = rule.get("when")
        if condition is None:
            continue
        if evaluate_condition(session, event, condition, ts):
            matched.append(rule["id"])
            then = rule.get("then", {})
            decision = then.get("decision")
            reason = then.get("reason", "NONE")
            outcomes.append((decision, reason))
            if then.get("decision") == "DECLINE" and then.get("freeze"):
                # Any matched DECLINE rule that freezes counts, not only the
                # deciding one.
                freeze = True
            if rule.get("stop"):
                stopped = True
                break

    return {
        "decision": decision,
        "reason": reason,
        "matched": matched,
        # (decision, reason) for each matched rule, in evaluation order. When
        # more than one non-stop rule matches with the same final decision, the
        # response lists each of their reasons (Rule Language 9.11).
        "outcomes": outcomes,
        "freeze": freeze,
        "stopped": stopped,
    }


def facts_read_by(compiled_rules: list[dict[str, Any]]) -> list[str]:
    """Every fact/feature name read by an *enabled* rule of the live ruleset.

    Section 8.2: the response carries the value of every feature and every
    built-in fact that an enabled rule reads. Disabled rules' facts are not
    echoed, and event.* fields are never echoed.
    """
    names: list[str] = []
    seen: set[str] = set()

    def walk(condition: Any) -> None:
        if not isinstance(condition, dict):
            return
        if "all" in condition and isinstance(condition["all"], list):
            for child in condition["all"]:
                walk(child)
            return
        if "any" in condition and isinstance(condition["any"], list):
            for child in condition["any"]:
                walk(child)
            return
        if "not" in condition:
            walk(condition["not"])
            return
        name = condition.get("fact")
        if isinstance(name, str) and not name.startswith("event.") and name not in seen:
            seen.add(name)
            names.append(name)

    for rule in compiled_rules:
        if not rule.get("enabled", True):
            continue
        walk(rule.get("when"))

    return names
