"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .generate import (
    DEFAULT_DIM,
    DEFAULT_FRAME_COUNT,
    DEFAULT_ROWS,
    DEFAULT_SEED,
    generate_dataset,
)
from .verify import all_in_one, lookup, run_one, verify


def _capacities(value: str) -> list[int]:
    try:
        values = [int(part.strip()) for part in value.split(",") if part.strip()]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "capacities must be comma-separated positive integers"
        ) from exc
    if not values or any(item <= 0 for item in values):
        raise argparse.ArgumentTypeError("capacities must be positive")
    return sorted(set(values))


def _print(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic pose-keypoint Gather/Scatter-Add operator"
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser(
        "generate", help="generate a seeded local input dataset"
    )
    generate.add_argument("--out-dir", type=Path, required=True)
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--frame-count", type=int, default=DEFAULT_FRAME_COUNT)
    generate.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    generate.add_argument("--dim", type=int, default=DEFAULT_DIM)

    analyze = subparsers.add_parser(
        "analyze", help="run one partitioned reduction and reference check"
    )
    analyze.add_argument("--manifest", type=Path, required=True)
    analyze.add_argument("--chunk-capacity", type=int, required=True)
    analyze.add_argument("--output-dir", type=Path, required=True)

    verify_parser = subparsers.add_parser(
        "verify", help="reference, constructed samples, and reproducibility checks"
    )
    verify_parser.add_argument("--manifest", type=Path, required=True)
    verify_parser.add_argument("--output-dir", type=Path, required=True)
    verify_parser.add_argument("--capacities", type=_capacities, default=[3, 7, 17])

    all_parser = subparsers.add_parser(
        "all", help="generate inputs and run the complete acceptance suite"
    )
    all_parser.add_argument(
        "--output-dir", type=Path, default=Path("artifacts/archery_demo")
    )
    all_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    all_parser.add_argument("--frame-count", type=int, default=DEFAULT_FRAME_COUNT)
    all_parser.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    all_parser.add_argument("--dim", type=int, default=DEFAULT_DIM)
    all_parser.add_argument("--capacities", type=_capacities, default=[3, 7, 17])

    lookup_parser = subparsers.add_parser(
        "lookup", help="query persisted block provenance for one frame/keypoint"
    )
    lookup_parser.add_argument("--result-dir", type=Path, required=True)
    lookup_parser.add_argument("--frame-id", type=int, required=True)
    lookup_parser.add_argument("--index", type=int, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args.command = "all"
        args.output_dir = Path("artifacts/archery_demo")
        args.seed = DEFAULT_SEED
        args.frame_count = DEFAULT_FRAME_COUNT
        args.rows = DEFAULT_ROWS
        args.dim = DEFAULT_DIM
        args.capacities = [3, 7, 17]

    if args.command == "generate":
        generated = generate_dataset(
            args.out_dir,
            seed=args.seed,
            frame_count=args.frame_count,
            rows=args.rows,
            dim=args.dim,
        )
        _print(
            {
                "manifest_path": str(generated["manifest_path"]),
                "embedding_table_path": str(generated["table_path"]),
                "generation_stats_path": str(generated["stats_path"]),
                "stats": generated["stats"],
            }
        )
    elif args.command == "analyze":
        analysis, _reference, comparison = run_one(
            args.manifest,
            args.chunk_capacity,
            args.output_dir,
            write_outputs=True,
        )
        _print(
            {
                "status": comparison["status"],
                "output_dir": str(args.output_dir),
                "chunk_capacity": args.chunk_capacity,
                "block_count": len(analysis.processed_blocks),
                "reference_comparison": comparison,
            }
        )
    elif args.command == "verify":
        result = verify(
            args.manifest, args.output_dir, capacities=args.capacities
        )
        _print(
            {
                "status": result["status"],
                "acceptance": result["acceptance"],
                "run_ledger": str(Path(args.output_dir) / "run_ledger.json"),
                "summary": str(result["summary_path"]),
            }
        )
    elif args.command == "all":
        result = all_in_one(
            args.output_dir,
            capacities=args.capacities,
            seed=args.seed,
            frame_count=args.frame_count,
            rows=args.rows,
            dim=args.dim,
        )
        _print(
            {
                "status": result["status"],
                "output_dir": str(args.output_dir),
                "acceptance": result["acceptance"],
                "summary": str(result["summary_path"]),
            }
        )
    elif args.command == "lookup":
        _print(lookup(args.result_dir, args.frame_id, args.index))
    else:
        parser.error(f"unknown command: {args.command}")
    return 0
