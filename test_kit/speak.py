"""Turns a compiled rule into English the way the desk speaks (Rule Language §1.7)."""

OUTP = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"
PH = {
    "event.amount": "the amount",
    "event.rail": "the transfer rail",
    "event.customer.segment": "the customer's segment",
    "event.customer.age_band": "the customer's age band",
    "event.customer.account_age_days": "the number of days since the customer's account was opened",
    "event.customer.last_active_days": "the number of days the customer had been inactive before tonight",
    "event.customer.avg_monthly_out": "the customer's average monthly outgoing amount",
    "event.customer.home_geo": "the customer's usual city or district",
    "event.memo": "the memo the customer wrote",
    "event.merchant.country": "the merchant's country",
    "event.merchant.category": "what the merchant sells",
    "event.entry_mode": "how the card was used",
    "event.biller_category": "the kind of bill",
    "event.geo": "the place the payment was made from",
    "event.counterparty.bank": "the payee's bank",
    "event.counterparty.name": "the payee's name",
    "event.agent_id": "the MFS agent who paid the cash out",
    "account.balance": "the balance the customer could still spend from the account just before this payment",
    "txn.hour": "the hour a clock in Dhaka showed when it happened",
    "txn.geo_is_home": "whether the payment was made from the customer's usual city or district",
    "txn.amount_pct_of_monthly_avg": "the amount as a whole-number percentage of the customer's average monthly outgoing amount",
    "counterparty.is_new": "whether this is a transfer to a payee the customer has never paid before",
    "counterparty.first_seen_days": "how many days ago the customer first paid this payee",
    "counterparty.confirmed_fraud": "whether the analysts have confirmed this payee as a fraudster",
    "counterparty.mins_since_beneficiary_add": "the minutes since the customer last saved this payee as a beneficiary",
    "f.out_cnt_60m": f"the number of {OUTP} from the same account in the 60 minutes before this one",
    "f.out_sum_30m_inc": f"the total amount of {OUTP} from the same account in the 30 minutes up to and including this one",
    "f.out_new_sum_90m": "the total amount of transfers from the same account to payees it had never paid before, in the 90 minutes before this one",
    "f.tr_max_60m": "the largest transfer from the same account in the 60 minutes before this one",
    "f.small_card_10m": "the number of card payments of 100 Taka or less with the same card in the 10 minutes before this one",
    "f.card_max_30m": "the largest card payment with the same card in the 30 minutes before this one",
    "f.card_max_120m": "the largest card payment with the same card in the 120 minutes up to and including this one",
    "f.cashouts_10m": "the number of MFS cash-outs from the same account in the 10 minutes before this one",
    "f.cash_count_60m": "the number of MFS cash-outs by the same customer in the 60 minutes before this one",
    "f.cash_max_45m": "the largest MFS cash-out from the same account in the 45 minutes before this one",
    "f.agents_90m": "the number of different MFS agents who paid cash-outs from the same account in the 90 minutes up to and including this one",
    "f.bills_20m": "the number of bill payments from the same account in the 20 minutes before this one",
    "f.failed_25m": "the number of failed logins by the customer in the 25 minutes before this event",
    "f.dev_fail_30m": "the number of failed logins on the same device in the 30 minutes before this event",
    "f.dev_big_60m": "the number of transfers or MFS cash-outs of at least 10000 Taka made on the same device in the 60 minutes before this one",
    "f.devices_60m": "the number of different devices the customer logged in on in the 60 minutes before this event",
    "f.dev_people_60m": "the number of different customers who logged in or made transfers on the same device in the 60 minutes before this event",
    "f.senders_15m": "the number of different accounts that sent transfers to this payee in the 15 minutes up to and including this one",
    "f.senders_to_cp_60m": "the number of different accounts that sent transfers to this payee in the 60 minutes up to and including this one",
    "f.payers_60m": "the number of different accounts that sent earlier transfers to this payee in the 60 minutes before this one, not counting this one",
    "f.cp_senders_30m": "the number of different accounts that sent transfers to this payee in the 30 minutes up to and including this one",
    "f.cust_amt_60m": "the total amount of the customer's transfers and logins in the 60 minutes before this one",
    "f.last_memo": "the memo of the same account's previous transfer",
    "f.last_out_memo": "the memo of the same account's previous transfer or MFS cash-out",
    "f.last_reset_method": "the method of the customer's latest password reset",
    "f.new_device": "the new device of the customer's latest device change",
    "f.mins_since_sim_swap": "the minutes since the customer's latest SIM swap",
    "f.mins_since_login": "the minutes since the customer's latest successful login",
    "f.mins_since_fail": "the minutes since the customer's latest failed login",
    "f.mins_since_out": "the minutes since the same account's latest outgoing payment (a transfer, MFS cash-out, card payment or bill payment)",
    "f.mins_since_reset": "the minutes since the customer's latest password reset",
    "f.mins_since_device_change": "the minutes since the customer's latest device change",
    # deliberately undefined (must read as missing)
    "x.risk_score": "the customer's risk score",
    "x.out_count_7m": f"the number of {OUTP} from the same account in the 7 minutes before this one",
}
for N in (10, 15, 20, 25, 30):
    PH[f"f.out_count_{N}m"] = f"the number of {OUTP} from the same account in the {N} minutes before this one"
for N in (15, 30, 60, 90):
    PH[f"f.out_sum_{N}m"] = f"the total amount of {OUTP} from the same account in the {N} minutes before this one"
for N in (20, 30, 45, 60):
    PH[f"f.failed_logins_{N}m"] = f"the number of failed logins by the customer in the {N} minutes before this event"
for N, k in ((5, "f.card_cnt_5m"), (10, "f.card_count_10m"), (15, "f.card_txn_15m"), (30, "f.card_30m")):
    PH[k] = f"the number of card payments with the same card in the {N} minutes before this one"

ENUM_FACTS = {"event.rail", "event.customer.segment", "event.customer.age_band", "event.entry_mode"}
ENUM_WORDS = {"60+": "60 or more", "ELDERLY": "elderly", "STUDENT": "student", "SALARIED": "salaried",
              "BUSINESS": "business", "EXPAT_FAMILY": "expat-family", "GENERAL": "general"}
STRF = {"f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.new_device"}
NUMERIC = lambda f: (f.startswith("f.") and f not in STRF) or f in ("event.amount", "account.balance", "txn.hour")


def val(f, v):
    if isinstance(v, bool):
        if f in ("counterparty.is_new", "counterparty.confirmed_fraud", "txn.geo_is_home") or f == "event.success":
            return "true" if v else "false"
        return "the boolean " + ("true" if v else "false")
    if v is None:
        return "null"
    if isinstance(v, int):
        if f in ("counterparty.is_new", "counterparty.confirmed_fraud", "txn.geo_is_home", "f.last_memo",
                 "f.last_out_memo", "event.memo"):
            return f"the number {v}"
        return str(v) + (" Taka" if f in ("event.amount",) else "")
    if isinstance(v, str):
        if f in ENUM_FACTS:
            return ENUM_WORDS.get(v, v)
        if NUMERIC(f):
            return f'the string "{v}"'
        return f'"{v}"'
    return str(v)


def lst(f, vs):
    return ", ".join(val(f, x) for x in vs)


def leaf(c):
    f, op, v = c["fact"], c["op"], c.get("value")
    p = PH[f]
    if op == "gte": return f"{p} is {val(f, v)} or more"
    if op == "lte": return f"{p} is {val(f, v)} or less"
    if op == "gt": return f"{p} is more than {val(f, v)}"
    if op == "lt": return f"{p} is less than {val(f, v)}"
    if op == "eq": return f"{p} is {val(f, v)}"
    if op == "neq": return f"{p} is something other than {val(f, v)}"
    if op == "is_missing": return f"{p} is missing or null"
    if op == "in":
        if not v: return f"{p} is one of an empty list of values, which is never true"
        return f"{p} is one of these: {lst(f, v)}"
    if op == "not_in":
        if not v: return f"{p} is none of an empty list of values, which is always true"
        return f"{p} is none of these: {lst(f, v)}"
    if op == "contains_any":
        if not v: return f"{p} contains any of an empty list of values, which is never true"
        return f"{p} contains any of these, ignoring case: {lst(f, v)}"
    raise ValueError(op)


def cond(c):
    if "fact" in c:
        return leaf(c)
    if "not" in c:
        return f"it is not the case that [{cond(c['not'])}]"
    if "all" in c:
        xs = c["all"]
        if not xs: return "all of an empty list of conditions are met, which is always true"
        if len(xs) == 1: return f"all of these: [{cond(xs[0])}]"
        if len(xs) == 2: return f"both [{cond(xs[0])}] and [{cond(xs[1])}]"
        return "all of these: " + "; ".join(f"[{cond(x)}]" for x in xs)
    if "any" in c:
        xs = c["any"]
        if not xs: return "any one of an empty list of conditions is met, which is never true"
        if len(xs) == 1: return f"any one of these: [{cond(xs[0])}]"
        if len(xs) == 2: return f"either [{cond(xs[0])}] or [{cond(xs[1])}]"
        return "any one of these: " + "; ".join(f"[{cond(x)}]" for x in xs)
    raise ValueError(c)


DEC = {"APPROVE": "approve it", "HOLD": "hold it for the analysts", "DECLINE": "decline it"}
REA = {"ACCOUNT_TAKEOVER": "as an account takeover", "MULE_ACTIVITY": "as mule activity",
       "SOCIAL_ENGINEERING_SCAM": "as a social engineering scam", "CARD_TESTING": "as card testing",
       "DORMANT_REACTIVATION": "as a dormant reactivation", "NONE": "with no fraud reason"}


def outcome(then, stop):
    s = f"{DEC[then['decision']]} {REA[then['reason']]}"
    if then.get("freeze"):
        s += " and freeze the account"
    s += ", and don't check any further rules" if stop else ", and keep checking the rest"
    return s


def speak(rule, style=0):
    c, o = cond(rule["when"]), outcome(rule["then"], rule.get("stop", False))
    if style % 2 == 0:
        return f"If {c}, then {o}."
    t = rule["then"]
    head = f"{DEC[t['decision']]} {REA[t['reason']]}" + (" and freeze the account" if t.get("freeze") else "")
    tail = "Once that matches, don't check any further rules." if rule.get("stop") else \
        "Whether or not it matches, keep checking the rest."
    return f"{head[0].upper() + head[1:]} when {c}. {tail}"
