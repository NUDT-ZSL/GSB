"""Re-read and field-check an audit report against a fresh recomputation."""

from __future__ import annotations

import argparse
import json
import sys

from segmented_softmax.config import ConfigError
from segmented_softmax.report import load_report
from segmented_softmax.verify import verify_report_data


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Verify a structured kernel report field by field."
    )
    parser.add_argument(
        "--report",
        default="reports/kernel_report.json",
        help="audit report to reload and verify",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="optional path for the verification result JSON",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        report = load_report(args.report)
    except (OSError, json.JSONDecodeError, ConfigError) as exc:
        print(f"report read error: {exc}", file=sys.stderr)
        return 2

    verification = verify_report_data(report)
    rendered = json.dumps(verification, ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.write("\n")
    print(rendered)
    return 0 if verification["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
