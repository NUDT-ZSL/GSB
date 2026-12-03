"""相机内外参与世界坐标到屏幕坐标的投影。"""

from __future__ import annotations

import numpy as np

from .errors import InputError


class CameraModel:
    """针孔相机模型：K 内参 3x3，R 旋转 3x3，t 平移 (3,)。"""

    def __init__(self, K: np.ndarray, R: np.ndarray, t: np.ndarray):
        K = np.asarray(K, dtype=np.float64)
        R = np.asarray(R, dtype=np.float64)
        t = np.asarray(t, dtype=np.float64)
        if K.shape != (3, 3):
            raise InputError(
                "camera.intrinsics", f"内参矩阵维度须为 3x3，得到 {K.shape}"
            )
        if R.shape != (3, 3):
            raise InputError(
                "camera.extrinsics.rotation", f"旋转矩阵维度须为 3x3，得到 {R.shape}"
            )
        if t.shape != (3,):
            raise InputError(
                "camera.extrinsics.translation", f"平移向量维度须为 (3,)，得到 {t.shape}"
            )
        self.K = K
        self.R = R
        self.t = t

    def project(self, points_world: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """把 (..., 3) 的世界坐标投影为屏幕坐标。

        返回 (screen_xy, depth)：screen_xy 形状 (..., 2)，depth 为相机系 Z。
        """
        pts = np.asarray(points_world, dtype=np.float64)
        if pts.shape[-1] != 3:
            raise InputError(
                "trajectory", f"轨迹点末维须为 3（x,y,z），得到 {pts.shape}"
            )
        cam = pts @ self.R.T + self.t
        z = cam[..., 2]
        safe_z = np.where(np.abs(z) < 1e-9, np.nan, z)
        u = self.K[0, 0] * cam[..., 0] / safe_z + self.K[0, 2]
        v = self.K[1, 1] * cam[..., 1] / safe_z + self.K[1, 2]
        return np.stack([u, v], axis=-1), z

    def to_dict(self) -> dict:
        return {
            "intrinsics": self.K.tolist(),
            "extrinsics": {"rotation": self.R.tolist(), "translation": self.t.tolist()},
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CameraModel":
        try:
            K = data["intrinsics"]
            ext = data["extrinsics"]
            R = ext["rotation"]
            t = ext["translation"]
        except (KeyError, TypeError) as exc:
            raise InputError("camera", f"相机参数字段缺失：{exc}") from exc
        return cls(K, R, t)


def default_camera(seed: int, width: int, height: int) -> CameraModel:
    """由固定种子确定性地构造一组合理的相机内外参。"""
    rng = np.random.default_rng(seed + 101)
    focal = 0.8 * max(width, height) * (1.0 + 0.05 * rng.uniform(-1, 1))
    K = np.array(
        [[focal, 0.0, width / 2.0], [0.0, focal, height / 2.0], [0.0, 0.0, 1.0]]
    )
    # 小幅俯仰/偏航，模拟手持相机姿态
    yaw, pitch = rng.uniform(-0.05, 0.05, size=2)
    cy, sy = np.cos(yaw), np.sin(yaw)
    cp, sp = np.cos(pitch), np.sin(pitch)
    R_yaw = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]])
    R_pitch = np.array([[1.0, 0.0, 0.0], [0.0, cp, -sp], [0.0, sp, cp]])
    R = R_pitch @ R_yaw
    t = np.zeros(3)
    return CameraModel(K, R, t)
