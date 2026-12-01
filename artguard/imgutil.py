"""图像读写与轻量连通域/形态学工具（Pillow + NumPy）。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter


def load_rgb(path: str | Path) -> np.ndarray:
    img = Image.open(path).convert("RGB")
    return np.asarray(img, dtype=np.uint8)


def load_gray(path: str | Path) -> np.ndarray:
    img = Image.open(path).convert("L")
    return np.asarray(img, dtype=np.uint8)


def save_rgb(array: np.ndarray, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.clip(array, 0, 255).astype(np.uint8), mode="RGB").save(path, format="PNG")
    return path


def to_gray(rgb: np.ndarray) -> np.ndarray:
    arr = rgb.astype(np.float32)
    return (0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]).astype(np.float32)


def gaussian_blur(gray: np.ndarray, radius: float = 1.2) -> np.ndarray:
    img = Image.fromarray(np.clip(gray, 0, 255).astype(np.uint8), mode="L")
    return np.asarray(img.filter(ImageFilter.GaussianBlur(radius=radius)), dtype=np.float32)


def binary_erode(mask: np.ndarray, iterations: int = 1) -> np.ndarray:
    out = mask.astype(bool)
    for _ in range(max(1, iterations)):
        padded = np.pad(out, 1, mode="constant", constant_values=False)
        acc = np.ones_like(out, dtype=bool)
        for dy in range(3):
            for dx in range(3):
                acc &= padded[dy : dy + out.shape[0], dx : dx + out.shape[1]]
        out = acc
    return out


def binary_dilate(mask: np.ndarray, iterations: int = 1) -> np.ndarray:
    out = mask.astype(bool)
    for _ in range(max(1, iterations)):
        padded = np.pad(out, 1, mode="constant", constant_values=False)
        acc = np.zeros_like(out, dtype=bool)
        for dy in range(3):
            for dx in range(3):
                acc |= padded[dy : dy + out.shape[0], dx : dx + out.shape[1]]
        out = acc
    return out


def connected_components(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """8 连通域标记（稀疏 BFS 泛洪），返回 ``(labels int32, count)``，背景为 0。"""
    m = np.asarray(mask, dtype=bool)
    h, w = m.shape
    lab = np.zeros((h, w), dtype=np.int32)
    count = 0
    # 以所有 True 像素为种子做栈式泛洪
    seeds_y, seeds_x = np.nonzero(m)
    for sy, sx in zip(seeds_y.tolist(), seeds_x.tolist()):
        if lab[sy, sx] != 0:
            continue
        count += 1
        lab[sy, sx] = count
        stack = [(sy, sx)]
        while stack:
            y, x = stack.pop()
            y0, y1 = max(0, y - 1), min(h, y + 2)
            x0, x1 = max(0, x - 1), min(w, x + 2)
            block_m = m[y0:y1, x0:x1]
            block_l = lab[y0:y1, x0:x1]
            ny, nx = np.nonzero(block_m & (block_l == 0))
            for dy, dx in zip(ny.tolist(), nx.tolist()):
                yy, xx = y0 + dy, x0 + dx
                lab[yy, xx] = count
                stack.append((yy, xx))
    return lab, count


def component_centroids(labels: np.ndarray, count: int) -> np.ndarray:
    """返回每个标签（1..count）的质心 ``(count,2)`` = (x, y)。"""
    h, w = labels.shape
    ys, xs = np.mgrid[0:h, 0:w]
    flat = labels.ravel()
    sx = np.bincount(flat, weights=xs.ravel(), minlength=count + 1)
    sy = np.bincount(flat, weights=ys.ravel(), minlength=count + 1)
    areas = np.bincount(flat, minlength=count + 1)
    centroids = np.stack([sx / np.maximum(areas, 1), sy / np.maximum(areas, 1)], axis=1)
    return centroids[1:]
