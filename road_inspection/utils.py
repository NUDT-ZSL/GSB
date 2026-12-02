from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np


def normalize_angle(angle: np.ndarray | float) -> np.ndarray | float:
    return np.mod(angle, np.pi)


def angle_distance(a: np.ndarray | float, b: np.ndarray | float) -> np.ndarray | float:
    diff = np.mod(np.asarray(a) - np.asarray(b), np.pi)
    return np.minimum(diff, np.pi - diff)


def doubled_vector_mean(
    angles: np.ndarray, weights: np.ndarray | None = None
) -> tuple[float, float]:
    if angles.size == 0:
        return 0.0, 0.0
    if weights is None:
        weights = np.ones_like(angles, dtype=np.float64)
    total = float(np.sum(weights)) + 1e-12
    cosine = float(np.sum(weights * np.cos(2.0 * angles)) / total)
    sine = float(np.sum(weights * np.sin(2.0 * angles)) / total)
    return 0.5 * math.atan2(sine, cosine), math.hypot(cosine, sine)


def gaussian_kernel(sigma: float, radius: int | None = None) -> np.ndarray:
    if radius is None:
        radius = max(1, int(math.ceil(3.0 * sigma)))
    coordinates = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(coordinates**2) / (2.0 * sigma**2))
    kernel /= kernel.sum()
    return np.outer(kernel, kernel)


def convolve_same(image: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    image = np.asarray(image, dtype=np.float64)
    height, width = image.shape
    kernel_height, kernel_width = kernel.shape
    fshape = (height + kernel_height - 1, width + kernel_width - 1)
    transform = np.fft.rfft2(image, fshape)
    kernel_transform = np.fft.rfft2(kernel, fshape)
    result = np.fft.irfft2(transform * kernel_transform, fshape)
    top = (kernel_height - 1) // 2
    left = (kernel_width - 1) // 2
    return result[top : top + height, left : left + width]


def sample_bilinear(image: np.ndarray, ys: np.ndarray, xs: np.ndarray) -> np.ndarray:
    height, width = image.shape
    ys = np.clip(ys, 0.0, height - 1.0)
    xs = np.clip(xs, 0.0, width - 1.0)
    y0 = np.floor(ys).astype(np.int32)
    x0 = np.floor(xs).astype(np.int32)
    y1 = np.minimum(y0 + 1, height - 1)
    x1 = np.minimum(x0 + 1, width - 1)
    wy = ys - y0
    wx = xs - x0
    top = image[y0, x0] * (1.0 - wx) + image[y0, x1] * wx
    bottom = image[y1, x0] * (1.0 - wx) + image[y1, x1] * wx
    return top * (1.0 - wy) + bottom * wy


def dilate_mask(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    if radius <= 0:
        return mask.copy()
    padded = np.pad(mask.astype(bool), radius, mode="constant", constant_values=False)
    result = np.zeros_like(mask, dtype=bool)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            y0 = radius + dy
            x0 = radius + dx
            result |= padded[y0 : y0 + mask.shape[0], x0 : x0 + mask.shape[1]]
    return result


def boundary_from_mask(missing_mask: np.ndarray) -> np.ndarray:
    missing = missing_mask.astype(bool)
    return dilate_mask(missing, 1) & ~missing


def connected_components(
    mask: np.ndarray, connectivity: int = 8
) -> tuple[np.ndarray, list[tuple[np.ndarray, np.ndarray]]]:
    mask = np.asarray(mask, dtype=bool)
    labels = np.zeros(mask.shape, dtype=np.int32)
    components: list[tuple[np.ndarray, np.ndarray]] = []
    height, width = mask.shape
    if connectivity == 8:
        deltas = [
            (-1, -1),
            (-1, 0),
            (-1, 1),
            (0, -1),
            (0, 1),
            (1, -1),
            (1, 0),
            (1, 1),
        ]
    else:
        deltas = [(-1, 0), (0, -1), (0, 1), (1, 0)]
    component_id = 0
    for start_y, start_x in np.argwhere(mask):
        if labels[start_y, start_x] != 0:
            continue
        component_id += 1
        stack = [(int(start_y), int(start_x))]
        labels[start_y, start_x] = component_id
        ys: list[int] = []
        xs: list[int] = []
        while stack:
            y, x = stack.pop()
            ys.append(y)
            xs.append(x)
            for dy, dx in deltas:
                ny = y + dy
                nx = x + dx
                if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and labels[ny, nx] == 0:
                    labels[ny, nx] = component_id
                    stack.append((ny, nx))
        components.append((np.asarray(ys, dtype=np.int32), np.asarray(xs, dtype=np.int32)))
    return labels, components


def hsv_to_rgb(hue: np.ndarray, saturation: np.ndarray, value: np.ndarray) -> np.ndarray:
    hue = np.mod(hue, 1.0) * 6.0
    sector = np.floor(hue).astype(np.int32)
    fraction = hue - sector
    p = value * (1.0 - saturation)
    q = value * (1.0 - saturation * fraction)
    t = value * (1.0 - saturation * (1.0 - fraction))
    choices = np.stack(
        [
            np.stack([value, t, p], axis=-1),
            np.stack([q, value, p], axis=-1),
            np.stack([p, value, t], axis=-1),
            np.stack([p, q, value], axis=-1),
            np.stack([t, p, value], axis=-1),
            np.stack([value, p, q], axis=-1),
        ],
        axis=-2,
    )
    sector = np.mod(sector, 6)
    rgb = np.take_along_axis(choices, sector[..., None, None], axis=-2)[..., 0, :]
    return np.clip(rgb * 255.0, 0.0, 255.0).astype(np.uint8)


def orientation_rgb(
    angle: np.ndarray, confidence: np.ndarray, mask: np.ndarray | None = None
) -> np.ndarray:
    hue = np.mod(angle, np.pi) / np.pi
    saturation = np.full_like(angle, 0.82, dtype=np.float64)
    value = 0.30 + 0.70 * np.clip(confidence, 0.0, 1.0)
    rgb = hsv_to_rgb(hue, saturation, value)
    if mask is not None:
        rgb[~mask] = (24, 24, 28)
    return rgb


def confidence_rgb(confidence: np.ndarray, mask: np.ndarray | None = None) -> np.ndarray:
    confidence = np.clip(confidence, 0.0, 1.0)
    low = np.array([12, 22, 54], dtype=np.float64)
    mid = np.array([36, 164, 154], dtype=np.float64)
    high = np.array([250, 229, 84], dtype=np.float64)
    first = confidence < 0.5
    fraction = np.where(first, confidence / 0.5, (confidence - 0.5) / 0.5)
    rgb = np.where(
        first[..., None],
        low[None, None, :] * (1.0 - fraction[..., None])
        + mid[None, None, :] * fraction[..., None],
        mid[None, None, :] * (1.0 - fraction[..., None])
        + high[None, None, :] * fraction[..., None],
    )
    if mask is not None:
        rgb[~mask] = (24, 24, 28)
    return np.clip(rgb, 0.0, 255.0).astype(np.uint8)


def station_text(station_m: float, precision: int = 3) -> str:
    station = max(0.0, float(station_m))
    kilometer = int(station // 1000.0)
    remainder = station - kilometer * 1000.0
    return f"K{kilometer}+{remainder:07.{precision}f}"


def text_to_station(text: str) -> float:
    stripped = text.strip().upper()
    if stripped.startswith("K"):
        stripped = stripped[1:]
    if "+" in stripped:
        kilometer, remainder = stripped.split("+", 1)
        return float(kilometer) * 1000.0 + float(remainder)
    return float(stripped)


def array_hash(*arrays: np.ndarray) -> str:
    digest = hashlib.sha256()
    for array in arrays:
        contiguous = np.ascontiguousarray(array)
        digest.update(str(contiguous.dtype).encode("ascii"))
        digest.update(str(contiguous.shape).encode("ascii"))
        digest.update(contiguous.tobytes())
    return digest.hexdigest()


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_round(value: float, digits: int = 4) -> float:
    return float(round(float(value), digits))
