"""Frame detection and nearest-prediction track linking."""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np
from scipy import ndimage


def estimate_background(image: np.ndarray) -> tuple[float, float]:
    """Robust background level and noise sigma using median absolute deviation."""

    median = float(np.median(image))
    mad = float(np.median(np.abs(image.astype(float) - median)))
    sigma = 1.4826 * mad
    if sigma <= 0.0:
        sigma = max(1.0, float(np.std(image)))
    return median, sigma


def detect_frame(
    image: np.ndarray,
    *,
    frame_index: int,
    recorded_time_s: float,
    threshold_sigma: float = 5.0,
    minimum_area_px: int = 2,
) -> list[dict[str, Any]]:
    """Detect compact point sources and return sub-pixel centroids and SNR."""

    background, sigma = estimate_background(image)
    threshold = background + threshold_sigma * sigma
    binary = image > threshold
    labels, component_count = ndimage.label(binary)
    detections: list[dict[str, Any]] = []
    if component_count == 0:
        return detections

    objects = ndimage.find_objects(labels)
    for label_index, bounds in enumerate(objects, start=1):
        if bounds is None:
            continue
        component = labels[bounds] == label_index
        area = int(component.sum())
        if area < minimum_area_px:
            continue
        values = image[bounds].astype(float)
        excess = np.where(component, values - background, 0.0)
        peak = float(values[component].max())
        integrated = float(excess.sum())
        peak_snr = (peak - background) / sigma
        integrated_snr = integrated / (sigma * np.sqrt(max(area, 1)))
        if peak_snr < threshold_sigma:
            continue
        vv, uu = np.nonzero(component)
        weights = excess[vv, uu]
        total_weight = float(weights.sum())
        if total_weight <= 0.0:
            continue
        y0 = bounds[0].start or 0
        x0 = bounds[1].start or 0
        centroid_u = float((uu * weights).sum() / total_weight + x0)
        centroid_v = float((vv * weights).sum() / total_weight + y0)
        detections.append(
            {
                "frame_index": int(frame_index),
                "recorded_time_s": round(float(recorded_time_s), 12),
                "pixel_u": round(centroid_u, 9),
                "pixel_v": round(centroid_v, 9),
                "peak_gray": round(peak, 9),
                "peak_snr": round(peak_snr, 9),
                "integrated_snr": round(integrated_snr, 9),
                "background_gray": round(background, 9),
                "noise_sigma_gray": round(sigma, 9),
                "area_px": area,
            }
        )
    detections.sort(key=lambda item: (-item["peak_snr"], item["pixel_v"], item["pixel_u"]))
    return detections


def detect_station(
    frames: np.ndarray,
    *,
    fps: float,
    timestamp_offset_ms: float = 0.0,
    threshold_sigma: float = 5.0,
    minimum_area_px: int = 2,
) -> tuple[list[list[dict[str, Any]]], list[dict[str, Any]]]:
    """Detect all frames; return per-frame lists plus a flat sorted list."""

    offset_s = float(timestamp_offset_ms) / 1000.0
    per_frame: list[list[dict[str, Any]]] = []
    flat: list[dict[str, Any]] = []
    for frame_index in range(int(frames.shape[0])):
        recorded_time_s = frame_index / float(fps) + offset_s
        current = detect_frame(
            frames[frame_index],
            frame_index=frame_index,
            recorded_time_s=recorded_time_s,
            threshold_sigma=threshold_sigma,
            minimum_area_px=minimum_area_px,
        )
        per_frame.append(current)
        flat.extend(current)
    flat.sort(key=lambda item: (item["frame_index"], -item["peak_snr"]))
    return per_frame, flat


def _predicted_uv(track: Mapping[str, Any], frame_index: int) -> tuple[float, float] | None:
    points = track["_points"]
    if len(points) >= 2:
        p1 = points[-2]
        p2 = points[-1]
        dt = p2["frame_index"] - p1["frame_index"]
        if dt > 0:
            vu = (p2["pixel_u"] - p1["pixel_u"]) / dt
            vv = (p2["pixel_v"] - p1["pixel_v"]) / dt
            gap = frame_index - p2["frame_index"]
            return p2["pixel_u"] + vu * gap, p2["pixel_v"] + vv * gap
    last = points[-1]
    return float(last["pixel_u"]), float(last["pixel_v"])


def link_tracks(
    detections: list[dict[str, Any]],
    *,
    station_id: str,
    max_frame_gap: int = 8,
    gate_px: float = 65.0,
    min_track_length: int = 4,
) -> list[dict[str, Any]]:
    """Greedy frame-ordered linking with constant-velocity prediction.

    The gate grows modestly with the gap so a short intermittent miss can be
    bridged without allowing unrelated detections to join the track.
    """

    tracks: list[dict[str, Any]] = []
    for detection in sorted(
        detections,
        key=lambda item: (
            item["frame_index"],
            -item["peak_snr"],
            item["pixel_u"],
            item["pixel_v"],
        ),
    ):
        best_track = None
        best_distance = float("inf")
        for track in tracks:
            last = track["_points"][-1]
            gap = int(detection["frame_index"]) - int(last["frame_index"])
            if gap <= 0 or gap > max_frame_gap:
                continue
            prediction = _predicted_uv(track, int(detection["frame_index"]))
            if prediction is None:
                continue
            distance = float(
                np.hypot(
                    float(detection["pixel_u"]) - prediction[0],
                    float(detection["pixel_v"]) - prediction[1],
                )
            )
            allowed = float(gate_px) + 8.0 * max(gap - 1, 0)
            if distance <= allowed and distance < best_distance:
                best_track = track
                best_distance = distance
        if best_track is None:
            tracks.append(
                {
                    "station_id": station_id,
                    "_points": [dict(detection)],
                    "link_distances_px": [],
                }
            )
        else:
            best_track["_points"].append(dict(detection))
            best_track["link_distances_px"].append(round(best_distance, 9))

    candidates: list[dict[str, Any]] = []
    for track in tracks:
        points = sorted(track["_points"], key=lambda item: item["frame_index"])
        if len(points) < min_track_length:
            continue
        first_frame = int(points[0]["frame_index"])
        last_frame = int(points[-1]["frame_index"])
        present_frames = {int(point["frame_index"]) for point in points}
        missing_frames = [
            frame_index
            for frame_index in range(first_frame, last_frame + 1)
            if frame_index not in present_frames
        ]
        candidates.append(
            {
                "station_id": station_id,
                "candidate_id": "",
                "start_frame": first_frame,
                "end_frame": last_frame,
                "start_time_s": round(float(points[0]["recorded_time_s"]), 12),
                "end_time_s": round(float(points[-1]["recorded_time_s"]), 12),
                "duration_s": round(
                    float(points[-1]["recorded_time_s"])
                    - float(points[0]["recorded_time_s"]),
                    12,
                ),
                "point_count": len(points),
                "missing_frames": missing_frames,
                "missing_frame_count": len(missing_frames),
                "points": [
                    {
                        key: value
                        for key, value in point.items()
                        if not key.startswith("_")
                    }
                    for point in points
                ],
                "mean_link_distance_px": (
                    round(float(np.mean(track["link_distances_px"])), 9)
                    if track["link_distances_px"]
                    else 0.0
                ),
            }
        )
    candidates.sort(key=lambda item: (item["start_frame"], item["end_frame"], item["candidate_id"]))
    for index, candidate in enumerate(candidates, start=1):
        candidate["candidate_id"] = f"{station_id}-cand-{index:03d}"
    return candidates
