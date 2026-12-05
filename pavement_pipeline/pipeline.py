from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .artifacts import artifact_boundary_statistics
from .config import PipelineConfig
from .damage import detect_damage
from .diagnostics import build_diagnostic_image
from .fusion import fuse_seams
from .generator import generate_sample
from .illumination import assemble_valid_mosaic, estimate_illumination
from .io_utils import (
    canonical_rows,
    ensure_dir,
    save_json,
    sha256_array,
    sha256_json,
    write_csv,
    write_png,
)
from .metrics import mask_metrics, seam_quality_metrics
from .registration import register_seams
from .sample import Sample, load_sample, save_sample, validate_sample
from .storage import (
    conclusion_fingerprint,
    compare_seam_rows,
    read_section_conclusions,
    store_run,
)


SEGMENT_FIELDS = [
    "segment_id",
    "block_id",
    "x_start",
    "x_end",
    "width",
    "raw_median",
    "target_median",
    "estimated_gain",
    "estimated_gamma",
    "corrected_median",
    "median_error",
    "fit_error",
    "injected_gain_mean",
    "injected_gamma_mean",
    "adjacent_previous_segment",
    "injected_gain_delta",
    "estimated_gain_delta",
    "gain_direction_match",
    "injected_gamma_delta",
    "estimated_gamma_delta",
    "gamma_direction_match",
    "direction_consistent",
]

REGISTRATION_FIELDS = [
    "seam_id",
    "position_x",
    "left_block_id",
    "right_block_id",
    "left_segment",
    "right_segment",
    "segment_id",
    "dx",
    "dy",
    "true_dx",
    "true_dy",
    "dx_error",
    "dy_error",
    "correlation_score",
    "evidence",
]

SEAM_METRIC_FIELDS = [
    "seam_id",
    "position_x",
    "left_block_id",
    "right_block_id",
    "left_segment",
    "right_segment",
    "segment_id",
    "brightness_diff",
    "brightness_signed_diff",
    "brightness_tolerance",
    "brightness_exceeded",
    "variance_diff",
    "variance_signed_diff",
    "variance_tolerance",
    "variance_exceeded",
    "local_x0",
    "local_x1",
    "local_truth_pixels",
    "local_predicted_pixels",
    "local_tp",
    "local_fp",
    "local_fn",
    "local_recall",
    "local_precision",
    "local_false_discovery_rate",
    "local_iou",
    "damage_check_qualified",
    "issue_codes",
    "issue_type",
    "issue_label",
    "conclusion",
    "conclusion_label",
]

ARTIFACT_FIELDS = [
    "boundary_id",
    "x",
    "y",
    "segment_id",
    "block_id",
    "normal_x",
    "normal_y",
    "fused_gradient",
    "original_gradient",
    "gradient_difference",
    "absolute_difference",
    "exceeds_threshold",
]

OUTLIER_FIELDS = [
    "boundary_id",
    "x",
    "y",
    "segment_id",
    "block_id",
    "fused_gradient",
    "original_gradient",
    "gradient_difference",
    "absolute_difference",
    "threshold",
]


@dataclass
class ProcessedSample:
    corrected_blocks: list[np.ndarray]
    corrected_mosaic: np.ndarray
    fused: np.ndarray
    original_mosaic: np.ndarray
    predicted_mask: np.ndarray
    segment_rows: list[dict[str, Any]]
    registration_rows: list[dict[str, Any]]
    seam_rows: list[dict[str, Any]]
    suspected: list[dict[str, Any]]
    artifact_rows: list[dict[str, Any]]
    artifact_stats: dict[str, Any]
    mask_stats: dict[str, Any]
    detection_stats: dict[str, Any]
    cumulative_shifts: list[tuple[int, int]]


@dataclass
class PipelineResult:
    output_dir: Path
    db_path: Path
    section_id: str
    batch_id: str
    seed: int
    config: PipelineConfig
    sample: Sample
    processed: ProcessedSample
    summary: dict[str, Any]
    comparison: dict[str, Any]
    outputs: dict[str, str] = field(default_factory=dict)


def _raw_naive_mosaic(sample: Sample) -> np.ndarray:
    mosaic = np.zeros((sample.height, sample.width), dtype=np.uint8)
    for block, raw in zip(sample.blocks, sample.raw_blocks):
        x_start = int(block["x_start"])
        x_end = int(block["x_end"])
        mosaic[:, x_start:x_end] = raw[
            :, sample.overlap : sample.overlap + int(block["width"])
        ]
    return mosaic


def process_sample(sample: Sample, config: PipelineConfig) -> ProcessedSample:
    validate_sample(sample)
    corrected_blocks, segment_rows = estimate_illumination(sample, config)
    registration_rows, cumulative_shifts = register_seams(
        corrected_blocks,
        sample,
        config,
    )
    corrected_mosaic = assemble_valid_mosaic(corrected_blocks, sample, cumulative_shifts)
    fused_float, _ = fuse_seams(corrected_blocks, sample, cumulative_shifts, config)
    original_mosaic = assemble_valid_mosaic(corrected_blocks, sample, cumulative_shifts)
    fused = np.rint(np.clip(fused_float, 0.0, 255.0)).astype(np.uint8)
    corrected = np.rint(np.clip(corrected_mosaic, 0.0, 255.0)).astype(np.uint8)
    original = np.rint(np.clip(original_mosaic, 0.0, 255.0)).astype(np.uint8)

    predicted_mask, suspected, detection_stats = detect_damage(fused, config, sample)
    mask_stats = mask_metrics(predicted_mask, sample.damage_mask)
    artifact_rows, artifact_stats = artifact_boundary_statistics(
        fused,
        original,
        sample.damage_mask,
        sample,
        config,
    )
    seam_rows = seam_quality_metrics(
        fused,
        predicted_mask,
        sample.damage_mask,
        sample,
        config,
    )
    return ProcessedSample(
        corrected_blocks=corrected_blocks,
        corrected_mosaic=corrected,
        fused=fused,
        original_mosaic=original,
        predicted_mask=predicted_mask,
        segment_rows=segment_rows,
        registration_rows=registration_rows,
        seam_rows=seam_rows,
        suspected=suspected,
        artifact_rows=artifact_rows,
        artifact_stats=artifact_stats,
        mask_stats=mask_stats,
        detection_stats=detection_stats,
        cumulative_shifts=cumulative_shifts,
    )


def _serializable_rows(rows: list[dict[str, Any]], fields: list[str]) -> list[dict[str, Any]]:
    return canonical_rows(rows, fields)


def _run_fingerprint(processed: ProcessedSample, sample: Sample) -> str:
    payload = {
        "width": sample.width,
        "height": sample.height,
        "segment_parameters": _serializable_rows(processed.segment_rows, SEGMENT_FIELDS),
        "registrations": _serializable_rows(processed.registration_rows, REGISTRATION_FIELDS),
        "seam_metrics": _serializable_rows(processed.seam_rows, SEAM_METRIC_FIELDS),
        "artifact_stats": {
            key: round(float(value), 6)
            for key, value in processed.artifact_stats.items()
            if isinstance(value, (int, float, np.integer, np.floating))
        },
        "artifact_points": [
            [row["x"], row["y"], round(float(row["gradient_difference"]), 6)]
            for row in processed.artifact_rows
        ],
        "predicted_mask_sha256": sha256_array(processed.predicted_mask),
        "fused_mosaic_sha256": sha256_array(processed.fused),
    }
    return sha256_json(payload)


def _determinism_audit(
    sample: Sample,
    config: PipelineConfig,
    first: ProcessedSample,
) -> dict[str, Any]:
    second = process_sample(sample, config)
    masks_equal = np.array_equal(first.predicted_mask, second.predicted_mask)
    mosaics_equal = np.array_equal(first.fused, second.fused)
    corrected_equal = np.array_equal(first.corrected_mosaic, second.corrected_mosaic)
    segment_equal = canonical_rows(first.segment_rows, SEGMENT_FIELDS) == canonical_rows(
        second.segment_rows, SEGMENT_FIELDS
    )
    registration_equal = canonical_rows(
        first.registration_rows, REGISTRATION_FIELDS
    ) == canonical_rows(second.registration_rows, REGISTRATION_FIELDS)
    seams_equal = canonical_rows(first.seam_rows, SEAM_METRIC_FIELDS) == canonical_rows(
        second.seam_rows, SEAM_METRIC_FIELDS
    )
    artifacts_equal = canonical_rows(first.artifact_rows, ARTIFACT_FIELDS) == canonical_rows(
        second.artifact_rows, ARTIFACT_FIELDS
    )
    return {
        "repeat_run_masks_equal": bool(masks_equal),
        "repeat_run_mosaics_equal": bool(mosaics_equal),
        "repeat_run_corrected_equal": bool(corrected_equal),
        "repeat_run_segment_parameters_equal": bool(segment_equal),
        "repeat_run_registrations_equal": bool(registration_equal),
        "repeat_run_seam_metrics_equal": bool(seams_equal),
        "repeat_run_artifact_points_equal": bool(artifacts_equal),
        "repeat_run_identical": bool(
            masks_equal
            and mosaics_equal
            and corrected_equal
            and segment_equal
            and registration_equal
            and seams_equal
            and artifacts_equal
        ),
    }


def _save_outputs(
    output_dir: Path,
    sample: Sample,
    processed: ProcessedSample,
    config: PipelineConfig,
) -> dict[str, str]:
    raw_mosaic = _raw_naive_mosaic(sample)
    predicted_png = processed.predicted_mask.astype(np.uint8) * 255
    truth_png = sample.damage_mask.astype(np.uint8) * 255
    diagnostic = build_diagnostic_image(
        processed.fused,
        processed.seam_rows,
        processed.predicted_mask,
        sample.damage_mask,
        sample,
    )

    write_png(output_dir / "generated_raw.png", raw_mosaic)
    write_png(output_dir / "illumination_corrected.png", processed.corrected_mosaic)
    write_png(output_dir / "fused_mosaic.png", processed.fused)
    write_png(output_dir / "damage_mask.png", predicted_png)
    write_png(output_dir / "damage_truth.png", truth_png)
    write_png(output_dir / "diagnostic.png", diagnostic)
    save_json(output_dir / "artifact_statistics.json", processed.artifact_stats)
    save_json(output_dir / "mask_metrics.json", processed.mask_stats)
    save_json(output_dir / "detection_statistics.json", processed.detection_stats)

    write_csv(output_dir / "segment_parameters.csv", processed.segment_rows, SEGMENT_FIELDS)
    write_csv(
        output_dir / "registration_displacements.csv",
        processed.registration_rows,
        REGISTRATION_FIELDS,
    )
    write_csv(output_dir / "seam_metrics.csv", processed.seam_rows, SEAM_METRIC_FIELDS)
    write_csv(
        output_dir / "seam_conclusions.csv",
        processed.seam_rows,
        SEAM_METRIC_FIELDS,
    )
    unqualified = [
        row for row in processed.seam_rows if row["conclusion"] == "unqualified"
    ]
    write_csv(output_dir / "unqualified_seams.csv", unqualified, SEAM_METRIC_FIELDS)

    write_csv(output_dir / "artifact_boundary_points.csv", processed.artifact_rows, ARTIFACT_FIELDS)
    outliers = [row for row in processed.artifact_rows if row["exceeds_threshold"]]
    csv_outliers = [
        {
            **row,
            "threshold": float(config.artifact_threshold),
        }
        for row in outliers
    ]
    write_csv(output_dir / "artifact_outliers.csv", csv_outliers, OUTLIER_FIELDS)
    write_csv(output_dir / "suspected_damage.csv", processed.suspected)
    write_csv(
        output_dir / "damage_regions.csv",
        sample.damage_regions,
        ["region_id", "type", "bbox", "area", "points"],
    )
    write_csv(
        output_dir / "repeat_texture_regions.csv",
        sample.repeat_regions,
        ["region_id", "bbox", "method", "echo_shift"],
    )
    return {
        "generated_raw": "generated_raw.png",
        "illumination_corrected": "illumination_corrected.png",
        "fused_mosaic": "fused_mosaic.png",
        "damage_mask": "damage_mask.png",
        "damage_truth": "damage_truth.png",
        "diagnostic": "diagnostic.png",
        "artifact_statistics": "artifact_statistics.json",
        "mask_metrics": "mask_metrics.json",
        "detection_statistics": "detection_statistics.json",
        "segment_parameters": "segment_parameters.csv",
        "registration_displacements": "registration_displacements.csv",
        "seam_metrics": "seam_metrics.csv",
        "seam_conclusions": "seam_conclusions.csv",
        "unqualified_seams": "unqualified_seams.csv",
        "artifact_boundary_points": "artifact_boundary_points.csv",
        "artifact_outliers": "artifact_outliers.csv",
        "suspected_damage": "suspected_damage.csv",
        "damage_regions": "damage_regions.csv",
        "repeat_texture_regions": "repeat_texture_regions.csv",
    }


def _summary_payload(
    *,
    section_id: str,
    batch_id: str,
    seed: int,
    config: PipelineConfig,
    sample: Sample,
    processed: ProcessedSample,
    outputs: dict[str, str],
    run_fingerprint: str,
    determinism_audit: dict[str, Any] | None,
) -> dict[str, Any]:
    qualified = [
        row["seam_id"] for row in processed.seam_rows if row["conclusion"] == "qualified"
    ]
    unqualified = [
        row["seam_id"] for row in processed.seam_rows if row["conclusion"] == "unqualified"
    ]
    return {
        "schema_version": "pavement-seam-report-v1",
        "section_id": section_id,
        "batch_id": batch_id,
        "seed": int(seed),
        "config": config.to_dict(),
        "config_fingerprint": config.fingerprint,
        "target_median": float(sample.target_median),
        "block_count": sample.block_count,
        "seam_count": sample.seam_count,
        "segment_parameters": _serializable_rows(processed.segment_rows, SEGMENT_FIELDS),
        "all_segment_directions_consistent": bool(
            all(row["direction_consistent"] for row in processed.segment_rows)
        ),
        "registrations": _serializable_rows(
            processed.registration_rows, REGISTRATION_FIELDS
        ),
        "all_registration_errors_within_one_pixel": bool(
            all(
                abs(row["dx_error"]) <= 1 and abs(row["dy_error"]) <= 1
                for row in processed.registration_rows
            )
        ),
        "seam_metrics": _serializable_rows(processed.seam_rows, SEAM_METRIC_FIELDS),
        "qualified_seams": qualified,
        "unqualified_seams": unqualified,
        "mask_metrics": {
            key: (
                round(float(value), 6)
                if isinstance(value, (float, np.floating))
                else int(value)
            )
            for key, value in processed.mask_stats.items()
        },
        "artifact_statistics": {
            key: (
                round(float(value), 6)
                if isinstance(value, (float, np.floating))
                else int(value)
            )
            for key, value in processed.artifact_stats.items()
        },
        "detection_statistics": {
            key: (
                round(float(value), 6)
                if isinstance(value, (float, np.floating))
                else int(value)
            )
            for key, value in processed.detection_stats.items()
        },
        "predicted_mask_sha256": sha256_array(processed.predicted_mask),
        "fused_mosaic_sha256": sha256_array(processed.fused),
        "conclusion_sha256": conclusion_fingerprint(processed.seam_rows),
        "run_fingerprint": run_fingerprint,
        "determinism_audit": determinism_audit,
        "outputs": outputs,
    }


def run_pipeline(
    seed: int = 42,
    output_dir: str | Path = "outputs",
    *,
    section_id: str | None = None,
    batch_id: str = "default",
    config: PipelineConfig | None = None,
    sample: Sample | str | Path | None = None,
    db_path: str | Path | None = None,
    check_repeat: bool = False,
) -> PipelineResult:
    config = config or PipelineConfig()
    output = ensure_dir(output_dir)
    if isinstance(sample, (str, Path)):
        loaded = load_sample(sample)
    elif isinstance(sample, Sample):
        loaded = sample
        validate_sample(loaded)
    else:
        loaded = generate_sample(int(seed))
    seed = int(loaded.seed)
    section_id = section_id or f"road_seed_{seed}"
    database = Path(db_path) if db_path is not None else output / "conclusions.sqlite"

    save_sample(loaded, output)
    processed = process_sample(loaded, config)
    run_fingerprint = _run_fingerprint(processed, loaded)
    determinism_audit = _determinism_audit(loaded, config, processed) if check_repeat else None
    outputs = _save_outputs(output, loaded, processed, config)
    outlier_rows = [
        {**row, "threshold": float(config.artifact_threshold)}
        for row in processed.artifact_rows
        if row["exceeds_threshold"]
    ]

    comparison = store_run(
        database,
        section_id=section_id,
        batch_id=batch_id,
        seed=seed,
        config_fingerprint=config.fingerprint,
        config=config.to_dict(),
        run_fingerprint=run_fingerprint,
        width=loaded.width,
        height=loaded.height,
        mask_metrics=processed.mask_stats,
        brightness_tolerance=config.brightness_tolerance,
        variance_tolerance=config.variance_tolerance,
        mask_sha256=sha256_array(processed.predicted_mask),
        mosaic_sha256=sha256_array(processed.fused),
        seam_rows=processed.seam_rows,
        outliers=outlier_rows,
    )
    readback_rows = read_section_conclusions(
        database,
        section_id,
        run_id=comparison["run_id"],
    )
    readback_comparison = compare_seam_rows(readback_rows, processed.seam_rows)
    comparison["readback_verified"] = bool(readback_comparison["identical"])
    comparison["readback_mismatch_count"] = int(readback_comparison["mismatch_count"])
    summary = _summary_payload(
        section_id=section_id,
        batch_id=batch_id,
        seed=seed,
        config=config,
        sample=loaded,
        processed=processed,
        outputs=outputs,
        run_fingerprint=run_fingerprint,
        determinism_audit=determinism_audit,
    )
    summary["run_id"] = comparison["run_id"]
    summary["database"] = "conclusions.sqlite" if db_path is None else str(db_path)
    summary["comparison"] = comparison
    save_json(output / "summary.json", summary)
    save_json(output / "comparison.json", comparison)
    return PipelineResult(
        output_dir=output,
        db_path=Path(database),
        section_id=section_id,
        batch_id=batch_id,
        seed=seed,
        config=config,
        sample=loaded,
        processed=processed,
        summary=summary,
        comparison=comparison,
        outputs=outputs,
    )
