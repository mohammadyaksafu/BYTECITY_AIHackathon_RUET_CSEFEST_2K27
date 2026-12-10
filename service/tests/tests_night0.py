"""Replay Night 0 against the service, and check every answer.

Night 0 is the practice night in problem_set/Night_Watch_Night_0.json. It
carries the expected status and body for every delivery, so it is the one
ground truth the service has.

The replay goes through the real HTTP surface, not the internals, so the
test covers validation, ordering, the pipeline and the response shape.

An out-of-order wave is sent as several concurrent requests, the way the
grader sends it: the earlier seq can arrive while the later one is still
waiting for it.

Run it with:  python tests_night0.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

NIGHT_PATH = (
    Path(__file__).resolve().parents[2] / "problem_set" / "Night_Watch_Night_0.json"
)

#: The fields that are graded. `explanation` is explicitly not scored, so it
#: is only checked for presence.
GRADED_FIELDS = (
    "decision",
    "reason_codes",
    "matched_rules",
    "actions",
    "balance_after",
    "facts",
)


def compare(expected: dict, got: dict) -> list[str]:
    """The list of graded differences between the expected and the actual."""
    problems: list[str] = []

    for field in GRADED_FIELDS:
        if field not in expected:
            continue
        want = expected[field]
        have = got.get(field)

        if field == "facts":
            for name, value in (want or {}).items():
                if (have or {}).get(name) != value:
                    problems.append(
                        f"facts[{name}]: want {value!r}, got {(have or {}).get(name)!r}"
                    )
            # The echo must not carry facts no rule reads.
            extra = set(have or {}) - set(want or {})
            if extra:
                problems.append(f"facts: unexpected extra names {sorted(extra)}")
        elif have != want:
            problems.append(f"{field}: want {want!r}, got {have!r}")

    if "explanation" in expected and not got.get("explanation"):
        problems.append("explanation: missing")

    return problems


def report(seq: int, kind: str, want: dict, want_status: int, got: dict, status: int) -> bool:
    """Print one line about one delivery. Returns False when it failed."""
    problems = []
    if status != want_status:
        problems.append(f"status: want {want_status}, got {status}")
    problems.extend(compare(want, got))

    if problems:
        print(f"FAIL  seq {seq} ({kind})")
        for problem in problems:
            print("      ", problem)
        print("       want:", json.dumps(want, sort_keys=True))
        print("       got :", json.dumps(got, sort_keys=True))
        return False

    print(f"PASS  seq {seq} ({kind}) -> {want_status} {got.get('decision')}")
    return True


async def _send(client: httpx.AsyncClient, payload: dict) -> tuple[int, dict]:
    response = await client.post("/decide", json=payload)
    return response.status_code, response.json()


def main() -> int:
    night = json.loads(NIGHT_PATH.read_text(encoding="utf-8"))
    deliveries = night["deliveries"]

    # The wave structure says which deliveries are sent out of order. A wave
    # of "ooo" kind holds the seqs it lists, and they are delivered in the
    # order the wave gives - so seq 4 arrives before seq 3.
    ooo_waves = [w for w in night.get("waves", []) if w.get("kind") == "ooo"]

    def wave_of(delivery) -> dict | None:
        for wave in ooo_waves:
            if delivery["event"]["seq"] in wave.get("order", []):
                return wave
        return None

    ok = True
    checked = 0
    sent: set[int] = set()

    # The client for the ordinary, in-order deliveries.
    with TestClient(app) as client:
        for delivery in deliveries:
            event = delivery["event"]
            seq = event["seq"]

            wave = wave_of(delivery)
            if wave is not None:
                group = [
                    d for d in deliveries if d["event"]["seq"] in wave.get("order", [])
                ]
                group.sort(key=lambda d: wave["order"].index(d["event"]["seq"]))
            else:
                group = [delivery]

            # A wave arrives as several concurrent requests, so the earlier
            # seq can turn up while the later one is still waiting for it.
            if len(group) > 1:
                group = [d for d in group if d["event"]["seq"] not in sent]
                sent.update(d["event"]["seq"] for d in group)

                async def run_wave():
                    async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app),
                        base_url="http://testserver",
                    ) as ac:
                        # Stagger inside the wave, as the grader does.
                        tasks = []
                        for d in group:
                            tasks.append(asyncio.create_task(_send(ac, d["event"])))
                            await asyncio.sleep(0.01)
                        return await asyncio.gather(*tasks)

                results = asyncio.run(run_wave())
                for d, (status, got) in zip(group, results):
                    checked += 1
                    ok &= report(
                        d["event"]["seq"],
                        d["event"]["type"],
                        d["body"],
                        d["status"],
                        got,
                        status,
                    )
                continue

            if seq in sent:
                continue
            sent.add(seq)

            response = client.post("/decide", json=event)
            checked += 1
            ok &= report(
                seq,
                event["type"],
                delivery["body"],
                delivery["status"],
                response.json(),
                response.status_code,
            )

        # The health endpoint has to answer 200.
        health = client.get("/health")
        if health.status_code != 200:
            ok = False
            print("FAIL  GET /health")
        else:
            print("PASS  GET /health")

    print()
    print(f"{checked} deliveries checked")
    print("ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
