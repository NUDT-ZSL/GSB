"""融合权重的结构张量各向异性平滑。

对权重图 ``w`` 计算结构张量

    J = G_σ (∇w ∇wᵀ) = [[Jxx, Jxy], [Jxy, Jyy]]   （坐标约定 x=列、y=行）

其最大特征值对应的特征方向为跨边缘的法向 ``e_n``，最小特征值对应沿结构
连续性的切向 ``e_t``（即“结构主方向”）。平滑核沿 ``e_t`` 拉长
（σ_parallel 大，沿边缘段平均权重、压制逐像素抖动），沿 ``e_n`` 压制
（σ_perp 小，保留跨边缘的权重分界，避免把声学彩色过渡带抹平进可见光
纹理区）。结构相干度不足的平坦/噪声区退化为小尺度各向同性高斯。

方向高斯通过枚举核偏移并对每个偏移向量化计算逐像素核权值实现，
无需额外依赖。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np

from .config import FusionConfig
from .filters import gaussian_blur, sobel_gradient


@dataclass
class StructureTensor:
    normal_x: np.ndarray  # 最大特征值方向（跨结构/法向），x 分量
    normal_y: np.ndarray
    tangent_x: np.ndarray  # 最小特征值方向（沿结构主方向/切向）
    tangent_y: np.ndarray
    coherence: np.ndarray
    lambda1: np.ndarray
    lambda2: np.ndarray
    orientation_deg: np.ndarray  # 切向相对 x 轴的角度（度）


def structure_tensor(w: np.ndarray, tensor_sigma: float) -> StructureTensor:
    w = np.asarray(w, dtype=np.float64)
    gx, gy = sobel_gradient(w)
    jxx = gaussian_blur(gx * gx, tensor_sigma)
    jyy = gaussian_blur(gy * gy, tensor_sigma)
    jxy = gaussian_blur(gx * gy, tensor_sigma)

    trace = jxx + jyy
    discriminant = np.sqrt(np.maximum(0.0, ((jxx - jyy) * 0.5) ** 2 + jxy ** 2))
    lambda1 = trace * 0.5 + discriminant  # 大特征值
    lambda2 = trace * 0.5 - discriminant  # 小特征值
    coherence = (lambda1 - lambda2) / np.maximum(lambda1 + lambda2, 1e-12)

    # 最大特征值（法向）方向角 alpha：tan(2α)=2Jxy/(Jxx-Jyy)
    alpha = 0.5 * np.arctan2(2.0 * jxy, jxx - jyy)
    normal_x = np.cos(alpha)
    normal_y = np.sin(alpha)
    tangent_x = -np.sin(alpha)
    tangent_y = np.cos(alpha)
    orientation_deg = np.degrees(np.arctan2(tangent_y, tangent_x))
    return StructureTensor(
        normal_x=normal_x,
        normal_y=normal_y,
        tangent_x=tangent_x,
        tangent_y=tangent_y,
        coherence=coherence,
        lambda1=lambda1,
        lambda2=lambda2,
        orientation_deg=orientation_deg,
    )


def anisotropic_smooth_weight(
    w: np.ndarray,
    config: FusionConfig,
    level: int = 0,
    tensor: StructureTensor | None = None,
) -> Tuple[np.ndarray, StructureTensor]:
    """对单级权重做方向自适应高斯平滑并裁剪回 [0,1]。"""
    w = np.asarray(w, dtype=np.float64)
    height, width = w.shape
    scale = 1.0 / (2 ** level)
    radius = max(1, int(round(config.aniso_radius * scale)))
    sigma_parallel = max(0.8, config.aniso_sigma_parallel * scale)
    sigma_perp = max(0.45, config.aniso_sigma_perp * scale)
    sigma_fallback = max(0.5, config.aniso_fallback_sigma * scale)
    tensor_sigma = max(0.6, config.aniso_tensor_sigma * scale)

    if tensor is None:
        tensor = structure_tensor(w, tensor_sigma)

    coherent = tensor.coherence >= config.aniso_coherence_floor
    wp = np.pad(w, radius, mode="edge")
    numerator = np.zeros_like(w)
    denominator = np.zeros_like(w)

    for oy in range(-radius, radius + 1):
        for ox in range(-radius, radius + 1):
            dx = float(ox)  # 列方向位移（x）
            dy = float(oy)  # 行方向位移（y）
            along_t = dx * tensor.tangent_x + dy * tensor.tangent_y
            along_n = dx * tensor.normal_x + dy * tensor.normal_y
            k_oriented = np.exp(
                -0.5 * ((along_t ** 2) / (sigma_parallel ** 2)
                        + (along_n ** 2) / (sigma_perp ** 2))
            )
            k_isotropic = np.exp(-0.5 * ((dx * dx + dy * dy) / (sigma_fallback ** 2)))
            kernel_weight = np.where(coherent, k_oriented, k_isotropic)
            shifted = wp[radius + oy:radius + oy + height, radius + ox:radius + ox + width]
            numerator += kernel_weight * shifted
            denominator += kernel_weight

    smoothed = numerator / np.maximum(denominator, 1e-12)
    return np.clip(smoothed, 0.0, 1.0), tensor


def smooth_all_weights(
    weights: List[np.ndarray], config: FusionConfig
) -> Tuple[List[np.ndarray], List[StructureTensor]]:
    smoothed: List[np.ndarray] = []
    tensors: List[StructureTensor] = []
    for level, w_a in enumerate(weights):
        w_s, tensor = anisotropic_smooth_weight(w_a, config, level=level)
        smoothed.append(w_s)
        tensors.append(tensor)
    return smoothed, tensors
