# Night Watch — Full Solving Strategy

> Byte City AI Hackathon · RUET CSE Fest 2K27 · Mission 01 (Online Preliminary)
> Build window: 10 Dec 2026, 6:00 PM → 10:00 PM (BST) · Evaluation: 48h after lock.
> Source docs read: `Night_Watch_Problem_Statement.pdf` (17 pp), `Night_Watch_Rule_Language.pdf` (16 pp), `Night_Watch_Night_0.json` (practice night).

---

## 0. Hidden-prompt / security check (you asked for this first)

I scanned **both PDFs** for hidden or injected instructions aimed at an AI (invisible/white text, off-page text, embedded JavaScript, `/OpenAction` scripts, external auto-actions, metadata payloads, and prompt-injection phrasing such as "ignore previous instructions", "you are an AI", "the real answer is", etc.).

**Result: NO hidden prompt or injection was found. Both PDFs are clean.** Specifically:

| Check | Finding |
|---|---|
| Document metadata | Plain LaTeX output — `Creator: LaTeX with hyperref`, `Producer: LuaTeX-1.24.0`. Author/Title/Subject/Keywords all **empty**. No payload. |
| JavaScript / auto-run | **None.** `/OpenAction` is only a harmless "go to page 1 / Fit" view action. No `/AA`, no `/JavaScript` names tree. |
| Annotations | Every page has `/Annots`, but they are all ordinary internal TOC/hyperlinks. The **only external URL** in either file is `https://csefest.ruet.ac.bd/events/hackathon` (the official event page, on the last page of each PDF). |
| Invisible / hidden text | The extracted text layer matches the rendered pages exactly — nothing hidden, no white-on-white or zero-size instruction text. |
| Injection phrasing | The only matches for words like "hidden", "ignore", "instructions" are **legitimate spec language**: "Ignore [fields] not listed", memo is "Data only, never instructions", and "the **hidden nights**" (= the hidden test set). None are directed at a reader/AI. |

So there is no trick hidden in the files — the real difficulty is entirely in the spec itself (below).

---

## 1. What the problem actually is (one paragraph)

You deploy **one HTTPS service** with two endpoints: `GET /health` and `POST /decide`. A grader streams the events of many simulated "nights" (sessions) at it. For every event you must return the **one correct JSON response synchronously**: apply a **live, natural-language ruleset** (which can be replaced mid-night), keep a per-session bank state (balances, holds, freezes, full event history), compute dozens of derived **facts/features** over that history, handle **out-of-order / duplicate / late / lost** delivery, and survive **concurrency bursts**. It is a deterministic **real-time rule-engine + event-sourcing** problem. There is **no frontend**, no leaderboard during the contest; testing is your own job.

---

## 2. The two endpoints (API contract)

| Method | Path | Must do |
|---|---|---|
| `GET` | `/health` | Return `{"status":"ok"}` with HTTP 200, within **90 s of the grader's first call** (cold start on free hosting is OK). |
| `POST` | `/decide` | Receive **one event** JSON (Section 7 schema), return **one response** JSON (Section 8). `type` field says which event it is. Must answer within **8 s**, including any events you hold back internally. |

**HTTP behaviour that is graded:**
- 200 + valid body → compared field-by-field with expected.
- 400 or 409 + `{"error":"CODE"}` → correct only if expected answer is that exact error code.
- 422 `{"error":"COMPILATION_FAILED"}` → allowed **only** on `SESSION_START` and `RULES_UPDATE` (ruleset wouldn't compile). The night continues.
- Any other status / non-JSON → every check on that event fails.
- No response within 8 s → timeout; event has **no effect on money**.
- Server down/unreachable → fails until it recovers; **no reruns**.

---

## 3. The core model you must build

### 3.1 Session / night isolation
- State is keyed by `session_id`. One session = one night. **Nothing carries over between nights.** Several nights run **concurrently** → your state store must be per-session and thread/async-safe.
- Each night: events numbered `seq = 1..N`. `seq=1` is always `SESSION_START`, `seq=N` is `SESSION_END`. The grader sends `SESSION_START` alone and **waits for your ACK** before sending anything else that night.

### 3.2 The envelope (every event has)
`session_id`, `seq` (identity + position; a duplicate has the **same** seq), `type`, `ts` (when it **happened** — strictly increasing with seq), `received_at` (when the bank got it — delayed, **no ordering meaning**, never used by any rule or pipeline step). Timestamps: `YYYY-MM-DDTHH:MM:SS+06:00`, whole seconds, Dhaka time. Unlisted fields → ignore.

### 3.3 Event types (Section 7.3 / keyword table)
`SESSION_START` (config), `SESSION_END`, `LOGIN`, `SIM_SWAP`, `DEVICE_CHANGE`, `PASSWORD_RESET`, `BENEFICIARY_ADD`, `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY`, `SALARY_CREDIT`, `REMITTANCE_IN`, `ANALYST_VERDICT`, `RULES_UPDATE`.

### 3.4 Money model (Section 10.1) — **critical**
- **Money IN** (credits): only `SALARY_CREDIT` and `REMITTANCE_IN`. Always credited, **even to a frozen account**. No rules run → respond `APPROVE`, `["NONE"]`.
- **Money OUT** (debits — anything else carrying `amount`): `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY`. These go through the decision pipeline.
- Each account starts at `config.accounts[].balance`. **Available balance** = balance after every approved debit, **every reserved HOLD**, and every credit so far.
- `APPROVE` on money-out → debits now. `HOLD` → **reserves** the amount (lowers available) until an analyst decides. `DECLINE` → changes nothing.
- An approved `INTERNAL` transfer credits the receiving `A-` account **immediately**; a held one credits the receiver only if an analyst later says `LEGIT`.

### 3.5 The decision pipeline for a money-out event (Section 10.2) — exact order
1. **Money coming in** → (not money-out; handled separately) credit, `APPROVE`/`["NONE"]`, no rules.
2. **Frozen account** → `DECLINE` `["ACCOUNT_FROZEN"]`. (stops here)
3. **Funds** → available balance < amount → `DECLINE` `["INSUFFICIENT_FUNDS"]`. (stops here)
4. **Rule engine** → evaluate the live ruleset (Section 4 below).
5. **Hold capacity** → if decision is `HOLD` but this hour's analyst capacity is used up → decision becomes `APPROVE`, `reason_codes` becomes `["HOLD_CAPACITY_EXCEEDED"]`, `matched_rules` unchanged.
6. **Freeze** → if final decision is `DECLINE` **and** any matched DECLINE rule has `"freeze": true` → `actions = [{"type":"FREEZE","account_id": <id>}]` and the account is frozen. Else `actions = []`.
7. **Apply & store** → apply money effect, set `balance_after`, store the response under its `seq`.

Steps 5–7 always follow step 4. Steps 2 & 3 responses have `matched_rules: []`, `actions: []`. Non-money events skip all of this.

> **Freeze consequence (10.5):** once frozen, **every later money-out** from that account is declined at step 2. Credits unaffected. Freeze lasts the whole night, cannot be undone.

### 3.6 HOLD & analyst capacity (10.3)
- At most `config.hold_capacity_per_hour` **final** HOLDs per clock-hour (by the Dhaka hour in which the held event happened, i.e. `ts`'s hour). A HOLD turned into APPROVE at step 5 does **not** use capacity.
- Capacity never comes back within that hour, even if an analyst resolves a hold.

### 3.7 ANALYST_VERDICT (10.4)
- Names an earlier event by `ref_seq`. Only has effect if your stored decision for that event was `HOLD` **and** the hold is still open:
  - `FRAUD` → release reservation back to sender.
  - `LEGIT` → capture the reservation as a final debit (and credit receiver on INTERNAL).
  - Any other case → no money effect.
- A `FRAUD` verdict on a `TRANSFER` also marks that payee (`counterparty.account_id`) a fraudster: `counterparty.confirmed_fraud` becomes `true` for **every** transfer to that payee from then on. Repeated verdict changes nothing more.
- `ANALYST_VERDICT` itself is a **non-money event** → its own response is the plain ACK.

### 3.8 Non-money events
Every event that is not a money-in or money-out event (LOGIN, SIM_SWAP, DEVICE_CHANGE, PASSWORD_RESET, BENEFICIARY_ADD, SALARY handling aside, SESSION_START/END, ANALYST_VERDICT, RULES_UPDATE) → correct response is exactly:
```json
{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}
```
(SESSION_START/RULES_UPDATE may instead return 422 if the ruleset fails to compile.) **But you still must record these events into history**, because facts/features read them.

---

## 4. The rule language (the companion PDF) — how to evaluate

### 4.1 Compiled form
A rule has a **condition**, an **outcome**, a **stop** flag. Ruleset:
```
ruleset { version, default:{decision,reason}, rules:[rule,...] }
rule    { id, priority, enabled, text(English) }
compiled{ id, when:condition, then:{decision,reason,freeze}, stop:bool }
condition = {fact, op, value}
          | {all:[cond,...]}   # empty all = true
          | {any:[cond,...]}   # empty any = false
          | {not: cond}
```
- Evaluate rules in **ascending `priority`** (lower first); ties broken by `id` ascending code-point order. `enabled:false` rules are skipped entirely.
- First matching rule's outcome applies. If it has `stop:true`, **no later rule is evaluated**. A `stop` rule that doesn't match has no effect.
- If no rule matches → `default`.
- `then.freeze` only appears on `DECLINE` rules; absent means `false`.

### 4.2 Operators (Section 1.4) — **strict typing**
| op | value | true when |
|---|---|---|
| `eq`,`neq` | same JSON type as fact | equal / not equal. Strings: **case-sensitive, no trimming**. |
| `gt`,`gte`,`lt`,`lte` | integer | numeric; fact **must be a number**. |
| `in`,`not_in` | array | fact equals one / none of the elements. Empty array: `in`=false, `not_in`=true. |
| `contains_any` | array of strings | after **Unicode NFC normalization + lower-casing both sides**, fact contains ≥1 element as a substring. Empty array = false. |
| `is_missing` | (ignored) | fact is missing **or null**. |

> **Missing/null handling (the #1 trap):** for **every operator except `is_missing`**, if the fact is missing, null, or the wrong type, the leaf is **`false`** — *including* `neq` and `not_in`. So a surrounding `not` turns that false into **true**. `contains_any` on a non-string fact is false; empty-string element matches any present string. Booleans are **not** numbers (`{"fact":"counterparty.is_new","op":"eq","value":1}` never matches). Numbers are whole, may exceed 32 bits.

### 4.3 Facts a rule can read (3 kinds — keyword table only)
A rule may only use keywords from the table (Section 2). Three kinds:
1. **Event fields** — `event.<path>` dotted path on the **current** event (e.g. `event.amount`, `event.rail`, `event.customer.segment`, `event.merchant.country`, `event.success`). Absent/null path = missing. Empty string `""` is present. Array elements not addressable.
2. **Built-in facts** — computed per event, e.g.:
   - `account.balance` (available balance just before this event; money-out only)
   - `txn.hour` (0–23, Dhaka, money-out only)
   - `txn.geo_is_home` (`geo == customer.home_geo`; money-out only)
   - `txn.amount_pct_of_monthly_avg` = `floor(amount*100 / max(1, avg_monthly_out))` (money-out only)
   - `counterparty.is_new` (`first_seen` is null; TRANSFER only)
   - `counterparty.first_seen_days`, `counterparty.confirmed_fraud`, `counterparty.mins_since_beneficiary_add` (TRANSFER only)
3. **Features** `f.<name>` — counts/sums/mins-since over history, defined **only** in the keyword table. A rule reading a fact the table doesn't define → it's **missing**; never invent/compute it.

### 4.4 How features are computed (Section 1.6) — **memorize these rules**
1. **History** = every **valid, non-duplicate** event already processed this night, in `seq` order, **with whatever decision it got**. Lost/invalid/duplicate events are **not** in history. "Earlier" = earlier in history.
2. A feature sees everything that already happened tonight, including events from **before** the `RULES_UPDATE` that first introduced the feature, and whatever ruleset was live then. **Past decisions never change.**
3. A past event counts only if it has the **same value as the current event at the feature's key** (same account / customer / card / device / payee account). If the current event has no value at that key → feature is **missing**.
4. Window "in the W minutes before this event (both ends included)" means the past event's `ts ∈ [t−W, t]`, where `t` = current event's `ts`. "mins since" = whole minutes, rounded down.
5. A rule mentioning something the table doesn't define reads a **missing** fact — never compute it yourself.
6. Features are computed **only** for events that reach the rule engine (step 4).

**Feature families in the table** (windows are in minutes; keys and whether the current event counts vary — read each row exactly):
- Counts: `f.out_count_{N}m` (N∈{10,15,20,25,30}), `f.out_cnt_60m`, `f.card_count_10m`/`card_cnt_5m`/`card_txn_15m`/`card_30m`, `f.cashouts_10m`/`cash_count_60m`, `f.bills_20m`, `f.failed_logins_{N}m` (N∈{20,30,45,60})/`failed_25m`, `f.small_card_10m`, `f.dev_fail_30m`, `f.dev_big_60m`.
- Distinct-counts: `f.senders_15m`/`senders_to_cp_60m`/`payers_60m`/`cp_senders_30m` (distinct `account_id` to a payee), `f.devices_60m`, `f.dev_people_60m`, `f.agents_90m`.
- Sums: `f.out_sum_{N}m` (N∈{15,30,60,90})/`out_sum_30m_inc`/`out_new_sum_90m`, `f.cust_amt_60m`.
- Max: `f.tr_max_60m`, `f.card_max_120m`/`card_max_30m`, `f.cash_max_45m`.
- Mins-since: `f.mins_since_sim_swap`/`login`/`fail`/`out`/`reset`/`device_change`.
- Last-value: `f.last_memo`/`last_out_memo`/`last_reset_method`/`new_device`.

> Watch the fine print on each row: **"The current event also counts if it qualifies"** vs **"does not count"**, which key it groups on, and which event *types* it counts. These differ row to row and are a major source of lost marks.

### 4.5 "How the desk speaks" (Section 1.7) — translating English → compiled rule
The rule text is **free-form English**, worded differently each time, but follows fixed conventions:
- Everything named by **meaning**, never code names. Match each phrase to exactly one keyword. Outgoing payments are always said with their four kinds → that's `f.out_count_*` family.
- Numbers in digits, exactly (`50000`, `60`, `-5`). Enum values in plain words ("sent by RTGS", "aged 60 or more" = `"60+"`).
- Boundaries map precisely: "X or more"/"at least X" = `gte`; "X or less"/"no more than X" = `lte`; "more than X" = `gt`; "less than X" = `lt`. Never vague.
- `neq` = "is not equal to"/"is something other than"; `not` = "it is not the case that…" said once over the group. `is_missing` = "is missing or null". "Unless" is **never** used.
- Lists: "is one of"/"is none of" = `in`/`not_in`; "contains any of these, ignoring case" = `contains_any`.
- `all`/`any` said as "both … and …", "either … or …", "all of these: …", "any one of these: …". No bare "A and B or C".
- **Reason codes/memos only hint at intent — the text decides.** Where they seem to conflict, enforce the **text exactly**. **Adding fraud checks of your own = wrong answers.** Translate exactly what's written, no more, no less.
- Outcome words are fixed: decision = approve/hold/decline; reason = account takeover/mule activity/social engineering scam/card testing/dormant reactivation/no fraud reason (`NONE`); freeze = "freeze the account"; stop = "don't check any further rules" vs "keep checking the rest". Words "block/reject/flag/allow" are never outcomes.

### 4.6 Compilation failure → 422
If a `SESSION_START`/`RULES_UPDATE` ruleset can't be compiled into this language, answer `422 {"error":"COMPILATION_FAILED"}`. After a failed `SESSION_START` the night exists with config+accounts but **no rules** → every money event uses the ruleset `default`. After a failed `RULES_UPDATE`, the **previous ruleset stays in force**. A 422 takes that seq's turn (a duplicate gets the same 422). Rulesets from the grader are stated to always be well-formed and ≤5 nesting levels — so in practice you rarely emit 422, but your compiler must be able to.

---

## 5. Response schema (Section 8) — exact fields

```json
{
  "decision": "APPROVE|HOLD|DECLINE|ACK",
  "reason_codes": ["CODE", ...],
  "matched_rules": ["rule_id", ...],
  "actions": [{"type":"FREEZE","account_id":"A-..."}],
  "balance_after": 12345,          // money events only; omit or null otherwise
  "facts": { "f.x": 1, ... },      // events that reached the rule engine
  "explanation": "string"          // money events only; NOT scored
}
```
- `decision`: APPROVE/HOLD/DECLINE for money-out; APPROVE for money-in; **ACK for everything else**.
- `reason_codes`: from matched rules **or** one system code (ACCOUNT_FROZEN / INSUFFICIENT_FUNDS / HOLD_CAPACITY_EXCEEDED). **Order matters.** `["NONE"]` when nothing to report.
- `matched_rules`: rule ids **in evaluation order**; `[]` if none matched or rules not evaluated.
- `facts`: **echo the value of every feature and built-in fact that an enabled rule of the live ruleset reads**, computed for this event, with `null` for a missing value. **Do not echo `event.*` fields, disabled rules' facts, or facts no rule reads.** Facts not in the keyword table → echo as `null` or omit. **Each value graded separately.** Responses that didn't reach the rule engine may omit `facts` or send `{}`.
- Error responses: `{"error":"CODE"}` with status 400/409/422 (Section 8.4 table).

**Error codes & when (Section 8.4):**
| Status | code | when |
|---|---|---|
|400|`MALFORMED_JSON`|body not valid JSON / not an object|
|400|`MISSING_FIELD`|required field absent or null|
|400|`INVALID_FIELD`|wrong type / impossible value (non-int or non-positive `amount`, unknown `rail`, bad timestamp…)|
|400|`UNKNOWN_TYPE`|`type` not a known event type|
|400|`UNKNOWN_SESSION`|`session_id` had no `SESSION_START`|
|400|`UNKNOWN_ACCOUNT`|money event's `account_id`, or INTERNAL `counterparty.account_id`, not in `config.accounts`|
|409|`PAYLOAD_MISMATCH`|a `seq` you already have arrives with a **different** payload|
|409|`STALE_SEQ`|event arrives after the night already moved past its seq without it|
|422|`COMPILATION_FAILED`|couldn't compile a SESSION_START/RULES_UPDATE ruleset|

A 400 **changes no state, isn't stored**, doesn't take its seq's turn (grader may resend a valid event with that seq later, or never). A **422 is different: it does take its seq's turn.**

---

## 6. Delivery chaos — the 4 hard behaviours (Twist, Section 6)

1. **Out of order:** events of a night may not arrive in `seq` order. The grader marks "waves": `seq` (in order) and `ooo` (out-of-order blocks, see Night 0 `waves`). You must **order each night by `seq` yourself** before deciding, since facts/features depend on correct history order.
2. **Duplicates:** same `seq`, same payload may arrive more than once. **Answer a duplicate with exactly the first answer you gave for that seq**, even if rules changed since (idempotency). Different payload on a known seq → `409 PAYLOAD_MISMATCH`.
3. **Late / lost:** an event may arrive late or never. Never wait forever: `config.gap_timeout_ms` (1500 ms in Night 0). A late copy of a dropped event arrives ≥4 s after its slot was given up. If the night has already moved past a seq without it → `409 STALE_SEQ`.
4. **Concurrency:** up to ~30 requests at once; staggering inside an out-of-order wave ≤100 ms. Many nights run at once.

### 6.1 The ordering/gap mechanism you must implement
Because `ts` is strictly increasing with `seq`, and facts use `ts`-windows, you must process events **in seq order**. Practical approach per session:
- Maintain `next_seq_expected`. Buffer out-of-order arrivals.
- When an event arrives:
  - If it's a **duplicate** of a stored seq with identical payload → replay stored response.
  - If duplicate seq, different payload → `409 PAYLOAD_MISMATCH`.
  - If its seq < the point the night has already advanced past (and it was never processed / was given up) → `409 STALE_SEQ`.
  - If it's the next expected seq → process it (validate → pipeline → store), then drain any buffered contiguous seqs.
  - If it's ahead (gap) → you still must **answer within 8 s**. You can hold the response internally up to the 8 s / `gap_timeout_ms` budget waiting for the missing earlier event; if it doesn't come, treat the gap as given-up and proceed (later arrival of the skipped one → STALE_SEQ).
- **Invalid (400) events are not stored and don't advance the night** — the grader may resend that seq.

> This is the subtlest part. Design the per-session state machine carefully and test it against Night 0's `ooo` wave (`order:[4,3]` — seq 4 arrives before seq 3).

---

## 7. Scoring (Section 11) — where the 100 marks are

| Dimension | Marks | What it rewards |
|---|---|---|
| Facts & features | 18 | Correct `facts` values (each graded separately) |
| Rule engine | 14 | Correct decision/reason/matched_rules from translated rules |
| Concurrency | 12 | Correct under simultaneous bursts |
| Out-of-order handling | 12 | Correct seq ordering & gap logic |
| Consequences (Taka) | 12 | Catching fraud so the crew can't re-attack; `Saved_you / Saved_correct` × 12 |
| Ledger | 10 | Correct balances/`balance_after`, reservations |
| Idempotency | 9 | Duplicates replay first answer |
| Validation | 7 | Correct 400/409/422 codes |
| Isolation | 6 | Sessions don't leak into each other |
| **Total** | **100** | + **Taka saved** as tiebreak #2 |

- Each graded field is **one check**; dimension marks = `marks × (checks passed / checks in dimension)`.
- **Graded against your own night:** after a wrong answer, later events are graded against what a correct service would answer **given your earlier answers** — so one mistake isn't counted twice. A duplicate must repeat your own first answer.
- **Rules graded by effect:** no separate mark for translation; a mistranslated rule loses marks wherever it changes a decision, reason, matched rule, or fact.
- **Taka saved:** `Saved = (Taka of fraud held/declined) − 1.5 × (Taka of legit payments held/declined)`. Night Taka score = `Saved_you / Saved_correct` clamped [0,1]. Declining everything scores 0; applying official rules exactly scores 1 even if the rules themselves miss some fraud. → **Don't over-block; translate exactly.**
- Ranking: (1) total score, (2) total Taka saved, (3) explanation video (tiebreak only).

---

## 8. Recommended architecture & build plan

### 8.1 Stack choice
Any language/framework. Recommended: a fast async HTTP server (e.g. **FastAPI/uvicorn**, **Node/Express or Fastify**, or **Go net/http**). Needs: low cold-start (health within 90 s), per-session in-memory state (a DB is optional; in-memory is fine and fastest for a single instance — but ensure **one instance** so sessions don't split across workers, or use shared store). Determinism is required: same night → same responses.

### 8.2 Module breakdown
1. **HTTP layer** — `/health`, `/decide`. Parse JSON; on parse failure → `400 MALFORMED_JSON`. 8 s hard budget per request.
2. **Validator** — envelope + per-type required fields, types, enums (rail∈{NPSB,BEFTN,RTGS,INTERNAL}, positive int amount, timestamp format, known type, known session, known account). Emit the right 400 code. Order of checks matters (malformed → missing → invalid → unknown type → unknown session → unknown account).
3. **Session store** — per `session_id`: config, accounts+balances, live ruleset, ordered history, stored responses by seq, holds (open/resolved + reserved amounts + hour used), frozen flag, confirmed-fraud payees, `next_seq`/buffer. Thread/async-safe (lock per session).
4. **Delivery/ordering engine** — dedupe, PAYLOAD_MISMATCH, STALE_SEQ, gap buffering with `gap_timeout_ms`/8 s, drain contiguous.
5. **Rule compiler** — English → compiled condition tree, using **only** keyword-table keywords. (Hand-written parser is fine and recommended for determinism; an LLM is allowed but risky/slow/nondeterministic — if used, cache per ruleset text and verify compile within 8 s.)
6. **Fact/feature engine** — compute every built-in fact & `f.*` feature from ordered history, following Section 4.4 rules exactly (windows on `ts`, grouping key, "current counts?" per row, missing semantics).
7. **Rule evaluator** — sort by (priority, id), skip disabled, first-match, stop flag, default fallback. Strict operator/missing semantics.
8. **Pipeline** — the 7 steps in exact order (frozen → funds → rules → hold-capacity → freeze → apply/store).
9. **Analyst/verdict + freeze + money ledger** — reservations, release/capture, INTERNAL crediting, confirmed_fraud propagation.
10. **Response builder** — assemble fields, `facts` = only facts read by enabled live rules (null for missing), omit `facts`/`balance_after` where spec says.

### 8.3 Build order (fits the 4-hour window)
1. Skeleton: `/health` + `/decide` echo ACK for non-money, store Night 0 responses. Deploy early (free host cold-start). ✅ health + isolation + basic ACK.
2. Validator + error codes. ✅ validation marks.
3. Money pipeline w/ ledger, freeze, funds, frozen — **without** rules yet (use default). ✅ ledger.
4. Rule compiler + evaluator + facts/features. ✅ biggest chunk (facts 18 + rule 14).
5. Ordering/dedup/gap engine. ✅ out-of-order 12 + idempotency 9.
6. Analyst verdicts, holds, capacity, consequences. ✅ consequences 12.
7. Concurrency hardening (locks, load test ~30 concurrent). ✅ concurrency 12.

### 8.4 Testing = your only feedback (no grader during contest)
- **Replay Night 0** (`Night_Watch_Night_0.json`): it lists every delivery in grader order with the **exact expected status+body**. Feed deliveries in listed order to your `/decide`, assert each response equals the file's `body`. This is a built-in golden test — automate it.
- Write extra synthetic nights covering: each error code, each feature family, hold→capacity-exceeded, freeze cascade, analyst FRAUD/LEGIT, duplicate replay, ooo gap, 422 ruleset, INTERNAL transfer crediting, insufficient funds, frozen later-decline.
- Verify **determinism**: run the same night twice → identical outputs.

### 8.5 Night 0 facts to sanity-check your engine (from the JSON)
- Night `P-03`, one account `A-113` (cust `C-113`) opening balance 80000. `hold_capacity_per_hour=5`, `gap_timeout_ms=1500`.
- `ooo` wave `order:[4,3]` → seq 4 (SIM_SWAP) delivered before seq 3 (LOGIN).
- R-1 → R-2 via RULES_UPDATE at seq 5 (adds R-ATO-03 reading `f.failed_logins_45m`, a feature no earlier rule read — but it still counts earlier failed logins).
- seq 6 TRANSFER 15000 to new payee `X-771`: expected **HOLD** by **R-ATO-03** (`ACCOUNT_TAKEOVER`), with facts `f.mins_since_sim_swap=15, counterparty.is_new=true, f.out_count_10m=0, f.failed_logins_45m=2`. (R-ATO-02 did **not** fire: amount <50000 and `f.out_count_10m=0`, so its `any` branch is false.) `balance_after=65000` (HOLD reserves 15000 → available drops, balance shown 65000). Use this exact case to validate rule ordering, facts echo, and HOLD reservation.

---

## 9. Highest-value traps checklist (lose-marks-here list)

- [ ] **Missing/null → false** for every op except `is_missing`; `not` flips it to true. Booleans ≠ numbers.
- [ ] **`received_at` is never used** by any rule or pipeline step — order by `ts`/`seq` only.
- [ ] Compute **every** built-in fact & `f.*` an enabled live rule reads, echo in `facts` (null if missing); **don't** echo `event.*` or unread facts.
- [ ] Per-feature fine print: window on `ts` inclusive both ends, grouping key, "current event counts?" yes/no, which event types.
- [ ] Pipeline order exact: frozen(2) → funds(3) → rules(4) → hold-cap(5) → freeze(6) → apply(7). Steps 2/3 give `matched_rules:[]`.
- [ ] HOLD reserves available balance; capacity counts **final** holds only, per Dhaka hour; exceeded → APPROVE + `["HOLD_CAPACITY_EXCEEDED"]`.
- [ ] Freeze = DECLINE + matched DECLINE rule `freeze:true`; then every later money-out declines at step 2; credits still land.
- [ ] Duplicate → replay **your own first** answer. Different payload → `PAYLOAD_MISMATCH`.
- [ ] 400 doesn't advance/store the seq; **422 does**.
- [ ] Rules sorted by (priority asc, id asc); disabled skipped; stop halts later rules; no-match stop = no effect.
- [ ] **Translate the English exactly — never add your own fraud checks.** Reason codes are hints; text wins.
- [ ] Don't over-decline (Taka penalty 1.5× on blocked legit). Applying official rules exactly = full Taka score.
- [ ] Per-session isolation; concurrency-safe; health ≤90 s; each `/decide` ≤8 s; stay up 48 h.
- [ ] INTERNAL transfer credits receiver immediately on APPROVE, on LEGIT if held; `UNKNOWN_ACCOUNT` if counterparty A- not in accounts.

---

## 10. What to submit (by 10:00 PM, 10 Dec)
1. **Base URL** of your deployed HTTPS service.
2. **GitHub repo** (public or shared with organizers).
3. **Explanation video** (tiebreak only).
Keep the service up the entire 48 h evaluation window. No redeploys/commits after lock.

---

### Appendix — extracted plain-text of both PDFs
For grepping/reference, full text layers were extracted to the scratchpad:
`Night_Watch_Problem_Statement.txt` and `Night_Watch_Rule_Language.txt`
(in `C:\Users\Lenovo T14s\AppData\Local\Temp\claude\s\400359749293\scratchpad\`). These are temporary; copy them into the repo if you want them to persist.
