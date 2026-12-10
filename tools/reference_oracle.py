#!/usr/bin/env python3
"""Independent exact weighted aggregation of a count ledger."""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path


def parse_flag(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "t", "yes", "y", "是", "有"}


def analyze(path: Path) -> dict:
    numerators: dict[tuple[str, str], Fraction] = defaultdict(Fraction)
    denominators: dict[str, Fraction] = defaultdict(Fraction)
    counts: dict[tuple[str, str], int] = defaultdict(int)
    rows_seen = 0
    rows_included = 0
    duplicates = 0
    missing = 0

    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {
            "station",
            "voyage",
            "category",
            "length_bin",
            "effective_length",
            "count",
            "duplicate",
            "missing",
        }
        if not required.issubset(reader.fieldnames or []):
            raise SystemExit(f"ledger missing header fields: {required}")
        for row in reader:
            rows_seen += 1
            if parse_flag(row["duplicate"]):
                duplicates += 1
                continue
            if parse_flag(row["missing"]):
                missing += 1
            length = Fraction(row["effective_length"].strip())
            count = int(row["count"])
            weight = length * count
            numerators[(row["station"], row["category"])] += weight
            denominators[row["station"]] += weight
            counts[(row["station"], row["category"])] += count
            rows_included += 1

    stations: dict[str, dict] = {}
    overall_numerators: dict[str, Fraction] = defaultdict(Fraction)
    overall_denominator = Fraction(0)
    for (station, category), numerator in sorted(numerators.items()):
        denominator = denominators[station]
        if denominator <= 0:
            continue
        proportion = numerator / denominator
        stations.setdefault(station, {"station": station, "categories": []})
        stations[station]["categories"].append(
            {
                "category": category,
                "count": counts[(station, category)],
                "numerator": str(numerator),
                "denominator": str(denominator),
                "proportion": float(proportion),
            }
        )
        overall_numerators[category] += numerator

    overall_denominator = sum(denominators.values(), Fraction(0))

    for station in stations.values():
        station["categories"].sort(key=lambda item: item["category"])

    overall = []
    if overall_denominator > 0:
        for category, numerator in sorted(overall_numerators.items()):
            overall.append(
                {
                    "category": category,
                    "numerator": str(numerator),
                    "denominator": str(overall_denominator),
                    "proportion": float(numerator / overall_denominator),
                }
            )

    return {
        "source": str(path),
        "rows_seen": rows_seen,
        "rows_included": rows_included,
        "duplicate_suppressed": duplicates,
        "missing_flagged": missing,
        "stations": [stations[key] for key in sorted(stations)],
        "overall": {
            "denominator": str(overall_denominator),
            "categories": overall,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = analyze(args.ledger)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "rows": result["rows_seen"],
                "included": result["rows_included"],
                "stations": len(result["stations"]),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
