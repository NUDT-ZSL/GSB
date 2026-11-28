"""画质指标（业务需求 5）。

以解析真值高分辨率参考图为基准：
  - 全局与 3x3 分区 PSNR、SSIM；
  - 每个指标提供独立参考实现（不同计算路径），两者差异须在容限内；
  - 按梯度幅值统计边缘锐度并与参考图比对，定位画质退化区域。
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import gaussian_filter, sobel, uniform_filter

DATA_RANGE = 1.0
SSIM_C1 = 0.01 ** 2
SSIM_C2 = 0.03 ** 2


def psnr(rec: np.ndarray, ref: np.ndarray) -> float:
    """主实现：向量化均方误差。"""
    mse = float(np.mean((rec.astype(np.float64) - ref.astype(np.float64)) ** 2))
    if mse <= 0.0:
        return float("inf")
    return float(10.0 * np.log10(DATA_RANGE * DATA_RANGE / mse))


def psnr_reference(rec: np.ndarray, ref: np.ndarray) -> float:
    """独立参考实现：逐行累加的 float64 路径。"""
    acc = 0.0
    cnt = 0
    for r_row, f_row in zip(rec.astype(np.float64), ref.astype(np.float64)):
        diff = r_row - f_row
        acc += float(np.dot(diff, diff))
        cnt += diff.size
    mse = acc / cnt
    if mse <= 0.0:
        return float("inf")
    import math
    return 10.0 * math.log10(DATA_RANGE * DATA_RANGE / mse)


def ssim(rec: np.ndarray, ref: np.ndarray) -> float:
    """主实现：高斯窗 (sigma=1.5) 标准 SSIM。"""
    x = rec.astype(np.float64)
    y = ref.astype(np.float64)
    mu_x = gaussian_filter(x, 1.5)
    mu_y = gaussian_filter(y, 1.5)
    xx = gaussian_filter(x * x, 1.5) - mu_x * mu_x
    yy = gaussian_filter(y * y, 1.5) - mu_y * mu_y
    xy = gaussian_filter(x * y, 1.5) - mu_x * mu_y
    num = (2 * mu_x * mu_y + SSIM_C1) * (2 * xy + SSIM_C2)
    den = (mu_x ** 2 + mu_y ** 2 + SSIM_C1) * (xx + yy + SSIM_C2)
    return float(np.mean(num / den))


def ssim_reference(rec: np.ndarray, ref: np.ndarray) -> float:
    """独立参考实现：8x8 不重叠均匀窗分块 SSIM（Wang  et al. 风格）。"""
    x = rec.astype(np.float64)
    y = ref.astype(np.float64)
    h, w = x.shape
    vals = []
    for r0 in range(0, h - 7, 8):
        for c0 in range(0, w - 7, 8):
            xb = x[r0:r0 + 8, c0:c0 + 8]
            yb = y[r0:r0 + 8, c0:c0 + 8]
            mx, my = xb.mean(), yb.mean()
            vx = xb.var()
            vy = yb.var()
            cxy = ((xb - mx) * (yb - my)).mean()
            vals.append(((2 * mx * my + SSIM_C1) * (2 * cxy + SSIM_C2)) /
                        ((mx * mx + my * my + SSIM_C1) * (vx + vy + SSIM_C2)))
    return float(np.mean(vals))


def zonal_metrics(rec: np.ndarray, ref: np.ndarray, zones: int = 3) -> list[dict]:
    """把图像划分为 zones x zones 个分区，分别计算 PSNR/SSIM。"""
    h, w = rec.shape
    out = []
    for zr in range(zones):
        for zc in range(zones):
            r0, r1 = zr * h // zones, (zr + 1) * h // zones
            c0, c1 = zc * w // zones, (zc + 1) * w // zones
            a = rec[r0:r1, c0:c1]
            b = ref[r0:r1, c0:c1]
            out.append({
                "zone": [zr, zc],
                "psnr": psnr(a, b),
                "ssim": ssim(a, b),
            })
    return out


def gradient_magnitude(img: np.ndarray) -> np.ndarray:
    gx = sobel(img.astype(np.float64), axis=1)
    gy = sobel(img.astype(np.float64), axis=0)
    return np.hypot(gx, gy)


def edge_sharpness(rec: np.ndarray, ref: np.ndarray,
                   edge_percentile: float = 90.0) -> dict:
    """边缘锐度：参考图边缘像素（梯度幅值前 10%）上的平均梯度比。"""
    g_ref = gradient_magnitude(ref)
    g_rec = gradient_magnitude(rec)
    thr = np.percentile(g_ref, edge_percentile)
    mask = g_ref >= thr
    s_ref = float(g_ref[mask].mean())
    s_rec = float(g_rec[mask].mean())
    return {
        "sharpness_rec": s_rec,
        "sharpness_ref": s_ref,
        "ratio": s_rec / s_ref if s_ref > 1e-12 else 1.0,
        "edge_pixel_count": int(mask.sum()),
    }


def degradation_zones(rec: np.ndarray, ref: np.ndarray,
                      block: int = 8, ratio_thr: float = 0.75) -> list[dict]:
    """定位画质退化区域：逐 block 比较边缘锐度比，低于阈值则记录。"""
    g_ref = gradient_magnitude(ref)
    g_rec = gradient_magnitude(rec)
    h, w = rec.shape
    zones = []
    for r0 in range(0, h - block + 1, block):
        for c0 in range(0, w - block + 1, block):
            a = g_rec[r0:r0 + block, c0:c0 + block]
            b = g_ref[r0:r0 + block, c0:c0 + block]
            sb = float(b.mean())
            if sb < 1e-6:
                continue
            ratio = float(a.mean()) / sb
            if ratio < ratio_thr:
                zones.append({
                    "block": [int(r0), int(c0)],
                    "sharpness_ratio": round(ratio, 4),
                })
    return zones


def metric_consistency(rec: np.ndarray, ref: np.ndarray,
                       psnr_tol: float = 0.05,
                       ssim_tol: float = 0.05) -> dict:
    """主实现与独立参考实现的一致性核对。"""
    p1, p2 = psnr(rec, ref), psnr_reference(rec, ref)
    s1, s2 = ssim(rec, ref), ssim_reference(rec, ref)
    return {
        "psnr_main": p1, "psnr_ref": p2,
        "psnr_diff": abs(p1 - p2),
        "ssim_main": s1, "ssim_ref": s2,
        "ssim_diff": abs(s1 - s2),
        "psnr_consistent": abs(p1 - p2) <= psnr_tol,
        "ssim_consistent": abs(s1 - s2) <= ssim_tol,
    }
