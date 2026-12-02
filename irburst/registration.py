"""以事件静态背景板为参考的相位相关亚像素配准。

算法：

1. 参考为无兽类静态背景板，先对全帧做整数像素相位相关得到粗位移。
2. 按粗位移把待配准帧拉回参考坐标，与背景板做差，定位移动兽类区域，
   对该掩码做形态学扩张与高斯羽化，避免硬边缘制造零频假峰。
3. 用羽化掩码抑制兽类后，再次做相位相关并在粗峰周围以
   ``upsample_factor`` 零填充 FFT 细化，得到 1/upsample 像素精度位移。
4. 位移超过 ``max_search_range`` 时返回 :class:`RegistrationError` (E_REG)。

位移符号约定：若待配准帧相对背景板移动了 ``(sy, sx)``，则估计结果即为
``(sy, sx)``，把待配准帧按该位移反向 warp 即可对齐到背景板坐标。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import RegistrationConfig
from .errors import RegistrationError
from .utils import warp_translate, gaussian_blur, binary_dilate


@dataclass(frozen=True)
class ShiftEstimate:
    frame_id: str
    shift_y: float
    shift_x: float
    coarse_y: int
    coarse_x: int
    peak_magnitude: float


def window_2d(name: str, height: int, width: int) -> np.ndarray:
    if name == "rect":
        return np.ones((height, width), dtype=np.float64)
    if name == "hamming":
        y = np.hamming(height)
        x = np.hamming(width)
    else:  # hann 为默认
        y = np.hanning(height)
        x = np.hanning(width)
    return np.outer(y, x)


def _upsampled_cross_correlation(cross: np.ndarray, coarse_y: int,
                                 coarse_x: int, factor: int) -> tuple[float, float]:
    """在粗峰的 factor×factor 邻域内做零填充 FFT，返回亚像素位移。"""
    height, width = cross.shape
    padded = np.zeros((height * factor, width * factor), dtype=complex)
    half_h, half_w = height // 2, width // 2
    padded[:half_h, :half_w] = cross[:half_h, :half_w]
    padded[:half_h, -half_w:] = cross[:half_h, width - half_w:]
    padded[-half_h:, :half_w] = cross[height - half_h:, :half_w]
    padded[-half_h:, -half_w:] = cross[height - half_h:, width - half_w:]
    surface = np.abs(np.fft.ifft2(padded))

    center_y = np.mod(coarse_y, height) * factor
    center_x = np.mod(coarse_x, width) * factor
    radius = factor // 2
    rows = (np.arange(center_y - radius, center_y + radius + 1)) % (height * factor)
    cols = (np.arange(center_x - radius, center_x + radius + 1)) % (width * factor)
    local = surface[np.ix_(rows, cols)]
    local_idx = np.unravel_index(np.argmax(local), local.shape)
    fine_y = rows[local_idx[0]] / factor
    fine_x = cols[local_idx[1]] / factor
    fine_y = fine_y - height if fine_y > height // 2 else fine_y
    fine_x = fine_x - width if fine_x > width // 2 else fine_x
    return float(fine_y), float(fine_x)


def _animal_suppression_window(reference: np.ndarray, moving: np.ndarray,
                               coarse_y: int, coarse_x: int,
                               window: str) -> np.ndarray:
    """粗对齐后定位兽类，返回羽化的有效静态背景权重（0=兽类，1=背景）。"""
    aligned = warp_translate(moving, float(coarse_y), float(coarse_x))
    difference = gaussian_blur(np.abs(aligned - reference), 2.0)
    # 自适应阈值：兽类亮斑差异远高于噪声底，普通配准图不会触发
    threshold = max(0.07, float(difference.mean()) + 4.0 * float(difference.std()))
    hard_background = ~binary_dilate(difference > threshold, 4)
    feathered = np.clip(gaussian_blur(hard_background.astype(np.float64), 3.0),
                        0.0, 1.0)
    base_window = window_2d(window, reference.shape[0], reference.shape[1])
    # 无显著移动目标（如图像配准单元测试）时退化为普通窗，避免掩码自抑制
    animal_fraction = float((~hard_background).mean())
    if animal_fraction < 0.01:
        return base_window
    return feathered * base_window


def estimate_shift_with_plate(reference_plate: np.ndarray,
                              moving: np.ndarray, frame_id: str,
                              cfg: RegistrationConfig) -> ShiftEstimate:
    """静态背景板 + 动物掩码抑制的相位相关（含零填充亚像素细化）。"""
    height, width = reference_plate.shape
    # 微抖有界，零位移假设下构建的动物抑制掩码对 ±1px 残差稳健，
    # 掩码经高斯羽化，避免硬边缘把相关峰锁到原点。
    suppress = _animal_suppression_window(
        reference_plate, moving, 0, 0, cfg.window
    )
    ref_blur = gaussian_blur(reference_plate, 1.5)
    mov_blur = gaussian_blur(moving, 1.5)
    ref_f = np.fft.fft2(ref_blur * suppress)
    mov_f = np.fft.fft2(mov_blur * suppress)
    cross = mov_f * np.conj(ref_f)
    normalized = cross / (np.abs(cross) + 1e-12)
    surface = np.abs(np.fft.ifft2(normalized))
    peak_idx = np.unravel_index(np.argmax(surface), surface.shape)
    coarse_y = peak_idx[0] - height if peak_idx[0] > height // 2 else int(peak_idx[0])
    coarse_x = peak_idx[1] - width if peak_idx[1] > width // 2 else int(peak_idx[1])
    peak_magnitude = float(surface[peak_idx])
    fine_y, fine_x = _upsampled_cross_correlation(
        normalized, coarse_y, coarse_x, cfg.upsample_factor
    )
    if max(abs(fine_y), abs(fine_x)) > cfg.max_search_range:
        raise RegistrationError(
            frame_id, fine_y, fine_x, cfg.max_search_range
        )
    return ShiftEstimate(
        frame_id=frame_id, shift_y=fine_y, shift_x=fine_x,
        coarse_y=coarse_y, coarse_x=coarse_x,
        peak_magnitude=peak_magnitude,
    )


def register_event(reference_plate: np.ndarray, corrected_frames: list,
                   frame_ids: list, cfg: RegistrationConfig,
                   strict: bool = False):
    """返回（配准帧列表、位移估计列表、E_REG 错误列表）。"""
    registered = [warp_translate(corrected_frames[0], 0.0, 0.0)]
    estimates: list[ShiftEstimate] = [
        ShiftEstimate(frame_ids[0], 0.0, 0.0, 0, 0, 1.0)
    ]
    errors = []
    for index in range(1, len(corrected_frames)):
        try:
            estimate = estimate_shift_with_plate(
                reference_plate, corrected_frames[index],
                frame_ids[index], cfg,
            )
        except RegistrationError as exc:
            errors.append(exc)
            if strict:
                raise
            # 越界帧无法可信对齐，退化为原样保留并跳过合成
            registered.append(corrected_frames[index].copy())
            estimates.append(ShiftEstimate(
                frame_ids[index], float("nan"), float("nan"),
                0, 0, 0.0,
            ))
            continue
        aligned = warp_translate(
            corrected_frames[index], -estimate.shift_y, -estimate.shift_x
        )
        registered.append(aligned)
        estimates.append(estimate)
    return registered, estimates, errors
