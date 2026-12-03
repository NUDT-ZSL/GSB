#!/usr/bin/env python3
"""Top-level entry point: run the full acceptance verification."""

from __future__ import annotations

import sys

from contract_review.acceptance import run_acceptance


def main() -> int:
    work = sys.argv[1] if len(sys.argv) > 1 else "output/contract_review"
    report = run_acceptance(work)
    print("\n=== Acceptance summary ===")
    print(json_dumps_summary(report))
    print(f"report written to {work}/acceptance_report.json")
    return 0 if report["passed"] else 1


def json_dumps_summary(report: dict) -> str:
    import json

    return json.dumps(report.get("summary", {}), indent=2, ensure_ascii=False)


if __name__ == "__main__":
    sys.exit(main())
