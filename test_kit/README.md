# Night Watch test kit

There are 16 synthetic nights in the same format as `Night_0.json`, with 1,880 deliveries and about 10,600 graded facts. Every delivery comes with its exact expected status and body. A replay script grades your service against them.

## Run it

```bash
pip install httpx
python replay.py http://localhost:8000              # every night, one after another
python replay.py http://localhost:8000 --parallel   # every night at the same time (load and isolation test)
python replay.py http://localhost:8000 nights/N08_out_of_order_duplicates.json -v
python replay.py https://your-app.onrender.com --parallel   # against the deployed URL
```

Each run adds a fresh suffix to every `session_id`, so you can rerun without restarting the server. Night 0 is included too.

## What each night tests

| File | Focus |
|---|---|
| N01_ledger_basics | Empty ruleset, so the default applies. Credits and all 4 money-out types, a balance of exactly 0, 1 Taka short, an amount exactly equal to the balance |
| N02_freeze | DECLINE with and without freeze. Frozen is checked before insufficient funds. A credit still lands on a frozen account. No second FREEZE action |
| N03_holds_capacity_verdicts | Hold reservations, capacity per Dhaka clock hour (crossing 23:00), capacity not returned by verdicts, matched_rules kept when capacity is exceeded, FRAUD/LEGIT/repeat/unknown-seq verdicts |
| N04_internal_transfers | INTERNAL: APPROVE credits the receiver at once, HOLD credits it only after LEGIT, FRAUD never does |
| N05_confirmed_fraud | A FRAUD verdict on an *approved* transfer still marks the payee for every account |
| N06_operator_semantics | Missing, null and absent fields; `not`; booleans vs numbers; string vs number; empty `in`/`not_in`/`any`/`all`; `contains_any` with case and Bangla; empty-string element; priority ties by id code point; disabled rules; a stop rule that doesn't match; undefined fact ("risk score"); a card feature on a TRANSFER (null) |
| N07_features_windows | Every feature and built-in fact echoed in `facts`. Window edges: exactly W minutes is in, W minutes + 1 s is out. Minutes are floored. Features first read after a RULES_UPDATE still see earlier events. avg_monthly_out = 0 |
| N08_out_of_order_duplicates | Out-of-order pair and triple, duplicate SESSION_START (must not reset the night), duplicate after a rules change, PAYLOAD_MISMATCH, a concurrent duplicate while its predecessor is missing |
| N09_lost_and_late | A dropped event: the next one waits about 1.5 s, the dropped one is never in history or the ledger, its late copy gets STALE_SEQ, a verdict on it does nothing |
| N10_validation | Every 400 code, each followed by the valid resend of the same seq. Includes `memo: null` (valid) and a missing `counterparty.first_seen` key (invalid) |
| N11_concurrency_burst | 30 events plus 4 duplicates fired at once, shuffled. Funds must run out at exactly the right seq |
| W01–W05 | Random workload nights (120–600 events, 6–20 accounts, a rules update, verdicts, out-of-order pairs, duplicates). Run them with `--parallel` for load |

## Files
- `nights/*.json` contains the test nights. The top-level `compiled` key holds the intended compiled form of every ruleset, so you can diff your English-to-rule compiler against it.
- `nw_ref.py` is the reference engine that produced the expected answers. It matches Night 0 exactly. You can read it as a spec cross-check.
- `speak.py` turns compiled rules into English in the desk's conventions.
- `gen_nights.py` regenerates or extends the nights: `python gen_nights.py`.

## Assumptions to know about
These are places where the spec is not fully explicit.
1. **Several non-stop rules match with the same decision.** `reason_codes` lists each matched rule's reason in evaluation order (N06, amount 1111). If they match with *different* decisions, the delivery is marked `ambiguous` and decision/reason are not graded. None of the current nights hit that case.
2. **Duplicates** are sent with an identical `received_at`.
3. **Money events that don't reach the rules** (frozen, insufficient funds, credits): `facts` isn't graded.
4. **Explanation** is never graded.
