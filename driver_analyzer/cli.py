from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from .config import AnalysisConfig
from .features import FeatureCache, extract_features
from .generator import SyntheticDataset, generate_dataset
from .incremental import incremental_reanalysis
from .pipeline import run_analysis, write_standard_outputs
from .reporting import write_json


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="driver-analyzer",
        description=(
            "Analyze a deterministic synthetic driver-training recording, "
            "produce shot/event/edit artifacts, and audit incremental against "
            "full recomputation."
        ),
    )
    parser.add_argument("--output-dir", type=Path, default=Path("artifacts/analysis"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--frames", type=int, default=360)
    parser.add_argument("--height", type=int, default=96)
    parser.add_argument("--width", type=int, default=120)
    parser.add_argument("--fps", type=float, default=30.0)
    parser.add_argument("--regenerate", action="store_true")

    parser.add_argument("--hist-weight", type=float, default=0.45)
    parser.add_argument("--edge-weight", type=float, default=0.35)
    parser.add_argument("--motion-weight", type=float, default=0.20)
    parser.add_argument("--threshold-multiplier", type=float, default=3.0)
    parser.add_argument("--min-shot-length", type=int, default=14)

    parser.add_argument("--updated-hist-weight", type=float, default=None)
    parser.add_argument("--updated-edge-weight", type=float, default=None)
    parser.add_argument("--updated-motion-weight", type=float, default=None)
    parser.add_argument(
        "--updated-threshold-multiplier", type=float, default=None
    )
    parser.add_argument("--updated-min-shot-length", type=int, default=None)
    parser.add_argument("--quiet", action="store_true")
    return parser


def _dataset_meta(dataset: SyntheticDataset) -> dict[str, Any]:
    return {
        "generator_version": 2,
        "seed": dataset.seed,
        "fps": dataset.fps,
        "frame_count": int(dataset.frames.shape[0]),
        "frame_shape": list(dataset.frames.shape[1:]),
    }


def _load_or_generate_dataset(
    args: argparse.Namespace, output_dir: Path
) -> SyntheticDataset:
    dataset_path = output_dir / "dataset.npz"
    meta_path = output_dir / "dataset_meta.json"
    truth_path = output_dir / "ground_truth.json"
    expected = {
        "generator_version": 2,
        "seed": args.seed,
        "fps": args.fps,
        "frame_count": args.frames,
        "frame_shape": [args.height, args.width, 3],
    }
    if (
        not args.regenerate
        and dataset_path.exists()
        and meta_path.exists()
        and truth_path.exists()
    ):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if all(meta.get(key) == value for key, value in expected.items()):
                with np.load(dataset_path, allow_pickle=False) as data:
                    frames = data["frames"]
                    timestamps = data["timestamps"]
                truth = json.loads(truth_path.read_text(encoding="utf-8"))
                return SyntheticDataset(
                    frames=frames,
                    timestamps=timestamps,
                    truth=truth,
                    fps=float(meta["fps"]),
                    seed=int(meta["seed"]),
                )
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            pass

    dataset = generate_dataset(
        seed=args.seed,
        n_frames=args.frames,
        height=args.height,
        width=args.width,
        fps=args.fps,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        dataset_path,
        frames=dataset.frames,
        timestamps=dataset.timestamps,
    )
    write_json(meta_path, _dataset_meta(dataset))
    write_json(truth_path, dataset.truth)
    return dataset


def _feature_signature(config: AnalysisConfig, frames: np.ndarray) -> dict[str, Any]:
    sample_indices = np.linspace(
        0, frames.shape[0] - 1, min(12, frames.shape[0]), dtype=np.int64
    )
    digest = hashlib.sha256()
    digest.update(str(frames.shape).encode("ascii"))
    digest.update(str(frames.dtype).encode("ascii"))
    digest.update(frames[sample_indices].tobytes())
    return {
        "feature_schema_version": 6,
        "dataset_digest": digest.hexdigest(),
        "hist_bins": config.hist_bins,
        "edge_gradient_threshold": config.edge_gradient_threshold,
        "block_size": config.block_size,
        "motion_search_radius": config.motion_search_radius,
        "frame_shape": list(frames.shape),
    }


def _load_or_extract_features(
    output_dir: Path,
    frames: np.ndarray,
    config: AnalysisConfig,
    regenerate: bool,
) -> FeatureCache:
    cache_path = output_dir / "features.npz"
    signature_path = output_dir / "feature_signature.json"
    signature = _feature_signature(config, frames)
    if not regenerate and cache_path.exists() and signature_path.exists():
        try:
            existing = json.loads(signature_path.read_text(encoding="utf-8"))
            if existing == signature:
                return FeatureCache.load(cache_path)
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            pass
    features = extract_features(frames, config)
    features.save(cache_path)
    write_json(signature_path, signature)
    return features


def _updated_config(args: argparse.Namespace, base: AnalysisConfig) -> AnalysisConfig:
    hist_weight = (
        args.updated_hist_weight
        if args.updated_hist_weight is not None
        else min(0.80, round(base.hist_weight + 0.05, 3))
    )
    edge_weight = (
        args.updated_edge_weight
        if args.updated_edge_weight is not None
        else round(max(0.0, 1.0 - hist_weight - base.motion_weight), 6)
    )
    motion_weight = (
        args.updated_motion_weight
        if args.updated_motion_weight is not None
        else base.motion_weight
    )
    threshold_multiplier = (
        args.updated_threshold_multiplier
        if args.updated_threshold_multiplier is not None
        else round(base.threshold_multiplier * 1.04, 4)
    )
    min_shot_length = (
        args.updated_min_shot_length
        if args.updated_min_shot_length is not None
        else base.min_shot_length + 2
    )
    return replace(
        base,
        hist_weight=hist_weight,
        edge_weight=edge_weight,
        motion_weight=motion_weight,
        threshold_multiplier=threshold_multiplier,
        min_shot_length=min_shot_length,
    )


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    base_config = AnalysisConfig(
        hist_weight=args.hist_weight,
        edge_weight=args.edge_weight,
        motion_weight=args.motion_weight,
        threshold_multiplier=args.threshold_multiplier,
        min_shot_length=args.min_shot_length,
    )
    dataset = _load_or_generate_dataset(args, output_dir)
    features = _load_or_extract_features(
        output_dir, dataset.frames, base_config, args.regenerate
    )

    base_result = run_analysis(
        dataset.frames,
        dataset.timestamps,
        base_config,
        truth=dataset.truth,
        features=features,
    )
    write_standard_outputs(output_dir, base_result, dataset.timestamps, dataset.truth)

    updated_config = _updated_config(args, base_config)
    incremental_result, consistency = incremental_reanalysis(
        base_result,
        updated_config,
        dataset.frames,
        dataset.timestamps,
        truth=dataset.truth,
    )
    incremental_dir = output_dir / "incremental"
    write_standard_outputs(
        incremental_dir,
        incremental_result,
        dataset.timestamps,
        dataset.truth,
    )
    write_json(
        output_dir / "affected_intervals.json",
        {
            "base_config": base_config.to_dict(),
            "updated_config": updated_config.to_dict(),
            "affected_intervals": consistency.affected_intervals,
        },
    )
    write_json(
        output_dir / "consistency.json",
        {
            "base_config": base_config.to_dict(),
            "updated_config": updated_config.to_dict(),
            "incremental_result": {
                "boundaries": incremental_result.boundaries,
                "events": [event.to_dict() for event in incremental_result.events],
            },
            "full_recheck_equivalence": consistency.to_dict(),
            "incremental_validation": incremental_result.validation,
        },
    )
    write_json(
        incremental_dir / "full_recheck_equivalence.json",
        consistency.to_dict(),
    )

    summary = {
        "output_dir": str(output_dir.resolve()),
        "base_boundaries": base_result.boundaries,
        "base_events": [event.to_dict() for event in base_result.events],
        "validation_passed": (
            base_result.validation["passed"]
            if base_result.validation is not None
            else None
        ),
        "incremental_boundaries": incremental_result.boundaries,
        "incremental_events": [
            event.to_dict() for event in incremental_result.events
        ],
        "incremental_consistency_passed": consistency.passed,
        "first_divergence_frame": consistency.first_divergence_frame,
    }
    write_json(output_dir / "run_summary.json", summary)
    if not args.quiet:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if not consistency.passed:
            print(
                "ERROR: incremental/full mismatch at frame "
                f"{consistency.first_divergence_frame} "
                f"({consistency.first_divergence_reason})",
                file=sys.stderr,
            )
    return 0 if consistency.passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
