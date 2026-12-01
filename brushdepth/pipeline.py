"""End-to-end per-sample and batch pipeline orchestration."""

from __future__ import annotations

import json
import platform
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .classify import classify_holes, compute_distance_info
from .config import PipelineConfig
from .diffusion import RepairResult, repair_sample
from .generator import MASTER_SEED, generate_samples
from .judge import judge_pairs, reversed_pairs_report
from .png import depth_to_grayscale, label_color_preview, write_png
from .reference import ReferenceCheck, reference_recompute
from .schema import Sample, discover_sample_dirs, load_sample
from .snapshot import write_snapshot_manifest, write_snapshots


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def run_sample_pipeline(
    sample: Sample,
    run_dir: str | Path,
    config: PipelineConfig,
    *,
    write_outputs: bool = True,
) -> dict[str, Any]:
    """Run all stages for one sample and (optionally) write its artefacts."""
    started = time.perf_counter()
    sample_dir = Path(run_dir) / sample.sample_id
    if write_outputs:
        sample_dir.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}

    t0 = time.perf_counter()
    dist_info = compute_distance_info(sample)
    classifications, label_mask, component_map, component_count = classify_holes(
        sample, config, dist_info)
    timings["classify_seconds"] = round(time.perf_counter() - t0, 3)

    t0 = time.perf_counter()
    repair: RepairResult = repair_sample(
        sample, classifications, component_map, config, dist_info,
        run_naive_baseline=True)
    timings["repair_seconds"] = round(time.perf_counter() - t0, 3)

    t0 = time.perf_counter()
    reference: ReferenceCheck = reference_recompute(
        sample, component_map, repair.depth, repair.fills, config)
    timings["reference_seconds"] = round(time.perf_counter() - t0, 3)

    t0 = time.perf_counter()
    judgments = judge_pairs(sample, repair.depth, config)
    naive_judgments = judge_pairs(sample, repair.naive_depth, config)
    timings["judge_seconds"] = round(time.perf_counter() - t0, 3)

    snapshot_entries: dict[str, dict[str, Any]] = {}
    if write_outputs:
        np.save(sample_dir / "repaired_depth.npy", repair.depth.astype(np.float32))
        np.save(sample_dir / "reference_depth.npy", reference.ref_depth.astype(np.float32))
        np.save(sample_dir / "hole_labels.npy", label_mask.astype(np.int8))
        np.save(sample_dir / "hole_components.npy", component_map.astype(np.int32))
        write_png(sample_dir / "hole_labels.png", label_color_preview(sample, label_mask))
        write_png(sample_dir / "depth_repaired.png", depth_to_grayscale(repair.depth))
        write_png(sample_dir / "depth_truth.png", depth_to_grayscale(sample.depth_truth))

        hole_report = {
            "sample_id": sample.sample_id,
            "seed": sample.seed,
            "config_hash": config.config_hash(),
            "component_count": component_count,
            "background_level_estimate": round(repair.background_level, 6),
            "stroke_profiles": {
                sid: {
                    "center_depth_fit": round(profile.center_depth, 8),
                    "cross_gradient_fit": round(profile.gradient, 8),
                    "fit_pixels": profile.n_fit,
                    "fit_rmse": None if not np.isfinite(profile.rmse) else round(profile.rmse, 8),
                }
                for sid, profile in repair.profiles.items()
            },
            "holes": [classification.to_dict() for classification in classifications],
        }
        _write_json(sample_dir / "hole_report.json", hole_report)

        judgment_doc = {
            "sample_id": sample.sample_id,
            "depth_convention": "larger depth = higher relief = later writing stroke (covers earlier)",
            "pair_count": len(judgments),
            "correct_count": sum(1 for item in judgments if item["correct"]),
            "reversed_count": sum(1 for item in judgments if item["reversed"]),
            "judgments": judgments,
            "reversed_pairs": reversed_pairs_report(judgments),
        }
        _write_json(sample_dir / "overlap_judgments.json", judgment_doc)

        reference_doc = {
            "sample_id": sample.sample_id,
            "cross_check": reference.stats,
            "owner_by_hole": reference.owner_by_hole,
            "top_differences": reference.top_differences,
            "attribution": reference.attribution_summary,
        }
        _write_json(sample_dir / "reference_check.json", reference_doc)

        naive_doc = {
            "sample_id": sample.sample_id,
            "description": "Diagnostic only: isotropic diffusion with all observed pixels as "
                            "sources and no edge-direction weighting or source provenance.",
            "pair_count": len(naive_judgments),
            "correct_count": sum(1 for item in naive_judgments if item["correct"]),
            "reversed_count": sum(1 for item in naive_judgments if item["reversed"]),
            "reversed_pairs": reversed_pairs_report(naive_judgments),
            "judgments": [
                {
                    "pair_id": item["pair_id"],
                    "human_order": item["human_order"],
                    "judged_order": item["judged_order"],
                    "correct": item["correct"],
                    "mean_depth_a": item["signals"]["mean_depth_a"],
                    "mean_depth_b": item["signals"]["mean_depth_b"],
                    "junction_normal_gradient": item["signals"]["junction_normal_gradient"],
                }
                for item in naive_judgments
            ],
            "diffusion_runs": repair.naive_fills,
        }
        _write_json(sample_dir / "diagnostics_naive_baseline.json", naive_doc)

        snapshot_entries = write_snapshots(
            run_dir, sample.sample_id, repair.fills)

    timings["total_seconds"] = round(time.perf_counter() - started, 3)
    summary = {
        "sample_id": sample.sample_id,
        "seed": sample.seed,
        "holes": component_count,
        "background_holes": sum(1 for c in classifications if c.label_code == 1),
        "intra_holes": sum(1 for c in classifications if c.label_code == 2),
        "pairs": len(judgments),
        "judgment_correct": sum(1 for item in judgments if item["correct"]),
        "judgment_reversed": sum(1 for item in judgments if item["reversed"]),
        "reference_max_abs_diff": reference.stats["main_vs_ref_max_abs"],
        "reference_within_threshold": reference.stats["within_threshold"],
        "timings_seconds": timings,
    }
    return {
        "summary": summary,
        "classifications": classifications,
        "label_mask": label_mask,
        "component_map": component_map,
        "repair": repair,
        "reference": reference,
        "judgments": judgments,
        "naive_judgments": naive_judgments,
        "snapshot_entries": snapshot_entries,
        "output_dir": str(sample_dir) if write_outputs else None,
    }


def run_pipeline(
    samples_dir: str | Path,
    run_dir: str | Path,
    config: PipelineConfig | None = None,
    *,
    sample_ids: list[str] | None = None,
    write_outputs: bool = True,
    generate_if_missing: bool = False,
) -> dict[str, Any]:
    """Run the full kernel over every discovered sample (or a filter)."""
    config = config or PipelineConfig()
    samples_path = Path(samples_dir)
    if generate_if_missing and not discover_sample_dirs_safe(samples_path):
        generate_samples(samples_path, master_seed=MASTER_SEED)

    sample_dirs = discover_sample_dirs(samples_path)
    run_path = Path(run_dir)
    if write_outputs:
        run_path.mkdir(parents=True, exist_ok=True)

    entries_by_sample: dict[str, dict[str, dict[str, Any]]] = {}
    sample_summaries: list[dict[str, Any]] = []
    loaded: list[Sample] = []
    for sample_dir in sample_dirs:
        sample = load_sample(sample_dir)
        if sample_ids and sample.sample_id not in sample_ids:
            continue
        loaded.append(sample)
        outcome = run_sample_pipeline(sample, run_path, config, write_outputs=write_outputs)
        sample_summaries.append(outcome["summary"])
        if write_outputs:
            entries_by_sample[sample.sample_id] = outcome["snapshot_entries"]

    if write_outputs:
        snapshot_manifest_path = write_snapshot_manifest(
            run_path, config.config_hash(), entries_by_sample)
        try:
            import numpy as np
            numpy_version = np.__version__
        except ImportError:  # pragma: no cover
            numpy_version = "unavailable"
        run_manifest = {
            "schema": "brushdepth-run-manifest/v1",
            "tool": "brushdepth",
            "tool_version": __version__,
            "python_version": platform.python_version(),
            "numpy_version": numpy_version,
            "samples_dir": str(samples_path),
            "master_seed": MASTER_SEED,
            "config": config.to_dict(),
            "config_hash": config.config_hash(),
            "snapshot_manifest": snapshot_manifest_path.name,
            "samples": sample_summaries,
        }
        _write_json(run_path / "run_manifest.json", run_manifest)
        return {"run_manifest": run_manifest, "samples": sample_summaries,
                "run_dir": str(run_path)}
    return {"samples": sample_summaries, "loaded": loaded}


def discover_sample_dirs_safe(path: Path) -> bool:
    try:
        return len(discover_sample_dirs(path)) > 0
    except FileNotFoundError:
        return False
