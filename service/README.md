# Night Watch

The service for the Byte City AI Hackathon (RUET CSE Fest 2K27), Mission 01.

It plays the bank's night watch: the grader sends a night of events one at a
time, out of order, sometimes twice, and the service answers each one with
the decision the bank's rules call for.

## The two endpoints

| Method | Path | What it does |
|---|---|---|
| GET | `/health` | Readiness. Answers 200 with `{"status":"ok","sessions":N}`. |
| POST | `/decide` | One event in, one answer out. |

Every event is one JSON object: the envelope (`session_id`, `seq`, `type`,
`ts`, `received_at`) plus the fields of its type.

## Running it

```bash
pip install -r requirements.txt
python -m app.main          # binds 0.0.0.0:8080
```

Environment:

| Variable | Default | What it does |
|---|---|---|
| `HOST` | `0.0.0.0` | The address to bind. |
| `PORT` | `8080` | The port to bind. |
| `WORKERS` | `1` | **Keep it at 1.** The state of a night lives in memory, so a second worker would split a night across two processes and break the ordering. |
| `ANTHROPIC_API_KEY` | unset | Switches on the LLM fallback for the rule compiler. Not needed: the deterministic parser is the default and the service works without it. |
| `NIGHTWATCH_LLM_MODEL` | `claude-sonnet-4-5` | Which model the fallback uses. |

With Docker:

```bash
docker build -t night-watch .
docker run -p 8080:8080 night-watch
```

## The tests

```bash
python run_tests.py
```

Eight suites, each a plain script that can also be run on its own:

| Suite | What it holds down |
|---|---|
| `tests_compile.py` | Night 0's two rulesets compile to the exact form the Rule Language documents. |
| `tests_wording.py` | Every wording of a rule the desk might use compiles to the same compiled rule. |
| `tests_compiler_fallback.py` | The three compiler strategies, and that a model cannot invent a fact name. |
| `tests_night0.py` | Night 0 replayed through the real HTTP surface, expected body and all. |
| `tests_synthetic.py` | Every error code, the money pipeline, the ledger, holds, verdicts, freezes, isolation. |
| `tests_races.py` | The dangerous interleavings, forced open on purpose. |
| `tests_concurrency.py` | The grader's chaos at the grader's speed: 30 at once, a backwards wave, a late copy. |
| `tests_determinism.py` | The same night, twice, gives the same answers. |

## How it is put together

```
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
tests/         the eight suites (run via ../run_tests.py)
run_tests.py   runs every suite, each in its own process
```

### The rule compiler

The desk writes its rules in English; the service needs them as data. Three
strategies, in the order they are tried:

1. **Deterministic** — the hand-written parser. A pure function of the text,
   so the same ruleset always compiles to the same rules. This is the path
   the service uses, and it needs nothing but the standard library.
2. **Hybrid** — the parser first; where it fails, a model is shown the
   parser's own error and the fact catalogue, so it is anchored to the table
   rather than guessing.
3. **LLM fallback** — the same model, without the parser's hints.

Whichever path ran, the result is validated against the keyword table, so the
service behaves the same either way. With no API key the compiler simply
runs the deterministic path alone, and a rule it cannot read is a
`422 COMPILATION_FAILED` — which is what the spec asks for.

### The ordering engine

The grader does not deliver a night in order. The engine turns that stream
back into a night:

- a **duplicate** (same seq, same payload) gets exactly the first answer,
  replayed verbatim, even if the rules have changed since;
- the same seq with a **different** payload is `409 PAYLOAD_MISMATCH`;
- an event that arrives after the night has moved past its seq without it
  is `409 STALE_SEQ` — this is what happens to the late copy of a dropped
  event;
- an event **ahead** of the night waits for the missing earlier event, up
  to `config.gap_timeout_ms` (1500 ms) and never past the 8-second request
  budget; if the gap is not filled, the night moves on.

A `400` changes no state, is not stored, and does not take its seq's turn. A
`422` does take its seq's turn.

### What the night remembers

Every valid, non-duplicate event that was processed goes into the night's
history, in seq order. The features are computed from that history: a count
over a window on `ts`, a minutes-since, a last value — each with the key
the past events have to share with the current one.

`received_at` is never used by anything.
