"""连续性评分：层理方向直方图 + 灰度共生矩阵相似度，方向偏差与不一致区域清单。"""

from __future__ import annotations

import numpy as np

from .conditions import (
    dominant_orientation,
    glcm,
    orientation_field,
    orientation_histogram,
)
from .inpaint import band_orientations

WINDOW = 16                 # 上下相邻窗口高度
SCORE_THRESHOLD = 0.7       # 连续性评分阈值
PIXEL_ANGLE_THRESHOLD = 25.0  # 像素级方向不一致阈值（度）
MIN_REGION_PIXELS = 6


def circular_diff(a: float, b: float) -> float:
    d = abs((a - b) % 180.0)
    return min(d, 180.0 - d)


def hist_intersection(h1: np.ndarray, h2: np.ndarray) -> float:
    return float(np.minimum(h1, h2).sum())


def _smooth_hist(h: np.ndarray) -> np.ndarray:
    """循环平滑，降低粗颗粒噪声导致的直方图抖动。"""
    return 0.25 * np.roll(h, 1) + 0.5 * h + 0.25 * np.roll(h, -1)


def glcm_cosine(g1: np.ndarray, g2: np.ndarray) -> float:
    a, b = g1.ravel(), g2.ravel()
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    return float(a @ b / denom) if denom > 0 else 0.0


def _dominant_of(gray: np.ndarray) -> float:
    return dominant_orientation(orientation_histogram(gray))


def _label_components(binary: np.ndarray):
    """4 连通域标记（确定性顺序）。"""
    h, w = binary.shape
    labels = np.zeros((h, w), dtype=np.int64)
    regions = []
    current = 0
    for y in range(h):
        for x in range(w):
            if binary[y, x] and labels[y, x] == 0:
                current += 1
                stack = [(y, x)]
                labels[y, x] = current
                pixels = []
                while stack:
                    cy, cx = stack.pop()
                    pixels.append((cy, cx))
                    for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                        if 0 <= ny < h and 0 <= nx < w and binary[ny, nx] and labels[ny, nx] == 0:
                            labels[ny, nx] = current
                            stack.append((ny, nx))
                regions.append(pixels)
    return regions


def score_interval(completed: np.ndarray, mask: np.ndarray, y0: int, y1: int,
                   window: int = WINDOW) -> dict:
    """对单个缺失/模糊条带评分。

    返回连续性评分、方向偏差角度与不一致区域清单（含坐标）。
    """
    gray = completed.astype(np.float64).mean(axis=2)
    h = gray.shape[0]
    above = gray[max(0, y0 - window): y0, :]
    below = gray[y1: min(h, y1 + window), :]
    band = gray[y0:y1, :]
    band_mask = mask[y0:y1, :] > 0
    mid = max(1, (y1 - y0) // 2)
    seam = 1  # 融合缝与带内突变面各让出 1 行，避免边缘梯度污染直方图
    top_half = gray[y0 + seam: y0 + mid - seam, :]
    bot_half = gray[y0 + mid + seam: y1 - seam, :]
    if top_half.shape[0] < 2 or bot_half.shape[0] < 2:
        top_half = gray[y0: y0 + mid, :]
        bot_half = gray[y0 + mid: y1, :]

    hist_above = _smooth_hist(orientation_histogram(above))
    hist_below = _smooth_hist(orientation_histogram(below))
    hist_top = _smooth_hist(orientation_histogram(top_half))
    hist_bot = _smooth_hist(orientation_histogram(bot_half))
    orient_sim = 0.5 * (
        hist_intersection(hist_top, hist_above) + hist_intersection(hist_bot, hist_below)
    )
    tex_sim = 0.5 * (
        glcm_cosine(glcm(top_half), glcm(above)) + glcm_cosine(glcm(bot_half), glcm(below))
    )
    score = 0.6 * orient_sim + 0.4 * tex_sim

    dom_above = _dominant_of(above)
    dom_below = _dominant_of(below)
    dom_top = _dominant_of(top_half)
    dom_bot = _dominant_of(bot_half)
    deviation = 0.5 * (circular_diff(dom_top, dom_above) + circular_diff(dom_bot, dom_below))

    # 像素级不一致：生成带内局部方向与上下邻居方向的轴对称插值场比较
    expected_rows = band_orientations(y1 - y0, dom_above, dom_below)
    orient_img, mag = orientation_field(band)
    diffs = np.array(
        [circular_diff(float(o), float(e)) for o, e in
         zip(orient_img.ravel(), np.repeat(expected_rows, band.shape[1]))]
    ).reshape(band.shape)
    inconsistent = (diffs > PIXEL_ANGLE_THRESHOLD) & band_mask & (mag > 3.0)
    regions = []
    for pixels in _label_components(inconsistent):
        if len(pixels) < MIN_REGION_PIXELS:
            continue
        ys = [p[0] for p in pixels]
        xs = [p[1] for p in pixels]
        regions.append(
            {
                "bbox": [min(xs), y0 + min(ys), max(xs) + 1, y0 + max(ys) + 1],
                "pixels": len(pixels),
                "centroid": [
                    round(float(np.mean(xs)), 2),
                    round(y0 + float(np.mean(ys)), 2),
                ],
            }
        )
    regions.sort(key=lambda r: (r["bbox"][1], r["bbox"][0]))
    return {
        "score": round(score, 6),
        "orient_similarity": round(orient_sim, 6),
        "texture_similarity": round(tex_sim, 6),
        "deviation_deg": round(deviation, 4),
        "dom_above": round(dom_above, 4),
        "dom_below": round(dom_below, 4),
        "dom_band_top": round(dom_top, 4),
        "dom_band_bottom": round(dom_bot, 4),
        "below_threshold": bool(score < SCORE_THRESHOLD),
        "inconsistent_regions": regions,
    }
