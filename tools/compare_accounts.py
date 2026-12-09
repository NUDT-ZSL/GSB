#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

TOP_FIELDS = [
    "block_id",
    "cycle_id",
    "file_size",
    "verdict",
    "adaptation_state",
    "error_offset",
    "error_record_index",
    "segment",
    "declared_entry_count",
    "checked_entry_count",
    "stored_checksum",
    "computed_checksum",
]

ADAPTATION_FIELDS = [
    "magic_ok",
    "version_ok",
    "header_len_present",
    "header_len_declared",
    "entry_offset_declared",
    "entry_count_declared",
    "checksum_algorithm",
    "file_size",
    "fixed_header_available",
    "header_len_at_least_fixed",
    "header_len_four_byte_aligned",
    "entry_offset_matches_header_len",
    "entry_count_in_envelope",
    "checksum_available",
    "stored_checksum",
    "computed_checksum",
    "checksum_match",
    "reasons",
]


def load_jsonl(path: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                raise SystemExit(f"invalid JSON at {path}:{line_number}: {error}") from error
            block_id = record.get("block_id")
            if not block_id:
                raise SystemExit(f"missing block_id at {path}:{line_number}")
            if block_id in records:
                raise SystemExit(f"duplicate block_id {block_id} in {path}")
            records[block_id] = record
    return records


def compare_record(block_id: str, kernel: dict[str, Any], reference: dict[str, Any]) -> list[str]:
    differences: list[str] = []
    for field in TOP_FIELDS:
        if kernel.get(field) != reference.get(field):
            differences.append(
                f"{field}: kernel={kernel.get(field)!r} reference={reference.get(field)!r}"
            )
    kernel_adaptation = kernel.get("adaptation", {})
    reference_adaptation = reference.get("adaptation", {})
    for field in ADAPTATION_FIELDS:
        if kernel_adaptation.get(field) != reference_adaptation.get(field):
            differences.append(
                f"adaptation.{field}: kernel={kernel_adaptation.get(field)!r} "
                f"reference={reference_adaptation.get(field)!r}"
            )
    return [f"{block_id}: {difference}" for difference in differences]


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare tilecheck accounts with independent reference")
    parser.add_argument("--kernel", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--max-details", type=int, default=20)
    args = parser.parse_args()

    kernel_records = load_jsonl(Path(args.kernel))
    reference_records = load_jsonl(Path(args.reference))

    missing_in_kernel = sorted(set(reference_records) - set(kernel_records))
    extra_in_kernel = sorted(set(kernel_records) - set(reference_records))
    differences: list[str] = []
    for block_id in sorted(set(reference_records) & set(kernel_records)):
        differences.extend(
            compare_record(block_id, kernel_records[block_id], reference_records[block_id])
        )

    failed_blocks = set()
    for detail in differences:
        failed_blocks.add(detail.split(":", 1)[0])
    failed_blocks.update(missing_in_kernel)

    report = {
        "kernel": args.kernel,
        "reference": args.reference,
        "kernel_blocks": len(kernel_records),
        "reference_blocks": len(reference_records),
        "compared_blocks": len(set(reference_records) & set(kernel_records)),
        "difference_blocks": len(failed_blocks),
        "field_differences": len(differences),
        "missing_in_kernel": missing_in_kernel,
        "extra_in_kernel": extra_in_kernel,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    if differences:
        print("\nFirst differences:", file=sys.stderr)
        for detail in differences[: args.max_details]:
            print(detail, file=sys.stderr)
    if missing_in_kernel or extra_in_kernel or differences:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
