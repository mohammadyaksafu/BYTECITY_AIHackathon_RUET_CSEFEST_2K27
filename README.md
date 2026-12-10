# Night Watch — Byte City AI Hackathon (RUET CSE Fest 2K27), Mission 01

A service that plays a bank's night watch: the grader streams a night of events
one at a time — out of order, sometimes duplicated — and the service answers
each one with the decision the bank's rules call for.

## Repository layout

```
.
├── service/            the implementation (FastAPI) and its tests
│   ├── app/            the HTTP surface, ordering engine, rule compiler & evaluator
│   ├── tests/          the eight test suites
│   ├── run_tests.py    runs every suite, each in its own process
│   ├── Dockerfile · Procfile · render.yaml
│   └── requirements.txt · requirements-llm.txt
│
├── problem_set/        the materials given by the organizers
│   ├── Night_Watch_Problem_Statement.pdf  (+ .txt extraction)
│   ├── Night_Watch_Rule_Language.pdf      (+ .txt extraction)
│   └── Night_Watch_Night_0.json           the practice night
│
└── docs/               our working notes
    ├── NIGHT_WATCH_STRATEGY.md        how we read the spec and what we built
    └── IMPLEMENTATION_CHECKLIST.md    every spec requirement, mapped to code
```

## Quick start

```bash
cd service
pip install -r requirements.txt
python -m app.main        # serves on 0.0.0.0:8080  (GET /health, POST /decide)
```

## Run the tests

```bash
cd service
python run_tests.py       # → ALL 8 SUITES PASS
```

See [`service/README.md`](service/README.md) for the endpoints, configuration,
and a tour of how the service is put together.
