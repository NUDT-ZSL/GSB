#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from ceramic_restoration.generator import generate_sample


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a deterministic ceramic scan sample")
    parser.add_argument("--out", default="artifacts/sample", help="output directory")
    parser.add_argument("--seed", type=int, default=None, help="override deterministic seed")
    args = parser.parse_args()

    config = None
    if args.seed is not None:
        from ceramic_restoration.config import clone_config

        config = clone_config()
        config["seed"] = args.seed

    manifest = generate_sample(Path(args.out), config)
    print(f"generated sample: {Path(args.out).resolve()}")
    print(f"seed: {manifest['seed']}")
    print(f"mesh: {manifest['mesh']['vertex_count']} vertices, {manifest['mesh']['face_count']} faces")
    print(f"content sha256: {manifest['content_sha256']}")


if __name__ == "__main__":
    main()
