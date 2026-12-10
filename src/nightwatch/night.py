"""One simulated night: its state, its rules and its decisions.

Problem Statement 10 (Bank Mechanics). Events reach `process` strictly in
seq order (service.py does the ordering); this module only has to get each
event's answer right given everything processed before it.
"""

from __future__ import annotations

from typing import Any

from .features import (
    FEATURES,
    KNOWN,
    MONEY_IN,
    MONEY_OUT,
    _date,
    get_path,
    leaf,
    leaves,
    minutes_between,
    parse_ts,
)
from .rule_compiler import CompilationError, CompiledRule, compile_ruleset


class ApiError(Exception):
    """An event that cannot be accepted (Problem Statement 8.4)."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
COMPILATION_FAILED = {"error": "COMPILATION_FAILED"}


class Night:
    """The state of one night (one session_id)."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.started = False

        self.config: dict[str, Any] = {}
        self.accounts: dict[str, dict] = {}
        self.avail: dict[str, int] = {}          # available balance
        self.hold_capacity_per_hour = 0
        self.gap_timeout_s = 1.5

        self.rules: list[CompiledRule] = []
        self.default = {"decision": "APPROVE", "reason": "NONE"}

        self.history: list[dict] = []            # processed events, seq order
        self.events: dict[int, dict] = {}        # seq -> processed event
        self.frozen: set[str] = set()
        self.holds: dict[int, dict] = {}         # seq -> open/closed hold
        self.hold_used: dict[tuple, int] = {}    # (Dhaka date, hour) -> holds
        self.fraud_payees: set[str] = set()

    @property
    def balances(self) -> dict[str, int]:
        """The available balance of every account."""
        return self.avail

    # ------------------------------------------------------------------
    # Rules
    # ------------------------------------------------------------------

    def install_rules(self, ruleset: Any) -> bool:
        """Compile and install a ruleset. False when it cannot be compiled."""
        try:
            compiled = compile_ruleset(ruleset)
        except (CompilationError, Exception):  # noqa: BLE001 - any failure is a 422
            return False
        self.rules = [r for r in compiled if r.enabled]
        default = ruleset.get("default") if isinstance(ruleset, dict) else None
        if isinstance(default, dict):
            self.default = default
        return True

    # ------------------------------------------------------------------
    # One event, in seq order
    # ------------------------------------------------------------------

    def process(self, event: dict) -> tuple[int, dict]:
        event = dict(event)
        event["_ts"] = parse_ts(event["ts"])
        t = event["type"]
        status, body = 200, dict(ACK)

        if t == "SESSION_START":
            self._start(event["config"])
            ruleset = event["config"].get("rules")
            if isinstance(ruleset, dict) and isinstance(ruleset.get("default"), dict):
                # After a failed SESSION_START every event gets this default.
                self.default = ruleset["default"]
            if not self.install_rules(ruleset):
                self.rules = []
                status, body = 422, dict(COMPILATION_FAILED)
        elif t == "RULES_UPDATE":
            if not self.install_rules(event.get("rules")):
                status, body = 422, dict(COMPILATION_FAILED)  # previous ruleset stays
        elif t == "ANALYST_VERDICT":
            self._verdict(event)
        elif t in MONEY_IN:
            acct = event["account_id"]
            self.avail[acct] = self.avail.get(acct, 0) + event["amount"]
            body = {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                    "actions": [], "balance_after": self.avail[acct],
                    "explanation": f"Credited {event['amount']} Taka."}
        elif t in MONEY_OUT:
            body = self._money_out(event)

        self.events[event["seq"]] = event
        self.history.append(event)
        return status, body

    def _start(self, config: dict) -> None:
        self.started = True
        self.config = config
        for account in config.get("accounts") or []:
            self.accounts[account["account_id"]] = account
            self.avail[account["account_id"]] = int(account["balance"])
        self.hold_capacity_per_hour = int(config.get("hold_capacity_per_hour") or 0)
        gap = config.get("gap_timeout_ms")
        if isinstance(gap, int) and not isinstance(gap, bool) and gap >= 0:
            self.gap_timeout_s = gap / 1000.0

    # ------------------------------------------------------------------
    # Analyst verdicts (Problem Statement 10.4)
    # ------------------------------------------------------------------

    def _verdict(self, event: dict) -> None:
        ref_seq = event.get("ref_seq")
        ref = self.events.get(ref_seq)
        hold = self.holds.get(ref_seq)
        verdict = event.get("verdict")
        if hold and hold["open"]:
            hold["open"] = False
            if verdict == "FRAUD":
                self.avail[hold["acct"]] += hold["amount"]       # release the reservation
            elif hold["to"]:
                self.avail[hold["to"]] = self.avail.get(hold["to"], 0) + hold["amount"]
        # A FRAUD verdict on any earlier transfer marks its payee.
        if verdict == "FRAUD" and ref is not None and ref["type"] == "TRANSFER":
            payee = get_path(ref, "counterparty.account_id")
            if payee is not None:
                self.fraud_payees.add(payee)

    # ------------------------------------------------------------------
    # The money pipeline (Problem Statement 10.2)
    # ------------------------------------------------------------------

    def _money_out(self, ev: dict) -> dict:
        acct, amount = ev["account_id"], ev["amount"]
        base = {"matched_rules": [], "actions": []}

        # Step 2: frozen. Step 3: funds.
        if acct in self.frozen:
            return {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"], **base,
                    "balance_after": self.avail[acct], "explanation": "The account is frozen."}
        if self.avail[acct] < amount:
            return {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], **base,
                    "balance_after": self.avail[acct],
                    "explanation": "Not enough available balance."}

        # Step 4: the rule engine, in priority order.
        cache: dict[str, Any] = {}
        matched: list[CompiledRule] = []
        for rule in self.rules:
            if self._eval(rule.when, ev, cache):
                matched.append(rule)
                if rule.stop:
                    break
        if matched:
            decision = matched[0].then["decision"]
            reasons = [r.then["reason"] for r in matched]
        else:
            decision, reasons = self.default["decision"], [self.default["reason"]]

        # The facts every enabled rule reads (never event.*, never undefined).
        facts: dict[str, Any] = {}
        for rule in self.rules:
            for name in leaves(rule.when, []):
                if name in KNOWN and name not in facts:
                    if name not in cache:
                        cache[name] = self._fact(name, ev)
                    facts[name] = cache[name]

        # Step 5: hold capacity, per Dhaka clock hour.
        if decision == "HOLD":
            key = (ev["_ts"].date().isoformat(), ev["_ts"].hour)
            if self.hold_used.get(key, 0) >= self.hold_capacity_per_hour:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            else:
                self.hold_used[key] = self.hold_used.get(key, 0) + 1

        # Step 6: freeze.
        actions: list[dict] = []
        if decision == "DECLINE" and any(
            r.then["decision"] == "DECLINE" and r.then.get("freeze") for r in matched
        ):
            actions = [{"type": "FREEZE", "account_id": acct}]
            self.frozen.add(acct)

        # Step 7: apply.
        internal_to = None
        if ev["type"] == "TRANSFER" and ev.get("rail") == "INTERNAL":
            internal_to = get_path(ev, "counterparty.account_id")
        if decision == "APPROVE":
            self.avail[acct] -= amount
            if internal_to is not None:
                self.avail[internal_to] = self.avail.get(internal_to, 0) + amount
        elif decision == "HOLD":
            self.avail[acct] -= amount
            self.holds[ev["seq"]] = {"acct": acct, "amount": amount, "open": True, "to": internal_to}

        return {
            "decision": decision,
            "reason_codes": reasons,
            "matched_rules": [r.id for r in matched],
            "actions": actions,
            "balance_after": self.avail[acct],
            "facts": facts,
            "explanation": _explain(decision, reasons, [r.id for r in matched], facts),
        }

    # ------------------------------------------------------------------
    # Facts
    # ------------------------------------------------------------------

    def _eval(self, c: dict, ev: dict, cache: dict) -> bool:
        if "fact" in c:
            name = c["fact"]
            if name not in cache:
                known = name.startswith("event.") or name in KNOWN
                cache[name] = self._fact(name, ev) if known else None
            return leaf(cache[name], c.get("op"), c.get("value"))
        if "all" in c:
            return all(self._eval(x, ev, cache) for x in c["all"])
        if "any" in c:
            return any(self._eval(x, ev, cache) for x in c["any"])
        if "not" in c:
            return not self._eval(c["not"], ev, cache)
        return False

    def _fact(self, name: str, ev: dict) -> Any:
        if name.startswith("event."):
            return get_path(ev, name[6:])
        if name in FEATURES:
            return FEATURES[name](self.history, ev)
        t = ev["type"]
        if name == "account.balance":
            return self.avail.get(ev.get("account_id")) if t in MONEY_OUT else None
        if name == "txn.hour":
            return ev["_ts"].hour if t in MONEY_OUT else None
        if name == "txn.geo_is_home":
            if t in MONEY_OUT and ev.get("geo") is not None:
                return ev["geo"] == get_path(ev, "customer.home_geo")
            return None
        if name == "txn.amount_pct_of_monthly_avg":
            if t not in MONEY_OUT:
                return None
            avg = get_path(ev, "customer.avg_monthly_out")
            avg = avg if isinstance(avg, int) and not isinstance(avg, bool) else 0
            return ev["amount"] * 100 // max(1, avg)
        if t != "TRANSFER":
            return None
        cp = ev.get("counterparty") or {}
        if name == "counterparty.is_new":
            return cp.get("first_seen") is None
        if name == "counterparty.first_seen_days":
            first = _date(cp.get("first_seen"))
            return None if first is None else (ev["_ts"].date() - first).days
        if name == "counterparty.confirmed_fraud":
            return cp.get("account_id") in self.fraud_payees
        if name == "counterparty.mins_since_beneficiary_add":
            cust = get_path(ev, "customer.id")
            for e in reversed(self.history):
                if (e["type"] == "BENEFICIARY_ADD" and get_path(e, "customer.id") == cust
                        and get_path(e, "beneficiary.account_id") == cp.get("account_id")):
                    return minutes_between(e["_ts"], ev["_ts"])
            return None
        return None


def _render(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return "null" if value is None else str(value)


def _explain(decision: str, reasons: list[str], matched: list[str], facts: dict) -> str:
    if not matched:
        return f"{decision} ({', '.join(reasons)}): no rule matched, the default applies."
    shown = ", ".join(f"{k}={_render(v)}" for k, v in facts.items())
    return f"{decision} by {', '.join(matched)} ({', '.join(reasons)})" + (f"; facts: {shown}." if shown else ".")
