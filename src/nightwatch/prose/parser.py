"""The deterministic rule compiler.

Turns one piece of spoken English into a compiled rule:

    { "id": ..., "when": <condition>, "then": {decision, reason, freeze},
      "stop": bool }

The pipeline is:

  1. split the text into its *condition* part and its *outcome* part;
  2. parse the condition part into a condition tree;
  3. parse the outcome part into (decision, reason, freeze, stop).

Every step is a pure function of the text, so the same ruleset always compiles
to the same rule - which is what makes the whole service deterministic.

If any step cannot be resolved, the rule does not compile, and the caller
answers 422 COMPILATION_FAILED.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .keywords import FEATURE_NAMES, is_known_fact
from . import lexicon as lex
from . import links


class CompileError(Exception):
    """The text could not be turned into a rule."""


# ---------------------------------------------------------------------------
# Text normalisation
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"\b(\d+)\b")

#: "60 minutes ago or less" / "at least 60 minutes ago" - the number comes
#: *before* the boundary word, which is the opposite of the usual order.
_AGO_COMPARISON = re.compile(
    r"(?P<n>\d+)\s+minutes?\s+ago\s+(?P<word>or\s+less|or\s+more|at\s+least|no\s+more\s+than)",
    re.IGNORECASE,
)

#: "sent 1 or more outgoing payments" / "failed 3 or less times" - the number
#: comes before the boundary word, and the fact is named before the number.
#: A unit may sit between the number and the word: "50000 Taka or more".
_NUMBER_FIRST_COMPARISON = re.compile(
    r"(?P<n>\d+)\s*(?:taka|tk|bd)\b\s*"
    r"(?P<word>or\s+more|or\s+less|at\s+least|no\s+more\s+than)\b"
    r"|(?P<n2>\d+)\s+"
    r"(?P<word2>or\s+more|or\s+less|at\s+least|no\s+more\s+than)\b",
    re.IGNORECASE,
)


def _normalise(text: str) -> str:
    """Collapse whitespace and unify quotes so the patterns behave."""
    text = text.replace("’", "'").replace("‘", "'")
    text = text.replace("“", '"').replace("”", '"')
    text = re.sub(r"\s+", " ", text)
    return text.strip()


#: The boundary words that may sit *inside* the name of a feature.
_OPERATOR_WORDS_RE = re.compile(
    r"\b(?:at\s+least|no\s+more\s+than|or\s+more|or\s+less|more\s+than|"
    r"less\s+than|or\s+equal\s+to|is\s+equal\s+to|equals)\b",
    re.IGNORECASE,
)


def _strip_operator_words(text: str) -> str:
    """Remove the boundary words from a clause, so the rest can be linked."""
    text = _OPERATOR_WORDS_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip(" ,.")


# ---------------------------------------------------------------------------
# Outcome parsing
# ---------------------------------------------------------------------------


@dataclass
class Outcome:
    decision: str
    reason: str
    freeze: bool
    stop: bool


def parse_outcome(text: str, stop: bool | None = None) -> Outcome:
    """Parse the outcome part of a rule text.

    The outcome is always said completely, once:
      decision: "approve it" / "hold it" / "decline it"
      reason:   "as an account takeover" / ... / "with no fraud reason"
      freeze:   "and freeze the account"
      stop:     "and don't check any further rules" / "and keep checking the rest"

    The stop flag may be passed in when the splitter has already found the
    stop phrase (which can sit outside the outcome, as in "Once that matches,
    don't check any further rules").
    """
    decision = None
    for pattern, value in lex.DECISION_WORDS:
        if pattern.search(text):
            decision = value
            break
    if decision is None:
        raise CompileError(f"no decision word in outcome: {text!r}")

    reason = "NONE"
    for pattern, value in lex.REASON_WORDS:
        if pattern.search(text):
            reason = value
            break

    freeze = bool(lex.FREEZE_PHRASE.search(text))

    if stop is None:
        if lex.STOP_PHRASE.search(text):
            stop = True
        elif lex.CONTINUE_PHRASE.search(text):
            stop = False
        else:
            raise CompileError(f"no stop phrase in outcome: {text!r}")

    return Outcome(decision=decision, reason=reason, freeze=freeze, stop=stop)


def split_text(text: str) -> tuple[str, str, bool]:
    """Split a rule text into (condition part, outcome part, stop flag).

    The desk may put the outcome first ("Decline it as an account takeover and
    freeze the account when three things come together: ... Once that matches,
    don't check any further rules.") or last ("If ..., then decline it as ...").

    Both forms always end with the stop phrase, so the stop phrase is the
    reliable end of the text.
    """
    text = _normalise(text)

    # "and freeze the account" always belongs to the outcome, never to the
    # condition. The desk may say it right after the reason ("decline it as
    # an account takeover and freeze the account when ...") or at the very
    # end of the sentence ("decline it as an account takeover when the
    # amount is 40000 Taka or more, and freeze the account"). Both are the
    # same rule, so the phrase is taken out of the text before the text is
    # split, and put back into the outcome afterwards.
    freeze = bool(lex.FREEZE_PHRASE.search(text))
    text = lex.FREEZE_PHRASE.sub(" ", text)
    # Taking the phrase out can leave two commas in a row, or a comma
    # before a word that now ends the sentence.
    text = re.sub(r"\s*,\s*,", ",", text)
    text = re.sub(r",\s*(?=[,.;:])", "", text)

    # The outcome always contains a decision word. Find the first one.
    decision_match = None
    for pattern, _value in lex.DECISION_WORDS:
        m = pattern.search(text)
        if m and (decision_match is None or m.start() < decision_match.start()):
            decision_match = m
    if decision_match is None:
        raise CompileError(f"no decision word in text: {text!r}")

    decision_start = decision_match.start()

    # The stop phrase always ends the text.
    stop_match = None
    for pattern in (lex.STOP_PHRASE, lex.CONTINUE_PHRASE):
        m = pattern.search(text)
        if m and (stop_match is None or m.start() > stop_match.start()):
            stop_match = m
    if stop_match is None:
        raise CompileError(f"no stop phrase in text: {text!r}")

    # Does the outcome come first? Then the condition is introduced by
    # "when"/"if"/"once" between the decision word and the stop phrase.
    intro = _re_intro(text[decision_start:stop_match.start()])

    if intro is not None:
        # Outcome first: "Decline it as ... when <condition>. Once that
        # matches, don't check any further rules."
        outcome_part = text[decision_start : decision_start + intro.start()].strip(" ,.;")
        condition_part = text[
            decision_start + intro.end() : stop_match.start()
        ].strip(" ,.;:")
    else:
        # Outcome last: "If <condition>, then decline it as ...".
        condition_part = text[:decision_start].strip(" ,.;")
        outcome_part = text[decision_start : stop_match.end()].strip()

    # The freeze phrase was taken out of the text before the split, so it
    # goes back into the outcome: it is said once, with the outcome, and
    # never as part of the condition.
    if freeze:
        outcome_part = f"{outcome_part} and freeze the account"

    if not condition_part:
        raise CompileError(f"no condition part in text: {text!r}")

    # The condition part may end with the word that introduces the outcome:
    # "... in the 10 minutes before this one, then decline it as ...".
    # The stop phrase is often written as ", and don't check any further
    # rules", so the condition can also be left with a dangling ", and".
    # Either way there may be more than one of these, so they are taken
    # off until nothing is left.
    for pattern in (
        r"[\s,;:.]*\b(?:then|and\s+then|so|and\s+so)\s*$",
        r"[\s,;:.]*\b(?:and|or|but)\s*$",
    ):
        previous = None
        while previous != condition_part:
            previous = condition_part
            condition_part = re.sub(
                pattern, "", condition_part, flags=re.IGNORECASE
            ).strip()

    if not condition_part:
        raise CompileError(f"no condition part in text: {text!r}")

    if lex.STOP_PHRASE.search(stop_match.group(0)):
        stop = True
    else:
        stop = False

    return condition_part, outcome_part, stop


def _re_intro(text: str) -> re.Match[str] | None:
    """Match the word that introduces the condition after an outcome-first text.

    The word must sit at a clause boundary, so "when" inside a phrase such as
    "the customer has failed to log in ... when ..." does not match.
    """
    return re.search(
        r"(?:^|[,\.;]\s*|\s)\b(?:when|if|once|whenever|in\s+case)\b",
        text,
        re.IGNORECASE,
    )


# ---------------------------------------------------------------------------
# Fact linking
# ---------------------------------------------------------------------------


def _fact_candidates(prefix: str) -> list[str]:
    """Candidate phrases for a fact, longest first.

    The desk writes a condition as a whole clause, so the fact may be preceded
    by context words ("it's a transfer to a payee they have never paid
    before"). We try the whole clause, then drop leading words one at a time,
    so the most specific reading wins.
    """
    prefix = prefix.strip()
    if not prefix:
        return []

    candidates = [prefix]

    # Drop trailing filler the desk adds before the operator.
    trimmed = re.sub(
        r"\b(?:is|was|were|are|has|have|had|been|being|be|of)\s*$", "", prefix
    ).strip()
    if trimmed and trimmed != prefix:
        candidates.append(trimmed)

    # Now drop leading words one at a time.
    words = trimmed.split()
    for start in range(1, len(words)):
        candidates.append(" ".join(words[start:]))

    # Also try the trailing part after a comma or a preposition.
    for chunk in re.split(r",\s*", trimmed):
        chunk = chunk.strip()
        if chunk and chunk not in candidates:
            candidates.append(chunk)

    # De-duplicate, keeping order.
    seen: set[str] = set()
    out: list[str] = []
    for candidate in candidates:
        if candidate and candidate not in seen:
            seen.add(candidate)
            out.append(candidate)
    return out


# ---------------------------------------------------------------------------
# Condition parsing
# ---------------------------------------------------------------------------


class _Parser:
    """Parses the condition part of a rule text into a condition tree.

    The desk always keeps these conventions:
      - every condition is said exactly once, and nothing else;
      - grouping is spoken ("both ... and ...", "either ... or ...",
        "all of these: ...", "any one of these: ...");
      - "it is not the case that ..." is said once over the group it covers.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        #: The candidate phrase the last linked fact came from.
        self._last_fact_candidate: str | None = None

    # -- helpers ---------------------------------------------------------
    def _rest(self) -> str:
        return self.text[self.pos :]

    def _skip_separators(self, keep_and: bool = False) -> None:
        """Skip the separators the desk puts between clauses.

        With `keep_and`, a bare "and" is left in place, because the caller
        decides whether it joins two conditions (all) or two alternatives
        (any).

        Leading whitespace is always skipped, so a pattern anchored at the
        start of the text still sees the word it is looking for.
        """
        pattern = (
            r"\s*(?:,\s*and\b|,\s*|\s*;\s*)\s*"
            if keep_and
            else r"\s*(?:,\s*and\b|,\s*|\s+and\s+|\s*;\s*)\s*"
        )
        while True:
            m = re.match(pattern, self._rest())
            if not m or m.end() == 0:
                break
            self.pos += m.end()

        # Any leftover whitespace.
        m = re.match(r"\s+", self._rest())
        if m:
            self.pos += m.end()

    # -- entry point -----------------------------------------------------
    def parse(self) -> dict[str, Any]:
        """Parse the whole condition part.

        Several conditions joined at the top level ("..., and ...") mean all
        of them must hold, so they are collected into an `all`.
        """
        children: list[dict[str, Any]] = []

        while True:
            self._skip_separators(keep_and=True)
            if not self._rest().strip(" ,.;,)"):
                break
            children.append(self.parse_condition())

            # A top-level "and" continues the list; "or" would be ambiguous,
            # and the desk never says a bare "A and B or C".
            rest = self._rest()
            m = re.match(r"(?:,\s*)?\s+and\s+", rest)
            if not m:
                break
            self.pos += m.end()

        leftover = self._rest().strip(" ,.;")
        if leftover:
            raise CompileError(f"unparsed condition text: {leftover!r}")

        if len(children) == 1:
            return children[0]
        if not children:
            raise CompileError("no condition found")
        return {"all": children}

    def parse_condition(self) -> dict[str, Any]:
        """Parse one condition (a leaf, or a group)."""
        self._skip_separators()
        rest = self._rest()

        # "it is not the case that ..." -> not
        m = lex.NOT_PHRASE.match(rest)
        if m:
            self.pos += m.end()
            child = self.parse_condition()
            return {"not": child}

        # "on top of both of those" adds one more condition to the group the
        # desk is already in; it does not open a new group.
        m = lex.CONTINUATION_PHRASE.match(rest)
        if m:
            self.pos += m.end()
            self._skip_separators()
            return self.parse_condition()

        # Grouping: "both ... and ...", "either ... or ...", "all of these:",
        # "any one of these:", "three things come together:".
        for pattern in lex.ALL_PHRASES:
            m = pattern.match(rest)
            if m:
                self.pos += m.end()
                children = self._parse_group_body("all")
                return {"all": children}

        for pattern in lex.ANY_PHRASES:
            m = pattern.match(rest)
            if m:
                self.pos += m.end()
                children = self._parse_group_body("any")
                return {"any": children}

        m = lex.COUNTED_GROUP_PHRASE.match(rest)
        if m:
            self.pos += m.end()
            children = self._parse_group_body("all")
            return {"all": children}

        return self.parse_leaf()

    def _parse_group_body(self, kind: str) -> list[dict[str, Any]]:
        """Parse the children of an all/any group.

        A spoken list uses commas ("three things come together: a, b, c"), while
        "both ... and ..." and "either ... or ..." use the word.
        """
        children: list[dict[str, Any]] = []
        while True:
            self._skip_separators()
            children.append(self.parse_condition())

            rest = self._rest()
            if not rest:
                break

            if kind == "any":
                # "either ... or ..." separates the alternatives.
                m = re.match(r"\s+or\s+", rest)
                if m:
                    self.pos += m.end()
                    continue
            else:
                # "both ... and ..." separates the conditions.
                m = re.match(r"\s+and\s+", rest)
                if m:
                    self.pos += m.end()
                    continue

            # A comma separates the children of a spoken list.
            m = re.match(r",\s*(?:and\s+)?", rest)
            if m:
                self.pos += m.end()
                continue
            break
        return children

    # -- leaves ----------------------------------------------------------
    def parse_leaf(self) -> dict[str, Any]:
        """Parse one comparison: a fact, an operator and a value."""
        self._skip_separators()
        rest = self._rest()

        # "is missing or null" -> is_missing
        m = lex.IS_MISSING_PHRASE.search(rest)
        if m and self._is_missing_leaf(rest, m):
            self.pos += m.end()
            return {"fact": self._fact_before(rest, m.start()), "op": "is_missing", "value": None}

        # "contains any of these, ignoring case: ..." -> contains_any
        m = lex.CONTAINS_ANY_PHRASE.search(rest)
        if m:
            fact = self._fact_before(rest, m.start())
            self.pos += m.end()
            values = self._read_quoted_list()
            return {"fact": fact, "op": "contains_any", "value": values}

        # "is one of ..." -> in ; "is none of ..." -> not_in
        for pattern, op in ((lex.IN_PHRASE, "in"), (lex.NOT_IN_PHRASE, "not_in")):
            m = pattern.search(rest)
            if m:
                fact = self._fact_before(rest, m.start())
                self.pos += m.end()
                values = self._read_quoted_list()
                return {"fact": fact, "op": op, "value": values}

        # "is not equal to" / "is something other than" -> neq
        m = lex.NEQ_PHRASE.search(rest)
        if m:
            fact = self._fact_before(rest, m.start())
            self.pos += m.end()
            value = self._read_value()
            return {"fact": fact, "op": "neq", "value": value}

        # Otherwise: find the fact, then the operator, then the value.
        try:
            fact, op, value = self._read_comparison()
        except CompileError:
            # A plain statement of a fact, with no comparison:
            # "it's a transfer to a payee they have never paid before".
            clause = self._read_boolean_clause()
            if clause is None:
                raise
            return clause
        return {"fact": fact, "op": op, "value": value}

    def _clause_span(self, rest: str) -> tuple[int, int]:
        """The (start, end) of the current clause inside `rest`.

        A clause ends at the next separator or grouping word, so the operator
        is only ever looked for inside the clause it belongs to. A boundary
        phrase like "or less" is part of the clause, not a separator, and
        separators inside parentheses do not end it either.
        """
        # Skip any leading separators so the clause is measured from its
        # first real word.
        start = 0
        m = re.match(r"\s*(?:,\s*)?(?:\s+and\s+)?", rest)
        if m:
            start = m.end()

        end = self._scan_clause_end(rest, start)
        return start, end

    @staticmethod
    def _scan_clause_end(rest: str, start: int) -> int:
        """Where the clause that begins at `start` ends.

        Parentheses are respected: the desk lists the four kinds of outgoing
        payment inside brackets, and those commas are not separators.
        """
        depth = 0
        i = start
        n = len(rest)
        while i < n:
            ch = rest[i]
            if ch == "(":
                depth += 1
                i += 1
                continue
            if ch == ")":
                depth -= 1
                i += 1
                continue
            if depth == 0:
                if ch == ",":
                    # ", and" ends the clause; a bare "," does too.
                    return i
                if ch == ";":
                    return i
                if rest.startswith(" and ", i) or rest.startswith(" or ", i):
                    # "or less", "or more", "or equal" are boundary words that
                    # belong to the clause, not separators.
                    if re.match(r" or (?:less|more|equal)\b", rest[i:], re.IGNORECASE):
                        i += 1
                        continue
                    return i
                if rest[i : i + 5].lower() == "both ":
                    return i
                if rest[i : i + 12].lower() == "on top of ":
                    return i
            i += 1
        return n

    def _is_missing_leaf(self, rest: str, m: re.Match[str]) -> bool:
        """True when "is missing or null" is the operator of this leaf.

        Guarded so that "the payee is missing or null" is not read as the
        fact being "the payee".
        """
        prefix = rest[: m.start()].strip()
        return bool(prefix)

    def _fact_before(self, rest: str, operator_start: int) -> str:
        """The fact named just before an operator phrase.

        The desk often uses pronouns and anaphora ("it's a transfer to a payee
        they have never paid before"), so the search walks backwards over the
        clause, dropping leading context until a keyword links.

        When nothing before the operator links, the phrase that straddles the
        operator is tried too - "this account already made at least 1
        outgoing payment" names f.out_count_10m as a whole.
        """
        prefix = rest[:operator_start].strip(" ,.")

        # The window the clause names may sit outside the phrase that names
        # the feature: "the customer has failed to log in 2 or more times in
        # the 45 minutes before this event".
        window = _window_minutes(rest)

        for candidate in _fact_candidates(prefix):
            fact = link_fact(candidate, window)
            if fact is not None:
                self._last_fact_candidate = candidate
                return fact

        # Fall back to a phrase that spans the operator.
        without_op = _strip_operator_words(rest)
        for candidate in _fact_candidates(without_op):
            fact = link_fact(candidate, window)
            if fact is not None:
                self._last_fact_candidate = candidate
                return fact
        raise CompileError(f"cannot link fact from {prefix!r}")

    def _link_fact(self, phrase: str) -> str | None:
        """Link a phrase to exactly one keyword of the table."""
        return link_fact(phrase)

    def _read_comparison(self) -> tuple[str, str, Any]:
        """Read `<fact> <operator> <value>`."""
        self._skip_separators()
        base = self.pos
        rest = self._rest()

        # Work only inside the current clause, so a later clause's words are
        # never mistaken for this one's operator.
        clause_start, clause_end = self._clause_span(rest)
        clause = rest[clause_start:clause_end]

        # The desk sometimes puts the number before the operator:
        # "the SIM was swapped 60 minutes ago or less" means
        # f.mins_since_sim_swap <= 60. Handle that shape first.
        m = _AGO_COMPARISON.search(clause)
        if m:
            # The fact is named before the number: "the SIM was swapped
            # 60 minutes ago or less".
            fact = self._fact_before(clause, m.start("n"))
            value = int(m.group("n"))
            word = re.sub(r"\s+", " ", m.group("word").lower())
            op = {
                "or less": "lte",
                "or more": "gte",
                "at least": "gte",
                "no more than": "lte",
            }[word]
            self.pos = base + clause_end
            return fact, op, value

        # The desk also says the number before the boundary word without
        # "ago": "has already sent 1 or more outgoing payments". The fact is
        # named before the number, and the number is the value.
        m = _NUMBER_FIRST_COMPARISON.search(clause)
        if m:
            number = m.group("n") or m.group("n2")
            word = re.sub(
                r"\s+", " ", (m.group("word") or m.group("word2")).lower()
            )
            fact = self._fact_before(clause, m.start())
            value = int(number)
            op = {
                "or less": "lte",
                "or more": "gte",
                "at least": "gte",
                "no more than": "lte",
            }[word]
            # The rest of the clause belongs to this leaf: "sent 1 or more
            # outgoing payments (transfers, ...) in the 10 minutes".
            self.pos = base + clause_end
            return fact, op, value

        # The desk may name the feature with a phrase that straddles the
        # operator: "the account has already sent 1 or more outgoing
        # payments". Try the whole clause before the text before the
        # operator.

        # Find the operator phrase inside the clause.
        op = None
        op_end = -1
        op_start = -1
        for pattern, name in lex.BOUNDARY_OPS:
            m = pattern.search(clause)
            if m and (op is None or m.start() < op_start):
                op, op_start, op_end = name, m.start(), m.end()
        if op is None:
            # A bare equality: "is 50000", "is RTGS", "is a new payee".
            m = lex.EQUALS_PHRASE.search(clause)
            if not m:
                raise CompileError(f"no operator in {clause!r}")
            op, op_start, op_end = "eq", m.start(), m.end()

        fact = self._fact_before(clause, op_start)

        # When the linked fact phrase already contains the operator word, the
        # clause is a plain statement of a fact:
        # "it's a transfer to a payee they have never paid before".
        if op == "eq" and self._fact_span_contains_operator(clause, op_start):
            self.pos = base + clause_end
            return fact, "eq", True

        self.pos += clause_start + op_end

        value = self._read_value()

        # A clause names one thing. Whatever is left of it - "outgoing
        # payment (a transfer, ...) in the 10 minutes" - belongs to the
        # feature that was just named, not to a new condition.
        self.pos = base + clause_end
        return fact, op, value

    def _fact_span_contains_operator(self, clause: str, op_start: int) -> bool:
        """True when the operator word sits *inside* the linked fact phrase.

        The desk says a fact as a whole clause: "it's a transfer to a payee
        they have never paid before". The "is" there is part of the phrase,
        not a comparison, so the clause means the fact is true.
        """
        candidate = self._last_fact_candidate
        if not candidate:
            return False
        index = clause.find(candidate)
        if index == -1:
            return False
        return index + len(candidate) > op_start

    def _read_boolean_clause(self) -> dict[str, Any] | None:
        """Read a clause that states a fact as true, with no comparison.

        The desk says these as plain statements: "it's a transfer to a payee
        they have never paid before". Such a clause means the fact is true.
        """
        self._skip_separators()
        rest = self._rest()
        clause_start, clause_end = self._clause_span(rest)
        clause = rest[clause_start:clause_end].strip(" ,.")
        if not clause:
            return None

        fact = None
        for candidate in _fact_candidates(clause):
            fact = link_fact(candidate)
            if fact is not None:
                break
        if fact is None:
            return None

        self.pos += clause_end
        return {"fact": fact, "op": "eq", "value": True}

    def _read_value(self) -> Any:
        """Read the value a comparison is against."""
        self._skip_separators()
        rest = self._rest()

        # The value ends where the clause ends: "the amount is 50000 Taka or
        # ..." - the "Taka" is a unit, not part of the value.
        clause_start, clause_end = self._clause_span(rest)
        clause = rest[clause_start:clause_end]

        # A quoted open-text value.
        m = lex.QUOTED_VALUE.match(clause)
        if m:
            self.pos += clause_start + m.end()
            return m.group(1)

        # A number.
        m = _NUMBER_RE.match(clause)
        if m:
            self.pos += clause_start + m.end()
            # A unit may follow: "50000 Taka".
            unit = re.match(r"\s*(?:taka|tk|bd)\b", self._rest(), re.IGNORECASE)
            if unit:
                self.pos += unit.end()
            return int(m.group(1))

        # A negative number.
        m = re.match(r"-\s*(\d+)\b", clause)
        if m:
            self.pos += clause_start + m.end()
            return -int(m.group(1))

        # A boolean.
        if re.match(r"\btrue\b", clause):
            self.pos += clause_start + re.match(r"\btrue\b", clause).end()
            return True
        if re.match(r"\bfalse\b", clause):
            self.pos += clause_start + re.match(r"\bfalse\b", clause).end()
            return False

        # An age band said in plain words.
        m = lex.AGE_BAND_RE.match(clause)
        if m:
            self.pos += clause_start + m.end()
            return m.group(1)

        # A published enum value, possibly said in plain words.
        m = re.match(r"[A-Za-z_][A-Za-z0-9_+-]*", clause)
        if m:
            word = m.group(0)
            self.pos += clause_start + m.end()
            if word in lex.PLAIN_ENUM_VALUES:
                return lex.PLAIN_ENUM_VALUES[word]
            lowered = word.lower()
            if lowered in lex.ENUM_SYNONYMS:
                return lex.ENUM_SYNONYMS[lowered]
            # "the number 1" - a number said with its type named.
            if lowered == "number":
                m2 = re.match(r"\s*the\s+number\s+(-?\d+)\b", clause)
                if m2:
                    self.pos += clause_start + m2.end()
                    return int(m2.group(1))
            if lowered == "string":
                m2 = re.match(r'\s*the\s+string\s+"([^"]*)"', clause)
                if m2:
                    self.pos += clause_start + m2.end()
                    return m2.group(1)
            return word

        raise CompileError(f"cannot read a value from {clause!r}")

    def _read_quoted_list(self) -> list[Any]:
        """Read a list of values: quoted strings, or plain enum words."""
        self._skip_separators()
        rest = self._rest()
        values: list[Any] = []

        # "contains any of these, ignoring case: "a", "b""
        while True:
            m = lex.QUOTED_VALUE.match(rest)
            if m:
                values.append(m.group(1))
                self.pos += m.end()
                rest = self._rest()
                self._skip_separators()
                rest = self._rest()
                if re.match(r",\s*", rest):
                    self.pos += re.match(r",\s*", rest).end()
                    continue
                break

            m = re.match(r"[A-Za-z_][A-Za-z0-9_+-]*", rest)
            if m:
                word = m.group(0)
                self.pos += m.end()
                values.append(
                    lex.PLAIN_ENUM_VALUES.get(word)
                    or lex.ENUM_SYNONYMS.get(word.lower())
                    or word
                )
                rest = self._rest()
                self._skip_separators()
                rest = self._rest()
                if re.match(r",\s*", rest):
                    self.pos += re.match(r",\s*", rest).end()
                    continue
                break
            break

        if not values:
            raise CompileError("empty list value")
        return values

    # -- fact linking ----------------------------------------------------
    def _link_fact(self, phrase: str) -> str | None:
        """Link a phrase to exactly one keyword of the table."""
        return link_fact(phrase)


# ---------------------------------------------------------------------------
# Fact linking
# ---------------------------------------------------------------------------


def link_fact(phrase: str, window: int | None = None) -> str | None:
    """Link an English phrase to a keyword of the table.

    Returns None when the phrase names nothing the table defines - which is a
    legal thing for a rule to do (Rule Language 1.6 item 5: such a rule reads a
    missing fact, and the caller turns that into a compile failure).
    """
    phrase = _normalise(phrase).lower()
    if not phrase:
        return None

    # Strip leading filler words the desk adds.
    phrase = re.sub(
        r"^(?:the|a|an|this|that|its|their|his|her|your|our|of|for)\s+", "", phrase
    ).strip()

    return links.link(phrase, window)


def _window_minutes(phrase: str) -> int | None:
    """The number of minutes a phrase names, e.g. "45 minutes"."""
    m = re.search(r"\b(\d+)\s+minutes?\b", phrase, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def compile_rule_text(rule_id: str, text: str) -> dict[str, Any]:
    """Compile one rule's English into the compiled form.

    Three readings, in order:
      1. the structured reader (structured.py): the desk's conventions of
         Rule Language 1.7, read exactly, every fact a keyword of the table;
      2. the free-prose reader below, for wordings that do not follow the
         bracketed conventions (Night 0's "three things come together: ...");
      3. the structured reading again, now allowing phrases the table does
         not define: they compile to x.* facts, which read as missing
         (Rule Language 1.6 item 5), instead of failing the whole ruleset.
    """
    from .structured import compile_structured  # noqa: PLC0415 - import cycle

    structured: dict[str, Any] | None = None
    structured_error: str | None = None
    try:
        structured, undefined = compile_structured(rule_id, text)
        if not undefined:
            return structured
    except CompileError as exc:
        structured_error = str(exc)

    try:
        return _compile_prose(rule_id, text)
    except CompileError as exc:
        if structured is not None:
            return structured
        raise CompileError(f"structured: {structured_error}; prose: {exc}") from exc


def _compile_prose(rule_id: str, text: str) -> dict[str, Any]:
    """The free-prose reader: one rule's English into the compiled form."""
    condition_part, outcome_part, stop = split_text(text)
    outcome = parse_outcome(outcome_part, stop=stop)

    parser = _Parser(condition_part)
    when = parser.parse()

    _validate_condition(when)

    return {
        "id": rule_id,
        "when": when,
        "then": {
            "decision": outcome.decision,
            "reason": outcome.reason,
            "freeze": outcome.freeze,
        },
        "stop": outcome.stop,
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
    if op not in {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}:
        raise CompileError(f"unknown op {op!r}")


def compile_ruleset(ruleset: dict[str, Any]) -> list[dict[str, Any]]:
    """Compile a whole ruleset, sorted by (priority asc, id asc)."""
    compiled: list[dict[str, Any]] = []
    for rule in ruleset.get("rules", []):
        compiled.append(compile_rule_text(rule["id"], rule["text"]))

    # Lower priority is evaluated first; ties broken by id in ascending
    # code-point order.
    compiled.sort(key=lambda r: (_priority_of(r, ruleset), r["id"]))
    return compiled


def _priority_of(compiled_rule: dict[str, Any], ruleset: dict[str, Any]) -> int:
    for rule in ruleset.get("rules", []):
        if rule["id"] == compiled_rule["id"]:
            return rule.get("priority", 0)
    return 0
