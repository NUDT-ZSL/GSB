"""Command-line entry point for deterministic source generation."""

from __future__ import annotations

import argparse
from pathlib import Path

from dive_workbench.constants import DATA_DIR, DEFAULT_SEED
from dive_workbench.generator import generate_samples


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="integer seed")
    parser.add_argument(
        "--out",
        type=Path,
        default=DATA_DIR,
        help="output directory (default: data)",
    )
    parser.add_argument(
        "--no-overwrite",
        action="store_true",
        help="refuse to clean an existing output directory",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    manifest = generate_samples(args.seed, args.out, overwrite=not args.no_overwrite)
    print(f"generated seed={manifest['seed']} at {args.out.resolve()}")
    for camera in manifest["cameras"]:
        print(f"  {camera}: {manifest['cameras'][camera]['frame_count']} frames")
    print(f"  truth: {manifest['truth_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
