from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from collections import deque
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image


FLOAT_TOLERANCE = 1.0e-6


def clamp01(array: np.ndarray) -> np.ndarray:
    return np.clip(array, 0.0, 1.0)


def rgba_to_uint8(rgba: np.ndarray) -> np.ndarray:
    return np.clip(np.rint(rgba * 255.0), 0, 255).astype(np.uint8)


def to_rgba_image(rgba: np.ndarray) -> Image.Image:
    return Image.fromarray(rgba_to_uint8(rgba), mode="RGBA")


def to_mask_image(mask: np.ndarray) -> Image.Image:
    return Image.fromarray((mask.astype(np.uint8) * 255), mode="L")


def srgb_to_linear(rgb: np.ndarray) -> np.ndarray:
    rgb = np.asarray(rgb, dtype=np.float64)
    return np.where(
        rgb <= 0.04045,
        rgb / 12.92,
        np.power((rgb + 0.055) / 1.055, 2.4),
    )


def relative_luminance(rgb: np.ndarray) -> np.ndarray:
    linear = srgb_to_linear(rgb)
    return (
        0.2126 * linear[..., 0]
        + 0.7152 * linear[..., 1]
        + 0.0722 * linear[..., 2]
    )


def weighted_luminance(rgb: np.ndarray, weights: np.ndarray) -> float:
    luminance = relative_luminance(rgb)
    total = float(weights.sum())
    if total <= 0.0:
        return 0.0
    return float((luminance * weights).sum() / total)


def contrast_ratio(luminance_a: float, luminance_b: float) -> float:
    lighter = max(luminance_a, luminance_b)
    darker = min(luminance_a, luminance_b)
    return (lighter + 0.05) / (darker + 0.05)


def flatten_preview(rgba: np.ndarray, cell: int = 16) -> np.ndarray:
    height, width = rgba.shape[:2]
    yy, xx = np.mgrid[0:height, 0:width]
    checker = (((yy // cell) + (xx // cell)) % 2).astype(np.float32)
    checker_rgb = np.stack(
        [
            checker * 0.045 + 0.105,
            checker * 0.050 + 0.115,
            checker * 0.060 + 0.135,
        ],
        axis=2,
    )
    alpha = rgba[:, :, 3:4]
    return np.clip(rgba[:, :, :3] * alpha + checker_rgb * (1.0 - alpha), 0.0, 1.0)


def dilate_bool(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask.copy()
    padded = np.pad(mask, radius, mode="constant", constant_values=False)
    result = np.zeros_like(mask, dtype=bool)
    height, width = mask.shape
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx * dx + dy * dy > radius * radius:
                continue
            result |= padded[
                radius + dy : radius + dy + height,
                radius + dx : radius + dx + width,
            ]
    return result


def erode_bool(mask: np.ndarray, radius: int) -> np.ndarray:
    return ~dilate_bool(~mask, radius)


def boundary_mask(mask: np.ndarray) -> np.ndarray:
    return mask & ~erode_bool(mask, 1)


def _edt_1d(feature: np.ndarray) -> np.ndarray:
    size = feature.size
    result = np.empty(size, dtype=np.float64)
    v = np.zeros(size, dtype=np.int64)
    z = np.zeros(size + 1, dtype=np.float64)
    k = 0
    v[0] = 0
    z[0] = -np.inf
    z[1] = np.inf
    for q in range(1, size):
        while True:
            s = (
                (feature[q] + q * q) - (feature[v[k]] + v[k] * v[k])
            ) / (2.0 * q - 2.0 * v[k])
            if s > z[k]:
                break
            k -= 1
        k += 1
        v[k] = q
        z[k] = s
        z[k + 1] = np.inf
    k = 0
    for q in range(size):
        while z[k + 1] < q:
            k += 1
        delta = q - v[k]
        result[q] = delta * delta + feature[v[k]]
    return result


def euclidean_distance_transform(feature_mask: np.ndarray) -> np.ndarray:
    """Exact 2-D squared Euclidean distance transform (Felzenszwalb)."""
    if not np.any(feature_mask):
        return np.full(feature_mask.shape, np.inf, dtype=np.float64)
    grid = np.where(feature_mask, 0.0, 1.0e20)
    horizontal = np.empty(grid.shape, dtype=np.float64)
    for row in range(grid.shape[0]):
        horizontal[row] = _edt_1d(grid[row])
    vertical = np.empty(grid.shape, dtype=np.float64)
    for col in range(grid.shape[1]):
        vertical[:, col] = _edt_1d(horizontal[:, col])
    return np.sqrt(np.maximum(vertical, 0.0))


def connected_components(
    mask: np.ndarray, min_area: int = 1, connectivity: int = 8
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Label connected true pixels with deterministic row-major component order."""
    mask = np.asarray(mask, dtype=bool)
    labels = np.zeros(mask.shape, dtype=np.int32)
    if not np.any(mask):
        return labels, []
    if connectivity == 8:
        neighbors = (
            (-1, -1),
            (-1, 0),
            (-1, 1),
            (0, -1),
            (0, 1),
            (1, -1),
            (1, 0),
            (1, 1),
        )
    else:
        neighbors = ((-1, 0), (0, -1), (0, 1), (1, 0))
    height, width = mask.shape
    visited = np.zeros(mask.shape, dtype=bool)
    components: list[dict[str, Any]] = []
    label_id = 0
    for flat_index in np.flatnonzero(mask):
        sy, sx = divmod(int(flat_index), width)
        if visited[sy, sx]:
            continue
        visited[sy, sx] = True
        queue = deque([(sy, sx)])
        pixels: list[tuple[int, int]] = []
        while queue:
            y, x = queue.popleft()
            pixels.append((y, x))
            for dy, dx in neighbors:
                ny, nx = y + dy, x + dx
                if (
                    0 <= ny < height
                    and 0 <= nx < width
                    and mask[ny, nx]
                    and not visited[ny, nx]
                ):
                    visited[ny, nx] = True
                    queue.append((ny, nx))
        if len(pixels) < min_area:
            continue
        label_id += 1
        ys = np.fromiter((p[0] for p in pixels), dtype=np.int32, count=len(pixels))
        xs = np.fromiter((p[1] for p in pixels), dtype=np.int32, count=len(pixels))
        labels[ys, xs] = label_id
        components.append(
            {
                "label": label_id,
                "pixel_count": len(pixels),
                "bbox": {
                    "x": int(xs.min()),
                    "y": int(ys.min()),
                    "width": int(xs.max() - xs.min() + 1),
                    "height": int(ys.max() - ys.min() + 1),
                },
                "center": {
                    "x": round(float(xs.mean()), 4),
                    "y": round(float(ys.mean()), 4),
                },
            }
        )
    return labels, components


def crop_bbox(mask: np.ndarray, padding: int = 0) -> tuple[int, int, int, int] | None:
    ys, xs = np.nonzero(mask)
    if ys.size == 0:
        return None
    height, width = mask.shape
    x0 = max(0, int(xs.min()) - padding)
    y0 = max(0, int(ys.min()) - padding)
    x1 = min(width, int(xs.max()) + 1 + padding)
    y1 = min(height, int(ys.max()) + 1 + padding)
    return y0, y1, x0, x1


def canonical_json(value: Any) -> str:
    return json.dumps(
        jsonable(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if isinstance(value, np.ndarray):
        return jsonable(value.tolist())
    if isinstance(value, np.generic):
        return jsonable(value.item())
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            if math.isnan(value):
                return None
            return "Infinity" if value > 0 else "-Infinity"
        return round(value, 8)
    return value


def array_digest(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(str(contiguous.shape).encode("ascii"))
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(contiguous.tobytes())
    return digest.hexdigest()


def bytes_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(jsonable(value), ensure_ascii=False, indent=2, sort_keys=True)
        + "\n",
        encoding="utf-8",
    )


def write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    jsonable(value), ensure_ascii=False, indent=2, sort_keys=True
                )
                + "\n"
            )
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def component_mask(labels: np.ndarray, label_id: int) -> np.ndarray:
    return labels == label_id


def summarize_values(values: np.ndarray) -> dict[str, float]:
    if values.size == 0:
        return {"min": 0.0, "max": 0.0, "mean": 0.0, "p95": 0.0}
    return {
        "min": round(float(values.min()), 6),
        "max": round(float(values.max()), 6),
        "mean": round(float(values.mean()), 6),
        "p95": round(float(np.percentile(values, 95)), 6),
    }


def as_int_tuple(values: Iterable[Any]) -> tuple[int, ...]:
    return tuple(int(value) for value in values)

