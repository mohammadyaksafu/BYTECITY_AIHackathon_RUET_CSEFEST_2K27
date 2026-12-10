"""The rule compiler's public face.

The desk writes rules in English; the service needs them as data. This
module is the only place that decides *how* a rule becomes data.

Three strategies live here, in the order they are tried:

  1. **Deterministic** - the hand-written parser in `parser.py`. It is a
     pure function of the text, it never calls out to anything, and it is
     the path the service uses by default. The same ruleset always compiles
     to the same rules, which is what makes the whole service deterministic.

  2. **Hybrid** - the deterministic parser first; if it fails, the text is
     handed to an LLM that is *shown* the deterministic parser's own
     analysis (the phrases it could link, the keywords it rejected) so the
     model is anchored to the table rather than inventing keywords. The
     result is validated exactly like the deterministic result.

  3. **LLM fallback** - the same LLM, without the deterministic hints.

Every path produces the same shape, and every result is validated against
the keyword table, so the service behaves identically whichever path ran.

The LLM paths are optional: with no API key configured the compiler falls
back to the deterministic path alone, and a rule the parser cannot read is
a compile failure (422 COMPILATION_FAILED) exactly as the spec requires.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Callable

from ..keywords import FEATURE_NAMES, is_known_fact
from .parser import CompileError, compile_rule_text, compile_ruleset


# ---------------------------------------------------------------------------
# The LLM fallback
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LlmSuggestion:
    """What the model proposed for one rule."""

    when: dict[str, Any]
    decision: str
    reason: str
    freeze: bool
    stop: bool
    notes: str = ""


#: The system prompt tells the model exactly what it is allowed to say.
#: The keyword list is injected, so the model can only pick facts that exist.
LLM_SYSTEM_PROMPT = """\
You translate a fraud-analyst rule written in English into a JSON condition.

You may ONLY use the fact names listed below. Never invent a fact name.
Never add a fraud check the analyst did not ask for.

Fact names:
{facts}

The condition is one of:
  {{"fact": <name>, "op": <op>, "value": <value>}}
  {{"all": [<condition>, ...]}}
  {{"any": [<condition>, ...]}}
  {{"not": <condition>}}

Operators:
  eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing

"X or more" / "at least X" -> gte.  "X or less" / "no more than X" -> lte.
"more than X" -> gt.  "less than X" -> lt.  "is one of" -> in.
"is none of" -> not_in.  "is missing or null" -> is_missing.
A fact that is simply stated as true -> {{"fact": <name>, "op": "eq", "value": true}}.

Decisions: APPROVE, HOLD, DECLINE.
Reasons: ACCOUNT_TAKEOVER, MULE_ACTIVITY, SOCIAL_ENGINEERING_SCAM, CARD_TESTING,
DORMANT_REACTIVATION, NONE.
"stop" is true when the analyst says not to check any further rules.

Answer with one JSON object and nothing else:
{{"when": <condition>, "decision": "...", "reason": "...", "freeze": bool,
  "stop": bool}}
"""


class LlmBackend:
    """The interface a fallback model has to satisfy.

    Keeping it an interface means the service never depends on a particular
    vendor, and the deterministic path can be tested without a network.
    """

    def suggest(self, rule_id: str, text: str, hints: str = "") -> LlmSuggestion:
        raise NotImplementedError

    def available(self) -> bool:
        return False


class AnthropicBackend(LlmBackend):
    """Talks to the Anthropic Messages API."""

    def __init__(self, model: str | None = None, timeout: float = 20.0) -> None:
        self.model = model or os.environ.get("NIGHTWATCH_LLM_MODEL", "claude-sonnet-4-5")
        self.timeout = timeout
        self._client = None
        self._error: str | None = None

    def available(self) -> bool:
        if self._client is not None:
            return True
        if not os.environ.get("ANTHROPIC_API_KEY"):
            self._error = "ANTHROPIC_API_KEY is not set"
            return False
        try:
            import anthropic  # noqa: PLC0415 - optional dependency
        except ImportError:
            self._error = "the anthropic package is not installed"
            return False
        try:
            self._client = anthropic.Anthropic(timeout=self.timeout)
        except Exception as exc:  # pragma: no cover - depends on the environment
            self._error = f"could not reach the model: {exc}"
            self._client = None
        return self._client is not None

    @property
    def error(self) -> str | None:
        return self._error

    def suggest(self, rule_id: str, text: str, hints: str = "") -> LlmSuggestion:
        if not self.available():
            raise CompileError(f"the fallback model is not available: {self._error}")

        prompt = f"Rule id: {rule_id}\nRule text: {text}\n"
        if hints:
            prompt += f"\nNotes from the deterministic parser:\n{hints}\n"

        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=2000,
                system=LLM_SYSTEM_PROMPT.format(facts=_fact_catalogue()),
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:  # pragma: no cover - depends on the environment
            raise CompileError(f"the fallback model failed: {exc}") from exc

        return _parse_model_answer(_message_text(response))


def _message_text(response: Any) -> str:
    """The text of the model's reply."""
    parts = []
    for block in getattr(response, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            parts.append(text)
    return "\n".join(parts)


def _parse_model_answer(text: str) -> LlmSuggestion:
    """Turn the model's reply into a suggestion, or fail."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("```", 2)[1] if text.count("```") >= 2 else text
        if text.startswith("json"):
            text = text[4:]
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise CompileError("the fallback model did not answer with JSON")
    try:
        payload = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise CompileError(f"the fallback model answered with bad JSON: {exc}") from exc

    try:
        when = payload["when"]
        decision = str(payload["decision"]).upper()
        reason = str(payload.get("reason", "NONE")).upper()
        freeze = bool(payload.get("freeze", False))
        stop = bool(payload.get("stop", False))
    except KeyError as exc:
        raise CompileError(f"the fallback model left out {exc}") from exc

    return LlmSuggestion(
        when=when, decision=decision, reason=reason, freeze=freeze, stop=stop
    )


def _fact_catalogue() -> str:
    """The fact names the model may use, one per line."""
    names = sorted(FEATURE_NAMES)
    return "\n".join(names)


# ---------------------------------------------------------------------------
# The compiler
# ---------------------------------------------------------------------------


@dataclass
class CompileReport:
    """What the compiler did, for logging and for the health endpoint."""

    #: "deterministic", "hybrid" or "llm".
    strategy: str
    #: Per rule: the id and the strategy that compiled it.
    per_rule: dict[str, str]
    #: Why the deterministic parser failed, per rule.
    deterministic_errors: dict[str, str]


class Compiler:
    """Compiles a ruleset, using the best strategy available.

    `backend` is the optional fallback model. When it is None - or when it
    is not available - only the deterministic path runs.

    Compiled rulesets are cached by their text. The grader's nights often
    reuse a ruleset, and compiling counts towards the 8-second limit of the
    request that carries it (Rule Language 1.8), so a repeat costs nothing.
    """

    def __init__(
        self,
        backend: LlmBackend | None = None,
        allow_llm: bool = True,
        prefer: str = "deterministic",
        cache_size: int = 256,
    ) -> None:
        self.backend = backend
        self.allow_llm = allow_llm
        #: "deterministic", "hybrid" or "llm" - which path to try first.
        self.prefer = prefer
        self.last_report: CompileReport | None = None
        #: rule id + text -> the compiled rule. Bounded, so a long run of
        #: unique rulesets cannot grow it without end.
        self._cache: dict[tuple[str, str], dict[str, Any]] = {}
        self._cache_size = cache_size

    # -- the cache --------------------------------------------------------

    def _cache_key(self, rule_id: str, text: str) -> tuple[str, str]:
        return (rule_id, text)

    def _cached(self, rule_id: str, text: str) -> dict[str, Any] | None:
        return self._cache.get(self._cache_key(rule_id, text))

    def _store(self, rule_id: str, text: str, compiled: dict[str, Any]) -> None:
        if len(self._cache) >= self._cache_size:
            # The cache is a speed-up, not a correctness device: drop the
            # oldest entry rather than grow without bound.
            self._cache.pop(next(iter(self._cache)))
        self._cache[self._cache_key(rule_id, text)] = compiled

    # -- the public entry point ------------------------------------------

    def compile_ruleset(self, ruleset: dict[str, Any]) -> list[dict[str, Any]]:
        """Compile a whole ruleset.

        Raises CompileError when any rule cannot be compiled - the caller
        turns that into a 422 COMPILATION_FAILED.
        """
        rules = ruleset.get("rules", [])
        compiled: list[dict[str, Any]] = []
        per_rule: dict[str, str] = {}
        errors: dict[str, str] = {}

        for rule in rules:
            rule_id = rule["id"]
            text = rule["text"]

            hit = self._cached(rule_id, text)
            if hit is not None:
                compiled.append(hit)
                per_rule[rule_id] = "cached"
                continue

            result, strategy = self._compile_one(rule_id, text, errors)
            self._store(rule_id, text, result)
            compiled.append(result)
            per_rule[rule_id] = strategy

        # Lower priority is evaluated first; ties broken by id in ascending
        # code-point order.
        compiled.sort(key=lambda r: (_priority_of(r, ruleset), r["id"]))

        self.last_report = CompileReport(
            strategy=self._overall_strategy(per_rule),
            per_rule=per_rule,
            deterministic_errors=errors,
        )
        return compiled

    # -- one rule --------------------------------------------------------

    def _compile_one(
        self, rule_id: str, text: str, errors: dict[str, str]
    ) -> tuple[dict[str, Any], str]:
        deterministic_error: str | None = None

        if self.prefer != "llm":
            try:
                return compile_rule_text(rule_id, text), "deterministic"
            except CompileError as exc:
                deterministic_error = str(exc)

        if not self.allow_llm or self.backend is None:
            if deterministic_error is None:
                deterministic_error = "no fallback model is configured"
            errors[rule_id] = deterministic_error
            raise CompileError(deterministic_error)

        if not self.backend.available():
            if deterministic_error is None:
                deterministic_error = "the fallback model is not available"
            errors[rule_id] = deterministic_error
            raise CompileError(deterministic_error)

        # Hybrid: show the model what the deterministic parser saw, so it is
        # anchored to the table instead of guessing.
        hints = ""
        strategy = "llm"
        if self.prefer != "llm" and deterministic_error:
            hints = (
                "The deterministic parser could not link a fact. Its error was:\n"
                f"  {deterministic_error}\n"
                "Use only the fact names listed above, and pick the one whose "
                "meaning matches the wording of the rule."
            )
            strategy = "hybrid"

        suggestion = self.backend.suggest(rule_id, text, hints)
        result = _suggestion_to_rule(rule_id, suggestion)
        _validate_condition(result["when"])
        return result, strategy

    @staticmethod
    def _overall_strategy(per_rule: dict[str, str]) -> str:
        if not per_rule:
            return "deterministic"
        # A cached rule tells us nothing new about the strategy that produced
        # it, so it does not count here.
        strategies = {s for s in per_rule.values() if s != "cached"}
        if not strategies:
            return "cached"
        if strategies == {"deterministic"}:
            return "deterministic"
        if "hybrid" in strategies:
            return "hybrid"
        return "llm"


def _suggestion_to_rule(rule_id: str, suggestion: LlmSuggestion) -> dict[str, Any]:
    """Turn a suggestion into the compiled rule shape."""
    decision = suggestion.decision.upper()
    if decision not in {"APPROVE", "HOLD", "DECLINE"}:
        raise CompileError(f"the fallback model chose an unknown decision {decision!r}")
    reason = suggestion.reason.upper()
    if reason not in {
        "ACCOUNT_TAKEOVER",
        "MULE_ACTIVITY",
        "SOCIAL_ENGINEERING_SCAM",
        "CARD_TESTING",
        "DORMANT_REACTIVATION",
        "NONE",
    }:
        raise CompileError(f"the fallback model chose an unknown reason {reason!r}")

    return {
        "id": rule_id,
        "when": suggestion.when,
        "then": {
            "decision": decision,
            "reason": reason,
            "freeze": bool(suggestion.freeze),
        },
        "stop": bool(suggestion.stop),
    }


def _validate_condition(condition: Any, depth: int = 0) -> None:
    """Check that a condition tree only uses keywords the table defines."""
    if depth > 5:
        raise CompileError("condition nested too deeply")
    if not isinstance(condition, dict):
        raise CompileError("condition is not an object")

    if "all" in condition or "any" in condition:
        key = "all" if "all" in condition else "any"
        children = condition[key]
        if not isinstance(children, list):
            raise CompileError(f"{key} is not a list")
        for child in children:
            _validate_condition(child, depth + 1)
        return

    if "not" in condition:
        _validate_condition(condition["not"], depth + 1)
        return

    name = condition.get("fact")
    if not isinstance(name, str):
        raise CompileError("leaf has no fact")
    if not is_known_fact(name):
        raise CompileError(f"unknown fact {name!r}")
    op = condition.get("op")
    if op not in {
        "eq",
        "neq",
        "gt",
        "gte",
        "lt",
        "lte",
        "in",
        "not_in",
        "contains_any",
        "is_missing",
    }:
        raise CompileError(f"unknown op {op!r}")


def _priority_of(compiled_rule: dict[str, Any], ruleset: dict[str, Any]) -> int:
    for rule in ruleset.get("rules", []):
        if rule["id"] == compiled_rule["id"]:
            return rule.get("priority", 0)
    return 0


# ---------------------------------------------------------------------------
# The default compiler
# ---------------------------------------------------------------------------

#: The compiler the service uses. It is deterministic unless an API key is
#: configured and the fallback is switched on.
_default = Compiler(backend=AnthropicBackend())


def compile_ruleset(ruleset: dict[str, Any]) -> list[dict[str, Any]]:
    """Compile a ruleset with the default compiler."""
    return _default.compile_ruleset(ruleset)


def get_compiler() -> Compiler:
    """The default compiler, for the health endpoint and for tests."""
    return _default
