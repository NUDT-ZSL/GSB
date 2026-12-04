"""图像读写、CSV/JSON 与稳定哈希等通用工具。"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


def load_rgb01(path: Path) -> np.ndarray:
    """读取 RGB 图像并归一化到 [0,1] float64，支持 8/16 位 PNG。"""
    with Image.open(path) as im:
        arr = np.asarray(im.convert("RGB"))
    max_value = float(np.iinfo(arr.dtype).max) if arr.dtype.kind == "u" else 255.0
    return arr.astype(np.float64) / max_value


def save_rgb_png(path: Path, arr: np.ndarray, bits: int = 8) -> None:
    """把 [0,1] 浮点 RGB 数组按声明位深饱和截断后保存为 PNG。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(arr, 0.0, 1.0)
    if bits == 16:
        scaled = np.rint(clipped * 65535.0).astype(np.uint16)
        Image.fromarray(scaled, mode="I;16").save(path)
    else:
        scaled = np.rint(clipped * 255.0).astype(np.uint8)
        Image.fromarray(scaled, mode="RGB").save(path)


def read_csv(path: Path) -> list[dict[str, str]]:
    with Path(path).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})


def load_json(path: Path) -> Any:
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def canonical_hash(payload: Any) -> str:
    """对 JSON 可序列化内容计算稳定哈希（排序键、无空白差异）。"""
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def quad_id(index: int) -> str:
    return f"Q{index:02d}"


def pair_id(left: str, right: str) -> str:
    return f"{left}_{right}"


def subpixel_lag(left_profile: np.ndarray, right_profile: np.ndarray,
                 max_lag: int) -> tuple[float, float]:
    """以互相关估计 right 相对 left 的位移，返回(带符号位移, 峰值相关系数)。

    正位移表示 right 的结构相对 left 向右平移。峰值附近做抛物线亚像素细化。
    """
    left = np.asarray(left_profile, dtype=np.float64)
    right = np.asarray(right_profile, dtype=np.float64)
    left = (left - left.mean()) / (left.std() + 1e-12)
    right = (right - right.mean()) / (right.std() + 1e-12)
    lags = np.arange(-max_lag, max_lag + 1)
    scores = np.empty(lags.size, dtype=np.float64)
    width = left.size
    for slot, lag in enumerate(lags):
        if lag >= 0:
            a = left[: width - lag]
            b = right[lag:]
        else:
            a = left[-lag:]
            b = right[: width + lag]
        scores[slot] = float(np.mean(a * b))
    best = int(np.argmax(scores))
    best_score = float(scores[best])
    if 0 < best < scores.size - 1:
        s0, s1, s2 = scores[best - 1], scores[best], scores[best + 1]
        denom = s0 - 2.0 * s1 + s2
        delta = 0.5 * (s0 - s2) / denom if abs(denom) > 1e-12 else 0.0
        delta = float(np.clip(delta, -1.0, 1.0))
    else:
        delta = 0.0
    return float(lags[best] + delta), best_score


def horizontal_strip_shift(left_strip: np.ndarray, right_strip: np.ndarray,
                           max_lag: int) -> tuple[float, float]:
    """对两条等宽二维条带（H x W x 3）估计 right 相对 left 的水平位移。

    采用逐 lag 的归一化互相关（像素展平后去均值），
    并裁掉两端受边界影响的列，保证每个 lag 比较相同物理宽度。
    """
    left_lum = np.asarray(left_strip, dtype=np.float64).mean(axis=2)
    right_lum = np.asarray(right_strip, dtype=np.float64).mean(axis=2)
    height, width = left_lum.shape
    margin = min(max_lag, width // 4)
    core_left = left_lum[:, margin:width - margin]
    core_right = right_lum[:, margin:width - margin]
    lags = np.arange(-max_lag, max_lag + 1)
    scores = np.empty(lags.size, dtype=np.float64)
    for slot, lag in enumerate(lags):
        shifted = np.roll(core_right, lag, axis=1)
        if lag > 0:
            valid = slice(lag, None)
        elif lag < 0:
            valid = slice(None, lag)
        else:
            valid = slice(None)
        a = core_left[:, valid]
        b = shifted[:, valid]
        a = (a - a.mean()) / (a.std() + 1e-12)
        b = (b - b.mean()) / (b.std() + 1e-12)
        scores[slot] = float(np.mean(a * b))
    best = int(np.argmax(scores))
    best_score = float(scores[best])
    if 0 < best < scores.size - 1:
        s0, s1, s2 = scores[best - 1], scores[best], scores[best + 1]
        denom = s0 - 2.0 * s1 + s2
        delta = float(np.clip(0.5 * (s0 - s2) / denom, -1.0, 1.0)) \
            if abs(denom) > 1e-12 else 0.0
    else:
        delta = 0.0
    return float(lags[best] + delta), best_score
