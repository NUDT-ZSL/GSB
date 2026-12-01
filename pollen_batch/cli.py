"""Command-line interface for the pollen batch pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from .errors import error
from .runner import BatchResult, run_batch


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pollen-batch",
        description=(
            "Run exact mask-aware, memory-budgeted chunked prefix sums and "
            "fixed-width segment counts for pollen count samples."
        ),
    )
    parser.add_argument(
        "--samples",
        required=True,
        help="Path to the JSON sample file.",
    )
    parser.add_argument(
        "--config",
        required=True,
        help="Path to the JSON run configuration.",
    )
    parser.add_argument(
        "--output-dir",
        default="output",
        help="Directory for report.json and arrays.npz (default: output).",
    )
    parser.add_argument(
        "--report-file",
        default="report.json",
        help="Report filename inside the output directory.",
    )
    parser.add_argument(
        "--arrays-file",
        default="arrays.npz",
        help="NumPy archive filename inside the output directory.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Return a non-zero exit code when the report is not fully clean.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress the human-readable summary.",
    )
    return parser


def _print_summary(report: dict[str, Any], report_path: Path, arrays_path: Path) -> None:
    consistency = report.get("consistency_report", {})
    print(f"report: {report_path}")
    print(f"arrays: {arrays_path}")
    print(f"status: {report.get('status', 'unknown')}")
    print(
        "exact: "
        f"{consistency.get('all_exact', False)} "
        f"(max_abs={consistency.get('max_abs_diff', 0.0)}, "
        f"max_rel={consistency.get('max_rel_diff', 0.0)}, "
        f"max_segment_abs={consistency.get('max_segment_abs_diff', 0.0)})"
    )
    errors = report.get("errors", [])
    print(f"errors: {len(errors)}")
    for budget in report.get("budgets", []):
        summary = budget.get("summary", {})
        print(
            f"budget {budget.get('budget_index')} "
            f"({budget.get('budget_bytes')} bytes): "
            f"{budget.get('status')}, "
            f"processed={summary.get('samples_processed', 0)}, "
            f"infeasible={summary.get('samples_infeasible', 0)}, "
            f"blocks={summary.get('actual_block_count', 0)}, "
            f"invalid_skipped={summary.get('invalid_views_skipped', 0)}"
        )


def _write_outputs(
    output_dir: Path,
    report_name: str,
    arrays_name: str,
    result: BatchResult,
) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / report_name
    arrays_path = output_dir / arrays_name
    report = result.report
    report.setdefault("output_arrays", {})["file"] = arrays_name

    np.savez_compressed(arrays_path, **result.arrays)
    with report_path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
    return report_path, arrays_path


def _failure_report(message: str, code: str = "UNEXPECTED_RUNTIME_ERROR") -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "status": "failed",
        "errors": [error(code, message).to_dict()],
        "consistency_report": {
            "policy": "bitwise_exact_no_tolerance",
            "all_exact": False,
        },
        "budgets": [],
    }


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    output_dir = Path(args.output_dir)
    report_path = output_dir / args.report_file
    arrays_path = output_dir / args.arrays_file

    try:
        result = run_batch(args.samples, args.config)
    except Exception as exc:
        result = BatchResult(
            report=_failure_report(
                f"Pipeline failed before a complete report could be built: {exc}"
            ),
            arrays={},
        )

    try:
        report_path, arrays_path = _write_outputs(
            output_dir,
            args.report_file,
            args.arrays_file,
            result,
        )
    except Exception as exc:
        fallback = _failure_report(
            f"Output could not be written: {exc}",
            code="OUTPUT_WRITE_ERROR",
        )
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            with report_path.open("w", encoding="utf-8") as handle:
                json.dump(fallback, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
        except Exception:
            print(json.dumps(fallback, ensure_ascii=False), file=sys.stderr)
        return 2

    if not args.quiet:
        _print_summary(result.report, report_path, arrays_path)

    if result.report.get("status") == "failed":
        return 2
    if args.strict and result.report.get("status") != "ok":
        return 1
    return 0
