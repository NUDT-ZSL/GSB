"""Repeatability and incremental/local-recompute verification."""

from __future__ import annotations

import copy
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from . import DEFAULT_DESCRIPTION, DEFAULT_SEED
from .curves import tone_curve
from .diagnostics import attribute_boundary, measure_boundary, score_attribution
from .io_utils import (
    canonical_json_bytes,
    save_npy,
    sha256_file,
    write_csv,
    write_json,
)
from .pipeline import PipelineResult, run_pipeline, write_result_outputs
from .persistence import (
    list_block_states,
    mark_block_committed,
    persist_run,
    record_parameter_adjustment,
    record_recompute_event,
    table_counts,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = REPO_ROOT / "outputs"
DEFAULT_DB_PATH = DEFAULT_OUTPUT_DIR / "studio_seam.db"


def record_field_differences(left: dict[str, Any], right: dict[str, Any]) -> list[dict[str, Any]]:
    differences: list[dict[str, Any]] = []
    for key in sorted(set(left) | set(right)):
        left_value = left.get(key)
        right_value = right.get(key)
        if canonical_json_bytes(left_value) != canonical_json_bytes(right_value):
            differences.append({
                "field": key,
                "local_or_run_one": left_value,
                "full_or_run_two": right_value,
            })
    return differences


def compare_record_lists(left: list[dict[str, Any]],
                         right: list[dict[str, Any]]) -> dict[str, Any]:
    differences: list[dict[str, Any]] = []
    if len(left) != len(right):
        differences.append({
            "index": None,
            "boundary_id": None,
            "field_differences": [{
                "field": "list_length",
                "local_or_run_one": len(left),
                "full_or_run_two": len(right),
            }],
        })
    for index, (left_row, right_row) in enumerate(zip(left, right)):
        field_diffs = record_field_differences(left_row, right_row)
        if field_diffs:
            differences.append({
                "index": index,
                "boundary_id": left_row.get("boundary_id", right_row.get("boundary_id")),
                "field_differences": field_diffs,
            })
    return {"match": not differences, "differences": differences}


def verify_determinism(seed: int = DEFAULT_SEED,
                       output_dir: str | Path = DEFAULT_OUTPUT_DIR,
                       description_path: str | Path = DEFAULT_DESCRIPTION) -> dict[str, Any]:
    output_root = Path(output_dir)
    check_dir = output_root / "determinism"
    run_one_dir = check_dir / "run_1"
    run_two_dir = check_dir / "run_2"

    run_one = run_pipeline(
        description_path, run_one_dir, seed=seed,
        run_id="determinism-run-1", persist_db=False,
    )
    run_two = run_pipeline(
        description_path, run_two_dir, seed=seed,
        run_id="determinism-run-2", persist_db=False,
    )

    corrected_exact = bool(np.array_equal(run_one.corrected_luma, run_two.corrected_luma))
    corrected_rgb_exact = bool(np.array_equal(run_one.corrected_rgb, run_two.corrected_rgb))
    mapped_exact = bool(np.array_equal(run_one.mapped_luma, run_two.mapped_luma))
    geometry_match = canonical_json_bytes(run_one.geometry) == canonical_json_bytes(run_two.geometry)
    seams_comparison = compare_record_lists(run_one.seam_records, run_two.seam_records)
    attribution_comparison = compare_record_lists(
        run_one.attribution_records, run_two.attribution_records
    )

    artifact_names = [
        "corrected_frame.png", "corrected_luminance.npy", "mapped_luminance.npy",
        "mapped_preview.png", "boundary_seams.csv", "attribution_review.csv",
        "geometry_validation.json",
    ]
    artifact_hashes = {}
    for name in artifact_names:
        artifact_hashes[name] = {
            "run_1_sha256": sha256_file(run_one_dir / name),
            "run_2_sha256": sha256_file(run_two_dir / name),
            "identical": sha256_file(run_one_dir / name) == sha256_file(run_two_dir / name),
        }

    consistent = (
        corrected_exact and corrected_rgb_exact and mapped_exact and geometry_match
        and seams_comparison["match"] and attribution_comparison["match"]
        and all(item["identical"] for item in artifact_hashes.values())
    )
    report = {
        "check": "fixed_integer_seed_two_runs",
        "seed": int(seed),
        "run_ids": [run_one.run_id, run_two.run_id],
        "run_directories": [str(run_one_dir), str(run_two_dir)],
        "corrected_luminance_exact": corrected_exact,
        "corrected_rgb_exact": corrected_rgb_exact,
        "mapped_luminance_exact": mapped_exact,
        "geometry_records_match": geometry_match,
        "boundary_seam_records_match": seams_comparison["match"],
        "attribution_records_match": attribution_comparison["match"],
        "seam_field_differences": seams_comparison["differences"],
        "attribution_field_differences": attribution_comparison["differences"],
        "artifact_hashes": artifact_hashes,
        "truth_score_run_one": run_one.truth_score,
        "consistent": consistent,
        "conclusion": "两次固定种子重跑的校正帧、映射图、边界清单与归因字段逐字段一致。"
        if consistent else "两次重跑存在分歧，见字段差异。",
    }
    write_json(output_root / "determinism_check.json", report)
    return report


def adjust_block_parameter(description: dict[str, Any], block_id: str,
                           parameter_name: str, new_value: float,
                           *, increment_version: bool = True) -> tuple[dict[str, Any], float]:
    adjusted = copy.deepcopy(description)
    block = next((item for item in adjusted["blocks"] if item["block_id"] == block_id), None)
    if block is None:
        raise KeyError(f"unknown block {block_id}")
    if parameter_name not in block["curve"]:
        raise KeyError(f"block {block_id} has no curve parameter {parameter_name}")
    old_value = float(block["curve"][parameter_name])
    block["curve"][parameter_name] = float(new_value)
    if increment_version:
        block["parameter_version"] = int(block.get("parameter_version", 1)) + 1
    block["last_parameter_adjustment"] = {
        "parameter": parameter_name,
        "old_value": old_value,
        "new_value": float(new_value),
    }
    return adjusted, old_value


def _assemble_local_result(base: PipelineResult, adjusted_description: dict[str, Any],
                           local_mapped: np.ndarray, local_seams: list[dict[str, Any]],
                           local_attributions: list[dict[str, Any]],
                           run_id: str, output_dir: Path) -> PipelineResult:
    return replace(
        base,
        description=adjusted_description,
        mapped_luma=local_mapped,
        seam_records=local_seams,
        attribution_records=local_attributions,
        truth_score=score_attribution(local_attributions),
        output_dir=output_dir,
        run_id=run_id,
    )


def verify_local_recompute(base_result: PipelineResult,
                           output_dir: str | Path = DEFAULT_OUTPUT_DIR,
                           db_path: str | Path | None = DEFAULT_DB_PATH,
                           *, target_block: str = "B02",
                           parameter_name: str = "attenuation",
                           new_value: float = 0.14,
                           event_id: str | None = None) -> dict[str, Any]:
    output_root = Path(output_dir)
    local_dir = output_root / "local_recompute"
    full_dir = local_dir / "full_adjusted"
    ensure = lambda path: Path(path).mkdir(parents=True, exist_ok=True)
    ensure(local_dir)

    adjusted_description, old_value = adjust_block_parameter(
        base_result.description, target_block, parameter_name, new_value
    )
    new_parameter_version = int(
        next(b for b in adjusted_description["blocks"] if b["block_id"] == target_block)
        .get("parameter_version", 2)
    )
    local_run_id = event_id or f"local-{target_block}-{parameter_name}-v{new_parameter_version}"

    full_result = run_pipeline(
        base_result.description_path,
        full_dir,
        description=adjusted_description,
        seed=base_result.seed,
        run_id=f"full-adjusted-{target_block}-v{new_parameter_version}",
        persist_db=False,
    )

    target_geometry = next(
        block for block in base_result.geometry["legal_blocks"]
        if block["block_id"] == target_block
    )
    local_mapped = base_result.mapped_luma.copy()
    y_slice = slice(target_geometry["y0"], target_geometry["y1"])
    x_slice = slice(target_geometry["x0"], target_geometry["x1"])
    adjusted_curve = next(
        block["curve"] for block in adjusted_description["blocks"]
        if block["block_id"] == target_block
    )
    local_mapped[y_slice, x_slice] = tone_curve(
        base_result.corrected_luma[y_slice, x_slice], adjusted_curve
    )

    blocks_by_id = {
        block["block_id"]: block for block in base_result.geometry["legal_blocks"]
    }
    local_blocks_by_id = {
        block_id: dict(block) for block_id, block in blocks_by_id.items()
    }
    local_blocks_by_id[target_block]["curve"] = adjusted_curve
    base_seam_by_id = {row["boundary_id"]: row for row in base_result.seam_records}
    base_attr_by_id = {row["boundary_id"]: row for row in base_result.attribution_records}
    reference = base_result.description.get("reference", {})

    local_seams: list[dict[str, Any]] = []
    local_attributions: list[dict[str, Any]] = []
    recomputed_boundary_ids: list[str] = []
    for boundary in base_result.geometry["legal_boundaries"]:
        boundary_id = boundary["boundary_id"]
        is_adjacent = target_block in (boundary["block_a"], boundary["block_b"])
        if is_adjacent:
            seam = measure_boundary(
                boundary, local_blocks_by_id, base_result.corrected_luma, local_mapped
            )
            attribution = attribute_boundary(seam, reference)
            recomputed_boundary_ids.append(boundary_id)
        else:
            seam = copy.deepcopy(base_seam_by_id[boundary_id])
            attribution = copy.deepcopy(base_attr_by_id[boundary_id])
        local_seams.append(seam)
        local_attributions.append(attribution)

    pixel_exact = bool(np.array_equal(local_mapped, full_result.mapped_luma))
    max_pixel_diff = float(np.max(np.abs(local_mapped - full_result.mapped_luma)))
    corrected_unchanged = bool(np.array_equal(
        base_result.corrected_luma, full_result.corrected_luma
    ))
    seam_comparison = compare_record_lists(local_seams, full_result.seam_records)
    attribution_comparison = compare_record_lists(
        local_attributions, full_result.attribution_records
    )

    first_divergent_boundary_id: str | None = None
    boundary_differences: list[dict[str, Any]] = []
    for local_seam, full_seam, local_attr, full_attr in zip(
        local_seams, full_result.seam_records,
        local_attributions, full_result.attribution_records,
    ):
        seam_diffs = record_field_differences(local_seam, full_seam)
        attr_diffs = record_field_differences(local_attr, full_attr)
        if seam_diffs or attr_diffs:
            if first_divergent_boundary_id is None:
                first_divergent_boundary_id = local_seam["boundary_id"]
            boundary_differences.append({
                "boundary_id": local_seam["boundary_id"],
                "seam_field_differences": seam_diffs,
                "attribution_field_differences": attr_diffs,
            })

    boundary_exact = seam_comparison["match"] and attribution_comparison["match"]
    consistent = pixel_exact and boundary_exact and max_pixel_diff == 0.0

    save_npy(local_dir / "local_mapped_luminance.npy", local_mapped, dtype=np.float32)
    save_npy(local_dir / "full_adjusted_mapped_luminance.npy",
             full_result.mapped_luma, dtype=np.float32)
    write_csv(local_dir / "local_boundary_seams.csv", local_seams)
    write_csv(local_dir / "full_adjusted_boundary_seams.csv", full_result.seam_records)
    write_csv(local_dir / "local_attribution_review.csv", local_attributions)

    local_result = _assemble_local_result(
        base_result, adjusted_description, local_mapped, local_seams,
        local_attributions, local_run_id, local_dir,
    )
    write_result_outputs(local_result, local_dir)

    report: dict[str, Any] = {
        "check": "single_block_parameter_local_recompute_vs_full",
        "seed": base_result.seed,
        "target_block": target_block,
        "parameter_name": parameter_name,
        "old_value": old_value,
        "new_value": float(new_value),
        "parameter_version_before": int(
            next(r for r in base_result.mapping_records if r["block_id"] == target_block)
            ["parameter_version"]
        ),
        "parameter_version_after": new_parameter_version,
        "recompute_scope": {
            "recomputed_block_ids": [target_block],
            "recomputed_boundary_ids": recomputed_boundary_ids,
            "reused_block_count": len(base_result.geometry["legal_blocks"]) - 1,
            "reused_boundary_count": len(base_result.geometry["legal_boundaries"])
            - len(recomputed_boundary_ids),
        },
        "pixel_comparison": {
            "local_mapped_vs_full_exact": pixel_exact,
            "max_abs_difference": max_pixel_diff,
            "corrected_frame_unchanged_exact": corrected_unchanged,
        },
        "boundary_comparison": {
            "boundary_records_exact": boundary_exact,
            "seam_records_match": seam_comparison["match"],
            "attribution_records_match": attribution_comparison["match"],
            "first_divergent_boundary_id": first_divergent_boundary_id,
            "boundary_differences": boundary_differences,
            "seam_list_differences": seam_comparison["differences"],
            "attribution_list_differences": attribution_comparison["differences"],
        },
        "consistent": consistent,
        "conclusion": (
            "仅重算目标块及其相邻边界后，局部结果与参数调整后的全量重算在逐像素"
            "映射图和逐边界清单上完全一致；首个分歧边界编号为空。"
            if consistent else
            f"局部重算与全量重算不一致，首个分歧边界：{first_divergent_boundary_id}"
        ),
        "artifact_paths": {
            "local_mapped": str(local_dir / "local_mapped_luminance.npy"),
            "full_adjusted_mapped": str(full_dir / "mapped_luminance.npy"),
            "local_boundary_seams": str(local_dir / "local_boundary_seams.csv"),
            "full_adjusted_boundary_seams": str(full_dir / "boundary_seams.csv"),
            "local_output_directory": str(local_dir),
        },
    }

    if db_path is not None:
        db_path = Path(db_path)
        adjustment = record_parameter_adjustment(
            db_path, target_block, parameter_name, float(new_value),
            source="local_recompute_verification", run_id=local_run_id,
        )
        pending_block_states = list_block_states(db_path)
        persist_run(local_result, db_path, scope="local_incremental",
                    label=f"local recompute {target_block} {parameter_name}")
        mark_block_committed(db_path, target_block, local_run_id)
        committed_block_states = list_block_states(db_path)
        event_id = event_id or f"recompute-{target_block}-v{adjustment['new_version']}"
        record_recompute_event(db_path, {
            "event_id": event_id,
            "target_block": target_block,
            "old_version": adjustment["old_version"],
            "new_version": adjustment["new_version"],
            "changed_param": parameter_name,
            "old_value": adjustment["old_value"],
            "new_value": adjustment["new_value"],
            "scope_boundary_ids": recomputed_boundary_ids,
            "recomputed_block_ids": [target_block],
            "consistent": consistent,
            "pixel_exact_match": pixel_exact,
            "boundary_exact_match": boundary_exact,
            "first_divergent_boundary_id": first_divergent_boundary_id,
            "comparison": report,
            "run_id": local_run_id,
        })
        report["database"] = {
            "db_path": str(db_path),
            "adjustment": adjustment,
            "block_states_after_adjustment_pending": pending_block_states,
            "block_states_after_recompute_committed": committed_block_states,
            "block_states": committed_block_states,
            "table_counts": table_counts(db_path),
        }

    write_json(output_root / "local_recompute_check.json", report)
    write_json(local_dir / "local_recompute_check.json", report)
    return report
