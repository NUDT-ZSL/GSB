from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np

from .config import ProcessingConfig
from .diagnostics import (
    build_diagnostics,
    write_html_diagnostics,
)
from .features import (
    FeatureSet,
    MatchSet,
    bidirectional_ratio_matches,
    detect_features,
    feature_summary,
)
from .fusion import (
    FrameImage,
    compute_frame_weight,
    fuse_frames,
    normalize_weights,
    restore_cached_base_weights,
)
from .io_utils import (
    load_gray_image,
    load_json,
    load_manifest,
    save_gray_image,
    save_json,
    save_mask_image,
    save_visual_image,
)
from .persistence import persist_run
from .region_analysis import (
    analyze_regions,
    build_region_grid,
    detect_halos,
)
from .registration import (
    estimate_homography,
    homography_truth_error,
    normalized_alignment,
    overlap_residuals,
    refine_homography_ecc,
    update_reprojection_record,
)


@dataclass
class FrameWork:
    frame_id: str
    index: int
    metadata: Dict[str, Any]
    record: Dict[str, Any]
    matches: MatchSet | None
    aligned: np.ndarray
    raw_aligned: np.ndarray
    valid: np.ndarray
    base_weight: np.ndarray
    eligible: bool
    weight: np.ndarray | None = None


@dataclass
class RunResult:
    input_dir: Path
    manifest: Dict[str, Any]
    config: ProcessingConfig
    frames: List[FrameWork]
    weights: np.ndarray
    fusion: Dict[str, Any]
    region_result: Dict[str, Any]
    registration: Dict[str, Any]
    matches_payload: Dict[str, Any]
    summary: Dict[str, Any]
    mode: str = "full"
    incremental: Dict[str, Any] | None = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _empty_alignment(shape: Tuple[int, int]) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    return (
        np.zeros(shape, dtype=np.float32),
        np.zeros(shape, dtype=np.float32),
        np.zeros(shape, dtype=bool),
    )


def _reference_record(frame: Dict[str, Any], features: FeatureSet) -> Dict[str, Any]:
    return {
        "frame_id": frame["id"],
        "reference": True,
        "feature_summary": feature_summary(features),
        "candidate_match_count": 0,
        "kept_match_count": 0,
        "homography": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
        "inlier_count": int(len(features.keypoints)),
        "inlier_indices": [],
        "candidate_reprojection_error": {"median": 0.0, "p95": 0.0, "max": 0.0, "mean": 0.0},
        "inlier_reprojection_error": {"median": 0.0, "p95": 0.0, "max": 0.0, "mean": 0.0},
        "registration_suspicious": False,
        "suspicious_reason": None,
        "truth_homography_error": {"mean_corner_px": 0.0, "max_corner_px": 0.0},
        "intensity_gain": 1.0,
        "intensity_offset": 0.0,
    }


def _process_alignment_and_residual(
    frame: Dict[str, Any],
    gray: np.ndarray,
    reference: np.ndarray,
    homography: np.ndarray,
    config: ProcessingConfig,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, float, float, Dict[str, Any]]:
    shape = reference.shape
    aligned, raw, valid, gain, offset = normalized_alignment(gray, reference, homography, shape)
    residual = overlap_residuals(aligned, reference, valid, config)
    suspicious = bool(residual["suspicious"])
    if not suspicious:
        residual["suspicious_bbox"] = None
        residual["suspicious_regions"] = []
    return aligned, raw, valid & (not suspicious), gain, offset, residual


def compute_run(
    input_dir: str | Path,
    config: ProcessingConfig | None = None,
    previous_dir: str | Path | None = None,
    reuse_region_analysis: bool = True,
) -> RunResult:
    config = config or ProcessingConfig()
    root, manifest = load_manifest(input_dir)
    width, height = int(manifest["width"]), int(manifest["height"])
    shape = (height, width)
    frame_metadata = manifest["frames"]
    reference_id = str(manifest["reference_frame"])
    reference_meta = next(frame for frame in frame_metadata if frame["id"] == reference_id)
    reference = load_gray_image(root / reference_meta["image"])
    reference_features = detect_features(reference, config)
    truth_homographies = {
        frame["id"]: np.asarray(frame["homography_to_reference"], dtype=np.float64)
        for frame in frame_metadata
    }

    previous = _load_previous_state(previous_dir) if previous_dir else None
    previous_ids = set(previous["frame_ids"]) if previous else set()
    reuse_frames: Dict[str, FrameWork] = {}
    old_records: Dict[str, Dict[str, Any]] = {}
    old_matches: Dict[str, Dict[str, Any]] = {}
    if previous:
        old_records = {
            item["frame_id"]: item for item in previous["registration"]["frames"]
        }
        if (Path(previous_dir) / "matches.json").exists():
            old_matches = load_json(Path(previous_dir) / "matches.json")
        for index, frame_id in enumerate(previous["frame_ids"]):
            meta = next(frame for frame in frame_metadata if frame["id"] == frame_id)
            frame_image = FrameImage(
                frame_id=frame_id,
                aligned=previous["aligned"][index],
                raw_aligned=previous["raw"][index],
                valid=previous["valid"][index],
                base_weight=previous["base_weight"][index],
                eligible=bool(old_records.get(frame_id, {}).get("eligible", True)),
                exposure_prior=float(
                    old_records.get(frame_id, {}).get("weight_scores", {}).get(
                        "exposure_parameter_prior", 1.0
                    )
                ),
            )
            base = restore_cached_base_weights(
                frame_image, previous["base_weight"][index], config
            )
            reuse_frames[frame_id] = FrameWork(
                frame_id=frame_id,
                index=int(meta["index"]),
                metadata=meta,
                record=dict(old_records.get(frame_id, {"frame_id": frame_id})),
                matches=None,
                aligned=frame_image.aligned,
                raw_aligned=frame_image.raw_aligned,
                valid=frame_image.valid,
                base_weight=base,
                eligible=frame_image.eligible,
            )

    frames: List[FrameWork] = []
    for meta in frame_metadata:
        frame_id = str(meta["id"])
        if frame_id in reuse_frames:
            frames.append(reuse_frames[frame_id])
            continue
        gray = reference if frame_id == reference_id else load_gray_image(root / meta["image"])
        if frame_id == reference_id:
            matches = None
            record = _reference_record(meta, reference_features)
            aligned = reference.copy()
            raw_aligned = reference.copy()
            valid = np.ones(shape, dtype=bool)
            gain, offset = 1.0, 0.0
            residual = {
                "mean_abs": 0.0,
                "p95": 0.0,
                "p99": 0.0,
                "suspicious": False,
                "suspicious_bbox": None,
                "suspicious_regions": [],
                "overlap_pixels": int(width * height),
                "overlap_fraction": 1.0,
                "high_residual_pixels": 0,
            }
            eligible = True
        else:
            features = detect_features(gray, config)
            matches = bidirectional_ratio_matches(features, reference_features, config)
            estimate = estimate_homography(matches, config)
            homography = estimate.homography
            ecc_info: Dict[str, object] = {"enabled": False, "used": False}
            if homography is not None:
                homography, ecc_info = refine_homography_ecc(
                    gray, reference, homography, config
                )
                update_reprojection_record(
                    estimate.record,
                    homography,
                    matches,
                    estimate.inlier_indices,
                    config,
                )
            record = {
                "frame_id": frame_id,
                "reference": False,
                "feature_summary": feature_summary(features),
                "candidate_match_count": int(len(matches)),
                "kept_match_count": int(len(estimate.inlier_indices)),
                **estimate.record,
                "homography_refinement": ecc_info,
                "truth_homography_error": homography_truth_error(
                    homography, truth_homographies[frame_id], width, height
                ),
            }
            if homography is None:
                aligned, raw_aligned, valid = _empty_alignment(shape)
                gain, offset = 1.0, 0.0
                residual = {
                    "mean_abs": 0.0,
                    "p95": 0.0,
                    "p99": 0.0,
                    "suspicious": True,
                    "suspicious_bbox": {"x": 0, "y": 0, "width": width, "height": height},
                    "suspicious_regions": [],
                    "overlap_pixels": 0,
                    "overlap_fraction": 0.0,
                    "high_residual_pixels": 0,
                }
                eligible = False
            else:
                aligned, raw_aligned, valid, gain, offset, residual = _process_alignment_and_residual(
                    meta, gray, reference, homography, config
                )
                eligible = not bool(residual["suspicious"])
                if not eligible:
                    record["suspicious_reason"] = "overlap residual exceeded registration threshold"
                record["intensity_gain"] = round(float(gain), 6)
                record["intensity_offset"] = round(float(offset), 6)
            record["registration_suspicious"] = not eligible
        record["eligible"] = bool(eligible)
        record["overlap_residual"] = residual
        frame_work = FrameWork(
            frame_id=frame_id,
            index=int(meta["index"]),
            metadata=meta,
            record=record,
            matches=matches,
            aligned=aligned.astype(np.float32),
            raw_aligned=raw_aligned.astype(np.float32),
            valid=valid.astype(bool),
            base_weight=np.zeros(shape, dtype=np.float32),
            eligible=bool(eligible),
        )
        frames.append(frame_work)

    frame_images = [
        FrameImage(
            frame_id=frame.frame_id,
            aligned=frame.aligned,
            raw_aligned=frame.raw_aligned,
            valid=frame.valid,
            base_weight=frame.base_weight,
            eligible=frame.eligible,
            exposure_prior=(
                float(
                    np.clip(
                        np.exp(
                            -0.35
                            * abs(
                                math.log2(
                                    float(
                                        frame.metadata.get("exposure", {}).get(
                                            "relative_scale", 1.0
                                        )
                                    )
                                )
                            )
                        ),
                        0.05,
                        1.0,
                    )
                )
                if frame.metadata.get("exposure")
                else 1.0
            ),
        )
        for frame in frames
    ]
    base_weights: List[np.ndarray] = []
    for frame_work, frame_image in zip(frames, frame_images):
        if frame_work.frame_id in reuse_frames:
            base = frame_work.base_weight
            frame_work.record.setdefault(
                "weight_scores",
                {
                    "exposure_score_mean": 0.0,
                    "sharpness_score_mean": 0.0,
                    "eligible": frame_work.eligible,
                },
            )
        else:
            base, weight_summary = compute_frame_weight(frame_image, config)
            frame_work.record["weight_scores"] = weight_summary
        base_weights.append(base)
        frame_work.base_weight = base

    weights, denominator = normalize_weights(frame_images, base_weights)
    normalization_error = float(
        np.max(np.abs(weights.sum(axis=0) - (denominator > 0).astype(np.float32)))
    )
    for index, frame in enumerate(frames):
        frame.weight = weights[index]
    fusion = fuse_frames(frame_images, weights, config)
    for frame_record, contribution in zip(
        [frame.record for frame in frames], fusion["contributions"]
    ):
        frame_record["weight_share"] = contribution["weight_share"]
        frame_record["effective_pixels"] = contribution["effective_pixels"]
        frame_record["weight_sum"] = contribution["weight_sum"]
        frame_record["strong_pixels"] = contribution["strong_pixels"]

    halo_mask, halos = detect_halos(fusion["fused"], config)
    reuse_region_ids: List[str] = []
    previous_regions: Dict[str, Dict[str, Any]] = {}
    if previous and reuse_region_analysis:
        previous_region_result = load_json(Path(previous_dir) / "regions.json")
        previous_regions = {item["id"]: item for item in previous_region_result["regions"]}
        new_valid_union = np.zeros(shape, dtype=bool)
        for frame in frames:
            if frame.frame_id not in previous_ids:
                new_valid_union |= frame.valid
        for region in build_region_grid(width, height, config.region_block_size):
            bbox = region["bbox"]
            ys = slice(int(bbox["y"]), int(bbox["y"]) + int(bbox["height"]))
            xs = slice(int(bbox["x"]), int(bbox["x"]) + int(bbox["width"]))
            if not np.any(new_valid_union[ys, xs]):
                reuse_region_ids.append(str(region["id"]))
    region_result = analyze_regions(
        fused=fusion["fused"],
        frames=frame_images,
        weights=weights,
        effective_count=fusion["effective_count"],
        ghost_confidence=fusion["ghost_confidence"],
        halos=halos,
        halo_mask=halo_mask,
        config=config,
        reuse=previous_regions,
        reuse_regions=reuse_region_ids,
    )
    suspicious_ids = [frame.frame_id for frame in frames if not frame.eligible]
    for region in region_result["regions"]:
        if region["ghost_confidence_p95"] >= config.ghost_confidence_threshold:
            if suspicious_ids:
                region["ghost_cause_hint"] = (
                    "registration_error_possible: suspicious frame(s) "
                    + ", ".join(suspicious_ids)
                )
            else:
                region["ghost_cause_hint"] = (
                    "motion_or_occlusion: all participating frames passed geometric residual checks"
                )
        else:
            region["ghost_cause_hint"] = "none"

    registration = {
        "reference_frame": reference_id,
        "frames": [frame.record for frame in frames],
        "summary": {
            "frame_count": len(frames),
            "eligible_frame_count": int(sum(frame.eligible for frame in frames)),
            "suspicious_frame_ids": [frame.frame_id for frame in frames if not frame.eligible],
            "median_inlier_count": round(
                float(np.median([frame.record.get("inlier_count", 0) for frame in frames]),), 3
            ),
        },
    }
    matches_payload: Dict[str, Any] = dict(old_matches)
    for frame in frames:
        if frame.matches is not None:
            matches_payload[frame.frame_id] = {
                "count": int(len(frame.matches)),
                "matches": frame.matches.to_coordinate_lists(),
            }
    matches_payload["reference_frame"] = reference_id
    for frame in frames:
        if frame.frame_id in old_matches and frame.frame_id not in matches_payload:
            matches_payload[frame.frame_id] = old_matches[frame.frame_id]

    new_frame_ids = [frame.frame_id for frame in frames if frame.frame_id not in previous_ids]
    recomputed_region_ids = [
        region["id"] for region in region_result["regions"] if region.get("recomputed", True)
    ]
    incremental_payload = None
    if previous:
        incremental_payload = {
            "previous_run_id": previous["summary"].get("run_id"),
            "previous_dir": str(Path(previous_dir).resolve()) if previous_dir else None,
            "new_frame_ids": new_frame_ids,
            "reused_frame_ids": [frame.frame_id for frame in frames if frame.frame_id in previous_ids],
            "recomputed_region_ids": recomputed_region_ids,
            "reused_region_ids": [
                region["id"] for region in region_result["regions"] if not region.get("recomputed", True)
            ],
            "mode": "incremental",
        }
    fusion_summary = {
        "valid_pixel_union": fusion["valid_pixel_union"],
        "normalization_max_abs_error": normalization_error,
        "weights_normalized": bool(normalization_error <= 2.0e-6),
        "unnormalized_pixels": fusion["unnormalized_pixels"],
        "ghost_alert_count": len(fusion["ghost_alerts"]),
        "ghost_alerts": fusion["ghost_alerts"],
        "halo_count": len(halos),
        "halos": halos,
        "contributions": fusion["contributions"],
    }
    summary = {
        "run_id": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"),
        "created_at": _utc_now(),
        "dataset_id": manifest["dataset_id"],
        "input_dir": str(root),
        "reference_frame": reference_id,
        "frame_count": len(frames),
        "mode": "incremental" if previous else "full",
        "registration": registration["summary"],
        "fusion": fusion_summary,
        "regions": {
            "level_counts": region_result["level_counts"],
            "nonconforming_region_ids": [
                item["id"] for item in region_result["nonconforming_regions"]
            ],
            "review_region_ids": [item["id"] for item in region_result["review_regions"]],
        },
        "incremental": incremental_payload,
    }
    return RunResult(
        input_dir=root,
        manifest=manifest,
        config=config,
        frames=frames,
        weights=weights,
        fusion=fusion,
        region_result=region_result,
        registration=registration,
        matches_payload=matches_payload,
        summary=summary,
        mode="incremental" if previous else "full",
        incremental=incremental_payload,
    )


def _load_previous_state(previous_dir: str | Path) -> Dict[str, Any]:
    previous_dir = Path(previous_dir)
    cache_index = load_json(previous_dir / "run_state_index.json")
    summary = load_json(previous_dir / "summary.json")
    registration = load_json(previous_dir / "registration.json")
    with np.load(previous_dir / "run_state.npz", allow_pickle=False) as payload:
        arrays = {key: payload[key] for key in payload.files}
    return {
        "frame_ids": cache_index["frame_ids"],
        "aligned": arrays["aligned"],
        "raw": arrays["raw"],
        "valid": arrays["valid"],
        "base_weight": arrays["base_weight"],
        "summary": summary,
        "registration": registration,
    }


def _cache_arrays(result: RunResult, output_dir: Path) -> None:
    frame_count = len(result.frames)
    if frame_count == 0:
        return
    np.savez_compressed(
        output_dir / "run_state.npz",
        aligned=np.stack([frame.aligned for frame in result.frames]).astype(np.float32),
        raw=np.stack([frame.raw_aligned for frame in result.frames]).astype(np.float32),
        valid=np.stack([frame.valid for frame in result.frames]).astype(bool),
        base_weight=np.stack([frame.base_weight for frame in result.frames]).astype(np.float32),
        weights=result.weights.astype(np.float32),
    )
    save_json(
        output_dir / "run_state_index.json",
        {
            "frame_ids": [frame.frame_id for frame in result.frames],
            "frame_count": frame_count,
            "dataset_id": result.manifest["dataset_id"],
        },
    )


def write_run(result: RunResult, output_dir: str | Path) -> Dict[str, Any]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    frames_dir = output_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    save_gray_image(output_dir / "fused.png", result.fusion["fused"])
    save_visual_image(
        output_dir / "diagnostic_views" / "ghost_confidence.png",
        result.fusion["ghost_confidence"],
    )
    save_mask_image(output_dir / "ghost_mask.png", result.fusion["ghost_mask"])
    save_mask_image(
        output_dir / "diagnostic_views" / "halo_mask.png",
        result.region_result["halo_mask"],
    )
    np.save(output_dir / "fused.npy", result.fusion["fused"].astype(np.float32))
    np.save(output_dir / "ghost_confidence.npy", result.fusion["ghost_confidence"].astype(np.float32))
    np.save(output_dir / "ghost_mask.npy", result.fusion["ghost_mask"].astype(bool))
    np.save(output_dir / "effective_frame_count.npy", result.fusion["effective_count"].astype(np.float32))
    np.save(output_dir / "weight_dispersion.npy", result.fusion["weight_dispersion"].astype(np.float32))
    np.savez_compressed(
        output_dir / "weights.npz",
        frame_ids=np.asarray([frame.frame_id for frame in result.frames]),
        weights=result.weights.astype(np.float32),
        weight_sum=result.weights.sum(axis=0, dtype=np.float32),
    )
    np.savez_compressed(
        output_dir / "residuals.npz",
        frame_ids=np.asarray([frame.frame_id for frame in result.frames]),
        mean_abs=np.asarray(
            [frame.record["overlap_residual"]["mean_abs"] for frame in result.frames],
            dtype=np.float32,
        ),
        p95=np.asarray(
            [frame.record["overlap_residual"]["p95"] for frame in result.frames],
            dtype=np.float32,
        ),
    )
    for index, frame in enumerate(result.frames):
        save_visual_image(
            frames_dir / f"{frame.frame_id}_weight.png",
            frame.weight,
        )
        save_visual_image(
            frames_dir / f"{frame.frame_id}_aligned.png",
            frame.aligned,
        )

    save_json(output_dir / "registration.json", result.registration)
    save_json(output_dir / "matches.json", result.matches_payload)
    save_json(
        output_dir / "regions.json",
        {
            "regions": result.region_result["regions"],
            "level_counts": result.region_result["level_counts"],
            "halos": result.region_result["halos"],
            "nonconforming_regions": result.region_result["nonconforming_regions"],
            "review_regions": result.region_result["review_regions"],
        },
    )
    diagnostics = build_diagnostics(
        result.registration, result.region_result, result.summary["fusion"]
    )
    save_json(output_dir / "diagnostics.json", diagnostics)
    write_html_diagnostics(
        output_dir / "diagnostics.html",
        diagnostics,
        result.region_result,
        f"NightFusion diagnostics — {result.manifest['dataset_id']}",
    )
    _cache_arrays(result, output_dir)
    if result.incremental is not None:
        save_json(output_dir / "incremental.json", result.incremental)
    save_json(output_dir / "summary.json", result.summary)
    persist_run(
        output_dir,
        result.summary,
        result.registration,
        result.region_result,
        result.config.to_dict(),
    )
    return result.summary


def _region_abs_difference(region: Dict[str, Any], difference: np.ndarray) -> float:
    bbox = region["bbox"]
    ys = slice(int(bbox["y"]), int(bbox["y"]) + int(bbox["height"]))
    xs = slice(int(bbox["x"]), int(bbox["x"]) + int(bbox["width"]))
    return float(np.abs(difference[ys, xs]).sum())


def compare_incremental_with_full(
    incremental: RunResult,
    config: ProcessingConfig,
) -> Dict[str, Any]:
    full = compute_run(incremental.input_dir, config, previous_dir=None)
    difference = np.abs(incremental.fusion["fused"] - full.fusion["fused"])
    diff_pixels = int(
        np.count_nonzero(difference > config.full_compare_tolerance)
    )
    grid = build_region_grid(
        incremental.fusion["fused"].shape[1],
        incremental.fusion["fused"].shape[0],
        config.region_block_size,
    )
    ranked = sorted(
        [
            {
                "region_id": region["id"],
                "absolute_difference": round(_region_abs_difference(region, difference), 6),
            }
            for region in grid
        ],
        key=lambda item: item["absolute_difference"],
        reverse=True,
    )
    incremental_levels = {
        region["id"]: region["visibility_level"]
        for region in incremental.region_result["regions"]
    }
    full_levels = {
        region["id"]: region["visibility_level"]
        for region in full.region_result["regions"]
    }
    level_differences = [
        {
            "region_id": region_id,
            "incremental": incremental_levels[region_id],
            "full": full_levels[region_id],
        }
        for region_id in sorted(incremental_levels)
        if incremental_levels[region_id] != full_levels[region_id]
    ]
    dark_zone_changes: List[Dict[str, Any]] = []
    return {
        "diff_pixels": diff_pixels,
        "max_abs_difference": round(float(difference.max()), 8),
        "mean_abs_difference": round(float(difference.mean()), 8),
        "tolerance": float(config.full_compare_tolerance),
        "primary_difference_region": (
            ranked[0]["region_id"] if ranked and diff_pixels > 0 else None
        ),
        "identical": diff_pixels == 0,
        "top_difference_regions": ranked[:8],
        "level_differences": level_differences,
        "levels_match": not level_differences,
        "dark_zone_changes": dark_zone_changes,
        "full_run_summary": {
            "suspicious_frame_ids": full.summary["registration"]["suspicious_frame_ids"],
            "level_counts": full.summary["regions"]["level_counts"],
        },
    }


def load_run_for_diagnostics(run_dir: str | Path) -> Dict[str, Any]:
    run_dir = Path(run_dir)
    return load_json(run_dir / "diagnostics.json")
