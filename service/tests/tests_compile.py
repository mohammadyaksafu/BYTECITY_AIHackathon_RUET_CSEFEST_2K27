"""Quick check: do the Night 0 rulesets compile to the documented rules?

Rule Language 1.7 states the expected compiled form for P-03 exactly. This
script compares our compiler's output against it.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.compiler.parser import compile_ruleset  # noqa: E402

EXPECTED_R1 = [
    {
        "id": "R-ATO-02",
        "when": {
            "all": [
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                {"fact": "counterparty.is_new", "op": "eq", "value": True},
                {
                    "any": [
                        {"fact": "event.amount", "op": "gte", "value": 50000},
                        {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                    ]
                },
            ]
        },
        "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
        "stop": True,
    }
]

EXPECTED_R2 = EXPECTED_R1 + [
    {
        "id": "R-ATO-03",
        "when": {
            "all": [
                {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            ]
        },
        "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
        "stop": False,
    }
]


def check(name, got, want):
    if got == want:
        print(f"PASS  {name}")
        return True
    print(f"FAIL  {name}")
    print("  got :", json.dumps(got, indent=2, sort_keys=True))
    print("  want:", json.dumps(want, indent=2, sort_keys=True))
    return False


def main():
    night = json.loads(
        (Path(__file__).resolve().parents[2] / "problem_set" / "Night_Watch_Night_0.json").read_text(
            encoding="utf-8"
        )
    )

    ok = True
    for delivery in night["deliveries"]:
        event = delivery["event"]
        if event["type"] == "SESSION_START":
            ruleset = event["config"]["rules"]
            got = compile_ruleset(ruleset)
            ok &= check(f"{event['type']} {ruleset['version']}", got, EXPECTED_R1)
        elif event["type"] == "RULES_UPDATE":
            ruleset = event["rules"]
            got = compile_ruleset(ruleset)
            ok &= check(f"{event['type']} {ruleset['version']}", got, EXPECTED_R2)

    print()
    print("ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
