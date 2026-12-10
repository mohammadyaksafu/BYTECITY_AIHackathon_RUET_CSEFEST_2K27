"""The structured compiler: the desk's conventions, read exactly.

Rule Language 1.7 fixes how the desk speaks: every group is said as
"both [..] and [..]", "either [..] or [..]", "all of these: [..]; [..]",
"any one of these: ..." or "it is not the case that [..]"; empty groups and
lists are said as one ("all of an empty list of conditions are met, which is
always true"); a value whose type differs from the fact's is named ("the
number 1", "the string \"7000\""); the outcome uses fixed words.

This module parses exactly that grammar. It is strict: anything it cannot
read raises CompileError, and the caller falls back to the free-prose parser
(rule_compiler.py). Two things it does that the prose parser does not:

* a phrase that names something the keyword table does not define ("the
  customer's risk score", a count over a 7-minute window) compiles to an
  ``x.*`` fact, which always reads as missing (Rule Language 1.4 and 1.6
  item 5) instead of failing the whole ruleset with a 422;
* the fact phrase is matched against the table first, longest phrase wins,
  so a phrase that itself contains " is " ("whether this is a transfer to a
  payee ...") is not split in the wrong place.
"""
from __future__ import annotations

import re
from typing import Any

from .rule_compiler import CompilationError as CompileError

# ---------------------------------------------------------------------------
# The fact phrases (Rule Language section 2, said by meaning)
# ---------------------------------------------------------------------------

OUTP = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"

# keyword -> the phrases that name it. The first is the canonical wording.
_PHRASES: dict[str, list[str]] = {
    "event.amount": ["the amount", "the payment amount", "the amount of this payment"],
    "event.type": ["the event type", "the type of the event"],
    "event.account_id": ["the customer's own account", "the account"],
    "event.customer.id": ["the customer"],
    "event.rail": ["the transfer rail", "the rail"],
    "event.customer.segment": ["the customer's segment"],
    "event.customer.age_band": ["the customer's age band"],
    "event.customer.account_age_days": [
        "the number of days since the customer's account was opened",
        "the days since the customer's account was opened",
    ],
    "event.customer.last_active_days": [
        "the number of days the customer had been inactive before tonight",
        "the number of days since the customer was last active before tonight",
        "the days since the customer was last active before tonight",
    ],
    "event.customer.avg_monthly_out": ["the customer's average monthly outgoing amount"],
    "event.customer.home_geo": ["the customer's usual city or district"],
    "event.memo": ["the memo the customer wrote", "the memo"],
    "event.merchant.id": ["the merchant"],
    "event.merchant.country": ["the merchant's country"],
    "event.merchant.category": ["what the merchant sells", "the merchant's category",
                                "the merchant category"],
    "event.entry_mode": ["how the card was used", "the entry mode"],
    "event.biller_category": ["the kind of bill", "what kind of bill it is", "what kind of bill"],
    "event.geo": ["the place the payment was made from", "where this event was made",
                  "the place it was made from"],
    "event.device_id": ["the device used", "the device"],
    "event.card_id": ["the card used", "the card"],
    "event.counterparty.account_id": ["the payee's account"],
    "event.counterparty.bank": ["the payee's bank"],
    "event.counterparty.name": ["the payee's name"],
    "event.counterparty.first_seen": ["the date the customer first paid this payee"],
    "event.agent_id": ["the MFS agent who paid the cash out", "the MFS agent who paid the cash-out",
                       "the MFS agent"],
    "event.source": ["who paid the salary"],
    "event.source_country": ["where the remittance came from"],
    "event.success": ["whether the login worked"],
    "event.old_device_id": ["the device before the change"],
    "event.new_device_id": ["the device after the change"],
    "event.method": ["how the password was reset"],
    "event.beneficiary.account_id": ["the account saved as a payee"],
    "event.beneficiary.bank": ["the saved payee's bank"],
    "event.beneficiary.name": ["the saved payee's name"],
    "event.ref_seq": ["the seq of the earlier event the verdict is about"],
    "event.verdict": ["the verdict", "the analysts' verdict"],
    "account.balance": [
        "the balance the customer could still spend from the account just before this payment",
        "what the customer could still spend from the account just before this payment",
        "what the customer could still spend from the account just before this event",
        "the balance the customer could still spend from the account just before this event",
    ],
    "txn.hour": ["the hour a clock in Dhaka showed when it happened",
                 "the hour a clock in Dhaka showed when the event happened"],
    "txn.geo_is_home": [
        "whether the payment was made from the customer's usual city or district",
        "whether the place the payment was made from is exactly the customer's usual city or district",
    ],
    "txn.amount_pct_of_monthly_avg": [
        "the amount as a whole-number percentage of the customer's average monthly outgoing amount",
    ],
    "counterparty.is_new": [
        "whether this is a transfer to a payee the customer has never paid before",
        "whether this is a transfer to a payee they have never paid before",
        "whether the payee is new",
    ],
    "counterparty.first_seen_days": ["how many days ago the customer first paid this payee"],
    "counterparty.confirmed_fraud": [
        "whether the analysts have confirmed this payee as a fraudster",
        "whether the bank's analysts have confirmed this payee as a fraudster",
        "whether the payee was confirmed as a fraudster",
        "whether the payee is a confirmed fraudster",
    ],
    "counterparty.mins_since_beneficiary_add": [
        "the minutes since the customer last saved this payee as a beneficiary",
        "the minutes since the customer last added this payee as a beneficiary",
    ],
    "f.out_new_sum_90m": [
        "the total amount of transfers from the same account to payees it had never paid before, "
        "in the 90 minutes before this one",
        "the total amount of transfers from the same account to payees it had never paid before "
        "in the 90 minutes before this one",
    ],
    "f.small_card_10m": [
        "the number of card payments of 100 Taka or less with the same card in the 10 minutes before this one",
    ],
    "f.agents_90m": [
        "the number of different MFS agents who paid cash-outs from the same account in the 90 minutes "
        "up to and including this one",
    ],
    "f.dev_big_60m": [
        "the number of transfers or MFS cash-outs of at least 10000 Taka made on the same device in the "
        "60 minutes before this one",
    ],
    "f.devices_60m": [
        "the number of different devices the customer logged in on in the 60 minutes before this event",
    ],
    "f.dev_people_60m": [
        "the number of different customers who logged in or made transfers on the same device in the "
        "60 minutes before this event",
    ],
    "f.payers_60m": [
        "the number of different accounts that sent earlier transfers to this payee in the 60 minutes "
        "before this one, not counting this one",
    ],
    "f.payers_60m#alias": ["the number of different senders in the 60 minutes before this one"],
    "account.balance#alias": ["the available balance of the account"],
    "txn.hour#alias": ["the hour of the event in Dhaka"],
    "txn.amount_pct_of_monthly_avg#alias": ["the percentage of the customer's average monthly outgoing amount"],
    "txn.geo_is_home#alias": ["whether the geo is the customer's home geo"],
    "counterparty.is_new#alias": ["whether the payee is a payee never paid before"],
    "counterparty.first_seen_days#alias": ["the days since the customer first paid the payee"],
    "f.mins_since_sim_swap#alias": ["the minutes since the customer's SIM swap"],
    "f.cust_amt_60m": ["the total amount of the customer's transfers and logins in the 60 minutes before this one"],
    "f.last_memo": ["the memo of the same account's previous transfer"],
    "f.last_out_memo": ["the memo of the same account's previous transfer or MFS cash-out"],
    "f.last_reset_method": ["the method of the customer's latest password reset"],
    "f.new_device": ["the new device of the customer's latest device change"],
    "f.mins_since_sim_swap": ["the minutes since the customer's latest SIM swap"],
    "f.mins_since_login": ["the minutes since the customer's latest successful login"],
    "f.mins_since_fail": ["the minutes since the customer's latest failed login"],
    "f.mins_since_out": [
        "the minutes since the same account's latest outgoing payment (a transfer, MFS cash-out, card "
        "payment or bill payment)",
    ],
    "f.mins_since_reset": ["the minutes since the customer's latest password reset"],
    "f.mins_since_device_change": ["the minutes since the customer's latest device change"],
}

# Windowed families: a template with {N}, and the keyword for each window the
# table defines. Any other window names nothing the table defines.
_WINDOWED: list[tuple[str, str, dict[int, str]]] = [
    ("out_count", f"the number of {OUTP} from the same account in the {{N}} minutes before this one",
     {10: "f.out_count_10m", 15: "f.out_count_15m", 20: "f.out_count_20m", 25: "f.out_count_25m",
      30: "f.out_count_30m", 60: "f.out_cnt_60m"}),
    ("out_sum", f"the total amount of {OUTP} from the same account in the {{N}} minutes before this one",
     {15: "f.out_sum_15m", 30: "f.out_sum_30m", 60: "f.out_sum_60m", 90: "f.out_sum_90m"}),
    ("out_sum_inc", f"the total amount of {OUTP} from the same account in the {{N}} minutes up to and "
                    "including this one", {30: "f.out_sum_30m_inc"}),
    ("failed", "the number of failed logins by the customer in the {N} minutes before this event",
     {20: "f.failed_logins_20m", 25: "f.failed_25m", 30: "f.failed_logins_30m",
      45: "f.failed_logins_45m", 60: "f.failed_logins_60m"}),
    ("dev_fail", "the number of failed logins on the same device in the {N} minutes before this event",
     {30: "f.dev_fail_30m"}),
    ("card_cnt", "the number of card payments with the same card in the {N} minutes before this one",
     {5: "f.card_cnt_5m", 10: "f.card_count_10m", 15: "f.card_txn_15m", 30: "f.card_30m"}),
    ("card_max", "the largest card payment with the same card in the {N} minutes before this one",
     {30: "f.card_max_30m"}),
    ("card_max_inc", "the largest card payment with the same card in the {N} minutes up to and including this one",
     {120: "f.card_max_120m"}),
    ("tr_max", "the largest transfer from the same account in the {N} minutes before this one",
     {60: "f.tr_max_60m"}),
    ("cashouts", "the number of MFS cash-outs from the same account in the {N} minutes before this one",
     {10: "f.cashouts_10m"}),
    ("cash_count", "the number of MFS cash-outs by the same customer in the {N} minutes before this one",
     {60: "f.cash_count_60m"}),
    ("cash_max", "the largest MFS cash-out from the same account in the {N} minutes before this one",
     {45: "f.cash_max_45m"}),
    ("bills", "the number of bill payments from the same account in the {N} minutes before this one",
     {20: "f.bills_20m"}),
    ("senders_inc", "the number of different accounts that sent transfers to this payee in the {N} minutes "
                    "up to and including this one",
     {15: "f.senders_15m", 30: "f.cp_senders_30m", 60: "f.senders_to_cp_60m"}),
    # Looser wordings of the same keywords.
    ("out_sum", "the sum of the outgoing amounts from the same account in the {N} minutes before this one",
     {15: "f.out_sum_15m", 30: "f.out_sum_30m", 60: "f.out_sum_60m", 90: "f.out_sum_90m"}),
    ("out_sum_inc", "the sum of the outgoing amounts from the same account in the {N} minutes before this one "
                    "including this one", {30: "f.out_sum_30m_inc"}),
    ("out_sum_inc", f"the total amount of {OUTP} from the same account in the {{N}} minutes before this one "
                    "including this one", {30: "f.out_sum_30m_inc"}),
    ("senders_inc", "the number of different senders to the same payee in the {N} minutes before this one",
     {15: "f.senders_15m", 30: "f.cp_senders_30m", 60: "f.senders_to_cp_60m"}),
]

ENUMS: dict[str, dict[str, str]] = {
    "event.rail": {v.lower(): v for v in ("NPSB", "BEFTN", "RTGS", "INTERNAL")},
    "event.customer.segment": {
        **{v.lower(): v for v in ("STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL")},
        "expat-family": "EXPAT_FAMILY", "expat family": "EXPAT_FAMILY",
    },
    "event.customer.age_band": {
        **{v: v for v in ("18-25", "26-35", "36-45", "46-59", "60+")},
        "60 or more": "60+", "aged 60 or more": "60+", "60 or older": "60+",
        **{f"aged {v}": v for v in ("18-25", "26-35", "36-45", "46-59")},
    },
    "event.entry_mode": {"online": "ONLINE", "pos": "POS", "point of sale": "POS"},
    "event.verdict": {"fraud": "FRAUD", "legit": "LEGIT"},
    "event.type": {},
}


def _norm_phrase(s: str) -> str:
    s = s.lower()
    s = re.sub(r"\s+", " ", s).strip()
    s = s.replace("this customer", "the customer").replace("their ", "the customer's ")
    s = re.sub(r"\bcash outs?\b", lambda m: m.group(0).replace(" ", "-"), s)
    s = s.replace("failed logins by the customer in", "failed logins in")
    s = re.sub(r"\s*\([^)]*\)", "", s)                       # "(transfers, MFS cash-outs, ...)"
    s = s.replace("of the same account", "from the same account")
    s = s.replace("before this event", "before this one")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^(the|a|an) ", "", s)
    return s


_PHRASE_TABLE: list[tuple[str, str]] = sorted(
    ((_norm_phrase(p), k.split("#")[0]) for k, ps in _PHRASES.items() for p in ps),
    key=lambda x: -len(x[0]),
)
_WINDOW_RES: list[tuple[re.Pattern[str], str, dict[int, str]]] = [
    (re.compile("^" + re.escape(_norm_phrase(t)).replace(re.escape("{n}"), r"(-?\d+)") + "$"), fam, m)
    for fam, t, m in _WINDOWED
]


def link_phrase(phrase: str) -> tuple[str | None, bool]:
    """Phrase -> (keyword, defined). (None, False) when nothing matches.

    A windowed family with a window the table lacks gives an ``x.*`` keyword
    and defined=False: it reads as missing.
    """
    p = _norm_phrase(phrase)
    for cand, kw in _PHRASE_TABLE:
        if p == cand:
            return kw, True
    for rx, fam, windows in _WINDOW_RES:
        m = rx.match(p)
        if m:
            n = int(m.group(1))
            if n in windows:
                return windows[n], True
            return f"x.{fam}_{n}m", False
    return None, False


# ---------------------------------------------------------------------------
# Depth-aware text helpers
# ---------------------------------------------------------------------------

_QUOTES = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", " ": " "})


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text.translate(_QUOTES)).strip()


def mask(text: str) -> str:
    """Same length as text; quoted strings and bracketed spans become '#'."""
    out = []
    depth = 0
    in_q = False
    for ch in text:
        if in_q:
            out.append("#")
            if ch == '"':
                in_q = False
            continue
        if ch == '"':
            in_q = True
            out.append("#")
        elif ch == "[":
            depth += 1
            out.append("#")
        elif ch == "]":
            depth = max(0, depth - 1)
            out.append("#")
        else:
            out.append("#" if depth else ch)
    if in_q or depth:
        raise CompileError("unbalanced quotes or brackets")
    return "".join(out)


def split_top(text: str, sep_re: str) -> list[str]:
    """Split text at matches of sep_re that are outside quotes and brackets."""
    m = mask(text)
    parts, last = [], 0
    for hit in re.finditer(sep_re, m, re.IGNORECASE):
        parts.append(text[last:hit.start()])
        last = hit.end()
    parts.append(text[last:])
    return [p.strip() for p in parts]


def _unwrap(text: str) -> str:
    t = text.strip()
    while t.startswith("[") and t.endswith("]"):
        inner = t[1:-1]
        try:
            mask(inner)
        except CompileError:
            break
        # The outer pair must enclose everything: no ']' at depth 0 inside.
        depth = 0
        ok = True
        in_q = False
        for ch in inner:
            if ch == '"':
                in_q = not in_q
            elif not in_q and ch == "[":
                depth += 1
            elif not in_q and ch == "]":
                depth -= 1
                if depth < 0:
                    ok = False
                    break
        if not ok:
            break
        t = inner.strip()
    return t


# ---------------------------------------------------------------------------
# Values and operators
# ---------------------------------------------------------------------------

_INT = r"[-−]?\d+"


def parse_value(raw: str, fact: str) -> Any:
    s = raw.strip().rstrip(".").strip()
    low = s.lower()
    enum = ENUMS.get(fact)
    if enum:
        key = low.strip('"')
        if key in enum:
            return enum[key]
        if s.strip('"') in enum.values():
            return s.strip('"')
    m = re.fullmatch(r"the number (" + _INT + r")(?: taka| minutes?)?", low)
    if m:
        return int(m.group(1).replace("−", "-"))
    m = re.fullmatch(r'the string "(.*)"', s, re.IGNORECASE | re.DOTALL)
    if m:
        return m.group(1)
    m = re.fullmatch(r"(?:the boolean )?(true|false)", low)
    if m:
        return m.group(1) == "true"
    if low in ("null", "the null value"):
        return None
    m = re.fullmatch(r'"(.*)"', s, re.DOTALL)
    if m and '"' not in m.group(1):
        return m.group(1)
    m = re.fullmatch(r"(" + _INT + r")(?: taka| minutes?| days?| percent)?", low)
    if m:
        return int(m.group(1).replace("−", "-"))
    raise CompileError(f"cannot read value {raw!r}")


def parse_list(raw: str, fact: str) -> list[Any]:
    out: list[Any] = []
    for part in split_top(raw.strip().rstrip("."), r",\s*(?:and\s+|or\s+)?"):
        if not part:
            # An empty-string element is '""', never an empty piece.
            raise CompileError(f"empty list element in {raw!r}")
        try:
            # Whole piece first: "60 or more" is one age band.
            out.append(parse_value(part, fact))
        except CompileError:
            # "a or b" / "a and b" as the last two elements.
            out.extend(parse_value(p, fact) for p in split_top(part, r"\s+(?:and|or)\s+"))
    return out


_EMPTY_LIST = r"(?:,? which is (?:never|always) true)?"


def parse_comparison(fact: str, verb: str, rest: str) -> dict[str, Any]:
    """`verb` is 'is' or 'contains'; `rest` follows it."""
    r = rest.strip().rstrip(".").strip()
    low = r.lower()

    def leaf(op: str, value: Any) -> dict[str, Any]:
        return {"fact": fact, "op": op, "value": value}

    if verb == "contains":
        if re.fullmatch(r"any of an empty list of values" + _EMPTY_LIST, low):
            return leaf("contains_any", [])
        m = re.fullmatch(r"any of (?:(?:these|the following)(?:,? ignoring case)?:\s*)?(.*)", r, re.IGNORECASE | re.DOTALL)
        if m:
            return leaf("contains_any", parse_list(m.group(1), fact))
        raise CompileError(f"cannot read 'contains {rest}'")

    if re.fullmatch(r"missing or null|missing|null or missing", low):
        return leaf("is_missing", None)
    m = re.fullmatch(r"(one|none) of an empty list of values" + _EMPTY_LIST, low)
    if m:
        return leaf("in" if m.group(1) == "one" else "not_in", [])
    m = re.fullmatch(r"(one|none) of (?:(?:these|the following)(?: values)?:\s*)?(.*)", r, re.IGNORECASE | re.DOTALL)
    if m:
        return leaf("in" if m.group(1).lower() == "one" else "not_in", parse_list(m.group(2), fact))

    # Enum facts first: "60 or more" is an age band, not a boundary.
    if fact in ENUMS:
        try:
            return leaf("eq", parse_value(r, fact))
        except CompileError:
            pass

    for pat, op in (
        (r"(?:something other than|not equal to|different from) (.*)", "neq"),
        (r"more than (.*)", "gt"),
        (r"less than (.*)", "lt"),
        (r"at least (.*)", "gte"),
        (r"(?:no more than|at most) (.*)", "lte"),
        (r"(.*?) or more", "gte"),
        (r"(.*?) or less", "lte"),
        (r"(?:equal to|exactly|equals) (.*)", "eq"),
    ):
        m = re.fullmatch(pat, r, re.IGNORECASE | re.DOTALL)
        if m:
            try:
                return leaf(op, parse_value(m.group(1), fact))
            except CompileError:
                continue
    return leaf("eq", parse_value(r, fact))


# ---------------------------------------------------------------------------
# Conditions
# ---------------------------------------------------------------------------


class _Ctx:
    def __init__(self, strict: bool = False) -> None:
        self.undefined: list[str] = []
        self.strict = strict


def _parse_leaf(text: str, ctx: _Ctx) -> dict[str, Any]:
    t = text.strip().rstrip(".").strip()
    m = mask(t)

    # 1. A table phrase followed by "is" / "contains", at every possible split.
    candidates: list[tuple[int, int]] = []  # (start of verb, end of verb)
    for hit in re.finditer(r"\s(is|contains)\s", m, re.IGNORECASE):
        candidates.append((hit.start(), hit.end()))
    if not candidates:
        raise CompileError(f"no comparison in {text!r}")

    errors: list[str] = []
    # Try each split; prefer the one whose phrase links to a defined keyword.
    linked: list[tuple[int, dict[str, Any], bool]] = []
    for vs, ve in candidates:
        phrase = t[:vs]
        verb = t[vs:ve].strip().lower()
        rest = t[ve:]
        kw, defined = link_phrase(phrase)
        if kw is None:
            continue
        try:
            linked.append((len(phrase), parse_comparison(kw, verb, rest), defined))
        except CompileError as e:
            errors.append(str(e))
    if linked:
        linked.sort(key=lambda x: (not x[2], -x[0]))
        best: dict[str, Any] = linked[0][1]
        if not linked[0][2]:
            ctx.undefined.append(best["fact"])
        return best

    # 2. The prose linker, for a phrase the table words differently.
    from .rule_compiler import _match_fact as link_fact  # noqa: PLC0415 - import cycle

    for vs, ve in candidates:
        phrase = t[:vs]
        verb = t[vs:ve].strip().lower()
        rest = t[ve:]
        try:
            kw = link_fact(phrase)
        except Exception:  # noqa: BLE001 - the prose linker is best-effort here
            kw = None
        if not kw:
            continue
        try:
            return parse_comparison(kw, verb, rest)
        except CompileError as e:
            errors.append(str(e))

    # 3. Something the table does not define: it reads as missing. Only for a
    # phrase that is one noun phrase, never a run of conditions.
    for vs, ve in candidates:
        phrase = t[:vs]
        if ctx.strict or '"' in phrase or re.search(
            r",|\b(?:and|or|either|both|is|are|was)\b", phrase, re.IGNORECASE
        ):
            continue
        verb = t[vs:ve].strip().lower()
        rest = t[ve:]
        slug = re.sub(r"[^a-z0-9]+", "_", _norm_phrase(phrase)).strip("_")[:60] or "undefined"
        kw = f"x.{slug}"
        try:
            leaf = parse_comparison(kw, verb, rest)
        except CompileError as e:
            errors.append(str(e))
            continue
        ctx.undefined.append(kw)
        return leaf
    raise CompileError(f"cannot read leaf {text!r}: {'; '.join(errors[:3])}")


_GROUP_INTROS = [
    (r"all of (?:these|the following)(?: (?:things|conditions))?(?: are (?:true|met))?\s*:", "all"),
    (r"(?:any one|any|at least one|one or more) of (?:these|the following)(?: (?:things|conditions))?"
     r"(?: (?:is|are) (?:true|met))?\s*:", "any"),
    (r"(?:two|three|four|five|six|seven|eight|nine|ten|\d+) things(?: (?:come together|are all true|"
     r"all hold|hold))?\s*:", "all"),
]


def _split_items(body: str) -> list[str]:
    body = body.strip().rstrip(".")
    items = split_top(body, r";\s*(?:and\s+|or\s+)?")
    if len(items) == 1:
        items = split_top(body, r",\s*(?:and\s+|or\s+)?|\s+and\s+(?=\[)|\s+or\s+(?=\[)")
    return [i for i in items if i]


def parse_condition(text: str, ctx: _Ctx, depth: int = 0) -> dict[str, Any]:
    if depth > 8:
        raise CompileError("condition nested too deeply")
    t = _unwrap(normalise(text).rstrip(".").strip())
    low = t.lower()

    if re.fullmatch(r"all of an empty list of conditions (?:are|is) met" + _EMPTY_LIST, low):
        return {"all": []}
    if re.fullmatch(r"(?:any one|any) of an empty list of conditions (?:is|are) met" + _EMPTY_LIST, low):
        return {"any": []}

    m = re.match(r"it is not the case that\s+", t, re.IGNORECASE)
    if m:
        return {"not": parse_condition(t[m.end():], ctx, depth + 1)}

    for intro, kind in _GROUP_INTROS:
        m = re.match(intro, t, re.IGNORECASE)
        if m:
            items = _split_items(t[m.end():])
            return {kind: [parse_condition(i, ctx, depth + 1) for i in items]}

    m = re.match(r"(both|either)\s+", t, re.IGNORECASE)
    if m:
        kind = "all" if m.group(1).lower() == "both" else "any"
        conj = r"\s+and\s+" if kind == "all" else r"\s+or\s+"
        parts = split_top(t[m.end():], conj)
        if len(parts) == 2 and all(parts):
            return {kind: [parse_condition(p, ctx, depth + 1) for p in parts]}
        raise CompileError(f"cannot split {m.group(1)!r} group: {text!r}")

    # A bare top-level conjunction of bracketed parts.
    for conj, kind in ((r"\s+and\s+(?=\[)", "all"), (r"\s+or\s+(?=\[)", "any")):
        parts = split_top(t, conj)
        if len(parts) > 1 and all(p.startswith("[") for p in parts):
            return {kind: [parse_condition(p, ctx, depth + 1) for p in parts]}

    # A bare "A and B" / "A or B" (Night-0 style prose without brackets):
    # accept the split only when every part reads strictly.
    for conj, kind in ((r",?\s+and\s+", "all"), (r",?\s+or\s+", "any")):
        parts = split_top(t, conj)
        if len(parts) > 1 and all(parts):
            merged = _merge_groups(parts, conj)
            if len(merged) > 1:
                try:
                    strict = _Ctx(strict=True)
                    children = [parse_condition(p, strict, depth + 1) for p in merged]
                except CompileError:
                    continue
                return {kind: children}

    return _parse_leaf(t, ctx)


def _merge_groups(parts: list[str], conj: str) -> list[str]:
    """Re-join a split that cut through "either X or Y" / "both X and Y"."""
    joiner = " and " if "and" in conj else " or "
    out: list[str] = []
    i = 0
    while i < len(parts):
        p = parts[i]
        opener = re.match(r"(either|both)\b", p, re.IGNORECASE)
        cut_through = opener is not None and (
            (opener.group(1).lower() == "both" and joiner == " and ")
            or (opener.group(1).lower() == "either" and joiner == " or ")
        )
        if cut_through and i + 1 < len(parts):
            p = p + joiner + parts[i + 1]
            i += 1
        out.append(p)
        i += 1
    return out


# ---------------------------------------------------------------------------
# Outcome
# ---------------------------------------------------------------------------

_DECISION_RE = re.compile(r"\b(approve|hold|decline) it\b", re.IGNORECASE)
_REASONS = [
    (r"\bas an? account takeover\b", "ACCOUNT_TAKEOVER"),
    (r"\bas (?:an? )?mule activity\b", "MULE_ACTIVITY"),
    (r"\bas an? social engineering scam\b", "SOCIAL_ENGINEERING_SCAM"),
    (r"\bas (?:a )?card testing\b", "CARD_TESTING"),
    (r"\bas an? dormant reactivation\b", "DORMANT_REACTIVATION"),
    (r"\bwith no fraud reason\b", "NONE"),
]
_STOP_RE = re.compile(r"\b(?:don't|do not|dont) check any (?:further|more) rules\b", re.IGNORECASE)
_CONT_RE = re.compile(r"\bkeep checking the rest\b|\bkeep checking (?:the )?(?:other|remaining) rules\b",
                      re.IGNORECASE)


def parse_outcome(text: str) -> dict[str, Any]:
    low = text.lower()
    d = _DECISION_RE.search(text)
    if not d:
        raise CompileError("no decision")
    reasons = [code for pat, code in _REASONS if re.search(pat, low)]
    if len(reasons) > 1:
        raise CompileError(f"expected one reason, found {reasons}")
    if not reasons:
        reasons = ["NONE"]  # the desk always says it; nothing said reads as no reason
    stop = bool(_STOP_RE.search(text))
    cont = bool(_CONT_RE.search(text))
    if stop == cont:
        raise CompileError("stop flag not said exactly once")
    then: dict[str, Any] = {"decision": d.group(1).upper(), "reason": reasons[0],
                            "freeze": bool(re.search(r"\bfreeze the account\b", low))}
    return {"then": then, "stop": stop}


def split_rule(text: str) -> tuple[str, str]:
    """-> (condition text, outcome text)."""
    t = normalise(text)
    m = mask(t)
    if re.match(r"if\s", t, re.IGNORECASE):
        d = _DECISION_RE.search(m)
        if not d:
            raise CompileError("no decision")
        cut = m.rfind(",", 0, d.start())
        if cut < 0:
            raise CompileError("no comma before the outcome")
        cond = t[2:cut].strip()
        cond = re.sub(r",?\s*then$", "", cond, flags=re.IGNORECASE)
        return cond, t[cut:]
    d = _DECISION_RE.search(m)
    if not d or m[: d.start()].strip():
        raise CompileError("text starts with neither 'If' nor the outcome")
    w = re.search(r"\swhen\s|\sif\s", m[d.end():], re.IGNORECASE)
    if not w:
        raise CompileError("no 'when' after the outcome")
    cs = d.end() + w.end()
    stop_at = re.search(r"\.\s|\.$", m[cs:])
    ce = cs + stop_at.start() if stop_at else len(t)
    return t[cs:ce].strip(), t[: d.end() + w.start()] + " " + t[ce:]


def compile_structured(rule_id: str, text: str) -> tuple[dict[str, Any], list[str]]:
    """Compile one rule. -> (compiled rule, undefined facts it reads)."""
    cond_text, outcome_text = split_rule(text)
    out = parse_outcome(outcome_text)
    ctx = _Ctx()
    when = parse_condition(cond_text, ctx)
    return {"id": rule_id, "when": when, "then": out["then"], "stop": out["stop"]}, ctx.undefined
