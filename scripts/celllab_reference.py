#!/usr/bin/env python3
"""Independent technician-style recalculation for celllab CSV bundles.

This reference deliberately uses plain Python csv/dict aggregation and is kept
separate from the C++ kernel.  It implements the documented canonical formula:

    adjusted_count = count * dilution_factor * scale_factor
    capacity       = effective_area * effective_fields
    ratio          = adjusted_count / capacity
    plate ratio    = sum(adjusted_count) / sum(capacity)
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path


def read_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def number(row: dict[str, str], *names: str, default: float = 0.0) -> float:
    for name in names:
        if name in row and row[name] not in (None, ""):
            try:
                return float(row[name])
            except ValueError:
                return default
    return default


def integer(row: dict[str, str], *names: str, default: int = 0) -> int:
    return int(number(row, *names, default=float(default)))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    base = args.input if args.input.is_dir() else args.input.parent
    rows = read_rows(base / "observations.csv")
    merge_rows = read_rows(base / "merges.csv")

    plate_agg: dict[tuple[str, str], dict[str, float]] = defaultdict(
        lambda: {"adjusted": 0.0, "capacity": 0.0, "raw": 0.0, "records": 0}
    )
    well_agg: dict[tuple[str, str, str], dict[str, float]] = defaultdict(
        lambda: {"adjusted": 0.0, "capacity": 0.0, "raw": 0.0, "records": 0}
    )
    scheme_agg: dict[str, dict[str, float]] = defaultdict(
        lambda: {"adjusted": 0.0, "capacity": 0.0, "raw": 0.0, "records": 0}
    )
    total_raw = 0

    def consume(row: dict[str, str], merge: bool = False) -> None:
        nonlocal total_raw
        plate = row.get("plate_id") or row.get("target_plate_id") or ""
        well = row.get("well_id") or row.get("target_well_id") or ""
        scheme = row.get("scheme_id") or ("S02_BOUNDARY_MERGE" if merge else "")
        count = integer(row, "count", "cell_count", "proliferation_count")
        area = number(row, "area", "effective_area", "well_area")
        fields = number(row, "fields", "effective_fields", "field_count")
        dilution = number(row, "dilution_factor", "dilution_weight", default=1.0)
        scale = number(row, "scale_factor", "scale_multiplier", default=1.0)
        adjusted = count * dilution * scale
        capacity = area * fields
        total_raw += count

        plate_key = (plate, scheme)
        plate_agg[plate_key]["adjusted"] += adjusted
        plate_agg[plate_key]["capacity"] += capacity
        plate_agg[plate_key]["raw"] += count
        plate_agg[plate_key]["records"] += 1

        well_key = (plate, well, scheme)
        well_agg[well_key]["adjusted"] += adjusted
        well_agg[well_key]["capacity"] += capacity
        well_agg[well_key]["raw"] += count
        well_agg[well_key]["records"] += 1

        scheme_agg[scheme]["adjusted"] += adjusted
        scheme_agg[scheme]["capacity"] += capacity
        scheme_agg[scheme]["raw"] += count
        scheme_agg[scheme]["records"] += 1

    for row in rows:
        consume(row)
    for row in merge_rows:
        consume(row, merge=True)

    plate_scheme = {
        f"{plate}|{scheme}": {
            "plate_id": plate,
            "scheme_id": scheme,
            "ratio": agg["adjusted"] / agg["capacity"] if agg["capacity"] > 0 else 0.0,
            "adjusted_sum": agg["adjusted"],
            "capacity_sum": agg["capacity"],
            "records": int(agg["records"]),
        }
        for (plate, scheme), agg in sorted(plate_agg.items())
    }
    well_scheme = [
        {
            "plate_id": plate,
            "well_id": well,
            "scheme_id": scheme,
            "ratio": agg["adjusted"] / agg["capacity"] if agg["capacity"] > 0 else 0.0,
            "adjusted_sum": agg["adjusted"],
            "capacity_sum": agg["capacity"],
        }
        for (plate, well, scheme), agg in sorted(well_agg.items())
    ]
    scheme_summary = {
        scheme: {
            "scheme_id": scheme,
            "ratio": agg["adjusted"] / agg["capacity"] if agg["capacity"] > 0 else 0.0,
            "adjusted_total": agg["adjusted"],
            "capacity_total": agg["capacity"],
            "records": int(agg["records"]),
        }
        for scheme, agg in sorted(scheme_agg.items())
    }

    result = {
        "schema": "celllab-independent-reference/1",
        "total_raw_count": total_raw,
        "plate_scheme": plate_scheme,
        "well_scheme": well_scheme,
        "scheme_summary": scheme_summary,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                       encoding="utf-8")
    print(f"reference rows={len(rows) + len(merge_rows)} plate_scheme={len(plate_scheme)} "
          f"out={args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
