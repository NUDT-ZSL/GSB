#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from wwtp_http.config import (
    DEFAULT_DATA_DIR,
    PERIOD_DAYS,
    PERIOD_START,
    SAMPLE_INTERVAL_MINUTES,
    SEED,
    STATIONS,
)
from wwtp_http.dataset import generate_dataset, validate_dataset


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate the deterministic wastewater monitoring dataset and manifest."
    )
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--days", type=int, default=PERIOD_DAYS)
    parser.add_argument(
        "--interval-minutes", type=int, default=SAMPLE_INTERVAL_MINUTES
    )
    parser.add_argument(
        "--stations",
        default=",".join(STATIONS),
        help="Comma-separated station identifiers.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify an existing dataset instead of regenerating it.",
    )
    parser.add_argument("--json", action="store_true", help="Print a JSON summary.")
    args = parser.parse_args()

    if args.check:
        errors = validate_dataset(args.data_dir)
        summary = {
            "status": "ok" if not errors else "error",
            "data_dir": str(args.data_dir),
            "errors": errors,
        }
        if args.json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print(f"dataset: {args.data_dir}")
            print(f"status: {summary['status']}")
            for error in errors:
                print(f"error: {error}")
        return 0 if not errors else 1

    stations = tuple(
        station.strip() for station in args.stations.split(",") if station.strip()
    )
    if not stations:
        parser.error("--stations must contain at least one identifier")

    dataset = generate_dataset(
        args.data_dir,
        seed=args.seed,
        stations=stations,
        period_start=PERIOD_START,
        days=args.days,
        interval_minutes=args.interval_minutes,
    )
    errors = validate_dataset(args.data_dir)
    if errors:
        for error in errors:
            print(f"error: {error}", file=sys.stderr)
        return 1

    summary = {
        "status": "ok",
        "data_dir": str(args.data_dir),
        "dataset_version": dataset.version,
        "seed": dataset.manifest["seed"],
        "record_count": dataset.manifest["record_count"],
        "stations": dataset.stations,
        "period": dataset.period,
        "files": {
            name: {
                "length": entry["length"],
                "etag": entry["etag"],
                "media_type": entry["media_type"],
                "content_encoding": entry["content_encoding"],
            }
            for name, entry in dataset.files.items()
        },
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"dataset: {args.data_dir}")
        print(f"version: {dataset.version}")
        print(f"seed: {dataset.manifest['seed']}")
        print(
            f"records: {dataset.manifest['record_count']} "
            f"across {len(dataset.stations)} stations"
        )
        for name, entry in dataset.files.items():
            print(
                f"{name}: {entry['length']} bytes, {entry['media_type']}, "
                f"{entry['content_encoding']}, ETag {entry['etag']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
