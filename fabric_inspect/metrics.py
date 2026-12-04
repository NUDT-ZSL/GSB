"""与无条纹参考的逐项指标、纹理统计量差异与超差位置报告。"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import numpy as np

from .imaging import dilate_mask


def mse(a: np.ndarray, b: np.ndarray, mask: Optional[np.ndarray] = None) -> float:
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    diff = (a - b) ** 2
    if mask is not None:
        diff = diff[np.asarray(mask, dtype=bool)]
    return float(diff.mean()) if diff.size else 0.0


def psnr(a: np.ndarray, b: np.ndarray, data_range: float = 255.0,
         mask: Optional[np.ndarray] = None) -> float:
    value = mse(a, b, mask)
    if value <= 1e-12:
        return float("inf")
    return float(10.0 * np.log10((data_range ** 2) / value))


def texture_stats(image_u8: np.ndarray, region: np.ndarray) -> Dict[str, float]:
    """计算区域内灰度分布与梯度/拉普拉斯纹理统计量。"""
    img = np.asarray(image_u8, dtype=np.float64)
    region = np.asarray(region, dtype=bool)
    values = img[region]
    mean = float(values.mean())
    std = float(values.std())
    centered = values - mean
    skew = float(np.mean(centered ** 3) / max(std ** 3, 1e-12))

    gx = np.abs(np.diff(img, axis=1))
    gy = np.abs(np.diff(img, axis=0))
    gx_region = region[:, :-1] & region[:, 1:]
    gy_region = region[:-1, :] & region[1:, :]
    gradient_mean = float(0.5 * (gx[gx_region].mean() + gy[gy_region].mean()))
    gradient_std = float(0.5 * (gx[gx_region].std() + gy[gy_region].std()))

    laplacian = (
        np.pad(img, 1, mode="reflect")[:-2, 1:-1]
        + np.pad(img, 1, mode="reflect")[2:, 1:-1]
        + np.pad(img, 1, mode="reflect")[1:-1, :-2]
        + np.pad(img, 1, mode="reflect")[1:-1, 2:]
        - 4.0 * img
    )
    laplacian_energy = float((laplacian[region] ** 2).mean())

    return {
        "mean": round(mean, 4),
        "std": round(std, 4),
        "median": round(float(np.median(values)), 4),
        "skewness": round(skew, 4),
        "gradient_mean": round(gradient_mean, 4),
        "gradient_std": round(gradient_std, 4),
        "laplacian_energy": round(laplacian_energy, 4),
        "pixel_count": int(values.size),
    }


def compare_texture_stats(
    repaired_u8: np.ndarray,
    reference_u8: np.ndarray,
    mask: np.ndarray,
    tolerances: Dict[str, float],
) -> Dict:
    """逐项比较修复区与参考同区域的纹理统计量，超差项给出数值。"""
    rep_stats = texture_stats(repaired_u8, mask)
    ref_stats = texture_stats(reference_u8, mask)
    items = []
    all_pass = True
    for name, ref_value in ref_stats.items():
        if name == "pixel_count":
            continue
        rep_value = rep_stats[name]
        abs_diff = abs(rep_value - ref_value)
        rel_diff = abs_diff / max(abs(ref_value), 1e-9)
        if name in ("mean", "median", "skewness"):
            tol = tolerances.get(f"stat_{name}_abs_tol",
                                 tolerances.get("stat_mean_abs_tol", 2.0))
            passed = abs_diff <= tol
            criterion = f"|diff| <= {tol}"
        else:
            tol = tolerances.get("stat_gradient_rel_tol" if "gradient" in name
                                 else "stat_std_rel_tol", 0.25)
            if name == "laplacian_energy":
                tol = tolerances.get("stat_gradient_rel_tol", 0.25)
            passed = rel_diff <= tol
            criterion = f"rel_diff <= {tol:.0%}"
        all_pass = all_pass and passed
        items.append({
            "stat": name,
            "repaired": rep_value,
            "reference": ref_value,
            "abs_diff": round(abs_diff, 4),
            "rel_diff": round(rel_diff, 4),
            "tolerance": tol,
            "criterion": criterion,
            "passed": bool(passed),
        })
    return {"items": items, "all_passed": bool(all_pass),
            "repaired_stats": rep_stats, "reference_stats": ref_stats}


def pixel_error_locations(
    candidate_u8: np.ndarray,
    reference_u8: np.ndarray,
    region: Optional[np.ndarray] = None,
    tolerance_gray: float = 8.0,
    topn: int = 10,
) -> Dict:
    """逐像素误差核对：MSE/MAE/超差计数与超差/最大误差位置坐标。"""
    candidate = np.asarray(candidate_u8, dtype=np.int16)
    reference = np.asarray(reference_u8, dtype=np.int16)
    error = np.abs(candidate - reference).astype(np.uint8)
    if region is None:
        region = np.ones_like(error, dtype=bool)
    region = np.asarray(region, dtype=bool)
    region_errors = error[region].astype(np.float64)

    exceed_mask = region & (error > tolerance_gray)
    exceed_coords = np.argwhere(exceed_mask)
    exceedances = [
        {"coord_yx": [int(y), int(x)],
         "error_gray": int(error[y, x]),
         "candidate_value": int(candidate[y, x]),
         "reference_value": int(reference[y, x])}
        for y, x in exceed_coords[:topn * 5]
    ]
    exceedances.sort(key=lambda item: -item["error_gray"])

    flat_indices = np.argwhere(region)
    top_order = np.argsort(region_errors)[::-1][:topn]
    worst = []
    for idx in top_order:
        y, x = flat_indices[int(idx)]
        worst.append({
            "coord_yx": [int(y), int(x)],
            "error_gray": int(error[y, x]),
            "candidate_value": int(candidate[y, x]),
            "reference_value": int(reference[y, x]),
        })

    return {
        "region_pixel_count": int(region.sum()),
        "mse": round(float((region_errors ** 2).mean()), 4),
        "rmse": round(float(np.sqrt((region_errors ** 2).mean())), 4),
        "mae": round(float(region_errors.mean()), 4),
        "max_abs_error": int(region_errors.max()),
        "tolerance_gray": tolerance_gray,
        "exceed_count": int(exceed_mask.sum()),
        "exceedance_locations": exceedances[:topn],
        "worst_locations": worst,
    }


def build_metrics_report(
    destriped_u8: np.ndarray,
    repaired_u8: np.ndarray,
    reference_u8: np.ndarray,
    mask: np.ndarray,
    config,
) -> Dict:
    """汇总要求 5 的全部逐项指标与超差判定。"""
    eval_region = ~dilate_mask(mask, config.eval_mask_dilate)
    destripe_check = pixel_error_locations(
        destriped_u8, reference_u8, region=eval_region,
        tolerance_gray=config.pixel_tol_gray)
    destripe_check["mse_tolerance"] = config.destripe_mse_tol
    destripe_check["mse_passed"] = bool(destripe_check["mse"] <= config.destripe_mse_tol)
    destripe_check["pixel_tolerance_passed"] = bool(
        destripe_check["exceed_count"] == 0)
    destripe_check["region_description"] = (
        f"去条纹 vs 参考，排除疵点掩码膨胀 {config.eval_mask_dilate}px 后的区域")

    repair_texture = compare_texture_stats(
        repaired_u8, reference_u8, mask,
        tolerances={
            "stat_mean_abs_tol": config.stat_mean_abs_tol,
            "stat_median_abs_tol": config.stat_mean_abs_tol,
            "stat_skewness_abs_tol": config.stat_skew_abs_tol,
            "stat_std_rel_tol": config.stat_std_rel_tol,
            "stat_gradient_rel_tol": config.stat_gradient_rel_tol,
        })

    repair_pixel = pixel_error_locations(
        repaired_u8, reference_u8, region=mask,
        tolerance_gray=config.pixel_tol_gray * 2, topn=config.seam_worst_topn)
    repair_pixel["note"] = (
        "修补为样块重采样合成，不要求逐像素复现参考；以纹理统计量与接缝指标为准")

    checks = [
        {"name": "destripe_mse_vs_reference",
         "passed": destripe_check["mse_passed"],
         "detail": f"MSE={destripe_check['mse']} <= {config.destripe_mse_tol}",
         "exceedances": [] if destripe_check["mse_passed"] else
         destripe_check["worst_locations"][:5]},
        {"name": "destripe_pixel_tolerance",
         "passed": destripe_check["pixel_tolerance_passed"],
         "detail": (f"误差>{config.pixel_tol_gray}gray 的像素数="
                    f"{destripe_check['exceed_count']}"),
         "exceedances": destripe_check["exceedance_locations"]},
        {"name": "repair_texture_stats",
         "passed": repair_texture["all_passed"],
         "detail": "修复区 7 项纹理统计量逐项与参考同区域比较",
         "exceedances": [item for item in repair_texture["items"] if not item["passed"]]},
    ]
    return {
        "destriped_vs_reference": destripe_check,
        "repair_region_texture": repair_texture,
        "repair_region_pixel_vs_reference": repair_pixel,
        "checks": checks,
        "all_passed": all(check["passed"] for check in checks),
    }
