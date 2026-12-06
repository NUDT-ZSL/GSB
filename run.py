"""Generate the sample, run all configured kernels, and write the audit report."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from segmented_softmax import load_config
from segmented_softmax.config import ConfigError
from segmented_softmax.report import build_report, write_report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the stable segmented softmax audit kernel."
    )
    parser.add_argument(
        "--config",
        default="configs/default.json",
        help="path to the validated JSON configuration",
    )
    parser.add_argument(
        "--output",
        default="reports/kernel_report.json",
        help="path for the strict JSON audit report",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    report = build_report(config)
    output_path = write_report(report, args.output)
    reference_ok = all(
        comparison["within_tolerance"]
        for comparison in report["reference_comparisons"]
    )
    summary = {
        "report": str(output_path),
        "overall_pass": report["acceptance"]["overall_pass"],
        "random_seed": int(config["random_seed"]),
        "shape": report["sample"]["matrix_shape"],
        "primary_segment_length": int(config["primary_segment_length"]),
        "segment_lengths": [
            int(run["segment_length"]) for run in report["runs"]
        ],
        "saturation": {
            "overflow_events": int(
                report["primary_run"]["saturation"]["overflow_count"]
            ),
            "underflow_events": int(
                report["primary_run"]["saturation"]["underflow_count"]
            ),
            "saturated_cell_ratio": float(
                report["primary_run"]["saturation"]["ratio"]
            ),
        },
        "fp32_reference_within_tolerance": reference_ok,
        "max_reference_absolute_error": max(
            comparison["max_absolute_error"]
            for comparison in report["reference_comparisons"]
        ),
        "cross_segment_consistency": report["cross_config_consistency"][
            "all_within_tolerance"
        ],
        "mismatched_time_indices": sorted(
            {
                int(index)
                for comparison in report["reference_comparisons"]
                for index in comparison["mismatched_time_indices"]
            }
        ),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if report["acceptance"]["overall_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
