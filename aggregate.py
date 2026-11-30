#!/usr/bin/env python3
"""CLI entry point for deterministic molecular neighborhood aggregation."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from molagg.report import build_report, write_report


ROOT = Path(__file__).resolve().parent


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Validate artificial molecular graphs, build degree buckets, run a "
            "single-pass fused neighborhood reduction, and compare it with a naive oracle."
        )
    )
    parser.add_argument(
        "--samples",
        default=str(ROOT / "samples" / "molecular_graphs.json"),
        help="input molecular graph catalog (default: samples/molecular_graphs.json)",
    )
    parser.add_argument(
        "--invalid-samples",
        default=str(ROOT / "samples" / "invalid_molecular_graphs.json"),
        help="optional invalid-graph validation fixture",
    )
    parser.add_argument(
        "--output",
        default=str(ROOT / "artifacts" / "aggregation_report.json"),
        help="JSON report path (default: artifacts/aggregation_report.json)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    invalid_path: str | None = args.invalid_samples
    if invalid_path and not Path(invalid_path).exists():
        invalid_path = None
    try:
        report = build_report(args.samples, invalid_samples_path=invalid_path)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"aggregation failed: {exc}", file=sys.stderr)
        return 2
    try:
        output = write_report(report, args.output)
    except OSError as exc:
        print(f"could not write report: {exc}", file=sys.stderr)
        return 2
    error_report = report["error_report"]
    validation = report["validation"]
    low = error_report["low_precision"]
    print(f"wrote {output}")
    print(
        f"graphs valid={validation['valid_graph_count']}/{validation['graph_count']} "
        f"reference={'pass' if error_report['reference_comparison_passed'] else 'FAIL'} "
        f"determinism={'pass' if error_report['determinism_passed'] else 'FAIL'}"
    )
    print(
        f"low-precision saturation_events={low['total_saturation_events']} "
        f"unsaturated_bound={'pass' if low['all_unsaturated_nodes_within_declared_bound'] else 'FAIL'}"
    )
    return 0 if (
        error_report["reference_comparison_passed"]
        and error_report["determinism_passed"]
        and low["all_unsaturated_nodes_within_declared_bound"]
        and validation["all_sample_graphs_valid"]
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
