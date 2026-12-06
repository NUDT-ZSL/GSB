"""纯 NumPy/Pillow 实现的显微图像算子：灰度/光照、阈值、连通域、
距离变换 + 标记分水岭切分、形状特征、模糊度量与视野相似度。"""

from __future__ import annotations

import heapq
import math
from typing import Iterable, Sequence

import numpy as np
from PIL import Image, ImageFilter


# ---------------------------------------------------------------- 图像基础

def pil_to_gray(img: Image.Image) -> np.ndarray:
    """把 PIL 图像转为 float64 灰度数组（0..255 量级）。"""
    if img.mode in ("L", "RGB", "RGBA", "P"):
        gray = img.convert("L")
        return np.asarray(gray, dtype=np.float64)
    if img.mode in ("I;16", "I;16B", "I;16L"):
        arr = np.asarray(img, dtype=np.uint16).astype(np.float64)
        return arr / 257.0  # 16bit -> 0..255 量级
    arr = np.asarray(img, dtype=np.float64)
    if arr.ndim == 3:
        arr = arr[..., :3].mean(axis=2)
    return arr


def bit_depth_of(img: Image.Image) -> int:
    if img.mode == "L":
        return 8
    if img.mode in ("I;16", "I;16B", "I;16L"):
        return 16
    if img.mode == "I":
        return 32
    if img.mode in ("RGB", "RGBA"):
        return 8
    return 8


def gaussian_blur_float(gray: np.ndarray, sigma: float) -> np.ndarray:
    u8 = np.clip(gray, 0, 255).astype(np.uint8)
    blurred = Image.fromarray(u8, mode="L").filter(
        ImageFilter.GaussianBlur(radius=max(0.1, float(sigma)))
    )
    return np.asarray(blurred, dtype=np.float64)


def median_denoise_u8(gray: np.ndarray, size: int = 3) -> np.ndarray:
    u8 = np.clip(gray, 0, 255).astype(np.uint8)
    out = Image.fromarray(u8, mode="L").filter(ImageFilter.MedianFilter(size=size))
    return np.asarray(out, dtype=np.uint8)


def gaussian_blur_array(arr: np.ndarray, sigma: float) -> np.ndarray:
    """可分离一维高斯平滑（反射填充），用于距离图峰抑制等浮点数组。"""
    if sigma is None or sigma <= 0:
        return arr.astype(np.float64, copy=False)
    radius = max(1, int(round(3.0 * sigma)))
    axis = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(axis * axis) / (2.0 * sigma * sigma))
    kernel /= kernel.sum()
    padded = np.pad(arr.astype(np.float64), radius, mode="reflect")
    smoothed = np.apply_along_axis(lambda line: np.convolve(line, kernel, mode="same"), 1, padded)
    smoothed = np.apply_along_axis(lambda line: np.convolve(line, kernel, mode="same"), 0, smoothed)
    return smoothed[radius:radius + arr.shape[0], radius:radius + arr.shape[1]]


def hu_moments(mask: np.ndarray) -> list[float] | None:
    """计算 7 个 Hu 不变矩的带符号对数向量（旋转/缩放/平移不变）。"""
    ys, xs = np.nonzero(mask)
    if len(xs) < 12:
        return None
    x = xs.astype(np.float64)
    y = ys.astype(np.float64)
    m00 = float(len(x))
    dx = x - x.mean()
    dy = y - y.mean()

    def central(p: int, q: int) -> float:
        return float((dx ** p * dy ** q).sum())

    mu20, mu02, mu11 = central(2, 0), central(0, 2), central(1, 1)
    mu30, mu03 = central(3, 0), central(0, 3)
    mu21, mu12 = central(2, 1), central(1, 2)

    def norm(mu: float, p: int, q: int) -> float:
        return mu / (m00 ** (1.0 + (p + q) / 2.0))

    e20 = norm(mu20, 2, 0)
    e02 = norm(mu02, 2, 0)
    e11 = norm(mu11, 2, 0)
    e30 = norm(mu30, 3, 0)
    e03 = norm(mu03, 3, 0)
    e21 = norm(mu21, 3, 0)
    e12 = norm(mu12, 3, 0)

    h1 = e20 + e02
    h2 = (e20 - e02) ** 2 + 4.0 * e11**2
    h3 = (e30 - 3.0 * e12) ** 2 + (3.0 * e21 - e03) ** 2
    h4 = (e30 + e12) ** 2 + (e21 + e03) ** 2
    h5 = ((e30 - 3.0 * e12) * (e30 + e12)
          * ((e30 + e12) ** 2 - 3.0 * (e21 + e03) ** 2)
          - (3.0 * e21 - e03) * (e21 + e03)
          * (3.0 * (e30 + e12) ** 2 - (e21 + e03) ** 2))
    h6 = ((e20 - e02) * ((e30 + e12) ** 2 - (e21 + e03) ** 2)
          + 4.0 * e11 * (e30 + e12) * (e21 + e03))
    h7 = ((3.0 * e21 - e03) * (e21 + e03)
          * (3.0 * (e30 + e12) ** 2 - (e30 + e12) ** 2)
          - (e30 - 3.0 * e12) * (e30 + e12)
          * (3.0 * (e21 + e03) ** 2 - (e30 + e12) ** 2))
    values = [h1, h2, h3, h4, h5, h6, h7]
    return [math.copysign(math.log10(abs(value) + 1e-30), value) for value in values]


def otsu_threshold(gray: np.ndarray) -> float:
    u8 = np.clip(gray, 0, 255).astype(np.uint8)
    hist = np.bincount(u8.ravel(), minlength=256).astype(np.float64)
    total = hist.sum()
    if total == 0:
        return 127.0
    prob = hist / total
    centers = np.arange(256, dtype=np.float64)
    weight_bg = np.cumsum(prob)
    mean_bg = np.cumsum(prob * centers)
    mean_total = mean_bg[-1]
    valid = weight_bg < 1.0
    weight_fg = 1.0 - weight_bg
    mean_fg = np.where(weight_fg > 0, (mean_total - mean_bg) / np.maximum(weight_fg, 1e-12), 0.0)
    mean_bg_safe = np.where(weight_bg > 0, mean_bg / np.maximum(weight_bg, 1e-12), 0.0)
    between = weight_bg * weight_fg * (mean_bg_safe - mean_fg) ** 2
    between[~valid] = -1.0
    return float(np.argmax(between))


def close_mask(mask: np.ndarray, size: int = 3) -> np.ndarray:
    u8 = (mask.astype(np.uint8) * 255)
    img = Image.fromarray(u8, mode="L")
    img = img.filter(ImageFilter.MaxFilter(size=size)).filter(ImageFilter.MinFilter(size=size))
    return np.asarray(img, dtype=np.uint8) > 127


# ---------------------------------------------------------------- 连通域

def label_components(mask: np.ndarray, connectivity: int = 8) -> tuple[np.ndarray, int]:
    """迭代泛洪标记连通域，返回与输入同形的 int32 标签图（0 为背景）与数量。"""
    height, width = mask.shape
    stride = width + 2
    padded = np.zeros((height + 2, width + 2), dtype=bool)
    padded[1:-1, 1:-1] = mask
    flat = padded.ravel()
    labels_flat = np.zeros(flat.shape, dtype=np.int32)
    if connectivity == 8:
        offsets = (
            -stride - 1, -stride, -stride + 1,
            -1, 1,
            stride - 1, stride, stride + 1,
        )
    else:
        offsets = (-stride, -1, 1, stride)
    foreground = np.flatnonzero(flat)
    component_count = 0
    for start in foreground:
        if labels_flat[start] != 0:
            continue
        component_count += 1
        labels_flat[start] = component_count
        stack = [int(start)]
        while stack:
            index = stack.pop()
            for offset in offsets:
                neighbor = index + offset
                if flat[neighbor] and labels_flat[neighbor] == 0:
                    labels_flat[neighbor] = component_count
                    stack.append(neighbor)
    labels_padded = labels_flat.reshape(height + 2, width + 2)
    return labels_padded[1:-1, 1:-1].copy(), component_count


# ---------------------------------------------------------------- 距离变换 / 分水岭

def chamfer_distance(mask: np.ndarray) -> np.ndarray:
    """3-4 Chamfer 距离变换（结果除以 3，近似像素欧氏距离），背景为 0。"""
    height, width = mask.shape
    dist = np.zeros((height, width), dtype=np.float64)
    dist[mask] = 1.0e5
    for y in range(height):
        row = dist[y]
        mask_row = mask[y]
        for x in range(width):
            if not mask_row[x]:
                continue
            best = row[x]
            if y > 0:
                best = min(best, dist[y - 1, x] + 3.0)
                if x > 0:
                    best = min(best, dist[y - 1, x - 1] + 4.0)
                if x + 1 < width:
                    best = min(best, dist[y - 1, x + 1] + 4.0)
            if x > 0:
                best = min(best, row[x - 1] + 3.0)
            row[x] = best
    for y in range(height - 1, -1, -1):
        row = dist[y]
        mask_row = mask[y]
        for x in range(width - 1, -1, -1):
            if not mask_row[x]:
                continue
            best = row[x]
            if y + 1 < height:
                best = min(best, dist[y + 1, x] + 3.0)
                if x > 0:
                    best = min(best, dist[y + 1, x - 1] + 4.0)
                if x + 1 < width:
                    best = min(best, dist[y + 1, x + 1] + 4.0)
            if x + 1 < width:
                best = min(best, row[x + 1] + 3.0)
            row[x] = best
    return dist / 3.0


def find_distance_peaks(
    dist: np.ndarray,
    min_peak_distance: float,
    min_separation: float,
) -> list[tuple[int, int, float]]:
    """距离图局部高峰 + 最小间距非极大值抑制，返回 (y, x, peak_distance)。"""
    candidates = np.argwhere(dist >= min_peak_distance)
    if candidates.size == 0:
        return []
    candidates = sorted(
        ((int(y), int(x), float(dist[y, x])) for y, x in candidates),
        key=lambda item: item[2],
        reverse=True,
    )
    peaks: list[tuple[int, int, float]] = []
    min_sep_sq = min_separation * min_separation
    for y, x, value in candidates:
        if all((y - py) ** 2 + (x - px) ** 2 >= min_sep_sq for py, px, _ in peaks):
            peaks.append((y, x, value))
    return peaks

def select_diverse_peaks(
    peaks: list[tuple[int, int, float]],
    max_markers: int,
) -> list[tuple[int, int, float]]:
    """从按强度排序的峰中选至多 max_markers 个空间分散的标记：
    首选取最强峰，其后优先选择与已选标记最小间距最大的峰，
    避免把同一个体的头叶/附肢峰误当成独立个体。"""
    if len(peaks) <= max_markers:
        return list(peaks)
    selected = [peaks[0]]
    remaining = list(peaks[1:])
    while len(selected) < max_markers and remaining:
        def separation(candidate: tuple[int, int, float]) -> float:
            py, px, _ = candidate
            return min((py - sy) ** 2 + (px - sx) ** 2 for sy, sx, _ in selected)
        next_peak = max(remaining, key=lambda peak: (separation(peak), peak[2]))
        selected.append(next_peak)
        remaining.remove(next_peak)
    return selected


def watershed_basins(
    mask: np.ndarray,
    dist: np.ndarray,
    peaks: list[tuple[int, int, float]],
) -> np.ndarray:
    """以距离峰为标记、以 -dist 为地形的标记控制分水岭泛洪。
    返回盆地标签图（0 为非该连通域像素，标签从 1 开始）。"""
    height, width = mask.shape
    basin = np.zeros((height, width), dtype=np.int32)
    heap: list[tuple[float, int, int, int]] = []
    counter = 0
    for label, (py, px, _) in enumerate(peaks, start=1):
        basin[py, px] = label
        heapq.heappush(heap, (-float(dist[py, px]), counter, py * width + px))
        counter += 1
    neighbors = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))
    while heap:
        _, _, flat_index = heapq.heappop(heap)
        y, x = divmod(flat_index, width)
        label = basin[y, x]
        for dy, dx in neighbors:
            ny, nx = y + dy, x + dx
            if not (0 <= ny < height and 0 <= nx < width):
                continue
            if not mask[ny, nx] or basin[ny, nx] != 0:
                continue
            basin[ny, nx] = label
            heapq.heappush(heap, (-float(dist[ny, nx]), counter, ny * width + nx))
            counter += 1
    return basin


# ---------------------------------------------------------------- 形状特征

def erode_mask(mask: np.ndarray) -> np.ndarray:
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    core = (
        padded[1:-1, 1:-1]
        & padded[:-2, 1:-1]
        & padded[2:, 1:-1]
        & padded[1:-1, :-2]
        & padded[1:-1, 2:]
    )
    return core


def polygon_area(points: Iterable[tuple[float, float]]) -> float:
    pts = list(points)
    if len(pts) < 3:
        return 0.0
    area = 0.0
    for i, (x1, y1) in enumerate(pts):
        x2, y2 = pts[(i + 1) % len(pts)]
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def convex_hull_area(points: np.ndarray) -> float:
    coords = sorted({(int(x), int(y)) for x, y in points})
    if len(coords) <= 2:
        return 0.0

    def cross(o: tuple[int, int], a: tuple[int, int], b: tuple[int, int]) -> int:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[int, int]] = []
    for point in coords:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper: list[tuple[int, int]] = []
    for point in reversed(coords):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    hull = lower[:-1] + upper[:-1]
    return polygon_area(hull)


def shape_features(
    mask: np.ndarray,
    corrected_gray: np.ndarray | None = None,
    background_level: float | None = None,
) -> dict:
    """由候选掩膜计算几何/形态特征；corrected_gray 用于对比度证据。
    对比度参考应传整图背景亮度（高分位），避免小裁剪窗被候选自身主导。"""
    ys, xs = np.nonzero(mask)
    area = int(len(ys))
    if area == 0:
        return {}
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    box_w, box_h = x1 - x0, y1 - y0
    aspect = max(box_w, box_h) / max(1, min(box_w, box_h))
    extent = area / float(box_w * box_h)

    perimeter = 0
    height, width = mask.shape
    for y, x in zip(ys.tolist(), xs.tolist()):
        if (
            y == 0 or x == 0 or y == height - 1 or x == width - 1
            or not mask[y - 1, x]
            or not mask[y + 1, x]
            or not mask[y, x - 1]
            or not mask[y, x + 1]
        ):
            perimeter += 1
    circularity = 4.0 * math.pi * area / (perimeter * perimeter) if perimeter > 0 else 0.0
    core = erode_mask(mask)
    thin_ratio = (area - int(core.sum())) / float(area)
    hull_area = convex_hull_area(np.column_stack([xs, ys]))
    solidity = area / hull_area if hull_area > 0 else 1.0

    coords = np.column_stack([xs.astype(np.float64), ys.astype(np.float64)])
    centered = coords - coords.mean(axis=0)
    covariance = np.cov(centered.T) if area > 1 else np.eye(2)
    trace = float(covariance[0, 0] + covariance[1, 1])
    discriminant = math.sqrt(
        max(0.0, (covariance[0, 0] - covariance[1, 1]) ** 2
            + 4.0 * covariance[0, 1] ** 2)
    )
    eig_max = (trace + discriminant) * 0.5
    eig_min = max(1e-6, (trace - discriminant) * 0.5)
    elongation = math.sqrt(max(1.0, eig_max / eig_min))

    contrast = 0.0
    if corrected_gray is not None:
        inside = float(corrected_gray[y0:y1, x0:x1][mask[y0:y1, x0:x1]].mean())
        reference = background_level if background_level is not None else float(np.median(corrected_gray))
        contrast = float(reference - inside)

    return {
        "area_px": area,
        "bbox": [x0, y0, x1, y1],
        "centroid": [float(xs.mean()), float(ys.mean())],
        "box_w_px": box_w,
        "box_h_px": box_h,
        "aspect": float(aspect),
        "extent": float(extent),
        "perimeter_px": int(perimeter),
        "circularity": float(min(1.5, circularity)),
        "thin_ratio": float(thin_ratio),
        "solidity": float(min(1.0, solidity)),
        "elongation": float(elongation),
        "contrast": contrast,
        "hu": hu_moments(mask),
    }


# ---------------------------------------------------------------- 栅格质量指标

def laplacian_variance(block_u8: np.ndarray) -> float:
    if block_u8.shape[0] < 3 or block_u8.shape[1] < 3:
        return 0.0
    f = block_u8.astype(np.float64)
    lap = (
        f[:-2, 1:-1] + f[2:, 1:-1] + f[1:-1, :-2] + f[1:-1, 2:]
        - 4.0 * f[1:-1, 1:-1]
    )
    return float(lap.var())


def sobel_energy(block_u8: np.ndarray) -> float:
    if block_u8.shape[0] < 3 or block_u8.shape[1] < 3:
        return 0.0
    f = block_u8.astype(np.float64)
    gx = (
        -f[:-2, :-2] - 2.0 * f[1:-1, :-2] - f[2:, :-2]
        + f[:-2, 2:] + 2.0 * f[1:-1, 2:] + f[2:, 2:]
    )
    gy = (
        -f[:-2, :-2] - 2.0 * f[:-2, 1:-1] - f[:-2, 2:]
        + f[2:, :-2] + 2.0 * f[2:, 1:-1] + f[2:, 2:]
    )
    return float(np.mean(gx * gx + gy * gy))


def block_edge_metrics(block_u8: np.ndarray, blur_sigma: float = 1.2) -> dict:
    """块级清晰度度量：轻度去噪后的拉普拉斯方差（越小越模糊）
    与 Sobel 梯度幅值 P90（区分真实结构与噪声底）。"""
    if block_u8.shape[0] < 5 or block_u8.shape[1] < 5:
        return {"laplacian_var": 0.0, "gradient_p90": 0.0, "sobel_energy": 0.0}
    f = block_u8.astype(np.float64)
    denoised = gaussian_blur_array(f, blur_sigma)
    lap = (
        denoised[:-2, 1:-1] + denoised[2:, 1:-1]
        + denoised[1:-1, :-2] + denoised[1:-1, 2:]
        - 4.0 * denoised[1:-1, 1:-1]
    )
    gx = (
        -f[:-2, :-2] - 2.0 * f[1:-1, :-2] - f[2:, :-2]
        + f[:-2, 2:] + 2.0 * f[1:-1, 2:] + f[2:, 2:]
    )
    gy = (
        -f[:-2, :-2] - 2.0 * f[:-2, 1:-1] - f[:-2, 2:]
        + f[2:, :-2] + 2.0 * f[2:, 1:-1] + f[2:, 2:]
    )
    magnitude = np.sqrt(gx * gx + gy * gy)
    return {
        "laplacian_var": float(lap.var()),
        "gradient_p90": float(np.percentile(magnitude, 90)),
        "sobel_energy": float(np.mean(gx * gx + gy * gy)),
    }


# ---------------------------------------------------------------- 视野相似度 / 框匹配

def iou(box_a: Sequence[float], box_b: Sequence[float]) -> float:
    ax0, ay0, ax1, ay1 = box_a
    bx0, by0, bx1, by1 = box_b
    inter_w = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    inter_h = max(0.0, min(ay1, by1) - max(ay0, by0))
    intersection = inter_w * inter_h
    area_a = max(0.0, ax1 - ax0) * max(0.0, ay1 - ay0)
    area_b = max(0.0, bx1 - bx0) * max(0.0, by1 - by0)
    union = area_a + area_b - intersection
    return intersection / union if union > 0 else 0.0

def greedy_box_matches(
    boxes_a: list[list[float]],
    boxes_b: list[list[float]],
    iou_min: float,
) -> list[tuple[int, int, float]]:
    pairs: list[tuple[float, int, int]] = []
    for i, box_a in enumerate(boxes_a):
        for j, box_b in enumerate(boxes_b):
            value = iou(box_a, box_b)
            if value >= iou_min:
                pairs.append((value, i, j))
    pairs.sort(reverse=True, key=lambda item: item[0])
    used_a: set[int] = set()
    used_b: set[int] = set()
    matches: list[tuple[int, int, float]] = []
    for value, i, j in pairs:
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        matches.append((i, j, value))
    return matches


def image_similarity(gray_a: np.ndarray, gray_b: np.ndarray, downscale_width: int = 160) -> dict:
    """内容相似度：降采样后归一化互相关(NCC) + 平均绝对差派生相似度。"""
    target_h = max(1, round(gray_a.shape[0] * downscale_width / gray_a.shape[1]))
    img_a = Image.fromarray(np.clip(gray_a, 0, 255).astype(np.uint8), mode="L").resize(
        (downscale_width, target_h), Image.Resampling.BILINEAR
    )
    img_b = Image.fromarray(np.clip(gray_b, 0, 255).astype(np.uint8), mode="L").resize(
        (downscale_width, target_h), Image.Resampling.BILINEAR
    )
    a = np.asarray(img_a, dtype=np.float64)
    b = np.asarray(img_b, dtype=np.float64)
    a_centered = a - a.mean()
    b_centered = b - b.mean()
    denom = math.sqrt(float((a_centered**2).sum() * (b_centered**2).sum()))
    ncc = float((a_centered * b_centered).sum() / denom) if denom > 1e-9 else 0.0
    mad = float(np.abs(a - b).mean())
    mad_similarity = max(0.0, min(1.0, 1.0 - mad / 128.0))
    content_sim = 0.6 * max(0.0, ncc) + 0.4 * mad_similarity
    return {"ncc": ncc, "mad": mad, "content_sim": float(content_sim)}
