"""通用工具：路径、灰度级常量、序列化与可视化辅助。"""
from __future__ import annotations

import json
import os
from typing import Iterable

import numpy as np
from PIL import Image

GREY_MIN = 0
GREY_MAX = 255


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def to_uint8(image: np.ndarray) -> np.ndarray:
    """把浮点图像按四舍五入裁到整数有效灰度范围 [0,255]。"""
    clipped = np.clip(image, GREY_MIN, GREY_MAX)
    return np.rint(clipped).astype(np.uint8)


def save_png(image: np.ndarray, path: str) -> None:
    ensure_dir(os.path.dirname(path))
    if image.ndim == 3:
        save_rgb_png(image, path)
        return
    if image.dtype == np.uint8:
        arr = image
    elif image.dtype == bool:
        arr = image.astype(np.uint8) * GREY_MAX
    else:
        arr = to_uint8(image)
    Image.fromarray(arr, mode="L").save(path)


def load_png(path: str) -> np.ndarray:
    return np.asarray(Image.open(path).convert("L"), dtype=np.uint8)


def save_npy(array: np.ndarray, path: str) -> None:
    ensure_dir(os.path.dirname(path))
    np.save(path, np.asarray(array))


def save_json(payload: dict, path: str) -> None:
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def normalize_for_display(array: np.ndarray) -> np.ndarray:
    """线性拉伸到 0-255，供度量图/增益场可视化。"""
    arr = np.asarray(array, dtype=np.float64)
    lo, hi = float(arr.min()), float(arr.max())
    if hi - lo < 1e-12:
        return np.zeros_like(arr, dtype=np.uint8)
    return to_uint8((arr - lo) * (GREY_MAX / (hi - lo)))


def colorize_mask(base: np.ndarray, mask: np.ndarray, rgb=(255, 0, 0), alpha: float = 0.55) -> np.ndarray:
    """在灰度底图上叠加彩色掩码，返回 RGB uint8 图。"""
    base_u8 = base if base.dtype == np.uint8 else to_uint8(base)
    out = np.repeat(base_u8[:, :, None], 3, axis=2)
    m = np.asarray(mask, dtype=bool)
    out[m] = np.rint(alpha * np.array(rgb) + (1.0 - alpha) * out[m]).astype(np.uint8)
    return out


def save_rgb_png(image: np.ndarray, path: str) -> None:
    ensure_dir(os.path.dirname(path))
    Image.fromarray(image.astype(np.uint8), mode="RGB").save(path)


def write_csv(rows: Iterable[dict], fieldnames: list[str], path: str) -> None:
    ensure_dir(os.path.dirname(path))
    lines = [",".join(fieldnames)]
    for row in rows:
        lines.append(",".join(str(row.get(name, "")) for name in fieldnames))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
