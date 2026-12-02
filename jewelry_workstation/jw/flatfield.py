"""逐焦面偏心径向暗角增益场估计与平场除法（要求 1）。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .morphology import grayscale_closing
from .metrics import _box_blur
from .utils import GREY_MAX


@dataclass
class FlatFieldResult:
    corrected: np.ndarray          # 平场校正后浮点图（未裁断，保留越界信息）
    corrected_uint8: np.ndarray    # 整数有效范围内的校正图
    gain_estimate: np.ndarray      # 估计增益场（中心归一为 1）
    background: np.ndarray         # 形态学闭运算提取的低频背景
    params: dict


def _radial_design(shape: tuple[int, int], center: tuple[float, float]) -> np.ndarray:
    height, width = shape
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    norm = np.hypot(width, height)
    r2 = ((xx - center[0]) ** 2 + (yy - center[1]) ** 2) / (norm ** 2)
    # 低阶径向多项式基底：1, r^2, r^4
    return np.stack([np.ones_like(r2), r2, r2 ** 2], axis=0)


def fit_radial_gain(
    background: np.ndarray,
    search_grid: int = 11,
    sample_step: int = 6,
    fixed_center: tuple[float, float] | None = None,
) -> tuple[np.ndarray, dict]:
    """对低频背景做偏心径向低阶多项式最小二乘拟合。

    在图像中心附近网格搜索光轴中心，取残差最小者；模型 1 + a*r2 + b*r4。
    """
    height, width = background.shape
    sampled = background[::sample_step, ::sample_step]
    target = sampled.ravel()
    if fixed_center is not None:
        center = fixed_center
        design = _radial_design(
            sampled.shape, (center[0] / sample_step, center[1] / sample_step)
        )
        matrix = design.reshape(3, -1).T
        coeffs, _ = _irls_radial(matrix, target)
        params = {
            "center_x": float(center[0]),
            "center_y": float(center[1]),
            "coeffs_1_r2_r4": [float(v) for v in coeffs],
        }
        full_design = _radial_design(background.shape, center)
        field = np.tensordot(coeffs, full_design, axes=(0, 0))
        field = np.maximum(field, 1e-6)
        cx_i, cy_i = int(round(center[0])), int(round(center[1]))
        field = field / field[cy_i, cx_i]
        field = np.minimum(field, 1.0)
        return field, params

    cx_span = np.linspace(0.40 * width, 0.66 * width, search_grid)
    cy_span = np.linspace(0.32 * height, 0.58 * height, search_grid)
    best = None
    for cx in cx_span:
        for cy in cy_span:
            design = _radial_design(sampled.shape, (cx / sample_step, cy / sample_step))
            matrix = design.reshape(3, -1).T
            coeffs, residual = _irls_radial(matrix, target)
            if best is None or residual < best[0]:
                best = (residual, (float(cx), float(cy)), coeffs)
    _, center, coeffs = best
    full_design = _radial_design(background.shape, center)
    field = np.tensordot(coeffs, full_design, axes=(0, 0))
    field = np.maximum(field, 1e-6)
    # 归一：增益场中心为 1
    cx_i, cy_i = int(round(center[0])), int(round(center[1]))
    field = field / field[cy_i, cx_i]
    field = np.minimum(field, 1.0)  # 暗角只衰减不增强
    params = {
        "center_x": center[0],
        "center_y": center[1],
        "coeffs_1_r2_r4": [float(v) for v in coeffs],
    }
    return field, params


def estimate_shared_center(
    image_stack: np.ndarray, smooth_radius: int = 60
) -> tuple[float, float]:
    """序列级共享光轴中心估计（要求 1 的偏心暗角）。

    多焦面平均抵消各焦面离焦与随机结构，强平滑后暗角中心即照明峰值位置；
    再用 3x3 抛物线插值做亚像素精修。
    """
    averaged = np.mean(
        [_box_blur(image_stack[k].astype(np.float64), smooth_radius) for k in range(image_stack.shape[0])],
        axis=0,
    )
    height, width = averaged.shape
    my, mx = int(0.2 * height), int(0.2 * width)
    roi = averaged[my:int(0.8 * height), mx:int(0.8 * width)]
    py, px = np.unravel_index(np.argmax(roi), roi.shape)
    px += mx
    py += my

    def parabola(v_lo: float, v_mid: float, v_hi: float) -> float:
        denom = (v_lo - 2.0 * v_mid + v_hi)
        if abs(denom) < 1e-9:
            return 0.0
        return 0.5 * (v_lo - v_hi) / denom

    dx = parabola(averaged[py, px - 1], averaged[py, px], averaged[py, px + 1]) if 0 < px < width - 1 else 0.0
    dy = parabola(averaged[py - 1, px], averaged[py, px], averaged[py + 1, px]) if 0 < py < height - 1 else 0.0
    px = px + dx
    py = py + dy
    return float(px), float(py)


def _irls_radial(matrix: np.ndarray, target: np.ndarray, iterations: int = 6) -> tuple[np.ndarray, float]:
    """迭代加权最小二乘（Huber 权重），抑制切面/镶口离群结构对径向拟合的干扰。"""
    weights = np.ones_like(target)
    coeffs = np.zeros(matrix.shape[1])
    robust_scale = 1.0
    for _ in range(iterations):
        weighted = matrix * weights[:, None]
        coeffs, *_ = np.linalg.lstsq(weighted.T @ matrix, weighted.T @ target, rcond=None)
        residual = target - matrix @ coeffs
        robust_scale = float(np.median(np.abs(residual - np.median(residual))) + 1e-6)
        normalized = np.abs(residual) / (1.345 * robust_scale + 1e-6)
        weights = np.where(normalized <= 1.0, 1.0, 1.0 / normalized)
    final_residual = target - matrix @ coeffs
    score = float(np.sqrt(np.mean(weights * final_residual ** 2)))
    return coeffs, score


def estimate_and_correct(
    image_uint8: np.ndarray,
    true_peak: float,
    closing_radius: int = 25,
    cap_ratio: float = 1.2,
    background_smooth_radius: int = 60,
    fixed_center: tuple[float, float] | None = None,
) -> FlatFieldResult:
    """单焦面：闭运算提背景 -> 径向拟合 -> 增益限幅 -> 平场除法。

    增益上限 = 1 / (1 - cap_ratio * true_peak)，即不超过构造暗角真值峰值的 1.2 倍。
    """
    image = image_uint8.astype(np.float64)
    background = grayscale_closing(image, closing_radius)
    background_smoothed = _box_blur(background, background_smooth_radius)
    gain, params = fit_radial_gain(background_smoothed, fixed_center=fixed_center)

    max_attenuation = min(cap_ratio * float(true_peak), 0.95)
    gain_floor = 1.0 - max_attenuation
    gain_capped = np.clip(gain, gain_floor, 1.0)
    capped_pixels = int(np.count_nonzero(gain < gain_floor))

    corrected = image / gain_capped
    # 以中心均值对齐回原亮度量级，避免整体抬升
    h, w = image.shape
    center_slice = (slice(h // 2 - 8, h // 2 + 8), slice(w // 2 - 8, w // 2 + 8))
    scale = float(np.mean(image[center_slice]) / np.mean(corrected[center_slice]))
    corrected *= scale

    params.update(
        {
            "closing_radius": closing_radius,
        "background_smooth_radius": background_smooth_radius,
            "cap_ratio": cap_ratio,
            "true_peak": float(true_peak),
            "gain_floor": float(gain_floor),
            "capped_pixel_count": capped_pixels,
            "recentering_scale": scale,
        }
    )
    from .utils import to_uint8

    return FlatFieldResult(
        corrected=corrected,
        corrected_uint8=to_uint8(corrected),
        gain_estimate=gain_capped,
        background=background,
        params=params,
    )


def gain_field_error(estimated: np.ndarray, truth: np.ndarray) -> dict:
    """增益场偏差指标（验收：与构造真值核对）。"""
    diff = estimated - truth
    return {
        "rmse": float(np.sqrt(np.mean(diff ** 2))),
        "mae": float(np.mean(np.abs(diff))),
        "max_abs_error": float(np.max(np.abs(diff))),
        "mean_estimate": float(np.mean(estimated)),
        "mean_truth": float(np.mean(truth)),
    }
