"""边缘检测、法向边缘定位残差与颗粒形态直径测量。

- 梯度场：Pillow 高斯模糊 + NumPy Sobel；
- 法向残差：在随帧轮廓真值的每个采样点沿轮廓法向搜索梯度峰（亚像素抛物线
  插值），峰位相对真值轮廓的有符号偏移即法向定位残差；
- 形态直径：Otsu 阈值 + 形态学 + 连通域，面积等效直径，并与真值颗粒匹配。
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageFilter

from .imaging import to_uint8


# ---------------------------------------------------------------------------
# 梯度与法向残差
# ---------------------------------------------------------------------------

def sobel_magnitude(image_u8: np.ndarray, sigma: float = 1.1) -> np.ndarray:
    """返回 Sobel 梯度幅值（float32）。先做高斯低通抑制噪声。"""
    blurred = Image.fromarray(np.asarray(image_u8, dtype=np.uint8), mode="L").filter(
        ImageFilter.GaussianBlur(radius=float(sigma)))
    arr = np.asarray(blurred, dtype=np.float32)
    padded = np.pad(arr, 1, mode="reflect")
    gx = ((padded[:-2, 2:] + 2.0 * padded[1:-1, 2:] + padded[2:, 2:])
          - (padded[:-2, :-2] + 2.0 * padded[1:-1, :-2] + padded[2:, :-2]))
    gy = ((padded[2:, :-2] + 2.0 * padded[2:, 1:-1] + padded[2:, 2:])
          - (padded[:-2, :-2] + 2.0 * padded[:-2, 1:-1] + padded[:-2, 2:]))
    return np.hypot(gx, gy)


def bilinear_sample(grid: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """双线性采样；xs/ys 为像素坐标（x 列、y 行），越界用边缘值。"""
    height, width = grid.shape
    x0 = np.floor(xs).astype(np.int64)
    y0 = np.floor(ys).astype(np.int64)
    fx = xs - x0
    fy = ys - y0
    x0c = np.clip(x0, 0, width - 1)
    x1c = np.clip(x0 + 1, 0, width - 1)
    y0c = np.clip(y0, 0, height - 1)
    y1c = np.clip(y0 + 1, 0, height - 1)
    v00 = grid[y0c, x0c]
    v01 = grid[y0c, x1c]
    v10 = grid[y1c, x0c]
    v11 = grid[y1c, x1c]
    return (v00 * (1 - fx) * (1 - fy) + v01 * fx * (1 - fy)
            + v10 * (1 - fx) * fy + v11 * fx * fy)


def contour_normals(contour: np.ndarray, centroid: Sequence[float]) -> np.ndarray:
    """计算每个轮廓点的外法向（依据质心消歧方向）。"""
    prev_p = np.roll(contour, 1, axis=0)
    next_p = np.roll(contour, -1, axis=0)
    tangent = next_p - prev_p
    norm = np.hypot(tangent[:, 0], tangent[:, 1])
    norm[norm < 1e-9] = 1.0
    tangent = tangent / norm[:, None]
    n_a = np.stack([tangent[:, 1], -tangent[:, 0]], axis=1)
    outward_hint = contour - np.asarray(centroid, dtype=np.float64)[None, :]
    flip = np.sum(n_a * outward_hint, axis=1) < 0
    normals = n_a.copy()
    normals[flip] = -n_a[flip]
    return normals


def normal_edge_residual(contour: np.ndarray, centroid: Sequence[float],
                         grad: np.ndarray, radius: float = 6.0,
                         step: float = 0.5,
                         peak_strength_min: float = 0.0
                         ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """沿法向搜索梯度峰，返回 (有符号偏移, 绝对残差, 弱边缘掩膜)。

    亚像素抛物线插值定位峰位；若峰梯度强度低于 ``peak_strength_min``，
    认为该轮廓点在当前图像上缺乏可检测边缘（暗区模糊），残差按搜索半径
    计罚并标记为弱边缘。
    """
    normals = contour_normals(contour, centroid)
    offsets = np.arange(-radius, radius + step * 0.5, step)
    if offsets[-1] < radius - 1e-9:
        offsets = np.append(offsets, radius)
    n_points = len(contour)
    signed = np.zeros(n_points, dtype=np.float64)
    weak = np.zeros(n_points, dtype=bool)
    for k in range(n_points):
        base = contour[k]
        normal = normals[k]
        sample_xy = base[None, :] + offsets[:, None] * normal[None, :]
        values = bilinear_sample(grad, sample_xy[:, 0], sample_xy[:, 1])
        peak_idx = int(np.argmax(values))
        peak_value = float(values[peak_idx])
        s_hat = offsets[peak_idx]
        if 0 < peak_idx < len(offsets) - 1:
            g_prev, g_cur, g_next = values[peak_idx - 1], values[peak_idx], values[peak_idx + 1]
            denom = g_prev - 2.0 * g_cur + g_next
            if abs(denom) > 1e-9:
                delta = 0.5 * (g_prev - g_next) / denom
                delta = float(np.clip(delta, -1.0, 1.0))
                s_hat = s_hat + delta * (offsets[1] - offsets[0])
        if peak_value < peak_strength_min:
            weak[k] = True
            s_hat = radius
        signed[k] = s_hat
    return signed, np.abs(signed), weak


def residual_stats(abs_residual: np.ndarray, signed: np.ndarray) -> Dict[str, float]:
    if abs_residual.size == 0:
        return {"mean": float("nan"), "rms": float("nan"), "p95": float("nan"), "max": float("nan"),
                "signed_bias": float("nan"), "n": 0, "weak_count": 0}
    return {
        "mean": float(np.mean(abs_residual)),
        "rms": float(np.sqrt(np.mean(signed ** 2))),
        "p95": float(np.percentile(abs_residual, 95)),
        "max": float(np.max(abs_residual)),
        "signed_bias": float(np.mean(signed)),
        "n": int(abs_residual.size),
        "weak_count": 0,
    }


# ---------------------------------------------------------------------------
# 分割与形态直径
# ---------------------------------------------------------------------------

def otsu_threshold(image_u8: np.ndarray) -> int:
    hist, _ = np.histogram(image_u8, bins=256, range=(0, 256))
    total = image_u8.size
    sum_all = float(np.dot(np.arange(256), hist))
    weight_bg = 0.0
    sum_bg = 0.0
    best_var = -1.0
    best_thr = 127
    for thr in range(256):
        weight_bg += hist[thr]
        if weight_bg == 0:
            continue
        weight_fg = total - weight_bg
        if weight_fg == 0:
            break
        sum_bg += float(thr) * hist[thr]
        mean_bg = sum_bg / weight_bg
        mean_fg = (sum_all - sum_bg) / weight_fg
        var_between = weight_bg * weight_fg * (mean_bg - mean_fg) ** 2
        if var_between > best_var:
            best_var = var_between
            best_thr = thr
    return int(best_thr)


def connected_components(mask: np.ndarray) -> Tuple[np.ndarray, int]:
    """4 邻域连通域标记（纯 NumPy + 栈式洪水填充，无需 scipy）。"""
    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    next_label = 0
    flat_mask = mask.ravel()
    labeled_flat = labels.ravel()
    for start in np.nonzero(flat_mask)[0]:
        if labeled_flat[start] != 0:
            continue
        next_label += 1
        stack = [int(start)]
        labeled_flat[start] = next_label
        while stack:
            idx = stack.pop()
            row, col = divmod(idx, width)
            if row > 0:
                nxt = idx - width
                if flat_mask[nxt] and labeled_flat[nxt] == 0:
                    labeled_flat[nxt] = next_label
                    stack.append(nxt)
            if row + 1 < height:
                nxt = idx + width
                if flat_mask[nxt] and labeled_flat[nxt] == 0:
                    labeled_flat[nxt] = next_label
                    stack.append(nxt)
            if col > 0:
                nxt = idx - 1
                if flat_mask[nxt] and labeled_flat[nxt] == 0:
                    labeled_flat[nxt] = next_label
                    stack.append(nxt)
            if col + 1 < width:
                nxt = idx + 1
                if flat_mask[nxt] and labeled_flat[nxt] == 0:
                    labeled_flat[nxt] = next_label
                    stack.append(nxt)
    return labels, next_label


@dataclass
class Detection:
    label: int
    area_px: int
    centroid: Tuple[float, float]
    diameter_px: float
    bbox: Tuple[int, int, int, int]
    contour: np.ndarray


def segment_particles(final_image: np.ndarray, ecfg: Dict[str, Any]) -> Tuple[List[Detection], np.ndarray, int]:
    """在最终校正图上分割颗粒，返回检测列表、二值掩膜与 Otsu 阈值。"""
    image_u8 = to_uint8(final_image)
    thr = otsu_threshold(image_u8)
    mask = image_u8 > thr
    mask_img = Image.fromarray(mask.astype(np.uint8) * 255, mode="L")
    for _ in range(int(ecfg.get("morph_close_iter", 1))):
        mask_img = mask_img.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    mask = np.asarray(mask_img) > 127

    labels, n_components = connected_components(mask)
    min_area = int(ecfg.get("min_component_area_px2", 90))
    max_area = int(ecfg.get("max_component_area_px2", 6000))
    min_extent = float(ecfg.get("min_extent", 0.35))
    detections: List[Detection] = []
    for label_id in range(1, n_components + 1):
        ys, xs = np.nonzero(labels == label_id)
        area = int(xs.size)
        if area < min_area or area > max_area:
            continue
        cx = float(xs.mean())
        cy = float(ys.mean())
        diameter = 2.0 * np.sqrt(area / np.pi)
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        bbox_area = max(1, (x1 - x0) * (y1 - y0))
        if area / bbox_area < min_extent:
            continue
        contour = _component_contour(labels == label_id)
        detections.append(Detection(label_id, area, (cx, cy), float(diameter),
                                    (x0, y0, x1, y1), contour))
    return detections, mask, thr


def _component_contour(component_mask: np.ndarray) -> np.ndarray:
    """提取连通域外边界点并按绕质心极角排序（用于叠加显示）。"""
    padded = np.pad(component_mask, 1, mode="constant", constant_values=False)
    boundary = component_mask & (
        ~padded[:-2, 1:-1] | ~padded[2:, 1:-1] | ~padded[1:-1, :-2] | ~padded[1:-1, 2:])
    ys, xs = np.nonzero(boundary)
    if len(xs) > 220:
        step = len(xs) // 220 + 1
        xs, ys = xs[::step], ys[::step]
    points = np.stack([xs.astype(np.float64), ys.astype(np.float64)], axis=1)
    center = points.mean(axis=0)
    angles = np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
    order = np.argsort(angles)
    return points[order]


def match_particles(truth_particles: List[Dict[str, Any]],
                    detections: List[Detection]) -> Dict[str, Dict[str, Any]]:
    """按质心最近邻 + 半径容差把检测与真值颗粒匹配。"""
    pairs = []
    for truth in truth_particles:
        tx, ty = truth["centroid"]
        t_r = float(truth["diameter_px"]) * 0.5
        for det in detections:
            dx, dy = det.centroid
            dist = float(np.hypot(dx - tx, dy - ty))
            tol = max(t_r, det.diameter_px * 0.5) + 8.0
            if dist <= tol:
                pairs.append((dist, truth["id"], det.label))
    pairs.sort(key=lambda item: item[0])
    matched: Dict[str, Dict[str, Any]] = {}
    used_dets = set()
    for dist, truth_id, label in pairs:
        if truth_id in matched or label in used_dets:
            continue
        det = next(d for d in detections if d.label == label)
        matched[truth_id] = {"detection": det, "distance_px": dist}
        used_dets.add(label)
    return matched


@dataclass
class ParticleEdgeMeasure:
    particle_id: str
    region: str = "C"
    centroid: Tuple[float, float] = (0.0, 0.0)
    d_truth: float = 0.0
    d_detected: Optional[float] = None
    d_bias: Optional[float] = None
    d_rel_bias: Optional[float] = None
    matched: bool = False
    raw_stats: Dict[str, float] = field(default_factory=dict)
    mid_stats: Dict[str, float] = field(default_factory=dict)
    final_stats: Dict[str, float] = field(default_factory=dict)
    contour_sample_points: int = 0


def evaluate_frame_edges(raw_u8: np.ndarray, mid_u8: np.ndarray, final_u8: np.ndarray,
                          contours_doc: Dict[str, Any], ecfg: Dict[str, Any],
                          detections: List[Detection],
                          matches: Dict[str, Dict[str, Any]]) -> Tuple[List[ParticleEdgeMeasure], Dict[str, Dict[str, float]]]:
    """对每颗真值颗粒计算三级图像（raw/mid/final）的法向残差与直径偏差。"""
    radius = float(ecfg.get("normal_search_radius_px", 6.0))
    step = float(ecfg.get("normal_sample_step_px", 0.5))
    sigma = float(ecfg.get("blur_sigma", 1.1))
    peak_min = float(ecfg.get("edge_peak_strength_min", 0.0))
    grad_raw = sobel_magnitude(raw_u8, sigma)
    grad_mid = sobel_magnitude(mid_u8, sigma)
    grad_final = sobel_magnitude(final_u8, sigma)

    measures: List[ParticleEdgeMeasure] = []
    pooled_abs: Dict[str, List[np.ndarray]] = {"raw": [], "mid": [], "final": []}
    pooled_signed: Dict[str, List[np.ndarray]] = {"raw": [], "mid": [], "final": []}
    pooled_weak: Dict[str, int] = {"raw": 0, "mid": 0, "final": 0}
    for particle in contours_doc.get("particles", []):
        contour = np.asarray(particle["contour"], dtype=np.float64)
        centroid = particle["centroid"]
        signed_raw, abs_raw, weak_raw = normal_edge_residual(
            contour, centroid, grad_raw, radius, step, peak_min)
        signed_mid, abs_mid, weak_mid = normal_edge_residual(
            contour, centroid, grad_mid, radius, step, peak_min)
        signed_fin, abs_fin, weak_fin = normal_edge_residual(
            contour, centroid, grad_final, radius, step, peak_min)
        pooled_abs["raw"].append(abs_raw)
        pooled_abs["mid"].append(abs_mid)
        pooled_abs["final"].append(abs_fin)
        pooled_signed["raw"].append(signed_raw)
        pooled_signed["mid"].append(signed_mid)
        pooled_signed["final"].append(signed_fin)
        pooled_weak["raw"] += int(weak_raw.sum())
        pooled_weak["mid"] += int(weak_mid.sum())
        pooled_weak["final"] += int(weak_fin.sum())

        measure = ParticleEdgeMeasure(
            particle_id=particle["id"],
            centroid=(float(centroid[0]), float(centroid[1])),
            d_truth=float(particle["diameter_px"]),
            raw_stats=residual_stats(abs_raw, signed_raw) | {"weak_count": int(weak_raw.sum())},
            mid_stats=residual_stats(abs_mid, signed_mid) | {"weak_count": int(weak_mid.sum())},
            final_stats=residual_stats(abs_fin, signed_fin) | {"weak_count": int(weak_fin.sum())},
            contour_sample_points=int(contour.shape[0]),
        )
        if particle["id"] in matches:
            det = matches[particle["id"]]["detection"]
            measure.matched = True
            measure.d_detected = round(det.diameter_px, 3)
            measure.d_bias = round(det.diameter_px - float(particle["diameter_px"]), 3)
            measure.d_rel_bias = round(
                (det.diameter_px - float(particle["diameter_px"])) / float(particle["diameter_px"]), 4)
        measures.append(measure)

    frame_stats: Dict[str, Dict[str, float]] = {}
    for stage in ("raw", "mid", "final"):
        if pooled_abs[stage]:
            abs_all = np.concatenate(pooled_abs[stage])
            signed_all = np.concatenate(pooled_signed[stage])
            particle_rms = np.array([
                np.sqrt(np.mean(s ** 2)) for s in pooled_signed[stage]])
            frame_stats[stage] = {
                "mean": float(np.mean(abs_all)),
                "rms": float(np.sqrt(np.mean(signed_all ** 2))),
                "p95": float(np.percentile(abs_all, 95)),
                "max": float(np.max(abs_all)),
                "mean_particle_rms": float(np.mean(particle_rms)),
                "weak_points": int(pooled_weak[stage]),
                "total_points": int(signed_all.size),
            }
    return measures, frame_stats
