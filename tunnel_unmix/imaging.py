"""纯 NumPy 图像处理与几何工具（无 scipy/PIL 依赖）。"""

from __future__ import annotations

from collections import deque

import numpy as np


def gaussian_kernel1d(sigma: float, radius: int | None = None) -> np.ndarray:
    if radius is None:
        radius = max(1, int(3.0 * sigma + 0.5))
    x = np.arange(-radius, radius + 1, dtype=float)
    kernel = np.exp(-(x * x) / (2.0 * sigma * sigma))
    kernel /= kernel.sum()
    return kernel


def conv1d_axis(a: np.ndarray, kernel: np.ndarray, axis: int) -> np.ndarray:
    """沿指定轴做边缘填充的一维卷积（kernel 长度为奇数）。"""
    radius = len(kernel) // 2
    if axis == 1:
        padded = np.pad(a, ((0, 0), (radius, radius)), mode="edge")
        windows = np.lib.stride_tricks.sliding_window_view(padded, len(kernel), axis=1)
        return np.einsum("...k,k->...", windows, kernel)
    padded = np.pad(a, ((radius, radius), (0, 0)), mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, len(kernel), axis=0)
    return np.einsum("...k,k->...", windows, kernel)


def gaussian_blur2d(a: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0:
        return a.astype(float, copy=False)
    kernel = gaussian_kernel1d(sigma)
    out = conv1d_axis(a.astype(float, copy=False), kernel, axis=1)
    out = conv1d_axis(out, kernel, axis=0)
    return out


def highpass(a: np.ndarray, sigma: float = 2.0) -> np.ndarray:
    """高通残差：原图像减去高斯平滑，用于噪声/纹理尺度统计。"""
    return a.astype(float, copy=False) - gaussian_blur2d(a, sigma)


def sobel_magnitude(img: np.ndarray) -> np.ndarray:
    """Sobel 梯度幅值（可分离核实现，边缘复制填充）。"""
    a = img.astype(float, copy=False)
    derivative = np.array([-1.0, 0.0, 1.0])
    smoothing = np.array([1.0, 2.0, 1.0])
    gx = conv1d_axis(conv1d_axis(a, smoothing, axis=0), derivative, axis=1)
    gy = conv1d_axis(conv1d_axis(a, derivative, axis=0), smoothing, axis=1)
    return np.hypot(gx, gy)


def shift_array(arr: np.ndarray, dy: int, dx: int, fill: float | np.ndarray = 0.0) -> np.ndarray:
    """把图像内容向下平移 dy、向右平移 dx，空缺用 fill 填充。

    约定 ``out[y, x] = arr[y - dy, x - dx]``。
    """
    out = np.empty_like(arr)
    if np.ndim(fill) == 0:
        out[:] = fill
    else:
        fill_arr = np.asarray(fill, dtype=arr.dtype)
        if fill_arr.ndim == 1 and arr.ndim == 3:
            for c in range(arr.shape[0]):
                out[c] = fill_arr[c]
        else:
            out[:] = fill_arr
    h, w = arr.shape[-2:]
    y_src0, y_src1 = max(0, -dy), min(h, h - dy)
    x_src0, x_src1 = max(0, -dx), min(w, w - dx)
    y_dst0, y_dst1 = max(0, dy), min(h, h + dy)
    x_dst0, x_dst1 = max(0, dx), min(w, w + dx)
    if y_src1 > y_src0 and x_src1 > x_src0:
        out[..., y_dst0:y_dst1, x_dst0:x_dst1] = arr[..., y_src0:y_src1, x_src0:x_src1]
    return out


def distance_to_segment_grid(h: int, w: int, y0: float, x0: float,
                             y1: float, x1: float) -> np.ndarray:
    """网格上每个像素到线段 (y0,x0)-(y1,x1) 的距离（欧氏，像素）。"""
    yy, xx = np.mgrid[0:h, 0:w]
    dy, dx = y1 - y0, x1 - x0
    length2 = dy * dy + dx * dx
    if length2 <= 1e-12:
        return np.hypot(yy - y0, xx - x0)
    t = np.clip(((yy - y0) * dy + (xx - x0) * dx) / length2, 0.0, 1.0)
    return np.hypot(yy - (y0 + t * dy), xx - (x0 + t * dx))


def segment_masks(polyline: list[list[float]], h: int, w: int,
                  core_radius: float, band_radius: float):
    """把折线拆成逐段掩码，返回 ``[(core_mask, band_mask, bbox), ...]``。"""
    results = []
    for s in range(len(polyline) - 1):
        y0, x0 = polyline[s]
        y1, x1 = polyline[s + 1]
        dist = distance_to_segment_grid(h, w, y0, x0, y1, x1)
        core = dist <= core_radius
        band = dist <= band_radius
        ys, xs = np.where(band)
        if len(ys) == 0:
            bbox = [0, 0, h, w]
        else:
            bbox = [int(ys.min()), int(xs.min()), int(ys.max() + 1), int(xs.max() + 1)]
        results.append((core, band, bbox))
    return results


def label_components(mask: np.ndarray, min_area: int = 1) -> list[dict]:
    """4 邻域连通域标记（BFS，确定性），返回含 bbox/area/mask 的列表。"""
    h, w = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    components = []
    for sy in range(h):
        for sx in range(w):
            if not mask[sy, sx] or visited[sy, sx]:
                continue
            queue = deque([(sy, sx)])
            visited[sy, sx] = True
            pixels = []
            while queue:
                y, x = queue.popleft()
                pixels.append((y, x))
                for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        queue.append((ny, nx))
            if len(pixels) >= min_area:
                py = [p[0] for p in pixels]
                px = [p[1] for p in pixels]
                comp_mask = np.zeros_like(mask)
                for y, x in pixels:
                    comp_mask[y, x] = True
                components.append({
                    "area": len(pixels),
                    "bbox": [min(py), min(px), max(py) + 1, max(px) + 1],
                    "mask": comp_mask,
                })
    components.sort(key=lambda item: (-item["area"], item["bbox"]))
    return components


def write_pgm16(path: str, arr: np.ndarray, max_value: int = 4095) -> None:
    """写 16 位大端 PGM(P5)，便于无第三方库直接查看校正图像。"""
    arr = np.asarray(arr)
    h, w = arr.shape[-2:]
    header = f"P5\n{w} {h}\n{int(max_value)}\n".encode("ascii")
    data = np.clip(np.round(arr), 0, max_value).astype(">u2")
    with open(path, "wb") as handle:
        handle.write(header)
        handle.write(data.tobytes())


def write_pgm8(path: str, mask_or_img: np.ndarray, max_value: int = 255) -> None:
    """写 8 位 PGM(P5)，用于掩码可视化。"""
    arr = np.asarray(mask_or_img)
    h, w = arr.shape[-2:]
    if arr.dtype == bool:
        out = (arr.astype(np.uint8) * 255)
    else:
        out = np.clip(np.round(arr), 0, max_value).astype(np.uint8)
    header = f"P5\n{w} {h}\n255\n".encode("ascii")
    with open(path, "wb") as handle:
        handle.write(header)
        handle.write(out.tobytes())
