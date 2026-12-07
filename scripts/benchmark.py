#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from plankton_compression.benchmark import benchmark_model_artifacts
from plankton_compression.config import DEFAULT_ARTIFACT_ROOT, DatasetConfig, pipeline_id_for
from plankton_compression.dataset import load_manifest, manifest_samples
from plankton_compression.db import ExperimentDB


def main() -> int:
    parser = argparse.ArgumentParser(description="HTTP batch benchmark across model artifacts")
    parser.add_argument("--dataset-dir", default=str(DEFAULT_ARTIFACT_ROOT / "dataset"))
    parser.add_argument("--model-dir", default=str(DEFAULT_ARTIFACT_ROOT / "models"))
    parser.add_argument("--db-path", default=str(DEFAULT_ARTIFACT_ROOT / "db" / "experiments.db"))
    parser.add_argument("--pipeline-id")
    parser.add_argument("--batch-sizes", default="1,4,8,16")
    parser.add_argument("--batch-count", type=int, default=8)
    parser.add_argument("--images", type=int, default=32)
    args = parser.parse_args()
    dataset_dir = Path(args.dataset_dir)
    model_dir = Path(args.model_dir)
    val_manifest = load_manifest(dataset_dir / "val")
    dataset_config = DatasetConfig.from_dict(val_manifest["config"])
    pipeline_id = args.pipeline_id or pipeline_id_for(dataset_config)
    paths = [
        sample["absolute_path"]
        for sample in manifest_samples(val_manifest, dataset_dir / "val")[: args.images]
    ]
    db = ExperimentDB(args.db_path)
    artifacts = [
        {
            "label": label,
            "model_path": str(model_dir / filename),
            "dataset_id": val_manifest["dataset_id"],
        }
        for label, filename in (
            ("baseline", "baseline.pt"),
            ("quantized", "quantized_int8.pt"),
            ("distilled", "distilled_int8.pt"),
        )
    ]
    batch_sizes = tuple(
        int(value)
        for value in args.batch_sizes.split(",")
        if int(value) <= len(paths)
    )
    if not batch_sizes:
        raise SystemExit("no requested batch size fits within the available images")
    benchmark_model_artifacts(
        artifacts,
        paths,
        db,
        pipeline_id=pipeline_id,
        batch_sizes=batch_sizes,
        batch_count=args.batch_count,
        max_batch_size=max(batch_sizes),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
