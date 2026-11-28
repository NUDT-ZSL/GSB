"""压缩失真度量：边缘法向偏差、分区 PSNR / SSIM。

边缘偏差严格从解码图独立重新提取边缘折线，再与压缩前真值折线比对，
绝不复用编码前位置。
"""

from __future__ import annotations

import numpy as np

from .geometry import polyline_normals


def to_gray(image: np.ndarray) -> np.ndarray:
    rgb = image.astype(np.float64)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def mse(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2))


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    value = mse(a, b)
    return float("inf") if value == 0.0 else 10.0 * np.log10(255.0**2 / value)


def _integral_images(x: np.ndarray, y: np.ndarray):
    def ii(arr):
        return np.pad(arr.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)))
    return ii(x), ii(y), ii(x * x), ii(y * y), ii(x * y)


def windowed_ssim(a: np.ndarray, b: np.ndarray, win: int = 7) -> np.ndarray:
    """经典均匀窗 SSIM 场（高斯常数 C1/C2），仅依赖 numpy。"""
    x, y = to_gray(a), to_gray(b)
    ix, iy, ix2, iy2, ixy = _integral_images(x, y)
    rows, cols = x.shape
    half = win // 2
    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    rr = np.arange(rows)[:, None]
    cc = np.arange(cols)[None, :]
    r0 = np.maximum(rr - half, 0)
    r1 = np.minimum(rr + half + 1, rows)
    c0 = np.maximum(cc - half, 0)
    c1w = np.minimum(cc + half + 1, cols)
    n = ((r1 - r0) * (c1w - c0)).astype(np.float64)

    def box(img):
        return img[r1, c1w] - img[r0, c1w] - img[r1, c0] + img[r0, c0]

    mx, my = box(ix) / n, box(iy) / n
    vx = np.maximum(box(ix2) / n - mx**2, 0.0)
    vy = np.maximum(box(iy2) / n - my**2, 0.0)
    vxy = box(ixy) / n - mx * my
    numerator = (2 * mx * my + c1) * (2 * vxy + c2)
    denominator = (mx**2 + my**2 + c1) * (vx + vy + c2)
    return numerator / denominator


def dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    out = mask.copy()
    for _ in range(radius):
        shifted = [out]
        shifted.append(np.roll(out, 1, axis=0))
        shifted.append(np.roll(out, -1, axis=0))
        shifted.append(np.roll(out, 1, axis=1))
        shifted.append(np.roll(out, -1, axis=1))
        out = np.max(np.stack(shifted, axis=0), axis=0)
    return out


def build_zones(edge_mask: np.ndarray, photo: np.ndarray,
                edge_radius: int = 4, gum_radius: int = 14,
                flat_std: float = 6.0) -> tuple[np.ndarray, dict]:
    """划分三类互斥分区：edge / gum（低对比牙龈）/ flat（平坦区）。"""
    rows, cols = edge_mask.shape
    edge = edge_mask > 0
    edge_zone = dilate(edge, edge_radius)
    gum_band = dilate(edge, gum_radius) & ~edge_zone
    gray = to_gray(photo)
    local_mean = np.zeros_like(gray)
    local_sq = np.zeros_like(gray)
    pad = 3
    padded = np.pad(gray, pad, mode="edge")
    for dr in range(-pad, pad + 1):
        for dc in range(-pad, pad + 1):
            shifted = np.roll(np.roll(padded, dr, axis=0), dc, axis=1)[pad:pad + rows, pad:pad + cols]
            local_mean += shifted
            local_sq += shifted**2
    n = (2 * pad + 1) ** 2
    local_std = np.sqrt(np.maximum(local_sq / n - (local_mean / n) ** 2, 0))

    zones = np.full((rows, cols), "flat", dtype=object)
    gum_zone = gum_band & (local_std < flat_std + 4.0)
    zones[gum_zone] = "gum"
    zones[edge_zone] = "edge"
    flat_zone = (~edge_zone) & (~gum_zone) & (local_std < flat_std)
    zones[flat_zone] = "flat"
    zone_map = np.zeros((rows, cols), dtype=np.uint8)  # 1 edge, 2 gum, 3 flat, 0 other
    zone_map[edge_zone] = 1
    zone_map[gum_zone] = 2
    zone_map[flat_zone] = 3
    counts = {"edge": int(np.sum(zone_map == 1)),
              "gum": int(np.sum(zone_map == 2)),
              "flat": int(np.sum(zone_map == 3))}
    return zone_map, counts


def extract_edge_polylines(decoded: np.ndarray, edge_mask: np.ndarray,
                           search_radius: int = 4) -> list[np.ndarray]:
    """从解码图独立提取边缘折线。

    以真值掩码的每条区域编号为线索，在其邻域内对解码图灰度做
    局部阈值分割，取暗边缘带的强度加权重心作为压缩后边缘点。
    真值坐标仅用于限定搜索窗口，提取结果完全来自解码图本身；
    压缩使暗带扩张/收缩时，重心随之产生可测的法向偏移。
    """
    gray = to_gray(decoded)
    rows, cols = edge_mask.shape
    polylines: list[np.ndarray] = []
    for region_id in sorted(i for i in np.unique(edge_mask) if i != 0):
        coords = np.argwhere(edge_mask == region_id)
        anchor_cols = np.unique(coords[:, 1])
        pts = []
        for col_x in anchor_cols:
            rows_at = coords[coords[:, 1] == col_x][:, 0]
            center_y = int(round(float(np.median(rows_at))))
            y0 = max(center_y - search_radius, 0)
            y1 = min(center_y + search_radius + 1, rows)
            if y1 <= y0:
                continue
            profile = gray[y0:y1, col_x]
            threshold = float(profile.min() + (profile.max() - profile.min()) * 0.45)
            dark_weights = np.maximum(threshold - profile, 1e-6)
            ys = np.arange(y0, y1, dtype=np.float64)
            centroid = float(np.sum(ys * dark_weights) / np.sum(dark_weights))
            pts.append([float(col_x), centroid])
        if len(pts) >= 2:
            polylines.append(np.asarray(pts, dtype=np.float64))
    return polylines


def edge_normal_deviation(true_polylines: list[np.ndarray],
                          decoded_polylines: list[np.ndarray]) -> dict:
    """沿真值折线逐点计算与解码图重提取折线的法向偏差（像素）。"""
    deviations = []
    per_segment = []
    for true_line, decoded_line in zip(true_polylines, decoded_polylines):
        normals = polyline_normals(true_line)
        decoded_index = {int(round(p[0])): p for p in decoded_line}
        seg_devs = []
        for pt, normal in zip(true_line, normals):
            key = int(round(pt[0]))
            if key not in decoded_index:
                continue
            delta = decoded_index[key] - pt
            deviation = float(np.dot(delta, normal))
            deviations.append(abs(deviation))
            seg_devs.append(abs(deviation))
        if seg_devs:
            per_segment.append({
                "point_count": len(seg_devs),
                "mean_abs_normal_dev_px": round(float(np.mean(seg_devs)), 6),
                "max_abs_normal_dev_px": round(float(np.max(seg_devs)), 6),
            })
    arr = np.asarray(deviations, dtype=np.float64)
    return {
        "sample_count": int(arr.size),
        "mean_abs_px": round(float(np.mean(arr)) if arr.size else 0.0, 6),
        "p95_abs_px": round(float(np.percentile(arr, 95)) if arr.size else 0.0, 6),
        "max_abs_px": round(float(np.max(arr)) if arr.size else 0.0, 6),
        "per_segment": per_segment,
    }


def zone_metrics(original: np.ndarray, decoded: np.ndarray,
                 zone_map: np.ndarray) -> dict:
    """统计边缘区、牙龈低对比区、平坦区的局部 PSNR 与平均 SSIM。"""
    ssim_map = windowed_ssim(original, decoded)
    diff_sq = np.mean((original.astype(np.float64) - decoded.astype(np.float64)) ** 2, axis=2)
    result = {}
    names = {1: "edge", 2: "gum", 3: "flat"}
    for zone_id, name in names.items():
        sel = zone_map == zone_id
        count = int(np.sum(sel))
        zone_mse = float(np.mean(diff_sq[sel])) if count else 0.0
        result[name] = {
            "pixel_count": count,
            "psnr_db": round(float("inf") if zone_mse == 0 else
                             10 * np.log10(255.0**2 / zone_mse), 4),
            "mean_ssim": round(float(np.mean(ssim_map[sel])) if count else 1.0, 6),
        }
    return result
