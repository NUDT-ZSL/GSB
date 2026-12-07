#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from plankton_compression.config import DatasetConfig, DEFAULT_ARTIFACT_ROOT
from plankton_compression.dataset import generate_dataset


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the deterministic synthetic dataset")
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument("--num-classes", type=int, default=10)
    parser.add_argument("--train-per-class", type=int, default=150)
    parser.add_argument("--val-per-class", type=int, default=40)
    parser.add_argument("--image-size", type=int, default=48)
    parser.add_argument("--output", default=str(DEFAULT_ARTIFACT_ROOT / "dataset"))
    args = parser.parse_args()
    config = DatasetConfig(
        seed=args.seed,
        num_classes=args.num_classes,
        train_per_class=args.train_per_class,
        val_per_class=args.val_per_class,
        image_size=args.image_size,
    )
    manifests = generate_dataset(config, args.output, force=True)
    for split, manifest in manifests.items():
        print(
            f"{split}: {manifest['num_samples']} samples "
            f"dataset_id={manifest['dataset_id']} "
            f"manifest_sha256={manifest['manifest_sha256']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
