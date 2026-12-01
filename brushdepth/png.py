"""Tiny dependency-free PNG writer (grayscale or RGB) for review previews."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np


def _chunk(tag: bytes, data: bytes) -> bytes:
    chunk = tag + data
    return struct.pack(">I", len(data)) + chunk + struct.pack(">I", zlib.crc32(chunk) & 0xFFFFFFFF)


def write_png(path: str | Path, image: np.ndarray) -> Path:
    """Write an ``(H, W)`` uint8 grayscale or ``(H, W, 3)`` uint8 RGB PNG."""
    array = np.asarray(image)
    if array.ndim == 2:
        height, width = array.shape
        color_type = 0
        channels = 1
        pixels = array.astype(np.uint8)
    elif array.ndim == 3 and array.shape[2] == 3:
        height, width, _ = array.shape
        color_type = 2
        channels = 3
        pixels = array.astype(np.uint8)
    else:
        raise ValueError(f"unsupported PNG image shape: {array.shape}")

    row_bytes = width * channels
    raw = np.zeros((height, 1 + row_bytes), dtype=np.uint8)
    raw[:, 0] = 0  # PNG filter type 0 (None) for every scanline
    raw[:, 1:] = pixels.reshape(height, row_bytes)
    compressed = zlib.compress(raw.tobytes(), level=6)
    header = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.write(b"\x89PNG\r\n\x1a\n")
        handle.write(_chunk(b"IHDR", header))
        handle.write(_chunk(b"IDAT", compressed))
        handle.write(_chunk(b"IEND", b""))
    return path


def depth_to_grayscale(depth: np.ndarray, vmin: float = 0.0, vmax: float | None = None) -> np.ndarray:
    """Normalise a depth field to uint8 grayscale (NaN-safe)."""
    finite = depth[np.isfinite(depth)]
    if vmax is None:
        vmax = float(finite.max()) if finite.size else 1.0
    vmax = max(vmax, vmin + 1e-9)
    scaled = np.clip((np.nan_to_num(depth, nan=vmin) - vmin) / (vmax - vmin), 0.0, 1.0)
    return (scaled * 255.0).astype(np.uint8)


def label_color_preview(sample, label_mask: np.ndarray) -> np.ndarray:
    """RGB preview: light gray stroke bitmap, white background, coloured hole labels."""
    height, width = label_mask.shape
    rgb = np.full((height, width, 3), 255, dtype=np.uint8)
    cover = sample.cover_mask.astype(bool)
    rgb[cover] = (206, 206, 214)
    bg_holes = label_mask == 1
    intra_holes = label_mask == 2
    rgb[bg_holes] = (52, 120, 220)       # blue = background-side void
    rgb[intra_holes] = (214, 64, 64)     # red = intra-stroke void
    return rgb
