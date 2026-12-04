"""图像/可视化辅助：灰度落盘、增益场伪彩色、真值/检测叠加图。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def to_uint8(arr: np.ndarray) -> np.ndarray:
    return np.clip(np.asarray(arr, dtype=np.float64), 0.0, 255.0).astype(np.uint8)


def save_gray(path: str | Path, arr: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(to_uint8(arr), mode="L").save(path)


_COLORMAP_STOPS = np.array([
    [0.00, 0, 0, 96],
    [0.18, 0, 70, 220],
    [0.38, 0, 220, 230],
    [0.55, 60, 235, 120],
    [0.72, 250, 230, 40],
    [0.88, 245, 120, 20],
    [1.00, 200, 20, 20],
], dtype=np.float64)


def colorize_map(values: np.ndarray, vmin: float | None = None,
                 vmax: float | None = None) -> np.ndarray:
    """把单通道场映射为 RGB 伪彩色（自研 jet 风格，无需 matplotlib）。"""
    arr = np.asarray(values, dtype=np.float64)
    if vmin is None:
        vmin = float(np.nanmin(arr))
    if vmax is None:
        vmax = float(np.nanmax(arr))
    if vmax - vmin < 1e-12:
        norm = np.zeros_like(arr)
    else:
        norm = np.clip((arr - vmin) / (vmax - vmin), 0.0, 1.0)
    rgb = np.zeros(arr.shape + (3,), dtype=np.uint8)
    for channel in range(3):
        stop_t = _COLORMAP_STOPS[:, 0]
        stop_c = _COLORMAP_STOPS[:, 1 + channel]
        rgb[..., channel] = np.clip(np.interp(norm, stop_t, stop_c), 0, 255).astype(np.uint8)
    return rgb


def save_color_map(path: str | Path, values: np.ndarray,
                   vmin: float | None = None, vmax: float | None = None,
                   colorbar: bool = True, title: str | None = None) -> None:
    """保存伪彩色场，可选右侧色标与标题（供 GUI/报告查看）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rgb = colorize_map(values, vmin, vmax)
    h, w = rgb.shape[:2]
    bar_w = 22 if colorbar else 0
    label_w = 56 if colorbar else 0
    title_h = 22 if title else 0
    canvas = Image.new("RGB", (w + bar_w + label_w + 8, h + title_h), (255, 255, 255))
    canvas.paste(Image.fromarray(rgb, mode="RGB"), (0, title_h))
    draw = ImageDraw.Draw(canvas)
    if title:
        try:
            font = ImageFont.load_default(size=14)
        except TypeError:  # 旧版 Pillow
            font = ImageFont.load_default()
        draw.text((6, 4), title, fill=(20, 20, 20), font=font)
    if colorbar:
        bar = Image.fromarray(colorize_map(np.linspace(0, 1, h)[:, None], 0.0, 1.0), mode="RGB")
        # 列向量按行映射得到自上而下 low→high 的色带，垂直翻转使顶部为高值
        bar = bar.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        bar = bar.resize((bar_w, h), Image.Resampling.NEAREST)
        bar_x = w + 6
        canvas.paste(bar, (bar_x, title_h))
        v_lo = float(np.nanmin(values)) if vmin is None else vmin
        v_hi = float(np.nanmax(values)) if vmax is None else vmax
        try:
            font = ImageFont.load_default(size=11)
        except TypeError:
            font = ImageFont.load_default()
        label_x = bar_x + bar_w + 8
        draw.text((label_x, title_h + 2), f"{v_hi:.2f}", fill=(0, 0, 0), font=font)
        draw.text((label_x, title_h + h - 14), f"{v_lo:.2f}", fill=(0, 0, 0), font=font)
    canvas.save(path)


def draw_regions(base_rgb: np.ndarray, boxes: Dict[str, Tuple[int, int, int, int]],
                 colors: Dict[str, Tuple[int, int, int]] | None = None) -> np.ndarray:
    img = Image.fromarray(base_rgb, mode="RGB")
    draw = ImageDraw.Draw(img)
    palette = colors or {
        "TL": (255, 80, 80), "TR": (255, 170, 40),
        "BL": (80, 220, 255), "BR": (180, 120, 255), "C": (90, 230, 120),
    }
    for name, (x0, y0, x1, y1) in boxes.items():
        color = palette.get(name, (255, 255, 255))
        draw.rectangle([x0, y0, x1, y1], outline=color, width=2)
        draw.text((x0 + 3, y0 + 2), name, fill=color)
    return np.asarray(img, dtype=np.uint8)


def save_overlay(path: str | Path, base_gray: np.ndarray,
                 truth_contours: Sequence[Sequence[Sequence[float]]],
                 normal_points: Sequence[Tuple[float, float, float]] | None = None,
                 region_boxes: Dict[str, Tuple[int, int, int, int]] | None = None,
                 detected_contours: Sequence[np.ndarray] | None = None) -> None:
    """生成核对叠加图：灰度底图 + 真值轮廓(绿) + 法向残差落点(红) + 分区框。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    base = to_uint8(base_gray)
    rgb = np.stack([base] * 3, axis=-1)
    if region_boxes:
        rgb = draw_regions(rgb, region_boxes)
    img = Image.fromarray(rgb, mode="RGB")
    draw = ImageDraw.Draw(img)
    for contour in truth_contours:
        pts = [(float(x), float(y)) for x, y in contour]
        if len(pts) >= 2:
            draw.line(pts + [pts[0]], fill=(0, 255, 0), width=1)
    if detected_contours:
        for contour in detected_contours:
            pts = [(float(x), float(y)) for x, y in np.asarray(contour).reshape(-1, 2)]
            if len(pts) >= 2:
                draw.line(pts + [pts[0]], fill=(255, 230, 0), width=1)
    if normal_points:
        for x, y, residual in normal_points:
            radius = 2 if abs(residual) < 1.5 else 3
            color = (255, 60, 60) if abs(residual) >= 2.0 else (255, 120, 200)
            draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=color)
    img.save(path)
