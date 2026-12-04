from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from wall_restoration.artifacts import (
    prepare_output_directories,
    save_fusion_artifacts,
    save_incremental_artifacts,
    save_quantization_artifacts,
    save_run_artifacts,
    write_json,
)
from wall_restoration.errors import RestorationError
from wall_restoration.image_io import write_png
from wall_restoration.params import MappingParams, TargetGamut
from wall_restoration.pipeline import (
    PipelineResult,
    full_arrays_for_comparison,
    incremental_recompute,
    run_pipeline,
)
from wall_restoration.report import build_review_report, write_review_report
from wall_restoration.sample import LayerSet, generate_sample, load_sample, save_sample
from wall_restoration.snapshot import (
    commit_snapshot,
    load_snapshot,
    parameter_version_id,
    resume_pipeline,
)
from wall_restoration.verification import write_verification_truth


DEFAULT_SAMPLE_DIR = "sample_output"
DEFAULT_OUTPUT_DIR = "output"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic ancient-wall painting restoration review pipeline.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="all",
        choices=("all", "generate", "run", "resume", "verify"),
        help="all runs generate + quantization snapshot + resume + incremental checks.",
    )
    parser.add_argument("--seed", type=int, default=20260517)
    parser.add_argument("--width", type=int, default=160)
    parser.add_argument("--height", type=int, default=112)
    parser.add_argument("--sample-dir", default=DEFAULT_SAMPLE_DIR)
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--opacity", type=float, default=0.62)
    parser.add_argument("--emphasis", type=float, default=1.45)
    parser.add_argument("--levels", type=int, default=7)
    parser.add_argument("--hue-shift-limit", type=float, default=0.5)
    parser.add_argument("--window", type=int, default=5)
    parser.add_argument("--low-contrast-threshold", type=float, default=8.0)
    parser.add_argument("--target-l-min", type=float, default=18.0)
    parser.add_argument("--target-l-max", type=float, default=91.0)
    parser.add_argument("--target-chroma-max", type=float, default=42.0)
    parser.add_argument(
        "--stop-after-quantization",
        action="store_true",
        help="Commit the quantization snapshot and stop; run the resume command afterward.",
    )
    return parser


def params_from_args(arguments: argparse.Namespace) -> MappingParams:
    return MappingParams(
        opacity=arguments.opacity,
        emphasis=arguments.emphasis,
        levels=arguments.levels,
        hue_shift_limit_deg=arguments.hue_shift_limit,
        window=arguments.window,
        low_contrast_threshold=arguments.low_contrast_threshold,
        target_gamut=TargetGamut(
            l_min=arguments.target_l_min,
            l_max=arguments.target_l_max,
            chroma_max=arguments.target_chroma_max,
        ),
    )


def ensure_sample(arguments: argparse.Namespace) -> LayerSet:
    sample_path = Path(arguments.sample_dir)
    required = ("base_layer.npy", "retouch_layer.npy", "damage_layer.npy", "damage_mask.npy")
    if not all((sample_path / name).exists() for name in required):
        sample = generate_sample(arguments.seed, arguments.width, arguments.height)
        save_sample(sample, sample_path, arguments.seed)
        return sample
    sample = load_sample(sample_path)
    metadata_path = sample_path / "sample_manifest.json"
    if metadata_path.exists():
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if int(metadata.get("seed", arguments.seed)) != arguments.seed:
            raise RestorationError(
                "E_SAMPLE",
                "The existing sample seed does not match --seed.",
                details={
                    "sample_seed": int(metadata.get("seed", arguments.seed)),
                    "requested_seed": arguments.seed,
                },
            )
    return sample


def _find_empty_roi(mask: np.ndarray, size: int = 8) -> tuple[int, int]:
    height, width = mask.shape
    target_y = int(height * 0.62)
    target_x = int(width * 0.43)
    best: tuple[float, int, int] | None = None
    for top in range(0, height - size + 1, 2):
        for left in range(0, width - size + 1, 2):
            if np.any(mask[top : top + size, left : left + size]):
                continue
            distance = abs(top + size // 2 - target_y) + abs(left + size // 2 - target_x)
            candidate = (float(distance), left, top)
            if best is None or candidate < best:
                best = candidate
    if best is None:
        raise RestorationError("E_SAMPLE", "No damage-free ROI is available for incremental recompute.")
    return best[2], best[1]


def _array_hash(array: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(array).tobytes()).hexdigest()


def compare_full_and_resumed(
    original: PipelineResult,
    resumed: PipelineResult,
) -> dict[str, Any]:
    comparisons: dict[str, bool] = {}
    for name, original_array in full_arrays_for_comparison(original).items():
        resumed_array = full_arrays_for_comparison(resumed)[name]
        comparisons[name] = bool(np.array_equal(original_array, resumed_array))
    return {
        "all_arrays_equal": all(comparisons.values()),
        "array_comparisons": comparisons,
        "quantization_sha256": _array_hash(resumed.quantization.quantized_rgb),
        "level_map_sha256": _array_hash(resumed.level_map),
    }


def finish_report(
    result: PipelineResult,
    output_root: Path,
    snapshot_manifest: dict[str, Any],
    verification: dict[str, Any],
    incremental_reports: dict[str, dict[str, Any]],
    arguments: argparse.Namespace,
) -> dict[str, Any]:
    report = build_review_report(
        result,
        snapshot_manifest,
        verification,
        incremental_reports,
        arguments.sample_dir,
        arguments.output_dir,
    )
    paths = write_review_report(report, output_root)
    return {
        "report_paths": paths,
        "report_summary": {
            "seed": result.seed,
            "snapshot_version_id": report["mapping_parameter_snapshot"]["version_id"],
            "region_counts": result.fusion.pixel_counts,
            "quantization_level_counts": {
                str(level): int(count)
                for level, count in enumerate(result.quantization.level_counts)
            },
            "hue_violation_count": len(result.gamut.violation_records),
            "identifiability_index": round(result.contrast.identifiability_index, 9),
            "low_contrast_count": len(result.contrast.low_contrast_points),
            "verification_all_checks_pass": verification["all_checks_pass"],
            "incremental_diff_counts": {
                name: payload["diff_count"] for name, payload in incremental_reports.items()
            },
        },
    }


def run_incremental_checks(
    original: PipelineResult,
    output_root: Path,
) -> dict[str, dict[str, Any]]:
    reports: dict[str, dict[str, Any]] = {}
    changed_mask = original.layers.damage_mask.copy()
    roi_top, roi_left = _find_empty_roi(changed_mask, 8)
    changed_mask[roi_top : roi_top + 8, roi_left : roi_left + 8] = 2
    mask_layers = LayerSet(
        base=original.layers.base,
        retouch=original.layers.retouch,
        damage=original.layers.damage,
        damage_mask=changed_mask,
        category_labels=changed_mask.copy(),
        region_truth=original.layers.region_truth,
    )
    full_mask = run_pipeline(mask_layers, original.params, original.seed)
    incremental_mask = incremental_recompute(
        original,
        new_mask=changed_mask,
        full_reference=full_mask,
    )
    mask_payload = save_incremental_artifacts(
        incremental_mask,
        full_mask,
        output_root / "incremental" / "mask_change",
    )
    mask_payload["roi"] = {
        "x0": roi_left,
        "y0": roi_top,
        "x1": roi_left + 7,
        "y1": roi_top + 7,
        "assigned_class": 2,
        "assigned_class_name": "peeling",
    }
    write_json(output_root / "incremental" / "mask_change" / "diff_index.json", mask_payload)
    reports["mask_change"] = mask_payload

    emphasized_params = replace(original.params, emphasis=round(original.params.emphasis + 0.27, 9))
    full_emphasis = run_pipeline(original.layers, emphasized_params, original.seed)
    incremental_emphasis = incremental_recompute(
        original,
        new_params=emphasized_params,
        full_reference=full_emphasis,
    )
    emphasis_payload = save_incremental_artifacts(
        incremental_emphasis,
        full_emphasis,
        output_root / "incremental" / "emphasis_change",
    )
    reports["emphasis_change"] = emphasis_payload
    return reports


def save_sample_images(result: PipelineResult, output_root: Path) -> None:
    images = output_root / "images"
    images.mkdir(parents=True, exist_ok=True)
    write_png(images / "base_layer.png", result.layers.base)
    write_png(images / "retouch_layer.png", result.layers.retouch)
    write_png(images / "damage_layer.png", result.layers.damage)


def run_all(arguments: argparse.Namespace) -> dict[str, Any]:
    params = params_from_args(arguments)
    params.validate()
    output_root = prepare_output_directories(arguments.output_dir)
    sample = ensure_sample(arguments)
    original = run_pipeline(sample, params, arguments.seed)
    save_sample_images(original, output_root)
    snapshot_manifest = commit_snapshot(output_root / "snapshot", original)

    if arguments.stop_after_quantization:
        save_fusion_artifacts(original, output_root / "fusion")
        save_quantization_artifacts(original, output_root / "quantization")
        status = {
            "status": "interrupted_after_quantization",
            "snapshot_version_id": snapshot_manifest["version_id"],
            "snapshot_directory": str(output_root / "snapshot"),
            "resume_command": (
                f"python3 main.py resume --sample-dir {arguments.sample_dir} "
                f"--output-dir {arguments.output_dir}"
            ),
        }
        write_json(output_root / "run_status.json", status)
        return status

    loaded = load_snapshot(
        output_root / "snapshot",
        params,
        arguments.seed,
        sample.shape[0],
        sample.shape[1],
    )
    resumed = resume_pipeline(loaded, sample, params)
    resume_validation = compare_full_and_resumed(original, resumed)
    write_json(output_root / "snapshot" / "resume_validation.json", resume_validation)
    verification = save_run_artifacts(resumed, output_root)
    incremental_reports = run_incremental_checks(resumed, output_root)
    report_parts = finish_report(
        resumed,
        output_root,
        snapshot_manifest,
        verification,
        incremental_reports,
        arguments,
    )
    summary = {
        "status": "complete",
        "seed": arguments.seed,
        "snapshot_version_id": parameter_version_id(
            params,
            arguments.seed,
            sample.shape[0],
            sample.shape[1],
        ),
        "resume_validation": resume_validation,
        **report_parts,
        "artifacts_root": str(output_root),
    }
    write_json(output_root / "run_summary.json", summary)
    return summary


def resume_command(arguments: argparse.Namespace) -> dict[str, Any]:
    output_root = prepare_output_directories(arguments.output_dir)
    sample = load_sample(arguments.sample_dir)
    params_path = output_root / "snapshot" / "params.json"
    if not params_path.exists():
        raise RestorationError(
            "E_SNAPSHOT",
            "No committed snapshot is available to resume.",
        )
    persisted = json.loads(params_path.read_text(encoding="utf-8"))
    params = MappingParams.from_dict(persisted["parameters"])
    seed = int(persisted["seed"])
    loaded = load_snapshot(
        output_root / "snapshot",
        params,
        seed,
        sample.shape[0],
        sample.shape[1],
    )
    resumed = resume_pipeline(loaded, sample, params)
    verification = save_run_artifacts(resumed, output_root)
    existing_incrementals: dict[str, dict[str, Any]] = {}
    for scenario in ("mask_change", "emphasis_change"):
        path = output_root / "incremental" / scenario / "diff_index.json"
        if path.exists():
            existing_incrementals[scenario] = json.loads(path.read_text(encoding="utf-8"))
    snapshot_manifest = json.loads(
        (output_root / "snapshot" / "manifest.json").read_text(encoding="utf-8")
    )
    report_parts = finish_report(
        resumed,
        output_root,
        snapshot_manifest,
        verification,
        existing_incrementals,
        arguments,
    )
    summary = {
        "status": "resumed_and_complete",
        "snapshot_version_id": loaded.version_id,
        "seed": seed,
        **report_parts,
        "artifacts_root": str(output_root),
    }
    write_json(output_root / "run_summary.json", summary)
    return summary


def verify_command(arguments: argparse.Namespace) -> dict[str, Any]:
    output_root = Path(arguments.output_dir)
    sample = load_sample(arguments.sample_dir)
    persisted = json.loads((output_root / "snapshot" / "params.json").read_text(encoding="utf-8"))
    params = MappingParams.from_dict(persisted["parameters"])
    seed = int(persisted["seed"])
    loaded = load_snapshot(
        output_root / "snapshot",
        params,
        seed,
        sample.shape[0],
        sample.shape[1],
    )
    result = resume_pipeline(loaded, sample, params)
    verification = write_verification_truth(output_root, result)
    return {
        "status": "verified",
        "snapshot_version_id": loaded.version_id,
        "verification": verification,
    }


def generate_command(arguments: argparse.Namespace) -> dict[str, Any]:
    output_root = Path(arguments.output_dir)
    output_root.mkdir(parents=True, exist_ok=True)
    sample = generate_sample(arguments.seed, arguments.width, arguments.height)
    files = save_sample(sample, arguments.sample_dir, arguments.seed)
    return {
        "status": "sample_generated",
        "seed": arguments.seed,
        "height": int(sample.shape[0]),
        "width": int(sample.shape[1]),
        "damage_class_counts": {
            str(class_id): int(count)
            for class_id, count in enumerate(
                np.bincount(sample.damage_mask.ravel(), minlength=4)
            )
        },
        "files": files,
    }


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "generate":
            result = generate_command(arguments)
        elif arguments.command == "resume":
            result = resume_command(arguments)
        elif arguments.command == "verify":
            result = verify_command(arguments)
        else:
            result = run_all(arguments)
    except RestorationError as error:
        print(json.dumps(error.as_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
