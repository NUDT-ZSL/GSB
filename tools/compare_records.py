#!/usr/bin/env python3
"""Compare canonical court field records or two repeated runs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


COMPARE_FIELDS = [
    "object_index",
    "field_index",
    "path",
    "value_type",
    "lexical_type",
    "value",
    "raw_lexeme",
    "has_key",
    "key_start_byte",
    "key_end_byte",
    "start_byte",
    "end_byte",
    "evidence_start_byte",
    "evidence_end_byte",
    "verdict",
    "reason_code",
]


def load_jsonl(path: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise SystemExit(f"invalid JSONL {path}:{line_number}: {exc}") from exc
    return records


def normalized(record: dict[str, Any]) -> dict[str, Any]:
    return {key: record.get(key) for key in COMPARE_FIELDS}


def difference_record(left: dict[str, Any], right: dict[str, Any],
                      index: int, field: str, expected: Any,
                      actual: Any) -> dict[str, Any]:
    return {
        "index": index,
        "object_index": left.get("object_index", right.get("object_index")),
        "field_path": left.get("path", right.get("path")),
        "field_index": left.get("field_index", right.get("field_index")),
        "stream_byte_position": left.get(
            "evidence_start_byte", left.get("start_byte")
        ),
        "compared_field": field,
        "expected": expected,
        "actual": actual,
    }


def compare_lists(actual: list[dict[str, Any]],
                  expected: list[dict[str, Any]]) -> list[dict[str, Any]]:
    differences: list[dict[str, Any]] = []
    if len(actual) != len(expected):
        differences.append({
            "index": -1,
            "object_index": None,
            "field_path": None,
            "field_index": None,
            "stream_byte_position": None,
            "compared_field": "record_count",
            "expected": len(expected),
            "actual": len(actual),
        })

    for index, (actual_record, expected_record) in enumerate(
            zip(actual, expected)):
        actual_norm = normalized(actual_record)
        expected_norm = normalized(expected_record)
        for field in COMPARE_FIELDS:
            if actual_norm[field] != expected_norm[field]:
                differences.append(difference_record(
                    actual_record, expected_record, index, field,
                    expected_norm[field], actual_norm[field]))
                if len(differences) >= 200:
                    return differences
    return differences


def iter_jsonl(path: str):
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as exc:
                raise SystemExit(
                    f"invalid JSONL {path}:{line_number}: {exc}") from exc


def compare_files(actual_path: str, expected_path: str,
                  max_differences: int,
                  ignore_fields: set[str] | None = None) -> dict[str, Any]:
    ignored = ignore_fields or set()
    differences: list[dict[str, Any]] = []
    actual_count = 0
    expected_count = 0
    actual_iter = iter(iter_jsonl(actual_path))
    expected_iter = iter(iter_jsonl(expected_path))

    while True:
        try:
            actual_record = next(actual_iter)
            actual_count += 1
        except StopIteration:
            actual_record = None
        try:
            expected_record = next(expected_iter)
            expected_count += 1
        except StopIteration:
            expected_record = None

        if actual_record is None and expected_record is None:
            break
        if actual_record is None or expected_record is None:
            if len(differences) < max_differences:
                differences.append({
                    "index": max(actual_count, expected_count) - 1,
                    "object_index": None,
                    "field_path": None,
                    "field_index": None,
                    "stream_byte_position": None,
                    "compared_field": "record_count",
                    "expected": expected_count if expected_record is None else expected_count + 1,
                    "actual": actual_count if actual_record is None else actual_count + 1,
                })
            continue

        index = actual_count - 1
        actual_norm = normalized(actual_record)
        expected_norm = normalized(expected_record)
        for field in COMPARE_FIELDS:
            if field in ignored:
                continue
            if actual_norm[field] != expected_norm[field]:
                differences.append(difference_record(
                    actual_record, expected_record, index, field,
                    expected_norm[field], actual_norm[field]))
                if len(differences) >= max_differences:
                    return {
                        "actual_count": actual_count,
                        "expected_count": expected_count,
                        "difference_count": len(differences),
                        "differences": differences,
                        "truncated": True,
                    }

    if actual_count != expected_count and not any(
            item.get("compared_field") == "record_count"
            for item in differences):
        differences.append({
            "index": -1,
            "object_index": None,
            "field_path": None,
            "field_index": None,
            "stream_byte_position": None,
            "compared_field": "record_count",
            "expected": expected_count,
            "actual": actual_count,
        })

    return {
        "actual_count": actual_count,
        "expected_count": expected_count,
        "difference_count": len(differences),
        "differences": differences[:max_differences],
        "truncated": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actual", required=True)
    parser.add_argument("--reference", help="whole-read reference JSONL")
    parser.add_argument("--other", help="second run JSONL for consistency")
    parser.add_argument("--report", required=True)
    parser.add_argument("--max-differences", type=int, default=200)
    parser.add_argument("--ignore-fields", default="",
                        help="comma-separated fields to ignore")
    args = parser.parse_args()
    ignore_fields = {item.strip() for item in args.ignore_fields.split(",") if item.strip()}

    if args.reference:
        mode = "reference"
        comparison = compare_files(args.actual, args.reference,
                                   args.max_differences, ignore_fields)
    elif args.other:
        mode = "repeat"
        comparison = compare_files(args.actual, args.other,
                                   args.max_differences, ignore_fields)
    else:
        parser.error("either --reference or --other is required")

    report = {
        "schema": "court-record-comparison/v1",
        "mode": mode,
        "pass": comparison["difference_count"] == 0,
        "actual_count": comparison["actual_count"],
        "expected_count": comparison["expected_count"],
        "difference_count": comparison["difference_count"],
        "differences": comparison["differences"],
        "truncated": comparison.get("truncated", False),
    }
    Path(args.report).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    print(json.dumps({
        "pass": report["pass"],
        "mode": mode,
        "actual_count": report["actual_count"],
        "expected_count": report["expected_count"],
        "difference_count": report["difference_count"],
        "report": args.report,
    }, ensure_ascii=False))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
