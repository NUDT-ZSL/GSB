"""融合帧与解析真值的逐帧画质核验。"""

import numpy as np

from .config import GenConfig
from .geometry import luma


def _local_contrast(gray: np.ndarray, mask: np.ndarray) -> float:
    """区域局部对比度：掩码内亮度标准差，空区域返回 0。"""
    vals = gray[mask]
    if vals.size < 2:
        return 0.0
    return float(vals.std(ddof=0))


def _edge_sharpness(gray: np.ndarray, edge_mask: np.ndarray) -> float:
    """边缘锐度：轮廓边缘带像素的 Sobel 梯度幅值均值。"""
    if edge_mask.sum() == 0:
        return 0.0
    sx = np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], dtype=np.float64)
    from .geometry import convolve2d_same
    gx = convolve2d_same(gray, sx)
    gy = convolve2d_same(gray, sx.T)
    grad = np.sqrt(gx * gx + gy * gy)
    return float(grad[edge_mask].mean())


def _halo_bad_area(fused_gray: np.ndarray, reference_gray: np.ndarray,
                   halo_mask: np.ndarray, cfg: GenConfig) -> dict:
    """光晕过曝/欠曝面积：以清晰参考帧光晕亮度带容差判定越界。"""
    if halo_mask.sum() == 0:
        return {"over": 0, "under": 0, "total": 0,
                "over_ratio": 0.0, "under_ratio": 0.0}
    fv = fused_gray[halo_mask]
    tv = reference_gray[halo_mask]
    tol = 12.0
    over = int(np.count_nonzero(fv > np.maximum(tv + tol, cfg.luma_over)))
    under = int(np.count_nonzero(
        fv < np.minimum(tv - tol, cfg.luma_under)))
    total = int(halo_mask.sum())
    return {
        "over": over,
        "under": under,
        "total": total,
        "over_ratio": over / total,
        "under_ratio": under / total,
    }


def verify_frame(fused: np.ndarray, assets: dict, cfg: GenConfig) -> dict:
    """对单帧融合结果执行解析真值核验，返回指标、阈值与触发原因。"""
    fused_gray = luma(fused)
    ref_gray = luma(assets["reference"])
    masks = {
        "background": assets["region_map"] == 0,
        "foreground": np.isin(assets["region_map"], [2, 3]),
        "edge": assets["region_map"] == 3,
        "halo": assets["halo_mask"],
    }

    bg_c_fused = _local_contrast(fused_gray, masks["background"])
    bg_c_ref = _local_contrast(ref_gray, masks["background"])
    fg_c_fused = _local_contrast(fused_gray, masks["foreground"])
    fg_c_ref = _local_contrast(ref_gray, masks["foreground"])
    bg_loss = (
        abs(bg_c_ref - bg_c_fused) / bg_c_ref if bg_c_ref > 1e-9 else 0.0
    )
    fg_loss = (
        abs(fg_c_ref - fg_c_fused) / fg_c_ref if fg_c_ref > 1e-9 else 0.0
    )

    edge_fused = _edge_sharpness(fused_gray, masks["edge"])
    edge_ref = _edge_sharpness(ref_gray, masks["edge"])
    edge_ratio = edge_fused / edge_ref if edge_ref > 1e-9 else 0.0

    halo_mask = masks["halo"]
    halo_truth = assets["halo_luma_truth"]
    # 光晕真实亮度分布（加性分量）随报告保留；面积/误差以参考帧光晕为准
    halo_mae = (
        float(np.abs(fused_gray[halo_mask] - ref_gray[halo_mask]).mean())
        if halo_mask.sum() else 0.0
    )
    bad = _halo_bad_area(fused_gray, ref_gray, halo_mask, cfg)
    bad_ratio = bad["over_ratio"] + bad["under_ratio"]
    ref_mae = float(np.abs(fused_gray - ref_gray).mean())

    checks = {
        "background_contrast_loss": {
            "value": bg_loss, "threshold": cfg.max_background_contrast_loss,
            "fused_contrast": bg_c_fused, "reference_contrast": bg_c_ref,
        },
        "foreground_contrast_loss": {
            "value": fg_loss, "threshold": cfg.max_foreground_contrast_loss,
            "fused_contrast": fg_c_fused, "reference_contrast": fg_c_ref,
        },
        "edge_sharpness_ratio": {
            "value": edge_ratio,
            "threshold": cfg.min_edge_sharpness_ratio,
            "fused_sharpness": edge_fused,
            "reference_sharpness": edge_ref,
        },
        "halo_mean_abs_error": {
            "value": halo_mae, "threshold": cfg.max_halo_mean_abs_error,
        },
        "halo_bad_area_ratio": {
            "value": bad_ratio, "threshold": cfg.max_halo_bad_area_ratio,
            "overexposed_pixels": bad["over"],
            "underexposed_pixels": bad["under"],
            "halo_pixels": bad["total"],
        },
        "fused_reference_mae": {
            "value": ref_mae, "threshold": cfg.max_fused_ref_mae,
        },
    }

    reasons = []
    if bg_loss > cfg.max_background_contrast_loss:
        reasons.append("background_contrast_loss_exceeded")
    if fg_loss > cfg.max_foreground_contrast_loss:
        reasons.append("foreground_contrast_loss_exceeded")
    if edge_ratio < cfg.min_edge_sharpness_ratio:
        reasons.append("edge_sharpness_below_threshold")
    if halo_mae > cfg.max_halo_mean_abs_error:
        reasons.append("halo_brightness_mae_exceeded")
    if bad_ratio > cfg.max_halo_bad_area_ratio:
        reasons.append("halo_over_under_exposure_area_exceeded")
    if ref_mae > cfg.max_fused_ref_mae:
        reasons.append("fused_reference_mae_exceeded")

    return {
        "checks": checks,
        "fail_reasons": reasons,
        "passed": not reasons,
        "halo_overexposed_pixels": bad["over"],
        "halo_underexposed_pixels": bad["under"],
    }
