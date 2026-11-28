"""Independent numerical verification against analytic and label truth."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .imaging import (
    bilinear_sample,
    gradient_energy,
    luma,
    nearest_sample,
    previous_window_mean,
    window_reduce,
)
from .math3d import (
    camera_depth_of_points,
    project_points,
    unproject_depth,
    unproject_pixel_samples,
)
from .pipeline import write_json
from .scene import FrameData, load_scene


def reference_motion(frame: FrameData, previous: FrameData) -> tuple[np.ndarray, np.ndarray]:
    """A separate vectorized reprojection of scene points through previous pose."""

    height, width = frame.depth.shape
    current_world = unproject_depth(frame.depth, frame.view, frame.projection)
    previous_world = current_world.copy()
    for object_index in np.unique(frame.object_id):
        object_index = int(object_index)
        if object_index < 0:
            continue
        mask = frame.object_id == object_index
        inverse_current = np.linalg.inv(frame.models[object_index])
        points = current_world[mask]
        local = np.concatenate(
            [points, np.ones((points.shape[0], 1), dtype=np.float64)], axis=1
        ) @ inverse_current.T
        local = local[:, :3] / local[:, 3:4]
        transformed = np.concatenate(
            [local, np.ones((local.shape[0], 1), dtype=np.float64)], axis=1
        ) @ previous.models[object_index].T
        previous_world[mask] = transformed[:, :3] / transformed[:, 3:4]

    uv, _, in_front = project_points(
        previous_world,
        previous.view,
        previous.projection,
        width,
        height,
    )
    uv = uv.reshape(height, width, 2)
    ys, xs = np.indices((height, width), dtype=np.float64)
    motion = uv - np.stack([xs, ys], axis=-1)
    inside = (
        in_front.reshape(height, width)
        & (uv[..., 0] >= 0.0)
        & (uv[..., 0] <= width - 1)
        & (uv[..., 1] >= 0.0)
        & (uv[..., 1] <= height - 1)
    )
    return motion.astype(np.float32), inside.astype(np.float32)


def expected_validity(
    frame: FrameData,
    previous: FrameData,
    history_color: np.ndarray,
    motion: np.ndarray,
    confidence: np.ndarray,
    taa: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    height, width = frame.depth.shape
    ys, xs = np.indices((height, width), dtype=np.float64)
    previous_x = xs + motion[..., 0].astype(np.float64)
    previous_y = ys + motion[..., 1].astype(np.float64)
    reprojected, color_inside = bilinear_sample(history_color, previous_x, previous_y)
    previous_depth, depth_inside = nearest_sample(previous.depth, previous_x, previous_y)
    previous_normals, normal_inside = nearest_sample(previous.normals, previous_x, previous_y)

    current_window = window_reduce(frame.color, "mean").astype(np.float64)
    history_window = previous_window_mean(history_color, previous_x, previous_y)
    color_difference = np.max(np.abs(current_window - history_window), axis=-1)
    previous_world = unproject_pixel_samples(
        previous_depth.astype(np.float64),
        previous_x,
        previous_y,
        previous.view,
        previous.projection,
    )
    predicted_current_depth = camera_depth_of_points(previous_world, frame.view)
    depth_difference = np.abs(frame.depth.astype(np.float64) - predicted_current_depth) / np.maximum(
        frame.depth.astype(np.float64),
        1e-6,
    )
    depth_difference[~np.isfinite(depth_difference)] = np.inf
    current_normals = frame.normals.astype(np.float64)
    previous_normals64 = previous_normals.astype(np.float64)
    denominator = np.linalg.norm(current_normals, axis=-1) * np.linalg.norm(
        previous_normals64, axis=-1
    )
    cosine = np.sum(current_normals * previous_normals64, axis=-1) / np.maximum(
        denominator, 1e-12
    )
    angle = np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0)))
    angle[denominator < 1e-9] = 180.0

    valid = (
        color_inside
        & depth_inside
        & normal_inside
        & (confidence > 0.0)
        & (color_difference <= float(taa["color_threshold"]))
        & (depth_difference <= float(taa["depth_relative_threshold"]))
        & (angle <= float(taa["normal_angle_deg"]))
    )
    return valid, np.clip(reprojected, 0.0, 1.0).astype(np.float32)


def _load_output(frame_dir: Path, name: str) -> np.ndarray:
    return np.load(frame_dir / name, allow_pickle=False)


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def verify_run(scene_root: str | Path, run_root: str | Path) -> dict[str, Any]:
    scene = load_scene(scene_root)
    run = Path(run_root)
    frames_root = run / "frames"
    taa = scene.config["taa"]
    frame_reports: list[dict[str, Any]] = []
    all_pass = True
    max_motion_reference_error = 0.0
    max_motion_truth_error = 0.0
    max_confidence_error = 0.0
    total_validity_mismatch = 0
    static_false_positive_total = 0
    ious: list[float] = []

    previous_output: np.ndarray | None = None
    expected_root = run / "verification" / "expected"
    expected_root.mkdir(parents=True, exist_ok=True)
    for frame_index in range(scene.frame_count):
        frame = scene.load_frame(frame_index)
        previous = scene.load_frame(frame_index - 1) if frame_index > 0 else frame
        frame_dir = frames_root / f"{frame_index:06d}"
        if not frame_dir.is_dir():
            raise FileNotFoundError(f"missing verified output frame: {frame_dir}")
        output_motion = _load_output(frame_dir, "motion_vectors.npy").astype(np.float32)
        output_confidence = _load_output(frame_dir, "motion_confidence.npy").astype(np.float32)
        output_validity = _load_output(frame_dir, "validity_mask.npy").astype(bool)
        output_reprojected = _load_output(frame_dir, "reprojected_color.npy").astype(np.float32)
        history_input = _load_output(frame_dir, "history_input_color.npy").astype(np.float32)
        final_color = _load_output(frame_dir, "final_color.npy").astype(np.float32)
        spatial_aa = _load_output(frame_dir, "spatial_aa.npy").astype(np.float32)
        ghost_mask = _load_output(frame_dir, "ghost_mask.npy").astype(bool)
        quality = _read_json(frame_dir / "quality.json")

        expected_motion, _ = reference_motion(frame, previous)
        max_px = float(taa.get("motion_confidence_max_px", 256.0))
        ys, xs = np.indices((scene.height, scene.width), dtype=np.float64)
        target_x = xs + output_motion[..., 0].astype(np.float64)
        target_y = ys + output_motion[..., 1].astype(np.float64)
        expected_conf = (
            np.all(np.isfinite(output_motion), axis=-1)
            & (target_x >= 0.0)
            & (target_x <= scene.width - 1)
            & (target_y >= 0.0)
            & (target_y <= scene.height - 1)
        ).astype(np.float32)
        expected_conf[np.linalg.norm(output_motion.astype(np.float64), axis=-1) > max_px] = 0.0
        motion_reference_error = float(np.max(np.abs(output_motion - expected_motion)))
        motion_truth_error = float(np.max(np.abs(output_motion - frame.truth_motion)))
        confidence_error = float(np.max(np.abs(output_confidence - expected_conf)))
        max_motion_reference_error = max(max_motion_reference_error, motion_reference_error)
        max_motion_truth_error = max(max_motion_truth_error, motion_truth_error)
        max_confidence_error = max(max_confidence_error, confidence_error)

        validity_expected, reprojected_expected = expected_validity(
            frame,
            previous,
            history_input,
            output_motion,
            output_confidence,
            taa,
        )
        validity_mismatch = int(np.count_nonzero(output_validity != validity_expected))
        reprojection_error = float(np.max(np.abs(output_reprojected - reprojected_expected)))
        total_validity_mismatch += validity_mismatch
        frame_expected = expected_root / f"{frame_index:06d}"
        frame_expected.mkdir(parents=True, exist_ok=True)
        np.save(frame_expected / "motion_independent.npy", expected_motion)
        np.save(frame_expected / "validity_expected.npy", validity_expected)
        np.save(frame_expected / "reprojected_expected.npy", reprojected_expected)

        sharpness_final = gradient_energy(final_color)
        sharpness_spatial = gradient_energy(spatial_aa)
        sharpness_reference = gradient_energy(frame.reference)
        temporal_final = (
            None
            if previous_output is None
            else float(np.mean(np.abs(luma(final_color) - luma(previous_output))))
        )
        temporal_raw = (
            None
            if frame_index == 0
            else float(np.mean(np.abs(luma(frame.color) - luma(previous.color))))
        )
        sharpness_errors = {
            "final": abs(sharpness_final - quality["sharpness"]["gradient_energy_final"]),
            "spatial_aa": abs(sharpness_spatial - quality["sharpness"]["gradient_energy_spatial_aa"]),
            "reference": abs(sharpness_reference - quality["sharpness"]["gradient_energy_reference"]),
        }
        temporal_error = 0.0
        if temporal_final is not None:
            temporal_error = max(
                temporal_error,
                abs(temporal_final - quality["temporal_stability"]["adjacent_luma_mad_final"]),
                abs(temporal_raw - quality["temporal_stability"]["adjacent_luma_mad_raw"]),
            )

        labels = frame.truth_fast_motion
        true_positive = int(np.count_nonzero(ghost_mask & labels))
        false_positive = int(np.count_nonzero(ghost_mask & ~labels))
        false_negative = int(np.count_nonzero(~ghost_mask & labels))
        union = true_positive + false_positive + false_negative
        iou = 1.0 if union == 0 else true_positive / union
        precision = 1.0 if true_positive + false_positive == 0 else true_positive / (true_positive + false_positive)
        recall = 1.0 if true_positive + false_negative == 0 else true_positive / (true_positive + false_negative)
        truth_magnitude = np.linalg.norm(frame.truth_motion.astype(np.float64), axis=-1)
        static_truth = truth_magnitude < 0.5 * float(taa["fast_motion_threshold_px"])
        static_false_positive = int(np.count_nonzero(ghost_mask & static_truth))
        static_false_positive_total += static_false_positive
        ious.append(iou)

        frame_pass = (
            motion_reference_error <= 1e-3
            and motion_truth_error <= 1e-3
            and confidence_error <= 1e-6
            and validity_mismatch == 0
            and reprojection_error <= 1e-6
            and max(sharpness_errors.values()) <= 1e-8
            and temporal_error <= 1e-8
            and precision >= 0.5
            and recall >= 0.5
            and static_false_positive == 0
        )
        all_pass = all_pass and frame_pass
        frame_reports.append(
            {
                "frame": frame_index,
                "motion": {
                    "max_abs_error_vs_independent_reprojection": motion_reference_error,
                    "max_abs_error_vs_analytic_truth": motion_truth_error,
                    "max_confidence_error": confidence_error,
                    "tolerance_px": 1e-3,
                    "pass": (
                        motion_reference_error <= 1e-3
                        and motion_truth_error <= 1e-3
                        and confidence_error <= 1e-6
                    ),
                },
                "validity": {
                    "mismatch_pixels": validity_mismatch,
                    "expected_valid_pixels": int(np.count_nonzero(validity_expected)),
                    "output_valid_pixels": int(np.count_nonzero(output_validity)),
                    "reprojected_max_abs_error": reprojection_error,
                    "pass": validity_mismatch == 0 and reprojection_error <= 1e-6,
                },
                "quality": {
                    "sharpness_abs_errors": sharpness_errors,
                    "temporal_abs_error": temporal_error,
                    "pass": max(sharpness_errors.values()) <= 1e-8 and temporal_error <= 1e-8,
                },
                "fast_motion_labels": {
                    "iou": iou,
                    "precision": precision,
                    "recall": recall,
                    "labeled_pixels": int(np.count_nonzero(labels)),
                    "detected_pixels": int(np.count_nonzero(ghost_mask)),
                    "static_false_positive_pixels": static_false_positive,
                    "pass": precision >= 0.5 and recall >= 0.5 and static_false_positive == 0,
                },
                "pass": frame_pass,
            }
        )
        previous_output = final_color

    report = {
        "scene_root": str(scene.root),
        "run_root": str(run),
        "frame_count": scene.frame_count,
        "summary": {
            "max_motion_error_vs_independent_reprojection_px": max_motion_reference_error,
            "max_motion_error_vs_analytic_truth_px": max_motion_truth_error,
            "max_motion_confidence_error": max_confidence_error,
            "validity_mismatch_pixels": total_validity_mismatch,
            "mean_fast_motion_iou": float(np.mean(ious)) if ious else 1.0,
            "static_false_positive_pixels": static_false_positive_total,
            "pass": all_pass,
        },
        "frames": frame_reports,
        "reference_artifacts": str(expected_root),
    }
    write_json(run / "verification_report.json", report)
    return report
