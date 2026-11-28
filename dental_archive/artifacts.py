"""块效应与振铃敏感区域定位。

两类失真分别检测、分别建记录，保证不会混为同一类：
- block_boundary：仅统计落在 8x8 编码块网格线上的周期性边界强度；
- ringing_band：位于锐利备牙边缘邻域、但不在块网格线上的振荡带。
"""

from __future__ import annotations

import numpy as np

from .codec import BLOCK

MAX_BLOCK_RECORDS = 60
from .metrics import dilate, to_gray


def _edge_grid_positions(shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    rows, cols = shape
    vertical = np.arange(BLOCK - 1, cols - 1, BLOCK)    # 列间边界 x
    horizontal = np.arange(BLOCK - 1, rows - 1, BLOCK)  # 行间边界 y
    return horizontal, vertical


def locate_block_artifacts(original: np.ndarray, decoded: np.ndarray,
                           edge_mask: np.ndarray, codec_format: str = "jpeg") -> list[dict]:
    """定位周期性块边界：比较解码图在 8x8 网格线上的跨边界跳变。"""
    if codec_format != "jpeg":
        # WebP 使用 4x4 变换、PNG 无损，均不存在 JPEG 8x8 周期块边界，
        # 不应把锐利边缘误记为 block_boundary。
        return []
    gray = to_gray(decoded)
    orig_gray = to_gray(original)
    rows, cols = gray.shape
    horizontal, vertical = _edge_grid_positions(gray.shape)
    edge_zone = dilate(edge_mask > 0, 4)
    records = []

    for x in vertical:
        jump = np.abs(gray[:, x + 1] - gray[:, x])
        orig_jump = np.abs(orig_gray[:, x + 1] - orig_gray[:, x])
        excess = jump - orig_jump
        for y0 in range(0, rows - BLOCK + 1, BLOCK):
            band = excess[y0:y0 + BLOCK]
            strength = float(np.mean(np.maximum(band, 0)))
            base_strength = float(np.mean(np.maximum(orig_jump[y0:y0 + BLOCK], 0)))
            if strength < 2.0 or strength < 0.35 * max(base_strength, 1.0):
                continue
            region_ids = sorted(int(v) for v in np.unique(edge_mask[y0:y0 + BLOCK, x]) if v)
            records.append({
                "artifact_type": "block_boundary",
                "orientation": "vertical",
                "grid_line_xy": [int(x), int(y0)],
                "bbox_xywh": [int(max(x - 1, 0)), int(y0), 3, BLOCK],
                "mean_excess_jump": round(strength, 4),
                "overlaps_prep_edge": bool(np.any(edge_zone[y0:y0 + BLOCK, x])),
                "region_ids": region_ids,
            })

    for y in horizontal:
        jump = np.abs(gray[y + 1, :] - gray[y, :])
        orig_jump = np.abs(orig_gray[y + 1, :] - orig_gray[y, :])
        excess = jump - orig_jump
        for x0 in range(0, cols - BLOCK + 1, BLOCK):
            band = excess[x0:x0 + BLOCK]
            strength = float(np.mean(np.maximum(band, 0)))
            base_strength = float(np.mean(np.maximum(orig_jump[x0:x0 + BLOCK], 0)))
            if strength < 2.0 or strength < 0.35 * max(base_strength, 1.0):
                continue
            region_ids = sorted(int(v) for v in np.unique(edge_mask[y, x0:x0 + BLOCK]) if v)
            records.append({
                "artifact_type": "block_boundary",
                "orientation": "horizontal",
                "grid_line_xy": [int(x0), int(y)],
                "bbox_xywh": [int(x0), int(max(y - 1, 0)), BLOCK, 3],
                "mean_excess_jump": round(strength, 4),
                "overlaps_prep_edge": bool(np.any(edge_zone[y, x0:x0 + BLOCK])),
                "region_ids": region_ids,
            })
    records.sort(key=lambda rec: rec["mean_excess_jump"], reverse=True)
    return records[:MAX_BLOCK_RECORDS]


def locate_ringing(original: np.ndarray, decoded: np.ndarray,
                   edge_mask: np.ndarray, band_radius: int = 3) -> list[dict]:
    """定位锐利边缘引起的振铃带。

    在备牙边缘邻域内统计解码残差的符号翻转次数（振荡）与残差能量，
    显式排除 8x8 块网格线，确保与 block_boundary 记录互斥。
    """
    gray = to_gray(decoded)
    orig_gray = to_gray(original)
    residual = gray - orig_gray
    rows, cols = gray.shape
    _, vertical = _edge_grid_positions(gray.shape)
    horizontal, _ = _edge_grid_positions(gray.shape)
    grid_cols = set(int(v) for v in vertical) | set(int(v) + 1 for v in vertical)
    grid_rows = set(int(h) for h in horizontal) | set(int(h) + 1 for h in horizontal)

    neighborhood = dilate(edge_mask > 0, band_radius)
    records = []
    for region_id in sorted(int(v) for v in np.unique(edge_mask) if v):
        coords = np.argwhere(edge_mask == region_id)
        if coords.size == 0:
            continue
        y_min, x_min = coords.min(axis=0)
        y_max, x_max = coords.max(axis=0)
        r0 = max(int(y_min) - band_radius - 1, 0)
        r1 = min(int(y_max) + band_radius + 2, rows)
        c0 = max(int(x_min) - band_radius - 1, 0)
        c1 = min(int(x_max) + band_radius + 2, cols)
        band_sel = neighborhood[r0:r1, c0:c1].copy()
        for gy in grid_rows:
            if r0 <= gy < r1:
                band_sel[gy - r0, :] = False
        for gx in grid_cols:
            if c0 <= gx < c1:
                band_sel[:, gx - c0] = False
        if not np.any(band_sel):
            continue
        local_res = residual[r0:r1, c0:c1]
        sign_flips = int(np.sum(np.diff(np.sign(local_res), axis=1)[band_sel[:, :-1]] != 0))
        energy = float(np.mean(local_res[band_sel] ** 2))
        amplitude = float(np.mean(np.abs(local_res[band_sel])))
        if amplitude < 0.5:
            continue
        records.append({
            "artifact_type": "ringing_band",
            "region_id": region_id,
            "bbox_xywh": [int(c0), int(r0), int(c1 - c0), int(r1 - r0)],
            "mean_abs_residual": round(amplitude, 4),
            "residual_energy": round(energy, 4),
            "sign_flip_count": sign_flips,
            "grid_lines_excluded": True,
        })
    return records


def summarize_by_region(block_records: list[dict],
                        ringing_records: list[dict]) -> dict:
    """按备牙边缘掩码区域编号汇总两类失真强度。"""
    summary: dict[str, dict] = {}
    for rec in block_records:
        keys = rec["region_ids"] or [0]
        for region_id in keys:
            item = summary.setdefault(str(region_id),
                                      {"block_boundary_strength": 0.0,
                                       "block_record_count": 0,
                                       "ringing_energy": 0.0,
                                       "ringing_record_count": 0})
            item["block_boundary_strength"] = round(
                item["block_boundary_strength"] + rec["mean_excess_jump"], 4)
            item["block_record_count"] += 1
    for rec in ringing_records:
        item = summary.setdefault(str(rec["region_id"]),
                                  {"block_boundary_strength": 0.0,
                                   "block_record_count": 0,
                                   "ringing_energy": 0.0,
                                   "ringing_record_count": 0})
        item["ringing_energy"] = round(item["ringing_energy"] + rec["residual_energy"], 4)
        item["ringing_record_count"] += 1
    return summary
