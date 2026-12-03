#!/usr/bin/env python3
"""Convenience wrapper: run the full acceptance verification end to end."""

from contract_review.acceptance import run_acceptance


if __name__ == "__main__":
    import sys

    work = sys.argv[1] if len(sys.argv) > 1 else "output/contract_review"
    report = run_acceptance(work)
    print(f"\nacceptance passed={report['passed']}")
    print("report:", f"{work}/acceptance_report.json")
    raise SystemExit(0 if report["passed"] else 1)
