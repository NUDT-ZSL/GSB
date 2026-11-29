"""Shared numerical utilities. Only NumPy and Pillow are used."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
from PIL import Image


# ---------------------------------------------------------------------------
# Deterministic random numbers
# ---------------------------------------------------------------------------

def split_seed(seed: int, *tags: int) -> int:
    """Derive a stable child seed from a parent seed and integer tags."""
    h = hashlib.sha256(np.uint64(seed).tobytes())
    for tag in tags:
        h.update(np.uint64(tag).tobytes())
    return int.from_bytes(h.digest()[:8], "little")


def rng_for(seed: int, *tags: int) -> np.random.Generator:
    return np.random.default_rng(split_seed(seed, *tags))


# ---------------------------------------------------------------------------
# Geometry / angle helpers
# ---------------------------------------------------------------------------

def angular_diff(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Unsigned line-angle difference in [0, pi/2].

    Texture orientations are unoriented lines (period pi), so a difference of
    pi is equivalent to 0.
    """
    d = np.abs(np.mod(np.asarray(a, dtype=np.float64) -
                      np.asarray(b, dtype=np.float64), np.pi))
    return np.minimum(d, np.pi - d)


def line_angle(j22_minus_j11: np.ndarray, two_j12: np.ndarray) -> np.ndarray:
    """Line orientation in [0, pi) from structure tensor components."""
    return np.mod(0.5 * np.arctan2(two_j12, j22_minus_j11), np.pi)


# ---------------------------------------------------------------------------
# Separable Gaussian filtering (border reflect)
# ---------------------------------------------------------------------------

def gaussian_kernel(sigma: float, radius: int | None = None) -> np.ndarray:
    if radius is None:
        radius = max(1, int(round(3.0 * sigma)))
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    k = np.exp(-(x * x) / (2.0 * sigma * sigma))
    return k / k.sum()


def gaussian_blur(image: np.ndarray, sigma: float,
                  radius: int | None = None) -> np.ndarray:
    if sigma <= 0:
        return image.astype(np.float64, copy=True)
    k = gaussian_kernel(sigma, radius)
    out = np.pad(image.astype(np.float64), k.size // 2, mode="reflect")
    out = np.apply_along_axis(lambda row: np.convolve(row, k, "valid"),
                              0, out)
    out = np.apply_along_axis(lambda row: np.convolve(row, k, "valid"),
                              1, out)
    return out


def conv2d(image: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """Generic small-kernel 2D convolution with reflect padding."""
    kh, kw = kernel.shape
    padded = np.pad(image.astype(np.float64),
                    ((kh // 2, kh // 2), (kw // 2, kw // 2)),
                    mode="reflect")
    out = np.zeros_like(image, dtype=np.float64)
    for i in range(kh):
        for j in range(kw):
            out += kernel[i, j] * padded[i:i + image.shape[0],
                                         j:j + image.shape[1]]
    return out


# Sobel operators.
_SOBEL_X = np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], dtype=np.float64)
_SOBEL_Y = _SOBEL_X.T


def image_gradients(image: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    gx = conv2d(image, _SOBEL_X)
    gy = conv2d(image, _SOBEL_Y)
    return gx, gy


# ---------------------------------------------------------------------------
# Binary morphology and distance transform (3x3 iterations)
# ---------------------------------------------------------------------------

def dilate(mask: np.ndarray, iterations: int = 1) -> np.ndarray:
    out = mask.astype(bool).copy()
    for _ in range(max(0, iterations)):
        padded = np.pad(out, 1, mode="constant", constant_values=False)
        grown = out.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                grown |= padded[1 + dy:1 + dy + out.shape[0],
                                1 + dx:1 + dx + out.shape[1]]
        out = grown
    return out


def erode(mask: np.ndarray, iterations: int = 1) -> np.ndarray:
    return ~dilate(~mask.astype(bool), iterations)


def distance_transform(mask: np.ndarray) -> np.ndarray:
    """Euclidean distance from every False pixel to the nearest True pixel.

    Two-pass chamfer (3-4 weights) followed by a Euclidean correction pass;
    adequate at the small image sizes used here and fully deterministic.
    """
    h, w = mask.shape
    inf = 1e9
    dist = np.where(mask, 0.0, inf)
    # Forward pass.
    for y in range(h):
        for x in range(w):
            if dist[y, x] == 0.0:
                continue
            best = inf
            if y > 0:
                best = min(best, dist[y - 1, x] + 3.0)
            if x > 0:
                best = min(best, dist[y, x - 1] + 3.0)
            if y > 0 and x > 0:
                best = min(best, dist[y - 1, x - 1] + 4.0)
            if y > 0 and x + 1 < w:
                best = min(best, dist[y - 1, x + 1] + 4.0)
            dist[y, x] = best
    # Backward pass.
    for y in range(h - 1, -1, -1):
        for x in range(w - 1, -1, -1):
            best = dist[y, x]
            if y + 1 < h:
                best = min(best, dist[y + 1, x] + 3.0)
            if x + 1 < w:
                best = min(best, dist[y, x + 1] + 3.0)
            if y + 1 < h and x + 1 < w:
                best = min(best, dist[y + 1, x + 1] + 4.0)
            if y + 1 < h and x > 0:
                best = min(best, dist[y + 1, x - 1] + 4.0)
            dist[y, x] = best
    # Convert chamfer units back to approximate Euclidean units.
    return dist / 3.0


# ---------------------------------------------------------------------------
# IO helpers
# ---------------------------------------------------------------------------

def to_uint8(image: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(image), 0, 255).astype(np.uint8)


def save_gray(path: str | Path, image: np.ndarray) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(to_uint8(image), mode="L").save(path)


def save_mask(path: str | Path, mask: np.ndarray) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.where(mask, 255, 0).astype(np.uint8),
                    mode="L").save(path)


def load_gray(path: str | Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("L"), dtype=np.float64)


def save_rgb(path: str | Path, rgb: np.ndarray) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(to_uint8(rgb), mode="RGB").save(path)


def write_json(path: str | Path, payload: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)


def read_json(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def file_sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def array_sha256(array: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(array).tobytes()).hexdigest()


def overlay_mask(image: np.ndarray, mask: np.ndarray,
                 color: tuple[int, int, int]) -> np.ndarray:
    """Return an RGB image with ``mask`` tinted for visual inspection."""
    base = np.repeat(to_uint8(image)[..., None], 3, axis=2).astype(np.float64)
    tint = np.array(color, dtype=np.float64)
    base[mask] = 0.55 * base[mask] + 0.45 * tint
    return to_uint8(base)
