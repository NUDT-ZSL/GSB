"""两级校正：

第一级（平场除法）：对每帧用大尺度低频背景（重高斯低通 + 粗网格稳健中位数）
估计偏心径向暗角增益场。径向对称中心采用相机暗角标定参数（随数据集提供，
变更事件会更新该参数表并触发重算），径向系数 (q2,q4) 由每帧背景网格稳健
最小二乘拟合得到；拟合时加入线性 x/y 趋势项以吸收沿输送方向的照度缓变
（第二级补偿对象），但平场除法只应用径向增益。增益上限钳制在
``cap_factor * 暗角真值峰值``，防止放大暗区噪声。平场后四角/中心稳健亮度
偏差超过阈值记 E_FLAT。

第二级（照度补偿）：依据标定板辐照测量点的像素坐标拟合 x/y 次数均不超过 4
的二元多项式曲面作为照度衰减图，对中间帧逐帧除法补偿；点数/秩不足记 E_FIT，
拟合相对残差过大记 E_FIT_RESIDUAL。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageFilter

from .config import Config
from .regions import corner_center_ratios


# ---------------------------------------------------------------------------
# 第一级：径向暗角增益估计与平场除法
# ---------------------------------------------------------------------------

def gaussian_lowpass(image_u8: np.ndarray, sigma: float) -> np.ndarray:
    """Pillow 大尺度高斯低通，返回 float32 低频背景。"""
    blurred = Image.fromarray(image_u8, mode="L").filter(
        ImageFilter.GaussianBlur(radius=float(sigma)))
    return np.asarray(blurred, dtype=np.float32)


def coarse_grid_medians(image: np.ndarray, rows: int, cols: int
                        ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """把画面划分为 rows×cols 粗网格，返回 (网格中位亮度, 网格中心x, 网格中心y)。"""
    height, width = image.shape
    medians = np.zeros((rows, cols), dtype=np.float64)
    gx = np.zeros((rows, cols), dtype=np.float64)
    gy = np.zeros((rows, cols), dtype=np.float64)
    for r in range(rows):
        y0 = int(round(r * height / rows))
        y1 = int(round((r + 1) * height / rows))
        for c in range(cols):
            x0 = int(round(c * width / cols))
            x1 = int(round((c + 1) * width / cols))
            cell = image[y0:y1, x0:x1]
            medians[r, c] = float(np.median(cell)) if cell.size else np.nan
            gx[r, c] = (x0 + x1) * 0.5
            gy[r, c] = (y0 + y1) * 0.5
    return medians, gx, gy


def _radial_design(gx: np.ndarray, gy: np.ndarray, cx: float, cy: float, r0: float,
                   width: int, height: int, radial_terms: int = 2) -> np.ndarray:
    """设计矩阵列：[1, rho^2, rho^4?, x/W, y/H]。

    前 2~3 列为偏心径向暗角模型；末尾线性趋势项用于吸收输送方向照度缓变，
    仅参与系数估计、不进入应用的径向增益。
    """
    rho2 = ((gx - cx) / r0) ** 2 + ((gy - cy) / r0) ** 2
    columns = [np.ones_like(rho2.ravel()), rho2.ravel()]
    if radial_terms >= 2:
        columns.append((rho2 * rho2).ravel())
    columns.append(gx.ravel() / max(width, 1))
    columns.append(gy.ravel() / max(height, 1))
    return np.stack(columns, axis=1)


def _fit_log_model(design: np.ndarray, target: np.ndarray,
                   weights: np.ndarray | None = None) -> Tuple[np.ndarray, float, int]:
    """加权/普通最小二乘拟合 log 亮度模型，返回 (系数, SSE, 秩)。"""
    if weights is not None:
        w = np.asarray(weights, dtype=np.float64).reshape(-1)
        sqrt_w = np.sqrt(np.clip(w, 0.0, None))
        coef, _res, rank, _sv = np.linalg.lstsq(
            design * sqrt_w[:, None], target * sqrt_w, rcond=None)
    else:
        coef, _res, rank, _sv = np.linalg.lstsq(design, target, rcond=None)
    resid = target - design @ coef
    if weights is not None:
        sse = float(np.sum(np.asarray(weights).reshape(-1) * resid ** 2))
    else:
        sse = float(np.sum(resid ** 2))
    return coef, sse, int(rank)


def _cell_weights(resid_log: np.ndarray, cutoff: float = 0.15) -> np.ndarray:
    """log 残差超过 cutoff 的网格单元（多为大颗粒居中污染）权重置零。"""
    return (np.abs(resid_log) <= cutoff).astype(np.float64)


def _search_center(gx: np.ndarray, gy: np.ndarray, target: np.ndarray,
                   medians_shape: Tuple[int, int], r0: float, width: int, height: int,
                   fcfg: Dict[str, Any], cell_weights: np.ndarray
                   ) -> Tuple[float, float, np.ndarray]:
    """无相机先验时的粗到细偏心中心搜索（稳健加权 SSE）。"""
    cx_rng = fcfg.get("center_search_cx_ratio", [0.45, 0.80])
    cy_rng = fcfg.get("center_search_cy_ratio", [0.40, 0.78])
    radial_terms = int(fcfg.get("radial_terms", 2))
    best: Optional[Tuple[float, float, np.ndarray, float]] = None
    for cx in np.linspace(cx_rng[0] * width, cx_rng[1] * width, 13):
        for cy in np.linspace(cy_rng[0] * height, cy_rng[1] * height, 11):
            design = _radial_design(gx, gy, float(cx), float(cy), r0, width, height, radial_terms)
            coef, sse, _rank = _fit_log_model(design, target, weights=cell_weights)
            if best is None or sse < best[3]:
                best = (float(cx), float(cy), coef, sse)
    assert best is not None
    cx_best, cy_best, _coef, _ = best
    step = float(fcfg.get("center_refine_step_ratio", 0.008)) * min(width, height)
    for dcx in np.arange(-step, step + 1e-9, step * 0.5):
        for dcy in np.arange(-step, step + 1e-9, step * 0.5):
            cx, cy = cx_best + dcx, cy_best + dcy
            design = _radial_design(gx, gy, cx, cy, r0, width, height, radial_terms)
            coef, sse, _rank = _fit_log_model(design, target, weights=cell_weights)
            if sse < best[3]:
                best = (float(cx), float(cy), coef, sse)
    cx_fit, cy_fit, coef, _ = best
    design = _radial_design(gx, gy, cx_fit, cy_fit, r0, width, height, radial_terms)
    coef, _sse, _rank = _fit_log_model(design, target, weights=cell_weights)
    return cx_fit, cy_fit, coef


def fit_eccentric_radial(gx: np.ndarray, gy: np.ndarray, medians: np.ndarray,
                         width: int, height: int, fcfg: Dict[str, Any],
                         cam_params: Dict[str, Any] | None = None
                         ) -> Dict[str, Any]:
    """估计每帧偏心径向增益模型参数。

    有相机标定参数时，径向中心锚定标定偏心中心（事件变更参数表后即生效），
    径向系数由本帧低频背景网格稳健拟合；无标定参数时退回网格中心搜索。
    """
    r0 = 0.5 * float(np.hypot(width, height))
    radial_terms = int(fcfg.get("radial_terms", 2))
    target = np.log(np.clip(medians.reshape(-1), 1.0, None))
    prior = cam_params or {}

    if "cx_ratio" in prior and "cy_ratio" in prior:
        cx_fit = float(prior["cx_ratio"]) * width
        cy_fit = float(prior["cy_ratio"]) * height
        center_source = "camera_calibration"
        design = _radial_design(gx, gy, cx_fit, cy_fit, r0, width, height, radial_terms)
        cell_weights = np.ones_like(target)
        coef = None
        rank = len(design.T)
        for _ in range(4):
            coef, _sse, rank = _fit_log_model(design, target, weights=cell_weights)
            resid = target - design @ coef
            new_weights = _cell_weights(resid, cutoff=0.12)
            if float(new_weights.sum()) < max(24.0, 0.5 * new_weights.size):
                new_weights = np.ones_like(target)
            if np.array_equal(new_weights, cell_weights):
                cell_weights = new_weights
                break
            cell_weights = new_weights
        coef, _sse, rank = _fit_log_model(design, target, weights=cell_weights)
    else:
        center_source = "grid_search"
        design0 = _radial_design(gx, gy, width * 0.62, height * 0.55, r0,
                                 width, height, radial_terms)
        coef0, _sse0, _rank0 = _fit_log_model(design0, target)
        cell_weights = _cell_weights(target - design0 @ coef0)
        if float(cell_weights.sum()) < max(24.0, 0.5 * cell_weights.size):
            cell_weights = np.ones_like(cell_weights)
        cx_fit, cy_fit, coef = _search_center(
            gx, gy, target, medians.shape, r0, width, height, fcfg, cell_weights)
        rank = len(coef)

    return {"cx": cx_fit, "cy": cy_fit, "r0": r0, "coef": coef, "rank": rank,
            "cx_ratio": cx_fit / width, "cy_ratio": cy_fit / height,
            "center_source": center_source,
            "center_prior": [float(prior.get("cx_ratio", cx_fit / width)),
                             float(prior.get("cy_ratio", cy_fit / height))],
            "grid_weights": cell_weights.reshape(medians.shape)}


def evaluate_gain_field(width: int, height: int, radial_fit: Dict[str, Any]) -> np.ndarray:
    """评估径向校正增益 G = exp(-(a2 rho^2 + a4 rho^4))（不含线性趋势项）。"""
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float64)
    rho2 = ((xs - radial_fit["cx"]) / radial_fit["r0"]) ** 2 \
        + ((ys - radial_fit["cy"]) / radial_fit["r0"]) ** 2
    coef = radial_fit["coef"]
    log_gain = -coef[1] * rho2
    if len(coef) >= 3:
        log_gain = log_gain - coef[2] * rho2 * rho2
    return np.exp(log_gain)


def _grid_trend_residual(mid: np.ndarray, rows: int, cols: int) -> Tuple[float, float]:
    """平场后粗网格 log 亮度去除线性输送趋势后的稳健 RMS 与内点最大相对偏差。"""
    medians, gx, gy = coarse_grid_medians(mid, rows, cols)
    valid = np.isfinite(medians) & (medians > 1.0)
    gx_n = gx[valid] / mid.shape[1]
    gy_n = gy[valid] / mid.shape[0]
    target = np.log(medians[valid])
    design = np.stack([np.ones_like(gx_n), gx_n, gy_n], axis=1)
    plane, *_ = np.linalg.lstsq(design, target, rcond=None)
    resid_log = target - design @ plane
    inlier = np.abs(resid_log) <= 0.15
    if int(inlier.sum()) < max(8, len(resid_log) // 2):
        inlier = np.ones_like(resid_log, dtype=bool)
    rms = float(np.sqrt(np.mean(resid_log[inlier] ** 2)))
    max_rel = float(np.max(np.abs(np.exp(resid_log[inlier]) - 1.0)))
    return rms, max_rel


@dataclass
class FlatResult:
    gain: np.ndarray
    gain_uncapped: np.ndarray
    mid: np.ndarray
    params: Dict[str, Any] = field(default_factory=dict)
    residual_max: float = 0.0
    residual_rms: float = 0.0
    capped_pixels: int = 0
    flat_error: bool = False
    error_code: Optional[str] = None


def apply_flat_field(raw_u8: np.ndarray, camera_record: Dict[str, Any],
                    cfg: Config) -> FlatResult:
    """执行第一级平场除法并给出 E_FLAT 诊断。"""
    fcfg = cfg.section("flat")
    height, width = raw_u8.shape
    raw = raw_u8.astype(np.float64)

    _bg_lf = gaussian_lowpass(raw_u8, float(fcfg.get("background_blur_sigma", 22.0)))
    rows = int(fcfg.get("grid_rows", 12))
    cols = int(fcfg.get("grid_cols", 16))
    medians, gx, gy = coarse_grid_medians(raw, rows, cols)

    cam_params = camera_record.get("vignette_params", {}) if camera_record else {}
    radial_fit = fit_eccentric_radial(gx, gy, medians, width, height, fcfg, cam_params)
    gain_hat = evaluate_gain_field(width, height, radial_fit)

    truth_peak = float(camera_record.get("gain_peak", float(np.max(gain_hat))))
    cap_factor = float(fcfg.get("cap_factor", 1.2))
    cap_max = cap_factor * truth_peak
    capped_mask = gain_hat > cap_max
    gain_applied = np.where(capped_mask, cap_max, gain_hat)
    capped_pixels = int(np.count_nonzero(capped_mask))

    mid = raw * gain_applied
    residual_rms, grid_max = _grid_trend_residual(mid, rows, cols)

    # E_FLAT 主指标：四角相对中心的稳健亮度偏差（大 ROI 中位数，抗颗粒污染）
    thr_max = float(fcfg.get("flat_residual_threshold", 0.09))
    thr_rms = float(fcfg.get("flat_residual_rms_threshold", 0.045))
    ratios = corner_center_ratios(mid, width, height, cfg.section("regions"))
    corner_dev = max(abs(ratios[name] - 1.0) for name in ("TL", "TR", "BL", "BR"))
    flat_error = bool(corner_dev > thr_max or residual_rms > thr_rms)

    coef = radial_fit["coef"]
    params = {
        "cx_px": round(radial_fit["cx"], 3),
        "cy_px": round(radial_fit["cy"], 3),
        "cx_ratio": round(radial_fit["cx_ratio"], 5),
        "cy_ratio": round(radial_fit["cy_ratio"], 5),
        "center_source": radial_fit["center_source"],
        "center_prior_ratio": [round(v, 4) for v in radial_fit["center_prior"]],
        "r0_px": round(radial_fit["r0"], 3),
        "log_model_coef": [round(float(v), 6) for v in coef],
        "gain_coef_q2": round(float(-coef[1]), 6),
        "gain_coef_q4": round(float(-coef[2]), 6) if len(coef) >= 3 else 0.0,
        "linear_trend_bx": round(float(coef[3]), 6) if len(coef) >= 4 else 0.0,
        "linear_trend_by": round(float(coef[4]), 6) if len(coef) >= 5 else 0.0,
        "gain_rank": radial_fit["rank"],
        "gain_peak_estimated": round(float(np.max(gain_hat)), 4),
        "gain_peak_truth": round(truth_peak, 4),
        "cap_factor": cap_factor,
        "gain_cap_max": round(cap_max, 4),
        "capped_pixels": capped_pixels,
        "corner_center_dev_max": round(corner_dev, 5),
        "flat_residual_max": round(corner_dev, 5),
        "flat_residual_rms": round(residual_rms, 5),
        "grid_residual_max_inlier": round(grid_max, 5),
        "flat_residual_threshold": thr_max,
        "corner_center_ratios_mid": {k: round(v, 4) for k, v in ratios.items()},
        "background_blur_sigma": float(fcfg.get("background_blur_sigma", 22.0)),
        "grid_rows": rows,
        "grid_cols": cols,
    }
    return FlatResult(gain=gain_applied.astype(np.float64),
                      gain_uncapped=gain_hat.astype(np.float64),
                      mid=mid, params=params,
                      residual_max=corner_dev, residual_rms=residual_rms,
                      capped_pixels=capped_pixels, flat_error=flat_error,
                      error_code="E_FLAT" if flat_error else None)


# ---------------------------------------------------------------------------
# 第二级：标定板多项式照度曲面拟合与补偿
# ---------------------------------------------------------------------------

def polynomial_terms(degree_x: int, degree_y: int) -> List[Tuple[int, int, str]]:
    terms = []
    for i in range(degree_x + 1):
        for j in range(degree_y + 1):
            if i == 0 and j == 0:
                label = "1"
            elif j == 0:
                label = f"xn^{i}"
            elif i == 0:
                label = f"yn^{j}"
            else:
                label = f"xn^{i}*yn^{j}"
            terms.append((i, j, label))
    return terms


def _design_matrix(xn: np.ndarray, yn: np.ndarray, degree_x: int, degree_y: int) -> np.ndarray:
    cols = []
    for i in range(degree_x + 1):
        for j in range(degree_y + 1):
            cols.append((xn ** i) * (yn ** j))
    return np.stack(cols, axis=1)


@dataclass
class IllumResult:
    illum_map: Optional[np.ndarray]
    illum_norm: np.ndarray
    final: np.ndarray
    coefs: List[float] = field(default_factory=list)
    term_labels: List[str] = field(default_factory=list)
    degree_x: int = 3
    degree_y: int = 3
    n_points: int = 0
    n_used: int = 0
    rmse_rel: float = 0.0
    status: str = "ok"  # ok / E_FIT / E_FIT_RESIDUAL
    error_code: Optional[str] = None
    rejected_ids: List[str] = field(default_factory=list)
    point_fit: List[Dict[str, Any]] = field(default_factory=list)


def fit_and_compensate_illumination(mid: np.ndarray, points: List[Dict[str, Any]],
                                    cfg: Config) -> IllumResult:
    """拟合每轴次数 ≤4 的多项式照度衰减图并补偿中间校正帧。"""
    icfg = cfg.section("illum")
    height, width = mid.shape
    max_deg = int(icfg.get("max_degree_per_axis", 4))
    degree_x = min(int(icfg.get("degree_x", 3)), max_deg)
    degree_y = min(int(icfg.get("degree_y", 3)), max_deg)
    terms = polynomial_terms(degree_x, degree_y)
    n_coef = len(terms)
    min_points = max(int(icfg.get("min_points", n_coef)), n_coef)

    result = IllumResult(illum_map=None, illum_norm=np.ones_like(mid), final=mid.copy(),
                          degree_x=degree_x, degree_y=degree_y,
                          term_labels=[t[2] for t in terms], n_points=len(points))

    if len(points) < min_points:
        result.status = "E_FIT"
        result.error_code = "E_FIT"
        return result

    px = np.array([float(p["x"]) for p in points], dtype=np.float64)
    py = np.array([float(p["y"]) for p in points], dtype=np.float64)
    ev = np.array([float(p["illuminance"]) for p in points], dtype=np.float64)
    ids = [str(p.get("id", f"P{i:02d}")) for i, p in enumerate(points)]
    xn = (px - width / 2.0) / (width / 2.0)
    yn = (py - height / 2.0) / (height / 2.0)
    design = _design_matrix(xn, yn, degree_x, degree_y)

    keep = np.ones(len(points), dtype=bool)
    rejected: List[str] = []
    sigma_thresh = float(icfg.get("reject_sigma", 3.0))
    reject_floor_rel = float(icfg.get("reject_floor_rel", 0.005))
    mean_ev = float(np.mean(ev))

    for _iteration in range(int(icfg.get("reject_iterations", 2)) + 1):
        if int(keep.sum()) < n_coef:
            result.status = "E_FIT"
            result.error_code = "E_FIT"
            result.rejected_ids = rejected
            return result
        coef, _res, rank, _sv = np.linalg.lstsq(design[keep], ev[keep], rcond=None)
        if rank < n_coef:
            result.status = "E_FIT"
            result.error_code = "E_FIT"
            result.rejected_ids = rejected
            return result
        resid = ev - design @ coef
        med = float(np.median(resid[keep]))
        mad = float(np.median(np.abs(resid[keep] - med)))
        robust_sigma = 1.4826 * mad
        threshold_abs = max(sigma_thresh * robust_sigma, reject_floor_rel * mean_ev)
        bad = keep & (np.abs(resid - med) > threshold_abs)
        if not np.any(bad):
            break
        if int(keep.sum() - np.count_nonzero(bad)) < n_coef:
            break
        for idx in np.nonzero(bad)[0]:
            rejected.append(ids[idx])
        keep = keep & ~bad

    coef, _res, rank, _sv = np.linalg.lstsq(design[keep], ev[keep], rcond=None)
    if rank < n_coef or int(keep.sum()) < n_coef:
        result.status = "E_FIT"
        result.error_code = "E_FIT"
        result.rejected_ids = rejected
        return result

    fitted_points = design @ coef
    rmse = float(np.sqrt(np.mean((ev[keep] - fitted_points[keep]) ** 2)))
    rmse_rel = rmse / max(float(np.mean(ev[keep])), 1e-9)

    gy, gx = np.mgrid[0:height, 0:width].astype(np.float64)
    gxn = (gx - width / 2.0) / (width / 2.0)
    gyn = (gy - height / 2.0) / (height / 2.0)
    grid_design = _design_matrix(gxn.ravel(), gyn.ravel(), degree_x, degree_y)
    illum_map = (grid_design @ coef).reshape(height, width)
    illum_map = np.maximum(illum_map, 1.0)
    ref_level = float(np.mean(illum_map))
    illum_norm = illum_map / ref_level
    final = mid / illum_norm

    result.illum_map = illum_map
    result.illum_norm = illum_norm
    result.final = final
    result.coefs = [float(c) for c in coef]
    result.n_used = int(keep.sum())
    result.rmse_rel = rmse_rel
    result.rejected_ids = rejected
    result.point_fit = [
        {"id": ids[i], "x": float(px[i]), "y": float(py[i]),
         "illuminance": float(ev[i]), "fitted": float(fitted_points[i]),
         "residual": float(ev[i] - fitted_points[i]), "used": bool(keep[i])}
        for i in range(len(points))
    ]
    if rmse_rel > float(icfg.get("fit_residual_threshold_rel", 0.03)):
        result.status = "E_FIT_RESIDUAL"
        result.error_code = "E_FIT_RESIDUAL"
    return result
