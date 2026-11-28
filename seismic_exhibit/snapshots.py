from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .amplification import AmplificationResult
from .models import Project
from .structure import StructureResult, interpolation_at_time
from .travel_time import TravelField, travel_times_for_depths


@dataclass
class Snapshot:
    id: str
    time: float
    input_index: int
    sorted_index: int
    field: np.ndarray
    geometry: tuple[dict[str, Any], ...]
    base_wavefront: dict[str, Any]
    active_sample_count: int
    field_extrema: dict[str, float]


def _monotonic_row(times: np.ndarray, distances: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    times = np.maximum.accumulate(np.asarray(times, dtype=float))
    if times.size <= 1:
        return times, distances
    # np.interp requires strictly increasing x. Duplicate arrival times occur
    # only through numerical round-off at r=0, so nudge later samples by the
    # smallest representable amount.
    for index in range(1, times.size):
        if times[index] <= times[index - 1]:
            times[index] = np.nextafter(times[index - 1], np.inf)
    return times, distances


def _radius_at_time(
    time_value: float,
    row_times: np.ndarray,
    distances: np.ndarray,
) -> dict[str, Any]:
    ordered_times, ordered_distances = _monotonic_row(row_times, distances)
    if time_value < ordered_times[0] - 1e-12:
        return {"radius": None, "arrived": False, "exited": False}
    if time_value >= ordered_times[-1]:
        return {
            "radius": float(ordered_distances[-1]),
            "arrived": True,
            "exited": True,
        }
    radius = float(np.interp(time_value, ordered_times, ordered_distances))
    return {"radius": radius, "arrived": True, "exited": False}


def _geometry_for_row(
    project: Project,
    depth: float,
    time_value: float,
    source_x: float,
    row_times: np.ndarray,
    distances: np.ndarray,
) -> dict[str, Any]:
    front = _radius_at_time(time_value, row_times, distances)
    radius = front["radius"]
    if radius is None:
        return {
            "z": float(depth),
            "arrived": False,
            "arrival_time": None,
            "time_base": "event_origin_seconds",
            "x_left": None,
            "x_right": None,
            "radius": None,
            "left_clipped": False,
            "right_clipped": False,
            "exited_domain": False,
        }
    x_left = source_x - float(radius)
    x_right = source_x + float(radius)
    left_clipped = x_left < project.grid.x_min - 1e-12
    right_clipped = x_right > project.grid.x_max + 1e-12
    return {
        "z": float(depth),
        "arrived": True,
        "arrival_time": float(time_value),
        "time_base": "event_origin_seconds",
        "x_left": None if left_clipped else float(x_left),
        "x_right": None if right_clipped else float(x_right),
        "radius": float(radius),
        "left_clipped": bool(left_clipped),
        "right_clipped": bool(right_clipped),
        "left_boundary_hit": bool(abs(x_left - project.grid.x_min) <= 1e-9),
        "right_boundary_hit": bool(abs(x_right - project.grid.x_max) <= 1e-9),
        "exited_domain": bool(front["exited"] or left_clipped or right_clipped),
    }


def _field_for_time(
    project: Project,
    field: TravelField,
    time_value: float,
    source_scale: float,
) -> np.ndarray:
    width = max(0.4 / project.source.dominant_frequency_hz, 1e-4)
    rows = np.empty_like(field.grid_times)
    for row_index, row_times in enumerate(field.grid_times):
        relative = time_value - row_times
        active = relative >= 0.0
        distance = np.abs(field.x_values - project.source.x)
        spreading = 1.0 / np.sqrt(1.0 + distance / 10.0)
        rows[row_index] = np.where(
            active,
            source_scale * spreading * np.exp(-np.square(relative / width)),
            0.0,
        )
    return rows


def build_snapshots(
    project: Project,
    field: TravelField,
    amplification: AmplificationResult,
    *,
    previous: tuple[Snapshot, ...] = (),
    reuse_ids: set[str] | None = None,
) -> tuple[Snapshot, ...]:
    reuse_ids = reuse_ids or set()
    previous_by_id = {snapshot.id: snapshot for snapshot in previous}
    foundation_depth = project.building.foundation.depth
    base_row_times = travel_times_for_depths(
        project.site,
        project.source.depth,
        [foundation_depth],
        field.distances,
    )[0]
    snapshots: list[Snapshot] = []
    for item in project.time.slices:
        if item.id in reuse_ids and item.id in previous_by_id:
            old = previous_by_id[item.id]
            if abs(old.time - item.time) <= 1e-12:
                snapshots.append(old)
                continue
        wavefield = _field_for_time(
            project,
            field,
            item.time,
            amplification.source_excitation_scale,
        )
        geometry: list[dict[str, Any]] = []
        for row_index, depth in enumerate(field.z_samples):
            geometry.append(
                _geometry_for_row(
                    project,
                    float(depth),
                    item.time,
                    project.source.x,
                    field.sample_times[row_index],
                    field.distances,
                )
            )
        base_front = _geometry_for_row(
            project,
            foundation_depth,
            item.time,
            project.source.x,
            base_row_times,
            field.distances,
        )
        base_distance = abs(project.building.foundation.x - project.source.x)
        base_front["observation_x"] = project.building.foundation.x
        base_front["observation_distance"] = float(base_distance)
        base_front["wavefront_reached_observation"] = bool(
            base_front["arrived"]
            and float(base_front["radius"] or 0.0) >= base_distance - 1e-12
        )
        base_front["base_arrival"] = float(amplification.first_arrival)
        base_front["same_time_base_as_slice"] = True
        active_count = int(np.count_nonzero(wavefield > 1e-12))
        snapshots.append(
            Snapshot(
                id=item.id,
                time=float(item.time),
                input_index=item.input_index,
                sorted_index=item.sorted_index,
                field=np.asarray(wavefield, dtype=float),
                geometry=tuple(geometry),
                base_wavefront=base_front,
                active_sample_count=active_count,
                field_extrema={
                    "min": float(np.min(wavefield)),
                    "max": float(np.max(wavefield)),
                },
            )
        )
    return tuple(snapshots)


def build_comparison(
    project: Project,
    snapshot: Snapshot,
    amplification: AmplificationResult,
    structure: StructureResult,
) -> dict[str, Any]:
    slice_time = snapshot.time
    displacement = interpolation_at_time(
        structure.time,
        structure.displacements,
        slice_time,
    )
    drift = interpolation_at_time(
        structure.time,
        structure.story_drifts,
        slice_time,
    )
    drift_angle = interpolation_at_time(
        structure.time,
        structure.drift_angles,
        slice_time,
    )
    base_acceleration = float(np.interp(slice_time, amplification.time, amplification.base_acceleration))
    active = slice_time >= amplification.first_arrival - 1e-12
    return {
        "slice_id": snapshot.id,
        "time": float(slice_time),
        "time_base": "shared_seconds_from_event_origin",
        "snapshot": {
            "time": float(snapshot.time),
            "wavefront_geometry": list(snapshot.geometry),
            "base_wavefront": snapshot.base_wavefront,
            "field_extrema": snapshot.field_extrema,
            "active_sample_count": snapshot.active_sample_count,
        },
        "response_curve_marker": {
            "time": float(slice_time),
            "floor_displacements": [float(value) for value in displacement],
            "story_drifts": [float(value) for value in drift],
            "drift_angles": [float(value) for value in drift_angle],
            "max_abs_drift_angle": float(np.max(np.abs(drift_angle))),
            "base_acceleration": base_acceleration,
        },
        "same_time_base": True,
        "base_arrival": float(amplification.first_arrival),
        "base_motion_active_at_slice": bool(active),
        "response_start_time": structure.response_start_time,
        "sequence_position": int(snapshot.sorted_index),
        "input_position": int(snapshot.input_index),
        "sequence_anomaly_codes": [
            str(anomaly["code"]) for anomaly in project.time.sequence_anomalies
        ],
    }


def snapshot_geometry_payload(
    project: Project,
    snapshot: Snapshot,
) -> dict[str, Any]:
    return {
        "slice_id": snapshot.id,
        "time": float(snapshot.time),
        "input_index": snapshot.input_index,
        "sorted_index": snapshot.sorted_index,
        "grid": {
            "x": [float(value) for value in project.grid.x_values()],
            "z": [float(value) for value in project.grid.z_values()],
        },
        "wavefront_geometry": list(snapshot.geometry),
        "base_wavefront": snapshot.base_wavefront,
        "field_extrema": snapshot.field_extrema,
        "active_sample_count": snapshot.active_sample_count,
        "boundary_strategy": {
            "strategy": "display_clip_without_reflection_or_wrap",
            "description": (
                "波前半径超过显示域时仅裁切该侧波前，不做镜像、反射或周期延拓；"
                "基础到时仍使用无界径向射线解，因此显示裁切不改变结构响应起始时刻。"
            ),
            "source_on_lateral_boundary": bool(
                abs(project.source.x - project.grid.x_min) <= 1e-9
                or abs(project.source.x - project.grid.x_max) <= 1e-9
            ),
        },
    }


def snapshot_field_payload(
    project: Project,
    snapshot: Snapshot,
) -> dict[str, Any]:
    rows = [
        [float(value) for value in row]
        for row in snapshot.field
    ]
    return {
        "slice_id": snapshot.id,
        "time": float(snapshot.time),
        "x": [float(value) for value in project.grid.x_values()],
        "z": [float(value) for value in project.grid.z_values()],
        "values": rows,
        "wavefront_geometry": list(snapshot.geometry),
        "base_wavefront": snapshot.base_wavefront,
        "time_base": "shared_seconds_from_event_origin",
    }
