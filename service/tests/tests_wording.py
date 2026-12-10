"""The desk's wordings, and what each one has to compile to.

Rule Language 1.7 says the wording is free: the same rule may be said
differently from one ruleset to the next, and the outcome may come first
or last. What is fixed is the *meaning*, so every wording of a rule has to
compile to the same compiled rule.

This file holds the wordings that are easy to get wrong, and the compiled
form each one has to produce. A rule the parser reads one way here and
another way there is a rule that costs marks on every event it touches.

Run it with:  python tests_wording.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.compiler.parser import compile_rule_text  # noqa: E402

# ---------------------------------------------------------------------------
# The compiled forms
# ---------------------------------------------------------------------------

#: "the amount is 40000 Taka or more", declined, frozen.
AMOUNT_RULE = {
    "id": "R-1",
    "when": {"fact": "event.amount", "op": "gte", "value": 40000},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
    "stop": True,
}

#: The same, without the freeze.
AMOUNT_RULE_NO_FREEZE = {
    "id": "R-1",
    "when": {"fact": "event.amount", "op": "gte", "value": 40000},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
    "stop": True,
}

#: "the counterparty is a confirmed fraudster".
FRAUD_PAYEE_RULE = {
    "id": "R-1",
    "when": {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
    "stop": True,
}

#: "the customer has failed to log in 2 or more times in the 45 minutes
#: before this event".
FAILED_LOGINS_RULE = {
    "id": "R-1",
    "when": {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
    "stop": True,
}

#: "the customer's SIM was swapped 60 minutes ago or less".
SIM_SWAP_RULE = {
    "id": "R-1",
    "when": {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
    "stop": False,
}


#: Every wording, and the compiled form it has to produce.
CASES: list[tuple[str, str, dict]] = [
    (
        "the freeze phrase right after the reason",
        "Decline it as an account takeover and freeze the account when the "
        "amount is 40000 Taka or more, and don't check any further rules.",
        AMOUNT_RULE,
    ),
    (
        "the freeze phrase at the end of the condition",
        "Decline it as an account takeover when the amount is 40000 Taka or "
        "more, and freeze the account, and don't check any further rules.",
        AMOUNT_RULE,
    ),
    (
        "the freeze phrase between the condition and the outcome",
        "If the amount is 40000 Taka or more, and freeze the account, then "
        "decline it as an account takeover, and don't check any further rules.",
        AMOUNT_RULE,
    ),
    (
        "the freeze phrase after the outcome, before the stop phrase",
        "Decline it as an account takeover, freeze the account, when the "
        "amount is 40000 Taka or more, and don't check any further rules.",
        AMOUNT_RULE,
    ),
    (
        "no freeze at all",
        "Decline it as an account takeover when the amount is 40000 Taka or "
        "more, and don't check any further rules.",
        AMOUNT_RULE_NO_FREEZE,
    ),
    (
        "keep checking the rest",
        "Decline it as an account takeover when the amount is 40000 Taka or "
        "more, and keep checking the rest.",
        {
            "id": "R-1",
            "when": {"fact": "event.amount", "op": "gte", "value": 40000},
            "then": {
                "decision": "DECLINE",
                "reason": "ACCOUNT_TAKEOVER",
                "freeze": False,
            },
            "stop": False,
        },
    ),
    (
        "the outcome last",
        "If the amount is 40000 Taka or more, then decline it as an account "
        "takeover, and don't check any further rules.",
        AMOUNT_RULE_NO_FREEZE,
    ),
    (
        "the confirmed fraud payee",
        "Decline it as an account takeover when the counterparty is a "
        "confirmed fraudster, and don't check any further rules.",
        FRAUD_PAYEE_RULE,
    ),
    (
        "the failed logins feature",
        "Decline it as an account takeover when the customer has failed to "
        "log in 2 or more times in the 45 minutes before this event, and "
        "don't check any further rules.",
        FAILED_LOGINS_RULE,
    ),
    (
        "the SIM swap feature",
        "Hold it for the analysts as an account takeover when the customer's "
        "SIM was swapped 60 minutes ago or less, and keep checking the rest.",
        SIM_SWAP_RULE,
    ),
    (
        "the SIM swap feature, the other way round",
        "Hold it for the analysts as an account takeover when the customer's "
        "latest SIM swap was 60 minutes ago or less, and keep checking the "
        "rest.",
        SIM_SWAP_RULE,
    ),
]


def main() -> int:
    ok = True

    for name, text, want in CASES:
        try:
            got = compile_rule_text("R-1", text)
        except Exception as exc:  # noqa: BLE001 - the message is the report
            ok = False
            print(f"FAIL  {name}")
            print(f"        {type(exc).__name__}: {exc}")
            continue

        if got == want:
            print(f"PASS  {name}")
            continue

        ok = False
        print(f"FAIL  {name}")
        print("       text:", text)
        print("       got :", json.dumps(got, sort_keys=True))
        print("       want:", json.dumps(want, sort_keys=True))

    print()
    print("ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
