"""确定性分帧、窗口与重叠相加（COLA）校验。

帧坐标约定（业务输出的逐帧起止下标即此坐标）：

* 第 ``i`` 帧起点 ``start_i = i * frame_shift``；
* 帧跨度为 ``[start_i, start_i + frame_length)``，越界部分零填充；
* 帧数 ``F`` 取覆盖整段录音的最小数量，OLA 网格长度为
  ``grid = frame_length + (F - 1) * frame_shift``。

本工具采用 STFT 式双窗约定：分析窗 ``w`` 已作用于 FFT 前的帧样本，
ISTFT 后再乘同一形状的合成窗 ``w``，OLA 时逐采样除以
``D[t] = Σ_m w[j_m]²``。因此 COLA 条件是 ``D`` 在重叠内部为常数；
不满足时 :func:`check_ola_cola` 返回失败，流水线拒绝输出。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from .errors import ErrorCode, fail

WINDOW_SQRT_PERIODIC_HANN = "sqrt_periodic_hann"
WINDOW_PERIODIC_HANN = "periodic_hann"
WINDOW_RECTANGULAR = "rectangular"
WINDOW_HAMMING = "hamming"

WINDOW_FAMILIES = (
    WINDOW_SQRT_PERIODIC_HANN,
    WINDOW_PERIODIC_HANN,
    WINDOW_RECTANGULAR,
    WINDOW_HAMMING,
)


def periodic_hann(n: int) -> np.ndarray:
    """周期 Hann：``0.5(1 - cos(2π k / n))``，端点为 0。"""
    if n <= 0:
        raise ValueError("window length must be positive")
    k = np.arange(n, dtype=np.float64)
    return 0.5 * (1.0 - np.cos(2.0 * np.pi * k / n))


def sqrt_periodic_hann(n: int) -> np.ndarray:
    """周期 Hann 的平方根；其平方恰好是满足 50% 重叠 COLA 的周期 Hann。"""
    return np.sqrt(periodic_hann(n))


def rectangular(n: int) -> np.ndarray:
    return np.ones(n, dtype=np.float64)


def hamming(n: int) -> np.ndarray:
    return np.hamming(n).astype(np.float64)


WINDOW_FUNCTIONS: dict[str, Callable[[int], np.ndarray]] = {
    WINDOW_SQRT_PERIODIC_HANN: sqrt_periodic_hann,
    WINDOW_PERIODIC_HANN: periodic_hann,
    WINDOW_RECTANGULAR: rectangular,
    WINDOW_HAMMING: hamming,
}


def get_window(name: str, n: int) -> np.ndarray:
    if name not in WINDOW_FUNCTIONS:
        fail(
            ErrorCode.FRAME_PARAM_INVALID,
            f"未知窗口类型 {name!r}",
            location="frame_config.window",
            expected=list(WINDOW_FAMILIES),
            actual=name,
        )
    return WINDOW_FUNCTIONS[name](int(n))


def frame_starts(length: int, frame_length: int, frame_shift: int) -> np.ndarray:
    """返回覆盖长度为 ``length`` 的信号所需的全部帧起点。"""
    if length <= 0:
        fail(ErrorCode.FRAME_PARAM_INVALID, "录音采样数必须为正", location="audio.frame_count")
    if frame_length <= 0 or frame_shift <= 0:
        fail(
            ErrorCode.FRAME_PARAM_INVALID,
            "帧长与帧移必须为正整数",
            location="frame_config",
            actual={"frame_length": frame_length, "frame_shift": frame_shift},
        )
    if length <= frame_length:
        return np.array([0], dtype=np.int64)
    count = 1 + (length - frame_length + frame_shift - 1) // frame_shift
    return (np.arange(count, dtype=np.int64) * frame_shift)


def grid_length(frame_count: int, frame_length: int, frame_shift: int) -> int:
    return int(frame_length + (frame_count - 1) * frame_shift)


def extract_frames(samples: np.ndarray, starts: np.ndarray, frame_length: int) -> np.ndarray:
    """按起点抽取定长帧，越界部分零填充，返回 ``(F, N)``。"""
    n = int(frame_length)
    frames = np.zeros((len(starts), n), dtype=np.float64)
    total = len(samples)
    for i, start in enumerate(starts):
        start = int(start)
        if start >= total:
            continue
        end = min(start + n, total)
        frames[i, : end - start] = samples[start:end]
    return frames


@dataclass(frozen=True)
class ColaReport:
    window: str
    frame_length: int
    frame_shift: int
    cola_constant: float
    interior_min: float
    interior_max: float
    max_relative_deviation: float
    ok: bool
    reason: str


def check_ola_cola(
    window_name: str,
    frame_length: int,
    frame_shift: int,
    *,
    extra_frames: int = 8,
    tolerance: float = 1e-8,
) -> ColaReport:
    """校验 OLA 归一化分母 ``D = Σ w²`` 在重叠内部是否为常数。

    用 ``extra_frames`` 帧构造一段足够长的虚拟网格，取远离两端的
    内部采样统计波动。浮点误差量级（~1e-15）视为满足。
    """
    n = int(frame_length)
    h = int(frame_shift)
    window = get_window(window_name, n)
    product = window * window
    frame_count = extra_frames + 2
    grid = grid_length(frame_count, n, h)
    denominator = np.zeros(grid, dtype=np.float64)
    for i in range(frame_count):
        pos = i * h
        denominator[pos : pos + n] += product
    margin = n
    interior = denominator[margin : grid - margin]
    if interior.size == 0:
        interior = denominator
    cola_constant = float(np.median(interior))
    interior_min = float(interior.min())
    interior_max = float(interior.max())
    scale = max(abs(cola_constant), 1e-300)
    max_dev = float(np.max(np.abs(interior - cola_constant)) / scale)
    ok = max_dev <= tolerance and cola_constant > 0.0
    if ok:
        reason = (
            f"窗口 {window_name} 的 w² 重叠和在内部为常数 "
            f"D≈{cola_constant:.6f}，最大相对偏差 {max_dev:.2e} <= {tolerance:.0e}"
        )
    else:
        reason = (
            f"窗口 {window_name} 在帧长 {n}/帧移 {h} 下不满足 COLA："
            f"内部 D 范围 [{interior_min:.6g}, {interior_max:.6g}]，"
            f"相对波动 {max_dev:.3e} > {tolerance:.0e}；"
            "ISTFT 重叠相加无法无失真重建，拒绝输出。"
        )
    return ColaReport(
        window=window_name,
        frame_length=n,
        frame_shift=h,
        cola_constant=cola_constant,
        interior_min=interior_min,
        interior_max=interior_max,
        max_relative_deviation=max_dev,
        ok=ok,
        reason=reason,
    )


def assert_cola_ok(window_name: str, frame_length: int, frame_shift: int) -> ColaReport:
    report = check_ola_cola(window_name, frame_length, frame_shift)
    if not report.ok:
        fail(
            ErrorCode.COLA_FAIL,
            report.reason,
            location="frame_config.window/frame_length/frame_shift",
            expected="Σ w² 在重叠内部为常数（COLA）",
            actual={
                "max_relative_deviation": report.max_relative_deviation,
                "interior_min": report.interior_min,
                "interior_max": report.interior_max,
            },
        )
    return report
