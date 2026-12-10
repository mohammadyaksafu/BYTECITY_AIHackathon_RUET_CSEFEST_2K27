"""
Generates synthetic Night Watch test nights in the same format as Night_0.json,
with the exact expected status/body for every delivery (computed by nw_ref.py).

    python gen_nights.py            -> writes nights/*.json

Extra keys per delivery (the grader format has none of these; the harness uses them):
  wave      "seq" | "ooo" | "burst" | "late"
  block     id of a concurrent block (ooo / burst)
  raw       a raw string body to POST instead of `event` (malformed JSON tests)
  delay_ms  wait this long before sending (late copies of dropped events)
  dup_of    this delivery repeats an earlier seq; must equal YOUR first answer
  ambiguous true when the spec does not pin decision/reason (harness skips those fields)
  note      what the delivery tests
Top-level `compiled` holds the intended compiled form of every ruleset, so you
can check your English->rule compiler against it.
"""
import copy, json, os, random
from datetime import datetime, timedelta
import nw_ref
from speak import speak

FMT = "%Y-%m-%dT%H:%M:%S+06:00"


# ------------------------------------------------------------ rule helpers
def L(f, op, v=None):
    c = {"fact": f, "op": op}
    if op != "is_missing":
        c["value"] = v
    else:
        c["value"] = None
    return c


def ALL(*c): return {"all": list(c)}
def ANY(*c): return {"any": list(c)}
def NOT(c): return {"not": c}


def R(id, prio, when, dec, reason, freeze=False, stop=False, enabled=True):
    then = {"decision": dec, "reason": reason}
    if freeze:
        then["freeze"] = True
    return {"id": id, "priority": prio, "enabled": enabled, "when": when, "then": then, "stop": stop}


def ruleset(version, rules, default=("APPROVE", "NONE")):
    eng = {"version": version, "default": {"decision": default[0], "reason": default[1]},
           "rules": [{"id": r["id"], "priority": r["priority"], "enabled": r["enabled"],
                      "text": speak(r, i)} for i, r in enumerate(rules)]}
    comp = [{k: r[k] for k in ("id", "when", "then", "stop")} for r in rules]
    return eng, comp


# ------------------------------------------------------------ night builder
def cust(cid, **kw):
    c = {"id": cid, "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
         "home_geo": "Dhaka", "account_age_days": 900, "last_active_days": 1}
    c.update(kw)
    return c


class NB:
    def __init__(self, name, sid, accounts, rules, hold_cap=5, start="2026-12-10T22:00:00", desc=""):
        self.name, self.sid, self.desc = name, sid, desc
        self.t = datetime.strptime(start, "%Y-%m-%dT%H:%M:%S")
        self.seq = 0
        self.events = []      # every seq-event (incl. lost)
        self.plan = []        # deliveries in send order
        self.lost = set()
        self.compiled = {}
        self.block = 0
        self.custs = {}
        eng, comp = rules
        self.compiled[eng["version"]] = comp
        cfg = {"night_start": self.t.strftime(FMT), "night_end": (self.t + timedelta(hours=6)).strftime(FMT),
               "hold_capacity_per_hour": hold_cap, "gap_timeout_ms": 1500,
               "accounts": [{"account_id": a, "customer_id": c, "balance": b} for a, c, b in accounts],
               "rules": eng}
        for a, c, b in accounts:
            self.custs[a] = cust(c)
        e = self._new("SESSION_START", 0, config=cfg)
        e["_compiled"] = comp

    def _new(self, typ, dt, **f):
        self.seq += 1
        self.t += timedelta(seconds=dt)
        e = {"session_id": self.sid, "seq": self.seq, "type": typ, "ts": self.t.strftime(FMT),
             "received_at": (self.t + timedelta(seconds=2)).strftime(FMT)}
        e.update(f)
        self.events.append(e)
        self.plan.append({"kind": "send", "seq": self.seq, "wave": "seq"})
        return e

    # convenience event makers ------------------------------------------
    def c(self, acct, **over):
        c = copy.deepcopy(self.custs[acct])
        c.update(over)
        return c

    def transfer(self, acct, amt, cp="X-900", first_seen=None, rail="NPSB", dev="D-1", geo="Dhaka", memo="rent",
                 dt=60, cust_over=None, **kw):
        f = dict(customer=self.c(acct, **(cust_over or {})), account_id=acct, amount=amt, rail=rail, device_id=dev,
                 geo=geo, counterparty={"account_id": cp, "bank": "Byte City Bank" if cp.startswith("A-") else "Eastern Bank",
                                        "name": "Payee " + cp, "first_seen": first_seen})
        if memo is not ...:
            f["memo"] = memo
        f.update(kw)
        return self._new("TRANSFER", dt, **f)

    def cashout(self, acct, amt, agent="AG-1", geo="Dhaka", memo=..., dt=60):
        f = dict(customer=self.c(acct), account_id=acct, amount=amt, agent_id=agent, geo=geo)
        if memo is not ...:
            f["memo"] = memo
        return self._new("MFS_CASHOUT", dt, **f)

    def card(self, acct, amt, card="CARD-1", mode="ONLINE", mcat="GROCERY", country="BD", dt=60):
        return self._new("CARD_TXN", dt, customer=self.c(acct), account_id=acct, amount=amt, card_id=card,
                         merchant={"id": "M-" + mcat, "category": mcat, "country": country}, entry_mode=mode)

    def bill(self, acct, amt, cat="ELECTRICITY", dt=60):
        return self._new("BILL_PAY", dt, customer=self.c(acct), account_id=acct, amount=amt, biller_category=cat)

    def salary(self, acct, amt, dt=60):
        return self._new("SALARY_CREDIT", dt, customer=self.c(acct), account_id=acct, amount=amt, source="Acme Ltd")

    def remit(self, acct, amt, dt=60):
        return self._new("REMITTANCE_IN", dt, customer=self.c(acct), account_id=acct, amount=amt, source_country="AE")

    def login(self, acct, ok, dev="D-1", geo="Dhaka", dt=60):
        return self._new("LOGIN", dt, customer=self.c(acct), device_id=dev, geo=geo, success=ok)

    def sim(self, acct, dt=60):
        return self._new("SIM_SWAP", dt, customer=self.c(acct))

    def devchange(self, acct, old, new, dt=60):
        return self._new("DEVICE_CHANGE", dt, customer=self.c(acct), old_device_id=old, new_device_id=new)

    def reset(self, acct, method="SMS_OTP", dev="D-1", dt=60):
        return self._new("PASSWORD_RESET", dt, customer=self.c(acct), device_id=dev, method=method)

    def benef(self, acct, bacct, dt=60):
        return self._new("BENEFICIARY_ADD", dt, customer=self.c(acct),
                         beneficiary={"account_id": bacct, "bank": "Eastern Bank", "name": "B " + bacct})

    def verdict(self, ref, v, dt=60):
        return self._new("ANALYST_VERDICT", dt, ref_seq=ref, verdict=v)

    def update(self, rules, dt=60):
        eng, comp = rules
        self.compiled[eng["version"]] = comp
        e = self._new("RULES_UPDATE", dt, rules=eng)
        e["_compiled"] = comp
        return e

    def end(self, dt=60):
        return self._new("SESSION_END", dt)

    # delivery-chaos helpers ---------------------------------------------
    def ooo(self, order_back):
        """Reorder the last len(order_back) sends; order_back like [1,0] (indexes from oldest)."""
        n = len(order_back)
        last = self.plan[-n:]
        self.block += 1
        newp = [last[i] for i in order_back]
        for p in newp:
            p["wave"], p["block"] = "ooo", self.block
        self.plan[-n:] = newp

    def burst(self, n, seed=0, dups=0):
        last = self.plan[-n:]
        self.block += 1
        rnd = random.Random(seed)
        extra = [{"kind": "dup", "seq": rnd.choice(last)["seq"]} for _ in range(dups)]
        allp = last + extra
        rnd.shuffle(allp)
        for p in allp:
            p["wave"], p["block"] = "burst", self.block
        self.plan[-n:] = allp

    def lose(self, ev, late=True):
        """Drop the send of ev; optionally re-send it >=4 s after the night moved on (-> STALE_SEQ)."""
        self.plan = [p for p in self.plan if not (p["kind"] == "send" and p["seq"] == ev["seq"])]
        self.lost.add(ev["seq"])
        if late:
            self._pending_late = ev

    def send_late(self):
        self.plan.append({"kind": "late", "seq": self._pending_late["seq"], "wave": "late", "delay_ms": 4500})

    def dup(self, ev, note=""):
        self.plan.append({"kind": "dup", "seq": ev["seq"], "wave": "seq", "note": note})

    def mismatch(self, ev, change, note="same seq, different payload"):
        e = copy.deepcopy(ev)
        e.pop("_compiled", None)
        change(e)
        self.plan.append({"kind": "error", "payload": e, "wave": "seq", "status": 409, "code": "PAYLOAD_MISMATCH", "note": note})

    def invalid_before_next(self, mutate, code, note, raw=None):
        """An invalid copy of the NEXT seq (not stored, does not take the seq's turn)."""
        self.plan.append({"kind": "invalid_next", "mutate": mutate, "code": code, "note": note, "raw": raw, "wave": "seq"})

    # ------------------------------------------------------------- build
    def build(self, outdir):
        evs = [e for e in self.events if e["seq"] not in self.lost]
        exp = nw_ref.run_night(evs)
        clean = lambda e: {k: v for k, v in e.items() if not k.startswith("_")}
        byseq = {e["seq"]: e for e in self.events}
        dels = []
        pend_invalid = []
        for p in self.plan:
            k = p["kind"]
            if k == "invalid_next":
                pend_invalid.append(p)
                continue
            if k == "send" and pend_invalid:
                for q in pend_invalid:
                    e = clean(byseq[p["seq"]])
                    d = {"wave": "seq", "status": 400, "body": {"error": q["code"]}, "note": q["note"]}
                    if q["raw"] is not None:
                        d["raw"] = q["raw"]
                        d["event"] = None
                    else:
                        d["event"] = q["mutate"](copy.deepcopy(e))
                    dels.append(d)
                pend_invalid = []
            if k in ("send", "dup"):
                body = copy.deepcopy(exp[p["seq"]])
                d = {"event": clean(byseq[p["seq"]]), "wave": p["wave"], "status": 200}
                if body.pop("_ambiguous", False):
                    d["ambiguous"] = True
                d["body"] = body
                if k == "dup":
                    d["dup_of"] = p["seq"]
                if "block" in p:
                    d["block"] = p["block"]
                if p.get("note"):
                    d["note"] = p["note"]
            elif k == "late":
                d = {"event": clean(byseq[p["seq"]]), "wave": "late", "delay_ms": p["delay_ms"], "status": 409,
                     "body": {"error": "STALE_SEQ"}, "note": "late copy of a dropped event"}
            elif k == "error":
                d = {"event": p["payload"], "wave": "seq", "status": p["status"], "body": {"error": p["code"]}, "note": p["note"]}
            dels.append(d)
        night = {"night": self.name, "description": self.desc, "path": "synthetic",
                 "lost_seqs": sorted(self.lost), "compiled": self.compiled, "deliveries": dels}
        os.makedirs(outdir, exist_ok=True)
        with open(os.path.join(outdir, self.name + ".json"), "w", encoding="utf-8") as fh:
            json.dump(night, fh, ensure_ascii=False, indent=1)
        return night


# ====================================================================== nights
def n01_ledger():
    rs = ruleset("L-1", [])
    nb = NB("N01_ledger_basics", "SYN-N01", [("A-1", "C-1", 10000), ("A-2", "C-2", 0)], rs,
            desc="Empty ruleset (default APPROVE), credits, debits, exact-balance edge, insufficient funds, all four money-out types")
    nb.transfer("A-1", 4000)
    nb.card("A-1", 1000)
    nb.bill("A-1", 500)
    nb.cashout("A-1", 4500)                     # leaves exactly 0
    nb.transfer("A-1", 1)                       # insufficient (0 < 1)
    nb.salary("A-1", 20000)
    nb.transfer("A-1", 20000)                   # exactly equal -> approve
    nb.remit("A-2", 7000)
    nb.card("A-2", 7001)                        # 1 Taka short
    nb.card("A-2", 7000)
    nb.login("A-2", True)
    nb.end()
    return nb


def n02_freeze():
    rs = ruleset("F-1", [
        R("R-BIG", 10, L("event.amount", "gte", 50000), "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, stop=True),
        R("R-MID", 20, L("event.amount", "gte", 20000), "DECLINE", "SOCIAL_ENGINEERING_SCAM", stop=True),
    ])
    nb = NB("N02_freeze", "SYN-N02", [("A-1", "C-1", 200000), ("A-2", "C-2", 100000)], rs,
            desc="DECLINE with and without freeze; frozen beats insufficient funds; credits still land on frozen account")
    nb.transfer("A-2", 25000)                   # decline, no freeze
    nb.transfer("A-2", 1000)                    # approve, not frozen
    nb.transfer("A-1", 60000)                   # decline + FREEZE
    nb.card("A-1", 10)                          # ACCOUNT_FROZEN
    nb.transfer("A-1", 999999)                  # frozen beats insufficient
    nb.salary("A-1", 5000)                      # credit still lands
    nb.bill("A-1", 100)                         # still frozen
    nb.transfer("A-1", 70000)                   # frozen, no second FREEZE action
    nb.end()
    return nb


def n03_holds():
    rs = ruleset("H-1", [
        R("R-HOLD", 10, L("event.amount", "gte", 5000), "HOLD", "SOCIAL_ENGINEERING_SCAM", stop=True)])
    nb = NB("N03_holds_capacity_verdicts", "SYN-N03", [("A-1", "C-1", 100000)], rs, hold_cap=2,
            start="2026-12-10T22:50:00",
            desc="Hold reservation, capacity per Dhaka clock hour, capacity not returned by verdicts, FRAUD/LEGIT/no-op verdicts")
    h1 = nb.transfer("A-1", 10000)               # 22:51 HOLD
    h2 = nb.transfer("A-1", 6000)                # 22:52 HOLD (cap reached)
    nb.verdict(h1["seq"], "FRAUD")               # release 10000; capacity NOT returned
    h3 = nb.transfer("A-1", 7000)                # 22:54 -> APPROVE HOLD_CAPACITY_EXCEEDED, matched kept
    nb.transfer("A-1", 100)                      # small -> approve normally
    h4 = nb.transfer("A-1", 8000, dt=420)        # 23:02 new hour -> HOLD
    nb.verdict(h2["seq"], "LEGIT")               # capture 6000 (already reserved, available unchanged)
    nb.verdict(h2["seq"], "FRAUD")               # already resolved -> no effect
    nb.verdict(h3["seq"], "FRAUD")               # was APPROVE -> no money effect (payee marked fraud)
    nb.verdict(99, "LEGIT")                      # future / unknown seq -> nothing
    nb.verdict(h4["seq"], "FRAUD")               # release 8000
    nb.transfer("A-1", 9000)                     # HOLD (2nd of 23:xx)
    nb.transfer("A-1", 9000)                     # capacity exceeded
    nb.end()
    return nb


def n04_internal():
    rs = ruleset("I-1", [R("R-H", 10, L("event.amount", "gte", 30000), "HOLD", "MULE_ACTIVITY", stop=True)])
    nb = NB("N04_internal_transfers", "SYN-N04", [("A-1", "C-1", 100000), ("A-2", "C-2", 0), ("A-3", "C-3", 0)], rs,
            desc="INTERNAL transfers credit receiver on APPROVE immediately, on HOLD only after LEGIT; FRAUD never credits")
    nb.transfer("A-1", 10000, cp="A-2", rail="INTERNAL", first_seen="2026-01-05")
    nb.transfer("A-2", 10000, cp="X-1")         # receiver can spend it all
    h = nb.transfer("A-1", 30000, cp="A-3", rail="INTERNAL")   # HOLD, A-3 gets nothing yet
    nb.transfer("A-3", 1)                        # insufficient: hold not credited
    nb.verdict(h["seq"], "LEGIT")                # now A-3 gets 30000
    nb.transfer("A-3", 30000)                    # HOLD (>=30000)
    h2 = nb.transfer("A-1", 40000, cp="A-2", rail="INTERNAL")  # HOLD
    nb.verdict(h2["seq"], "FRAUD")               # A-1 gets back, A-2 nothing
    nb.transfer("A-2", 1)                         # A-2 still 0 -> insufficient
    nb.end()
    return nb


def n05_confirmed_fraud():
    rs = ruleset("CF-1", [
        R("R-CF", 10, L("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY", stop=True),
        R("R-NEW", 20, ALL(L("counterparty.is_new", "eq", True), L("event.amount", "gte", 20000)), "HOLD", "SOCIAL_ENGINEERING_SCAM", stop=True)])
    nb = NB("N05_confirmed_fraud", "SYN-N05", [("A-1", "C-1", 100000), ("A-2", "C-2", 100000)], rs,
            desc="A FRAUD verdict on a transfer marks its payee for everyone, even if the transfer was approved")
    t1 = nb.transfer("A-1", 5000, cp="X-MULE")   # approve
    nb.transfer("A-2", 5000, cp="X-MULE")        # approve (not yet confirmed)
    nb.verdict(t1["seq"], "FRAUD")               # approved -> no money effect, payee confirmed
    nb.transfer("A-2", 100, cp="X-MULE", first_seen="2026-11-01")  # DECLINE confirmed fraud
    nb.transfer("A-1", 25000, cp="X-OTHER")      # HOLD new payee
    nb.verdict(t1["seq"], "FRAUD")               # repeated -> nothing more
    nb.end()
    return nb


def n06_operators():
    rules = [
        # disabled rule would match everything
        R("R-00-DISABLED", 1, ALL(), "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, stop=True, enabled=False),
        # bool vs number: never matches
        R("R-01-BOOLNUM", 2, L("counterparty.is_new", "eq", 1), "DECLINE", "MULE_ACTIVITY", stop=True),
        # string vs number: never matches
        R("R-02-STRNUM", 3, L("event.amount", "eq", "7000"), "DECLINE", "MULE_ACTIVITY", stop=True),
        # undefined fact (risk score) is missing -> false; not(...) of missing comparison -> true
        R("R-03-UNDEF", 4, L("x.risk_score", "gte", 1), "DECLINE", "MULE_ACTIVITY", stop=True),
        # stop rule that does not match has no effect
        R("R-04-STOPNOMATCH", 5, L("event.amount", "gte", 9999999), "DECLINE", "MULE_ACTIVITY", stop=True),
        # neq on a missing memo is FALSE; wrapped in not -> TRUE.  Memo contains (NFC, case-insensitive)
        R("R-05-MEMO", 10, ANY(L("event.memo", "contains_any", ["GIFT CARD", "বিকাশ"]),
                                ALL(NOT(L("event.memo", "neq", "x")), L("event.amount", "eq", 4321))),
          "HOLD", "SOCIAL_ENGINEERING_SCAM", stop=False),
        # same priority, ids tie-broken by code point: "R-10-A" before "R-10-b"
        R("R-10-b", 20, L("event.amount", "eq", 1111), "HOLD", "CARD_TESTING", stop=False),
        R("R-10-A", 20, L("event.amount", "eq", 1111), "HOLD", "MULE_ACTIVITY", stop=False),
        R("R-30-NOTIN", 30, ALL(L("event.memo", "not_in", []), L("event.amount", "eq", 2222)), "HOLD", "DORMANT_REACTIVATION", stop=True),
        R("R-31-IN", 31, L("event.amount", "in", []), "DECLINE", "MULE_ACTIVITY", stop=True),
        R("R-32-ISMISS", 32, ALL(L("event.memo", "is_missing"), L("event.amount", "eq", 3333)), "HOLD", "ACCOUNT_TAKEOVER", stop=True),
        R("R-33-EMPTYSTR", 33, ALL(L("event.memo", "contains_any", [""]), L("event.amount", "eq", 5555)), "HOLD", "CARD_TESTING", stop=True),
        R("R-34-ANYEMPTY", 34, ANY(), "DECLINE", "MULE_ACTIVITY", stop=True),
        R("R-35-CARDONTR", 35, ALL(L("f.card_count_10m", "gte", 0), L("event.amount", "eq", 6666)), "DECLINE", "CARD_TESTING", stop=True),
        R("R-36-NOTINMISS", 36, ALL(NOT(L("event.merchant.country", "not_in", ["BD"])), L("event.amount", "eq", 7777)), "HOLD", "CARD_TESTING", stop=True),
        R("R-37-ENUM", 37, ALL(L("event.rail", "eq", "RTGS"), L("event.customer.age_band", "in", ["60+"])), "HOLD", "SOCIAL_ENGINEERING_SCAM", stop=True),
    ]
    rs = ruleset("OP-1", rules)
    nb = NB("N06_operator_semantics", "SYN-N06", [("A-1", "C-1", 10_000_000)], rs, hold_cap=50,
            desc="Missing/null/type-mismatch semantics, not, empty lists/groups, contains_any NFC+case, priority ties, disabled, stop, multi-match")
    nb.transfer("A-1", 7000)                                  # nothing matches -> default
    nb.transfer("A-1", 500, memo="Buy gift card now")         # contains (case) -> HOLD R-05
    nb.transfer("A-1", 500, memo="বিকাশ এ পাঠাও")              # Bangla contains -> HOLD
    nb.transfer("A-1", 4321, memo=...)                        # memo absent: not(neq missing)=true -> HOLD R-05
    nb.transfer("A-1", 4321, memo=None)                       # memo null: same
    nb.transfer("A-1", 4321, memo="x")                        # neq false -> not -> false; no match
    nb.transfer("A-1", 1111)                                  # R-10-A then R-10-b (both HOLD, two reasons)
    nb.transfer("A-1", 2222, memo=...)                        # not_in [] on MISSING memo -> false
    nb.transfer("A-1", 2222, memo="hi")                       # not_in [] on present -> true -> HOLD
    nb.transfer("A-1", 3333, memo=None)                       # is_missing true -> HOLD
    nb.transfer("A-1", 3333, memo="")                         # "" is present -> no match
    nb.transfer("A-1", 5555, memo="")                         # "" contains "" -> HOLD
    nb.transfer("A-1", 5555, memo=...)                        # missing -> false
    nb.transfer("A-1", 6666)                                  # card feature on TRANSFER missing -> no decline
    nb.card("A-1", 7777, country="BD")                        # not(not_in [BD]) -> true -> HOLD
    nb.card("A-1", 7777, country="IN")                        # -> false
    nb.transfer("A-1", 100, rail="RTGS", cust_over={"age_band": "60+"})   # enum rule -> HOLD
    nb.end()
    return nb


def n07_features():
    r = [
        R("F-OUT", 10, L("f.out_count_10m", "gte", 99), "DECLINE", "MULE_ACTIVITY", stop=True),
        R("F-ALL", 20, ANY(*[L(f, "gte", 999999999) for f in (
            "f.out_cnt_60m", "f.out_count_30m", "f.out_sum_15m", "f.out_sum_30m", "f.out_sum_60m", "f.out_sum_90m",
            "f.out_sum_30m_inc", "f.out_new_sum_90m", "f.tr_max_60m", "f.cust_amt_60m", "f.failed_logins_20m",
            "f.failed_logins_45m", "f.failed_25m", "f.dev_fail_30m", "f.devices_60m", "f.dev_people_60m", "f.dev_big_60m",
            "f.mins_since_sim_swap", "f.mins_since_login", "f.mins_since_fail", "f.mins_since_out", "f.mins_since_reset",
            "f.mins_since_device_change", "f.senders_15m", "f.senders_to_cp_60m", "f.payers_60m", "f.cp_senders_30m",
            "f.card_count_10m", "f.card_cnt_5m", "f.card_txn_15m", "f.card_30m", "f.small_card_10m", "f.card_max_30m",
            "f.card_max_120m", "f.cashouts_10m", "f.cash_count_60m", "f.cash_max_45m", "f.agents_90m", "f.bills_20m",
            "account.balance", "txn.hour", "txn.amount_pct_of_monthly_avg", "counterparty.first_seen_days",
            "counterparty.mins_since_beneficiary_add")]), "DECLINE", "MULE_ACTIVITY", stop=True),
        R("F-STR", 30, ANY(L("f.last_memo", "eq", "zzz"), L("f.last_out_memo", "eq", "zzz"),
                            L("f.last_reset_method", "eq", "zzz"), L("f.new_device", "eq", "zzz"),
                            L("txn.geo_is_home", "eq", False), L("counterparty.is_new", "eq", False),
                            L("counterparty.confirmed_fraud", "eq", True)), "HOLD", "ACCOUNT_TAKEOVER", stop=True),
    ]
    rs = ruleset("FE-1", r[:1])
    nb = NB("N07_features_windows", "SYN-N07", [("A-1", "C-1", 5_000_000), ("A-2", "C-2", 5_000_000), ("A-3", "C-3", 5_000_000)],
            rs, hold_cap=100, start="2026-12-10T21:00:00",
            desc="Every feature family and built-in fact echoed in facts; window edges (exactly W min in, W min + 1 s out); "
                 "current-counts vs not; features introduced by RULES_UPDATE still see earlier history")
    nb.login("A-1", False, dev="D-1")
    nb.login("A-1", False, dev="D-2", dt=30)
    nb.login("A-2", True, dev="D-1", dt=30)          # other customer, same device
    nb.sim("A-1", dt=30)
    nb.reset("A-1", method="CALL_CENTER", dt=30)
    nb.devchange("A-1", "D-1", "D-9", dt=30)
    nb.benef("A-1", "X-B", dt=30)
    nb.login("A-1", True, dev="D-9", dt=30)
    nb.transfer("A-1", 12000, cp="X-B", dev="D-9", memo="first", dt=30)
    nb.cashout("A-1", 3000, agent="AG-1", memo="cash memo", dt=30)
    nb.cashout("A-1", 2000, agent="AG-2", dt=30)       # no memo -> last_out_memo missing afterwards
    nb.card("A-1", 50, card="CARD-1", dt=30)
    nb.card("A-1", 90, card="CARD-1", dt=30)
    nb.bill("A-1", 700, dt=30)
    nb.transfer("A-2", 15000, cp="X-B", dev="D-1", dt=30)
    nb.transfer("A-3", 1000, cp="X-B", dev="D-3", first_seen="2026-12-01", dt=30)
    nb.update(ruleset("FE-2", r))                       # features first read here; must see everything above
    nb.transfer("A-1", 20000, cp="X-B", dev="D-9", geo="Rajshahi", memo="second", first_seen="2026-11-10", dt=30)
    nb.card("A-1", 300, card="CARD-1", dt=30)
    nb.cashout("A-1", 4000, agent="AG-1", geo="Dhaka", dt=30)
    nb.bill("A-1", 100, dt=30)
    # window edges: last out at t0; next event exactly 10 min later (counts) and 10 min + 1 s (does not)
    nb.transfer("A-2", 100, cp="X-Z", dev="D-1", dt=60)
    nb.transfer("A-2", 100, cp="X-Z", dev="D-1", dt=600)          # exactly 10 min after previous -> counts
    nb.transfer("A-2", 100, cp="X-Z", dev="D-1", dt=601)          # 10 min 1 s -> previous outside 10m window
    nb.transfer("A-2", 100, cp="X-Z", dev="D-1", dt=59)           # mins_since_out = 0 (59 s)
    nb.transfer("A-2", 100, cp="X-Z", dev="D-1", dt=119)          # 1 (119 s)
    nb.card("A-3", 10, card="CARD-9", dt=60)
    nb.card("A-3", 20, card="CARD-9", dt=300)                     # exactly 5 min -> card_cnt_5m counts
    nb.card("A-3", 30, card="CARD-9", dt=301)                     # 5 min 1 s -> not
    nb.transfer("A-3", 10, cp="X-B", dev="D-3", dt=60, cust_over={"avg_monthly_out": 0})   # pct with avg 0
    nb.transfer("A-1", 5, cp="X-B", dev="D-9", dt=5400)           # long gap: most windows empty
    nb.end()
    return nb


def n08_ooo_dup():
    rs = ruleset("O-1", [R("R-SIM", 10, ALL(L("f.mins_since_sim_swap", "lte", 30), L("counterparty.is_new", "eq", True)),
                           "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, stop=True)])
    nb = NB("N08_out_of_order_duplicates", "SYN-N08", [("A-1", "C-1", 100000), ("A-2", "C-2", 100000)], rs,
            desc="Out-of-order pairs/triples, duplicates (also after a rules change), duplicate SESSION_START, payload mismatch")
    s = nb.sim("A-1")
    t = nb.transfer("A-1", 1000, cp="X-1")
    nb.ooo([1, 0])                                     # transfer before sim swap -> must still decline+freeze
    nb.dup(nb.events[0], note="duplicate SESSION_START must replay ACK and NOT reset the night")
    a = nb.transfer("A-2", 5000, cp="X-2", first_seen="2026-10-01")
    b = nb.login("A-2", True)
    c = nb.transfer("A-2", 6000, cp="X-2", first_seen="2026-10-01")
    nb.ooo([2, 0, 1])                                  # 3-block reversed-ish
    nb.update(ruleset("O-2", [R("R-ALL", 10, ALL(), "DECLINE", "MULE_ACTIVITY", stop=True)]))
    nb.dup(a, note="duplicate after RULES_UPDATE: replay first answer (APPROVE), not the new rules")
    nb.mismatch(a, lambda e: e.__setitem__("amount", 5001))
    nb.transfer("A-2", 10)                             # now declined by R-ALL
    nb.dup(t, note="duplicate of the out-of-order transfer")
    x = nb.card("A-2", 10)
    y = nb.card("A-2", 20)
    nb.ooo([1, 0])
    nb.plan.insert(len(nb.plan) - 1, {"kind": "dup", "seq": y["seq"], "wave": "ooo", "block": nb.block,
                                       "note": "concurrent duplicate while its predecessor is still missing"})
    nb.end()
    return nb


def n09_lost():
    rs = ruleset("G-1", [R("R-CNT", 10, L("f.out_count_30m", "gte", 1), "HOLD", "MULE_ACTIVITY", stop=True)])
    nb = NB("N09_lost_and_late", "SYN-N09", [("A-1", "C-1", 50000)], rs,
            desc="A dropped event: the next one waits gap_timeout_ms then proceeds; the dropped event never enters history "
                 "or the ledger; its late copy gets 409 STALE_SEQ; a verdict on it does nothing")
    lost = nb.transfer("A-1", 40000)                    # would have debited
    nb.lose(lost)
    nb.transfer("A-1", 30000)                           # waits ~1.5 s; no earlier out -> APPROVE, 50000 available
    nb.send_late()
    nb.verdict(lost["seq"], "LEGIT")                    # given up -> nothing
    nb.transfer("A-1", 100)                             # out_count_30m = 1 -> HOLD
    nb.end()
    return nb


def n10_validation():
    rs = ruleset("V-1", [])
    nb = NB("N10_validation", "SYN-N10", [("A-1", "C-1", 50000), ("A-2", "C-2", 0)], rs,
            desc="Every 400 code; invalid events don't take their seq; valid resend follows; memo null is valid; 409s")
    def drop(path):
        def m(e):
            cur = e
            ps = path.split(".")
            for p in ps[:-1]:
                cur = cur[p]
            del cur[ps[-1]]
            return e
        return m
    def setv(path, v):
        def m(e):
            cur = e
            ps = path.split(".")
            for p in ps[:-1]:
                cur = cur[p]
            cur[ps[-1]] = v
            return e
        return m
    nb.invalid_before_next(None, "MALFORMED_JSON", "body is not JSON", raw='{"session_id": "SYN-N10", "seq": 2,')
    nb.invalid_before_next(None, "MALFORMED_JSON", "body is a JSON array, not an object", raw='[1, 2, 3]')
    nb.invalid_before_next(drop("amount"), "MISSING_FIELD", "amount absent")
    nb.invalid_before_next(setv("account_id", None), "MISSING_FIELD", "account_id null")
    nb.invalid_before_next(drop("counterparty.first_seen"), "MISSING_FIELD", "counterparty.first_seen key is required")
    nb.invalid_before_next(drop("ts"), "MISSING_FIELD", "ts absent")
    nb.invalid_before_next(setv("amount", 0), "INVALID_FIELD", "amount 0")
    nb.invalid_before_next(setv("amount", -5), "INVALID_FIELD", "negative amount")
    nb.invalid_before_next(setv("amount", 10.5), "INVALID_FIELD", "non-integer amount")
    nb.invalid_before_next(setv("amount", "100"), "INVALID_FIELD", "amount as string")
    nb.invalid_before_next(setv("rail", "SWIFT"), "INVALID_FIELD", "unknown rail")
    nb.invalid_before_next(setv("ts", "2026-12-10 22:01:00"), "INVALID_FIELD", "malformed timestamp")
    nb.invalid_before_next(setv("type", "WIRE_OUT"), "UNKNOWN_TYPE", "unknown type")
    nb.invalid_before_next(setv("session_id", "SYN-GHOST"), "UNKNOWN_SESSION", "no SESSION_START for this session")
    nb.invalid_before_next(setv("account_id", "A-999"), "UNKNOWN_ACCOUNT", "account not in config")
    nb.transfer("A-1", 1000, memo=None)                # valid; memo null is fine
    nb.invalid_before_next(setv("counterparty.account_id", "A-404"), "UNKNOWN_ACCOUNT", "INTERNAL payee not in config")
    nb.transfer("A-1", 1000, cp="A-2", rail="INTERNAL", first_seen="2026-05-05")
    nb.invalid_before_next(setv("verdict", "MAYBE"), "INVALID_FIELD", "unknown verdict")
    nb.verdict(2, "LEGIT")
    nb.invalid_before_next(setv("success", "yes"), "INVALID_FIELD", "success not boolean")
    nb.login("A-1", True)
    nb.invalid_before_next(setv("entry_mode", "TAP"), "INVALID_FIELD", "unknown entry_mode")
    nb.card("A-2", 500)
    nb.end()
    return nb


def n11_burst():
    rs = ruleset("B-1", [R("R-HOLD", 10, L("event.amount", "gte", 4000), "HOLD", "MULE_ACTIVITY", stop=True)])
    nb = NB("N11_concurrency_burst", "SYN-N11", [("A-1", "C-1", 50000), ("A-2", "C-2", 30000), ("A-3", "C-3", 0)], rs,
            hold_cap=3, desc="30 events of one night fired at once (shuffled, with concurrent duplicates): "
                             "funds must run out at exactly the right seq; hold capacity counted in seq order")
    for i in range(30):
        acct = ["A-1", "A-2", "A-1", "A-3"][i % 4]
        if acct == "A-3":
            nb.salary("A-3", 1000, dt=5)
        else:
            nb.transfer(acct, 3000 + (i % 3) * 1000, cp="X-%d" % (i % 5), dt=5)
    nb.burst(30, seed=7, dups=4)
    nb.transfer("A-1", 1)
    nb.end()
    return nb


# ------------------------------------------------------------- workload nights
LIB = [
    R("W-ATO", 10, ALL(L("f.mins_since_sim_swap", "lte", 60), L("counterparty.is_new", "eq", True),
                       ANY(L("event.amount", "gte", 50000), L("f.out_count_10m", "gte", 1))),
      "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, stop=True),
    R("W-FAIL", 20, ALL(L("f.failed_logins_45m", "gte", 2), L("f.mins_since_sim_swap", "lte", 60)), "HOLD", "ACCOUNT_TAKEOVER", stop=False),
    R("W-MULE", 30, ANY(L("f.senders_15m", "gte", 3), L("f.payers_60m", "gte", 4)), "DECLINE", "MULE_ACTIVITY", stop=True),
    R("W-CARD", 40, ALL(L("f.small_card_10m", "gte", 3), L("event.amount", "gte", 5000)), "DECLINE", "CARD_TESTING", freeze=True, stop=True),
    R("W-ELDER", 50, ALL(L("event.customer.segment", "eq", "ELDERLY"), L("txn.amount_pct_of_monthly_avg", "gte", 200),
                         L("event.memo", "contains_any", ["investment", "prize", "লটারি"])), "HOLD", "SOCIAL_ENGINEERING_SCAM", stop=True),
    R("W-DORM", 60, ALL(L("event.customer.last_active_days", "gte", 365), L("f.out_sum_60m", "gte", 20000)), "DECLINE", "DORMANT_REACTIVATION", stop=True),
    R("W-NIGHT", 70, ALL(L("txn.hour", "in", [1, 2, 3]), NOT(L("txn.geo_is_home", "eq", True)), L("event.amount", "gte", 30000)), "HOLD", "ACCOUNT_TAKEOVER", stop=True),
    R("W-CASH", 80, ANY(L("f.agents_90m", "gte", 3), L("f.cashouts_10m", "gte", 3)), "HOLD", "MULE_ACTIVITY", stop=True),
    R("W-BENE", 90, ALL(L("counterparty.mins_since_beneficiary_add", "lte", 15), L("event.amount", "gte", 25000)), "HOLD", "SOCIAL_ENGINEERING_SCAM", stop=True),
    R("W-RESET", 100, ALL(L("f.last_reset_method", "eq", "CALL_CENTER"), L("f.mins_since_reset", "lt", 30)), "HOLD", "ACCOUNT_TAKEOVER", stop=True),
    R("W-OFF", 5, ALL(), "DECLINE", "MULE_ACTIVITY", stop=True, enabled=False),
    R("W-CF", 1, L("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY", stop=True),
]


def workload(idx, n_events, n_accts, seed):
    rnd = random.Random(seed)
    accts = [(f"A-{idx}{i:02d}", f"C-{idx}{i:02d}", rnd.choice([20000, 50000, 150000, 400000])) for i in range(n_accts)]
    first = rnd.sample(LIB, 6)
    nb = NB(f"W{idx:02d}_workload_{n_events}", f"SYN-W{idx:02d}", accts, ruleset("WL-1", first), hold_cap=rnd.choice([3, 5, 8]),
            start="2026-12-10T22:30:00", desc=f"Random workload night: {n_events} events, {n_accts} accounts, rules update, verdicts, "
                                           "out-of-order pairs and duplicates")
    for a, c, _ in accts:
        nb.custs[a] = cust(c, segment=rnd.choice(["SALARIED", "ELDERLY", "STUDENT", "BUSINESS", "EXPAT_FAMILY"]),
                           age_band=rnd.choice(["18-25", "26-35", "60+"]), avg_monthly_out=rnd.choice([0, 8000, 30000]),
                           home_geo=rnd.choice(["Dhaka", "Rajshahi"]), last_active_days=rnd.choice([1, 2, 400]))
    payees = ["X-%03d" % i for i in range(8)] + [a for a, _, _ in accts[:3]]
    money_seqs = []
    updated = False
    while nb.seq < n_events:
        a = rnd.choice(accts)[0]
        k = rnd.random()
        dt = rnd.choice([5, 20, 45, 60, 120, 300])
        if k < 0.30:
            cp = rnd.choice(payees)
            if cp == a:
                cp = "X-000"
            e = nb.transfer(a, rnd.choice([100, 900, 5000, 12000, 26000, 55000]), cp=cp,
                            rail="INTERNAL" if cp.startswith("A-") else rnd.choice(["NPSB", "BEFTN", "RTGS"]),
                            first_seen=rnd.choice([None, "2026-06-01"]), dev=rnd.choice(["D-1", "D-2", "D-3"]),
                            geo=rnd.choice(["Dhaka", "Rajshahi", "Sylhet"]),
                            memo=rnd.choice([..., None, "rent", "investment return", "Prize money", "লটারি জিতেছি"]), dt=dt)
            money_seqs.append(e["seq"])
        elif k < 0.40:
            money_seqs.append(nb.card(a, rnd.choice([20, 60, 99, 100, 101, 6000]), card="CARD-" + a, dt=dt)["seq"])
        elif k < 0.48:
            money_seqs.append(nb.cashout(a, rnd.choice([500, 2000, 9000]), agent=rnd.choice(["AG-1", "AG-2", "AG-3", "AG-4"]), dt=dt)["seq"])
        elif k < 0.52:
            money_seqs.append(nb.bill(a, rnd.choice([300, 1500]), dt=dt)["seq"])
        elif k < 0.58:
            nb.salary(a, rnd.choice([25000, 60000]), dt=dt) if rnd.random() < .5 else nb.remit(a, 30000, dt=dt)
        elif k < 0.70:
            nb.login(a, rnd.random() < 0.6, dev=rnd.choice(["D-1", "D-2", "D-3"]), dt=dt)
        elif k < 0.74:
            nb.sim(a, dt=dt)
        elif k < 0.77:
            nb.reset(a, method=rnd.choice(["SMS_OTP", "CALL_CENTER"]), dt=dt)
        elif k < 0.80:
            nb.devchange(a, "D-1", rnd.choice(["D-7", "D-8"]), dt=dt)
        elif k < 0.84:
            nb.benef(a, rnd.choice(payees), dt=dt)
        elif k < 0.90 and money_seqs:
            nb.verdict(rnd.choice(money_seqs), rnd.choice(["FRAUD", "LEGIT"]), dt=dt)
        elif not updated and nb.seq > n_events // 2:
            nb.update(ruleset("WL-2", rnd.sample(LIB, 8)), dt=dt)
            updated = True
        else:
            continue
        # chaos
        r = rnd.random()
        if r < 0.05 and nb.seq > 3 and nb.plan[-1]["wave"] == "seq" and nb.plan[-2]["wave"] == "seq" \
                and nb.plan[-2]["kind"] == "send" and nb.events[nb.plan[-2]["seq"] - 1]["type"] != "SESSION_START":
            nb.ooo([1, 0])
        elif r < 0.09 and nb.seq > 2:
            nb.dup(nb.events[rnd.randrange(1, nb.seq - 1)], note="random duplicate")
    nb.end()
    return nb


def main():
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nights")
    nights = [n01_ledger(), n02_freeze(), n03_holds(), n04_internal(), n05_confirmed_fraud(), n06_operators(),
              n07_features(), n08_ooo_dup(), n09_lost(), n10_validation(), n11_burst(),
              workload(1, 120, 6, 11), workload(2, 250, 10, 22), workload(3, 400, 15, 33),
              workload(4, 250, 8, 44), workload(5, 600, 20, 55)]
    tot = 0
    for nb in nights:
        n = nb.build(out)
        amb = sum(1 for d in n["deliveries"] if d.get("ambiguous"))
        tot += len(n["deliveries"])
        print(f"{n['night']:34s} deliveries={len(n['deliveries']):4d}  ambiguous={amb}")
    print("total deliveries:", tot)


if __name__ == "__main__":
    main()
