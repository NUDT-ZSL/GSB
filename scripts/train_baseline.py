#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from plankton_compression.config import (
    DEFAULT_ARTIFACT_ROOT,
    DatasetConfig,
    ModelConfig,
    pipeline_id_for,
)
from plankton_compression.dataset import load_manifest
from plankton_compression.db import ExperimentDB
from plankton_compression.pipeline import evaluate_stage, train_baseline


def main() -> int:
    parser = argparse.ArgumentParser(description="Train and evaluate the baseline CNN")
    parser.add_argument("--dataset-dir", default=str(DEFAULT_ARTIFACT_ROOT / "dataset"))
    parser.add_argument("--model-dir", default=str(DEFAULT_ARTIFACT_ROOT / "models"))
    parser.add_argument("--db-path", default=str(DEFAULT_ARTIFACT_ROOT / "db" / "experiments.db"))
    parser.add_argument("--epochs", type=int, default=16)
    parser.add_argument("--pipeline-id")
    args = parser.parse_args()
    dataset_dir = Path(args.dataset_dir)
    train_manifest = load_manifest(dataset_dir / "train")
    val_manifest = load_manifest(dataset_dir / "val")
    dataset_config = DatasetConfig.from_dict(train_manifest["config"])
    model_config = ModelConfig.matching_dataset(dataset_config)
    pipeline_id = args.pipeline_id or pipeline_id_for(dataset_config)
    db = ExperimentDB(args.db_path)
    model_dir = Path(args.model_dir)
    model, document = train_baseline(
        dataset_config,
        model_config,
        train_manifest,
        dataset_dir / "train",
        val_manifest,
        dataset_dir / "val",
        model_dir / "baseline.pt",
        epochs=args.epochs,
        seed=dataset_config.seed,
    )
    evaluation, _ = evaluate_stage(
        model,
        stage="baseline",
        model_id=document["model_id"],
        model_path=model_dir / "baseline.pt",
        model_size_bytes=document["artifact_size_bytes"],
        manifest=val_manifest,
        split_dir=dataset_dir / "val",
        db=db,
        pipeline_id=pipeline_id,
        extra_metrics={"training": document["meta"]},
        training_history=document["meta"]["history"],
    )
    print(
        f"model_id={document['model_id']} accuracy={evaluation['accuracy']:.4f} "
        f"latency={evaluation['avg_latency_ms']:.3f}ms size={document['artifact_size_bytes']}B"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
