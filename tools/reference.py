#!/usr/bin/env python3
"""Independent whole-segment reference for facility snapshot streams.

This implementation deliberately uses ordinary Python byte/string parsing and
never links or imports the C++ kernel. It is the oracle for chunked replay.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


SCHEMA = "facility-kernel-result/1"
EXPECTED_FIELDS = ("ID", "D", "H", "C", "S", "N")


def parse_record(line: bytes) -> dict[str, Any]:
    text = line.decode("utf-8")
    segments = text.split("|")
    if len(segments) != 7 or segments[0] != "FAC/1":
        raise ValueError("bad FAC/1 record framing")

    values: dict[str, str] = {}
    for key, segment in zip(EXPECTED_FIELDS, segments[1:]):
        prefix = key + "="
        if not segment.startswith(prefix):
            raise ValueError(f"missing {key} field label")
        value = segment[len(prefix):]
        if not value:
            raise ValueError(f"empty {key} field")
        values[key] = value

    capacity_text = values["C"]
    if not capacity_text.isdigit():
        raise ValueError("invalid capacity")

    return {
        "id": values["ID"],
        "district": values["D"],
        "open_hours": values["H"],
        "capacity": int(capacity_text),
        "status": values["S"],
        "name": values["N"],
    }


def parse_snapshot(data: bytes, status_filter: str = "OPEN") -> dict[str, Any]:
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()

    facilities: dict[str, dict[str, Any]] = {}
    parse_errors: list[str] = []
    physical_records = 0
    valid_records = 0
    duplicate_records = 0
    invalid_records = 0
    conflicting_duplicates = 0

    for line in lines:
        physical_records += 1
        try:
            record = parse_record(line)
        except (UnicodeDecodeError, ValueError) as error:
            invalid_records += 1
            if len(parse_errors) < 16:
                preview = line[:128].decode("utf-8", errors="replace")
                parse_errors.append(f"{error}: {preview}")
            continue

        valid_records += 1
        facility_id = record["id"]
        if facility_id in facilities:
            duplicate_records += 1
            if facilities[facility_id] != record:
                conflicting_duplicates += 1
        else:
            facilities[facility_id] = record

    candidates = [
        record
        for record in facilities.values()
        if not status_filter or record["status"] == status_filter
    ]
    candidates.sort(key=lambda record: record["id"])

    district_map: dict[str, dict[str, int]] = {}
    status_map: dict[str, int] = {}
    for record in facilities.values():
        district = district_map.setdefault(
            record["district"],
            {
                "district": record["district"],
                "all_facility_count": 0,
                "total_capacity": 0,
                "candidate_facility_count": 0,
                "available_slots": 0,
            },
        )
        district["all_facility_count"] += 1
        district["total_capacity"] += record["capacity"]
        if not status_filter or record["status"] == status_filter:
            district["candidate_facility_count"] += 1
            district["available_slots"] += record["capacity"]

        status_map[record["status"]] = status_map.get(record["status"], 0) + 1

    district_stats = sorted(
        district_map.values(), key=lambda item: item["district"]
    )
    status_counts = [
        {"status": status, "unique_facility_count": count}
        for status, count in sorted(status_map.items())
    ]

    return {
        "schema": SCHEMA,
        "abi_version": 1,
        "status_filter": status_filter,
        "counts": {
            "bytes_processed": len(data),
            "physical_records": physical_records,
            "valid_records": valid_records,
            "unique_facilities": len(facilities),
            "duplicate_records": duplicate_records,
            "invalid_records": invalid_records,
            "conflicting_duplicates": conflicting_duplicates,
            "candidate_facilities": len(candidates),
            "district_count": len(district_stats),
            "status_filter_matched": len(candidates),
        },
        "candidates": candidates,
        "district_stats": district_stats,
        "status_filter_result": {
            "requested_status": status_filter,
            "matched_count": len(candidates),
            "facility_ids": [record["id"] for record in candidates],
        },
        "status_counts": status_counts,
        "diagnostics": {
            "parse_error_count": invalid_records,
            "parse_errors": parse_errors,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--status-filter", default="OPEN")
    args = parser.parse_args()

    data = args.stream.read_bytes()
    result = parse_snapshot(data, args.status_filter)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    counts = result["counts"]
    print(
        f"reference {args.stream}: unique={counts['unique_facilities']} "
        f"candidates={counts['candidate_facilities']} "
        f"duplicates={counts['duplicate_records']} "
        f"invalid={counts['invalid_records']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
