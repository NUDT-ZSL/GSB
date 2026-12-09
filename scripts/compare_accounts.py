#!/usr/bin/env python3
"""Compare real split-run account JSONL with whole-stream truth JSONL.

This is an external comparator: it only reads files produced by ocean_cli and
the independent whole-stream truth command. It does not import the kernel.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def read_jsonl(path: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise SystemExit(f"{path}:{line_number}: invalid JSON: {exc}") from exc
            rows.append(row)
    return rows


def record_sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        int(row.get("doc_index", -1)),
        int(row.get("open_offset", -1)),
        int(row.get("depth", -1)),
        int(row.get("key_start", -1)),
        int(row.get("key_end", -1)),
        int(row.get("object_id", -1)),
        str(row.get("key_path", "")),
    )


def pending_sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        int(row.get("doc_index", -1)),
        int(row.get("open_offset", -1)),
        int(row.get("depth", -1)),
        int(row.get("key_start", -1)),
        int(row.get("key_end", -1)),
        int(row.get("object_id", -1)),
    )


def compare_lists(
    actual: list[dict[str, Any]],
    truth: list[dict[str, Any]],
    sort_key,
    label: str,
    max_examples: int = 20,
) -> tuple[int, list[dict[str, Any]]]:
    actual_sorted = sorted(actual, key=sort_key)
    truth_sorted = sorted(truth, key=sort_key)
    differences: list[dict[str, Any]] = []
    total_differences = 0
    count = max(len(actual_sorted), len(truth_sorted))

    for index in range(count):
        actual_row = actual_sorted[index] if index < len(actual_sorted) else None
        truth_row = truth_sorted[index] if index < len(truth_sorted) else None
        if actual_row == truth_row:
            continue
        total_differences += 1
        field_diffs: dict[str, dict[str, Any]] = {}
        keys = set()
        if actual_row:
            keys.update(actual_row.keys())
        if truth_row:
            keys.update(truth_row.keys())
        for key in sorted(keys):
            if (actual_row or {}).get(key) != (truth_row or {}).get(key):
                field_diffs[key] = {
                    "actual": (actual_row or {}).get(key),
                    "truth": (truth_row or {}).get(key),
                }
        differences.append(
            {
                "kind": label,
                "index_sorted": index,
                "field_differences": field_diffs,
                "actual": actual_row,
                "truth": truth_row,
            }
        )
        if len(differences) >= max_examples:
            break
    return total_differences, differences


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--actual", required=True)
    parser.add_argument("--truth", required=True)
    parser.add_argument("--actual-pending")
    parser.add_argument("--truth-pending")
    parser.add_argument("--report")
    args = parser.parse_args()

    actual_records = read_jsonl(args.actual)
    truth_records = read_jsonl(args.truth)
    record_diff_total, record_examples = compare_lists(
        actual_records, truth_records, record_sort_key, "record"
    )

    pending_diff_count = 0
    pending_examples: list[dict[str, Any]] = []
    if args.actual_pending and args.truth_pending:
        actual_pending = read_jsonl(args.actual_pending)
        truth_pending = read_jsonl(args.truth_pending)
        pending_diff_total, pending_examples = compare_lists(
            actual_pending, truth_pending, pending_sort_key, "pending"
        )

    result = {
        "actual_records": len(actual_records),
        "truth_records": len(truth_records),
        "record_differences": record_diff_total,
        "record_examples_capped": record_examples,
        "actual_pending": None,
        "truth_pending": None,
        "pending_differences": pending_diff_total,
        "pending_examples_capped": pending_examples,
        "pass": record_diff_total == 0 and pending_diff_total == 0,
    }
    if args.actual_pending and args.truth_pending:
        result["actual_pending"] = len(read_jsonl(args.actual_pending))
        result["truth_pending"] = len(read_jsonl(args.truth_pending))

    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=False)
    if args.report:
        Path(args.report).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
