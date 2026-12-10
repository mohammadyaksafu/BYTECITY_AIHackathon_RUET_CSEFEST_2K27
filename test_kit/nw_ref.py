"""
Reference engine for Night Watch test generation.

It processes ONE night's events strictly in seq order (lost seqs skipped) and
returns the expected response for every processed seq. Rules are given already
compiled (the generator keeps the compiled form next to the English text).

Spec points implemented: Problem Statement §7-§10, Rule Language §1.3-§1.6, §2.
Where the spec is silent (several non-stop rules matching with DIFFERENT
decisions), the response is flagged `ambiguous` so the replay harness does not
grade decision/reason on it.
"""
import unicodedata
from datetime import datetime, date

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
OUT4 = MONEY_OUT
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def ts(e):
    return datetime.strptime(e["ts"], "%Y-%m-%dT%H:%M:%S+06:00")


def getp(e, path):
    cur = e
    for p in path.split("."):
        if not isinstance(cur, dict) or p not in cur:
            return None
        cur = cur[p]
    return cur


def is_num(x):
    return isinstance(x, int) and not isinstance(x, bool)


def same_type(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if is_num(a) or is_num(b):
        return is_num(a) and is_num(b)
    if isinstance(a, str) or isinstance(b, str):
        return isinstance(a, str) and isinstance(b, str)
    return False


def mins_between(a, b):
    return int((b - a).total_seconds() // 60)


# ---------------------------------------------------------------- features
def _win(eng, ev, types, key, W, current, filt=None):
    """Earlier events of `types` sharing `key` with ev, ts in [t-W, t]."""
    k = getp(ev, key)
    if k is None:
        return None
    t = ts(ev)
    out = []
    for e in eng.history:
        if e["type"] in types and getp(e, key) == k and same_type(getp(e, key), k):
            dt = (t - ts(e)).total_seconds()
            if 0 <= dt <= W * 60 and (filt is None or filt(e)):
                out.append(e)
    if current and ev["type"] in types and (filt is None or filt(ev)):
        out.append(ev)
    return out


def _latest(eng, ev, types, key, filt=None):
    k = getp(ev, key)
    if k is None:
        return None, True
    for e in reversed(eng.history):
        if e["type"] in types and getp(e, key) == k and same_type(getp(e, key), k) and (filt is None or filt(e)):
            return e, False
    return None, False


def count(types, key, W, current=False, filt=None):
    def f(eng, ev):
        r = _win(eng, ev, types, key, W, current, filt)
        return None if r is None else len(r)
    return f


def total(types, key, W, current=False, filt=None):
    def f(eng, ev):
        r = _win(eng, ev, types, key, W, current, filt)
        if r is None:
            return None
        return sum(e["amount"] for e in r if is_num(e.get("amount")))
    return f


def biggest(types, key, W, current=False):
    def f(eng, ev):
        r = _win(eng, ev, types, key, W, current)
        if r is None:
            return None
        vals = [e["amount"] for e in r if is_num(e.get("amount"))]
        return max(vals) if vals else None
    return f


def distinct(types, key, W, field, current=False):
    def f(eng, ev):
        r = _win(eng, ev, types, key, W, current)
        if r is None:
            return None
        vals = set()
        for e in r:
            v = getp(e, field)
            if v is not None:
                vals.add((type(v).__name__, v))
        return len(vals)
    return f


def since(types, key, filt=None):
    def f(eng, ev):
        e, miss = _latest(eng, ev, types, key, filt)
        if miss or e is None:
            return None
        return mins_between(ts(e), ts(ev))
    return f


def last_val(types, key, field):
    def f(eng, ev):
        e, miss = _latest(eng, ev, types, key)
        if miss or e is None:
            return None
        return getp(e, field)
    return f


FAILED = lambda e: e.get("success") is False
OK_LOGIN = lambda e: e.get("success") is True
ACC, CUST, CARD, DEV, CP = "account_id", "customer.id", "card_id", "device_id", "counterparty.account_id"
T, MFS, CARDT, BILL, LOGIN = {"TRANSFER"}, {"MFS_CASHOUT"}, {"CARD_TXN"}, {"BILL_PAY"}, {"LOGIN"}

FEATURES = {
    "f.agents_90m": distinct(MFS, ACC, 90, "agent_id", current=True),
    "f.bills_20m": count(BILL, ACC, 20),
    "f.card_30m": count(CARDT, CARD, 30),
    "f.card_cnt_5m": count(CARDT, CARD, 5),
    "f.card_count_10m": count(CARDT, CARD, 10),
    "f.card_max_120m": biggest(CARDT, CARD, 120, current=True),
    "f.card_max_30m": biggest(CARDT, CARD, 30),
    "f.card_txn_15m": count(CARDT, CARD, 15),
    "f.cash_count_60m": count(MFS, CUST, 60),
    "f.cash_max_45m": biggest(MFS, ACC, 45),
    "f.cashouts_10m": count(MFS, ACC, 10),
    "f.cp_senders_30m": distinct(T, CP, 30, "account_id", current=True),
    "f.cust_amt_60m": total({"TRANSFER", "LOGIN"}, CUST, 60),
    "f.dev_big_60m": count({"TRANSFER", "MFS_CASHOUT"}, DEV, 60, filt=lambda e: is_num(e.get("amount")) and e["amount"] >= 10000),
    "f.dev_fail_30m": count(LOGIN, DEV, 30, filt=FAILED),
    "f.dev_people_60m": distinct({"LOGIN", "TRANSFER"}, DEV, 60, "customer.id"),
    "f.devices_60m": distinct(LOGIN, CUST, 60, "device_id"),
    "f.failed_25m": count(LOGIN, CUST, 25, filt=FAILED),
    "f.last_memo": last_val(T, ACC, "memo"),
    "f.last_out_memo": last_val({"TRANSFER", "MFS_CASHOUT"}, ACC, "memo"),
    "f.last_reset_method": last_val({"PASSWORD_RESET"}, CUST, "method"),
    "f.mins_since_device_change": since({"DEVICE_CHANGE"}, CUST),
    "f.mins_since_fail": since(LOGIN, CUST, FAILED),
    "f.mins_since_login": since(LOGIN, CUST, OK_LOGIN),
    "f.mins_since_out": since(OUT4, ACC),
    "f.mins_since_reset": since({"PASSWORD_RESET"}, CUST),
    "f.mins_since_sim_swap": since({"SIM_SWAP"}, CUST),
    "f.new_device": last_val({"DEVICE_CHANGE"}, CUST, "new_device_id"),
    "f.out_cnt_60m": count(OUT4, ACC, 60),
    "f.out_new_sum_90m": total(T, ACC, 90, filt=lambda e: getp(e, "counterparty.first_seen") is None),
    "f.out_sum_30m_inc": total(OUT4, ACC, 30, current=True),
    "f.payers_60m": distinct(T, CP, 60, "account_id"),
    "f.senders_15m": distinct(T, CP, 15, "account_id", current=True),
    "f.senders_to_cp_60m": distinct(T, CP, 60, "account_id", current=True),
    "f.small_card_10m": count(CARDT, CARD, 10, filt=lambda e: is_num(e.get("amount")) and e["amount"] <= 100),
    "f.tr_max_60m": biggest(T, ACC, 60),
}
for N in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{N}m"] = count(LOGIN, CUST, N, filt=FAILED)
for N in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{N}m"] = count(OUT4, ACC, N)
for N in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{N}m"] = total(OUT4, ACC, N)

BUILTINS = {"account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
            "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
            "counterparty.mins_since_beneficiary_add"}
KNOWN = set(FEATURES) | BUILTINS


def leaf(fv, op, v):
    if op == "is_missing":
        return fv is None
    if fv is None:
        return False
    if op in ("eq", "neq"):
        if not same_type(fv, v):
            return False
        return fv == v if op == "eq" else fv != v
    if op in ("gt", "gte", "lt", "lte"):
        if not (is_num(fv) and is_num(v)):
            return False
        return {"gt": fv > v, "gte": fv >= v, "lt": fv < v, "lte": fv <= v}[op]
    if op in ("in", "not_in"):
        if isinstance(fv, (dict, list)):
            return False
        hit = any(same_type(x, fv) and x == fv for x in v)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(fv, str):
            return False
        s = unicodedata.normalize("NFC", fv).lower()
        return any(isinstance(x, str) and unicodedata.normalize("NFC", x).lower() in s for x in v)
    return False


def leaves(c, out):
    if "fact" in c:
        out.append(c["fact"])
    for k in ("all", "any"):
        for x in c.get(k, []):
            leaves(x, out)
    if "not" in c:
        leaves(c["not"], out)
    return out


class Night:
    def __init__(self, start_event, compiled):
        cfg = start_event["config"]
        self.cfg = cfg
        self.avail = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        self.frozen = set()
        self.holds = {}          # seq -> dict(acct, amount, open, to)
        self.hold_used = {}      # (date, hour) -> n
        self.fraud_payees = set()
        self.history = []
        self.events = {}         # processed seq -> event
        self.set_rules(cfg["rules"], compiled)

    def set_rules(self, ruleset, compiled):
        byid = {c["id"]: c for c in compiled}
        self.default = ruleset["default"]
        rules = [r for r in ruleset["rules"] if r["enabled"]]
        rules.sort(key=lambda r: (r["priority"], r["id"]))
        self.rules = [byid[r["id"]] for r in rules]

    # ---------------- facts
    def fact(self, name, ev):
        if name.startswith("event."):
            return getp(ev, name[6:])
        if name in FEATURES:
            return FEATURES[name](self, ev)
        t = ev["type"]
        if name == "account.balance":
            return self.avail[ev["account_id"]] if t in MONEY_OUT else None
        if name == "txn.hour":
            return ts(ev).hour if t in MONEY_OUT else None
        if name == "txn.geo_is_home":
            if t in MONEY_OUT and ev.get("geo") is not None:
                return ev["geo"] == getp(ev, "customer.home_geo")
            return None
        if name == "txn.amount_pct_of_monthly_avg":
            if t not in MONEY_OUT:
                return None
            return ev["amount"] * 100 // max(1, ev["customer"]["avg_monthly_out"])
        if t != "TRANSFER":
            return None
        cp = ev["counterparty"]
        if name == "counterparty.is_new":
            return cp["first_seen"] is None
        if name == "counterparty.first_seen_days":
            if cp["first_seen"] is None:
                return None
            return (ts(ev).date() - date.fromisoformat(cp["first_seen"])).days
        if name == "counterparty.confirmed_fraud":
            return cp["account_id"] in self.fraud_payees
        if name == "counterparty.mins_since_beneficiary_add":
            cust = ev["customer"]["id"]
            for e in reversed(self.history):
                if e["type"] == "BENEFICIARY_ADD" and e["customer"]["id"] == cust and \
                        e["beneficiary"]["account_id"] == cp["account_id"]:
                    return mins_between(ts(e), ts(ev))
            return None
        return None

    def ev_cond(self, c, ev, cache):
        if "fact" in c:
            f = c["fact"]
            if f not in cache:
                cache[f] = self.fact(f, ev) if (f.startswith("event.") or f in KNOWN) else None
            return leaf(cache[f], c["op"], c.get("value"))
        if "all" in c:
            return all(self.ev_cond(x, ev, cache) for x in c["all"])
        if "any" in c:
            return any(self.ev_cond(x, ev, cache) for x in c["any"])
        if "not" in c:
            return not self.ev_cond(c["not"], ev, cache)
        return False

    # ---------------- processing
    def process(self, ev):
        t = ev["type"]
        self.events[ev["seq"]] = ev
        if t == "RULES_UPDATE":
            self.set_rules(ev["rules"], ev["_compiled"])
            r = dict(ACK)
        elif t == "ANALYST_VERDICT":
            self.verdict(ev)
            r = dict(ACK)
        elif t in MONEY_IN:
            self.avail[ev["account_id"]] += ev["amount"]
            r = {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [],
                 "balance_after": self.avail[ev["account_id"]]}
        elif t in MONEY_OUT:
            r = self.money_out(ev)
        else:
            r = dict(ACK)
        self.history.append(ev)
        return r

    def verdict(self, ev):
        ref = self.events.get(ev["ref_seq"])
        h = self.holds.get(ev["ref_seq"])
        if h and h["open"]:
            h["open"] = False
            if ev["verdict"] == "FRAUD":
                self.avail[h["acct"]] += h["amount"]
            else:
                if h["to"]:
                    self.avail[h["to"]] += h["amount"]
        if ev["verdict"] == "FRAUD" and ref is not None and ref["type"] == "TRANSFER":
            self.fraud_payees.add(ref["counterparty"]["account_id"])

    def money_out(self, ev):
        acct, amt = ev["account_id"], ev["amount"]
        base = {"matched_rules": [], "actions": []}
        if acct in self.frozen:
            return {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"], **base, "balance_after": self.avail[acct]}
        if self.avail[acct] < amt:
            return {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], **base, "balance_after": self.avail[acct]}
        cache = {}
        matched = []
        for rule in self.rules:
            if self.ev_cond(rule["when"], ev, cache):
                matched.append(rule)
                if rule.get("stop"):
                    break
        ambiguous = False
        if matched:
            decs = {m["then"]["decision"] for m in matched}
            ambiguous = len(decs) > 1
            decision = matched[0]["then"]["decision"]
            reasons = [m["then"]["reason"] for m in matched]
            if len(reasons) > 1 and ("NONE" in reasons or len(set(reasons)) != len(reasons)):
                ambiguous = True
        else:
            decision, reasons = self.default["decision"], [self.default["reason"]]
        # facts read by enabled rules (graded ones only)
        names = []
        for rule in self.rules:
            for f in leaves(rule["when"], []):
                if not f.startswith("event.") and f in KNOWN and f not in names:
                    names.append(f)
        facts = {}
        for f in names:
            if f not in cache:
                cache[f] = self.fact(f, ev)
            facts[f] = cache[f]
        actions = []
        if decision == "HOLD":
            key = (ts(ev).date().isoformat(), ts(ev).hour)
            if self.hold_used.get(key, 0) >= self.cfg["hold_capacity_per_hour"]:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            else:
                self.hold_used[key] = self.hold_used.get(key, 0) + 1
        if decision == "DECLINE" and any(m["then"]["decision"] == "DECLINE" and m["then"].get("freeze") for m in matched):
            actions = [{"type": "FREEZE", "account_id": acct}]
            self.frozen.add(acct)
        internal_to = ev["counterparty"]["account_id"] if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" else None
        if decision == "APPROVE":
            self.avail[acct] -= amt
            if internal_to:
                self.avail[internal_to] += amt
        elif decision == "HOLD":
            self.avail[acct] -= amt
            self.holds[ev["seq"]] = {"acct": acct, "amount": amt, "open": True, "to": internal_to}
        r = {"decision": decision, "reason_codes": reasons, "matched_rules": [m["id"] for m in matched],
             "actions": actions, "balance_after": self.avail[acct], "facts": facts}
        if ambiguous:
            r["_ambiguous"] = True
        return r


def run_night(events_in_seq_order):
    """events: list of events (each may carry `_compiled` for SESSION_START/RULES_UPDATE).
    Returns dict seq -> expected body."""
    out = {}
    night = None
    for ev in events_in_seq_order:
        if ev["type"] == "SESSION_START":
            night = Night(ev, ev["_compiled"])
            out[ev["seq"]] = dict(ACK)
            night.events[ev["seq"]] = ev
            night.history.append(ev)
            continue
        out[ev["seq"]] = night.process(ev)
    return out
