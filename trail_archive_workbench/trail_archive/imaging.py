"""图像 I/O 与 numpy/PIL 基础图像工具（仅依赖 NumPy + Pillow）。"""
from __future__ import annotations

import json
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageFilter, UnidentifiedImageError

from .errors import E_DECODE, WorkbenchError


# ---------------------------------------------------------------- I/O

def load_rgb(path: str | Path, *, page_id: str | None = None, field_path: str = "scan") -> np.ndarray:
    try:
        with Image.open(path) as im:
            im.load()
            return np.asarray(im.convert("RGB"), dtype=np.uint8)
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        raise WorkbenchError(
            E_DECODE,
            f"扫描图像无法解码: {type(exc).__name__}: {exc}",
            page_id=page_id,
            field_path=field_path,
            path=path,
        ) from exc


def load_gray(path: str | Path, *, page_id: str | None = None, field_path: str = "mask") -> np.ndarray:
    try:
        with Image.open(path) as im:
            im.load()
            return np.asarray(im.convert("L"), dtype=np.uint8)
    except (OSError, UnidentifiedImageError, ValueError) as exc:
        raise WorkbenchError(
            E_DECODE,
            f"图像掩膜无法解码: {type(exc).__name__}: {exc}",
            page_id=page_id,
            field_path=field_path,
            path=path,
        ) from exc


def load_mask(path: str | Path, *, page_id: str | None = None, field_path: str = "mask") -> np.ndarray:
    gray = load_gray(path, page_id=page_id, field_path=field_path)
    return gray > 127


def save_rgb(path: str | Path, arr: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if arr.dtype != np.uint8:
        arr = np.clip(np.round(arr), 0, 255).astype(np.uint8)
    Image.fromarray(arr, mode="RGB").save(path)


def save_gray(path: str | Path, arr: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if arr.dtype != np.uint8:
        arr = np.clip(np.round(arr), 0, 255).astype(np.uint8)
    Image.fromarray(arr, mode="L").save(path)


def save_mask(path: str | Path, mask: np.ndarray) -> None:
    save_gray(path, np.where(mask, 255, 0).astype(np.uint8))


def write_json(path: str | Path, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.write("\n")


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------- 滤波

def gaussian_blur(arr: np.ndarray, sigma: float) -> np.ndarray:
    """对 uint8/float 数组做高斯模糊（二维或多通道），使用 PIL 快速实现。"""
    if sigma <= 0:
        return arr
    if arr.dtype == np.uint8:
        im = Image.fromarray(arr)
    else:
        a = np.clip(arr, 0, 255).astype(np.float32) if arr.ndim == 2 or arr.shape[2] <= 4 else arr.astype(np.float32)
        if a.ndim == 2:
            im = Image.fromarray(a.astype(np.uint8), mode="L")
        else:
            im = Image.fromarray(a.astype(np.uint8), mode="RGB")
    return np.asarray(im.filter(ImageFilter.GaussianBlur(radius=float(sigma))), dtype=np.float32 if arr.dtype != np.uint8 else np.uint8)


def blur_float(arr: np.ndarray, sigma: float) -> np.ndarray:
    """保尺度浮点高斯模糊（可分离核，边缘 edge 延拓），返回 float32。"""
    a = arr.astype(np.float32)
    if sigma <= 0:
        return a
    if a.ndim == 3:
        return np.stack([blur_float(a[..., c], sigma) for c in range(a.shape[2])], axis=2)
    radius = max(1, int(round(3 * sigma)))
    xs = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-(xs * xs) / (2.0 * sigma * sigma))
    kernel /= kernel.sum()
    padded_x = np.pad(a, ((0, 0), (radius, radius)), mode="edge")
    tmp = np.empty_like(a)
    for row in range(a.shape[0]):
        tmp[row] = np.convolve(padded_x[row], kernel, mode="valid")
    padded_y = np.pad(tmp, ((radius, radius), (0, 0)), mode="edge")
    out = np.empty_like(a)
    for col in range(a.shape[1]):
        out[:, col] = np.convolve(padded_y[:, col], kernel, mode="valid")
    return out


def sobel_xy(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Sobel 梯度（float32），gray 为 HxW 浮点或 uint8。"""
    g = gray.astype(np.float32)
    pad = np.pad(g, 1, mode="edge")
    gx = (-pad[:-2, :-2] - 2 * pad[1:-1, :-2] - pad[2:, :-2]) + (
        pad[:-2, 2:] + 2 * pad[1:-1, 2:] + pad[2:, 2:]
    )
    gy = (-pad[:-2, :-2] - 2 * pad[:-2, 1:-1] - pad[:-2, 2:]) + (
        pad[2:, :-2] + 2 * pad[2:, 1:-1] + pad[2:, 2:]
    )
    return gx / 8.0, gy / 8.0


def structure_tensor(evidence: np.ndarray, sigma_grad: float = 1.4, sigma_tensor: float = 3.0):
    """结构张量，返回 line_angle(度,无向 0..180)、coherence、gx/gy。"""
    smooth = blur_float(evidence.astype(np.float32), sigma_grad)
    gx, gy = sobel_xy(smooth)
    jxx = blur_float(gx * gx, sigma_tensor)
    jxy = blur_float(gx * gy, sigma_tensor)
    jyy = blur_float(gy * gy, sigma_tensor)
    orient = 0.5 * np.degrees(np.arctan2(2.0 * jxy, jxx - jyy))
    line_angle = (orient + 90.0) % 180.0  # 梯度方向转线条方向
    eig_sum = jxx + jyy
    eig_diff = np.sqrt(np.maximum((jxx - jyy) ** 2 + 4.0 * jxy * jxy, 0.0))
    coherence = eig_diff / (eig_sum + 1e-6)
    return line_angle.astype(np.float32), coherence.astype(np.float32), gx, gy


# ---------------------------------------------------------------- 形态学

def dilate(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    if radius <= 0:
        return mask.copy()
    im = Image.fromarray(np.where(mask, 255, 0).astype(np.uint8), mode="L")
    size = 2 * int(radius) + 1
    return np.asarray(im.filter(ImageFilter.MaxFilter(size)), dtype=np.uint8) > 127


def erode(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    if radius <= 0:
        return mask.copy()
    im = Image.fromarray(np.where(mask, 255, 0).astype(np.uint8), mode="L")
    size = 2 * int(radius) + 1
    return np.asarray(im.filter(ImageFilter.MinFilter(size)), dtype=np.uint8) > 127


def close_mask(mask: np.ndarray, radius: int = 2) -> np.ndarray:
    return erode(dilate(mask, radius), radius)


def open_mask(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    return dilate(erode(mask, radius), radius)


def fill_holes(mask: np.ndarray) -> np.ndarray:
    """填充被前景完全包围的孔洞（基于泛洪）。"""
    h, w = mask.shape
    background = ~mask
    visited = np.zeros_like(mask, dtype=bool)
    dq: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            if background[y, x] and not visited[y, x]:
                visited[y, x] = True
                dq.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if background[y, x] and not visited[y, x]:
                visited[y, x] = True
                dq.append((y, x))
    while dq:
        y, x = dq.popleft()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and background[ny, nx] and not visited[ny, nx]:
                visited[ny, nx] = True
                dq.append((ny, nx))
    return mask | ~visited


# ---------------------------------------------------------------- 连通域

def connected_components(mask: np.ndarray, *, min_area: int = 1):
    """4-邻接连通域，返回 (labels int32 HxW, n)，label 0 为背景。"""
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    n = 0
    for sy in range(h):
        row = mask[sy]
        for sx in np.flatnonzero(row):
            if labels[sy, sx] != 0:
                continue
            n += 1
            labels[sy, sx] = n
            dq: deque[tuple[int, int]] = deque([(sy, sx)])
            area = 0
            while dq:
                y, x = dq.popleft()
                area += 1
                if y > 0 and mask[y - 1, x] and labels[y - 1, x] == 0:
                    labels[y - 1, x] = n
                    dq.append((y - 1, x))
                if y + 1 < h and mask[y + 1, x] and labels[y + 1, x] == 0:
                    labels[y + 1, x] = n
                    dq.append((y + 1, x))
                if x > 0 and mask[y, x - 1] and labels[y, x - 1] == 0:
                    labels[y, x - 1] = n
                    dq.append((y, x - 1))
                if x + 1 < w and mask[y, x + 1] and labels[y, x + 1] == 0:
                    labels[y, x + 1] = n
                    dq.append((y, x + 1))
            if area < min_area:
                labels[labels == n] = 0
                n -= 1
    return labels, n


def component_bbox(labels: np.ndarray, label_id: int) -> tuple[int, int, int, int] | None:
    ys, xs = np.where(labels == label_id)
    if ys.size == 0:
        return None
    return int(ys.min()), int(xs.min()), int(ys.max()) + 1, int(xs.max()) + 1


# ---------------------------------------------------------------- 距离

def edt_distance(mask: np.ndarray) -> np.ndarray:
    """到最近前景(True)像素的精确欧氏距离；mask=True 处距离为 0?

    这里返回每个像素到最近 False（背景）像素的距离，用于笔画粗细估计：
    对笔画掩膜传入 stroke_mask，前景内部得到半宽级距离。
    """
    # 构造“站点”：背景 False 为距离 0 的源点
    f = np.where(mask, 1e18, 0.0).astype(np.float64)

    def dt1d(line: np.ndarray) -> np.ndarray:
        n = line.shape[0]
        v = np.zeros(n, dtype=np.int64)
        z = np.full(n + 1, np.inf, dtype=np.float64)
        k = 0
        v[0] = 0
        z[0] = -np.inf
        z[1] = np.inf
        for q in range(1, n):
            s = ((line[q] + q * q) - (line[v[k]] + v[k] * v[k])) / (2 * q - 2 * v[k])
            while s <= z[k]:
                k -= 1
                s = ((line[q] + q * q) - (line[v[k]] + v[k] * v[k])) / (2 * q - 2 * v[k])
            k += 1
            v[k] = q
            z[k] = s
            z[k + 1] = np.inf
        out = np.zeros(n, dtype=np.float64)
        k = 0
        for q in range(n):
            while z[k + 1] < q:
                k += 1
            out[q] = (q - v[k]) ** 2 + line[v[k]]
        return out

    out = np.empty_like(f)
    for y in range(f.shape[0]):
        out[y, :] = dt1d(f[y, :])
    f = out
    out2 = np.empty_like(f)
    for x in range(f.shape[1]):
        out2[:, x] = dt1d(f[:, x])
    return np.sqrt(np.maximum(out2, 0.0)).astype(np.float32)


def resample_polyline(points: np.ndarray, spacing: float = 2.0) -> np.ndarray:
    """按弧长等距重采样折线，返回 Nx2 (x,y)。"""
    pts = np.asarray(points, dtype=np.float64)
    if pts.shape[0] < 2:
        return pts
    seg = np.hypot(np.diff(pts[:, 0]), np.diff(pts[:, 1]))
    total = float(seg.sum())
    if total < 1e-6:
        return pts
    n = max(2, int(total / spacing) + 1)
    targets = np.linspace(0, total, n)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    out = np.zeros((n, 2), dtype=np.float64)
    for i, t in enumerate(targets):
        j = int(np.searchsorted(cum, t, side="right") - 1)
        j = min(max(j, 0), len(seg) - 1)
        seg_len = seg[j]
        alpha = 0.0 if seg_len < 1e-9 else (t - cum[j]) / seg_len
        out[i] = pts[j] * (1 - alpha) + pts[j + 1] * alpha
    return out


def polyline_tangents(points: np.ndarray) -> np.ndarray:
    """返回每个点的无向方向角（度，模 180），按相邻段。"""
    pts = np.asarray(points, dtype=np.float64)
    d = np.diff(pts, axis=0)
    ang = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 180.0
    if ang.size == 0:
        return np.array([0.0], dtype=np.float32)
    return ang.astype(np.float32)


def sha256_file(path: str | Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
