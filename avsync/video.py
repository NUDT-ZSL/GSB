from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .dataset import Dataset
from .util import clean_number, normalize_robust, robust_scale, round_ms


EVENT_KERNEL_SIGMA_MS = 20.0


@dataclass
class VideoDetectionResult:
    camera_id: str
    anchors: list[dict[str, Any]]
    feature_stats: dict[str, Any]


def _segments_to_analyze(
    segments: list[dict[str, Any]], segment_filter: set[str] | None
) -> list[dict[str, Any]]:
    if segment_filter is None:
        return segments
    return [segment for segment in segments if str(segment["id"]) in segment_filter]


def detect_visual_anchors(
    dataset: Dataset,
    starts: dict[str, float],
    *,
    segment_filter: Iterable[str] | None = None,
    camera_filter: Iterable[str] | None = None,
    timeline_shifts: dict[tuple[str, str], int] | None = None,
) -> dict[str, VideoDetectionResult]:
    allowed = set(segment_filter) if segment_filter is not None else None
    cameras_allowed = set(camera_filter) if camera_filter is not None else None
    shifts = timeline_shifts or {}
    results: dict[str, VideoDetectionResult] = {}
    for camera in dataset.cameras:
        camera_id = str(camera["id"])
        if cameras_allowed is not None and camera_id not in cameras_allowed:
            continue
        rows = dataset.frames[camera_id]
        start_ms = float(starts[camera_id])
        absolute = np.array(
            [start_ms + float(frame["pts_ms"]) for frame in rows], dtype=np.float64
        )
        brightness = np.array([float(frame["brightness"]) for frame in rows], dtype=np.float64)
        boxes = np.array([frame["action_bbox"] for frame in rows], dtype=np.float64)
        center_x = boxes[:, 0] + boxes[:, 2] / 2.0
        center_y = boxes[:, 1] + boxes[:, 3] / 2.0
        area = boxes[:, 2] * boxes[:, 3]

        brightness_diff = np.zeros(rows.__len__(), dtype=np.float64)
        if len(rows) > 1:
            brightness_diff[1:] = np.abs(np.diff(brightness))
        action_change = np.zeros(len(rows), dtype=np.float64)
        if len(rows) > 1:
            action_change[1:] = (
                np.abs(np.diff(center_x))
                + np.abs(np.diff(center_y))
                + np.abs(np.log(np.maximum(area[1:], 1e-9) / np.maximum(area[:-1], 1e-9)))
                * 0.5
            )

        diff_norm = normalize_robust(brightness_diff)
        action_norm = normalize_robust(action_change)
        combined = 0.62 * diff_norm + 0.38 * action_norm

        fps = float(camera["fps"])
        frame_period_ms = 1000.0 / fps
        nms_radius = max(4, int(round(150.0 / frame_period_ms)))
        threshold = max(
            float(np.median(combined) + 4.0 * robust_scale(combined)),
            float(np.max(combined)) * 0.18,
        )
        peak_indices: list[int] = []
        for index in range(len(rows)):
            if combined[index] < threshold:
                continue
            lo = max(0, index - nms_radius)
            hi = min(len(rows), index + nms_radius + 1)
            if combined[index] >= float(np.max(combined[lo:hi])):
                peak_indices.append(index)

        segments = _segments_to_analyze(dataset.segments, allowed)
        anchors_in_all: list[dict[str, Any]] = []
        for peak_index in peak_indices:
            center_time = float(absolute[peak_index])
            segment = next(
                (
                    item
                    for item in segments
                    if float(item["start_ms"]) <= center_time < float(item["end_ms"])
                ),
                None,
            )
            if segment is None:
                continue
            segment_id = str(segment["id"])
            refine_radius_ms = 120.0
            baseline_indices = np.nonzero(
                np.abs(absolute - center_time) <= 450.0
            )[0]
            if baseline_indices.size:
                event_baseline = float(np.median(brightness[baseline_indices]))
            else:
                event_baseline = float(np.median(brightness))
            local_indices = np.nonzero(
                np.abs(absolute - center_time) <= refine_radius_ms
            )[0]
            if local_indices.size == 0:
                continue
            local_brightness = brightness[local_indices]
            residual = np.maximum(local_brightness - event_baseline, 0.0)
            weight = residual * (
                1.0
                + normalize_robust(action_change[local_indices])
            )
            if float(np.sum(weight)) <= 1e-9:
                event_exact = center_time
            else:
                fit_mask = residual >= max(float(np.max(residual)) * 0.25, 0.004)
                fit_indices = local_indices[fit_mask]
                if fit_indices.size >= 3:
                    fit_times = absolute[fit_indices]
                    fit_values = np.log(
                        np.maximum(brightness[fit_indices] - event_baseline, 1e-6)
                    )
                    origin = float(np.mean(fit_times))
                    coefficients = np.polyfit(fit_times - origin, fit_values, 2)
                    if coefficients[0] < 0:
                        event_exact = origin - coefficients[1] / (2.0 * coefficients[0])
                    else:
                        event_exact = float(
                            np.sum(absolute[local_indices] * weight)
                            / np.sum(weight)
                        )
                elif fit_indices.size == 2:
                    fit_times = absolute[fit_indices]
                    fit_residuals = residual[fit_mask]
                    t1, t2 = float(fit_times[0]), float(fit_times[1])
                    r1, r2 = float(fit_residuals[0]), float(fit_residuals[1])
                    midpoint = (t1 + t2) / 2.0
                    if r1 > 0 and r2 > 0 and t2 > t1:
                        event_exact = midpoint + (
                            EVENT_KERNEL_SIGMA_MS**2
                            * np.log(r2 / r1)
                            / (t2 - t1)
                        )
                    else:
                        event_exact = midpoint
                else:
                    event_exact = (
                        float(absolute[fit_indices[0]])
                        if fit_indices.size
                        else center_time
                    )
            shift_ms = int(shifts.get((camera_id, segment_id), 0))
            event_exact += shift_ms
            anchor = {
                "event_id": "",
                "event_type": "clapper_action",
                "camera_id": camera_id,
                "segment_id": segment_id,
                "time_exact_ms": clean_number(event_exact),
                "time_ms": round_ms(event_exact),
                "timeline_shift_ms": shift_ms,
                "detected_frame": int(peak_index),
                "detected_frame_time_ms": round_ms(center_time),
                "brightness_diff_score": clean_number(float(combined[peak_index])),
                "action_region_change": clean_number(float(action_change[peak_index])),
            }
            anchors_in_all.append(anchor)

        anchors_in_all.sort(key=lambda row: (row["time_exact_ms"], row["camera_id"]))
        for index, anchor in enumerate(anchors_in_all):
            anchor["event_id"] = f"video_{camera_id}_{index:04d}"
        anchors_in_all = [
            anchor
            for anchor in anchors_in_all
            if allowed is None or anchor["segment_id"] in allowed
        ]
        results[camera_id] = VideoDetectionResult(
            camera_id=camera_id,
            anchors=anchors_in_all,
            feature_stats={
                "frame_count": len(rows),
                "fps": fps,
                "nms_radius_frames": nms_radius,
                "peak_threshold": clean_number(threshold),
                "brightness_diff_scale": clean_number(robust_scale(brightness_diff)),
                "action_change_scale": clean_number(robust_scale(action_change)),
            },
        )
    return results


def visual_anchor_tables(results: dict[str, VideoDetectionResult]) -> dict[str, Any]:
    return {
        "schema": "visual_anchor_events",
        "unit": "millisecond",
        "cameras": [
            {
                "camera_id": result.camera_id,
                "feature_config": result.feature_stats,
                "anchors": result.anchors,
            }
            for result in results.values()
        ],
    }

