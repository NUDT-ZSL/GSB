"""运动残差分割与去拖影关键帧合成。

1. 配准后逐帧相对参考帧计算局部残差，高斯平滑后阈值化得到移动兽类掩码，
   再做形态学闭运算、连通域过滤，剔除孤立热噪声。
2. 背景区域对全部配准帧做多帧均值降噪。
3. 兽类区域只取掩码内拉普拉斯方差（清晰度）最高的单帧，做边缘锐化，
   并用增益场做残余暗角补偿，最后用羽化掩码贴回降噪背景。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import CompositeConfig
from .utils import (
    gaussian_blur, binary_dilate, binary_erode,
    connected_components, laplacian_variance, mean_snr,
)


@dataclass(frozen=True)
class FrameMetric:
    frame_id: str
    sharpness: float
    snr: float
    mask_pixels: int


def residual_mask(reference: np.ndarray, registered: list,
                  cfg: CompositeConfig) -> np.ndarray:
    """对全部配准帧的绝对残差做累积平滑与阈值分割。"""
    accum = np.zeros_like(reference)
    for frame in registered:
        residual = np.abs(frame - reference)
        accum += gaussian_blur(residual, cfg.residual_sigma)
    accum /= len(registered)
    normalized = accum / (accum.max() + 1e-12)
    mask = normalized > cfg.residual_threshold
    mask = binary_dilate(mask, cfg.mask_dilate_radius)
    mask = binary_erode(mask, cfg.mask_dilate_radius)
    labels, count = connected_components(mask)
    cleaned = np.zeros_like(mask)
    for label in range(1, count + 1):
        component = labels == label
        if int(component.sum()) >= cfg.mask_min_area:
            cleaned |= component
    return cleaned


def _feather(mask: np.ndarray, radius: int) -> np.ndarray:
    soft = gaussian_blur(mask.astype(np.float64), float(radius))
    return np.clip(soft, 0.0, 1.0)


def _sharpen(frame: np.ndarray, amount: float) -> np.ndarray:
    blur = gaussian_blur(frame, 1.0)
    highpass = frame - blur
    return np.clip(frame + amount * highpass, 0.0, 1.0)


def iou(mask_a: np.ndarray, mask_b: np.ndarray) -> float:
    union = np.logical_or(mask_a, mask_b).sum()
    if union == 0:
        return 0.0
    return float(np.logical_and(mask_a, mask_b).sum() / union)


def composite_keyframe(registered: list, frame_ids: list,
                       gain_field: np.ndarray,
                       cfg: CompositeConfig) -> dict:
    reference = registered[0]
    mask = residual_mask(reference, registered, cfg)
    background = np.mean(np.stack(registered, axis=0), axis=0)

    # 兽类区域逐帧清晰度，选择最清晰单帧
    metrics: list[FrameMetric] = []
    best_index = 0
    best_sharpness = -1.0
    for index, frame in enumerate(registered):
        sharpness = laplacian_variance(frame, mask)
        snr = mean_snr(frame, mask)
        metrics.append(FrameMetric(
            frame_id=frame_ids[index], sharpness=sharpness,
            snr=snr, mask_pixels=int(mask.sum()),
        ))
        if sharpness > best_sharpness:
            best_sharpness = sharpness
            best_index = index

    sharp_frame = registered[best_index]
    # 残余暗角补偿：兽类区域按增益场再归一化一次
    compensated = np.clip(sharp_frame * gain_field / gain_field.mean(), 0.0, 1.0)
    sharpened = _sharpen(compensated, cfg.sharpen_amount)

    alpha = _feather(mask, cfg.feather_radius)
    keyframe = background * (1.0 - alpha) + sharpened * alpha
    keyframe = np.clip(keyframe, 0.0, 1.0)
    return {
        "keyframe": keyframe,
        "mask": mask,
        "background": background,
        "best_frame_id": frame_ids[best_index],
        "best_index": best_index,
        "metrics": metrics,
    }
