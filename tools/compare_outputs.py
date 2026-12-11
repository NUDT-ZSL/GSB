#!/usr/bin/env python3
"""Streaming comparison of C++ output against the independent Python oracle."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any


def relative_error(actual: float, expected: float) -> float:
    return abs(actual - expected) / max(1.0, abs(expected))


def data_lines(path: Path):
    with path.open("r", encoding="utf-8") as stream:
        next(stream, None)
        for line in stream:
            yield line.rstrip("\n").split("\t")


def compare_point_bands(actual: Path, expected: Path) -> dict[str, Any]:
    max_relative = 0.0
    bad_points: set[str] = set()
    valid_points: set[str] = set()
    rows = 0
    actual_iter = data_lines(actual)
    expected_iter = data_lines(expected)
    while True:
        actual_row = next(actual_iter, None)
        expected_row = next(expected_iter, None)
        if actual_row is None or expected_row is None:
            if actual_row is not None or expected_row is not None:
                raise RuntimeError("point_bands row count mismatch")
            break
        if actual_row[:2] != expected_row[:2]:
            raise RuntimeError(
                f"point_bands key mismatch: {actual_row[:2]} != {expected_row[:2]}"
            )
        rows += 1
        if len(expected_row) >= 8 and expected_row[7]:
            pass
        # The source-valid field is in the verdict file.  This comparison
        # counts all valid emitted identities; invalid identities are all zero.
        valid_points.add(actual_row[0])
        for actual_text, expected_text in zip(actual_row[2:6], expected_row[2:6]):
            actual_value = float(actual_text)
            expected_value = float(expected_text)
            error = relative_error(actual_value, expected_value)
            max_relative = max(max_relative, error)
            if error > 1.0e-6:
                bad_points.add(actual_row[0])
    return {
        "rows": rows,
        "points": len(valid_points),
        "max_relative_error": max_relative,
        "out_of_tolerance_points": len(bad_points),
    }


def compare_normal_component(actual: Path, expected: Path) -> dict[str, Any]:
    max_relative = 0.0
    items = 0
    actual_iter = data_lines(actual)
    expected_iter = data_lines(expected)
    while True:
        actual_row = next(actual_iter, None)
        expected_row = next(expected_iter, None)
        if actual_row is None or expected_row is None:
            if actual_row is not None or expected_row is not None:
                raise RuntimeError("normal component row count mismatch")
            break
        if actual_row[:2] != expected_row[:2]:
            raise RuntimeError("normal component key mismatch")
        error = relative_error(float(actual_row[2]), float(expected_row[2]))
        max_relative = max(max_relative, error)
        items += 1
    return {"items": items, "max_relative_error": max_relative}


def compare_normal_entries(actual: Path, expected: Path) -> dict[str, Any]:
    max_relative = 0.0
    items = 0
    actual_iter = data_lines(actual)
    expected_iter = data_lines(expected)
    while True:
        actual_row = next(actual_iter, None)
        expected_row = next(expected_iter, None)
        if actual_row is None or expected_row is None:
            if actual_row is not None or expected_row is not None:
                raise RuntimeError("normal_entries row count mismatch")
            break
        if actual_row[:6] != expected_row[:6]:
            raise RuntimeError(
                f"normal_entries key mismatch: {actual_row[:6]} != {expected_row[:6]}"
            )
        error = relative_error(float(actual_row[6]), float(expected_row[6]))
        max_relative = max(max_relative, error)
        items += 1
    return {"items": items, "max_relative_error": max_relative}


def compare_verdicts(actual: Path, expected: Path) -> dict[str, Any]:
    mismatches = 0
    points = 0
    valid_points = 0
    actual_iter = data_lines(actual)
    expected_iter = data_lines(expected)
    while True:
        actual_row = next(actual_iter, None)
        expected_row = next(expected_iter, None)
        if actual_row is None or expected_row is None:
            if actual_row is not None or expected_row is not None:
                raise RuntimeError("verdict row count mismatch")
            break
        points += 1
        valid_points += int(actual_row[3])
        if actual_row[:7] != expected_row[:7]:
            mismatches += 1
            continue
        if relative_error(float(actual_row[7]), float(expected_row[7])) > 1.0e-6:
            mismatches += 1
    return {
        "points": points,
        "valid_points": valid_points,
        "reason_mismatches": mismatches,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--actual", type=Path, required=True)
    parser.add_argument("--expected", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    point_bands = compare_point_bands(
        args.actual / "point_bands.tsv", args.expected / "point_bands.tsv"
    )
    normal_diag = compare_normal_component(
        args.actual / "normal_diag.tsv", args.expected / "normal_diag.tsv"
    )
    normal_rhs = compare_normal_component(
        args.actual / "normal_rhs.tsv", args.expected / "normal_rhs.tsv"
    )
    normal_entries = compare_normal_entries(
        args.actual / "normal_entries.tsv", args.expected / "normal_entries.tsv"
    )
    verdicts = compare_verdicts(
        args.actual / "point_verdicts.tsv", args.expected / "point_verdicts.tsv"
    )

    allowed_bad = math.floor(verdicts["valid_points"] * 1.0e-4)
    checks = {
        "correction_point_limit": point_bands["out_of_tolerance_points"]
        <= allowed_bad,
        "normal_diag_limit": normal_diag["max_relative_error"] <= 1.0e-9,
        "normal_rhs_limit": normal_rhs["max_relative_error"] <= 1.0e-9,
        "normal_entries_limit": normal_entries["max_relative_error"] <= 1.0e-9,
        "verdicts_match": verdicts["reason_mismatches"] == 0,
    }
    report = {
        "point_bands": point_bands,
        "normal_diag": normal_diag,
        "normal_rhs": normal_rhs,
        "normal_entries": normal_entries,
        "verdicts": verdicts,
        "allowed_bad_points": allowed_bad,
        "checks": checks,
        "passed": all(checks.values()),
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        "compare_ok"
        if report["passed"]
        else "compare_failed",
        f"bad_points={point_bands['out_of_tolerance_points']}/{allowed_bad}",
        f"diag_err={normal_diag['max_relative_error']:.3e}",
        f"rhs_err={normal_rhs['max_relative_error']:.3e}",
        f"normal_err={normal_entries['max_relative_error']:.3e}",
        f"verdict_mismatch={verdicts['reason_mismatches']}",
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
