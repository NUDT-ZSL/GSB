#!/usr/bin/env python3
"""CLI entry point for the geothermal key/value document storage kernel."""

from __future__ import annotations

import argparse
import json
import sys

from geokv.generator import DEFAULT_RECORD_COUNT, DEFAULT_SEED
from geokv.runner import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministic geothermal telemetry/alarm document store with "
            "version resolution, immutable segments and crash recovery."
        )
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--record-count", type=int, default=DEFAULT_RECORD_COUNT)
    parser.add_argument("--flush-threshold", type=int, default=4)
    parser.add_argument("--segment-size-limit", type=int, default=900)
    parser.add_argument(
        "--crash-seq",
        type=int,
        default=None,
        help="write sequence immediately after which the storage process is interrupted",
    )
    parser.add_argument("--output-dir", default="sample_output")
    parser.add_argument("--data-dir", default="store_data")
    parser.add_argument("--state-filename", default="state.json")
    parser.add_argument(
        "--repair-demo-segment",
        type=int,
        default=None,
        help="segment id whose state digest is intentionally altered before restart",
    )
    parser.add_argument(
        "--no-repair-demo",
        action="store_false",
        dest="repair_demo",
        help="do not alter a copied state manifest during the restart check",
    )
    parser.set_defaults(repair_demo=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = run_pipeline(
            output_dir=args.output_dir,
            data_dir=args.data_dir,
            seed=args.seed,
            record_count=args.record_count,
            flush_threshold=args.flush_threshold,
            segment_size_limit=args.segment_size_limit,
            crash_seq=args.crash_seq,
            repair_demo=args.repair_demo,
            repair_demo_segment=args.repair_demo_segment,
            state_filename=args.state_filename,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    return 0 if result["summary"]["acceptance_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
