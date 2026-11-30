"""NumPy/Pillow image primitives used by the recovery pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np
from PIL import Image

from .geometry import Box


@dataclass
class Component:
    label: int
    area: int
    bbox: Box
    fill_ratio: float


def load_image(path: str) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
    with Image.open(path) as image:
        image.load()
        exif = image.getexif()
        orientation = int(exif.get(274, 1)) if exif else 1
        if orientation != 1:
            image = image.copy()
            from PIL import ImageOps

            image = ImageOps.exif_transpose(image)
        rgb = image.convert("RGB")
        rgba = image.convert("RGBA")
        array = np.asarray(rgb, dtype=np.uint8)
        alpha = np.asarray(rgba, dtype=np.uint8)[:, :, 3]
        return array.copy(), alpha.copy(), image.size


def rgb_to_gray(rgb: np.ndarray) -> np.ndarray:
    data = rgb.astype(np.float32)
    return data[:, :, 0] * 0.299 + data[:, :, 1] * 0.587 + data[:, :, 2] * 0.114


def rgb_to_hsv(rgb: np.ndarray) -> np.ndarray:
    data = rgb.astype(np.float32) / 255.0
    r, g, b = data[:, :, 0], data[:, :, 1], data[:, :, 2]
    maximum = data.max(axis=2)
    minimum = data.min(axis=2)
    delta = maximum - minimum
    saturation = np.divide(delta, maximum, out=np.zeros_like(delta), where=maximum > 1e-6)
    hue = np.zeros_like(maximum)
    nonzero = delta > 1e-6
    red = nonzero & (maximum == r)
    green = nonzero & (maximum == g) & ~red
    blue = nonzero & (maximum == b) & ~red & ~green
    hue[red] = ((g[red] - b[red]) / delta[red]) % 6.0
    hue[green] = (b[green] - r[green]) / delta[green] + 2.0
    hue[blue] = (r[blue] - g[blue]) / delta[blue] + 4.0
    hue /= 6.0
    return np.stack((hue, saturation, maximum), axis=2)


def color_distance(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    diff = a.astype(np.float32) - np.asarray(b, dtype=np.float32)
    return np.sqrt(np.sum(diff * diff, axis=2))


def box_blur(data: np.ndarray, radius: int = 1) -> np.ndarray:
    if radius <= 0:
        return data.astype(np.float32, copy=False)
    source = data.astype(np.float32)
    pad = radius
    padded = np.pad(source, ((pad, pad), (pad, pad)), mode="edge")
    out = np.zeros_like(source, dtype=np.float32)
    count = (2 * radius + 1) ** 2
    for dy in range(2 * radius + 1):
        for dx in range(2 * radius + 1):
            out += padded[dy : dy + source.shape[0], dx : dx + source.shape[1]]
    return out / count


def sobel_gradient(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    source = gray.astype(np.float32)
    padded = np.pad(source, 1, mode="edge")
    gx = (
        -padded[:-2, :-2]
        + padded[:-2, 2:]
        - 2.0 * padded[1:-1, :-2]
        + 2.0 * padded[1:-1, 2:]
        - padded[2:, :-2]
        + padded[2:, 2:]
    )
    gy = (
        -padded[:-2, :-2]
        - 2.0 * padded[:-2, 1:-1]
        - padded[:-2, 2:]
        + padded[2:, :-2]
        + 2.0 * padded[2:, 1:-1]
        + padded[2:, 2:]
    )
    magnitude = np.sqrt(gx * gx + gy * gy) / 4.0
    return gx, gy, magnitude


def robust_percentile(values: np.ndarray, percentile: float) -> float:
    if values.size == 0:
        return 0.0
    return float(np.percentile(values.astype(np.float32), percentile))


def border_pixels(array: np.ndarray, band: int = 3) -> np.ndarray:
    height, width = array.shape[:2]
    band = max(1, min(band, height // 2, width // 2))
    pieces = [
        array[:band, :, ...].reshape(-1, array.shape[2]) if array.ndim == 3 else array[:band, :].reshape(-1),
        array[-band:, :, ...].reshape(-1, array.shape[2]) if array.ndim == 3 else array[-band:, :].reshape(-1),
        array[band:-band, :band, ...].reshape(-1, array.shape[2])
        if array.ndim == 3
        else array[band:-band, :band].reshape(-1),
        array[band:-band, -band:, ...].reshape(-1, array.shape[2])
        if array.ndim == 3
        else array[band:-band, -band:].reshape(-1),
    ]
    return np.concatenate(pieces, axis=0)


def estimate_background(rgb: np.ndarray, alpha: np.ndarray | None = None) -> tuple[np.ndarray, float]:
    gray = rgb_to_gray(rgb)
    height, width = gray.shape
    band = max(4, min(height, width) // 40)
    edge_values = np.concatenate(
        (
            gray[:band, :].reshape(-1),
            gray[-band:, :].reshape(-1),
            gray[band:-band, :band].reshape(-1),
            gray[band:-band, -band:].reshape(-1),
        )
    )
    edge_colors = np.concatenate(
        (
            rgb[:band, :].reshape(-1, 3),
            rgb[-band:, :].reshape(-1, 3),
            rgb[band:-band, :band].reshape(-1, 3),
            rgb[band:-band, -band:].reshape(-1, 3),
        ),
        axis=0,
    )
    if alpha is not None:
        edge_alpha = np.concatenate(
            (
                alpha[:band, :].reshape(-1),
                alpha[-band:, :].reshape(-1),
                alpha[band:-band, :band].reshape(-1),
                alpha[band:-band, -band:].reshape(-1),
            )
        )
        valid = edge_alpha > 16
        if np.any(valid):
            edge_values = edge_values[valid]
            edge_colors = edge_colors[valid]
    # Quantization suppresses antialiasing and a few edge decorations.
    quantized = (edge_colors // 8).astype(np.int16)
    keys = quantized[:, 0] * 4096 + quantized[:, 1] * 64 + quantized[:, 2]
    counts = np.bincount(keys - keys.min())
    mode_index = int(np.argmax(counts))
    mode_key = mode_index + int(keys.min())
    bucket = edge_colors[keys == mode_key]
    background = np.median(bucket, axis=0).astype(np.float32)
    background_gray = float(np.median(edge_values))
    return background, background_gray


def connected_components(mask: np.ndarray, connectivity: int = 8) -> tuple[np.ndarray, list[Component]]:
    """Run-length connected-component labeling without SciPy/OpenCV."""
    binary = np.asarray(mask, dtype=bool)
    height, width = binary.shape
    if not np.any(binary):
        return np.zeros((height, width), dtype=np.int32), []

    runs_by_row: list[list[tuple[int, int, int]]] = []
    parents: list[int] = []
    areas: list[int] = []
    run_count = 0
    for y in range(height):
        row = binary[y]
        padded = np.concatenate(([False], row, [False]))
        changes = np.flatnonzero(padded[1:] != padded[:-1])
        starts = changes[0::2]
        ends = changes[1::2] - 1
        current: list[tuple[int, int, int]] = []
        previous = runs_by_row[-1] if runs_by_row else []
        prev_cursor = 0
        for start, end in zip(starts.tolist(), ends.tolist()):
            parent = run_count
            run_count += 1
            parents.append(parent)
            areas.append(end - start + 1)
            gap = 1 if connectivity == 8 else 0
            while prev_cursor < len(previous) and previous[prev_cursor][1] < start - gap:
                prev_cursor += 1
            scan = prev_cursor
            while scan < len(previous) and previous[scan][0] <= end + gap:
                _union_runs(parents, parent, previous[scan][2])
                scan += 1
            current.append((start, end, parent))
        runs_by_row.append(current)

    roots: dict[int, int] = {}

    def find(item: int) -> int:
        root = item
        while parents[root] != root:
            root = parents[root]
        while parents[item] != item:
            nxt = parents[item]
            parents[item] = root
            item = nxt
        return root

    total_areas: dict[int, int] = {}
    min_x: dict[int, int] = {}
    min_y: dict[int, int] = {}
    max_x: dict[int, int] = {}
    max_y: dict[int, int] = {}
    for y, row_runs in enumerate(runs_by_row):
        for start, end, run in row_runs:
            root = find(run)
            roots[run] = root
            total_areas[root] = total_areas.get(root, 0) + (end - start + 1)
            min_x[root] = min(min_x.get(root, start), start)
            max_x[root] = max(max_x.get(root, end), end)
            min_y[root] = min(min_y.get(root, y), y)
            max_y[root] = max(max_y.get(root, y), y)

    ordered_roots = sorted(total_areas, key=lambda item: (min_y[item], min_x[item], item))
    label_for_root = {root: index + 1 for index, root in enumerate(ordered_roots)}
    labels = np.zeros((height, width), dtype=np.int32)
    stats: list[Component] = []
    for root in ordered_roots:
        x1, y1, x2, y2 = min_x[root], min_y[root], max_x[root], max_y[root]
        bw, bh = x2 - x1 + 1, y2 - y1 + 1
        area = total_areas[root]
        stats.append(
            Component(
                label=label_for_root[root],
                area=area,
                bbox=(x1, y1, x2 + 1, y2 + 1),
                fill_ratio=float(area) / float(max(1, bw * bh)),
            )
        )
    for y, row_runs in enumerate(runs_by_row):
        for start, end, run in row_runs:
            labels[y, start : end + 1] = label_for_root[find(run)]
    return labels, stats


def _union_runs(parents: list[int], a: int, b: int) -> None:
    root_a = a
    while parents[root_a] != root_a:
        root_a = parents[root_a]
    root_b = b
    while parents[root_b] != root_b:
        root_b = parents[root_b]
    if root_a != root_b:
        if root_a < root_b:
            parents[root_b] = root_a
        else:
            parents[root_a] = root_b


def dilate(mask: np.ndarray, radius: int = 1, connectivity: int = 8) -> np.ndarray:
    if radius <= 0:
        return mask.astype(bool, copy=True)
    source = mask.astype(np.uint8)
    padded = np.pad(source, radius, mode="constant")
    out = np.zeros_like(source, dtype=np.uint8)
    offsets = (-radius, 0, radius) if connectivity == 8 else (0,)
    for dy in range(-radius, radius + 1):
        if connectivity == 4 and dy != 0:
            continue
        for dx in range(-radius, radius + 1):
            if connectivity == 4 and dx != 0 and dy != 0:
                continue
            out |= padded[radius + dy : radius + dy + source.shape[0], radius + dx : radius + dx + source.shape[1]]
    return out.astype(bool)


def erode(mask: np.ndarray, radius: int = 1, connectivity: int = 8) -> np.ndarray:
    if radius <= 0:
        return mask.astype(bool, copy=True)
    return ~dilate(~mask.astype(bool), radius, connectivity)


def dominant_color(pixels: np.ndarray, quantize: int = 8) -> tuple[np.ndarray, float]:
    if pixels.size == 0:
        return np.zeros(3, dtype=np.float32), 0.0
    data = pixels.reshape(-1, 3).astype(np.int16)
    quantized = data // quantize
    keys = quantized[:, 0] * 4096 + quantized[:, 1] * 64 + quantized[:, 2]
    values, counts = np.unique(keys, return_counts=True)
    index = int(np.argmax(counts))
    chosen = data[keys == values[index]]
    color = np.median(chosen, axis=0).astype(np.float32)
    return color, float(counts[index]) / float(len(keys))


def region_mask(shape: tuple[int, int], box: Box) -> np.ndarray:
    mask = np.zeros(shape, dtype=bool)
    x1, y1, x2, y2 = box
    mask[y1:y2, x1:x2] = True
    return mask


def ring_mask(shape: tuple[int, int], box: Box, inner: int = 2, outer: int = 5) -> np.ndarray:
    height, width = shape
    x1, y1, x2, y2 = box
    expanded = (
        max(0, x1 - outer),
        max(0, y1 - outer),
        min(width, x2 + outer),
        min(height, y2 + outer),
    )
    outer_mask = region_mask(shape, expanded)
    ix1, iy1 = x1 + inner, y1 + inner
    ix2, iy2 = max(ix1 + 1, x2 - inner), max(iy1 + 1, y2 - inner)
    inner_mask = region_mask(shape, (ix1, iy1, ix2, iy2))
    return outer_mask & ~inner_mask


def safe_median(values: np.ndarray, default: float = 0.0) -> float:
    if values.size == 0:
        return default
    return float(np.median(values))


def quantile(values: np.ndarray, q: float, default: float = 0.0) -> float:
    if values.size == 0:
        return default
    return float(np.quantile(values, q))
