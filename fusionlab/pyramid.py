"""一致边界/尺寸约定的 Burt-Adelson 拉普拉斯金字塔。

尺寸约定：输入边长需能被 ``2 ** levels`` 整除（默认 256 与 4 级 →
256,128,64,32,16）。
边界约定：reduce/expand 的卷积均使用边缘复制填充（见 ``filters``）。

重构无误差保证：细节层定义为

    D_l = A_l - Expand(A_{l+1})

因此任意一级都有 ``A_l = D_l + Expand(A_{l+1})``，这是定义级恒等式，
浮点误差仅在 1e-15 量级；顶层近似 + 全部细节可递归恢复 A_0。
"""
from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

import numpy as np

from .filters import conv1d_same

BURT_KERNEL = np.array([1.0, 4.0, 6.0, 4.0, 1.0], dtype=np.float64) / 16.0


def _spatial_smooth(a: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    out = conv1d_same(a, kernel, axis=0)
    out = conv1d_same(out, kernel, axis=1)
    return out


def reduce_layer(a: np.ndarray) -> np.ndarray:
    """REDUCE：5 抽头加权平滑后偶数下标 2 倍下采样。"""
    smoothed = _spatial_smooth(np.asarray(a, dtype=np.float64), BURT_KERNEL)
    return smoothed[::2, ::2, ...]


def expand_layer(a: np.ndarray, out_shape: Tuple[int, ...] | None = None) -> np.ndarray:
    """EXPAND：偶数位置零插入后用 2 倍核做同尺寸插值平滑。

    核乘 2 使偶数样本处保留约 3/4 中心权重、奇数样本处为相邻均值，
    得到合理的插值近似；精确重构不依赖滤波器组的完美重构性质，
    因为细节层是按本函数的 Expand 结果直接定义的差值。
    """
    a = np.asarray(a, dtype=np.float64)
    if a.ndim == 2:
        height, width = a.shape
        up = np.zeros((2 * height, 2 * width), dtype=np.float64)
        up[0::2, 0::2] = a
    elif a.ndim == 3:
        height, width, channels = a.shape
        up = np.zeros((2 * height, 2 * width, channels), dtype=np.float64)
        up[0::2, 0::2, :] = a
    else:
        raise ValueError(f"不支持的数组维度: {a.ndim}")
    expanded = _spatial_smooth(up, 2.0 * BURT_KERNEL)
    if out_shape is not None and expanded.shape != out_shape:
        if expanded.shape[:2] == out_shape[:2]:
            expanded = expanded[: out_shape[0], : out_shape[1], ...]
        else:
            raise ValueError(f"Expand 输出尺寸 {expanded.shape} 与目标 {out_shape} 不一致")
    return expanded


def expected_sizes(size: int, levels: int) -> Dict[int, Tuple[int, int]]:
    """返回各级近似层预期尺寸 ``{level: (H, W)}``，level 0 为原图。"""
    sizes: Dict[int, Tuple[int, int]] = {}
    current = size
    for level in range(levels + 1):
        if current < 1:
            raise ValueError(f"级数 {levels} 超出尺寸 {size} 可承受范围")
        sizes[level] = (current, current)
        current //= 2
    return sizes


def build_pyramid(image: np.ndarray, levels: int) -> Tuple[List[np.ndarray], List[np.ndarray]]:
    """构建拉普拉斯金字塔。

    返回 ``(approx, details)``：
    - ``approx[l]``：第 l 级高斯近似层，l=0 为输入；
    - ``details[l]``：第 l 级拉普拉斯细节 D_l，l=0..levels-1；
    - ``approx[levels]``：顶层粗近似。
    """
    image = np.asarray(image, dtype=np.float64)
    if image.ndim not in (2, 3):
        raise ValueError("金字塔输入必须是 HxW 或 HxWxC")
    height = image.shape[0]
    if height % (2 ** levels) != 0 or image.shape[1] % (2 ** levels) != 0:
        raise ValueError(f"尺寸 {image.shape[:2]} 不能被 2^{levels} 整除")

    approx: List[np.ndarray] = [image.copy()]
    for _ in range(levels):
        approx.append(reduce_layer(approx[-1]))

    details: List[np.ndarray] = []
    for level in range(levels):
        expanded = expand_layer(approx[level + 1], out_shape=approx[level].shape)
        details.append(approx[level] - expanded)
    return approx, details


def reconstruct_from_top(top_approx: np.ndarray, details: Sequence[np.ndarray]) -> np.ndarray:
    """从顶层近似与全部细节逐级重构回第 0 级。"""
    current = np.asarray(top_approx, dtype=np.float64)
    for detail in reversed(details):
        current = np.asarray(detail, dtype=np.float64) + expand_layer(current, out_shape=detail.shape)
    return current


def reconstruct_level(approx_next: np.ndarray, detail: np.ndarray) -> np.ndarray:
    """任意一级：由上一级近似 ``approx[l+1]`` 与细节 ``D_l`` 重构 ``A_l``。"""
    return np.asarray(detail, dtype=np.float64) + expand_layer(
        np.asarray(approx_next, dtype=np.float64), out_shape=detail.shape
    )


def exactness_report(
    approx: Sequence[np.ndarray], details: Sequence[np.ndarray]
) -> Dict[str, object]:
    """核验每一级恒等式与全图重构误差（最大绝对误差）。"""
    per_level: List[Dict[str, float | int]] = []
    for level, detail in enumerate(details):
        rebuilt = reconstruct_level(approx[level + 1], detail)
        error = float(np.max(np.abs(rebuilt - approx[level])))
        per_level.append({"level": level, "max_abs_error": error, "pixels": int(detail.size)})

    full = reconstruct_from_top(approx[len(details)], details)
    full_error = float(np.max(np.abs(full - approx[0])))
    return {
        "per_level": per_level,
        "full_reconstruction_max_abs_error": full_error,
        "all_levels_exact": all(row["max_abs_error"] < 1e-10 for row in per_level)
        and full_error < 1e-10,
    }
