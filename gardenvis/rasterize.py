"""遮挡体三角网格的软件深度光栅化（仅依赖 NumPy）。

为每个遮挡体单独光栅化出一张线性前向深度缓冲 ``D``（像素处最近遮挡体的
相机前向深度，单位米；无遮挡为 ``+inf``），再按遮挡体取逐像素最小值合成
场景深度。逐遮挡体缓冲同时用于增量依赖统计（哪个遮挡体真正写入了深度）。

深度插值采用透视正确方式：先在屏幕重心坐标下插值 ``1/d``，再取倒数。
三角形双面绘制，覆盖判定带微小容差以避免共享边裂缝。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .camera import project_points
from .model import CameraView, OccluderMesh

INF = np.inf


@dataclass
class DepthBuffer:
    depth: np.ndarray
    width: int
    height: int
    contrib_occluders: list[str]
    per_occluder_finite: dict[str, int]


def _edge2(ax, ay, bx, by, px, py):
    return (px - ax) * (by - ay) - (py - ay) * (bx - ax)


def rasterize_occluder(cam: CameraView, occ: OccluderMesh, width: int, height: int,
                       cover_eps: float = 1e-6) -> np.ndarray:
    """光栅化单个遮挡体，返回 ``(height, width)`` 深度缓冲（空像素为 inf）。"""
    depth_buf = np.full((height, width), INF, dtype=np.float64)
    verts = occ.world_vertices()
    tris = np.asarray(occ.triangles, dtype=np.int64)
    if tris.shape[0] == 0:
        return depth_buf

    px, py, vdepth = project_points(cam, verts, width, height)
    inv_depth = 1.0 / np.maximum(vdepth, 1e-9)

    for tri in tris:
        ia, ib, ic = int(tri[0]), int(tri[1]), int(tri[2])
        ax, ay = float(px[ia]), float(py[ia])
        bx, by = float(px[ib]), float(py[ib])
        cx, cy = float(px[ic]), float(py[ic])
        da, db, dc = float(vdepth[ia]), float(vdepth[ib]), float(vdepth[ic])
        if da <= 1e-6 and db <= 1e-6 and dc <= 1e-6:
            continue

        x0 = int(np.floor(min(ax, bx, cx)))
        x1 = int(np.ceil(max(ax, bx, cx)))
        y0 = int(np.floor(min(ay, by, cy)))
        y1 = int(np.ceil(max(ay, by, cy)))
        x0 = max(0, x0)
        y0 = max(0, y0)
        x1 = min(width - 1, x1)
        y1 = min(height - 1, y1)
        if x1 < x0 or y1 < y0:
            continue

        gx = np.arange(x0, x1 + 1, dtype=np.float64) + 0.5
        gy = np.arange(y0, y1 + 1, dtype=np.float64) + 0.5
        xx, yy = np.meshgrid(gx, gy)

        den_a = _edge2(bx, by, cx, cy, ax, ay)
        den_b = _edge2(cx, cy, ax, ay, bx, by)
        den_c = _edge2(ax, ay, bx, by, cx, cy)
        if abs(den_a) < 1e-12 or abs(den_b) < 1e-12 or abs(den_c) < 1e-12:
            continue
        wa = _edge2(bx, by, cx, cy, xx, yy) / den_a
        wb = _edge2(cx, cy, ax, ay, xx, yy) / den_b
        wc = _edge2(ax, ay, bx, by, xx, yy) / den_c
        covered = (wa >= -cover_eps) & (wb >= -cover_eps) & (wc >= -cover_eps)
        if not np.any(covered):
            continue

        inv_pix = wa * inv_depth[ia] + wb * inv_depth[ib] + wc * inv_depth[ic]
        d_pix = 1.0 / np.maximum(inv_pix, 1e-12)

        region = depth_buf[y0:y1 + 1, x0:x1 + 1]
        candidate = np.where(covered, d_pix, region)
        np.minimum(region, candidate, out=region)

    return depth_buf


def rasterize_scene(
    cam: CameraView,
    occluders: list[OccluderMesh],
    width: int,
    height: int,
) -> DepthBuffer:
    """光栅化全部遮挡体并合成最近深度缓冲，记录真正写入深度的遮挡体。"""
    combined = np.full((height, width), INF, dtype=np.float64)
    contrib: list[str] = []
    finite_counts: dict[str, int] = {}
    for occ in occluders:
        d_occ = rasterize_occluder(cam, occ, width, height)
        n_finite = int(np.count_nonzero(np.isfinite(d_occ)))
        finite_counts[occ.occ_id] = n_finite
        if n_finite > 0:
            contrib.append(occ.occ_id)
            np.minimum(combined, d_occ, out=combined)
    return DepthBuffer(
        depth=combined, width=width, height=height,
        contrib_occluders=contrib, per_occluder_finite=finite_counts,
    )
