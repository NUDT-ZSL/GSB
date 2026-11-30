#!/usr/bin/env python3
"""Generate deterministic local intermediate tensors and classifier weights."""

from __future__ import annotations

import argparse

from signlang_fusion.data import generate_samples


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="data/generated")
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument(
        "--force",
        action="store_true",
        help="regenerate arrays even when the manifest already exists",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    manifest = generate_samples(args.output_dir, seed=args.seed, force=args.force)
    print(
        f"generated {len(manifest['layers'])} layers with seed {manifest['seed']} "
        f"at {args.output_dir}"
    )


if __name__ == "__main__":
    main()
