"""Result-to-disk serialization shared by full and incremental runs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .imaging import write_ppm
from .pipeline import write_json


def result_arrays(result: dict[str, Any]) -> dict[str, np.ndarray]:
    return {
        "history_input_color.npy": result["history_input_color"],
        "motion_vectors.npy": result["motion_vectors"],
        "motion_confidence.npy": result["motion_confidence"],
        "reprojected_color.npy": result["reprojected_color"],
        "validity_mask.npy": result["validity_mask"],
        "spatial_aa.npy": result["spatial_aa"],
        "fallback_color.npy": result["fallback_color"],
        "clamped_history_color.npy": result["clamped_history_color"],
        "history_weight.npy": result["history_weight"],
        "spatial_weight.npy": result["spatial_weight"],
        "history_length.npy": result["history_length"],
        "final_color.npy": result["final_color"],
        "fast_motion_mask.npy": result["fast_motion_mask"],
        "ghost_mask.npy": result["ghost_mask"],
        "motion_magnitude.npy": result["motion_magnitude"],
        "depth.npy": result["depth"],
        "color_neighborhood_difference.npy": result["diagnostics"]["color_neighborhood_difference"],
        "depth_relative_difference.npy": result["diagnostics"]["depth_relative_difference"],
        "normal_angle_deg.npy": result["diagnostics"]["normal_angle_deg"],
        "clamp_excess.npy": result["diagnostics"]["clamp_excess"],
        "edge_weight.npy": result["diagnostics"]["edge_weight"],
        "clamp_insufficient_mask.npy": result["danger"]["clamp_insufficient_mask"],
        "history_too_long_mask.npy": result["danger"]["history_too_long_mask"],
        "severe_motion_mask.npy": result["danger"]["severe_motion_mask"],
    }


def write_result_frame(target: str | Path, result: dict[str, Any], *, previews: bool = True) -> None:
    destination = Path(target)
    destination.mkdir(parents=True, exist_ok=True)
    for name, array in result_arrays(result).items():
        np.save(destination / name, np.asarray(array))
    write_json(destination / "quality.json", result["quality"])
    write_json(destination / "ghost_list.json", result["ghost_list"])
    write_json(
        destination / "result.json",
        {
            "frame": int(result["frame"]),
            "reset": bool(result["reset"]),
            "motion_convention": "current_to_previous_pixel_displacement",
        },
    )
    if previews:
        write_ppm(destination / "final_color.ppm", result["final_color"])
        write_ppm(destination / "spatial_aa.ppm", result["spatial_aa"])
        write_preview_arrays(destination, result)


def write_preview_arrays(destination: str | Path, result: dict[str, Any]) -> None:
    target = Path(destination)
    motion = np.asarray(result["motion_vectors"], dtype=np.float64)
    magnitude = np.linalg.norm(motion, axis=-1)
    scale = max(float(np.percentile(magnitude, 99.0)), 1.0)
    confidence = np.asarray(result["motion_confidence"], dtype=np.float64)
    motion_rgb = np.stack(
        [
            np.clip(0.5 + 0.5 * motion[..., 0] / scale, 0.0, 1.0),
            np.clip(0.5 + 0.5 * motion[..., 1] / scale, 0.0, 1.0),
            np.clip(magnitude / scale, 0.0, 1.0) * np.maximum(confidence, 0.25),
        ],
        axis=-1,
    )
    write_ppm(target / "motion_vectors.ppm", motion_rgb)
    write_ppm(
        target / "motion_confidence.ppm",
        np.repeat(np.asarray(result["motion_confidence"], dtype=np.float32)[..., None], 3, axis=-1),
    )
    validity_rgb = np.repeat(
        np.asarray(result["validity_mask"], dtype=np.float32)[..., None],
        3,
        axis=-1,
    )
    write_ppm(target / "validity_mask.ppm", validity_rgb)
    ghost = np.asarray(result["ghost_mask"], dtype=np.float32)
    ghost_rgb = np.stack([ghost, 0.15 * ghost, 0.05 * ghost], axis=-1)
    write_ppm(target / "ghost_mask.ppm", ghost_rgb)
    write_ppm(
        target / "history_weight.ppm",
        np.repeat(np.asarray(result["history_weight"], dtype=np.float32)[..., None], 3, axis=-1),
    )
