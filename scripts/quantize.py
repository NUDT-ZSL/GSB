#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from plankton_compression.config import DEFAULT_ARTIFACT_ROOT, DatasetConfig, pipeline_id_for
from plankton_compression.dataset import load_manifest
from plankton_compression.db import ExperimentDB
from plankton_compression.pipeline import run_quantization_stage


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply post-training int8 dynamic quantization")
    parser.add_argument("--dataset-dir", default=str(DEFAULT_ARTIFACT_ROOT / "dataset"))
    parser.add_argument("--model-dir", default=str(DEFAULT_ARTIFACT_ROOT / "models"))
    parser.add_argument("--db-path", default=str(DEFAULT_ARTIFACT_ROOT / "db" / "experiments.db"))
    parser.add_argument("--pipeline-id")
    args = parser.parse_args()
    dataset_dir = Path(args.dataset_dir)
    model_dir = Path(args.model_dir)
    val_manifest = load_manifest(dataset_dir / "val")
    dataset_config = DatasetConfig.from_dict(val_manifest["config"])
    pipeline_id = args.pipeline_id or pipeline_id_for(dataset_config)
    db = ExperimentDB(args.db_path)
    _, document, evaluation = run_quantization_stage(
        model_dir / "baseline.pt",
        model_dir / "quantized_int8.pt",
        val_manifest,
        dataset_dir / "val",
        db,
        pipeline_id=pipeline_id,
    )
    print(
        f"model_id={document['model_id']} accuracy={evaluation['accuracy']:.4f} "
        f"latency={evaluation['avg_latency_ms']:.3f}ms "
        f"size={document['artifact_size_bytes']}B"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
