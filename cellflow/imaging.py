from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter


def normalize_channel(channel: np.ndarray) -> np.ndarray:
    if channel.dtype == np.uint8:
        maximum = 255.0
    elif channel.dtype == np.uint16:
        maximum = 65535.0
    else:
        maximum = float(np.max(channel)) if channel.size else 1.0
        maximum = maximum or 1.0
    return channel.astype(np.float64) / maximum


def gaussian_blur_float(image: np.ndarray, sigma: float) -> np.ndarray:
    """Blur a float image through Pillow using an 8-bit working representation."""
    scaled = np.clip(image * 255.0, 0, 255).astype(np.uint8)
    blurred = Image.fromarray(scaled, mode="L").filter(
        ImageFilter.GaussianBlur(radius=float(sigma))
    )
    return np.asarray(blurred, dtype=np.float64) / 255.0


def otsu_threshold(image: np.ndarray, bins: int = 256) -> float:
    values = np.clip(image, 0.0, 1.0)
    histogram, edges = np.histogram(values, bins=bins, range=(0.0, 1.0))
    total = float(values.size)
    if total == 0:
        return 0.0
    centers = (edges[:-1] + edges[1:]) / 2.0
    weight_background = 0.0
    sum_background = 0.0
    total_sum = float(np.sum(histogram * centers))
    best_variance = -1.0
    best_threshold = 0.0
    for index, count in enumerate(histogram):
        weight_background += float(count)
        if weight_background == 0:
            continue
        weight_foreground = total - weight_background
        if weight_foreground <= 0:
            break
        sum_background += float(count * centers[index])
        mean_background = sum_background / weight_background
        mean_foreground = (total_sum - sum_background) / weight_foreground
        between_variance = (
            weight_background * weight_foreground
            * (mean_background - mean_foreground) ** 2
        )
        if between_variance > best_variance:
            best_variance = between_variance
            best_threshold = float(centers[index])
    return best_threshold


def morphological_opening(mask: np.ndarray, size: int = 3) -> np.ndarray:
    image = Image.fromarray((mask.astype(bool) * 255).astype(np.uint8), mode="L")
    opened = image.filter(ImageFilter.MinFilter(size)).filter(ImageFilter.MaxFilter(size))
    return np.asarray(opened) > 0


def morphological_closing(mask: np.ndarray, size: int = 3) -> np.ndarray:
    image = Image.fromarray((mask.astype(bool) * 255).astype(np.uint8), mode="L")
    closed = image.filter(ImageFilter.MaxFilter(size)).filter(ImageFilter.MinFilter(size))
    return np.asarray(closed) > 0


def encode_png_mask(mask: np.ndarray) -> bytes:
    import io

    image = Image.fromarray((np.asarray(mask, dtype=bool) * 255).astype(np.uint8), mode="L")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def decode_png_mask(blob: bytes) -> np.ndarray:
    import io

    image = Image.open(io.BytesIO(blob))
    return np.asarray(image.convert("L")) > 0
