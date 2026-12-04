#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from wind_archive.errors import ArchiveError
from wind_archive.generator import (
    GenerateConfig,
    generate_archive,
    parse_integer_range,
    parse_named_span,
)
from wind_archive.io_utils import write_json


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate a deterministic wind-load sharded archive image."
    )
    parser.add_argument("--seed", type=int, default=20261205)
    parser.add_argument("--blade-range", default="1:12", help="inclusive START:END")
    parser.add_argument("--point-range", default="P01:P06", help="inclusive START:END")
    parser.add_argument("--start-time", default="2026-01-01T00:00:00Z")
    parser.add_argument("--end-time", default="2026-01-03T00:00:00Z")
    parser.add_argument("--versions", type=int, default=3)
    parser.add_argument("--tombstone-ratio", type=float, default=0.25)
    parser.add_argument("--shards", type=int, default=5)
    parser.add_argument(
        "--unavailable-shards",
        default="shard-03",
        help="comma-separated shard ids; pass an empty string for none",
    )
    parser.add_argument("--unavailable-status", default="timeout")
    parser.add_argument(
        "--unavailable-reason", default="simulated shard timeout"
    )
    parser.add_argument(
        "--output-dir", default="data/sample", help="writes shards.json and query.json"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        blade_start, blade_end = parse_integer_range(args.blade_range, "blade-range")
        point_start, point_end = parse_named_span(
            args.point_range, "point-range"
        )
        unavailable = tuple(
            item.strip()
            for item in args.unavailable_shards.split(",")
            if item.strip()
        )
        config = GenerateConfig(
            seed=args.seed,
            blade_start=blade_start,
            blade_end=blade_end,
            point_start=point_start,
            point_end=point_end,
            time_start=args.start_time,
            time_end=args.end_time,
            versions=args.versions,
            tombstone_ratio=args.tombstone_ratio,
            shard_count=args.shards,
            unavailable_shards=unavailable,
            unavailable_status=args.unavailable_status,
            unavailable_reason=args.unavailable_reason,
        )
        image, query = generate_archive(config)
        output_dir = Path(args.output_dir)
        write_json(output_dir / "shards.json", image)
        write_json(output_dir / "query.json", query)
    except ArchiveError as exc:
        parser.error(str(exc))
    print(
        f"generated {output_dir / 'shards.json'} and {output_dir / 'query.json'} "
        f"({sum(len(shard['records']) for shard in image['shards'])} records)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

