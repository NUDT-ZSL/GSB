"""基于深度金字塔的从粗到细层级遮挡查询。

查询流程（对粗剔除留下的候选球批量执行）：

1. 把球心投影到深度缓冲分辨率，按相切锥得到屏幕足迹半径；
2. 从最粗金字塔层向细层检查足迹 AABB 覆盖的瓦片：若某层所有覆盖瓦片的
   保守 max 深度都小于球的最近深度 ``d-r``（含裕量），则判定**完全遮挡**并
   立即提前终止（粗层结论由 max 聚合保证可靠）；
3. 否则下钻到基础层，在球投影圆盘上取确定性分层采样，逐采样点查基础深度：
   - 全部采样被遮挡 → 完全遮挡；
   - 无任何遮挡/跨深样本 → 无遮挡；
   - 其余 → 部分可见。

近景大遮挡体在粗层同样投影为大片连续瓦片，max 聚合不会因采样稀疏产生空洞；
边界/混合情形一律下钻到基础层核实，避免漏挡或误挡。
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from . import OCC_FULL, OCC_NONE, OCC_PARTIAL
from .camera import camera_space, project_points
from .config import Config
from .model import CameraView, OcclusionResult
from .pyramid import DepthPyramid

QUERY_CHUNK = 2048


@lru_cache(maxsize=8)
def disk_sample_pattern(k: int) -> tuple[np.ndarray, np.ndarray]:
    """确定性黄金角螺旋圆盘采样（面积近似均匀），返回单位圆盘偏移 (u,v)。"""
    i = np.arange(k, dtype=np.float64)
    radius = np.sqrt((i + 0.5) / k)
    angle = i * 2.399963229728653
    return radius * np.cos(angle), radius * np.sin(angle)


def _screen_footprint(cam: CameraView, centers: np.ndarray, radii: np.ndarray,
                      width: int, height: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    px, py, depth = project_points(cam, centers, width, height)
    tan_half = np.tan(np.deg2rad(cam.fovy_deg) * 0.5)
    d = np.maximum(depth, 1e-6)
    r = np.maximum(radii, 0.0)
    safe = np.maximum(d * d - r * r, 1e-9)
    tan_theta = np.where(d > r, r / np.sqrt(safe), 4.0)
    rpx = tan_theta * float(height) * 0.5 / tan_half
    rpx = np.clip(rpx, 1.0, float(max(width, height)) * 1.5)
    return px, py, depth, rpx  # type: ignore[return-value]


def _coarse_tile_full(
    pyr: DepthPyramid, level: int, px: np.ndarray, py: np.ndarray, rpx: np.ndarray,
    dc: np.ndarray, radii: np.ndarray, margin: float, chunk: int = 1024,
) -> np.ndarray:
    """该层上对每个球返回“足迹覆盖瓦片全部证明完全遮挡”的布尔数组。"""
    wl, hl = pyr.level_shape(level)
    scale = pyr.tile_scale(level)
    plane = pyr.levels[level]
    out = np.zeros(px.shape[0], dtype=bool)
    target_depth = dc - radii - margin
    for s in range(0, px.shape[0], chunk):
        e = min(s + chunk, px.shape[0])
        cx, cy, cr = px[s:e], py[s:e], rpx[s:e]
        tx0 = np.floor((cx - cr) / scale).astype(np.int64).clip(0, wl - 1)
        tx1 = np.floor((cx + cr) / scale).astype(np.int64).clip(0, wl - 1)
        ty0 = np.floor((cy - cr) / scale).astype(np.int64).clip(0, hl - 1)
        ty1 = np.floor((cy + cr) / scale).astype(np.int64).clip(0, hl - 1)
        max_tx = int(np.max(tx1 - tx0 + 1))
        max_ty = int(np.max(ty1 - ty0 + 1))
        jj = np.arange(max_tx)[None, None, :]
        ii = np.arange(max_ty)[None, :, None]
        xs = tx0[:, None, None] + jj
        ys = ty0[:, None, None] + ii
        valid = (xs <= tx1[:, None, None]) & (ys <= ty1[:, None, None]) \
            & (xs < wl) & (ys < hl) & (xs >= 0) & (ys >= 0)
        xs_c = np.clip(xs, 0, wl - 1)
        ys_c = np.clip(ys, 0, hl - 1)
        gathered = plane[ys_c, xs_c]
        gathered = np.where(valid, gathered, np.inf)
        tile_blocked = gathered < target_depth[s:e, None, None]
        # 仅要求该球 AABB 实际覆盖的合法瓦片全部证明遮挡；填充位忽略。
        all_blocked = np.all(np.where(valid, tile_blocked, True), axis=(1, 2))
        out[s:e] = all_blocked
    return out


def query_occlusion(
    cam: CameraView,
    centers: np.ndarray,
    radii: np.ndarray,
    pyramid: DepthPyramid,
    cfg: Config,
) -> OcclusionResult:
    """对候选球集合执行层级遮挡查询，返回与输入同序的结果。"""
    centers = np.asarray(centers, dtype=np.float64)
    radii = np.asarray(radii, dtype=np.float64)
    m_total = centers.shape[0]
    width, height = pyramid.width0, pyramid.height0
    k = int(cfg.query_samples)
    off_u, off_v = disk_sample_pattern(k)
    margin = float(cfg.depth_margin)

    labels = np.empty(m_total, dtype=np.int8)
    frac = np.zeros(m_total, dtype=np.float64)
    term_level = np.full(m_total, -1, dtype=np.int32)
    blocked_counts = np.zeros(m_total, dtype=np.int32)
    coarse_full_all = np.zeros(m_total, dtype=bool)
    n_coarse_early = 0

    for s in range(0, m_total, QUERY_CHUNK):
        e = min(s + QUERY_CHUNK, m_total)
        c = centers[s:e]
        r = radii[s:e]
        px, py, dc, rpx = _screen_footprint(cam, c, r, width, height)

        # 从最粗层向细层寻找可提前终止的完全遮挡证明
        proven = np.zeros(e - s, dtype=bool)
        proven_level = np.full(e - s, -1, dtype=np.int32)
        for level in range(pyramid.n_levels - 1, 0, -1):
            todo = ~proven
            if not np.any(todo):
                break
            full_mask = _coarse_tile_full(
                pyramid, level, px[todo], py[todo], rpx[todo], dc[todo], r[todo], margin,
            )
            idx = np.flatnonzero(todo)
            hit = idx[full_mask]
            proven[hit] = True
            proven_level[hit] = level

        # 基础层圆盘采样核实
        sx = px[:, None] + off_u[None, :] * rpx[:, None]
        sy = py[:, None] + off_v[None, :] * rpx[:, None]
        ix = np.clip(np.rint(sx).astype(np.int64), 0, width - 1)
        iy = np.clip(np.rint(sy).astype(np.int64), 0, height - 1)
        d_samp = pyramid.base[iy, ix]  # (m,k)

        near_depth = dc[:, None] - r[:, None] - margin
        far_depth = dc[:, None] + r[:, None] + margin
        blocked = d_samp < near_depth
        open_behind = d_samp > far_depth
        cross = ~blocked & ~open_behind
        n_block = blocked.sum(axis=1).astype(np.int32)
        n_cross = cross.sum(axis=1)

        base_all_blocked = n_block == k
        is_full = proven | base_all_blocked
        is_none = (~is_full) & (n_block == 0) & (n_cross == 0)
        is_partial = ~is_full & ~is_none

        labels[s:e] = np.where(is_full, OCC_FULL, np.where(is_none, OCC_NONE, OCC_PARTIAL))
        frac[s:e] = n_block / float(k)
        blocked_counts[s:e] = n_block
        coarse_full_all[s:e] = proven
        term_level[s:e] = np.where(proven, proven_level,
                                   np.where(base_all_blocked, 0, -1)).astype(np.int32)
        n_coarse_early += int(np.count_nonzero(proven))

    n_full = int(np.count_nonzero(labels == OCC_FULL))
    stats = {
        "coarse_early": n_coarse_early,
        "drilled_base": int(m_total - n_coarse_early),
        "base_all_blocked": int(np.count_nonzero(term_level == 0)),
        "undetermined_samples": 0,
    }
    return OcclusionResult(
        labels=labels,
        blocked_fraction=frac,
        term_level=term_level,
        samples_blocked=blocked_counts,
        samples_total=k,
        n_levels=pyramid.n_levels,
        coarse_full_ids=np.flatnonzero(coarse_full_all),
        stats=stats,
    )


def query_occlusion_coarse_point(
    cam: CameraView, centers: np.ndarray, radii: np.ndarray,
    pyramid: DepthPyramid, level: int | None = None,
) -> OcclusionResult:
    """退化的“单层中心点”查询（仅用于对照演示粗糙策略的风险）。

    只在指定粗层（默认最粗层）查球心投影处一个瓦片深度，不做足迹覆盖、
    不下钻。它可能漏挡边缘/跨瓦片实例，也可能因粗层聚合方式误判，
    仅作为基线对照，不用于正式结果。
    """
    centers = np.asarray(centers, dtype=np.float64)
    radii = np.asarray(radii, dtype=np.float64)
    if level is None:
        level = pyramid.n_levels - 1
    plane = pyramid.levels[level]
    wl, hl = pyramid.level_shape(level)
    scale = pyramid.tile_scale(level)
    px, py, dc = project_points(cam, centers, pyramid.width0, pyramid.height0)
    tx = np.clip(np.floor(px / scale).astype(np.int64), 0, wl - 1)
    ty = np.clip(np.floor(py / scale).astype(np.int64), 0, hl - 1)
    d_tile = plane[ty, tx]
    blocked = d_tile < (dc - radii)
    labels = np.where(blocked, OCC_FULL, OCC_NONE).astype(np.int8)
    m = centers.shape[0]
    return OcclusionResult(
        labels=labels, blocked_fraction=blocked.astype(np.float64),
        term_level=np.full(m, level, dtype=np.int32),
        samples_blocked=blocked.astype(np.int32), samples_total=1,
        n_levels=pyramid.n_levels, coarse_full_ids=np.flatnonzero(blocked),
        stats={"coarse_early": int(blocked.sum()), "drilled_base": 0},
    )
