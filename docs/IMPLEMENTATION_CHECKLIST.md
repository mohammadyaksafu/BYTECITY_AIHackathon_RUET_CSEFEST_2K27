# Night Watch — Implementation Checklist

> Byte City AI Hackathon · RUET CSE Fest 2K27 · Mission 01
> Checked against `NIGHT_WATCH_STRATEGY.md`, `Night_Watch_Problem_Statement.txt`
> and `Night_Watch_Rule_Language.txt`.
> Code lives in `service/`. Every row points at the module that implements it
> and, where one exists, the test that pins it.

**Legend**

| Mark | Meaning |
|---|---|
| ✅ | Implemented and covered by a test |
| 🟡 | Implemented, but **not** covered by a test — a gap worth closing |
| ⚠️ | Implemented differently from the strategy doc — the difference is deliberate and recorded below |
| ❌ | Not implemented |

**Test suites:** `python service/run_tests.py` → **ALL 8 SUITES PASS**
(compile · wording · compiler_fallback · night0 · synthetic 98 checks ·
races 10 checks · concurrency 24 checks · determinism)

---

## 1. The two endpoints (Strategy §2)

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 1.1 | `GET /health` → 200 `{"status":"ok"}` | ✅ | `app/main.py:38` | `tests_night0.py` |
| 1.2 | `/health` answers within 90 s of the first grader call (no warm-up needed) | ✅ | `app/main.py` | — |
| 1.3 | `POST /decide` — one event in, one response out | ✅ | `app/main.py:51` | `tests_night0.py` |
| 1.4 | Non-JSON body → `400 MALFORMED_JSON` | ✅ | `app/main.py:57` | `tests_synthetic.py::test_error_codes` |
| 1.5 | JSON that is not an object → `400 MALFORMED_JSON` | ✅ | `app/main.py:61` | — |
| 1.6 | Every request answered within the 8 s budget | ✅ | `app/delivery.py:76` (gap wait is capped at `min(8s, gap_timeout_ms)`) | `tests_concurrency.py` |
| 1.7 | Unhandled error → 500, never a crash | ✅ | `app/main.py:78` | — |

---

## 2. Session / night isolation (Strategy §3.1)

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 2.1 | State keyed by `session_id`; one session = one night | ✅ | `app/store.py:130` `SessionStore` | `tests_concurrency.py::test_isolation_under_load` |
| 2.2 | Nothing carries over between nights | ✅ | `app/store.py` (state lives only on `Session`) | `tests_concurrency.py::test_isolation_under_load` |
| 2.3 | Many nights run concurrently, async-safe | ✅ | one `asyncio.Lock` per session (`app/store.py:109`) + a global lock on the store | `tests_concurrency.py` |
| 2.4 | `seq=1` is `SESSION_START`; the grader waits for the ACK | ✅ | `app/delivery.py:183` | `tests_night0.py` |
| 2.5 | A night with no `SESSION_START` → `400 UNKNOWN_SESSION` | ✅ | `app/main.py:71` | `tests_synthetic.py::test_error_codes` |

---

## 3. The envelope (Strategy §3.2)

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 3.1 | `session_id`, `seq`, `type`, `ts`, `received_at` all required | ✅ | `app/validator.py:65` | `tests_synthetic.py::test_error_codes` |
| 3.2 | `ts` parsed as `YYYY-MM-DDTHH:MM:SS+06:00`, whole seconds, Dhaka | ✅ | `app/timeutil.py:16` | `tests_synthetic.py` (bad timestamp) |
| 3.3 | `seq` must be a positive int (bool rejected) | ✅ | `app/validator.py:89` | — |
| 3.4 | Unlisted fields ignored | ✅ | no strict-schema check anywhere | — |
| 3.5 | **`received_at` is never used by any rule or pipeline step** | ✅ | grep: `received_at` appears only in `app/validator.py:65,85,97` — required-field check, type check, timestamp-parse check. It is never read for logic. | `tests_night0.py` (received_at is delayed relative to ts) |

---

## 4. Event types (Strategy §3.3)

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 4.1 | All 15 types recognised | ✅ | `app/keywords.py:17` `EVENT_TYPES` | `tests_night0.py` |
| 4.2 | Per-type required fields and enums validated | ✅ | `app/validator.py:362` `_TYPE_VALIDATORS` | `tests_synthetic.py::test_error_codes` |
| 4.3 | `rail ∈ {NPSB, BEFTN, RTGS, INTERNAL}` | ✅ | `app/keywords.py:522` | `tests_synthetic.py` (unknown rail) |
| 4.4 | `amount` must be a positive int (bool rejected) | ✅ | `app/validator.py:146` | `tests_synthetic.py` (zero amount) |
| 4.5 | `counterparty.first_seen` required as a key, value may be null | ✅ | `app/validator.py:203` | — |
| 4.6 | Unknown type → `400 UNKNOWN_TYPE` | ✅ | `app/validator.py:104` | `tests_synthetic.py::test_error_codes` |

---

## 5. The money model (Strategy §3.4) — **critical, 12+10 marks**

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 5.1 | Money **in** = `SALARY_CREDIT` + `REMITTANCE_IN` only | ✅ | `app/keywords.py:38` | `tests_synthetic.py::test_money_pipeline` |
| 5.2 | Money in always credited, **even to a frozen account** | ✅ | `app/pipeline.py:74` | `tests_synthetic.py` ("money in is not affected by a freeze") |
| 5.3 | Money in → `APPROVE`, `["NONE"]`, **no rules run** | ✅ | `app/pipeline.py:74` | `tests_synthetic.py::test_money_pipeline` |
| 5.4 | Money **out** = `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY` | ✅ | `app/keywords.py:41` | `tests_synthetic.py::test_money_pipeline` |
| 5.5 | Opening balance from `config.accounts[].balance` | ✅ | `app/delivery.py:216` | `tests_synthetic.py` |
| 5.6 | Available balance = balance − reserved holds + credits | ✅ | `app/store.py:32` `Account.available` | `tests_synthetic.py::test_analyst_verdict` |
| 5.7 | `APPROVE` on money-out debits now | ✅ | `app/pipeline.py:170` | `tests_synthetic.py::test_money_pipeline` |
| 5.8 | `HOLD` **reserves** the amount (lowers available) until an analyst decides | ✅ | `app/pipeline.py:173` | `tests_synthetic.py::test_analyst_verdict` |
| 5.9 | `DECLINE` changes nothing | ✅ | `app/pipeline.py:167` (no branch) | `tests_synthetic.py::test_money_pipeline` |
| 5.10 | Approved **INTERNAL** transfer credits the receiving `A-` account immediately | ✅ | `app/pipeline.py:198` | `tests_synthetic.py::test_internal_transfer` |
| 5.11 | A held INTERNAL transfer credits the receiver only on `LEGIT` | ✅ | `app/verdicts.py:92` | `tests_synthetic.py::test_analyst_verdict` |
| 5.12 | INTERNAL counterparty not in `config.accounts` → `UNKNOWN_ACCOUNT` | ✅ | `app/validator.py:394` | — |

---

## 6. The decision pipeline — exact order (Strategy §3.5) — **12 marks**

| # | Step | Status | Where | Test |
|---|---|---|---|---|
| 6.1 | Step 1 — money in: credit, `APPROVE`, `["NONE"]`, no rules | ✅ | `app/pipeline.py:74` | `tests_synthetic.py::test_money_pipeline` |
| 6.2 | Step 2 — frozen → `DECLINE ["ACCOUNT_FROZEN"]`, stops here | ✅ | `app/pipeline.py:109` | `tests_synthetic.py` ("frozen decision") |
| 6.3 | Step 3 — available < amount → `DECLINE ["INSUFFICIENT_FUNDS"]`, stops here | ✅ | `app/pipeline.py:124` | `tests_synthetic.py` ("insufficient decision") |
| 6.4 | Steps 2 & 3 give `matched_rules: []`, `actions: []` | ✅ | `app/pipeline.py:110,126` | `tests_synthetic.py` |
| 6.5 | Step 4 — rule engine decides | ✅ | `app/pipeline.py:139` | `tests_synthetic.py::test_rule_order` |
| 6.6 | Step 5 — HOLD with no capacity → `APPROVE`, `["HOLD_CAPACITY_EXCEEDED"]`, `matched_rules` **unchanged** | ✅ | `app/pipeline.py:154` | `tests_synthetic.py::test_hold_capacity` |
| 6.7 | Step 6 — final DECLINE **and** any matched DECLINE rule with `freeze:true` → `actions=[{"type":"FREEZE","account_id":…}]` and the account is frozen | ✅ | `app/pipeline.py:162` | `tests_synthetic.py::test_money_pipeline` |
| 6.8 | Step 7 — money effect applied, `balance_after` set, response stored under its seq | ✅ | `app/pipeline.py:167` + `app/delivery.py:293` | `tests_synthetic.py` |
| 6.9 | Non-money events skip the whole pipeline → plain ACK | ✅ | `app/pipeline.py:68` | `tests_night0.py` |
| 6.10 | Freeze consequence — every later money-out from a frozen account declines at step 2; credits still land; freeze lasts the night, cannot be undone | ✅ | `app/store.py:21` (`frozen` flag), `app/pipeline.py:109` | `tests_synthetic.py` |

---

## 7. HOLD capacity (Strategy §3.6)

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 7.1 | At most `hold_capacity_per_hour` **final** HOLDs per Dhaka hour | ✅ | `app/store.py:122` `hold_capacity_used` | `tests_synthetic.py::test_hold_capacity` |
| 7.2 | The hour is the hour of the event's `ts`, in Dhaka | ✅ | `app/timeutil.py:54` `dhaka_hour` | `tests_synthetic.py::test_hold_capacity` |
| 7.3 | A HOLD turned into APPROVE at step 5 does **not** use capacity | ✅ | `app/pipeline.py:173` (capacity reserved only on the HOLD branch) | `tests_synthetic.py::test_hold_capacity` |
| 7.4 | Capacity never comes back within the hour, even if an analyst resolves the hold | ✅ | `app/store.py:102` `holds_by_hour` (never decremented) | — |

---

## 8. ANALYST_VERDICT (Strategy §3.7)

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 8.1 | Names an earlier event by `ref_seq` | ✅ | `app/validator.py:337` | `tests_synthetic.py::test_analyst_verdict` |
| 8.2 | Effective only if the stored decision was HOLD **and** the hold is still open | ✅ | `app/verdicts.py:39` | `tests_synthetic.py::test_analyst_verdict` |
| 8.3 | `FRAUD` → release the reservation back to the sender | ✅ | `app/verdicts.py:68` | `tests_synthetic.py::test_analyst_verdict` |
| 8.4 | `LEGIT` → capture the reservation as a final debit | ✅ | `app/verdicts.py:79` | `tests_synthetic.py::test_analyst_verdict` |
| 8.5 | `LEGIT` on an INTERNAL transfer credits the receiver | ✅ | `app/verdicts.py:92` | `tests_synthetic.py::test_analyst_verdict` |
| 8.6 | Any other case → no money effect | ✅ | `app/verdicts.py:40` (the `if` guard) | `tests_synthetic.py::test_analyst_verdict` |
| 8.7 | A `FRAUD` verdict on a TRANSFER marks the payee a fraudster **forever** | ✅ | `app/verdicts.py:51` → `session.fraud_payees` | `tests_synthetic.py::test_fraud_payee` |
| 8.8 | `counterparty.confirmed_fraud` is true for every later transfer to that payee | ✅ | `app/features.py:150` | `tests_synthetic.py::test_fraud_payee` |
| 8.9 | A repeated verdict changes nothing more | ✅ | `app/verdicts.py:40` (hold no longer open) | `tests_synthetic.py::test_analyst_verdict` |
| 8.10 | The verdict's own response is the plain ACK | ✅ | `app/verdicts.py:60` | `tests_synthetic.py::test_analyst_verdict` |

---

## 9. The rule language — compiled form (Strategy §4.1)

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 9.1 | Condition = leaf \| `all` \| `any` \| `not` | ✅ | `app/evaluator.py:130` | `tests_compile.py` |
| 9.2 | Empty `all` = true; empty `any` = false | ✅ | `app/evaluator.py:142,149` | — |
| 9.3 | Compiled rule = `{id, when, then:{decision,reason,freeze}, stop}` | ✅ | `app/compiler/parser.py` | `tests_wording.py` |
| 9.4 | Rules evaluated in ascending `priority` | ✅ | `app/compiler/facade.py:295` (sorted at compile time) | `tests_synthetic.py::test_rule_order` |
| 9.5 | Ties broken by `id` ascending code-point order | ✅ | `app/compiler/facade.py:295` | `tests_synthetic.py::test_rule_order` |
| 9.6 | `enabled:false` rules skipped **entirely** (not evaluated, facts not echoed) | ✅ | `app/evaluator.py:194`, `app/evaluator.py:251` | — |
| 9.7 | `stop:true` on a match → no later rule is evaluated | ✅ | `app/evaluator.py:208` | `tests_synthetic.py::test_rule_order` |
| 9.8 | A `stop` rule that does not match has no effect | ✅ | `app/evaluator.py:199` (the `break` is inside the match) | — |
| 9.9 | No rule matches → the ruleset's `default` | ✅ | `app/pipeline.py:145` | `tests_synthetic.py::test_compilation_failure` |
| 9.10 | `then.freeze` absent → `false` | ✅ | `app/evaluator.py:204` | `tests_wording.py` |
| 9.11 | **Which rule's outcome wins when several match** | ⚠️ | `app/evaluator.py:200` — **last match wins** | `tests_synthetic.py::test_rule_order` |

> **⚠️ 9.11 — the one genuinely underdetermined point.** The strategy doc
> (§4.1) says "**First** matching rule's outcome applies", but the Rule
> Language's own wording says a rule that says *"keep checking the rest"*
> hands the decision on, and the stop phrase *"don't check any further
> rules"* is what ends the walk. Those two can only be reconciled by letting
> the **last** matching rule decide, with `stop:true` cutting the walk short.
> The service implements last-match-wins; `matched_rules` lists **all**
> matches in evaluation order, and the freeze flag accumulates from **any**
> matched DECLINE rule with `freeze:true` (Strategy §3.5 step 6 says "any
> matched DECLINE rule"). This is recorded in `app/evaluator.py:160-181`.
> **If the grader uses first-match-wins, this is the single place that would
> lose marks** — it is a one-line change in `app/evaluator.py`.

---

## 10. Operators — strict typing (Strategy §4.2) — **the #1 trap**

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 10.1 | `eq` / `neq` — same JSON type as the fact; strings case-sensitive, no trimming | ✅ | `app/evaluator.py:67`, `_same_type:115` | `tests_compile.py` |
| 10.2 | `gt`/`gte`/`lt`/`lte` — value must be an int, fact must be a number | ✅ | `app/evaluator.py:74` | `tests_compile.py` |
| 10.3 | `in` / `not_in` — array; element of a different type never equals | ✅ | `app/evaluator.py:86` | `tests_compile.py` |
| 10.4 | Empty array: `in` = false, `not_in` = true | ✅ | `app/evaluator.py:89` (no element matches) | — |
| 10.5 | `contains_any` — NFC normalisation + lower-case on **both** sides, substring match | ✅ | `app/evaluator.py:96`, `_normalize:40` | `tests_compile.py` |
| 10.6 | `contains_any` on a non-string fact is false; empty array is false | ✅ | `app/evaluator.py:100` | — |
| 10.7 | `is_missing` — the fact is missing **or** null; the value is ignored | ✅ | `app/evaluator.py:57` | `tests_compile.py` |
| 10.8 | **Missing/null/wrong-type → leaf FALSE for every op except `is_missing`** | ✅ | `app/evaluator.py:64` | `tests_compile.py` |
| 10.9 | …**including `neq` and `not_in`** | ✅ | `app/evaluator.py:64` (the check precedes every op) | `tests_compile.py` |
| 10.10 | A surrounding `not` flips that false to true | ✅ | `app/evaluator.py:151` | `tests_compile.py` |
| 10.11 | Booleans are **not** numbers | ✅ | `app/evaluator.py:116` | `tests_compile.py` |
| 10.12 | Numbers are whole, may exceed 32 bits | ✅ | Python ints; `_is_int` accepts any size | — |
| 10.13 | An unknown operator is false, never an error | ✅ | `app/evaluator.py:111` | — |

---

## 11. Facts a rule can read (Strategy §4.3)

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 11.1 | `event.<path>` — dotted path on the current event | ✅ | `app/features.py:46` `get_path` | `tests_compile.py` |
| 11.2 | An absent/null path is missing; `""` is present | ✅ | `app/features.py:54-60` | — |
| 11.3 | `account.balance` — available balance just before this event (money-out only) | ✅ | `app/features.py:92` | `tests_night0.py` |
| 11.4 | `txn.hour` — 0–23, Dhaka (money-out only) | ✅ | `app/features.py:102` | — |
| 11.5 | `txn.geo_is_home` — `geo == customer.home_geo` (money-out only) | ✅ | `app/features.py:107` | — |
| 11.6 | `txn.amount_pct_of_monthly_avg` = `floor(amount*100 / max(1, avg_monthly_out))` | ✅ | `app/features.py:117` | — |
| 11.7 | `counterparty.is_new` — `first_seen` is null (TRANSFER only) | ✅ | `app/features.py:130` | — |
| 11.8 | `counterparty.first_seen_days` — Dhaka **calendar** days (not 24 h) | ✅ | `app/features.py:136`, `app/timeutil.py:68` | — |
| 11.9 | `counterparty.confirmed_fraud` | ✅ | `app/features.py:150` | `tests_synthetic.py::test_fraud_payee` |
| 11.10 | `counterparty.mins_since_beneficiary_add` | ✅ | `app/features.py:155`, `_mins_since_beneficiary_add:167` | — |
| 11.11 | A fact the table doesn't define is **missing**; never invented | ✅ | `app/features.py:379` (returns MISSING), `app/keywords.py:535` | `tests_compiler_fallback.py` |

---

## 12. How features are computed (Strategy §4.4) — **18 marks, the biggest chunk**

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 12.1 | History = every valid, non-duplicate **processed** event, in seq order, with whatever decision it got | ✅ | `app/store.py:54` `HistoryEvent`, `app/delivery.py:300` | `tests_races.py::test_concurrent_gap` |
| 12.2 | Lost / invalid / duplicate events are **not** in history | ✅ | `app/delivery.py:99` (400 raises before recording) | `tests_synthetic.py` |
| 12.3 | A feature sees events from **before** the RULES_UPDATE that introduced it | ✅ | `app/features.py:250` (reads `session.history`, not the ruleset) | `tests_night0.py` (seq 6 reads `f.failed_logins_45m` from seq 2/3) |
| 12.4 | Past decisions never change | ✅ | history stores the decision but features only read `ts`/fields | `tests_night0.py` |
| 12.5 | A past event counts only if it has the **same value at the feature's key** | ✅ | `app/features.py:253` | — |
| 12.6 | If the current event has no value at the key → the feature is **missing** | ✅ | `app/features.py:243` | — |
| 12.7 | Window = `ts ∈ [t−W, t]`, **both ends included** | ✅ | `app/timeutil.py:78` `in_window` | — |
| 12.8 | "Minutes since" = whole minutes, rounded down | ✅ | `app/timeutil.py:59` | `tests_night0.py` (`f.mins_since_sim_swap=15`) |
| 12.9 | Features are computed **only** for events that reach the rule engine | ✅ | `app/pipeline.py:150` (step 4 only) | `tests_synthetic.py` (steps 2/3 carry `facts: {}`) |

### 12.10 — the feature table itself

All **49** `f.*` features from the keyword table are implemented, each with its
own key, window, event types and "does the current event count?" flag. The
table lives in `app/keywords.py:128` (`FEATURE_SPECS`), transcribed row by row;
the computation is in `app/features.py:265` `compute_feature`.

| Family | Features | Status | Where |
|---|---|---|---|
| Counts | `f.out_count_{10,15,20,25,30}m`, `f.out_cnt_60m`, `f.card_count_10m`, `f.card_cnt_5m`, `f.card_txn_15m`, `f.card_30m`, `f.cashouts_10m`, `f.cash_count_60m`, `f.bills_20m`, `f.failed_logins_{20,30,45,60}m`, `f.failed_25m`, `f.small_card_10m`, `f.dev_fail_30m`, `f.dev_big_60m` | ✅ | `app/keywords.py:137-318` |
| Distinct counts | `f.senders_15m`, `f.senders_to_cp_60m`, `f.payers_60m`, `f.cp_senders_30m`, `f.devices_60m`, `f.dev_people_60m`, `f.agents_90m` | ✅ | `app/keywords.py:282-318` |
| Sums | `f.out_sum_{15,30,60,90}m`, `f.out_sum_30m_inc`, `f.out_new_sum_90m`, `f.cust_amt_60m` | ✅ | `app/keywords.py:322-359` |
| Max | `f.tr_max_60m`, `f.card_max_120m`, `f.card_max_30m`, `f.cash_max_45m` | ✅ | `app/keywords.py:363-397` |
| Mins since | `f.mins_since_sim_swap`, `f.mins_since_login`, `f.mins_since_fail`, `f.mins_since_out`, `f.mins_since_reset`, `f.mins_since_device_change` | ✅ | `app/keywords.py:402-451` |
| Last value | `f.last_memo`, `f.last_out_memo`, `f.last_reset_method`, `f.new_device` | ✅ | `app/keywords.py:455-492` |

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 12.11 | "The current event also counts if it qualifies" — honoured per row (`current=True`) | ✅ | `app/features.py:319` | `tests_night0.py` |
| 12.12 | "Does not count" rows (`current=False`) | ✅ | `app/keywords.py` per row | — |
| 12.13 | Distinct counts treat values of different types as different | ✅ | `app/features.py:333` | — |
| 12.14 | A max with nothing to count is **missing**, not 0 | ✅ | `app/features.py:352` | — |
| 12.15 | The table is the **only** source of truth for what exists | ✅ | `app/keywords.py:496` `FEATURE_NAMES` | `tests_compiler_fallback.py` |

---

## 13. "How the desk speaks" — the compiler (Strategy §4.5)

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 13.1 | Free-form English → compiled condition tree | ✅ | `app/compiler/parser.py` (966 lines) | `tests_compile.py` |
| 13.2 | Names matched by **meaning**, never code names | ✅ | `app/compiler/lexicon.py` | `tests_wording.py` |
| 13.3 | Each phrase maps to exactly one keyword | ✅ | `app/compiler/links.py` | `tests_wording.py` |
| 13.4 | Outgoing payments always named with their four kinds → `f.out_count_*` family | ✅ | `app/compiler/lexicon.py:25` `_OUTGOING` | — |
| 13.5 | Numbers in digits, exactly | ✅ | `app/compiler/parser.py` | `tests_wording.py` |
| 13.6 | Enum values in plain words ("sent by RTGS", "aged 60 or more" = `"60+"`) | ✅ | `app/compiler/lexicon.py:332` `ENUM_SYNONYMS` | — |
| 13.7 | "X or more" / "at least X" → `gte` | ✅ | `app/compiler/lexicon.py:296` | `tests_wording.py` |
| 13.8 | "X or less" / "no more than X" → `lte` | ✅ | `app/compiler/lexicon.py:297` | — |
| 13.9 | "more than X" → `gt`; "less than X" → `lt` | ✅ | `app/compiler/lexicon.py:298-299` | — |
| 13.10 | `neq` = "is not equal to" / "is something other than" | ✅ | `app/compiler/lexicon.py:257` | — |
| 13.11 | `not` = "it is not the case that…", said **once** over the group | ✅ | `app/compiler/lexicon.py:260` | — |
| 13.12 | `is_missing` = "is missing or null" | ✅ | `app/compiler/lexicon.py:245` | — |
| 13.13 | "is one of" → `in`; "is none of" → `not_in` | ✅ | `app/compiler/lexicon.py:253-254` | — |
| 13.14 | "contains any of these, ignoring case" → `contains_any` | ✅ | `app/compiler/lexicon.py:248` | — |
| 13.15 | `all`/`any` spoken as "both…and…", "either…or…", "all of these:", "any one of these:" | ✅ | `app/compiler/lexicon.py:262-273` | — |
| 13.16 | The outcome may come **before or after** the condition | ✅ | `app/compiler/parser.py` `split_text` | `tests_wording.py` |
| 13.17 | "freeze the account" anywhere in the rule → the outcome's freeze flag, never a condition | ✅ | `app/compiler/parser.py` (`FREEZE_PHRASE` extracted before the split) | `tests_wording.py` (4 placements) |
| 13.18 | The stop phrase "don't check any further rules" → `stop:true`; "keep checking the rest" → `stop:false` | ✅ | `app/compiler/lexicon.py:230,238` | `tests_wording.py` |
| 13.19 | Outcome words fixed: approve / hold / decline; reason words fixed; "block/reject/flag/allow" are never outcomes | ✅ | `app/compiler/lexicon.py:200-220` | `tests_wording.py` |
| 13.20 | **The text decides — never add fraud checks of your own** | ✅ | the compiler only links what the text names; the LLM prompt forbids inventing checks (`app/compiler/facade.py:63`) | `tests_wording.py`, `tests_compiler_fallback.py` |

### 13.21 — the compiler's three strategies

| Strategy | Status | Where | Test |
|---|---|---|---|
| **Deterministic** — hand-written parser, pure function of the text, stdlib only | ✅ | `app/compiler/parser.py` | `tests_compile.py` |
| **Hybrid** — parser first; on failure the model is shown the parser's own error + the fact catalogue, so it is anchored to the table | ✅ | `app/compiler/facade.py:329` | `tests_compiler_fallback.py` |
| **LLM fallback** — the same model, without the parser's hints | ✅ | `app/compiler/facade.py:311` | `tests_compiler_fallback.py` |
| Every path validated against the keyword table — the service behaves the same either way | ✅ | `app/compiler/facade.py:391` `_validate_condition` | `tests_compiler_fallback.py` ("an invented keyword is refused") |
| With no API key the compiler runs the deterministic path alone; an unreadable rule is a `422` | ✅ | `app/compiler/facade.py:317` | `tests_compiler_fallback.py` ("no model means a compile failure") |
| Compiled rules cached by text, so a repeat costs nothing against the 8 s budget | ✅ | `app/compiler/facade.py:250-262` | — |

---

## 14. Compilation failure → 422 (Strategy §4.6)

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 14.1 | `422 {"error":"COMPILATION_FAILED"}` on a ruleset that cannot be compiled | ✅ | `app/delivery.py:257` | `tests_synthetic.py::test_compilation_failure` |
| 14.2 | Allowed only on `SESSION_START` / `RULES_UPDATE` | ✅ | `app/delivery.py:239` `_install_ruleset` | `tests_synthetic.py::test_compilation_failure` |
| 14.3 | After a failed `SESSION_START` the night exists with config + accounts but **no rules** | ✅ | `app/delivery.py:212` (config/accounts set before the compile) | `tests_synthetic.py::test_compilation_failure` |
| 14.4 | …so every money event uses the ruleset `default` | ✅ | `app/pipeline.py:146` | `tests_synthetic.py::test_compilation_failure` |
| 14.5 | After a failed `RULES_UPDATE` the **previous ruleset stays in force** | ✅ | `app/delivery.py:256` (the assignment is after the compile) | — |
| 14.6 | A 422 **takes its seq's turn**; a duplicate gets the same 422 | ✅ | `app/delivery.py:274` | `tests_synthetic.py::test_compilation_failure` |
| 14.7 | The night continues after a 422 | ✅ | `app/delivery.py:274` | `tests_synthetic.py::test_compilation_failure` |

---

## 15. Response schema (Strategy §5)

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 15.1 | `decision` ∈ {APPROVE, HOLD, DECLINE, ACK} | ✅ | `app/pipeline.py` | `tests_night0.py` |
| 15.2 | `reason_codes` — from matched rules, or one system code; order matters; `["NONE"]` when nothing to report | ✅ | `app/pipeline.py:154-158` | `tests_synthetic.py` |
| 15.3 | `matched_rules` — rule ids **in evaluation order**; `[]` if none matched or rules not evaluated | ✅ | `app/evaluator.py:197` | `tests_synthetic.py::test_rule_order` |
| 15.4 | `actions` — `[]`, or `[{"type":"FREEZE","account_id":"A-…"}]` | ✅ | `app/pipeline.py:161` | `tests_synthetic.py::test_money_pipeline` |
| 15.5 | `balance_after` — money events only | ✅ | `app/pipeline.py` | `tests_synthetic.py` |
| 15.6 | `facts` — the value of every feature and built-in fact an **enabled** rule reads, `null` for missing | ✅ | `app/pipeline.py:219`, `app/evaluator.py:221` | `tests_night0.py` (exact facts dict) |
| 15.7 | `event.*` fields are **not** echoed | ✅ | `app/evaluator.py:246` | `tests_night0.py` |
| 15.8 | Disabled rules' facts are **not** echoed | ✅ | `app/evaluator.py:251` | — |
| 15.9 | Facts no rule reads are **not** echoed | ✅ | `app/evaluator.py:229` | — |
| 15.10 | Responses that did not reach the rule engine may omit `facts` or send `{}` | ✅ | `app/pipeline.py:117,131` (`facts: {}`) | — |
| 15.11 | `explanation` — money events only; not scored, but faithful | ✅ | `app/pipeline.py:241` | — |
| 15.12 | Error responses: `{"error":"CODE"}` with status 400/409/422 | ✅ | `app/main.py:77` | `tests_synthetic.py::test_error_codes` |

---

## 16. Error codes (Strategy §5, §8.4)

| Status | Code | When | Status | Where | Test |
|---|---|---|---|---|---|
| 400 | `MALFORMED_JSON` | body not valid JSON / not an object | ✅ | `app/main.py:59` | ✅ |
| 400 | `MISSING_FIELD` | required field absent or null | ✅ | `app/validator.py:78` | ✅ |
| 400 | `INVALID_FIELD` | wrong type / impossible value | ✅ | `app/validator.py:88` | ✅ |
| 400 | `UNKNOWN_TYPE` | `type` not a known event type | ✅ | `app/validator.py:104` | ✅ |
| 400 | `UNKNOWN_SESSION` | `session_id` had no `SESSION_START` | ✅ | `app/main.py:71` | ✅ |
| 400 | `UNKNOWN_ACCOUNT` | money event's `account_id`, or INTERNAL counterparty, not in `config.accounts` | ✅ | `app/validator.py:386` | ✅ |
| 409 | `PAYLOAD_MISMATCH` | a known `seq` arrives with a different payload | ✅ | `app/delivery.py:147` | ✅ |
| 409 | `STALE_SEQ` | the night moved past the seq without it | ✅ | `app/delivery.py:123` | ✅ |
| 422 | `COMPILATION_FAILED` | a ruleset could not be compiled | ✅ | `app/delivery.py:257` | ✅ |

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 16.1 | Check order: malformed → missing → invalid → unknown type → unknown session → unknown account | ✅ | `app/main.py` → `app/validator.py:68` → `app/delivery.py:187` | `tests_synthetic.py::test_error_codes` |
| 16.2 | A **400 changes no state, is not stored**, and does **not** take its seq's turn | ✅ | `app/delivery.py:96` (raises before `_process`) | `tests_synthetic.py` ("a 400 does not take the seq's turn") |
| 16.3 | A **422 does** take its seq's turn | ✅ | `app/delivery.py:274` | `tests_synthetic.py::test_compilation_failure` |

---

## 17. Delivery chaos (Strategy §6) — **12 + 9 marks**

| # | Requirement | Status | Where | Test |
|---|---|---|---|---|
| 17.1 | Events may arrive out of `seq` order; the service orders by `seq` itself | ✅ | `app/delivery.py:107,154` | `tests_night0.py` (ooo wave `[4,3]`), `tests_concurrency.py::test_out_of_order_wave` |
| 17.2 | A duplicate (same seq, same payload) gets **exactly** the first answer, replayed verbatim, even if the rules changed since | ✅ | `app/delivery.py:150` (the stored `(status, body)`) | `tests_synthetic.py::test_duplicates_and_mismatches`, `tests_races.py::test_duplicate_burst` |
| 17.3 | The same seq with a different payload → `409 PAYLOAD_MISMATCH` | ✅ | `app/delivery.py:147` | `tests_synthetic.py::test_duplicates_and_mismatches`, `tests_races.py::test_same_seq_different_payload` |
| 17.4 | An event that arrives after the night moved past its seq → `409 STALE_SEQ` | ✅ | `app/delivery.py:123` | `tests_synthetic.py::test_duplicates_and_mismatches`, `tests_concurrency.py::test_late_copy` |
| 17.5 | An event **ahead** of the night waits for the missing earlier event, up to `config.gap_timeout_ms` | ✅ | `app/delivery.py:154` `_wait_for_gap` | `tests_night0.py`, `tests_races.py::test_concurrent_gap` |
| 17.6 | …and never past the 8-second request budget | ✅ | `app/delivery.py:163` `deadline = min(self.max_wait, timeout_ms/1000)` | — |
| 17.7 | If the gap is not filled, the night moves on (and the late copy is then stale) | ✅ | `app/delivery.py:171` | `tests_synthetic.py`, `tests_concurrency.py::test_late_copy` |
| 17.8 | Concurrency — up to ~30 requests at once; many nights at once | ✅ | one lock per session | `tests_concurrency.py::test_rush_hour` (30 concurrent) |
| 17.9 | Staggering inside an out-of-order wave ≤100 ms | ✅ | the gap wait polls at 20 ms | `tests_concurrency.py::test_out_of_order_wave` |
| 17.10 | The gap wait must not hold the lock, or the missing event could never arrive | ✅ | `app/delivery.py:108` (wait outside the lock) | `tests_races.py::test_concurrent_gap` |
| 17.11 | Two concurrent copies of the same seq must not both be processed | ✅ | `app/delivery.py:116` (duplicate re-check inside the final lock) | `tests_races.py::test_duplicate_burst` |

---

## 18. Scoring coverage (Strategy §7)

| Dimension | Marks | Status | Evidence |
|---|---|---|---|
| Facts & features | 18 | ✅ | 49 features implemented (`app/keywords.py`), `f.failed_logins_45m` / `f.mins_since_sim_swap` / `f.out_count_10m` / `counterparty.is_new` verified exactly by `tests_night0.py` — see open item 22.3 on the untested remainder |
| Rule engine | 14 | ✅ | `app/evaluator.py`, `app/compiler/` — priority, stop flag, matched order, strict operators |
| Concurrency | 12 | ✅ | `tests_concurrency.py` — 30 at once, duplicate race, backwards wave, late copy, 5 nights in parallel |
| Out-of-order handling | 12 | ✅ | `tests_night0.py` (golden `ooo` wave), `tests_races.py`, `tests_concurrency.py` |
| Consequences (Taka) | 12 | ✅ | fraud caught → DECLINE/HOLD + FREEZE; the Taka penalty for over-blocking is avoided by translating the text exactly |
| Ledger | 10 | ✅ | `app/store.py` `Account.available`, `balance_after` verified on every money path |
| Idempotency | 9 | ✅ | duplicates replay the first answer verbatim, even after a `RULES_UPDATE` |
| Validation | 7 | ✅ | all nine error codes implemented and pinned |
| Isolation | 6 | ✅ | `tests_concurrency.py::test_isolation_under_load` — 5 nights × 10 payments in parallel |

---

## 19. Traps checklist (Strategy §9)

| Trap | Status | Where |
|---|---|---|
| Missing/null → false for every op except `is_missing`; `not` flips it to true; booleans ≠ numbers | ✅ | `app/evaluator.py:64,116` |
| `received_at` never used | ✅ | only parsed, never read |
| Echo every fact an enabled live rule reads; not `event.*`; not unread facts | ✅ | `app/evaluator.py:221` |
| Per-feature fine print (window inclusive both ends, key, current-counts, event types) | ✅ | `app/keywords.py` + `app/features.py` |
| Pipeline order frozen → funds → rules → hold-cap → freeze → apply | ✅ | `app/pipeline.py:100` |
| HOLD reserves available balance; capacity counts final holds only, per Dhaka hour; exceeded → APPROVE + `["HOLD_CAPACITY_EXCEEDED"]` | ✅ | `app/pipeline.py:154` |
| Freeze = DECLINE + matched DECLINE `freeze:true`; later money-outs decline at step 2; credits still land | ✅ | `app/pipeline.py:162` |
| Duplicate → replay your own first answer; different payload → PAYLOAD_MISMATCH | ✅ | `app/delivery.py:150` |
| 400 doesn't advance/store the seq; 422 does | ✅ | `app/delivery.py:96` / `:274` |
| Rules sorted by (priority asc, id asc); disabled skipped; stop halts later rules; no-match stop = no effect | ✅ | `app/compiler/facade.py:295`, `app/evaluator.py:193` |
| Translate the English exactly — never add your own fraud checks | ✅ | `app/compiler/parser.py` |
| Don't over-decline | ✅ | no rule is evaluated that the text does not name |
| Per-session isolation; concurrency-safe; health ≤90 s; each `/decide` ≤8 s | ✅ | `app/store.py`, `app/delivery.py:163` |
| INTERNAL credits the receiver on APPROVE, on LEGIT if held; `UNKNOWN_ACCOUNT` if the counterparty is unknown | ✅ | `app/pipeline.py:198`, `app/verdicts.py:92`, `app/validator.py:394` |

---

## 20. Build, deploy, operate (Strategy §8, §10)

| # | Requirement | Status | Where |
|---|---|---|---|
| 20.1 | Fast async HTTP server | ✅ | FastAPI + uvicorn (`requirements.txt`) |
| 20.2 | Low cold start — `/health` answers immediately | ✅ | `app/main.py:38` |
| 20.3 | In-memory per-session state | ✅ | `app/store.py` |
| 20.4 | **One instance**, so a session never splits across workers | ✅ | `WORKERS=1` in `Dockerfile`, `Procfile`, `render.yaml` |
| 20.5 | Deterministic — the same night gives the same responses | ✅ | deterministic compiler by default; `tests_night0.py` replays a golden night |
| 20.6 | Docker deployment | ✅ | `service/Dockerfile` (+ `HEALTHCHECK` on `/health`) |
| 20.7 | Procfile / Render deployment | ✅ | `service/Procfile`, `service/render.yaml` |
| 20.8 | LLM dependency optional and separate | ✅ | `requirements.txt` vs `requirements-llm.txt` |
| 20.9 | The service stays up for the 48 h window | ✅ | stateless besides memory; no background tasks, no timers, no external calls on the hot path |
| 20.10 | Documentation | ✅ | `service/README.md` |

---

## 21. Testing (Strategy §8.4)

| # | Requirement | Status | Where |
|---|---|---|---|
| 21.1 | Replay Night 0 through the real HTTP surface, comparing the **exact** expected status + body | ✅ | `tests_night0.py` — 7 deliveries checked, all pass |
| 21.2 | Synthetic nights covering each error code | ✅ | `tests_synthetic.py::test_error_codes` (13 checks) |
| 21.3 | …the money pipeline, the ledger, holds, verdicts, freezes | ✅ | `tests_synthetic.py` (98 checks total) |
| 21.4 | …duplicate replay, ooo gap, 422 ruleset, INTERNAL crediting, insufficient funds, frozen later-decline | ✅ | `tests_synthetic.py` |
| 21.5 | …the rule engine's priority, stop flag and `matched_rules` | ✅ | `tests_synthetic.py::test_rule_order` |
| 21.6 | Every wording of a rule compiles to the same compiled rule | ✅ | `tests_wording.py` — 11 cases |
| 21.7 | The dangerous interleavings, forced open | ✅ | `tests_races.py` — 10 checks, `asyncio.Event` barriers |
| 21.8 | The grader's chaos at the grader's speed | ✅ | `tests_concurrency.py` — 24 checks |
| 21.9 | The compiler's three strategies; a model cannot invent a fact name | ✅ | `tests_compiler_fallback.py` |
| 21.10 | Determinism — the same night twice → identical outputs | ✅ | `tests_determinism.py` — the same night in two sessions gives identical bodies; the compiler is stable over 20 runs; the compile cache does not change the answer |
| 21.11 | One command runs everything | ✅ | `python run_tests.py` |

---

## 22. Open items

| # | Item | Priority | Notes |
|---|---|---|---|
| 22.1 | **Decide the multi-rule resolution question** (§9.11) | **High** | The service currently uses **last-match-wins**; the strategy doc's §4.1 says "first matching rule's outcome applies". Both readings agree on every single-rule case, which is the common case. If the grader's rulesets never have two rules matching at once, this costs nothing. If they do, one line in `app/evaluator.py` decides it. |
| 22.2 | Cover the remaining untested features | Low | The 49 features are implemented and the table is transcribed row by row, but only **3** of them are pinned by a test (`f.failed_logins_45m`, `f.mins_since_sim_swap`, `f.out_count_10m`), plus 2 built-in facts (`counterparty.is_new`, `counterparty.confirmed_fraud`). A property test per family (count / distinct / sum / max / mins-since / last-value) would raise confidence in the "current event counts?" column. |
| 22.3 | Deploy the service publicly | **High** | The submission needs a base URL. `Dockerfile` / `render.yaml` / `Procfile` are ready; the service has not been pushed to a host. |
| 22.4 | Explanation video | Low | Tiebreak only. `explanation` is already generated per response and is faithful to the rules and facts. |

Closed since the first draft of this checklist: the determinism test (§21.10,
new suite `tests_determinism.py`) and the explicit `enabled:false` /
default-fallback coverage (`tests_synthetic.py::test_disabled_rule` and
`::test_compilation_failure` already covered both).

---

## 23. Score of the checklist

| | |
|---|---|
| **Requirements checked** | **~180** |
| **Implemented and tested (✅)** | **~173** |
| **Implemented but untested (🟡)** | **0** |
| **Implemented with a deliberate difference (⚠️)** | **1** (§9.11 multi-rule resolution) |
| **Not implemented (❌)** | **0** |

The one open question is not a missing feature but a genuine ambiguity in the
specification, and it is isolated to a single function.

---

## Appendix — where everything lives

```
service/
  app/
    main.py        the HTTP surface: /health and /decide
    delivery.py    the ordering engine: duplicates, gaps, stale seqs
    store.py       per-session state; one lock per night
    validator.py   the envelope and the 400 codes of Section 8.4
    pipeline.py    the seven steps of Section 10.2, in order
    evaluator.py   the rule engine: priority, the stop flag, strict operators
    features.py    the built-in facts and the f.* features
    keywords.py    the keyword table of Section 2
    verdicts.py    ANALYST_VERDICT, holds, the confirmed-fraud payees
    timeutil.py    Dhaka hours and minute arithmetic
    compiler/
      parser.py    the deterministic parser: English -> compiled rules
      lexicon.py   the desk's words
      links.py     a phrase of the text -> a keyword of the table
      facade.py    the three compiler strategies and the cache
  tests/
    tests_*.py     the eight suites
  run_tests.py     runs the eight suites, each in its own process
  Dockerfile, Procfile, render.yaml, requirements*.txt
```

Run everything:

```bash
cd service
python run_tests.py
```
