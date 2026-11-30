from __future__ import annotations

import argparse
import json
import sys

from .config import load_config
from .pipeline import run_pipeline
from .reporting import write_reports


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Hotel peak-hour request SLA and staffing capacity ledger. "
            "The fixed-seed sample is the default input."
        )
    )
    parser.add_argument(
        "--requests",
        default="samples/requests.jsonl",
        help="JSONL/JSON/CSV request file",
    )
    parser.add_argument(
        "--shifts",
        default="samples/shifts.json",
        help="JSON/JSONL/CSV shift file",
    )
    parser.add_argument(
        "--config",
        default="config/capacity.json",
        help="capacity configuration JSON",
    )
    parser.add_argument(
        "--output",
        default="outputs/latest",
        help="directory for the ledger, CSV reports, and summary",
    )
    parser.add_argument(
        "--fail-on-reference-mismatch",
        action="store_true",
        help="return exit code 2 when main and reference simulations disagree",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="only print output directory",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
        ledger = run_pipeline(args.requests, args.shifts, config)
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    paths = write_reports(args.output, ledger)
    if args.quiet:
        print(paths["ledger"])
    else:
        summary = ledger["summary"]
        print(f"ledger: {paths['ledger']}")
        print(f"summary: {paths['summary']}")
        print(
            f"accepted={ledger['validation']['accepted_requests']} "
            f"rejected={ledger['validation']['rejected_records']} "
            f"current_all_sla_met={summary['current_configuration_all_sla_met']} "
            f"minimum_additions={summary['minimum_total_additions']} "
            f"reference_match={summary['reference_validation_passed']}"
        )
    if args.fail_on_reference_mismatch and not ledger["reference_validation"]["passed"]:
        return 2
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
