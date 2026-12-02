"""纯函数基础工具：图像 IO、滤波、形态学、亚像素平移、哈希与确定性序列化。

所有函数都不使用系统时间、随机数或哈希随机化，保证跨进程重放逐字节一致。
"""

from __future__ import annotations

import hashlib
import json
import os

import numpy as np
from PIL import Image


# --------------------------------------------------------------------------
# 序列化
# --------------------------------------------------------------------------
def to_uint8(frame: np.ndarray) -> np.ndarray:
    """把 [0,1] 浮点帧确定性地量化为 uint8（四舍五入 + 截断）。"""
    clipped = np.clip(frame, 0.0, 1.0)
    return np.floor(clipped * 255.0 + 0.5).astype(np.uint8)


def save_png(path: str, frame_u8: np.ndarray) -> None:
    """无时间戳、固定压缩级别的灰度 PNG，保证字节可复现。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    img = Image.fromarray(np.asarray(frame_u8, dtype=np.uint8), mode="L")
    img.save(path, format="PNG", optimize=False, compress_level=6)


def load_png(path: str) -> np.ndarray:
    return np.asarray(Image.open(path), dtype=np.uint8)


def write_json(path: str, payload) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    text = json_dumps(payload)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def json_dumps(payload) -> str:
    """排序键、固定分隔符、统一浮点舍入的确定性 JSON。"""
    return json.dumps(_json_clean(payload), sort_keys=True, indent=2,
                      ensure_ascii=False, separators=(",", ": ")) + "\n"


def _json_clean(value):
    if isinstance(value, dict):
        return {str(k): _json_clean(v) for k, v in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_json_clean(v) for v in value]
    if isinstance(value, (np.floating,)):
        return round(float(value), 6)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, np.ndarray):
        return [_json_clean(v) for v in value.tolist()]
    if isinstance(value, float):
        return round(value, 6)
    return value


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_array(frame: np.ndarray) -> str:
    return sha256_bytes(np.ascontiguousarray(frame).tobytes())


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# 滤波与形态学
# --------------------------------------------------------------------------
def gaussian_kernel1d(sigma: float) -> np.ndarray:
    radius = max(1, int(4.0 * sigma + 0.5))
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(x * x) / (2.0 * sigma * sigma))
    return kernel / kernel.sum()


def gaussian_blur(frame: np.ndarray, sigma: float) -> np.ndarray:
    """可分离高斯模糊，边缘用边界值外延填充，避免反射填充衰减二次项。"""
    if sigma <= 0:
        return frame.astype(np.float64, copy=True)
    kernel = gaussian_kernel1d(float(sigma))
    radius = len(kernel) // 2
    out = np.zeros_like(frame, dtype=np.float64)
    padded = np.pad(frame, ((radius, radius), (0, 0)), mode="edge")
    for i, weight in enumerate(kernel):
        out += weight * padded[i:i + frame.shape[0], :]
    out2 = np.zeros_like(out)
    padded = np.pad(out, ((0, 0), (radius, radius)), mode="edge")
    for j, weight in enumerate(kernel):
        out2 += weight * padded[:, j:j + frame.shape[1]]
    return out2


def _disk(radius: int) -> np.ndarray:
    yy, xx = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    return (yy * yy + xx * xx) <= radius * radius


def binary_dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask.copy()
    kernel = _disk(radius)
    padded = np.pad(mask.astype(np.uint8), radius, mode="constant")
    out = np.zeros_like(mask, dtype=bool)
    for dy in range(kernel.shape[0]):
        for dx in range(kernel.shape[1]):
            if kernel[dy, dx]:
                out |= padded[dy:dy + mask.shape[0],
                              dx:dx + mask.shape[1]].astype(bool)
    return out


def binary_erode(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask.copy()
    kernel = _disk(radius)
    padded = np.pad(mask.astype(np.uint8), radius, mode="constant")
    out = np.ones_like(mask, dtype=bool)
    for dy in range(kernel.shape[0]):
        for dx in range(kernel.shape[1]):
            if kernel[dy, dx]:
                out &= padded[dy:dy + mask.shape[0],
                              dx:dx + mask.shape[1]].astype(bool)
    return out


def connected_components(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """确定性两遍连通域标记（4 邻域），标签按扫描顺序分配。"""
    labels = np.zeros(mask.shape, dtype=np.int32)
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != x:
            parent[x], x = root, parent[x]
        return root

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    next_label = 1
    for y in range(mask.shape[0]):
        for x in range(mask.shape[1]):
            if not mask[y, x]:
                continue
            neighbors = []
            if y > 0 and labels[y - 1, x]:
                neighbors.append(labels[y - 1, x])
            if x > 0 and labels[y, x - 1]:
                neighbors.append(labels[y, x - 1])
            if not neighbors:
                labels[y, x] = next_label
                parent[next_label] = next_label
                next_label += 1
            else:
                root = min(find(n) for n in neighbors)
                labels[y, x] = root
                for n in neighbors:
                    union(root, n)

    remap = {}
    out = np.zeros_like(labels)
    new_id = 1
    for y in range(mask.shape[0]):
        for x in range(mask.shape[1]):
            if labels[y, x] == 0:
                continue
            root = find(labels[y, x])
            if root not in remap:
                remap[root] = new_id
                new_id += 1
            out[y, x] = remap[root]
    return out, new_id - 1


# --------------------------------------------------------------------------
# 亚像素平移（双线性，边界复制），符号约定见 registration 模块
# --------------------------------------------------------------------------
def warp_translate(frame: np.ndarray, shift_y: float,
                   shift_x: float) -> np.ndarray:
    """返回内容平移 (shift_y, shift_x) 后的帧；边界复制填充。"""
    height, width = frame.shape
    src_y = np.clip(np.arange(height, dtype=np.float64) - shift_y,
                    0, height - 1)
    src_x = np.clip(np.arange(width, dtype=np.float64) - shift_x,
                    0, width - 1)
    y0 = np.floor(src_y).astype(np.int64)
    x0 = np.floor(src_x).astype(np.int64)
    y1 = np.clip(y0 + 1, 0, height - 1)
    x1 = np.clip(x0 + 1, 0, width - 1)
    fy = (src_y - y0)[:, None]
    fx = (src_x - x0)[None, :]
    return (
        frame[np.ix_(y0, x0)] * (1 - fy) * (1 - fx)
        + frame[np.ix_(y1, x0)] * fy * (1 - fx)
        + frame[np.ix_(y0, x1)] * (1 - fy) * fx
        + frame[np.ix_(y1, x1)] * fy * fx
    )


def laplacian_variance(frame: np.ndarray, mask: np.ndarray | None = None) -> float:
    """局部清晰度指标：拉普拉斯响应方差（区域越大、边缘越锐则越高）。"""
    lap = (
        -4.0 * frame
        + np.roll(frame, 1, axis=0) + np.roll(frame, -1, axis=0)
        + np.roll(frame, 1, axis=1) + np.roll(frame, -1, axis=1)
    )
    if mask is not None and mask.any():
        values = lap[mask]
    else:
        values = lap.ravel()
    if values.size < 2:
        return 0.0
    return float(np.var(values))


def mean_snr(frame: np.ndarray, mask: np.ndarray) -> float:
    """兽类区域相对邻域背景的对比度信噪比。"""
    if not mask.any():
        return 0.0
    animal = frame[mask]
    background = frame[~binary_dilate(mask, 4)]
    if background.size < 2:
        background = frame.ravel()
    noise = float(np.std(background))
    if noise <= 1e-9:
        return 0.0
    return float((np.mean(animal) - np.mean(background)) / noise)
