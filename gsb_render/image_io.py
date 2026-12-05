from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np


def write_png(path: str | Path, image: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    array = np.asarray(image)
    if array.ndim == 2:
        array = np.stack([array, array, array], axis=-1)
    if array.shape[-1] == 4:
        array = array[..., :3]
    height, width, _ = array.shape
    uint8 = np.clip(array, 0.0, 255.0).astype(np.uint8)
    raw_rows = []
    row_bytes = width * 3
    for y in range(height):
        raw_rows.append(b"\x00" + uint8[y].tobytes())
    raw = b"".join(raw_rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, level=6))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def normalize_scalar(
    values: np.ndarray,
    *,
    percentile: float = 99.0,
    vmin: float | None = None,
    vmax: float | None = None,
    log_scale: bool = False,
) -> np.ndarray:
    data = np.asarray(values, dtype=float)
    if log_scale:
        data = np.log1p(np.maximum(data, 0.0))
    if vmin is None:
        vmin = float(np.nanmin(data)) if np.any(np.isfinite(data)) else 0.0
    if vmax is None:
        finite = data[np.isfinite(data)]
        vmax = float(np.percentile(finite, percentile)) if finite.size else 1.0
        if vmax <= vmin:
            vmax = vmin + 1.0
    normalized = (data - vmin) / max(vmax - vmin, 1e-12)
    return np.clip(normalized, 0.0, 1.0)


def inferno_like(normalized: np.ndarray) -> np.ndarray:
    t = np.clip(np.asarray(normalized, dtype=float), 0.0, 1.0)
    red = np.clip(1.6 * t - 0.15, 0.0, 1.0)
    green = np.clip(np.where(t < 0.45, 0.0, 1.35 * (t - 0.45)), 0.0, 1.0)
    green = np.clip(green + 0.25 * np.clip(t - 0.8, 0, 1), 0.0, 1.0)
    blue = np.clip(np.where(t < 0.25, 0.8 * t / 0.25, 0.0), 0.0, 1.0)
    blue = np.clip(blue + np.clip(1.2 * (t - 0.7), 0.0, 0.35), 0.0, 1.0)
    return (np.stack([red, green, blue], axis=-1) * 255.0).astype(np.uint8)


def write_scalar_png(
    path: str | Path,
    values: np.ndarray,
    *,
    percentile: float = 99.0,
    log_scale: bool = False,
    cmap: str = "inferno",
) -> None:
    normalized = normalize_scalar(values, percentile=percentile, log_scale=log_scale)
    if cmap == "gray":
        image = np.repeat((normalized * 255.0)[..., None], 3, axis=-1).astype(np.uint8)
    else:
        image = inferno_like(normalized)
    write_png(path, image)


def write_rgb_png(path: str | Path, rgb: np.ndarray, *, percentile: float = 99.0) -> None:
    array = np.asarray(rgb, dtype=float)
    scale = float(np.percentile(array[np.isfinite(array)], percentile)) if np.any(np.isfinite(array)) else 1.0
    if scale <= 0:
        scale = 1.0
    write_png(path, np.clip(array / scale * 255.0, 0, 255).astype(np.uint8))
