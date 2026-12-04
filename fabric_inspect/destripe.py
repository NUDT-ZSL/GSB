"""频域陷波施加、逆变换还原与条纹残留幅值核查。"""

from __future__ import annotations

from typing import Dict, Optional, Sequence, Tuple

import numpy as np


def apply_notch(image: np.ndarray, mask_unshifted: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """对灰度图施加频域掩码并逆变换。

    返回 (去条纹浮点图(同 H×W), FFT 复数, 掩码后 FFT 复数)。
    掩码关于零频对称且输入为实图，逆变换虚部仅为浮点误差。
    """
    img = np.asarray(image, dtype=np.float64)
    fft = np.fft.fft2(img)
    filtered_fft = fft * np.asarray(mask_unshifted, dtype=np.float64)
    restored = np.fft.ifft2(filtered_fft).real
    return restored, fft, filtered_fft


def to_uint8_range(image_float: np.ndarray) -> np.ndarray:
    """还原为与原图一致的 8 位灰度值域 [0,255]。"""
    return np.clip(np.round(np.asarray(image_float, dtype=np.float64)), 0, 255).astype(np.uint8)


def fit_sinusoid_amplitude(
    image: np.ndarray,
    fy: float,
    fx: float,
    valid_mask: Optional[np.ndarray] = None,
) -> Tuple[float, float]:
    """在给定频率上最小二乘拟合 ``a cosφ + b sinφ + c``，返回 (幅值, 均值项)。

    ``valid_mask`` 为 True 的像素参与拟合（可用于排除疵点区域）。
    """
    img = np.asarray(image, dtype=np.float64)
    h, w = img.shape
    y = np.arange(h, dtype=np.float64)[:, None]
    x = np.arange(w, dtype=np.float64)[None, :]
    phase = 2.0 * np.pi * (fy * y + fx * x)
    design = np.stack([np.cos(phase).ravel(), np.sin(phase).ravel(),
                       np.ones(h * w, dtype=np.float64)], axis=1)
    target = img.ravel()
    if valid_mask is not None:
        selected = np.asarray(valid_mask, dtype=bool).ravel()
        design = design[selected]
        target = target[selected]
    coeff, *_ = np.linalg.lstsq(design, target, rcond=None)
    amplitude = float(np.hypot(coeff[0], coeff[1]))
    return amplitude, float(coeff[2])


def measure_residuals(
    input_image: np.ndarray,
    destriped_float: np.ndarray,
    analysis: Dict,
    harmonic_orders: Sequence[int],
    eval_valid_mask: Optional[np.ndarray] = None,
    residual_tol_gray: float = 1.0,
    residual_relative_tol: float = 0.05,
) -> Dict:
    """逐谐波统计去条纹前后的条纹残留幅值并给出充分抑制判定。

    任一频点残留超过 ``max(绝对阈值, 相对阈值×注入/检测幅值)`` 时，
    该频点标记为 ``insufficient_suppression``，由调用方写入报告与控制台告警。
    """
    main = analysis["main_peak"]
    fy0, fx0 = main["freq_cycles_per_px_yx"]
    checks = []
    warnings = []
    all_suppressed = True

    for order in harmonic_orders:
        fy, fx = fy0 * order, fx0 * order
        before, _ = fit_sinusoid_amplitude(input_image, fy, fx, eval_valid_mask)
        after, _ = fit_sinusoid_amplitude(destriped_float, fy, fx, eval_valid_mask)
        threshold = max(residual_tol_gray, residual_relative_tol * max(before, 1e-9))
        suppressed = after <= threshold
        if not suppressed:
            all_suppressed = False
            warnings.append(
                f"频点 order={order} freq=({fy:.6f},{fx:.6f}) 残留幅值 "
                f"{after:.3f} gray 超过阈值 {threshold:.3f} gray，未被充分抑制"
            )
        reduction_db = 20.0 * np.log10(max(before, 1e-9) / max(after, 1e-9))
        checks.append({
            "order": int(order),
            "freq_cycles_per_px_yx": [fy, fx],
            "residual_amplitude_before_gray": round(before, 4),
            "residual_amplitude_after_gray": round(after, 4),
            "threshold_gray": round(threshold, 4),
            "reduction_db": round(float(reduction_db), 2),
            "suppressed": bool(suppressed),
            "status": "suppressed" if suppressed else "insufficient_suppression",
        })

    max_after = max((c["residual_amplitude_after_gray"] for c in checks), default=0.0)
    return {
        "checks": checks,
        "all_suppressed": bool(all_suppressed),
        "max_residual_after_gray": round(max_after, 4),
        "warnings": warnings,
        "method": "在检测频率上对去条纹图做 cos/sin/常数 最小二乘拟合，取条纹分量幅值",
    }
