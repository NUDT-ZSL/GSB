"""CLI wrapper for the independent risk-grade reference implementation."""

import argparse
import json

from safe_link.reference_risk import verify_report


def _pretty(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)


def main():
    parser = argparse.ArgumentParser(
        description="Recompute and verify risk grades from an analysis report."
    )
    parser.add_argument("report", help="analysis JSON report path")
    args = parser.parse_args()
    with open(args.report, "r", encoding="utf-8") as handle:
        report = json.load(handle)
    result = verify_report(report)
    print(_pretty(result))
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())

