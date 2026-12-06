"""Switch primary segment length, rerun consistency checks, and write diffs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from segmented_softmax.config import ConfigError
from segmented_softmax.switcher import switch_segment_length


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Validate and switch the primary segment length, then rerun all "
            "configured consistency checks."
        )
    )
    parser.add_argument(
        "--config",
        default="configs/default.json",
        help="configuration file to update in place",
    )
    parser.add_argument(
        "--segment-length",
        required=True,
        type=int,
        help="new positive segment length that covers the row width",
    )
    parser.add_argument(
        "--report",
        default="reports/kernel_report.json",
        help="audit report path; it is rerun after the config change",
    )
    parser.add_argument(
        "--diff-output",
        default=None,
        help="path for the configuration/result difference list",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    config_path = Path(args.config)
    report_path = Path(args.report)
    diff_path = (
        Path(args.diff_output)
        if args.diff_output
        else report_path.with_name(
            f"{report_path.stem}_switch_{args.segment_length}_diff.json"
        )
    )
    try:
        difference_report = switch_segment_length(
            config_path,
            args.segment_length,
            report_path,
            diff_path,
        )
    except (ConfigError, OSError, ValueError) as exc:
        print(f"configuration switch rejected: {exc}", file=sys.stderr)
        return 2

    summary = {
        "config": str(config_path),
        "rerun_report": str(report_path),
        "difference_report": str(diff_path),
        "validated_new_segment_length": difference_report[
            "validated_new_segment_length"
        ],
        "config_difference_count": len(
            difference_report["config_differences"]
        ),
        "probability_difference_count": len(
            difference_report["result_differences"]["difference_items"]
        ),
        "all_probabilities_within_tolerance": difference_report[
            "all_probabilities_within_tolerance"
        ],
        "rerun_report_overall_pass": difference_report[
            "rerun_report_overall_pass"
        ],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if difference_report["rerun_report_overall_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
