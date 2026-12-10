# Night Watch — Byte City AI Hackathon (RUET CSE Fest 2K27), Mission 01

Byte City Bank's real-time rule engine: one HTTP service that takes every
event of a simulated banking night, compiles the risk desk's English rules,
keeps every balance right, and returns the one correct answer per event.

**Status:** the official test kit passes **1887/1887 deliveries and
10629/10629 facts**, both sequentially and with every night in parallel.
96/96 unit tests pass.

## Layout

```
src/nightwatch/
  app.py            FastAPI: GET /health, POST /decide
  service.py        sessions + ordering: out-of-order, gaps, duplicates, 409s
  night.py          one night: the money pipeline (Problem Statement §10)
  features.py       built-in facts + every f.* feature of the keyword table
  validation.py     the 400 codes of §8.4
  rule_compiler.py  English -> compiled rule (tries the readers below in order)
  structured.py     reader for the desk's conventions (Rule Language §1.7)
  prose/            free-prose fallback reader (Night 0 style wording)
  keywords.py       the keyword table
tests/              96 unit tests (pytest)
test_kit/           the official test kit: 16 nights + Night 0, replay.py
tools/
  live_replay.py    run the test kit and watch it live in a browser
  compiler_diff.py  compare our compiler with the kit's intended compilations
problem_set/        the given documents
```

## Run

```bash
pip install -r requirements.txt
PYTHONPATH=src python -m nightwatch        # listens on $PORT (default 8000)
```

Docker: `docker build -t nightwatch . && docker run -p 8000:8000 nightwatch`

Keep **one instance / one worker**: each night's state lives in memory.

## Test

```bash
pip install -r requirements-dev.txt
python -m pytest                                              # 96 unit tests
python test_kit/replay.py http://localhost:8000               # official kit
python test_kit/replay.py http://localhost:8000 --parallel    # load test
python tools/live_replay.py http://localhost:8000 --parallel  # same, live in the browser
python tools/compiler_diff.py                                 # 52/52 rule texts
```

## How it works

1. **Ordering** (`service.py`): every event is placed by `seq`. An event ahead
   of the night waits for the missing ones up to `gap_timeout_ms` (never past
   7 s), then the gap is given up. Duplicates get the first answer verbatim;
   same seq + different payload is `409 PAYLOAD_MISMATCH`; a seq already given
   up is `409 STALE_SEQ`. A 400 takes no turn; a 422 does. Waiting requests
   run on a thread pool, so they never block other requests.
2. **Pipeline** (`night.py`): credit money in → frozen → funds → rules in
   priority order (first match decides, every matched rule's reason is listed,
   stop rules end the walk, no match = the ruleset default) → hold capacity
   per Dhaka clock hour → freeze → apply. Verdicts release or capture holds;
   a FRAUD verdict on any transfer marks its payee as a confirmed fraudster.
3. **Compiler** (`rule_compiler.py`): the structured reader first (brackets,
   `both/either`, `all of these`, `it is not the case that`, empty groups,
   typed values such as `the number 1`), then the prose readers. A phrase the
   keyword table does not define compiles to an `x.*` fact that always reads
   as missing (Rule Language §1.6 item 5) instead of failing the ruleset.
4. **Facts** (`features.py`): windows inclusive at both ends, keys shared with
   the current event, minutes floored; only table facts read by enabled rules
   are echoed.
