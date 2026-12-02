"""质量与焦点度量：不均匀度、拉普拉斯能量、梯度方向一致性、边缘清晰度。"""
from __future__ import annotations

import numpy as np


def fixed_region_mask(shape: tuple[int, int], margin_ratio: float = 0.12) -> np.ndarray:
    """所有焦面共用的固定评价区域（去掉最外圈边缘）。"""
    height, width = shape
    my, mx = int(height * margin_ratio), int(width * margin_ratio)
    mask = np.zeros(shape, dtype=bool)
    mask[my:height - my, mx:width - mx] = True
    return mask


def nonuniformity(image: np.ndarray, mask: np.ndarray | None = None) -> dict:
    """固定区域亮度标准差与极差（要求 2/5）。"""
    values = image if mask is None else image[mask]
    values = np.asarray(values, dtype=np.float64)
    return {
        "std": float(np.std(values)),
        "range": float(values.max() - values.min()),
        "mean": float(np.mean(values)),
        "pixel_count": int(values.size),
    }


def illumination_nonuniformity(
    image: np.ndarray, mask: np.ndarray | None = None, blur_radius: int = 70
) -> dict:
    """照明不均匀度：先大尺度平滑抑制切面纹理，再统计固定区域（要求 2/5）。

    直接统计原图会被 Voronoi 切面反射差异主导，无法反映暗角照明变化。
    """
    background = _box_blur(np.asarray(image, dtype=np.float64), blur_radius)
    return nonuniformity(background, mask)


def _box_blur(image: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return image.copy()
    padded = np.pad(image, radius, mode="reflect")
    integral = np.pad(padded, ((1, 0), (1, 0)), mode="constant").cumsum(0).cumsum(1)
    size = 2 * radius + 1
    total = (
        integral[size:, size:]
        - integral[:-size, size:]
        - integral[size:, :-size]
        + integral[:-size, :-size]
    )
    return total / (size * size)


def _gradients(image: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    gx = np.zeros_like(image)
    gy = np.zeros_like(image)
    gx[:, 1:-1] = (image[:, 2:] - image[:, :-2]) * 0.5
    gy[1:-1, :] = (image[2:, :] - image[:-2, :]) * 0.5
    return gx, gy


def laplacian_energy(image: np.ndarray, radius: int) -> np.ndarray:
    """窗口内拉普拉斯响应能量（四邻域离散拉普拉斯）。"""
    lap = np.zeros_like(image)
    lap[1:-1, 1:-1] = (
        image[:-2, 1:-1]
        + image[2:, 1:-1]
        + image[1:-1, :-2]
        + image[1:-1, 2:]
        - 4.0 * image[1:-1, 1:-1]
    )
    return _box_blur(lap * lap, radius)


def gradient_coherence(image: np.ndarray, radius: int) -> np.ndarray:
    """窗口内梯度方向一致性：结构张量最大特征占比，范围 0-1。"""
    gx, gy = _gradients(image)
    jxx = _box_blur(gx * gx, radius)
    jyy = _box_blur(gy * gy, radius)
    jxy = _box_blur(gx * gy, radius)
    trace = jxx + jyy + 1e-8
    diff = jxx - jyy
    discriminant = np.sqrt(0.25 * diff * diff + jxy * jxy)
    lambda1 = 0.5 * trace + discriminant
    return np.clip(lambda1 / trace, 0.0, 1.0)


def focus_measure(image: np.ndarray, radius: int) -> np.ndarray:
    """组合焦点度量 = 窗口拉普拉斯能量 × 梯度方向一致性（要求 3）。"""
    energy = laplacian_energy(image, radius)
    coherence = gradient_coherence(image, radius)
    # 归一能量到量级 0-1 再与一致性相乘
    reference = float(np.percentile(energy, 99.0)) + 1e-8
    return np.clip(energy / reference, 0.0, 1.0) * coherence


def gradient_magnitude(image: np.ndarray) -> np.ndarray:
    gx, gy = _gradients(image)
    return np.hypot(gx, gy)


def edge_sharpness(image: np.ndarray, edge_mask: np.ndarray) -> dict:
    """切面边缘清晰度：清晰参考图对应位置的梯度幅值统计（要求 5）。"""
    mag = gradient_magnitude(np.asarray(image, dtype=np.float64))
    edge_values = mag[edge_mask]
    return {
        "mean_gradient": float(np.mean(edge_values)),
        "p90_gradient": float(np.percentile(edge_values, 90.0)),
        "edge_pixel_count": int(edge_values.size),
    }
