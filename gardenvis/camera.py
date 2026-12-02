"""相机基、透视投影与六个视锥平面（Gribb-Hartmann 提取）。

坐标约定：世界坐标 Y 向上；相机 ``fwd = normalize(target - eye)`` 为观察方向；
相机坐标系为右手系（x 右、y 上、z 指向相机后方），故前方点 ``z_c = -depth``。
所有平面均归一化，平面方程为 ``n·p + d = 0``，视锥内部满足 ``n·p + d >= 0``。
"""
from __future__ import annotations

import numpy as np

from .model import CameraView

WORLD_UP = np.array([0.0, 1.0, 0.0], dtype=np.float64)
WORLD_UP_FALLBACK = np.array([0.0, 0.0, 1.0], dtype=np.float64)

PLANE_NAMES = ("left", "right", "bottom", "top", "near", "far")


def normalize(v: np.ndarray, eps: float = 1e-12) -> np.ndarray:
    n = float(np.linalg.norm(v))
    if n < eps:
        return v.copy()
    return v / n


def camera_basis(cam: CameraView) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    eye = np.asarray(cam.eye, dtype=np.float64)
    target = np.asarray(cam.target, dtype=np.float64)
    fwd = normalize(target - eye)
    up_ref = WORLD_UP
    if abs(float(np.dot(fwd, WORLD_UP))) > 0.9999:
        up_ref = WORLD_UP_FALLBACK
    right = normalize(np.cross(fwd, up_ref))
    up = normalize(np.cross(right, fwd))
    return fwd, right, up


def view_matrix(cam: CameraView) -> np.ndarray:
    """世界→相机的 4x4 矩阵（行主序）。"""
    eye = np.asarray(cam.eye, dtype=np.float64)
    fwd, right, up = camera_basis(cam)
    view = np.eye(4, dtype=np.float64)
    view[0, :3] = right
    view[1, :3] = up
    view[2, :3] = -fwd
    view[0, 3] = -float(np.dot(right, eye))
    view[1, 3] = -float(np.dot(up, eye))
    view[2, 3] = float(np.dot(fwd, eye))
    return view


def projection_matrix(cam: CameraView) -> np.ndarray:
    """OpenGL 风格透视投影（相机空间前方 z 为负）。"""
    fovy = np.deg2rad(cam.fovy_deg)
    tan_half = np.tan(fovy * 0.5)
    aspect = float(cam.aspect)
    near = float(cam.near)
    far = float(cam.far)
    proj = np.zeros((4, 4), dtype=np.float64)
    proj[0, 0] = 1.0 / (tan_half * aspect)
    proj[1, 1] = 1.0 / tan_half
    proj[2, 2] = (far + near) / (near - far)
    proj[2, 3] = (2.0 * far * near) / (near - far)
    proj[3, 2] = -1.0
    return proj


def view_projection_matrix(cam: CameraView) -> np.ndarray:
    return projection_matrix(cam) @ view_matrix(cam)


def frustum_planes(cam: CameraView) -> np.ndarray:
    """返回 (6,4) 归一化平面 ``[a,b,c,d]``，顺序见 :data:`PLANE_NAMES`。"""
    m = view_projection_matrix(cam)
    rows = [m[0], m[1], m[2], m[3]]
    raw = np.vstack([
        rows[3] + rows[0],  # left
        rows[3] - rows[0],  # right
        rows[3] + rows[1],  # bottom
        rows[3] - rows[1],  # top
        rows[3] + rows[2],  # near
        rows[3] - rows[2],  # far
    ])
    norm = np.linalg.norm(raw[:, :3], axis=1, keepdims=True)
    norm[norm < 1e-15] = 1.0
    return raw / norm


def frustum_corners(cam: CameraView) -> np.ndarray:
    """视锥 8 个角点的世界坐标，顺序：近/远 × 左下/右下/右上/左上。"""
    eye = np.asarray(cam.eye, dtype=np.float64)
    fwd, right, up = camera_basis(cam)
    tan_half = np.tan(np.deg2rad(cam.fovy_deg) * 0.5)
    corners = []
    for depth in (float(cam.near), float(cam.far)):
        half_h = tan_half * depth
        half_w = half_h * float(cam.aspect)
        center = eye + fwd * depth
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            corners.append(center + right * (sx * half_w) + up * (sy * half_h))
    return np.asarray(corners, dtype=np.float64)


def camera_space(cam: CameraView, points: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """批量世界点→相机坐标，返回 ``(x_c, y_c, depth)``；前方 depth>0。"""
    eye = np.asarray(cam.eye, dtype=np.float64)
    fwd, right, up = camera_basis(cam)
    q = np.asarray(points, dtype=np.float64) - eye
    x_c = q @ right
    y_c = q @ up
    depth = q @ fwd
    return x_c, y_c, depth


def project_points(
    cam: CameraView, points: np.ndarray, width: int, height: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """世界点→像素坐标（行优先 y 向下）与前向深度。

    返回 ``(px, py, depth)``；相机后方点 depth<=0，像素值无意义。
    """
    x_c, y_c, depth = camera_space(cam, points)
    tan_half = np.tan(np.deg2rad(cam.fovy_deg) * 0.5)
    tan_x = tan_half * float(cam.aspect)
    safe_d = np.where(depth > 1e-9, depth, 1.0)
    nx = x_c / (safe_d * tan_x)
    ny = y_c / (safe_d * tan_half)
    px = (nx * 0.5 + 0.5) * float(width)
    py = (0.5 - ny * 0.5) * float(height)
    return px, py, depth


def projected_sphere_radius(
    cam: CameraView, center: np.ndarray, radius: float, height: int
) -> float:
    """球轮廓在屏幕上的保守像素半径（相切锥精确角半径）。

    像素为方形像素时，水平/垂直半径一致：``r_px = tan(theta) * H / (2 tan(fovy/2))``，
    其中 ``sin(theta) = r / d``。
    """
    _, _, depth = camera_space(cam, center[None, :])
    d = float(depth[0])
    r = float(radius)
    if d <= max(r, 1e-6):
        return float(height) * 2.0  # 球包裹相机：按超大足迹保守处理
    tan_half = np.tan(np.deg2rad(cam.fovy_deg) * 0.5)
    tan_theta = r / np.sqrt(max(d * d - r * r, 1e-9))
    return float(tan_theta * float(height) * 0.5 / tan_half)
