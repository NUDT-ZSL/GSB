"""Camera projection for an east-north-up (ENU), z-up world.

The camera body frame is x=right, y=down, z=forward. A station pose is
specified by boresight azimuth/elevation plus roll. Azimuth is measured clockwise
from north and elevation is positive above the local horizon. This convention is
fixed for both synthetic rendering and reconstruction.
"""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np


def _unit(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm == 0.0:
        raise ValueError("cannot normalize a zero vector")
    return np.asarray(vector, dtype=float) / norm


def camera_rotation(camera: Mapping[str, Any]) -> np.ndarray:
    """Return R_world_camera from a camera pose dictionary."""

    yaw = np.deg2rad(float(camera["yaw_deg"]))
    pitch = np.deg2rad(float(camera["pitch_deg"]))
    roll = np.deg2rad(float(camera.get("roll_deg", 0.0)))

    forward = np.array(
        [
            np.sin(yaw) * np.cos(pitch),
            np.cos(yaw) * np.cos(pitch),
            np.sin(pitch),
        ],
        dtype=float,
    )
    right0 = np.array([np.cos(yaw), -np.sin(yaw), 0.0], dtype=float)
    down0 = _unit(np.cross(forward, right0))

    right = np.cos(roll) * right0 + np.sin(roll) * down0
    down = -np.sin(roll) * right0 + np.cos(roll) * down0
    return np.column_stack((right, down, forward))


def camera_center(camera: Mapping[str, Any], station_position: np.ndarray) -> np.ndarray:
    if "center_enu_m" in camera:
        return np.asarray(camera["center_enu_m"], dtype=float)
    return np.asarray(station_position, dtype=float)


def world_to_camera(point_enu: np.ndarray, camera: Mapping[str, Any]) -> np.ndarray:
    station = np.asarray(camera["station_position_enu_m"], dtype=float)
    center = camera_center(camera, station)
    rotation = camera_rotation(camera)
    return rotation.T @ (np.asarray(point_enu, dtype=float) - center)


def camera_to_world(ray_camera: np.ndarray, camera: Mapping[str, Any]) -> np.ndarray:
    return camera_rotation(camera) @ np.asarray(ray_camera, dtype=float)


def project_point(
    point_enu: np.ndarray, camera: Mapping[str, Any]
) -> tuple[np.ndarray, bool, bool]:
    """Project a world point to a continuous pixel coordinate.

    Returns ``(uv, in_front, in_fov)``. Pixel centers use integer coordinates
    with the principal point at ``((width-1)/2, (height-1)/2)``.
    """

    intrinsics = camera["intrinsics"]
    point_camera = world_to_camera(point_enu, camera)
    in_front = bool(point_camera[2] > 0.0)
    if not in_front:
        return np.array([np.nan, np.nan]), in_front, False
    fx = float(intrinsics["fx_px"])
    fy = float(intrinsics["fy_px"])
    cx = float(intrinsics["cx_px"])
    cy = float(intrinsics["cy_px"])
    uv = np.array(
        [fx * point_camera[0] / point_camera[2] + cx,
         fy * point_camera[1] / point_camera[2] + cy],
        dtype=float,
    )
    width = float(intrinsics["width_px"])
    height = float(intrinsics["height_px"])
    in_fov = bool(
        np.isfinite(uv).all()
        and 0.0 <= uv[0] <= width - 1.0
        and 0.0 <= uv[1] <= height - 1.0
    )
    return uv, in_front, in_fov


def pixel_to_ray(uv: np.ndarray, camera: Mapping[str, Any]) -> tuple[np.ndarray, bool]:
    """Back-project pixel coordinates to a world-space unit direction.

    The returned vector starts at the camera center and points away from it. A
    pixel outside the active image bounds is still mathematically convertible but
    is flagged as unavailable by ``in_fov=False``.
    """

    intrinsics = camera["intrinsics"]
    fx = float(intrinsics["fx_px"])
    fy = float(intrinsics["fy_px"])
    cx = float(intrinsics["cx_px"])
    cy = float(intrinsics["cy_px"])
    ray_camera = np.array(
        [
            (float(uv[0]) - cx) / fx,
            (float(uv[1]) - cy) / fy,
            1.0,
        ],
        dtype=float,
    )
    ray_camera = ray_camera / np.linalg.norm(ray_camera)
    direction = _unit(camera_to_world(ray_camera, camera))
    width = float(intrinsics["width_px"])
    height = float(intrinsics["height_px"])
    in_fov = bool(
        np.isfinite(uv).all()
        and 0.0 <= uv[0] <= width - 1.0
        and 0.0 <= uv[1] <= height - 1.0
    )
    return direction, in_fov


def camera_view_direction(camera: Mapping[str, Any]) -> np.ndarray:
    return camera_rotation(camera)[:, 2]


def pixel_angular_scale(camera: Mapping[str, Any]) -> float:
    """Approximate radians per pixel at the image center."""

    intrinsics = camera["intrinsics"]
    return 0.5 * (
        1.0 / float(intrinsics["fx_px"])
        + 1.0 / float(intrinsics["fy_px"])
    )


def pose_reference(station_id: str, camera: Mapping[str, Any]) -> str:
    intrinsics = camera["intrinsics"]
    return (
        f"{station_id}: camera {intrinsics['width_px']}x{intrinsics['height_px']}, "
        f"yaw={float(camera['yaw_deg']):.6f}deg, "
        f"pitch={float(camera['pitch_deg']):.6f}deg, "
        f"roll={float(camera.get('roll_deg', 0.0)):.6f}deg"
    )
