"""检测曲线侧的干扰分离。

NMF 在采样通道录音的时频谱上给出设备噪声掩码与异常声事件区间；
曲线侧据此做：
1. 中值基线 + 稳健 MAD 残差识别泵脉冲/气泡尖峰等离群样本并替换；
    2. 在异常声事件区间内叠加更强的局部平滑（边缘余弦渐变），
       抑制气泡破裂造成的密集毛刺，同时尽量保留区间外真实峰形。
    全局滑动平滑由峰读数模块在分离前后统一执行，保证漂移可比。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.signal import medfilt

from .peaks import smooth_signal


@dataclass
class CurveSeparation:
    y_separated: np.ndarray
    outlier_mask: np.ndarray
    n_outliers: int
    noise_sigma_raw: float
    noise_sigma_separated: float
    event_weight: np.ndarray


def infer_fs(t: np.ndarray) -> float:
    diff = np.diff(np.asarray(t, dtype=np.float64))
    dt = float(np.median(diff)) if len(diff) else 1.0 / 50.0
    return 1.0 / dt if dt > 0 else 50.0


def robust_noise_sigma(y: np.ndarray, t: np.ndarray | None = None,
                       trend_window_s: float = 2.0) -> float:
    """以宽窗平滑趋势的残差 RMS 估计噪声水平（对尖峰敏感，用于 SNR）。"""

    fs = infer_fs(t) if t is not None else 50.0
    trend = smooth_signal(y, fs, trend_window_s, 3)
    residual = np.asarray(y, dtype=np.float64) - trend
    return float(np.sqrt(np.mean(residual ** 2)))


def _odd(value: int) -> int:
    return value if value % 2 == 1 else value + 1


def _event_weight_curve(t: np.ndarray, event_intervals: list[dict],
                        ramp_s: float = 0.25) -> np.ndarray:
    """构造曲线样本上的事件平滑权重 [0,1]，区间内为 1，边缘余弦渐变。"""

    weight = np.zeros_like(t, dtype=np.float64)
    for interval in event_intervals:
        start = float(interval.get("start_s", interval.get("start", 0.0)))
        end = float(interval.get("end_s", interval.get("end", 0.0)))
        inside = (t >= start) & (t <= end)
        weight[inside] = 1.0
        left = (t >= start - ramp_s) & (t < start)
        if np.any(left):
            u = np.clip((t[left] - (start - ramp_s)) / ramp_s, 0.0, 1.0)
            weight[left] = np.maximum(weight[left], 0.5 * (1.0 - np.cos(np.pi * u)))
        right = (t > end) & (t <= end + ramp_s)
        if np.any(right):
            u = np.clip((t[right] - end) / ramp_s, 0.0, 1.0)
            weight[right] = np.maximum(weight[right], 0.5 * (1.0 + np.cos(np.pi * u)))
    return np.clip(weight, 0.0, 1.0)


def separate_curve(
    t: np.ndarray,
    y_raw: np.ndarray,
    *,
    event_intervals: list[dict] | None = None,
    smooth_window_s: float = 0.24,
    polyorder: int = 3,
    spike_median_window_s: float = 0.30,
    spike_sigma: float = 6.0,
    event_smooth_window_s: float = 0.60,
) -> CurveSeparation:
    """返回分离后的曲线与诊断量。"""

    t = np.asarray(t, dtype=np.float64)
    y = np.asarray(y_raw, dtype=np.float64).copy()
    fs = infer_fs(t)
    n = len(y)

    median_kernel = _odd(max(5, int(round(spike_median_window_s * fs))))
    median_kernel = min(median_kernel, n if n % 2 == 1 else n - 1)
    baseline_median = medfilt(y, kernel_size=median_kernel)
    residual = y - baseline_median
    center = float(np.median(residual))
    mad = float(np.median(np.abs(residual - center)))
    sigma_robust = 1.4826 * mad + 1e-9
    outlier_mask = np.abs(residual - center) > spike_sigma * sigma_robust
    y_fixed = y.copy()
    y_fixed[outlier_mask] = baseline_median[outlier_mask]

    y_heavy = smooth_signal(y_fixed, fs, event_smooth_window_s, polyorder)
    event_weight = _event_weight_curve(t, event_intervals or [])
    y_separated = (1.0 - event_weight) * y_fixed + event_weight * y_heavy

    noise_raw = robust_noise_sigma(y, t)
    noise_sep = robust_noise_sigma(y_separated, t)
    return CurveSeparation(
        y_separated=y_separated,
        outlier_mask=outlier_mask,
        n_outliers=int(np.count_nonzero(outlier_mask)),
        noise_sigma_raw=noise_raw,
        noise_sigma_separated=noise_sep,
        event_weight=event_weight,
    )
