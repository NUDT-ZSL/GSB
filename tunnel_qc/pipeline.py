"""End-to-end inspection pipeline."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .attribution import attribute_components, attribute_region
from .classification import (
    apply_seam_consistency,
    boundary_mask,
    build_partition_components,
    merge_small_components,
)
from .config import CLASS_IDS, CLASS_NAMES, SCHEMA_VERSION, load_thresholds
from .grading import grade_measurements, priority_list
from .metrics import aggregate_heatmaps, compute_window_table
from .reporting import (
    flatten_grades,
    render_heatmap,
    render_multiscale_heatmaps,
    render_partition_overlay,
    save_mask,
    scale_semantics,
    write_csv,
    write_json,
)
from .seams import measure_all_seams
from .selfcheck import build_acceptance_report
from .validation import (
    column_to_mileage,
    compose_reference,
    mileage_label,
    validate_dataset,
)


WINDOW_FIELDS = [
    "scale", "window_px", "x0", "y0", "x1", "y1",
    "psnr", "ssim", "mae", "mean_delta", "structural_residual",
    "gradient_energy_pano", "gradient_energy_ref", "hf_ratio",
    "class", "class_confidence", "quality",
    "brightness_score", "misalignment_score", "blur_score",
]

SEAM_RAW_FIELDS = [
    "segment_id", "seam_id", "x_column", "y_start", "y_end",
    "orientation", "left_frame", "right_frame",
    "left_shift_px", "right_shift_px",
    "displacement_px", "subpixel_displacement_px", "displacement_confidence",
    "peak_correlation", "correlation_margin",
    "brightness_delta_luma", "brightness_confidence", "brightness_row_spread",
    "left_brightness_offset_luma", "right_brightness_offset_luma",
    "hf_left", "hf_right", "hf_balance_ratio",
    "left_probe_columns", "right_probe_columns", "cause",
]

GRADE_FIELDS = [
    "seam_id", "segment_id", "x_column", "y_start", "y_end",
    "mileage_label", "mileage_m", "grade", "priority_score",
    "displacement_px", "subpixel_displacement_px", "displacement_confidence",
    "brightness_delta_luma", "brightness_confidence", "hf_balance_ratio",
    "cause", "primary_frame", "secondary_frame",
    "reason_codes", "reasons_zh", "criteria",
]

PRIORITY_FIELDS = [
    "priority_rank", "grade", "priority_score", "seam_id", "segment_id",
    "mileage_label", "mileage_m", "x_column", "y_start", "y_end",
    "displacement_px", "subpixel_displacement_px", "displacement_confidence",
    "brightness_delta_luma", "brightness_confidence", "hf_balance_ratio",
    "cause", "primary_frame", "secondary_frame", "reasons_zh",
]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _enrich_with_attribution(dataset: Any, measurements: list[dict[str, Any]],
                             cfg: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    band = int(cfg["classification"]["seam_band_half_width"])
    enriched: list[dict[str, Any]] = []
    attrs: list[dict[str, Any]] = []
    for m in measurements:
        x = int(m["x_column"])
        region = {"x0": max(0, x - band), "x1": x + band + 1,
                  "y0": int(m["y_start"]), "y1": int(m["y_end"])}
        attr = attribute_region(dataset, region, cfg)
        attrs.append({
            "segment_id": m["segment_id"],
            "seam_id": m["seam_id"],
            "x_column": x,
            "y_start": m["y_start"],
            "y_end": m["y_end"],
            **{k: attr[k] for k in ("primary_frame", "secondary_frame",
                                   "overlap_tie_break_used")},
            "ranking": attr["ranking"],
        })
        enriched.append({**m, "primary_frame": attr["primary_frame"],
                         "secondary_frame": attr["secondary_frame"]})
    return enriched, attrs


def run_inspection(data_dir: str | Path, out_dir: str | Path,
                   threshold_path: str | Path | None = None,
                   run_selfcheck: bool = True) -> dict[str, Any]:
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = load_thresholds(threshold_path)
    dataset, validation_report = validate_dataset(data_dir, cfg)
    write_json(out_dir / "validation.json", validation_report)
    if dataset is None:
        diagnostics = {
            "schema": SCHEMA_VERSION,
            "status": "rejected",
            "validation": validation_report,
            "statistics_run": False,
        }
        write_json(out_dir / "diagnostics.json", diagnostics)
        return {
            "status": "rejected",
            "code": validation_report["code"],
            "validation": validation_report,
        }

    reference = compose_reference(dataset)
    window_rows = compute_window_table(dataset.panorama, reference, cfg)
    heat = aggregate_heatmaps(window_rows, dataset.panorama.shape, cfg)
    raw_measurements = measure_all_seams(dataset, cfg)
    labels, seam_decisions = apply_seam_consistency(
        heat["labels"], dataset.seams, raw_measurements, cfg
    )
    labels = merge_small_components(labels, int(cfg["classification"]["min_component_area"]))
    components = build_partition_components(labels, dataset)
    component_attrs = attribute_components(dataset, components, cfg)
    enriched_measurements, seam_attrs = _enrich_with_attribution(dataset, raw_measurements, cfg)
    graded = grade_measurements(enriched_measurements, cfg, dataset)
    priorities = priority_list(graded)

    # Raw measurement table stays independent of thresholds and grading.
    write_csv(out_dir / "window_metrics.csv", window_rows, WINDOW_FIELDS)
    write_csv(out_dir / "seam_measurements.csv", raw_measurements, SEAM_RAW_FIELDS)
    write_csv(out_dir / "seam_grades.csv", flatten_grades(graded), GRADE_FIELDS)
    write_csv(out_dir / "rework_priority.csv", priorities, PRIORITY_FIELDS)

    seam_x = [int(s["x_column"]) for s in dataset.seams]
    save_mask(out_dir / "partition_mask.png", labels)
    for scale in scale_semantics():
        name = scale["name"]
        panel = render_heatmap(
            dataset, heat["per_scale_quality"][name],
            f"{name.upper()} window={scale['window_px']}px stride={scale['stride_px']}px "
            f"({scale['captures']})", seam_x,
        )
        panel.save(out_dir / f"heatmap_{name}.png", optimize=False)
    render_multiscale_heatmaps(
        dataset, heat["per_scale_quality"], heat["combined_quality"],
        list(cfg.get("metric_scales", [])) or [
            {"name": s["name"], "window": s["window_px"], "stride": s["stride_px"],
             "granularity": s["captures"]} for s in scale_semantics()
        ],
        seam_x,
    ).save(out_dir / "heatmap_multiscale.png", optimize=False)
    render_partition_overlay(dataset, labels, dataset.seams).save(
        out_dir / "partition_overlay.png", optimize=False
    )

    boundary_count = int(np.count_nonzero(boundary_mask(labels)))
    class_area = {CLASS_NAMES[i]: int(np.count_nonzero(labels == i))
                  for i in range(len(CLASS_IDS))}
    boundary_json = {
        "schema": "lining_partition_boundaries/v1",
        "labels": {name: int(i) for i, name in CLASS_NAMES.items()},
        "class_area_px": class_area,
        "boundary_pixel_count": boundary_count,
        "components": components,
        "seam_decisions": seam_decisions,
        "merge_rules": {
            "adjacent_window_conflict": "confidence-weighted votes; ties resolved by seam_conflict_priority",
            "small_component": f"components below {cfg['classification']['min_component_area']} px merge into dominant neighbor",
            "seam_segment": "one class per seam segment band; physical seam signature outranks window majority",
        },
    }
    write_json(out_dir / "partition_boundaries.json", boundary_json)

    seam_attr_json = {
        "schema": "lining_seam_attribution/v1",
        "seams": seam_attrs,
        "components": component_attrs,
        "tie_rule": "if top scores are within 5%, overlap-band residual evidence orders primary/secondary",
    }
    write_json(out_dir / "attribution.json", seam_attr_json)

    grade_counts = {g: sum(1 for r in graded if r["grade"] == g)
                    for g in ("rework", "observe", "pass")}
    diagnostics = {
        "schema": SCHEMA_VERSION,
        "status": "ok",
        "validation": validation_report,
        "calibration": {
            "origin_mileage_m": dataset.calibration["origin_mileage_m"],
            "slope_px_per_m": dataset.calibration["slope_px_per_m"],
            "first_mileage_label": "K1+000",
            "last_column_mileage_label": mileage_label(
                float(column_to_mileage(dataset, dataset.panorama.shape[1] - 1))
            ),
        },
        "metric_scales": scale_semantics(),
        "window_metrics": {
            "rows": len(window_rows),
            "coverage": "full panorama at every scale (edge-clamped final windows)",
            "psnr_cap_db": cfg["metrics"]["psnr_cap_db"],
            "ssim_definition": "patch-level mean/variance/covariance SSIM",
        },
        "partition": {
            "components": components,
            "class_area_px": class_area,
            "boundary_pixel_count": boundary_count,
            "seam_decisions": seam_decisions,
        },
        "seam_measurements": raw_measurements,
        "seam_grades": graded,
        "grade_counts": grade_counts,
        "rework_priority": priorities,
        "source_attribution": seam_attr_json,
        "classification_thresholds": cfg["classification"],
        "grading_thresholds": cfg["grading"],
        "seam_thresholds": cfg["seams"],
        "outputs": [
            "heatmap_fine.png", "heatmap_medium.png", "heatmap_coarse.png",
            "heatmap_multiscale.png", "partition_mask.png", "partition_overlay.png",
            "window_metrics.csv", "seam_measurements.csv", "seam_grades.csv",
            "rework_priority.csv", "partition_boundaries.json", "attribution.json",
            "diagnostics.json", "source_index_snapshot.json", "comparison_baseline.json",
            "validation.json",
        ],
    }
    write_json(out_dir / "diagnostics.json", diagnostics)

    raw_by_segment = {m["segment_id"]: {k: m[k] for k in SEAM_RAW_FIELDS}
                      for m in raw_measurements}
    grade_by_segment = {g["segment_id"]: {
        "grade": g["grade"], "priority_score": g["priority_score"],
        "reason_codes": g["reason_codes"], "reasons_zh": g["reasons_zh"],
        "primary_frame": g.get("primary_frame"), "secondary_frame": g.get("secondary_frame"),
    } for g in graded}
    snapshot = {
        "schema": "lining_source_index_snapshot/v1",
        "source_index": dataset.source_index,
        "file_hashes": dataset.file_hashes,
        "panorama_sha256": dataset.file_hashes.get("panorama.png"),
        "frozen_measurements": raw_by_segment,
        "diagnosis": {
            "components": components,
            "grades": grade_by_segment,
            "priority": priorities,
        },
    }
    write_json(out_dir / "source_index_snapshot.json", snapshot)
    baseline = {
        "schema": "lining_comparison_baseline/v1",
        "input_hashes": dataset.file_hashes,
        "measurement_keys": list(raw_by_segment.keys()),
        "seam_measurements": raw_by_segment,
        "grades": grade_by_segment,
        "components": components,
        "priority": priorities,
    }
    write_json(out_dir / "comparison_baseline.json", baseline)

    acceptance: dict[str, Any] = {"status": "skipped", "reason": "self-check disabled"}
    if run_selfcheck:
        acceptance = build_acceptance_report(
            dataset, data_dir / "ground_truth.json", dataset.panorama, reference,
            window_rows, labels, raw_measurements, cfg,
        )
        write_json(out_dir / "acceptance_report.json", acceptance)

    summary = {
        "schema": "lining_run_summary/v1",
        "status": "ok",
        "validation": "accepted",
        "window_rows": len(window_rows),
        "components": len(components),
        "seam_segments": len(raw_measurements),
        "grade_counts": grade_counts,
        "priority_top3": priorities[:3],
        "acceptance_status": acceptance.get("status"),
    }
    write_json(out_dir / "run_summary.json", summary)
    return summary
