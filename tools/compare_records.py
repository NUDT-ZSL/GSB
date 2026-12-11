#!/usr/bin/env python3
"""Compare merged record JSONL files and localize the first differing byte."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


CORE_FIELDS = [
    "ordinal",
    "record_id",
    "observation_point",
    "path",
    "xpath",
    "record_range",
    "description_range",
    "content_range",
    "merged_text",
    "source_sequence",
    "source_ranges",
    "merge_source_sequence",
    "merge_source_ranges",
    "resolved_pending_ids",
    "status",
    "verdict",
    "reason_code",
    "reason_category",
    "tail_truncated",
    "empty_description",
]

SOURCE_FIELDS = [
    "kind",
    "text",
    "range",
    "token_range",
    "path",
    "attributes",
    "pending_id",
]


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as error:
                raise ValueError(f"{path}:{line_number}: invalid JSON: {error}") from error
    return records


def first_utf8_byte_difference(expected: str, actual: str) -> int:
    expected_bytes = expected.encode("utf-8")
    actual_bytes = actual.encode("utf-8")
    common = min(len(expected_bytes), len(actual_bytes))
    for offset in range(common):
        if expected_bytes[offset] != actual_bytes[offset]:
            return offset
    return common


def make_mismatch(record: dict[str, Any], field: str, expected: Any,
                  actual: Any, *, source_index: int | None = None) -> dict[str, Any]:
    mismatch: dict[str, Any] = {
        "record_id": record.get("record_id", ""),
        "ordinal": record.get("ordinal"),
        "observation_point": record.get("observation_point", ""),
        "field": field,
        "source_index": source_index,
        "first_diff_byte": None,
        "expected": expected,
        "actual": actual,
    }
    if field == "merged_text" and isinstance(expected, str) and isinstance(actual, str):
        mismatch["first_diff_byte"] = first_utf8_byte_difference(expected, actual)
    return mismatch


def compare_records(reference: list[dict[str, Any]],
                     actual: list[dict[str, Any]],
                     ignore_fields: set[str] | None = None
                     ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    ignore_fields = ignore_fields or set()
    mismatches: list[dict[str, Any]] = []
    ref_by_id = {record.get("record_id"): record for record in reference}
    act_by_id = {record.get("record_id"): record for record in actual}

    ref_order = [record.get("record_id") for record in reference]
    act_order = [record.get("record_id") for record in actual]
    if ref_order != act_order:
        mismatches.append({
            "record_id": None,
            "ordinal": None,
            "observation_point": "",
            "field": "record_order",
            "source_index": None,
            "first_diff_byte": None,
            "expected": ref_order,
            "actual": act_order,
        })

    for record_id, expected in ref_by_id.items():
        actual_record = act_by_id.get(record_id)
        if actual_record is None:
            mismatches.append(make_mismatch(expected, "record_present", True, False))
            continue

        for field in CORE_FIELDS:
            if field in ignore_fields:
                continue
            if expected.get(field) != actual_record.get(field):
                mismatches.append(
                    make_mismatch(expected, field, expected.get(field), actual_record.get(field))
                )

        expected_sources = expected.get("sources", [])
        actual_sources = actual_record.get("sources", [])
        if len(expected_sources) != len(actual_sources):
            mismatches.append(make_mismatch(
                expected, "sources.length", len(expected_sources), len(actual_sources)
            ))
        for index, (expected_source, actual_source) in enumerate(
                zip(expected_sources, actual_sources)):
            for field in SOURCE_FIELDS:
                if expected_source.get(field) != actual_source.get(field):
                    mismatches.append(make_mismatch(
                        expected, f"sources[{index}].{field}",
                        expected_source.get(field), actual_source.get(field),
                        source_index=index,
                    ))

    for record_id in act_by_id:
        if record_id not in ref_by_id:
            mismatches.append(make_mismatch(act_by_id[record_id], "record_present",
                                            False, True))

    differing_records = {item["record_id"] for item in mismatches if item.get("record_id")}
    summary = {
        "reference_records": len(reference),
        "actual_records": len(actual),
        "mismatch_count": len(mismatches),
        "differing_record_count": len(differing_records),
        "zero_difference": not mismatches,
        "first_mismatch": mismatches[0] if mismatches else None,
    }
    return summary, mismatches


def compare_files(reference_path: str | Path, actual_path: str | Path,
                  mismatches_path: str | Path | None = None,
                  report_path: str | Path | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    summary, mismatches = compare_records(load_jsonl(reference_path),
                                          load_jsonl(actual_path))
    summary["reference_path"] = str(reference_path)
    summary["actual_path"] = str(actual_path)
    if mismatches_path is not None:
        with Path(mismatches_path).open("w", encoding="utf-8", newline="\n") as handle:
            for mismatch in mismatches:
                handle.write(json.dumps(mismatch, ensure_ascii=False, separators=(",", ":")))
                handle.write("\n")
    if report_path is not None:
        Path(report_path).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")
    return summary, mismatches


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--actual", required=True)
    parser.add_argument("--mismatches")
    parser.add_argument("--report")
    args = parser.parse_args()
    summary, _ = compare_files(args.reference, args.actual, args.mismatches, args.report)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["zero_difference"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
