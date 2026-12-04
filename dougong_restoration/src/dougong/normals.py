"""面积加权邻域逐顶点平滑法线估计（要求 1）。

对每个三角形把 ``cross(p1-p0, p2-p0)``（模长等于 2 倍面积、方向为面法线）
按顶点累加——等价于以三角形面积为权重的法线邻域平均；同时统计每个顶点
参与的邻域面积（ incident 三角形面积之和）与邻域三角形数。
"""
from __future__ import annotations

import numpy as np

from .meshutil import face_normals, normalize_rows


def estimate_vertex_normals(V: np.ndarray, F: np.ndarray
                            ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """返回 (N_smooth 单位化 (n,3), neighbor_area (n,), neighbor_tri_count (n,),
    degenerate_vertex_mask (n,))。"""
    n_verts = len(V)
    accum = np.zeros((n_verts, 3), dtype=np.float64)
    area_sum = np.zeros(n_verts, dtype=np.float64)
    tri_count = np.zeros(n_verts, dtype=np.int64)

    fn = face_normals(V, F)                 # 未单位化叉积 = 2A * n_face
    tri_area = 0.5 * np.linalg.norm(fn, axis=1)

    for corner in range(3):
        vid = F[:, corner]
        np.add.at(accum, vid, fn)
        np.add.at(area_sum, vid, tri_area)
        np.add.at(tri_count, vid, 1)

    accum_norm = np.linalg.norm(accum, axis=1)
    degenerate = accum_norm < 1e-14
    N = accum / np.maximum(accum_norm[:, None], 1e-12)
    # 极端退化顶点（所有邻接三角形共线/零面积）给一个确定性兜底法线
    if np.any(degenerate):
        N[degenerate] = np.array([0.0, 0.0, 1.0])
    return N, area_sum, tri_count, degenerate


def angle_errors_deg(N_est: np.ndarray, N_ref: np.ndarray) -> np.ndarray:
    """逐顶点方向误差（度，[0,180]），输入单位化。"""
    est = normalize_rows(N_est)
    ref = normalize_rows(N_ref)
    cos = np.clip(np.sum(est * ref, axis=1), -1.0, 1.0)
    return np.degrees(np.arccos(cos))
