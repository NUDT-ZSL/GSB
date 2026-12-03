"""End-to-end roll loading, detection and deterministic artifact writing."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .blocks import BlockData, extract_blocks
from .config import validate_roll_geometry
from .dictionary import DictionaryResult, build_dictionary
from .errors import ConfigError, EmptyCandidatesError, ParameterError, RunError
from .io_utils import (
    file_sha256,
    heatmap_rgb,
    json_hash,
    read_json,
    read_npy_image,
    save_npy,
    write_json,
    write_png,
)
from .metrics import evaluate_truth
from .regions import Region, aggregate_regions


@dataclass
class RollInput:
    roll_id: str
    roll_dir: Path
    image: np.ndarray
    meters: dict[str, Any]
    record: dict[str, Any]
    image_path: Path
    truth_mask: np.ndarray | None
    truth_metadata: dict[str, Any] | None


@dataclass
class AnalysisResult:
    roll_id: str
    blocks: BlockData
    dictionary: DictionaryResult
    score_map: np.ndarray
    candidate_mask: np.ndarray
    regions: list[Region]
    anomaly_mask: np.ndarray
    discarded_regions: list[dict[str, Any]]
    signature: dict[str, str]


def discover_roll_dirs(path: str | Path) -> list[Path]:
    path = Path(path)
    if not path.exists():
        raise RunError("roll_dir", f"卷目录不存在: {path}")
    if (path / "roll.json").exists() or (
        (path / "meters.json").exists()
        and any(path.glob("*.npy"))
    ):
        return [path]
    candidates = [
        child
        for child in sorted(path.iterdir())
        if child.is_dir() and (child / "roll.json").exists()
    ]
    if not candidates:
        raise RunError("roll_dir", f"目录中未发现包含 roll.json 的卷: {path}")
    return candidates


def _resolve_roll_file(roll_dir: Path, record: dict[str, Any], key: str, default: str) -> Path:
    value = record.get(key, default)
    if not isinstance(value, str) or not value:
        raise RunError(f"roll.{key}", "卷元数据中的文件字段必须为非空字符串")
    return roll_dir / value


def load_roll(path: str | Path) -> RollInput:
    roll_dir = Path(path)
    roll_json_path = roll_dir / "roll.json"
    if roll_json_path.exists():
        record = read_json(roll_json_path, field="roll")
        if not isinstance(record, dict):
            raise RunError("roll", "roll.json 顶层必须为 JSON 对象")
    else:
        record = {}
    roll_id = record.get("roll_id", roll_dir.name)
    if not isinstance(roll_id, str) or not roll_id:
        raise RunError("roll.roll_id", "卷号必须为非空字符串")
    image_path = _resolve_roll_file(roll_dir, record, "image_file", "fabric.npy")
    if image_path.suffix.lower() != ".npy":
        raise RunError("roll.image_file", "当前离线组件支持 .npy 灰度布面图像")
    image = read_npy_image(image_path)

    meters_path = _resolve_roll_file(roll_dir, record, "meters_file", "meters.json")
    meters = read_json(meters_path, field="meters")
    if not isinstance(meters, dict):
        raise RunError("meters", "米标记录顶层必须为 JSON 对象")
    for field in ("start_meter", "pixels_per_meter"):
        if field not in meters:
            raise RunError(f"meters.{field}", "米标记录缺少必需字段")
    start_meter = float(meters["start_meter"])
    ppm = float(meters["pixels_per_meter"])
    if not np.isfinite(start_meter) or not np.isfinite(ppm) or ppm <= 0.0:
        raise RunError("meters.pixels_per_meter", "米标比例必须为正数")
    meters = dict(meters)
    meters["roll_id"] = roll_id
    meters["start_meter"] = start_meter
    meters["pixels_per_meter"] = ppm
    meters["end_meter"] = start_meter + image.shape[0] / ppm

    truth_mask: np.ndarray | None = None
    truth_metadata: dict[str, Any] | None = None
    truth_path = _resolve_roll_file(
        roll_dir, record, "truth_mask_file", "truth_mask.npy"
    )
    truth_meta_path = _resolve_roll_file(
        roll_dir, record, "truth_metadata_file", "truth_metadata.json"
    )
    if truth_path.exists():
        truth_mask = np.load(truth_path, allow_pickle=False)
    if truth_meta_path.exists():
        truth_metadata = read_json(truth_meta_path, field="truth_metadata")
    return RollInput(
        roll_id=roll_id,
        roll_dir=roll_dir,
        image=image,
        meters=meters,
        record=record,
        image_path=image_path,
        truth_mask=truth_mask,
        truth_metadata=truth_metadata,
    )


def _core_signature(
    regions: list[Region],
    anomaly_mask: np.ndarray,
) -> dict[str, str]:
    grading = [
        {
            "id": region.region_id,
            "meter_start": region.meter_start,
            "meter_end": region.meter_end,
            "pixel_bbox_xyxy": list(region.pixel_bbox),
            "area_px": region.area_px,
            "confidence": region.confidence,
            "grade": region.grade,
        }
        for region in regions
    ]
    inspection = [item for item in grading if item["grade"] != "忽略"]
    mask_bytes = np.asarray(anomaly_mask, dtype=np.uint8).tobytes(order="C")
    import hashlib

    return {
        "anomaly_mask_sha256": hashlib.sha256(mask_bytes).hexdigest(),
        "grading_sha256": json_hash(grading),
        "inspection_sha256": json_hash(inspection),
    }


def analyze_roll(roll: RollInput, config: dict[str, Any]) -> AnalysisResult:
    validate_roll_geometry(config, roll.image.shape[0], roll.image.shape[1])
    blocks = extract_blocks(roll.image, config)
    dictionary = build_dictionary(
        blocks.feature_vectors, config, blocks.grid_w
    )
    score_map = dictionary.scores.reshape(blocks.grid_h, blocks.grid_w)
    candidate_mask = (
        score_map > float(config["detection"]["residual_threshold"])
    )
    if not np.any(candidate_mask):
        raise EmptyCandidatesError(roll.roll_id)
    regions, block_anomaly_mask, discarded = aggregate_regions(
        candidate_mask=candidate_mask,
        score_map=score_map,
        texture_angle=blocks.texture_angle_rad,
        image_h=blocks.image_h,
        image_w=blocks.image_w,
        block_h=blocks.block_h,
        block_w=blocks.block_w,
        start_meter=float(roll.meters["start_meter"]),
        pixels_per_meter=float(roll.meters["pixels_per_meter"]),
        config=config,
    )
    anomaly_mask = _refine_anomaly_mask(
        blocks=blocks,
        dictionary=dictionary,
        regions=regions,
        config=config,
    )
    if not np.any(anomaly_mask):
        anomaly_mask = block_anomaly_mask
    signature = _core_signature(regions, anomaly_mask)
    return AnalysisResult(
        roll_id=roll.roll_id,
        blocks=blocks,
        dictionary=dictionary,
        score_map=score_map,
        candidate_mask=candidate_mask,
        regions=regions,
        anomaly_mask=anomaly_mask,
        discarded_regions=discarded,
        signature=signature,
    )


def _dilate_within(mask: np.ndarray, iterations: int, allowed: np.ndarray) -> np.ndarray:
    result = mask.copy()
    for _ in range(iterations):
        padded = np.pad(result, 1, mode="constant", constant_values=False)
        expanded = (
            result
            | padded[:-2, 1:-1]
            | padded[2:, 1:-1]
            | padded[1:-1, :-2]
            | padded[1:-1, 2:]
        )
        result = expanded & allowed
    return result


def _refine_anomaly_mask(
    blocks: BlockData,
    dictionary: DictionaryResult,
    regions: list[Region],
    config: dict[str, Any],
) -> np.ndarray:
    """Turn candidate blocks into pixel-level reconstruction-residual masks."""

    threshold = float(config["detection"]["pixel_residual_threshold"])
    thin_mad_k = float(config["detection"]["thin_pixel_mad_k"])
    dilation = int(config["detection"]["pixel_dilation_px"])
    anomaly_mask = np.zeros((blocks.image_h, blocks.image_w), dtype=bool)
    residual_cache: dict[tuple[int, int], np.ndarray] = {}

    for region in regions:
        if region.grade_code == "ignored":
            continue
        thin_region = (
            region.aspect_ratio >= float(config["detection"]["thin_aspect_ratio"])
            and min(region.width_px, region.height_px)
            <= float(config["detection"]["thin_max_width_px"])
        )
        allowed = np.zeros_like(anomaly_mask)
        region_mask = np.zeros_like(anomaly_mask)
        for row, col in region.block_coords:
            y0 = max(0, row * blocks.block_h)
            y1 = min(blocks.image_h, (row + 1) * blocks.block_h)
            x0 = max(0, col * blocks.block_w)
            x1 = min(blocks.image_w, (col + 1) * blocks.block_w)
            allowed[y0:y1, x0:x1] = True
            key = (row, col)
            if key not in residual_cache:
                patch = blocks.texture_features[row, col].astype(np.float64).reshape(-1)
                reconstructed = dictionary.basis @ (dictionary.basis.T @ patch)
                residual_cache[key] = np.abs(patch - reconstructed).reshape(
                    blocks.block_h, blocks.block_w
                )
            residual = residual_cache[key][: y1 - y0, : x1 - x0]
            pixel_limit = threshold
            if thin_region:
                centre = float(np.median(residual))
                mad = float(np.median(np.abs(residual - centre)))
                pixel_limit = max(
                    threshold, centre + thin_mad_k * 1.4826 * max(0.0, mad)
                )
            region_mask[y0:y1, x0:x1] |= residual > pixel_limit
        anomaly_mask |= _dilate_within(region_mask, dilation, allowed)
    return anomaly_mask


def _region_dict(region: Region, inspection_order: int | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "region_id": region.region_id,
        "pixel_bbox_xyxy": list(region.pixel_bbox),
        "block_bbox_xyxy": list(region.block_bbox),
        "width_px": region.width_px,
        "height_px": region.height_px,
        "aspect_ratio": round(region.aspect_ratio, 6),
        "area_px": region.area_px,
        "area_blocks": region.area_blocks,
        "meter_start": round(region.meter_start, 6),
        "meter_end": round(region.meter_end, 6),
        "mean_residual": round(region.mean_score, 6),
        "max_residual": round(region.max_score, 6),
        "confidence": round(region.confidence, 6),
        "grade": region.grade,
        "grade_code": region.grade_code,
    }
    if inspection_order is not None:
        item["inspection_order"] = inspection_order
    return item


def _upsample_blocks(values: np.ndarray, bh: int, bw: int, height: int, width: int) -> np.ndarray:
    expanded = np.repeat(np.repeat(values, bh, axis=0), bw, axis=1)
    return expanded[:height, :width]


def write_result(
    roll: RollInput,
    result: AnalysisResult,
    config: dict[str, Any],
    config_path: str | Path,
    output_root: str | Path,
    truth_metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    output_dir = Path(output_root) / result.roll_id
    output_dir.mkdir(parents=True, exist_ok=True)
    blocks = result.blocks
    height, width = blocks.image_h, blocks.image_w

    save_npy(output_dir / "anomaly_mask.npy", result.anomaly_mask.astype(np.uint8))
    write_png(output_dir / "anomaly_mask.png", result.anomaly_mask.astype(np.uint8) * 255)
    save_npy(output_dir / "candidate_block_mask.npy", result.candidate_mask.astype(np.uint8))
    save_npy(output_dir / "block_baseline.npy", blocks.baseline_block.astype(np.float32))
    baseline_image = _upsample_blocks(
        blocks.baseline_block, blocks.block_h, blocks.block_w, height, width
    )
    baseline_min = float(np.min(baseline_image))
    baseline_max = float(np.max(baseline_image))
    baseline_png = (
        (baseline_image - baseline_min)
        / max(1e-9, baseline_max - baseline_min)
        * 255.0
    )
    write_png(output_dir / "block_baseline.png", baseline_png)
    save_npy(
        output_dir / "normalized_texture_features.npy",
        blocks.texture_features,
    )
    save_npy(
        output_dir / "normalized_contrast.npy",
        (blocks.corrected_contrast / blocks.texture_scale).astype(np.float32),
    )
    save_npy(
        output_dir / "normalized_gradient_energy.npy",
        np.stack((blocks.normalized_grad_x, blocks.normalized_grad_y), axis=-1).astype(
            np.float32
        ),
    )
    save_npy(
        output_dir / "illumination_residual.npy",
        blocks.illumination_residual.astype(np.float32),
    )
    save_npy(
        output_dir / "illumination_anomaly_block_mask.npy",
        blocks.illumination_anomaly.astype(np.uint8),
    )
    save_npy(output_dir / "residual_heatmap.npy", result.score_map.astype(np.float32))
    threshold = float(config["detection"]["residual_threshold"])
    heat_values = np.clip(result.score_map / max(1e-9, threshold * 2.0), 0.0, 1.0)
    heat_rgb_blocks = heatmap_rgb(heat_values)
    heat_rgb = _upsample_blocks(heat_rgb_blocks, blocks.block_h, blocks.block_w, height, width)
    write_png(output_dir / "residual_heatmap.png", heat_rgb)

    heat_summary = {
        "roll_id": result.roll_id,
        "grid_shape_hw": [blocks.grid_h, blocks.grid_w],
        "residual_threshold": threshold,
        "score_min": round(float(np.min(result.score_map)), 6),
        "score_max": round(float(np.max(result.score_map)), 6),
        "score_mean": round(float(np.mean(result.score_map)), 6),
        "score_p50": round(float(np.percentile(result.score_map, 50)), 6),
        "score_p95": round(float(np.percentile(result.score_map, 95)), 6),
        "candidate_block_count": int(np.count_nonzero(result.candidate_mask)),
        "block_count": int(result.candidate_mask.size),
        "illumination_anomaly_block_count": int(
            np.count_nonzero(blocks.illumination_anomaly)
        ),
        "texture_direction_rad": round(blocks.texture_angle_rad, 6),
        "texture_direction_deg": round(float(np.degrees(blocks.texture_angle_rad)), 6),
        "display_scale_max": round(threshold * 2.0, 6),
    }
    write_json(output_dir / "residual_heatmap_summary.json", heat_summary)

    region_items = [
        _region_dict(region) for region in result.regions
    ]
    inspection = [
        _region_dict(region, order)
        for order, region in enumerate(
            [region for region in result.regions if region.grade_code != "ignored"],
            start=1,
        )
    ]
    grade_counts = {
        grade: sum(1 for region in result.regions if region.grade == grade)
        for grade in ("确认", "可疑", "忽略")
    }
    regions_document = {
        "roll_id": result.roll_id,
        "image_shape_hw": [height, width],
        "meter_axis": {
            "start_meter": float(roll.meters["start_meter"]),
            "end_meter": round(float(roll.meters["end_meter"]), 6),
            "pixels_per_meter": float(roll.meters["pixels_per_meter"]),
        },
        "grade_counts": grade_counts,
        "region_count": len(result.regions),
        "inspection_count": len(inspection),
        "candidate_block_count": int(np.count_nonzero(result.candidate_mask)),
        "discarded_region_count": len(result.discarded_regions),
        "regions": region_items,
        "inspection_list": inspection,
        "discarded_regions": result.discarded_regions,
        "signature": result.signature,
    }
    write_json(output_dir / "regions.json", regions_document)

    parameter_snapshot = {
        "schema_version": "1.0",
        "roll_id": result.roll_id,
        "source": {
            "roll_dir": str(roll.roll_dir),
            "image_path": str(roll.image_path),
            "image_sha256": file_sha256(roll.image_path),
            "image_shape_hw": [height, width],
            "truth_used_for_detection": False,
        },
        "config_path": str(config_path),
        "config": copy.deepcopy(config),
        "processing_parameters": {
            "block_height_px": blocks.block_h,
            "block_width_px": blocks.block_w,
            "block_grid_hw": [blocks.grid_h, blocks.grid_w],
            "lighting_poly_degree": int(config["lighting"]["poly_degree"]),
            "lighting_residual_threshold": float(
                config["lighting"]["residual_threshold"]
            ),
            "residual_threshold": threshold,
            "dictionary_blocks": int(config["dictionary"]["blocks"]),
            "dictionary_blocks_used": len(result.dictionary.selected_blocks),
            "dictionary_rank": result.dictionary.rank,
            "dictionary_trim_mad_k": float(
                config["dictionary"]["trim_mad_k"]
            ),
        },
        "lighting_fit": {
            "polynomial_coefficients": [
                round(float(value), 10)
                for value in blocks.baseline_poly.tolist()
            ],
            "texture_angle_rad": round(blocks.texture_angle_rad, 8),
            "texture_angle_deg": round(float(np.degrees(blocks.texture_angle_rad)), 8),
            "texture_scale": round(blocks.texture_scale, 8),
        },
        "dictionary_build": {
            "selected_block_count": len(result.dictionary.selected_blocks),
            "selected_blocks_rc": result.dictionary.selected_blocks,
            "rank": result.dictionary.rank,
            "trim_limit": round(result.dictionary.trim_limit, 8),
            "rejected_blocks": result.dictionary.rejected_blocks,
            "iterations_run": result.dictionary.iterations_run,
        },
        "meter_lookup": {
            "roll_id": result.roll_id,
            "start_meter": float(roll.meters["start_meter"]),
            "end_meter": round(float(roll.meters["end_meter"]), 6),
            "regions": [
                {
                    "region_id": region.region_id,
                    "meter_start": round(region.meter_start, 6),
                    "meter_end": round(region.meter_end, 6),
                    "pixel_bbox_xyxy": list(region.pixel_bbox),
                    "grade": region.grade,
                    "grade_code": region.grade_code,
                    "confidence": round(region.confidence, 6),
                }
                for region in result.regions
            ],
        },
        "repeatability_signature": result.signature,
    }
    write_json(output_dir / "parameter_snapshot.json", parameter_snapshot)

    if truth_metrics is not None:
        metrics_document = {
            "roll_id": result.roll_id,
            "truth_independent_of_detection": True,
            "metrics": truth_metrics,
            "signature": result.signature,
        }
        write_json(output_dir / "metrics.json", metrics_document)
        write_json(output_dir / "validation.json", metrics_document)

    return {
        "roll_id": result.roll_id,
        "result_dir": str(output_dir),
        "region_count": len(result.regions),
        "inspection_count": len(inspection),
        "grade_counts": grade_counts,
        "signature": result.signature,
        "meter_range": {
            "start_meter": float(roll.meters["start_meter"]),
            "end_meter": round(float(roll.meters["end_meter"]), 6),
        },
        "meter_lookup": parameter_snapshot["meter_lookup"]["regions"],
    }


def compute_truth_metrics(
    roll: RollInput,
    result: AnalysisResult,
    config: dict[str, Any],
) -> dict[str, Any] | None:
    if roll.truth_mask is None or roll.truth_metadata is None:
        return None
    return evaluate_truth(
        anomaly_mask=result.anomaly_mask,
        truth_mask=roll.truth_mask,
        truth_metadata=roll.truth_metadata,
        edge_band_fraction=float(config["lighting"]["edge_band_fraction"]),
    )


def compare_repeated_results(first: AnalysisResult, second: AnalysisResult) -> bool:
    return first.signature == second.signature
