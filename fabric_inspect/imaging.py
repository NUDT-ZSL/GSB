"""图像读写、JSON 报告、形态学辅助与绘图字体工具（仅依赖 NumPy + Pillow）。"""

from __future__ import annotations

import json
import os
from typing import Any, Iterable, Optional

import numpy as np
from PIL import Image, ImageFont


CJK_FONT_CANDIDATES = [
    "/mnt/c/Windows/Fonts/Noto Sans SC (TrueType).otf",
    "/mnt/c/Windows/Fonts/Noto Sans SC Bold (TrueType).otf",
    "/mnt/c/Windows/Fonts/simhei.ttf",
    "/mnt/c/Windows/Fonts/msyh.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
]


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def save_gray_u8(array: np.ndarray, path: str) -> str:
    """把浮点/整数数组按灰度 8 位 PNG 写出，保持 H×W。"""
    arr = np.asarray(array)
    if arr.ndim != 2:
        raise ValueError(f"仅支持二维灰度图，收到 shape={arr.shape}")
    if np.issubdtype(arr.dtype, np.floating):
        arr = np.clip(np.round(arr), 0, 255).astype(np.uint8)
    else:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    Image.fromarray(arr, mode="L").save(path)
    return path


def load_gray_u8(path: str) -> np.ndarray:
    return np.asarray(Image.open(path).convert("L"), dtype=np.uint8)


def save_mask_png(mask: np.ndarray, path: str) -> str:
    """布尔/0-1 掩码写为 0/255 的 8 位灰度 PNG。"""
    arr = (np.asarray(mask) > 0).astype(np.uint8) * 255
    Image.fromarray(arr, mode="L").save(path)
    return path


def load_mask(path: str) -> np.ndarray:
    return load_gray_u8(path) > 127


def save_json(obj: Any, path: str, indent: int = 2) -> str:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=indent, default=_json_default)
    return path


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _json_default(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return str(value)


def dilate_mask(mask: np.ndarray, iterations: int = 1) -> np.ndarray:
    """四邻域膨胀，用于评估区域外扩与掩码边缘覆盖。"""
    result = np.asarray(mask, dtype=bool).copy()
    for _ in range(max(0, iterations)):
        grown = result.copy()
        grown[1:, :] |= result[:-1, :]
        grown[:-1, :] |= result[1:, :]
        grown[:, 1:] |= result[:, :-1]
        grown[:, :-1] |= result[:, 1:]
        result = grown
    return result


def find_cjk_font(size: int = 18, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = list(CJK_FONT_CANDIDATES)
    if bold:
        candidates = [
            "/mnt/c/Windows/Fonts/Noto Sans SC Bold (TrueType).otf",
            "/mnt/c/Windows/Fonts/msyhbd.ttc",
            "/mnt/c/Windows/Fonts/simhei.ttf",
        ] + candidates
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def gray_to_rgb(gray: np.ndarray) -> np.ndarray:
    gray = np.asarray(gray)
    if gray.dtype != np.uint8:
        gray = np.clip(np.round(gray), 0, 255).astype(np.uint8)
    return np.stack([gray, gray, gray], axis=-1)


def heatmap(err: np.ndarray, vmax: float = 16.0) -> np.ndarray:
    """把非负误差数组映射为蓝-青-黄-红的 RGB 热力图（uint8）。"""
    value = np.clip(np.asarray(err, dtype=np.float64) / max(vmax, 1e-9), 0.0, 1.0)
    channels = np.zeros((*value.shape, 3), dtype=np.float64)
    channels[..., 0] = np.clip(2.0 * value - 1.0, 0, 1)
    channels[..., 1] = np.where(value < 0.5, 2.0 * value, 2.0 - 2.0 * value)
    channels[..., 2] = np.clip(1.0 - 2.0 * value, 0, 1)
    return (np.clip(channels, 0, 1) * 255).astype(np.uint8)


def write_text_lines(lines: Iterable[str], path: str) -> str:
    text = "\n".join(lines) + "\n"
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path
