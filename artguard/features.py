"""Harris 角点、归一化补丁描述子、跨视角匹配与基础矩阵几何核验。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .imgutil import gaussian_blur


@dataclass
class FeatureSet:
    points: np.ndarray   # (N,2) x,y
    responses: np.ndarray
    descriptors: np.ndarray  # (N,D)


def _sobel(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    g = gray
    kx = np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], dtype=np.float32)
    ky = kx.T
    gx = _convolve3(g, kx)
    gy = _convolve3(g, ky)
    return gx, gy


def _convolve3(img: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    padded = np.pad(img, 1, mode="reflect")
    out = np.zeros_like(img)
    for dy in range(3):
        for dx in range(3):
            out += kernel[dy, dx] * padded[dy : dy + img.shape[0], dx : dx + img.shape[1]]
    return out


def harris_corners(
    gray: np.ndarray,
    max_points: int = 360,
    min_distance: int = 9,
    quality: float = 0.012,
) -> np.ndarray:
    """返回角点坐标 ``(N,2)``（x,y），按响应强度贪心非极大抑制。"""
    blurred = gaussian_blur(gray, radius=1.0)
    gx, gy = _sobel(blurred)
    sigma = 1.6
    ixx = gaussian_blur(gx * gx, sigma)
    iyy = gaussian_blur(gy * gy, sigma)
    ixy = gaussian_blur(gx * gy, sigma)
    k = 0.04
    det = ixx * iyy - ixy * ixy
    trace = ixx + iyy
    response = det - k * trace * trace

    resp = response.copy()
    resp[resp < 0] = 0
    threshold = max(quality * float(resp.max()), 1e-6)
    candidates = np.argwhere(resp >= threshold)  # (y,x)
    if len(candidates) == 0:
        return np.zeros((0, 2), dtype=np.float64)
    scores = resp[candidates[:, 0], candidates[:, 1]]
    order = np.argsort(-scores)
    candidates = candidates[order]

    # 3x3 局部极大
    h, w = resp.shape
    local_max = np.ones_like(resp, dtype=bool)
    padded = np.pad(resp, 1, mode="constant", constant_values=-np.inf)
    for dy in range(3):
        for dx in range(3):
            if dy == 1 and dx == 1:
                continue
            local_max &= resp >= padded[dy : dy + h, dx : dx + w]

    selected: list[tuple[float, float]] = []
    min_d2 = float(min_distance * min_distance)
    for y, x in candidates:
        if not local_max[y, x]:
            continue
        if all((x - sx) ** 2 + (y - sy) ** 2 >= min_d2 for sx, sy in selected):
            selected.append((float(x), float(y)))
            if len(selected) >= max_points:
                break
    return np.array(selected, dtype=np.float64).reshape(-1, 2)


def describe_patches(gray: np.ndarray, points: np.ndarray, half: int = 8) -> np.ndarray:
    """以关键点为中心取 17x17 补丁，归一化后展平为描述子。"""
    h, w = gray.shape
    descs = []
    for x, y in points:
        xi, yi = int(round(x)), int(round(y))
        if yi - half < 0 or yi + half + 1 > h or xi - half < 0 or xi + half + 1 > w:
            descs.append(np.zeros((2 * half + 1) ** 2, dtype=np.float32))
            continue
        patch = gray[yi - half : yi + half + 1, xi - half : xi + half + 1].astype(np.float32)
        patch = (patch - patch.mean()) / (patch.std() + 1e-6)
        descs.append(patch.ravel())
    return np.array(descs, dtype=np.float32)


def extract_features(rgb: np.ndarray, max_points: int = 360) -> FeatureSet:
    gray = rgb.astype(np.float32) / 255.0 * 255.0
    gray = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]).astype(np.float32)
    pts = harris_corners(gray, max_points=max_points)
    descs = describe_patches(gray, pts) if len(pts) else np.zeros((0, 289), np.float32)
    responses = np.zeros(len(pts), dtype=np.float32)
    return FeatureSet(points=pts, responses=responses, descriptors=descs)


def match_descriptors(
    desc_a: np.ndarray,
    desc_b: np.ndarray,
    ratio: float = 0.80,
    cross_check: bool = True,
) -> np.ndarray:
    """Lowe 比率 + 可选交叉验证，返回匹配索引 ``(M,2)`` = (a_idx, b_idx)。"""
    if len(desc_a) == 0 or len(desc_b) == 0:
        return np.zeros((0, 2), dtype=np.int64)
    # 分块计算距离，避免大矩阵
    dists = np.empty((len(desc_a), len(desc_b)), dtype=np.float32)
    block = 128
    for i0 in range(0, len(desc_a), block):
        da = desc_a[i0 : i0 + block]
        d = ((da[:, None, :] - desc_b[None, :, :]) ** 2).sum(axis=2)
        dists[i0 : i0 + len(da)] = d

    matches = []
    for ia in range(len(desc_a)):
        order = np.argsort(dists[ia])
        if len(order) < 2:
            continue
        best, second = order[0], order[1]
        if dists[ia, best] > ratio * dists[ia, second]:
            continue
        if cross_check:
            back = int(np.argmin(dists[:, best]))
            if back != ia:
                continue
        matches.append((ia, int(best)))
    return np.array(matches, dtype=np.int64).reshape(-1, 2)


def _normalize_points(pts_uv: np.ndarray, K: np.ndarray) -> np.ndarray:
    Kinv = np.linalg.inv(K)
    homog = np.concatenate([pts_uv, np.ones((len(pts_uv), 1))], axis=1)
    return (Kinv @ homog.T).T  # (N,3)，z=1


def _eight_point_E(p1: np.ndarray, p2: np.ndarray) -> np.ndarray:
    rows = []
    for (x1, y1, _), (x2, y2, _) in zip(p1, p2):
        rows.append([x2 * x1, x2 * y1, x2, y2 * x1, y2 * y1, y2, x1, y1, 1.0])
    A = np.array(rows)
    _, _, vt = np.linalg.svd(A)
    E = vt[-1].reshape(3, 3)
    U, S, Vt = np.linalg.svd(E)
    E = U @ np.diag([1.0, 1.0, 0.0]) @ Vt
    return E


def essential_ransac_inliers(
    uv_a: np.ndarray,
    uv_b: np.ndarray,
    K_a: np.ndarray,
    K_b: np.ndarray,
    seed: int = 0,
    iterations: int = 240,
    thresh_px: float = 2.5,
) -> tuple[np.ndarray, int]:
    """对跨视角匹配做本质矩阵 RANSAC 几何核验，返回 ``(inlier_mask, inlier_count)``。"""
    n = len(uv_a)
    if n < 8:
        return np.zeros(n, dtype=bool), 0
    p1 = _normalize_points(uv_a, K_a)
    p2 = _normalize_points(uv_b, K_b)
    focal = 0.5 * (K_a[0, 0] + K_b[0, 0])
    thresh_n = thresh_px / max(focal, 1.0)
    rng = np.random.default_rng(seed)
    best_mask = np.zeros(n, dtype=bool)
    best_count = 0
    all_idx = np.arange(n)
    for _ in range(iterations):
        sample = rng.choice(all_idx, size=8, replace=False)
        try:
            E = _eight_point_E(p1[sample], p2[sample])
        except np.linalg.LinAlgError:
            continue
        lines = (E @ p1.T).T  # (N,3) 对 p2 的极线
        denom = np.sqrt(np.maximum(lines[:, 0] ** 2 + lines[:, 1] ** 2, 1e-12))
        dist = np.abs(np.sum(p2 * lines, axis=1)) / denom
        mask = dist < thresh_n
        count = int(mask.sum())
        if count > best_count:
            best_count = count
            best_mask = mask
    return best_mask, best_count
