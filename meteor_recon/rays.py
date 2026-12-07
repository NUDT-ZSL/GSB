"""Candidate trajectory back-projection into world-space unit rays."""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np

from .camera import camera_center, pixel_angular_scale, pixel_to_ray, pose_reference


def backproject_candidate(
    candidate: Mapping[str, Any],
    camera: Mapping[str, Any],
) -> dict[str, Any]:
    station_id = str(candidate["station_id"])
    center = camera_center(
        camera, np.asarray(camera["station_position_enu_m"], dtype=float)
    )
    rays: list[dict[str, Any]] = []
    for point in candidate["points"]:
        uv = np.array([point["pixel_u"], point["pixel_v"]], dtype=float)
        direction, in_fov = pixel_to_ray(uv, camera)
        rays.append(
            {
                "frame_index": int(point["frame_index"]),
                "recorded_time_s": float(point["recorded_time_s"]),
                "pixel_uv": [round(float(uv[0]), 9), round(float(uv[1]), 9)],
                "origin_enu_m": [round(float(x), 9) for x in center],
                "direction_unit_enu": [round(float(x), 12) for x in direction],
                "available": in_fov,
                "unavailable_reason": None if in_fov else "outside_fov_bounds",
            }
        )
    return {
        "station_id": station_id,
        "candidate_id": str(candidate["candidate_id"]),
        "camera_pose_reference": pose_reference(station_id, camera),
        "camera_center_enu_m": [round(float(x), 9) for x in center],
        "pixel_angular_scale_rad": round(pixel_angular_scale(camera), 12),
        "available_point_count": sum(1 for ray in rays if ray["available"]),
        "unavailable_point_count": sum(1 for ray in rays if not ray["available"]),
        "rays": rays,
    }


def backproject_all(
    candidates: list[Mapping[str, Any]],
    cameras: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    return [
        backproject_candidate(candidate, cameras[str(candidate["station_id"])])
        for candidate in candidates
    ]
