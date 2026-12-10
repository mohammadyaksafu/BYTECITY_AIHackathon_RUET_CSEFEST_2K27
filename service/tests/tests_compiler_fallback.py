"""Check the compiler's three strategies.

  1. the deterministic parser (the default),
  2. the hybrid path (deterministic first, then the model),
  3. the LLM-only path.

The model is replaced by a fake, so the test needs no network and no key.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.compiler.facade import (  # noqa: E402
    CompileError,
    Compiler,
    LlmBackend,
    LlmSuggestion,
)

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


class FakeBackend(LlmBackend):
    """A stand-in for the model, used to test the fallback paths."""

    def __init__(self, answer=None, answers=None, available=True):
        #: One answer for every rule.
        self.answer = answer
        #: One answer per rule id.
        self.answers = answers or {}
        self._available = available
        self.calls = []

    def available(self):
        return self._available

    def suggest(self, rule_id, text, hints=""):
        self.calls.append((rule_id, text, hints))
        answer = self.answers.get(rule_id, self.answer)
        if answer is None:
            raise CompileError("fake backend has no answer")
        return answer


def load_rulesets():
    night = json.loads(
        (Path(__file__).resolve().parents[2] / "problem_set" / "Night_Watch_Night_0.json").read_text(
            encoding="utf-8"
        )
    )
    start = None
    update = None
    for delivery in night["deliveries"]:
        event = delivery["event"]
        if event["type"] == "SESSION_START":
            start = event["config"]["rules"]
        elif event["type"] == "RULES_UPDATE":
            update = event["rules"]
    return start, update


def check(name, got, want):
    if got == want:
        print(f"PASS  {name}")
        return True
    print(f"FAIL  {name}")
    print("  got :", json.dumps(got, indent=2, sort_keys=True))
    print("  want:", json.dumps(want, indent=2, sort_keys=True))
    return False


def main():
    start, update = load_rulesets()
    ok = True

    # -- 1. the deterministic path ------------------------------------
    compiler = Compiler(backend=None)
    got = compiler.compile_ruleset(start)
    ok &= check("deterministic R-1", got, EXPECTED_R1)
    ok &= check(
        "deterministic strategy",
        compiler.last_report.strategy,
        "deterministic",
    )
    ok &= check("no model was called", compiler.last_report.per_rule, {"R-ATO-02": "deterministic"})

    # -- 2. the hybrid path --------------------------------------------
    # The model is only reached when the deterministic parser fails, so we
    # use a rule the parser cannot read.
    hard = {
        "version": "R-X",
        "rules": [
            {
                "id": "R-X-01",
                "priority": 1,
                "text": (
                    "When the customer has failed to log in 2 or more times in the 45 minutes "
                    "before this event, and their SIM was swapped 60 minutes ago or less, "
                    "hold it for the analysts as an account takeover, and keep checking the rest."
                ),
            },
            {
                # A rule the deterministic parser cannot read: the fact is
                # named in words the table does not use.
                "id": "R-X-02",
                "priority": 2,
                "text": (
                    "Approve it with no fraud reason when the payment left the account "
                    "through a rail the desk has never seen before, and keep checking the rest."
                ),
            },
        ],
    }
    backend = FakeBackend(
        answers={
            "R-X-01": LlmSuggestion(
                when={
                    "all": [
                        {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                    ]
                },
                decision="HOLD",
                reason="ACCOUNT_TAKEOVER",
                freeze=False,
                stop=False,
            ),
            "R-X-02": LlmSuggestion(
                when={"fact": "event.rail", "op": "eq", "value": "RTGS"},
                decision="APPROVE",
                reason="NONE",
                freeze=False,
                stop=False,
            ),
        }
    )
    compiler = Compiler(backend=backend)
    got = compiler.compile_ruleset(hard)
    ok &= check(
        "hybrid uses the model only where the parser failed",
        compiler.last_report.per_rule,
        {"R-X-01": "deterministic", "R-X-02": "hybrid"},
    )
    ok &= check(
        "hybrid result",
        got[1]["when"],
        {"fact": "event.rail", "op": "eq", "value": "RTGS"},
    )
    ok &= check("the model was called once", len(backend.calls), 1)
    ok &= check("the model was given hints", bool(backend.calls[0][2]), True)

    # -- 3. the LLM-only path -----------------------------------------
    backend2 = FakeBackend(
        answers={
            "R-X-01": LlmSuggestion(
                when={"fact": "event.amount", "op": "gte", "value": 1000},
                decision="DECLINE",
                reason="CARD_TESTING",
                freeze=False,
                stop=True,
            ),
            "R-X-02": LlmSuggestion(
                when={"fact": "event.rail", "op": "eq", "value": "RTGS"},
                decision="APPROVE",
                reason="NONE",
                freeze=False,
                stop=False,
            ),
        }
    )
    compiler = Compiler(backend=backend2, prefer="llm")
    got = compiler.compile_ruleset(hard)
    ok &= check("llm-only strategy", compiler.last_report.strategy, "llm")
    ok &= check(
        "llm-only result",
        got[0]["then"],
        {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": False},
    )

    # -- 4. a model that invents a keyword is refused ------------------
    backend3 = FakeBackend(
        answers={
            "R-X-01": LlmSuggestion(
                when={"fact": "f.not_a_real_feature", "op": "eq", "value": True},
                decision="DECLINE",
                reason="NONE",
                freeze=False,
                stop=True,
            ),
            "R-X-02": LlmSuggestion(
                when={"fact": "event.rail", "op": "eq", "value": "RTGS"},
                decision="APPROVE",
                reason="NONE",
                freeze=False,
                stop=False,
            ),
        }
    )
    compiler = Compiler(backend=backend3, prefer="llm")
    try:
        compiler.compile_ruleset(hard)
        print("FAIL  an invented keyword is refused")
        ok = False
    except CompileError as exc:
        ok &= check("an invented keyword is refused", "unknown fact" in str(exc), True)

    # -- 5. with no model, a hard rule is a compile failure -----------
    compiler = Compiler(backend=None)
    try:
        compiler.compile_ruleset(hard)
        print("FAIL  no model means a compile failure")
        ok = False
    except CompileError:
        print("PASS  no model means a compile failure")
    else:
        ok = False

    print()
    print("ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
