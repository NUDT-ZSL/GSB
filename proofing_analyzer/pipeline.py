"""End-to-end offline analysis pipeline."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .config import AnalyzerConfig
from .loader import BatchSequence, load_frame_sequence
from .segmentation import ChangeTracker, read_rgb
from .stages import (
    build_reviews,
    build_stage_segments,
    build_transitions,
    classify_stages,
)
from .texture import extract_surface_features

CSV_FIELDS = [
    "batch_id",
    "frame_index",
    "grid_index",
    "timestamp",
    "alignment",
    "stage",
    "stage_zh",
    "stage_confidence",
    "area_ratio",
    "bbox_expansion_rate",
    "bbox_growth_px_s",
    "texture_roughness",
    "edge_fragmentation",
    "dark_crack_fraction",
    "reflection_fraction",
    "texture_direction_coherence",
    "dry_crack_score",
    "wet_reflection_score",
    "collapse_score",
    "primary_surface_state",
    "needs_review",
    "temperature_c",
    "humidity_pct",
    "environment_version",
]


def _nearest_environment(
    environment: list[dict[str, Any]], frame_index: int | None
) -> dict[str, Any] | None:
    if not environment:
        return None
    if frame_index is not None:
        for reading in environment:
            if reading.get("frame_index") == frame_index:
                return reading
    return environment[min(max(0, frame_index or 0), len(environment) - 1)]


def _empty_result(grid_frame_dict: dict[str, Any], batch_id: str) -> dict[str, Any]:
    return {
        **grid_frame_dict,
        "batch_id": batch_id,
        "mask_path": None,
        "mask_pixels": 0,
        "area_ratio": 0.0,
        "area_ratio_valid_region": 0.0,
        "bbox": None,
        "bbox_width_px": 0.0,
        "bbox_height_px": 0.0,
        "bbox_area_px": 0.0,
        "bbox_diagonal_px": 0.0,
        "bbox_expansion_rate": 0.0,
        "bbox_growth_px_s": 0.0,
        "area_growth_rate": 0.0,
        "exclusions": {
            "excluded_pixels": 0,
            "excluded_ratio": 0.0,
            "by_reason": {
                "fixed_border_and_edges": 0,
                "specular_highlights": 0,
                "static_scene_edges": 0,
            },
            "spatial_distribution": {},
            "mask_area_pixels": 0,
        },
        "surface_region_pixels": 0,
        "texture_roughness": 0.0,
        "edge_fragmentation": 0.0,
        "edge_component_count": 0,
        "largest_edge_component_ratio": 0.0,
        "dark_crack_fraction": 0.0,
        "crack_contrast": 0.0,
        "reflection_fraction": 0.0,
        "reflection_component_count": 0,
        "wrinkle_energy": 0.0,
        "texture_direction_coherence": 0.0,
        "dominant_texture_direction_deg": 0.0,
        "dry_crack_score": 0.0,
        "wet_reflection_score": 0.0,
        "collapse_score": 0.0,
        "crack_reflection_cooccurrence": False,
        "direction_decision_reason": "帧缺失，无法计算",
        "primary_surface_state": "missing",
        "analysis_status": "missing_source",
    }


def _analyze_batch(
    batch: BatchSequence,
    config: AnalyzerConfig,
    output_dir: Path,
    save_masks: bool,
) -> dict[str, Any]:
    mask_dir = output_dir / "masks" / batch.batch_id
    if save_masks:
        mask_dir.mkdir(parents=True, exist_ok=True)

    images: list[np.ndarray | None] = []
    for grid_frame in batch.frames:
        if grid_frame.source_path is None:
            images.append(None)
        else:
            images.append(read_rgb(grid_frame.source_path))
    background_images = [image for image in images if image is not None]
    tracker = (
        ChangeTracker.from_frames(
            background_images,
            config.segmentation,
            background_frames=config.loader.background_frames,
        )
        if background_images
        else None
    )

    rows: list[dict[str, Any]] = []
    for grid_frame, image in zip(batch.frames, images):
        grid_dict = grid_frame.to_dict()
        if image is None or tracker is None:
            row = _empty_result(grid_dict, batch.batch_id)
            row["frame_index"] = grid_frame.source_frame_index
            rows.append(row)
            continue
        change_mask, change_stats = tracker.segment(
            image, max(grid_frame.fill_distance_s, config.loader.expected_interval_s)
        )
        texture_features, _ = extract_surface_features(image, change_mask)
        mask_relative_path: str | None = None
        if save_masks:
            mask_path = mask_dir / f"frame_{grid_frame.grid_index:06d}.png"
            Image.fromarray((change_mask.astype(np.uint8) * 255), mode="L").save(
                mask_path, format="PNG", optimize=False
            )
            mask_relative_path = str(mask_path.relative_to(output_dir))
        row = {
            **grid_dict,
            "frame_index": grid_frame.source_frame_index,
            "mask_path": mask_relative_path,
            **change_stats,
            **texture_features,
            "analysis_status": "ok",
        }
        environment = _nearest_environment(
            batch.environment, grid_frame.source_frame_index
        )
        if environment:
            row["temperature_c"] = environment.get("temperature_c")
            row["humidity_pct"] = environment.get("humidity_pct")
            row["environment_version"] = environment.get("version")
            row["environment_timestamp"] = environment.get("timestamp")
        else:
            row["temperature_c"] = None
            row["humidity_pct"] = None
            row["environment_version"] = batch.environment_version
            row["environment_timestamp"] = None
        rows.append(row)

    rows, classification_notes = classify_stages(rows, config.stage)
    for row in rows:
        environment_reading = {
            key: row.get(key)
            for key in (
                "temperature_c",
                "humidity_pct",
                "environment_version",
                "environment_timestamp",
            )
        }
        row["environment_reading"] = environment_reading

    segments = build_stage_segments(rows)
    transitions = build_transitions(rows, config.stage)
    reviews = build_reviews(rows, config.stage)
    stage_counts = {
        stage: sum(1 for row in rows if row["stage"] == stage)
        for stage in ("not_proofed", "proofing", "complete", "overproof")
    }
    summary = {
        "batch_id": batch.batch_id,
        "frames": len(rows),
        "analyzed_frames": sum(1 for row in rows if row["analysis_status"] == "ok"),
        "missing_source_frames": sum(
            1 for row in rows if row["analysis_status"] != "ok"
        ),
        "stage_counts": stage_counts,
        "stage_segments": len(segments),
        "transitions": len(transitions),
        "review_frames": len(reviews),
        "mean_confidence": round(
            float(np.mean([row["stage_confidence"] for row in rows])) if rows else 0.0,
            6,
        ),
        "mean_change_area_ratio": round(
            float(np.mean([row["area_ratio"] for row in rows])) if rows else 0.0,
            6,
        ),
        "mean_texture_roughness": round(
            float(np.mean([row["texture_roughness"] for row in rows]) if rows else 0.0),
            6,
        ),
        "classification_notes": classification_notes,
        "environment_version": batch.environment_version,
        "environment_version_consistent": batch.environment_version is not None,
    }
    return {
        "batch_id": batch.batch_id,
        "summary": summary,
        "load_summary": batch.summary,
        "load_warnings": batch.warnings,
        "environment_version": batch.environment_version,
        "environment": batch.environment,
        "frames": rows,
        "stage_segments": segments,
        "transitions": transitions,
        "reviews": reviews,
    }


def _write_batch_csvs(output_dir: Path, batch_result: dict[str, Any]) -> None:
    batch_dir = output_dir / "batches" / batch_result["batch_id"]
    batch_dir.mkdir(parents=True, exist_ok=True)
    with (batch_dir / "stages.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(batch_result["frames"])
    (batch_dir / "transitions.json").write_text(
        json.dumps(batch_result["transitions"], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (batch_dir / "reviews.json").write_text(
        json.dumps(batch_result["reviews"], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def analyze_dataset(
    source: str | Path,
    output_dir: str | Path,
    db_path: str | Path | None = None,
    config: AnalyzerConfig | None = None,
    save_masks: bool = True,
    batch_id: str | None = None,
) -> dict[str, Any]:
    """Load, segment, classify and persist every batch in a manifest."""

    config = config or AnalyzerConfig()
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    load_result = load_frame_sequence(source, config.loader, batch_id)
    batch_results = [
        _analyze_batch(batch, config, output, save_masks)
        for batch in load_result.batches
    ]
    result = {
        "schema_version": "proofing-analysis-v1",
        "source_path": load_result.source_path,
        "config": config.to_dict(),
        "load_summary": load_result.summary,
        "load_warnings": load_result.warnings,
        "batches": batch_results,
        "batch_summaries": {
            batch["batch_id"]: batch["summary"] for batch in batch_results
        },
    }
    for batch in batch_results:
        _write_batch_csvs(output, batch)
    (output / "analysis.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output / "transitions.json").write_text(
        json.dumps(
            {
                batch["batch_id"]: batch["transitions"]
                for batch in batch_results
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (output / "reviews.json").write_text(
        json.dumps(
            {batch["batch_id"]: batch["reviews"] for batch in batch_results},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    if db_path is not None:
        from .storage import AnalysisStore

        with AnalysisStore(db_path) as store:
            store.save_analysis(result)
    return result
