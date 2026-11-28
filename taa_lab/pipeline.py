"""Temporal anti-aliasing frame processing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .imaging import (
    bilinear_sample,
    connected_components,
    gradient_energy,
    luma,
    morphological_spatial_aa,
    nearest_sample,
    previous_window_mean,
    window_reduce,
)
from .math3d import (
    camera_depth_of_points,
    motion_vectors_for_points,
    unproject_depth,
    unproject_pixel_samples,
)
from .scene import FrameData


MOTION_CONVENTION = "current pixel coordinate + motion = previous frame coordinate"


def compute_motion(frame: FrameData, previous: FrameData, taa: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    height, width = frame.depth.shape
    current_world = unproject_depth(frame.depth, frame.view, frame.projection)
    motion, inside = motion_vectors_for_points(
        current_world,
        frame.models,
        previous.models,
        previous.view,
        previous.projection,
        width,
        height,
        frame.object_id,
    )
    motion = motion.astype(np.float32)
    finite = np.all(np.isfinite(motion), axis=-1)
    confidence = (inside & finite).astype(np.float32)
    max_px = float(taa.get("motion_confidence_max_px", 256.0))
    confidence[np.linalg.norm(motion.astype(np.float64), axis=-1) > max_px] = 0.0
    return motion, confidence


def reproject_and_validate(
    frame: FrameData,
    previous: FrameData,
    history_color: np.ndarray,
    motion: np.ndarray,
    confidence: np.ndarray,
    taa: dict[str, Any],
) -> dict[str, np.ndarray]:
    height, width = frame.depth.shape
    ys, xs = np.indices((height, width), dtype=np.float64)
    previous_x = xs + motion[..., 0].astype(np.float64)
    previous_y = ys + motion[..., 1].astype(np.float64)

    reprojected, color_inside = bilinear_sample(history_color, previous_x, previous_y)
    previous_depth, depth_inside = nearest_sample(previous.depth, previous_x, previous_y)
    previous_normals, normal_inside = nearest_sample(previous.normals, previous_x, previous_y)

    current_neighborhood = window_reduce(frame.color, "mean")
    history_neighborhood = previous_window_mean(history_color, previous_x, previous_y)
    color_difference = np.max(
        np.abs(current_neighborhood.astype(np.float64) - history_neighborhood),
        axis=-1,
    )

    current_depth = frame.depth.astype(np.float64)
    previous_depth64 = np.asarray(previous_depth, dtype=np.float64)
    previous_world = unproject_pixel_samples(
        previous_depth64,
        previous_x,
        previous_y,
        previous.view,
        previous.projection,
    )
    predicted_current_depth = camera_depth_of_points(previous_world, frame.view)
    depth_difference = np.abs(current_depth - predicted_current_depth) / np.maximum(
        current_depth,
        1e-6,
    )
    depth_difference[~np.isfinite(depth_difference)] = np.inf

    current_normals = frame.normals.astype(np.float64)
    previous_normals64 = np.asarray(previous_normals, dtype=np.float64)
    normal_denominator = np.linalg.norm(current_normals, axis=-1) * np.linalg.norm(
        previous_normals64, axis=-1
    )
    normal_cosine = np.sum(current_normals * previous_normals64, axis=-1) / np.maximum(
        normal_denominator, 1e-12
    )
    normal_angle = np.degrees(np.arccos(np.clip(normal_cosine, -1.0, 1.0)))
    normal_angle[normal_denominator < 1e-9] = 180.0

    color_ok = color_difference <= float(taa["color_threshold"])
    depth_ok = depth_difference <= float(taa["depth_relative_threshold"])
    normal_ok = normal_angle <= float(taa["normal_angle_deg"])
    coordinate_ok = color_inside & depth_inside & normal_inside & (confidence > 0.0)
    valid = coordinate_ok & color_ok & depth_ok & normal_ok

    return {
        "reprojected_color": np.clip(reprojected, 0.0, 1.0).astype(np.float32),
        "validity_mask": valid.astype(bool),
        "previous_x": previous_x.astype(np.float32),
        "previous_y": previous_y.astype(np.float32),
        "color_neighborhood_difference": color_difference.astype(np.float32),
        "depth_relative_difference": depth_difference.astype(np.float32),
        "normal_angle_deg": normal_angle.astype(np.float32),
        "coordinate_inside": coordinate_ok.astype(bool),
    }


def _adaptive_history_length(
    motion: np.ndarray,
    taa: dict[str, Any],
) -> np.ndarray:
    magnitude = np.linalg.norm(motion.astype(np.float64), axis=-1)
    base = float(taa["base_history_length"])
    minimum = float(taa["min_history_length"])
    reference = max(float(taa["motion_reference_px"]), 1e-6)
    length = np.rint(base / (1.0 + magnitude / reference))
    return np.clip(length, minimum, max(base, minimum)).astype(np.float32)


def _clamp_history(
    reprojected: np.ndarray,
    current: np.ndarray,
    margin: float,
) -> tuple[np.ndarray, np.ndarray]:
    lower = window_reduce(current, "min") - float(margin)
    upper = window_reduce(current, "max") + float(margin)
    clamped = np.clip(reprojected, lower, upper)
    excess = np.maximum(np.maximum(lower - reprojected, reprojected - upper), 0.0)
    return clamped.astype(np.float32), np.max(excess, axis=-1)


def _temporal_difference(current: np.ndarray, previous: np.ndarray | None) -> float | None:
    if previous is None:
        return None
    return float(np.mean(np.abs(luma(current) - luma(previous))))


def _frame_quality(
    frame: FrameData,
    final_color: np.ndarray,
    spatial_aa: np.ndarray,
    previous_raw: np.ndarray | None,
    previous_final: np.ndarray | None,
    config: dict[str, Any],
) -> dict[str, Any]:
    quality_config = config["quality"]
    sharpness_final = gradient_energy(final_color)
    sharpness_spatial = gradient_energy(spatial_aa)
    sharpness_reference = gradient_energy(frame.reference)
    sharpness_ratio_spatial = sharpness_final / max(sharpness_spatial, 1e-12)
    sharpness_ratio_reference = sharpness_final / max(sharpness_reference, 1e-12)

    temporal_final = _temporal_difference(final_color, previous_final)
    temporal_raw = _temporal_difference(frame.color, previous_raw)
    if temporal_final is None or temporal_raw is None:
        temporal_ratio = None
        temporal_pass = True
    elif temporal_raw <= 1e-12:
        temporal_ratio = 0.0 if temporal_final <= 1e-12 else 1.0
        temporal_pass = temporal_final <= 1e-12
    else:
        temporal_ratio = temporal_final / temporal_raw
        temporal_pass = temporal_ratio <= float(quality_config["max_temporal_ratio_vs_raw"])

    sharpness_pass = (
        sharpness_ratio_spatial >= float(quality_config["min_sharpness_ratio_vs_spatial"])
        and sharpness_ratio_reference >= float(quality_config["min_sharpness_ratio_vs_reference"])
    )
    return {
        "frame": frame.index,
        "sharpness": {
            "gradient_energy_final": sharpness_final,
            "gradient_energy_spatial_aa": sharpness_spatial,
            "gradient_energy_reference": sharpness_reference,
            "ratio_vs_spatial_aa": sharpness_ratio_spatial,
            "ratio_vs_reference": sharpness_ratio_reference,
            "pass": sharpness_pass,
        },
        "temporal_stability": {
            "adjacent_luma_mad_final": temporal_final,
            "adjacent_luma_mad_raw": temporal_raw,
            "ratio_vs_raw": temporal_ratio,
            "pass": temporal_pass,
        },
        "pass": bool(sharpness_pass and temporal_pass),
    }


def process_frame(
    frame: FrameData,
    previous: FrameData,
    history_color: np.ndarray,
    previous_final: np.ndarray | None,
    config: dict[str, Any],
) -> dict[str, Any]:
    taa = config["taa"]
    motion, confidence = compute_motion(frame, previous, taa)
    reset_span = max(int(taa.get("history_reset_span", 8)), 1)
    history_checkpoint_reset = (frame.index % reset_span) == 0
    effective_history = (
        np.asarray(frame.history_color, dtype=np.float32)
        if history_checkpoint_reset
        else np.asarray(history_color, dtype=np.float32)
    )
    temporal = reproject_and_validate(frame, previous, effective_history, motion, confidence, taa)

    spatial_aa, spatial_details = morphological_spatial_aa(
        frame.color,
        float(taa["spatial_edge_threshold"]),
        float(taa["spatial_strength"]),
    )
    motion_magnitude = np.linalg.norm(motion.astype(np.float64), axis=-1)
    history_length = _adaptive_history_length(motion, taa)
    history_weight = np.clip(
        (history_length - 1.0) / np.maximum(history_length, 1.0),
        0.0,
        1.0,
    )
    history_weight = np.where(temporal["validity_mask"], history_weight, 0.0).astype(np.float32)
    spatial_weight = (1.0 - history_weight).astype(np.float32)

    clamped_history, clamp_excess = _clamp_history(
        temporal["reprojected_color"],
        frame.color,
        float(taa["clamp_margin"]),
    )
    clamp_insufficient = temporal["validity_mask"] & (
        clamp_excess > float(taa["clamp_insufficient_threshold"])
    )
    fallback_color = spatial_aa.copy()
    final_color = (
        history_weight[..., None] * clamped_history
        + spatial_weight[..., None] * fallback_color
    ).astype(np.float32)
    final_color = np.clip(final_color, 0.0, 1.0)

    fast_motion_mask = motion_magnitude > float(taa["fast_motion_threshold_px"])
    severe_motion_mask = motion_magnitude > float(taa["severe_motion_threshold_px"])
    history_too_long = fast_motion_mask & (history_weight > 0.50)
    motion_exceeds = fast_motion_mask.copy()
    ghost_mask = fast_motion_mask.copy()
    drag_ghost_components = connected_components(ghost_mask)
    attribution = {
        "motion_vector_magnitude_exceeds_limit": int(np.count_nonzero(motion_exceeds)),
        "history_length_too_long": int(np.count_nonzero(history_too_long)),
        "clamp_range_insufficient": int(np.count_nonzero(clamp_insufficient)),
    }
    ghost_list = {
        "frame": frame.index,
        "thresholds": {
            "fast_motion_px": float(taa["fast_motion_threshold_px"]),
            "severe_motion_px": float(taa["severe_motion_threshold_px"]),
            "clamp_insufficient": float(taa["clamp_insufficient_threshold"]),
        },
        "detected_pixel_count": int(np.count_nonzero(ghost_mask)),
        "severe_motion_pixel_count": int(np.count_nonzero(severe_motion_mask)),
        "attribution_counts": attribution,
        "regions": drag_ghost_components,
    }
    quality = _frame_quality(
        frame,
        final_color,
        spatial_aa,
        previous.color,
        previous_final,
        config,
    )
    quality["temporal"] = {
        "history_weight_mean": float(np.mean(history_weight)),
        "history_weight_valid_mean": float(
            np.mean(history_weight[temporal["validity_mask"]])
        )
        if np.any(temporal["validity_mask"])
        else 0.0,
        "valid_pixel_fraction": float(np.mean(temporal["validity_mask"])),
        "history_checkpoint_reset": bool(history_checkpoint_reset),
    }

    return {
        "frame": frame.index,
        "history_input_color": effective_history.astype(np.float32),
        "depth": frame.depth.astype(np.float32),
        "motion_vectors": motion,
        "motion_confidence": confidence,
        "reprojected_color": temporal["reprojected_color"],
        "validity_mask": temporal["validity_mask"],
        "spatial_aa": spatial_aa,
        "fallback_color": fallback_color,
        "clamped_history_color": clamped_history,
        "history_weight": history_weight,
        "spatial_weight": spatial_weight,
        "history_length": history_length,
        "final_color": final_color,
        "fast_motion_mask": fast_motion_mask,
        "ghost_mask": ghost_mask,
        "danger": {
            "clamp_insufficient_mask": clamp_insufficient,
            "history_too_long_mask": history_too_long,
            "severe_motion_mask": severe_motion_mask,
        },
        "diagnostics": {
            "color_neighborhood_difference": temporal["color_neighborhood_difference"],
            "depth_relative_difference": temporal["depth_relative_difference"],
            "normal_angle_deg": temporal["normal_angle_deg"],
            "clamp_excess": clamp_excess.astype(np.float32),
            "edge_weight": spatial_details["edge_weight"],
        },
        "motion_magnitude": motion_magnitude.astype(np.float32),
        "ghost_list": ghost_list,
        "quality": quality,
        "reset": bool(history_checkpoint_reset),
    }


def processing_parameters(config: dict[str, Any]) -> dict[str, Any]:
    taa = config["taa"]
    return {
        "motion_convention": MOTION_CONVENTION,
        "depth_convention": "positive linear view distance, zero-based pixel centers",
        "reprojection_filter": "bilinear history color, nearest depth/normal, edge clamp outside image",
        "validity": {
            "color_window": "current 3x3 mean (reflect) vs previous history 3x3 mean around rounded reprojected center (edge clamp)",
            "color_metric": "max absolute RGB difference of the two neighborhood means",
            "color_threshold": float(taa["color_threshold"]),
            "depth_metric": "previous depth at reprojected coordinate is unprojected to world and transformed into the current camera; abs(current-predicted_current)/current",
            "depth_threshold": float(taa["depth_relative_threshold"]),
            "normal_metric": "angle between current and nearest reprojected previous world normals",
            "normal_threshold_deg": float(taa["normal_angle_deg"]),
            "combination": "coordinate inside AND color AND depth AND normal",
        },
        "spatial_aa": {
            "mode": "directional morphological Sobel-tangent candidate",
            "edge_threshold": float(taa["spatial_edge_threshold"]),
            "strength": float(taa["spatial_strength"]),
            "border": "reflect",
        },
        "history": {
            "base_length": float(taa["base_history_length"]),
            "min_length": float(taa["min_history_length"]),
            "motion_reference_px": float(taa["motion_reference_px"]),
            "checkpoint_reset_span": int(taa["history_reset_span"]),
            "checkpoint_history_source": "scene frame history_color.npy (previous source color)",
            "color_clamp_window": "current 3x3 min/max with reflect edges and a configurable margin",
            "clamp_margin": float(taa["clamp_margin"]),
        },
        "blend": "final = history_weight * clamped_valid_history + (1-history_weight) * fallback_spatial_aa",
    }


def write_json(path: str | Path, data: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(target)
