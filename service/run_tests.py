"""Run every test suite, one after the other.

    python run_tests.py

The suites are plain scripts, so each one is run in its own process: a
suite that leaves state behind cannot affect the next one.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TESTS = HERE / "tests"

#: The suites, cheapest first.
SUITES = [
    "tests_compile.py",
    "tests_wording.py",
    "tests_compiler_fallback.py",
    "tests_night0.py",
    "tests_synthetic.py",
    "tests_races.py",
    "tests_concurrency.py",
    "tests_determinism.py",
]


def main() -> int:
    failed: list[str] = []

    for suite in SUITES:
        print("=" * 60)
        print(suite)
        print("=" * 60)
        result = subprocess.run(
            [sys.executable, str(TESTS / suite)],
            cwd=str(HERE),
            check=False,
        )
        if result.returncode != 0:
            failed.append(suite)
        print()

    print("=" * 60)
    if failed:
        print("FAILED:", ", ".join(failed))
        return 1
    print(f"ALL {len(SUITES)} SUITES PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
