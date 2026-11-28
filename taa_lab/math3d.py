"""Small, explicit camera and transform helpers.

Conventions
-----------
* World and camera axes are right handed.
* The camera looks along local -Z.
* ``view`` maps world points to camera space.
* ``projection`` maps camera space to OpenGL-style clip space.
* ``depth`` is positive linear view distance (``-camera_z``).
* Pixel centers use zero-based coordinates; projection uses the same
  ``(width - 1) / 2`` and ``(height - 1) / 2`` principal point as unprojection.
"""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np


def normalize(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if not np.isfinite(norm) or norm < 1e-12:
        raise ValueError("cannot normalize a zero or non-finite vector")
    return vector / norm


def look_at(eye: Iterable[float], target: Iterable[float], up: Iterable[float] = (0, 1, 0)) -> np.ndarray:
    eye_v = np.asarray(eye, dtype=np.float64)
    target_v = np.asarray(target, dtype=np.float64)
    up_v = np.asarray(up, dtype=np.float64)
    forward = normalize(target_v - eye_v)
    right = normalize(np.cross(forward, up_v))
    camera_up = np.cross(right, forward)

    view = np.eye(4, dtype=np.float64)
    view[0, :3] = right
    view[1, :3] = camera_up
    view[2, :3] = -forward
    view[:3, 3] = -view[:3, :3] @ eye_v
    return view


def perspective(width: int, height: int, fov_y_deg: float, near: float, far: float) -> np.ndarray:
    if width < 2 or height < 2:
        raise ValueError("image dimensions must both be at least two")
    if not (0.0 < near < far):
        raise ValueError("invalid near/far clipping planes")
    tan_half_y = np.tan(np.deg2rad(fov_y_deg) * 0.5)
    aspect = (width - 1) / (height - 1)
    projection = np.zeros((4, 4), dtype=np.float64)
    projection[0, 0] = 1.0 / (aspect * tan_half_y)
    projection[1, 1] = 1.0 / tan_half_y
    projection[2, 2] = (far + near) / (near - far)
    projection[2, 3] = (2.0 * far * near) / (near - far)
    projection[3, 2] = -1.0
    return projection


def intrinsics_from_projection(width: int, height: int, projection: np.ndarray) -> tuple[float, float]:
    """Pixel focal lengths recovered from the normalized NDC projection."""

    fx = float(projection[0, 0]) * 0.5 * (width - 1)
    fy = float(projection[1, 1]) * 0.5 * (height - 1)
    if not (np.isfinite(fx) and np.isfinite(fy) and fx > 0.0 and fy > 0.0):
        raise ValueError("projection matrix has invalid focal lengths")
    return fx, fy


def translate(offset: Iterable[float]) -> np.ndarray:
    result = np.eye(4, dtype=np.float64)
    result[:3, 3] = np.asarray(offset, dtype=np.float64)
    return result


def rotate_x(degrees: float) -> np.ndarray:
    angle = np.deg2rad(degrees)
    c, s = np.cos(angle), np.sin(angle)
    result = np.eye(4, dtype=np.float64)
    result[1:3, 1:3] = [[c, -s], [s, c]]
    return result


def rotate_y(degrees: float) -> np.ndarray:
    angle = np.deg2rad(degrees)
    c, s = np.cos(angle), np.sin(angle)
    result = np.eye(4, dtype=np.float64)
    result[0, 0], result[0, 2] = c, s
    result[2, 0], result[2, 2] = -s, c
    return result


def rotate_z(degrees: float) -> np.ndarray:
    angle = np.deg2rad(degrees)
    c, s = np.cos(angle), np.sin(angle)
    result = np.eye(4, dtype=np.float64)
    result[0:2, 0:2] = [[c, -s], [s, c]]
    return result


def transform_points(matrix: np.ndarray, points: np.ndarray) -> np.ndarray:
    flat = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    homogeneous = np.concatenate([flat, np.ones((flat.shape[0], 1), dtype=np.float64)], axis=1)
    matrix = np.asarray(matrix, dtype=np.float64)
    if matrix.ndim == 2:
        transformed = homogeneous @ matrix.T
    elif matrix.ndim == 3:
        if matrix.shape[0] != flat.shape[0]:
            raise ValueError("batched transforms must match point count")
        transformed = np.einsum("nij,nj->ni", matrix, homogeneous)
    else:
        raise ValueError("transform matrix must be 4x4 or a batch of 4x4 matrices")
    return transformed[:, :3] / transformed[:, 3:4]


def project_points(
    world_points: np.ndarray,
    view: np.ndarray,
    projection: np.ndarray,
    width: int,
    height: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Project world points to pixel coordinates.

    Returns ``(uv, depth, in_front)`` where ``uv`` is ``(N, 2)`` in zero-based
    pixel coordinates and ``depth`` is positive linear view distance.
    """

    flat = np.asarray(world_points, dtype=np.float64).reshape(-1, 3)
    homogeneous = np.concatenate([flat, np.ones((flat.shape[0], 1), dtype=np.float64)], axis=1)
    camera = homogeneous @ view.T
    clip = camera @ projection.T
    w = clip[:, 3]
    in_front = np.isfinite(w) & (w > 1e-12)
    safe_w = np.where(in_front, w, 1.0)
    ndc_x = clip[:, 0] / safe_w
    ndc_y = clip[:, 1] / safe_w
    pixel_x = (ndc_x + 1.0) * 0.5 * (width - 1)
    pixel_y = (1.0 - ndc_y) * 0.5 * (height - 1)
    uv = np.stack([pixel_x, pixel_y], axis=1)
    depth = -camera[:, 2]
    return uv, depth, in_front


def unproject_depth(
    depth: np.ndarray,
    view: np.ndarray,
    projection: np.ndarray,
) -> np.ndarray:
    """Unproject a positive linear depth map into world points."""

    depth = np.asarray(depth, dtype=np.float64)
    if depth.ndim != 2:
        raise ValueError("depth must be two-dimensional")
    height, width = depth.shape
    fx, fy = intrinsics_from_projection(width, height, projection)
    xs = np.arange(width, dtype=np.float64) - 0.5 * (width - 1)
    ys = np.arange(height, dtype=np.float64) - 0.5 * (height - 1)
    camera_x = xs[None, :] * depth / fx
    camera_y = -ys[:, None] * depth / fy
    camera_z = -depth
    camera = np.stack([camera_x, camera_y, camera_z], axis=-1)
    rotation = view[:3, :3]
    translation = view[:3, 3]
    return (camera - translation[None, None, :]) @ rotation


def unproject_pixel_samples(
    depth: np.ndarray,
    pixel_x: np.ndarray,
    pixel_y: np.ndarray,
    view: np.ndarray,
    projection: np.ndarray,
) -> np.ndarray:
    """Unproject per-pixel depth at arbitrary (subpixel) coordinates."""

    depth = np.asarray(depth, dtype=np.float64)
    pixel_x = np.asarray(pixel_x, dtype=np.float64)
    pixel_y = np.asarray(pixel_y, dtype=np.float64)
    height, width = depth.shape
    fx, fy = intrinsics_from_projection(width, height, projection)
    camera_x = (pixel_x - 0.5 * (width - 1)) * depth / fx
    camera_y = -(pixel_y - 0.5 * (height - 1)) * depth / fy
    camera = np.stack([camera_x, camera_y, -depth], axis=-1)
    rotation = view[:3, :3]
    translation = view[:3, 3]
    return (camera - translation[None, None, :]) @ rotation


def camera_depth_of_points(points: np.ndarray, view: np.ndarray) -> np.ndarray:
    points_array = np.asarray(points, dtype=np.float64)
    flat = points_array.reshape(-1, 3)
    homogeneous = np.concatenate(
        [flat, np.ones((flat.shape[0], 1), dtype=np.float64)], axis=1
    )
    camera = homogeneous @ view.T
    return (-camera[:, 2]).reshape(points_array.shape[:-1])


def motion_vectors_for_points(
    current_world: np.ndarray,
    current_models: np.ndarray,
    previous_models: np.ndarray,
    previous_view: np.ndarray,
    previous_projection: np.ndarray,
    width: int,
    height: int,
    object_ids: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute current-pixel to previous-pixel displacement.

    ``current_models`` and ``previous_models`` are indexed by object id and
    shaped ``(num_objects, 4, 4)``. Pixels with negative object ids are static.
    """

    if current_world.shape[:2] != object_ids.shape:
        raise ValueError("world points and object ids must have matching image shapes")
    world_prev = np.asarray(current_world, dtype=np.float64).copy()
    valid_objects = object_ids >= 0
    ids = object_ids[valid_objects]
    if ids.size:
        if ids.max() >= current_models.shape[0] or ids.max() >= previous_models.shape[0]:
            raise ValueError("object id exceeds model transform table")
        points = world_prev[valid_objects]
        local = transform_points(np.linalg.inv(current_models[ids]), points)
        world_prev[valid_objects] = transform_points(previous_models[ids], local)

    uv, _, in_front = project_points(world_prev, previous_view, previous_projection, width, height)
    uv = uv.reshape(height, width, 2)
    height_ids, width_ids = np.indices((height, width), dtype=np.float64)
    current_uv = np.stack([width_ids, height_ids], axis=-1)
    motion = uv - current_uv
    inside = (
        in_front.reshape(height, width)
        & (uv[..., 0] >= 0.0)
        & (uv[..., 0] <= width - 1)
        & (uv[..., 1] >= 0.0)
        & (uv[..., 1] <= height - 1)
    )
    return motion, inside

