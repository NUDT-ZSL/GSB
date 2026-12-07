#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from plankton_compression.benchmark import benchmark_model_artifacts
from plankton_compression.config import (
    DEFAULT_ARTIFACT_ROOT,
    DatasetConfig,
    ModelConfig,
    pipeline_id_for,
)
from plankton_compression.dataset import manifest_samples
from plankton_compression.db import ExperimentDB
from plankton_compression.pipeline import (
    evaluate_stage,
    prepare_dataset,
    run_distillation_stage,
    run_quantization_stage,
    train_baseline,
)
from plankton_compression.report import generate_report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run deterministic plankton model compression pipeline end-to-end"
    )
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument("--num-classes", type=int, default=10)
    parser.add_argument("--train-per-class", type=int, default=150)
    parser.add_argument("--val-per-class", type=int, default=40)
    parser.add_argument("--image-size", type=int, default=48)
    parser.add_argument("--train-epochs", type=int, default=16)
    parser.add_argument("--distill-epochs", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--distill-temperature", type=float, default=3.0)
    parser.add_argument("--distill-weight", type=float, default=0.7)
    parser.add_argument("--artifact-root", default=str(DEFAULT_ARTIFACT_ROOT))
    parser.add_argument("--skip-benchmark", action="store_true")
    parser.add_argument("--benchmark-batches", type=int, default=8)
    parser.add_argument("--benchmark-images", type=int, default=32)
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    dataset_config = DatasetConfig(
        seed=args.seed,
        num_classes=args.num_classes,
        train_per_class=args.train_per_class,
        val_per_class=args.val_per_class,
        image_size=args.image_size,
    )
    model_config = ModelConfig.matching_dataset(dataset_config)
    artifact_root = Path(args.artifact_root)
    dataset_dir = artifact_root / "dataset"
    model_dir = artifact_root / "models"
    db_path = artifact_root / "db" / "experiments.db"
    report_dir = artifact_root / "reports"
    pipeline_id = pipeline_id_for(dataset_config)

    print("== 1. deterministic synthetic microscopy dataset ==")
    manifests = prepare_dataset(dataset_config, dataset_dir, force=True)
    train_manifest = manifests["train"]
    val_manifest = manifests["val"]
    print(
        f"  train: {train_manifest['num_samples']} samples, dataset_id={train_manifest['dataset_id'][:12]}"
    )
    print(
        f"  val:   {val_manifest['num_samples']} samples, dataset_id={val_manifest['dataset_id'][:12]}"
    )
    print(f"  val manifest sha256={val_manifest['manifest_sha256']}")

    db = ExperimentDB(db_path)
    print("== 2. baseline CNN training and evaluation ==")
    baseline_path = model_dir / "baseline.pt"
    baseline_model, baseline_document = train_baseline(
        dataset_config,
        model_config,
        train_manifest,
        dataset_dir / "train",
        val_manifest,
        dataset_dir / "val",
        baseline_path,
        epochs=args.train_epochs,
        batch_size=args.batch_size,
        learning_rate=1e-3,
        seed=dataset_config.seed,
        verbose=not args.quiet,
    )
    baseline_eval, _ = evaluate_stage(
        baseline_model,
        stage="baseline",
        model_id=baseline_document["model_id"],
        model_path=baseline_path,
        model_size_bytes=baseline_document["artifact_size_bytes"],
        manifest=val_manifest,
        split_dir=dataset_dir / "val",
        db=db,
        pipeline_id=pipeline_id,
        extra_metrics={
            "training": {
                key: value
                for key, value in baseline_document["meta"].items()
                if key != "history"
            },
            "training_history": baseline_document["meta"]["history"],
        },
        training_history=[
            {
                "epoch": item["epoch"],
                "train_loss": item["train_loss"],
                "val_accuracy": item["val_accuracy"],
            }
            for item in baseline_document["meta"]["history"]
        ],
    )
    print(
        f"  baseline accuracy={baseline_eval['accuracy']:.4f} "
        f"latency={baseline_eval['avg_latency_ms']:.3f} ms "
        f"size={baseline_document['artifact_size_bytes']} bytes "
        f"model_id={baseline_document['model_id']}"
    )

    print("== 3. post-training int8 dynamic quantization ==")
    quantized_path = model_dir / "quantized_int8.pt"
    quantized_model, quantized_document, quantized_eval = run_quantization_stage(
        baseline_path,
        quantized_path,
        val_manifest,
        dataset_dir / "val",
        db,
        pipeline_id=pipeline_id,
    )
    print(
        f"  quantized accuracy={quantized_eval['accuracy']:.4f} "
        f"latency={quantized_eval['avg_latency_ms']:.3f} ms "
        f"size={quantized_document['artifact_size_bytes']} bytes "
        f"model_id={quantized_document['model_id']}"
    )

    print("== 4. knowledge distillation with int8 student storage ==")
    distilled_path = model_dir / "distilled_int8.pt"
    distilled_model, distilled_document, distilled_eval = run_distillation_stage(
        baseline_path,
        quantized_path,
        distilled_path,
        train_manifest,
        dataset_dir / "train",
        val_manifest,
        dataset_dir / "val",
        db,
        pipeline_id=pipeline_id,
        epochs=args.distill_epochs,
        batch_size=args.batch_size,
        temperature=args.distill_temperature,
        soft_label_weight=args.distill_weight,
        seed=dataset_config.seed + 1,
        verbose=not args.quiet,
    )
    print(
        f"  distilled accuracy={distilled_eval['accuracy']:.4f} "
        f"latency={distilled_eval['avg_latency_ms']:.3f} ms "
        f"size={distilled_document['artifact_size_bytes']} bytes "
        f"model_id={distilled_document['model_id']}"
    )

    if not args.skip_benchmark:
        print("== 5. HTTP batch benchmark ==")
        benchmark_samples = manifest_samples(val_manifest, dataset_dir / "val")
        benchmark_paths = [
            sample["absolute_path"]
            for sample in benchmark_samples[: min(len(benchmark_samples), max(args.benchmark_images, 1))]
        ]
        requested_batch_sizes = (1, 4, 8, 16)
        batch_sizes = tuple(
            size for size in requested_batch_sizes if size <= len(benchmark_paths)
        )
        artifacts = [
            {
                "label": "baseline",
                "model_path": str(baseline_path),
                "dataset_id": val_manifest["dataset_id"],
            },
            {
                "label": "quantized",
                "model_path": str(quantized_path),
                "dataset_id": val_manifest["dataset_id"],
            },
            {
                "label": "distilled",
                "model_path": str(distilled_path),
                "dataset_id": val_manifest["dataset_id"],
            },
        ]
        benchmark_model_artifacts(
            artifacts,
            benchmark_paths,
            db,
            pipeline_id=pipeline_id,
            batch_sizes=batch_sizes,
            batch_count=args.benchmark_batches,
            warmup_batches=1,
            max_batch_size=max(batch_sizes),
        )

    print("== 6. compression deployment comparison report ==")
    report = generate_report(db, report_dir, pipeline_id=pipeline_id)
    print(f"  report: {report['markdown_path']}")
    print(f"  json:   {report['json_path']}")
    print("== summary ==")
    for stage in report["stages"]:
        print(
            f"  {stage['stage']:10s} acc={stage['accuracy']:.4f} "
            f"latency={stage['avg_latency_ms']:.3f}ms "
            f"size={stage['model_size_bytes']}B "
            f"compression={stage['size_compression_ratio_vs_baseline'] * 100:.2f}%"
        )
    print(
        f"  distilled recovery vs quantized="
        f"{report['accuracy_deltas']['distilled_recovery_vs_quantized_pp']:.2f} pp"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
