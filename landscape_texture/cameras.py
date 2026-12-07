from __future__ import annotations

from typing import Any

import numpy as np

from .errors import business_error


def normalize(vector: np.ndarray) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float64)
    norm = float(np.linalg.norm(array))
    if norm < 1e-12:
        raise business_error("LT-E1003", {"vector": array.tolist()}, "相机方向向量不能为零。")
    return array / norm


def camera_axes(
    position: list[float] | tuple[float, float, float] | np.ndarray,
    target: list[float] | tuple[float, float, float] | np.ndarray,
    up_hint: list[float] | tuple[float, float, float] | np.ndarray = (0.0, 0.0, 1.0),
) -> tuple[np.ndarray, np.ndarray]:
    """Return world-to-camera R and t.

    Camera coordinates use X right, Y down, Z forward. The extrinsic matrix is
    ``P_cam = R @ P_world + t``.
    """
    center = np.asarray(position, dtype=np.float64)
    look_at = np.asarray(target, dtype=np.float64)
    world_up = normalize(np.asarray(up_hint, dtype=np.float64))
    forward = normalize(look_at - center)
    right = normalize(np.cross(forward, world_up))
    down = normalize(np.cross(forward, right))
    rotation = np.vstack([right[None, :], down[None, :], forward[None, :]])
    translation = -rotation @ center
    return rotation, translation


def make_camera(
    camera_id: str,
    name: str,
    position: tuple[float, float, float],
    target: tuple[float, float, float],
    width: int,
    height: int,
    fov_y_deg: float = 45.0,
    up_hint: tuple[float, float, float] = (0.0, 0.0, 1.0),
) -> dict[str, Any]:
    focal_y = (height / 2.0) / np.tan(np.radians(fov_y_deg / 2.0))
    intrinsic = np.array(
        [
            [focal_y, 0.0, width / 2.0],
            [0.0, focal_y, height / 2.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    rotation, translation = camera_axes(position, target, up_hint)
    return {
        "id": camera_id,
        "name": name,
        "width": int(width),
        "height": int(height),
        "fov_y_deg": float(fov_y_deg),
        "intrinsic_matrix": intrinsic.tolist(),
        "extrinsic_R": rotation.tolist(),
        "extrinsic_t": translation.tolist(),
        "position": [float(v) for v in position],
        "target": [float(v) for v in target],
        "up_hint": [float(v) for v in up_hint],
        "coordinate_convention": "camera_x_right_y_down_z_forward; image coordinates use top-left corner origin",
    }


def camera_matrices(camera: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    try:
        intrinsic = np.asarray(camera["intrinsic_matrix"], dtype=np.float64)
        rotation = np.asarray(camera["extrinsic_R"], dtype=np.float64)
        translation = np.asarray(camera["extrinsic_t"], dtype=np.float64)
    except KeyError as exc:
        raise business_error("LT-E1003", {"camera_id": camera.get("id")}, f"相机缺少矩阵参数：{exc}") from exc
    if intrinsic.shape != (3, 3) or rotation.shape != (3, 3) or translation.shape != (3,):
        raise business_error(
            "LT-E1003",
            {
                "camera_id": camera.get("id"),
                "K_shape": list(intrinsic.shape),
                "R_shape": list(rotation.shape),
                "t_shape": list(translation.shape),
            },
            "相机内外参维度不符：K/R 必须为 3x3，t 必须为长度 3。",
        )
    if not (np.all(np.isfinite(intrinsic)) and np.all(np.isfinite(rotation)) and np.all(np.isfinite(translation))):
        raise business_error("LT-E1003", {"camera_id": camera.get("id")}, "相机参数包含非有限数值。")
    return intrinsic, rotation, translation


def atlas_to_camera_homography(camera: dict[str, Any], extent: list[float], atlas_shape: tuple[int, int]) -> np.ndarray:
    """Homography from atlas corner pixel coordinates to camera image coordinates.

    Atlas coordinate ``(ax, ay)`` uses the top-left pixel-corner convention.
    The atlas maps linearly to the site's XY plane at Z=0; terrain elevation
    remains encoded in conditions/texture and is used by generated samples.
    """
    height, width = atlas_shape
    xmin, xmax, ymin, ymax = map(float, extent)
    scale_x = (xmax - xmin) / width
    scale_y = (ymax - ymin) / height
    atlas_to_world = np.array(
        [
            [scale_x, 0.0, xmin],
            [0.0, -scale_y, ymax],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    intrinsic, rotation, translation = camera_matrices(camera)
    world_plane_to_camera_homogeneous = np.column_stack(
        [rotation[:, 0], rotation[:, 1], translation]
    )
    world_to_image = intrinsic @ world_plane_to_camera_homogeneous
    return world_to_image @ atlas_to_world


def project_atlas_points(homography: np.ndarray, points: np.ndarray) -> np.ndarray:
    coordinates = np.asarray(points, dtype=np.float64)
    if coordinates.ndim == 1:
        coordinates = coordinates[None, :]
    homogeneous = np.column_stack([coordinates[:, 0], coordinates[:, 1], np.ones(len(coordinates))])
    projected = homogeneous @ homography.T
    denominator = projected[:, 2]
    if np.any(np.abs(denominator) < 1e-12):
        raise business_error("LT-E1008", {"points": coordinates.tolist()}, "重投影齐次坐标分母为零。")
    return projected[:, :2] / denominator[:, None]


def project_world_points(camera: dict[str, Any], points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    intrinsic, rotation, translation = camera_matrices(camera)
    world = np.asarray(points, dtype=np.float64)
    camera_points = world @ rotation.T + translation[None, :]
    depth = camera_points[:, 2]
    image = camera_points @ intrinsic.T
    image_xy = image[:, :2] / image[:, 2:3]
    return image_xy, depth
