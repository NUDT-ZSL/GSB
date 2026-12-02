"""Small NumPy/Pillow image helpers used by several pipeline stages."""

from __future__ import annotations

import numpy as np


def to_float(img: np.ndarray) -> np.ndarray:
    return np.asarray(img, dtype=np.float64)


def clip_u8(img: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(img), 0, 255).astype(np.uint8)


def gaussian_kernel(sigma: float) -> np.ndarray:
    if sigma <= 0:
        return np.ones(1, dtype=np.float64)
    radius = max(1, int(np.ceil(3.0 * sigma)))
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    k = np.exp(-(x * x) / (2.0 * sigma * sigma))
    return k / k.sum()


def _conv1d_axis(a: np.ndarray, kernel: np.ndarray, axis: int) -> np.ndarray:
    radius = len(kernel) // 2
    a = np.asarray(a, dtype=np.float64)
    pad_width = [(0, 0), (0, 0)]
    pad_width[axis] = (radius, radius)
    padded = np.pad(a, pad_width, mode="reflect")
    out = np.zeros_like(a, dtype=np.float64)
    n = a.shape[axis]
    for idx, weight in enumerate(kernel):
        sl = [slice(None), slice(None)]
        sl[axis] = slice(idx, idx + n)
        out += weight * padded[tuple(sl)]
    return out


def gaussian_blur(img: np.ndarray, sigma: float) -> np.ndarray:
    """Separable Gaussian blur with reflect padding."""
    if sigma <= 0:
        return np.asarray(img, dtype=np.float64).copy()
    k = gaussian_kernel(sigma)
    a = np.asarray(img, dtype=np.float64)
    return _conv1d_axis(_conv1d_axis(a, k, axis=0), k, axis=1)


def shift_y(img: np.ndarray, dy: int) -> np.ndarray:
    """Move content vertically by ``dy`` pixels with edge replication."""
    a = np.asarray(img)
    if dy == 0:
        return a.copy()
    out = np.empty_like(a)
    h = a.shape[0]
    if dy > 0:
        out[dy:, ...] = a[: h - dy, ...]
        out[:dy, ...] = a[0, ...]
    else:
        out[:dy, ...] = a[-dy:, ...]
        out[dy:, ...] = a[-1, ...]
    return out


def gradient_magnitude(img: np.ndarray) -> np.ndarray:
    a = np.asarray(img, dtype=np.float64)
    gx = np.zeros_like(a)
    gy = np.zeros_like(a)
    gx[:, :-1] = np.abs(a[:, 1:] - a[:, :-1])
    gy[:-1, :] = np.abs(a[1:, :] - a[:-1, :])
    return gx + gy


def laplacian(img: np.ndarray) -> np.ndarray:
    a = np.asarray(img, dtype=np.float64)
    p = np.pad(a, 1, mode="edge")
    return (
        p[1:-1, :-2] + p[1:-1, 2:] + p[:-2, 1:-1] + p[2:, 1:-1]
        - 4.0 * p[1:-1, 1:-1]
    )


def highfreq_energy(img: np.ndarray) -> float:
    lap = laplacian(img)
    return float(np.mean(lap * lap))


def box_mean(img: np.ndarray, radius: int) -> np.ndarray:
    """Box mean with reflect padding via an integral image."""
    if radius <= 0:
        return np.asarray(img, dtype=np.float64).copy()
    a = np.asarray(img, dtype=np.float64)
    p = np.pad(a, radius, mode="reflect")
    integral = np.zeros((p.shape[0] + 1, p.shape[1] + 1), dtype=np.float64)
    integral[1:, 1:] = p.cumsum(axis=0).cumsum(axis=1)
    h, w = a.shape
    k = 2 * radius + 1
    s = (
        integral[k:k + h, k:k + w]
        - integral[0:h, k:k + w]
        - integral[k:k + h, 0:w]
        + integral[0:h, 0:w]
    )
    return s / float(k * k)


def bilinear_upsample(grid: np.ndarray, height: int, width: int) -> np.ndarray:
    """Bilinear upsample of a small regular grid."""
    gh, gw = grid.shape
    ys = np.linspace(0, gh - 1, height)
    xs = np.linspace(0, gw - 1, width)
    y0 = np.floor(ys).astype(int)
    x0 = np.floor(xs).astype(int)
    y1 = np.minimum(y0 + 1, gh - 1)
    x1 = np.minimum(x0 + 1, gw - 1)
    fy = ys - y0
    fx = xs - x0
    top = grid[y0, :][:, x0] * (1 - fx)[None, :] + grid[y0, :][:, x1] * fx[None, :]
    bottom = grid[y1, :][:, x0] * (1 - fx)[None, :] + grid[y1, :][:, x1] * fx[None, :]
    return top * (1 - fy)[:, None] + bottom * fy[:, None]


def normalize01(a: np.ndarray) -> np.ndarray:
    a = np.asarray(a, dtype=np.float64)
    lo = float(np.min(a))
    hi = float(np.max(a))
    if hi <= lo:
        return np.zeros_like(a)
    return (a - lo) / (hi - lo)

