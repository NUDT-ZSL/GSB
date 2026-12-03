"""End-to-end acceptance suite (same checks as `python run_cave.py verify`).

Uses the quick sampling profile so `pytest` stays interactive; run
`python run_cave.py verify` for the full-quality acceptance report.
"""

from __future__ import annotations

from cave_survey.verify import run_acceptance


def test_acceptance_suite_quick():
    report = run_acceptance(quick=True, verbose=False)
    if not report["ok"]:
        failures = {
            name: check.get("detail", "")
            for name, check in report["checks"].items()
            if not check["ok"]
        }
        raise AssertionError(f"acceptance checks failed: {failures}")
