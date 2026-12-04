"""按固定次序合成：平场背景 -> 重绘层 -> alpha 混合，并强制保护区约束。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .generator import Sample


@dataclass
class CompositeResult:
    composite: np.ndarray           # (H,W,3) uint8 正确次序合成图
    alpha_effective: np.ndarray     # (H,W) 保护区清零后实际生效的 alpha
    out_of_bounds: np.ndarray       # (K,2) 保护区内被清零的非零 alpha 像素
    n_out_of_bounds: int
    wrong_order_pixels: np.ndarray  # (K,2) 违序（重绘层直接覆盖保护区）像素
    n_wrong_order: int
    misordered_composite: np.ndarray # (H,W,3) uint8 含违序/渗色的对照合成图


def _repaint_rgb(sample: Sample) -> np.ndarray:
    """把反射率量纲的重绘层换算到 0-255 成像量纲。"""
    return np.clip(np.rint(sample.repaint_layer * sample.cfg.illuminance), 0, 255)


def composite(sample: Sample, flat_bg: np.ndarray, alpha: np.ndarray) -> CompositeResult:
    """flat_bg 为平场背景（uint8），alpha 为累积覆盖率图。"""
    protected = sample.protected_mask
    h, w = protected.shape

    # 保护区内任何非零 alpha 必须清零，并计入越界清单
    oob_mask = protected & (alpha > 0.0)
    out_of_bounds = np.argwhere(oob_mask)
    alpha_eff = np.where(protected, 0.0, alpha)
    alpha_eff = np.clip(alpha_eff, 0.0, 1.0)

    fg = _repaint_rgb(sample).astype(np.float64)
    bg = flat_bg.astype(np.float64)
    a3 = alpha_eff[..., None]

    # 正确次序：平场背景 -> 重绘层 -> alpha 混合
    comp = bg * (1.0 - a3) + fg * a3
    composite_img = np.clip(np.rint(comp), 0, 255).astype(np.uint8)

    # 违序对照：把重绘层直接覆盖到保护区（跳过 alpha 混合），并叠加注入渗色
    mis = composite_img.astype(np.float64).copy()
    wrong_mask = sample.wrong_order_truth.copy()
    mis[wrong_mask] = fg[wrong_mask]
    bleed = sample.bleed_truth
    # 渗色表现为保护区高饱和彩色毛边
    bleed_color = np.array([255.0, 64.0, 196.0])
    mis[bleed] = 0.5 * mis[bleed] + 0.5 * bleed_color
    misordered = np.clip(np.rint(mis), 0, 255).astype(np.uint8)
    wrong_order_pixels = np.argwhere(wrong_mask | bleed)

    return CompositeResult(
        composite=composite_img,
        alpha_effective=alpha_eff,
        out_of_bounds=out_of_bounds,
        n_out_of_bounds=int(out_of_bounds.shape[0]),
        wrong_order_pixels=wrong_order_pixels,
        n_wrong_order=int(wrong_order_pixels.shape[0]),
        misordered_composite=misordered,
    )
