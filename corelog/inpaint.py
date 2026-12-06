"""确定性补全：条件潜变量按预设步数调度逐格更新，解码为 RGB 后仅融合掩码内像素。"""

from __future__ import annotations

import numpy as np

from .conditions import TEXT_DIP_WEIGHT
from .generator import GRAIN_CLASSES, LAMBDA, box_blur
from .masks import mask_row_bands

CELL = 4            # 潜变量格尺寸（像素）
LATENT_C = 8        # 潜变量通道数
STEPS = 12          # 预设更新步数
COND_DIM = 48 + 16  # 结构 48 + 文本 16

_FIXED = np.random.RandomState(20261207)
A_MAT = _FIXED.normal(scale=0.25, size=(LATENT_C, LATENT_C))
B_MAT = _FIXED.normal(scale=0.45, size=(LATENT_C, COND_DIM))
DEC_MAT = _FIXED.normal(scale=0.5, size=(1, LATENT_C))


def _axial_blend(a_deg: float, b_deg: float, wb: float) -> float:
    """轴对称角度加权平均（wb 为 b 的权重）。"""
    ra, rb = np.deg2rad(2 * a_deg), np.deg2rad(2 * b_deg)
    s = (1 - wb) * np.sin(ra) + wb * np.sin(rb)
    c = (1 - wb) * np.cos(ra) + wb * np.cos(rb)
    return float(np.degrees(0.5 * np.arctan2(s, c)) % 180.0)


def band_orientations(h: int, theta_top: float, theta_bot: float) -> np.ndarray:
    """带内逐行方向：上半带取上邻居主方向、下半带取下邻居主方向，
    突变位置与生成器断层面一致（分段常值，避免剪切破坏方向场）。"""
    rows = np.full(h, theta_top, dtype=np.float64)
    rows[h // 2:] = theta_bot
    return rows


def _decode_band(h, w, z, theta_rows, grain_px, base_rgb, rng):
    """潜变量确定性解码为 RGB 带。"""
    yy, xx = np.mgrid[0:h, 0:w]
    theta = np.deg2rad(theta_rows)[:, None]
    phase = (-xx * np.sin(theta) + yy * np.cos(theta)) / LAMBDA
    stripe = 28.0 * np.sin(2.0 * np.pi * phase)
    noise = box_blur(rng.normal(0.0, 1.0, (h, w)), 2 * grain_px + 1)
    noise *= 12.0 / (noise.std() + 1e-9) * 0.35
    cell_rgb = (DEC_MAT @ z.reshape(-1, LATENT_C).T).T.reshape(
        h // CELL, w // CELL, 1
    )
    cell_rgb = np.kron(cell_rgb, np.ones((CELL, CELL, 3)))[:h, :w] * 8.0
    out = np.zeros((h, w, 3))
    for c in range(3):
        out[..., c] = base_rgb[c] + stripe + noise + cell_rgb[..., c]
    return np.clip(out, 0, 255).astype(np.uint8)


def inpaint_segment(image, mask, cond_latent, cond_angles, grain_px, base_rgb,
                    seed, seg_idx, steps=STEPS):
    """对分段内所有掩码条带执行补全。

    返回 (completed, bands)，bands 含每条带的区间、潜变量轨迹与最终潜变量。
    掩码外像素逐字节保持不变。
    """
    completed = image.copy()
    bands = []
    for band_idx, (y0, y1) in enumerate(mask_row_bands(mask)):
        h, w = y1 - y0, image.shape[1]
        rng = np.random.RandomState(seed * 100003 + seg_idx * 977 + band_idx * 31)
        z = rng.normal(0.0, 1.0, (h // CELL, w // CELL, LATENT_C))
        trajectory = [z.copy()]
        for t in range(steps):
            w_t = (t + 1) / steps * 0.35          # 调度权重
            sigma = 0.05 * (1.0 - t / steps)      # 递减噪声
            noise = rng.normal(0.0, sigma, z.shape)
            target = np.tanh(z @ A_MAT + cond_latent @ B_MAT)
            z = (1.0 - w_t) * z + w_t * target + noise
            trajectory.append(z.copy())
        theta_rows = band_orientations(h, cond_angles[0], cond_angles[1])
        patch = _decode_band(h, w, z, theta_rows, grain_px, base_rgb, rng)
        region = completed[y0:y1, :]
        band_mask = mask[y0:y1, :] > 0
        region[band_mask] = patch[band_mask]      # 仅融合掩码内像素
        completed[y0:y1, :] = region
        bands.append(
            {
                "band_index": band_idx,
                "y0": y0,
                "y1": y1,
                "latent_final": z.copy(),
                "trajectory": np.stack(trajectory),
            }
        )
    return completed, bands


def condition_angles(dom_above: float, dom_below: float, text_dip):
    """结构主方向与文本倾角融合为解码方向。

    邻居方向一致时文本权重取 TEXT_DIP_WEIGHT；邻居间存在构造突变时，
    单一文本倾角无法同时描述两盘，按突变幅度折减文本权重。"""
    if text_dip is None:
        return dom_above, dom_below
    diff = abs((dom_above - dom_below) % 180.0)
    diff = min(diff, 180.0 - diff)
    weight = TEXT_DIP_WEIGHT * (1.0 - min(diff, 45.0) / 45.0)
    top = _axial_blend(dom_above, text_dip, weight)
    bot = _axial_blend(dom_below, text_dip, weight)
    return top, bot


def grain_px_from_text(text: str) -> int:
    for name, px in GRAIN_CLASSES.items():
        if name in text:
            return px
    return 3


def base_rgb_from_text(text: str, fallback):
    from .generator import LITHOLOGIES

    for name, rgb in LITHOLOGIES.items():
        if name in text:
            return np.array(rgb, dtype=np.float64)
    return np.array(fallback, dtype=np.float64)
