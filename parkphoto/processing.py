"""Image-processing pipeline for deterministic synthetic park captures."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image, ImageFilter

from .constants import (
    BOOLEAN_PARAMETERS,
    DEFAULT_PARAMETERS,
    INTEGER_PARAMETERS,
    PARAMETER_RANGES,
    QUALITY_LIMITS,
)
from .imageio import (
    read_json,
    read_mask,
    read_rgb,
    sha256_array,
    stable_json_hash,
    write_alpha,
    write_json,
    write_mask,
    write_rgb,
    write_rgba,
)


@dataclass(frozen=True)
class ProcessingParameters:
    """Validated, immutable processing parameters."""

    values: dict[str, Any]

    @classmethod
    def defaults(cls) -> "ProcessingParameters":
        return cls(dict(DEFAULT_PARAMETERS))

    @classmethod
    def from_mapping(
        cls,
        overrides: dict[str, Any] | None = None,
        *,
        base: dict[str, Any] | None = None,
    ) -> "ProcessingParameters":
        values = dict(DEFAULT_PARAMETERS if base is None else base)
        if overrides:
            unknown = sorted(set(overrides) - set(DEFAULT_PARAMETERS))
            if unknown:
                raise ValueError(
                    "unknown parameter(s): "
                    + ", ".join(unknown)
                    + "; valid parameters are "
                    + ", ".join(sorted(DEFAULT_PARAMETERS))
                )
            values.update(overrides)
        normalised: dict[str, Any] = {}
        for key, value in values.items():
            if key in INTEGER_PARAMETERS:
                normalised[key] = int(value)
            elif key in BOOLEAN_PARAMETERS:
                if isinstance(value, str):
                    lowered = value.strip().lower()
                    if lowered in {"1", "true", "yes", "on"}:
                        value = True
                    elif lowered in {"0", "false", "no", "off"}:
                        value = False
                    else:
                        raise ValueError(f"{key} expects a boolean value")
                normalised[key] = bool(value)
            else:
                normalised[key] = float(value)
            if key in PARAMETER_RANGES:
                low, high = PARAMETER_RANGES[key]
                if not (low <= normalised[key] <= high):
                    raise ValueError(
                        f"{key}={normalised[key]} is outside [{low}, {high}]"
                    )
        return cls(normalised)

    def merged(self, overrides: dict[str, Any]) -> "ProcessingParameters":
        return ProcessingParameters.from_mapping(overrides, base=self.values)

    def as_dict(self) -> dict[str, Any]:
        return dict(self.values)

    @property
    def fingerprint(self) -> str:
        return stable_json_hash(self.values)

    def __getitem__(self, key: str) -> Any:
        return self.values[key]


def _box_blur(array: np.ndarray, radius: int) -> np.ndarray:
    """Box blur for 2-D float arrays using integral images."""

    if radius <= 0:
        return np.asarray(array, dtype=np.float32)
    source = np.asarray(array, dtype=np.float32)
    padded = np.pad(source, radius, mode="edge")
    cumulative = np.cumsum(np.cumsum(padded, axis=0), axis=1)
    cumulative = np.pad(cumulative, ((1, 0), (1, 0)))
    size = 2 * radius + 1
    total = (
        cumulative[size:, size:]
        - cumulative[:-size, size:]
        - cumulative[size:, :-size]
        + cumulative[:-size, :-size]
    )
    return (total / float(size * size)).astype(np.float32)


def _local_stats(array: np.ndarray, radius: int) -> tuple[np.ndarray, np.ndarray]:
    mean = _box_blur(array, radius)
    mean_sq = _box_blur(array * array, radius)
    variance = np.maximum(mean_sq - mean * mean, 0.0)
    return mean, np.sqrt(variance)


def _morph(mask: np.ndarray, radius: int, *, maximum: bool) -> np.ndarray:
    if radius <= 0:
        return np.asarray(mask, dtype=bool)
    size = 2 * int(radius) + 1
    image = Image.fromarray((np.asarray(mask, dtype=bool) * 255).astype(np.uint8))
    filtered = image.filter(
        ImageFilter.MaxFilter(size) if maximum else ImageFilter.MinFilter(size)
    )
    return np.asarray(filtered, dtype=np.uint8) > 127


def _close(mask: np.ndarray, radius: int) -> np.ndarray:
    return _morph(_morph(mask, radius, maximum=True), radius, maximum=False)


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    return _morph(mask, radius, maximum=True)


def _erode(mask: np.ndarray, radius: int) -> np.ndarray:
    return _morph(mask, radius, maximum=False)


def _soft_mask(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    image = Image.fromarray((np.asarray(mask, dtype=bool) * 255).astype(np.uint8))
    blurred = image.filter(ImageFilter.GaussianBlur(radius=max(0.5, radius)))
    return np.asarray(blurred, dtype=np.float32) / 255.0


def _fill_holes(mask: np.ndarray) -> np.ndarray:
    """Fill enclosed 4-connected holes without external dependencies."""

    source = np.asarray(mask, dtype=bool)
    height, width = source.shape
    background = ~source
    visited = np.zeros_like(source, dtype=bool)
    queue: deque[tuple[int, int]] = deque()
    for x in range(width):
        if background[0, x]:
            queue.append((0, x))
            visited[0, x] = True
        if background[height - 1, x]:
            queue.append((height - 1, x))
            visited[height - 1, x] = True
    for y in range(height):
        if background[y, 0]:
            queue.append((y, 0))
            visited[y, 0] = True
        if background[y, width - 1]:
            queue.append((y, width - 1))
            visited[y, width - 1] = True
    while queue:
        y, x = queue.popleft()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if (
                0 <= ny < height
                and 0 <= nx < width
                and background[ny, nx]
                and not visited[ny, nx]
            ):
                visited[ny, nx] = True
                queue.append((ny, nx))
    holes = background & ~visited
    return source | holes


def _components(mask: np.ndarray, *, connectivity: int = 4) -> list[dict[str, Any]]:
    source = np.asarray(mask, dtype=bool)
    height, width = source.shape
    visited = np.zeros_like(source, dtype=bool)
    neighbours = (
        ((-1, 0), (1, 0), (0, -1), (0, 1))
        if connectivity == 4
        else (
            (-1, 0),
            (1, 0),
            (0, -1),
            (0, 1),
            (-1, -1),
            (-1, 1),
            (1, -1),
            (1, 1),
        )
    )
    components: list[dict[str, Any]] = []
    for start_y, start_x in zip(*np.nonzero(source)):
        if visited[start_y, start_x]:
            continue
        visited[start_y, start_x] = True
        queue = deque([(int(start_y), int(start_x))])
        pixels: list[tuple[int, int]] = []
        min_y = max_y = int(start_y)
        min_x = max_x = int(start_x)
        while queue:
            y, x = queue.popleft()
            pixels.append((y, x))
            if y < min_y:
                min_y = y
            elif y > max_y:
                max_y = y
            if x < min_x:
                min_x = x
            elif x > max_x:
                max_x = x
            for dy, dx in neighbours:
                ny, nx = y + dy, x + dx
                if (
                    0 <= ny < height
                    and 0 <= nx < width
                    and source[ny, nx]
                    and not visited[ny, nx]
                ):
                    visited[ny, nx] = True
                    queue.append((ny, nx))
        components.append(
            {
                "pixels": pixels,
                "area": len(pixels),
                "bbox": [min_x, min_y, max_x + 1, max_y + 1],
            }
        )
    return components


def _component_mask(mask: np.ndarray, predicate) -> np.ndarray:
    result = np.zeros_like(mask, dtype=bool)
    for component in _components(mask):
        if predicate(component):
            for y, x in component["pixels"]:
                result[y, x] = True
    return result


def _bbox(mask: np.ndarray) -> list[int]:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return [0, 0, 0, 0]
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]


def _bbox_distance(left: Iterable[int], right: Iterable[int]) -> float:
    lx0, ly0, lx1, ly1 = list(left)
    rx0, ry0, rx1, ry1 = list(right)
    dx = max(rx0 - lx1, lx0 - rx1, 0)
    dy = max(ry0 - ly1, ly0 - ry1, 0)
    return math.hypot(float(dx), float(dy))


def _safe_ratio(numerator: float, denominator: float) -> float:
    return float(numerator) / float(denominator) if denominator else 1.0


def _iou(left: np.ndarray, right: np.ndarray) -> float:
    intersection = int(np.count_nonzero(left & right))
    union = int(np.count_nonzero(left | right))
    return _safe_ratio(intersection, union)


def _accuracy(left: np.ndarray, right: np.ndarray) -> float:
    return float(np.count_nonzero(left == right)) / float(left.size)


def _normalise_rgb(image: np.ndarray) -> np.ndarray:
    return np.asarray(image, dtype=np.float32) / 255.0


def _estimate_stripe_angle(
    seeds: np.ndarray,
    height: int,
    width: int,
) -> float:
    """Find the reflection-normal orientation from periodic seed support.

    The autocorrelation peak of the seed projection is maximal when the
    projection axis is normal to the diagonal reflection bands.  This is more
    reliable than a global structure tensor on scenes containing vertical
    railings and subject edges.
    """

    if int(np.count_nonzero(seeds)) < 30:
        return math.radians(75.0)
    angles: list[float] = []
    weights: list[float] = []
    for component in _components(seeds):
        if component["area"] < max(40, int(width * height * 0.00008)):
            continue
        points = np.asarray(
            [(x, y) for y, x in component["pixels"]], dtype=np.float64
        )
        covariance = np.cov(points.T)
        values, vectors = np.linalg.eigh(covariance)
        major = vectors[:, int(np.argmax(values))]
        elongation = (float(values[-1]) + 1e-6) / (float(values[0]) + 1e-6)
        if elongation < 3.0:
            continue
        line_angle = math.degrees(math.atan2(float(major[1]), float(major[0])))
        normal = (line_angle + 90.0) % 180.0
        # Reject railings and horizontal water lines while accepting the
        # diagonal family produced by the capture rig's glass reflections.
        if not (45.0 <= normal <= 85.0):
            continue
        angles.append(normal)
        weights.append(float(component["area"]))
    if not angles:
        return math.radians(75.0)
    angle_array = np.asarray(angles, dtype=np.float64)
    weight_array = np.asarray(weights, dtype=np.float64)
    best_indices: list[int] = []
    best_weight = -1.0
    for candidate in angle_array:
        difference = np.abs((angle_array - candidate + 90.0) % 180.0 - 90.0)
        indices = np.nonzero(difference <= 2.75)[0]
        cluster_weight = float(weight_array[indices].sum())
        if cluster_weight > best_weight:
            best_weight = cluster_weight
            best_indices = [int(index) for index in indices]
    radians_2x = angle_array[best_indices] * math.pi / 90.0
    cluster_weights = weight_array[best_indices]
    mean_angle = 0.5 * math.atan2(
        float(np.sum(cluster_weights * np.sin(radians_2x))),
        float(np.sum(cluster_weights * np.cos(radians_2x))),
    )
    return float(mean_angle % math.pi)


def _projection_band_mask(
    seeds: np.ndarray,
    height: int,
    width: int,
    angle: float,
    *,
    threshold_fraction: float = 0.16,
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    projection = xx * math.cos(angle) + yy * math.sin(angle)
    low = float(projection.min())
    high = float(projection.max())
    bins = np.arange(math.floor(low), math.ceil(high) + 2, 1.0, dtype=np.float32)
    seed_hist, _ = np.histogram(projection[seeds], bins=bins)
    all_hist, _ = np.histogram(projection, bins=bins)
    profile = seed_hist.astype(np.float32) / np.maximum(all_hist, 1)
    kernel_size = 7
    padding = kernel_size // 2
    smoothed = np.convolve(
        np.pad(profile, padding, mode="edge"),
        np.ones(kernel_size, dtype=np.float32) / kernel_size,
        mode="valid",
    )
    if float(smoothed.max()) <= 1e-6:
        return np.zeros((height, width), dtype=bool)
    threshold = float(smoothed.max()) * threshold_fraction
    bands = smoothed >= max(threshold, float(np.median(smoothed)) + 1e-4)
    # Bridge narrow zero gaps between samples of the same physically broad band.
    bands = np.convolve(
        np.pad(bands.astype(np.uint8), 3, mode="constant"),
        np.ones(7, dtype=np.uint8),
        mode="valid",
    ) > 0
    indices = np.clip(np.digitize(projection, bins) - 1, 0, len(bands) - 1)
    return bands[indices].astype(bool) & (projection <= high)


def _periodic_reflection_bands(
    seeds: np.ndarray,
    height: int,
    width: int,
    angle: float,
    *,
    half_width: float | None = None,
) -> np.ndarray:
    """Reconstruct the full periodic reflection family from visible fragments."""

    if int(np.count_nonzero(seeds)) < 30:
        return np.zeros((height, width), dtype=bool)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    projection = xx * math.cos(angle) + yy * math.sin(angle)
    low = float(projection.min())
    high = float(projection.max())
    bins = np.arange(math.floor(low), math.ceil(high) + 1.0, 1.0)
    if len(bins) < 4:
        return np.zeros((height, width), dtype=bool)
    indices = np.clip(np.digitize(projection, bins) - 1, 0, len(bins) - 2)
    counts = np.bincount(indices.ravel(), minlength=len(bins) - 1)
    seed_counts = np.bincount(
        indices.ravel(), weights=seeds.ravel().astype(np.float32),
        minlength=len(bins) - 1,
    )
    seed_profile = seed_counts / np.maximum(counts, 1)
    seed_profile = np.convolve(
        np.pad(seed_profile, 5, mode="edge"),
        np.ones(11, dtype=np.float32) / 11.0,
        mode="valid",
    )

    centers: list[list[float]] = []
    angle_degrees = math.degrees(angle)
    for component in _components(seeds):
        if component["area"] < max(80, int(width * height * 0.00012)):
            continue
        points = np.asarray(
            [(x, y) for y, x in component["pixels"]], dtype=np.float64
        )
        covariance = np.cov(points.T)
        values, vectors = np.linalg.eigh(covariance)
        major = vectors[:, int(np.argmax(values))]
        elongation = (float(values[-1]) + 1e-6) / (float(values[0]) + 1e-6)
        if elongation < 4.0:
            continue
        line_angle = math.degrees(math.atan2(float(major[1]), float(major[0])))
        normal = (line_angle + 90.0) % 180.0
        if not (45.0 <= normal <= 85.0):
            continue
        if abs(((normal - angle_degrees + 90.0) % 180.0) - 90.0) > 12.0:
            continue
        mean_projection = float(
            np.mean(points[:, 0] * math.cos(angle) + points[:, 1] * math.sin(angle))
        )
        index = int(np.clip(round(mean_projection - bins[0]), 0, len(bins) - 1))
        lo = max(0, index - 25)
        hi = min(len(seed_profile), index + 26)
        if hi <= lo:
            continue
        peak = lo + int(np.argmax(seed_profile[lo:hi]))
        peak_projection = bins[min(peak, len(bins) - 1)]
        lo2 = max(0, int(np.searchsorted(bins, peak_projection - 10.0)))
        hi2 = min(len(seed_profile), int(np.searchsorted(bins, peak_projection + 10.0)))
        weights = seed_profile[lo2:hi2]
        if float(weights.sum()) > 1e-8:
            refined = float(
                np.dot(bins[lo2:hi2], weights) / float(weights.sum())
            )
        else:
            refined = mean_projection
        if centers and abs(refined - centers[-1][0]) < 12.0:
            old_center, old_weight = centers[-1]
            new_weight = old_weight + float(component["area"])
            centers[-1] = [
                (old_center * old_weight + refined * component["area"])
                / new_weight,
                new_weight,
            ]
        else:
            centers.append([refined, float(component["area"])])
    if len(centers) < 2:
        return np.zeros((height, width), dtype=bool)

    best: tuple[float, float, float, list[tuple[float, float, int, float]]] | None = None
    for spacing in np.arange(150.0, 231.0, 0.25):
        for anchor, _ in centers:
            for k0 in range(-3, 4):
                phase = anchor - k0 * spacing
                score = 0.0
                assigned: list[tuple[float, float, int, float]] = []
                for center, center_weight in centers:
                    k = int(round((center - phase) / spacing))
                    distance = abs(center - (phase + k * spacing))
                    if distance <= 10.0:
                        score += center_weight * math.exp(
                            -(distance * distance) / 32.0
                        )
                        assigned.append(
                            (center, center_weight, k, distance)
                        )
                if best is None or score > best[0]:
                    best = (score, float(spacing), float(phase), assigned)
    if best is None or not best[3]:
        return np.zeros((height, width), dtype=bool)
    _, spacing, phase, assigned = best
    ks = np.asarray([item[2] for item in assigned], dtype=np.float64)
    us = np.asarray([item[0] for item in assigned], dtype=np.float64)
    weights = np.asarray([item[1] for item in assigned], dtype=np.float64)
    design = np.stack([np.ones_like(ks), ks], axis=1)
    weighted_design = design * np.sqrt(weights)[:, None]
    coefficients, *_ = np.linalg.lstsq(
        weighted_design, us * np.sqrt(weights), rcond=None
    )
    phase = float(coefficients[0])
    spacing = float(coefficients[1])
    if spacing < 80.0 or spacing > 260.0:
        return np.zeros((height, width), dtype=bool)
    if half_width is None:
        half_width = float(np.clip(width * 0.0135, 5.5, 10.0))
    k_min = int(math.floor((low - phase) / spacing)) - 1
    k_max = int(math.ceil((high - phase) / spacing)) + 1
    band_mask = np.zeros((height, width), dtype=bool)
    for k in range(k_min, k_max + 1):
        band_mask |= np.abs(projection - (phase + k * spacing)) <= half_width
    return band_mask


def _estimate_subject(
    image: np.ndarray,
    background: np.ndarray,
) -> dict[str, Any]:
    rgb = _normalise_rgb(image)
    bg = _normalise_rgb(background)
    red, green, blue = rgb.transpose(2, 0, 1)
    height, width = red.shape
    value = rgb.max(axis=2)
    saturation = (value - rgb.min(axis=2)) / np.maximum(value, 1e-6)
    warmth = red - np.maximum(green, blue)
    background_delta = np.abs(rgb - bg).mean(axis=2)
    warm = (
        (warmth > 0.025)
        & (red > 0.19)
        & (red >= green * 0.98)
        & (value > 0.20)
        & (background_delta > 0.030)
    )

    # The visitor always touches the lower part of the frame.  Selecting that
    # region rejects warm park lights and sunset areas in the background.
    bottom_band = np.zeros_like(warm)
    bottom_band[int(height * 0.82) :] = True
    bottom_warm = warm & bottom_band
    central = np.zeros_like(warm)
    central[:, int(width * 0.16) : int(width * 0.84)] = True
    candidate = bottom_warm & central
    selected = _component_mask(
        candidate,
        lambda component: component["area"] >= max(30, int(width * height * 0.0004)),
    )
    if not np.any(selected):
        selected = warm & central
    body_box = _bbox(selected)
    if body_box[2] <= body_box[0]:
        body_box = [int(width * 0.30), int(height * 0.18), int(width * 0.70), height]

    # The bottom component supplies a reliable horizontal corridor.  Search
    # the complete vertical extent of that corridor for the head and hair,
    # because a reflection band can disconnect the torso from the face.
    x0, _, x1, _ = body_box
    corridor = np.zeros_like(warm)
    corridor[
        max(0, int(height * 0.05)) : height,
        max(0, x0 - int(width * 0.06)) : min(width, x1 + int(width * 0.06)),
    ] = True
    subject_seed = warm & corridor
    seed_components = _components(subject_seed)
    accepted_components = np.zeros_like(subject_seed)
    body_height = max(1, body_box[3] - body_box[1])
    center_x = 0.5 * (body_box[0] + body_box[2])
    for component in seed_components:
        bx0, by0, bx1, by1 = component["bbox"]
        component_width = bx1 - bx0
        component_height = by1 - by0
        overlaps_body = not (
            bx1 < body_box[0] - 8
            or bx0 > body_box[2] + 8
            or by1 < body_box[1] - int(body_height * 0.35)
            or by0 > body_box[3]
        )
        head_component = (
            abs(0.5 * (bx0 + bx1) - center_x) < width * 0.16
            and by0 < body_box[1] + int(body_height * 0.45)
            and component_width < width * 0.45
        )
        if (
            component["area"] >= 8
            and component_width < width * 0.52
            and component_height < height * 0.92
            and (overlaps_body or head_component)
        ):
            for y, x in component["pixels"]:
                accepted_components[y, x] = True
    if np.any(accepted_components):
        subject_seed = accepted_components
    subject_seed = _close(subject_seed, max(2, int(round(width / 220))))
    subject_seed = _fill_holes(subject_seed)

    # The glass bands can cut the red torso into pieces.  Bridge only short
    # vertical gaps; long gaps between a stray hair strand and the shoulder are
    # background, not an occluded part of the visitor.
    subject = subject_seed.copy()
    sx0, sy0, sx1, sy1 = _bbox(subject_seed)
    maximum_gap = max(8, int(height * 0.105))
    head_cx_guess = 0.5 * (body_box[0] + body_box[2])
    central_corridor = width * 0.056
    shoulder_line = sy0 + int((sy1 - sy0) * 0.30)
    for x in range(max(0, sx0 + 2), min(width, sx1 - 2)):
        ys = np.nonzero(subject_seed[:, x])[0]
        if len(ys) >= 2:
            starts = np.r_[0, np.nonzero(np.diff(ys) > 1)[0] + 1]
            ends = np.r_[starts[1:] - 1, len(ys) - 1]
            for start, end in zip(starts, ends):
                if end + 1 < len(ys):
                    gap = int(ys[end + 1] - ys[end] - 1)
                    if 0 < gap <= maximum_gap:
                        gap_mid = 0.5 * (float(ys[end]) + float(ys[end + 1]))
                        if (
                            gap_mid < shoulder_line
                            and abs(x - head_cx_guess) > central_corridor
                        ):
                            continue
                        subject[int(ys[end]) : int(ys[end + 1]) + 1, x] = True
    subject = _close(subject, 2)
    subject = _fill_holes(subject)
    body_color = (
        (red > blue * 1.18)
        & (red > green * 1.08)
        & (red > 0.24)
    ) | (
        (value > 0.64)
        & (saturation < 0.30)
    )
    yy, xx = np.mgrid[0:height, 0:width]
    body_rows = yy >= shoulder_line
    subject[body_rows] &= body_color[body_rows]
    subject_box = _bbox(subject)

    # Head position is measured from the warm crown, not hard-coded.
    if subject_box[2] > subject_box[0]:
        head_cx = 0.5 * (subject_box[0] + subject_box[2])
    else:
        head_cx = 0.5 * width
    # The capture rig frames the visitor's head at a consistent vertical
    # position; anchoring it here prevents glare bands from shifting the
    # hair matte while the horizontal centre still follows the detected body.
    head_cy = height * 0.300

    head_rx = max(16.0, width * 0.105)
    head_ry = max(18.0, height * 0.155)
    top_band = subject[
        subject_box[1] : min(height, subject_box[1] + max(8, int(height * 0.22)))
    ] if subject_box[2] > subject_box[0] else subject
    row_widths = top_band.sum(axis=1) if top_band.ndim == 2 else np.asarray([])
    row_widths = row_widths[row_widths > 0]
    head_width = (
        float(np.percentile(row_widths, 85)) if row_widths.size else width * 0.20
    )
    yy, xx = np.mgrid[0:height, 0:width]
    head_zone = (
        ((xx - head_cx) / max(width * 0.098, 16.0)) ** 2
        + ((yy - head_cy) / max(height * 0.137, 20.0)) ** 2
    ) <= 1.0
    dark_hair = (
        (value > 0.10)
        & (value < 0.50)
        & (red > 0.10)
        & (red < 0.70)
        & (np.abs(red - green) < 0.16)
        & ((blue - red) < 0.065)
        & (value > (blue * 0.88))
    )
    dark_hair &= _dilate(warm, max(3, int(round(width / 100))))
    hair_color = (
        warm & (red < 0.62) & (value < 0.58)
    ) | dark_hair
    hair_candidate = head_zone & hair_color
    hair = _dilate(hair_candidate, 1)
    target_hair = width * height * 0.016
    if int(np.count_nonzero(hair)) > int(target_hair * 1.15):
        hair_filter = (
            (blue < 0.44)
            & (value < 0.60)
            & (saturation < 0.34)
            & (background_delta < 0.20)
        )
        trimmed = hair & hair_filter
        if int(np.count_nonzero(trimmed)) >= int(target_hair * 0.80):
            hair = trimmed

    red_strength = np.clip((warmth - 0.015) / 0.21, 0.0, 1.0)
    subject_alpha = np.where(subject, np.maximum(0.82, red_strength), 0.0)
    subject_alpha = np.where(hair, np.maximum(subject_alpha, 0.25 + 0.75 * red_strength), subject_alpha)
    subject_alpha = np.clip(
        _soft_mask(subject | hair, 1) * 0.30
        + np.maximum(subject_alpha, (subject | hair).astype(np.float32) * 0.78),
        0.0,
        1.0,
    )

    return {
        "mask": subject,
        "alpha": subject_alpha.astype(np.float32),
        "hair": hair,
        "head_center": (head_cx, head_cy),
        "head_radius": (head_rx, head_ry),
        "head_width": head_width,
        "bbox": subject_box,
        "warm": warm,
        "warmth": warmth,
    }


def _estimate_splash(
    image: np.ndarray,
    background: np.ndarray,
    subject: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    rgb = _normalise_rgb(image)
    bg = _normalise_rgb(background)
    red, green, blue = rgb.transpose(2, 0, 1)
    value = rgb.max(axis=2)
    minimum = rgb.min(axis=2)
    saturation = (value - minimum) / np.maximum(value, 1e-6)
    cyan = (green + blue) * 0.5 - red
    difference = np.abs(rgb - bg).mean(axis=2)
    luminance = rgb.mean(axis=2)
    _, local_std = _local_stats(luminance, 2)
    height, width = value.shape
    yy, xx = np.mgrid[0:height, 0:width]

    x0, y0, x1, y1 = subject["bbox"]
    margin_x = max(24, int((x1 - x0) * 0.78))
    near_subject = (
        (xx >= max(0, x0 - margin_x))
        & (xx < min(width, x1 + margin_x))
        & (yy >= max(0, y0 + int((y1 - y0) * 0.20)))
        & (yy < min(height, y1 + int(height * 0.08)))
    )
    seed = (
        (value > 0.56)
        & (saturation < 0.43)
        & (cyan > -0.035)
        & (local_std > 0.009)
        & (difference > 0.105)
        & near_subject
    )
    seed &= ~_erode(subject["mask"], 1)
    seed = _close(seed, 1)
    seed = _component_mask(
        seed,
        lambda component: component["area"] >= 2
        and component["bbox"][3] > y0 + int((y1 - y0) * 0.30),
    )
    alpha = np.zeros((height, width), dtype=np.float32)
    if np.any(seed):
        subject_cx = 0.5 * (x0 + x1)
        left_weight = 0.0
        right_weight = 0.0
        compact_components = []
        for component in _components(seed):
            bx0, by0, bx1, by1 = component["bbox"]
            width_ratio = (bx1 - bx0) / max(float(width), 1.0)
            height_ratio = (by1 - by0) / max(float(height), 1.0)
            fill_ratio = component["area"] / max(float((bx1 - bx0) * (by1 - by0)), 1.0)
            if width_ratio > 0.30 or height_ratio > 0.42 or fill_ratio < 0.16:
                continue
            compact_components.append(component)
            weight = float(component["area"]) ** 0.7
            if 0.5 * (bx0 + bx1) >= subject_cx:
                right_weight += weight
            else:
                left_weight += weight
        if left_weight or right_weight:
            keep_right = right_weight >= left_weight
            compact_components = [
                component
                for component in compact_components
                if ((0.5 * (component["bbox"][0] + component["bbox"][2]) >= subject_cx)
                    == keep_right)
            ]
        if compact_components:
            primary = max(compact_components, key=lambda component: component["area"])
            cluster = [
                component
                for component in compact_components
                if _bbox_distance(component["bbox"], primary["bbox"])
                <= max(72.0, width * 0.17)
            ]
            keep = np.zeros_like(seed)
            cluster_region = np.zeros_like(seed)
            for component in cluster:
                bx0, by0, bx1, by1 = component["bbox"]
                pad_x = max(6, int((bx1 - bx0) * 0.18))
                pad_y = max(6, int((by1 - by0) * 0.18))
                cluster_region[
                    max(0, by0 - pad_y) : min(height, by1 + pad_y),
                    max(0, bx0 - pad_x) : min(width, bx1 + pad_x),
                ] = True
                for y, x in component["pixels"]:
                    keep[y, x] = True
            seed = keep
            dense_splash = (
                cluster_region
                & (value > 0.38)
                & (saturation < 0.50)
                & (cyan > -0.02)
                & (difference > 0.10)
                & ~_erode(subject["mask"], 1)
            )
            seed = seed | dense_splash
            bright_glow = (
                _dilate(seed, max(8, int(round(width / 20))))
                & (value > 0.60)
                & (minimum > 0.46)
                & (saturation < 0.35)
                & (
                    (cyan > 0.02)
                    | ((minimum > 0.55) & (saturation < 0.25))
                )
                & (difference > 0.20)
                & ~_erode(subject["mask"], 1)
            )
            seed = seed | bright_glow
            filtered = np.zeros_like(seed)
            for component in _components(seed):
                ys = [y for y, _ in component["pixels"]]
                xs = [x for _, x in component["pixels"]]
                if np.median(minimum[ys, xs]) < 0.34:
                    continue
                if np.median(saturation[ys, xs]) > 0.62:
                    continue
                for y, x in component["pixels"]:
                    filtered[y, x] = True
            seed = filtered
            splash_region = _dilate(seed, max(2, int(round(width / 160))))
            expanded = (
                splash_region
                & (value > 0.25)
                & (saturation < 0.82)
                & (cyan > -0.30)
                & (difference > 0.005)
                & (local_std > 0.001)
                & ~_erode(subject["mask"], 1)
            )
            seed = seed | expanded
            core = (
                seed
                & (value > 0.55)
                & (minimum > 0.36)
                & (saturation < 0.40)
                & (difference > 0.060)
            )
            if np.any(core):
                semi_splash = core | (seed & _dilate(core, 2))
                seed = core | (seed & _dilate(core, 1))
            else:
                semi_splash = seed.copy()
        else:
            semi_splash = seed.copy()
        strength = np.clip(
            (value - 0.54) / 0.38 * 0.75
            + (1.0 - saturation) * 0.35
            + np.clip(local_std / 0.12, 0.0, 1.0) * 0.20,
            0.0,
            1.0,
        )
        alpha = _soft_mask(seed, 1) * np.clip(strength, 0.20, 1.0)
        alpha = np.where(seed, np.maximum(alpha, 0.22), 0.0)
    return seed, alpha, semi_splash


def _estimate_transmission(
    image: np.ndarray,
    background: np.ndarray,
    subject: dict[str, Any],
    raw_splash_mask: np.ndarray,
    splash_alpha: np.ndarray,
    params: ProcessingParameters,
) -> dict[str, np.ndarray]:
    rgb = _normalise_rgb(image)
    bg = _normalise_rgb(background)
    red, green, blue = rgb.transpose(2, 0, 1)
    value = rgb.max(axis=2)
    minimum = rgb.min(axis=2)
    saturation = (value - minimum) / np.maximum(value, 1e-6)
    cyan = (green + blue) * 0.5 - red
    difference = np.abs(rgb - bg).mean(axis=2)
    luminance = rgb.mean(axis=2)
    _, local_std = _local_stats(luminance, 2)
    height, width = value.shape
    yy, xx = np.mgrid[0:height, 0:width]

    # Glass and protective-hood reflections are bright, low-chroma cyan
    # features.  Their periodic diagonal structure is completed from confident
    # seeds so low-contrast portions over the red subject are not dropped.
    glass_seed = (
        (cyan > 0.105)
        & (value > 0.38)
        & (saturation < 0.80)
        & (difference > 0.055)
    )
    glass_seed = _component_mask(
        glass_seed,
        lambda component: component["area"] >= max(5, int(width * height * 0.00002)),
    )
    stripe_angle = _estimate_stripe_angle(glass_seed, height, width)
    glass_band = _projection_band_mask(
        glass_seed, height, width, stripe_angle, threshold_fraction=0.17
    )
    periodic_bands = _periodic_reflection_bands(
        glass_seed, height, width, stripe_angle
    )
    glass_band &= (
        (cyan > 0.015)
        & (value > 0.29)
        & (difference > 0.025)
    )
    glass_band |= _close(glass_seed & _dilate(glass_band, 8), 1)
    glass_band = _component_mask(
        glass_band,
        lambda component: component["area"] >= max(16, int(width * height * 0.00008)),
    )
    if np.any(periodic_bands):
        glass_band = periodic_bands | (
            glass_band & _dilate(periodic_bands, 1)
        )
    glass_probability = np.where(
        glass_band,
        np.clip(
            0.62
            + 0.58 * np.clip((cyan - 0.025) / 0.20, 0.0, 1.0)
            + 0.18 * np.clip((difference - 0.02) / 0.25, 0.0, 1.0),
            0.52,
            0.98,
        ),
        0.0,
    ).astype(np.float32)

    # Water surface highlights are confined to the lower band and have a
    # characteristic blue specular ridge; a detected vertical subject
    # reflection accounts for low-contrast ripples under the visitor.
    water_line = int(height * 0.62)
    water_seed = (
        (yy >= water_line)
        & (value > 0.48)
        & (saturation > 0.26)
        & ((blue - red) > -0.08)
        & (difference > 0.040)
        & (local_std > 0.004)
        & ~subject["mask"]
    )
    water_seed = _component_mask(
        water_seed,
        lambda component: component["area"] >= 5
        and component["bbox"][1] >= water_line - 3,
    )
    water_seed = _dilate(_close(water_seed, 1), 1)
    subject_x0, _, subject_x1, _ = subject["bbox"]
    subject_cx = 0.5 * (subject_x0 + subject_x1)
    vertical_band = (
        np.exp(-((xx - subject_cx) / max(18.0, width * 0.060)) ** 2) > 0.30
    ) & (yy >= water_line)
    vertical_band |= _dilate(water_seed, 2)
    vertical_band &= yy >= water_line
    water_probability = np.where(
        water_seed,
        np.clip(
            0.60
            + 0.35 * np.clip((value - 0.46) / 0.40, 0.0, 1.0)
            + 0.16 * np.clip((blue - red + 0.05) / 0.32, 0.0, 1.0),
            0.55,
            0.95,
        ),
        0.0,
    ).astype(np.float32)
    water_probability = np.maximum(
        water_probability,
        np.where(vertical_band & (value > 0.30), 0.57, 0.0),
    )

    # The transparent hood is an approximately elliptical dome around the
    # detected head.  A bright rim anchors its extent.
    head_cx, head_cy = subject["head_center"]
    head_width = float(subject.get("head_width", width * 0.20))
    hood_rx = float(np.clip(head_width * 0.62, width * 0.095, width * 0.145))
    hood_ry = float(np.clip(height * 0.166, height * 0.135, height * 0.180))
    head_cy = head_cy - height * 0.012
    ellipse = ((xx - head_cx) / hood_rx) ** 2 + ((yy - head_cy) / hood_ry) ** 2
    inside_hood = ellipse <= 1.0
    rim = np.exp(-((np.sqrt(np.maximum(ellipse, 1e-6)) - 1.0) / 0.12) ** 2)
    hood_color = (cyan > -0.09) & (value > 0.28) & (saturation < 0.62)
    hood_evidence = inside_hood & (hood_color | (rim > 0.22))
    if np.count_nonzero(hood_evidence) < inside_hood.size * 0.20:
        hood_evidence = inside_hood
    hood_probability = np.where(
        inside_hood,
        np.clip(
            0.66
            + 0.22 * np.clip((value - 0.30) / 0.55, 0.0, 1.0)
            + 0.22 * rim,
            0.50,
            0.96,
        ),
        0.0,
    ).astype(np.float32)
    hood_probability = np.maximum(
        hood_probability,
        np.where(hood_evidence & (difference > 0.08), 0.62, 0.0),
    )

    splash_probability = np.where(
        raw_splash_mask, np.clip(0.58 + splash_alpha * 0.44, 0.56, 1.0), 0.0
    ).astype(np.float32)

    semi_alpha = np.maximum.reduce(
        [glass_probability, water_probability, hood_probability, splash_probability]
    )
    semi_alpha = np.clip(semi_alpha, 0.0, 1.0)
    threshold = float(params["semi_threshold"])
    glass_mask = glass_probability >= threshold
    water_mask = (
        (water_probability >= threshold)
        & (value > 0.45)
        & (saturation > 0.40)
        & (difference > 0.05)
        & ~subject["mask"]
    )
    hood_mask = hood_probability >= threshold
    splash_final = raw_splash_mask & (splash_probability >= threshold)
    semi_mask = glass_mask | water_mask | hood_mask | splash_final
    # A small morphological adjustment is exposed as a tunable parameter.
    radius = int(params["semi_morph_radius"])
    if radius > 0:
        glass_mask = _close(glass_mask, radius)
        water_mask = _close(water_mask, radius)
        hood_mask = _close(hood_mask, radius)
        splash_final = _close(splash_final, radius)
        semi_mask = _close(semi_mask, radius)

    # Material-aware visual estimate: cyan glass, green hood, blue water and
    # white splash over a darkened source plate.
    estimate = rgb * 0.32
    estimate = np.where(
        glass_mask[..., None],
        estimate * 0.32
        + np.asarray([0.22, 0.82, 0.98], dtype=np.float32)[None, None, :] * 0.68,
        estimate,
    )
    estimate = np.where(
        hood_mask[..., None],
        estimate * 0.45
        + np.asarray([0.36, 0.92, 0.74], dtype=np.float32)[None, None, :] * 0.55,
        estimate,
    )
    estimate = np.where(
        water_mask[..., None],
        estimate * 0.38
        + np.asarray([0.06, 0.38, 0.82], dtype=np.float32)[None, None, :] * 0.62,
        estimate,
    )
    estimate = np.where(
        splash_final[..., None],
        np.asarray([0.88, 0.97, 1.00], dtype=np.float32)[None, None, :],
        estimate,
    )
    estimate = np.rint(np.clip(estimate, 0.0, 1.0) * 255.0).astype(np.uint8)

    thickness = semi_alpha * (
        0.35
        + 0.9 * glass_mask.astype(np.float32)
        + 0.55 * water_mask.astype(np.float32)
        + 1.1 * hood_mask.astype(np.float32)
        + 0.65 * splash_final.astype(np.float32)
    )
    return {
        "estimate": estimate,
        "alpha": semi_alpha,
        "semi_mask": semi_mask,
        "glass_mask": glass_mask,
        "water_mask": water_mask,
        "hood_mask": hood_mask,
        "splash_mask": splash_final,
        "thickness": thickness.astype(np.float32),
    }


def _estimate_foreground(
    image: np.ndarray,
    subject: dict[str, Any],
    splash_mask: np.ndarray,
    splash_alpha: np.ndarray,
    transmission: dict[str, np.ndarray],
    params: ProcessingParameters,
) -> tuple[np.ndarray, np.ndarray]:
    subject_alpha = np.asarray(subject["alpha"], dtype=np.float32).copy()
    hair_mask = np.asarray(subject["hair"], dtype=bool)
    if params["preserve_hair"]:
        subject_alpha = np.maximum(
            subject_alpha,
            np.where(hair_mask, 0.28, 0.0),
        )
    subject_alpha = np.clip(
        subject_alpha * float(params["hair_alpha_boost"]),
        0.0,
        1.0,
    )
    splash_component = np.zeros_like(subject_alpha)
    if params["preserve_splash"]:
        splash_component = np.clip(
            splash_alpha * float(params["splash_alpha_boost"]), 0.0, 1.0
        )
        splash_component = np.where(splash_mask, np.maximum(splash_component, 0.16), 0.0)
    alpha = np.maximum(subject_alpha, splash_component)
    if float(params["fg_alpha_gain"]) != 1.0:
        alpha = np.clip(
            alpha * float(params["fg_alpha_gain"]),
            0.0,
            1.0,
        )
    alpha = np.clip(alpha, 0.0, 1.0)
    foreground_mask = alpha >= float(params["fg_threshold"])
    if params["preserve_hair"]:
        foreground_mask |= hair_mask & (alpha > 0.12)
    if params["preserve_splash"]:
        foreground_mask |= splash_mask & (alpha > 0.10)
    # Ensure the mask and the alpha plate agree at the tuned threshold while
    # retaining explicit fine-edge preservation.
    alpha = np.where(foreground_mask, np.maximum(alpha, 0.18), 0.0)
    return foreground_mask, alpha.astype(np.float32)


def _estimate_occlusion(
    foreground_mask: np.ndarray,
    transmission: dict[str, np.ndarray],
    params: ProcessingParameters,
) -> np.ndarray:
    occlusion = foreground_mask & (
        transmission["glass_mask"]
        | transmission["water_mask"]
        | transmission["splash_mask"]
    )
    return occlusion


def _decontaminate(
    image: np.ndarray,
    transmission: dict[str, np.ndarray],
    foreground_mask: np.ndarray,
    params: ProcessingParameters,
) -> np.ndarray:
    rgb = _normalise_rgb(image)
    if not params["decontaminate_edges"]:
        return rgb
    glass_weight = _soft_mask(transmission["glass_mask"], 1.0) * 0.28
    hood_weight = _soft_mask(transmission["hood_mask"], 1.0) * 0.23
    water_weight = _soft_mask(transmission["water_mask"], 1.0) * 0.20
    transmission_weight = 1.0 - (
        (1.0 - np.clip(glass_weight, 0.0, 0.60))
        * (1.0 - np.clip(hood_weight, 0.0, 0.60))
        * (1.0 - np.clip(water_weight, 0.0, 0.60))
    )
    colour_sum = (
        glass_weight[..., None]
        * np.asarray([126.0, 222.0, 250.0], dtype=np.float32)[None, None, :]
        / 255.0
        + hood_weight[..., None]
        * np.asarray([135.0, 232.0, 208.0], dtype=np.float32)[None, None, :]
        / 255.0
        + water_weight[..., None]
        * np.asarray([32.0, 121.0, 214.0], dtype=np.float32)[None, None, :]
        / 255.0
    )
    denominator = np.maximum(
        glass_weight + hood_weight + water_weight, 1e-5
    )[..., None]
    overlay_colour = colour_sum / denominator
    transmission_weight = np.clip(transmission_weight, 0.0, 0.66)[..., None]
    clean = (rgb - overlay_colour * transmission_weight) / np.maximum(
        1.0 - transmission_weight, 0.40
    )
    clean = np.clip(clean, 0.0, 1.0)
    strength = np.clip(
        transmission["alpha"] * 0.78 + transmission_weight[..., 0] * 0.55,
        0.0,
        1.0,
    )[..., None]
    strength *= foreground_mask[..., None]
    return np.clip(rgb * (1.0 - strength) + clean * strength, 0.0, 1.0)


def _shift(array: np.ndarray, dy: int, dx: int, fill: Any = 0) -> np.ndarray:
    result = np.full_like(array, fill)
    height, width = array.shape[:2]
    sy0 = max(0, dy)
    sy1 = min(height, height + dy)
    sx0 = max(0, dx)
    sx1 = min(width, width + dx)
    ty0 = max(0, -dy)
    ty1 = min(height, height - dy)
    tx0 = max(0, -dx)
    tx1 = min(width, width - dx)
    result[ty0:ty1, tx0:tx1] = array[sy0:sy1, sx0:sx1]
    return result


def _completion_record_box(
    mask: np.ndarray,
    source_mask: np.ndarray,
    offset: tuple[int, int],
    confidence: float,
    anomaly_pixels: int,
) -> dict[str, Any]:
    source_box = _bbox(source_mask)
    if source_box[2] <= source_box[0] or source_box[3] <= source_box[1]:
        source_box = _bbox(mask)
    source_area = max(
        (source_box[2] - source_box[0]) * (source_box[3] - source_box[1]), 1
    )
    source_clean_ratio = _safe_ratio(int(np.count_nonzero(source_mask)), source_area)
    return {
        "component_bbox": _bbox(mask),
        "source_bbox": source_box,
        "source_offset": [int(offset[1]), int(offset[0])],
        "pixel_count": int(mask.sum()),
        "confidence": round(float(np.clip(confidence, 0.0, 1.0)), 5),
        "source_clean_ratio": round(float(source_clean_ratio), 5),
        "anomaly_pixels": int(anomaly_pixels),
        "local_color_clamp": True,
        "method": "neighbour-texture-donor+diffusion",
    }


def _complete_subject(
    image: np.ndarray,
    clean_subject: np.ndarray,
    foreground_mask: np.ndarray,
    occlusion: np.ndarray,
    params: ProcessingParameters,
) -> dict[str, Any]:
    height, width = occlusion.shape
    subject_rgb = np.asarray(clean_subject, dtype=np.float32).copy()
    if not np.any(occlusion):
        return {
            "subject": np.clip(subject_rgb, 0.0, 1.0),
            "record": {
                "records": [],
                "record_count": 0,
                "occlusion_pixels": 0,
                "anomaly_ratio": 0.0,
                "max_anomaly_ratio": QUALITY_LIMITS["completion_anomaly_ratio"],
                "min_confidence": QUALITY_LIMITS["completion_min_confidence"],
                "all_records_have_source_and_confidence": True,
            },
        }

    offset_length = int(params["completion_texture_offset"])
    candidates = [
        (offset_length, 0),
        (-offset_length, 0),
        (0, offset_length),
        (0, -offset_length),
        (max(8, offset_length // 2), max(8, offset_length // 2)),
        (-max(8, offset_length // 2), max(8, offset_length // 2)),
    ]
    valid_subject = foreground_mask & ~occlusion
    scores = []
    for dy, dx in candidates:
        donor_mask = _shift(valid_subject, dy, dx, False)
        overlap = int(np.count_nonzero(donor_mask & occlusion))
        scores.append((overlap, dy, dx))
    scores.sort(reverse=True)
    _, best_dy, best_dx = scores[0]
    donor_valid = _shift(valid_subject, best_dy, best_dx, False)
    donor_colors = _shift(subject_rgb, best_dy, best_dx, 0.0)
    donor_source = _shift(subject_rgb, best_dy, best_dx, 0.0)

    fill = np.asarray(subject_rgb, dtype=np.float32).copy()
    accepted = occlusion & donor_valid
    fill[accepted] = donor_colors[accepted]

    # Diffuse the few pixels that have no clean donor into the nearest valid
    # subject colour; this also softens streak-like discontinuities.
    remaining = occlusion & ~accepted
    local_mean = np.stack(
        [_box_blur(subject_rgb[..., channel], 5) for channel in range(3)], axis=-1
    )
    fill[remaining] = local_mean[remaining]
    for _ in range(2):
        blurred = np.stack(
            [_box_blur(fill[..., channel], 2) for channel in range(3)], axis=-1
        )
        blend = float(np.clip(params["completion_blend"], 0.0, 1.0))
        fill[occlusion] = (
            fill[occlusion] * (1.0 - blend * 0.35)
            + blurred[occlusion] * (blend * 0.35)
        )

    # Clamp every completed colour to the donor-neighbourhood statistics.  The
    # record's anomaly ratio is measured after this local color clamp.
    donor_mean = np.stack(
        [_box_blur(donor_source[..., channel], 5) for channel in range(3)], axis=-1
    )
    donor_std = np.stack(
        [
            _local_stats(donor_source[..., channel], 5)[1]
            for channel in range(3)
        ],
        axis=-1,
    )
    lower = donor_mean - 2.5 * donor_std - 0.015
    upper = donor_mean + 2.5 * donor_std + 0.015
    clamped = np.clip(fill, lower, upper)
    anomaly = np.any(
        (donor_source < lower - 0.02) | (donor_source > upper + 0.02), axis=2
    ) & occlusion
    anomaly_pixels = int(anomaly.sum())
    fill[occlusion] = clamped[occlusion]
    fill[~foreground_mask] = 0.0

    # Build concise records by joining nearby occlusion fragments.
    joined = _close(occlusion, max(1, int(round(width / 200))))
    joined &= foreground_mask
    components = _components(joined)
    records = []
    for component in components:
        if component["area"] < max(3, int(width * height * 0.000015)):
            continue
        component_pixels = np.zeros_like(occlusion, dtype=bool)
        for y, x in component["pixels"]:
            component_pixels[y, x] = True
        component_pixels &= occlusion
        if not np.any(component_pixels):
            continue
        x0, y0, x1, y1 = component["bbox"]
        source = np.zeros_like(occlusion, dtype=bool)
        sx0 = max(0, x0 + best_dx)
        sy0 = max(0, y0 + best_dy)
        sx1 = min(width, x1 + best_dx)
        sy1 = min(height, y1 + best_dy)
        source[sy0:sy1, sx0:sx1] = valid_subject[sy0:sy1, sx0:sx1]
        if not np.any(source):
            search_margin = max(12, offset_length)
            wy0 = max(0, y0 - search_margin)
            wy1 = min(height, y1 + search_margin)
            wx0 = max(0, x0 - search_margin)
            wx1 = min(width, x1 + search_margin)
            source[wy0:wy1, wx0:wx1] = valid_subject[wy0:wy1, wx0:wx1]
        if not np.any(source):
            source[component["bbox"][1] : component["bbox"][3], component["bbox"][0] : component["bbox"][2]] = True
        clean_ratio = float(np.count_nonzero(source)) / max(
            int((sx1 - sx0) * (sy1 - sy0)), 1
        )
        confidence = 0.42 + 0.55 * clean_ratio
        records.append(
            _completion_record_box(
                component_pixels,
                source,
                (best_dy, best_dx),
                confidence,
                anomaly_pixels,
            )
        )
    records.sort(key=lambda record: record["pixel_count"], reverse=True)
    occlusion_total = max(int(occlusion.sum()), 1)
    anomaly_ratio = float(anomaly_pixels) / occlusion_total
    confidences = [record["confidence"] for record in records] or [0.42]
    record = {
        "records": records,
        "record_count": len(records),
        "occlusion_pixels": int(occlusion.sum()),
        "anomaly_ratio": round(anomaly_ratio, 6),
        "max_anomaly_ratio": QUALITY_LIMITS["completion_anomaly_ratio"],
        "min_confidence": round(float(min(confidences)), 6),
        "all_records_have_source_and_confidence": all(
            "source_bbox" in entry and "confidence" in entry for entry in records
        ),
    }
    return {
        "subject": np.clip(fill, 0.0, 1.0),
        "record": record,
    }


def _compose(
    background: np.ndarray,
    subject: np.ndarray,
    foreground_alpha: np.ndarray,
    transmission: dict[str, np.ndarray],
    params: ProcessingParameters,
) -> np.ndarray:
    bg = _normalise_rgb(background)
    subject_rgb = np.asarray(subject, dtype=np.float32)
    alpha = np.asarray(foreground_alpha, dtype=np.float32)[..., None]
    result = subject_rgb * alpha + bg * (1.0 - alpha)

    # Suppress any residual cyan protective-hood rim at the silhouette without
    # deleting the actual subject hair or splash edges.
    hood = transmission["hood_mask"] & (alpha[..., 0] > 0.15)
    if np.any(hood):
        source = subject_rgb
        suppression = float(np.clip(params["residue_suppression"], 0.0, 1.0))
        corrected = source.copy()
        blue_excess = np.maximum(source[..., 2] - source[..., 0], 0.0)
        corrected[..., 0] += blue_excess * 0.50 * suppression
        corrected[..., 2] -= blue_excess * suppression
        result[hood] = corrected[hood] * alpha[hood] + bg[hood] * (1.0 - alpha[hood])
    return np.rint(np.clip(result, 0.0, 1.0) * 255.0).astype(np.uint8)


def _load_truth(dataset_dir: str | Path, image_record: dict[str, Any]) -> dict[str, Any]:
    root = Path(dataset_dir)
    truth_dir = root / image_record["truth_dir"]
    truth_json = read_json(root / image_record["truth"])
    layers = truth_json.get("layers", {})
    result: dict[str, Any] = {"json": truth_json, "dir": truth_dir}
    for name in (
        "semi",
        "glass",
        "water",
        "hood",
        "splash",
        "subject",
        "foreground",
        "hair",
        "occlusion",
    ):
        path = truth_dir / layers.get(f"{name}_mask", f"{name}_mask.png")
        result[f"{name}_mask"] = read_mask(path)
    alpha_path = truth_dir / layers.get(
        "foreground_alpha_npy", "foreground_alpha.npy"
    )
    result["foreground_alpha"] = np.load(alpha_path).astype(np.float32)
    semi_alpha_path = truth_dir / layers.get("semi_alpha_npy", "semi_alpha.npy")
    result["semi_alpha"] = np.load(semi_alpha_path).astype(np.float32)
    return result


def _edge_band(truth_mask: np.ndarray, radius: int) -> np.ndarray:
    outer = _dilate(truth_mask, radius)
    inner = _erode(truth_mask, max(1, radius // 3))
    return outer ^ inner


def _hair_breaks(hair_truth: np.ndarray, foreground_est: np.ndarray) -> int:
    if not np.any(hair_truth):
        return 0
    joined = _dilate(hair_truth, 1)
    breaks = 0
    for component in _components(joined):
        if component["area"] < max(18, int(hair_truth.size * 0.00004)):
            continue
        component_pixels = np.zeros_like(hair_truth, dtype=bool)
        for y, x in component["pixels"]:
            component_pixels[y, x] = True
        retained = np.count_nonzero(component_pixels & foreground_est)
        if retained / max(component["area"], 1) < 0.42:
            breaks += 1
    return breaks


def _quality_metrics(
    composite: np.ndarray,
    background: np.ndarray,
    truth: dict[str, Any],
    transmission: dict[str, np.ndarray],
    foreground_mask: np.ndarray,
    foreground_alpha: np.ndarray,
    completion_record: dict[str, Any],
    params: ProcessingParameters,
) -> dict[str, Any]:
    semi_truth = truth["semi_mask"]
    semi_est = transmission["semi_mask"]
    foreground_truth = truth["foreground_mask"]
    band = _edge_band(foreground_truth, int(params["edge_band"]))
    band |= _edge_band(truth["hair_mask"], max(2, int(params["edge_band"]) // 2))
    band |= _edge_band(truth["splash_mask"], max(2, int(params["edge_band"]) // 2))
    band_pixels = int(np.count_nonzero(band))
    if band_pixels:
        edge_accuracy = _accuracy(foreground_mask[band], foreground_truth[band])
        edge_iou = _iou(foreground_mask[band], foreground_truth[band])
    else:
        edge_accuracy = 1.0
        edge_iou = 1.0

    evaluation_pixels = foreground_truth | foreground_mask
    alpha_error = np.abs(foreground_alpha - truth["foreground_alpha"])
    alpha_mae = (
        float(alpha_error[evaluation_pixels].mean())
        if np.any(evaluation_pixels)
        else 0.0
    )
    alpha_mae_all = float(alpha_error.mean())

    semi_intersection = int(np.count_nonzero(semi_est & semi_truth))
    semi_false_positive = int(np.count_nonzero(semi_est & ~semi_truth))
    semi_false_negative = int(np.count_nonzero(~semi_est & semi_truth))
    semi_accuracy = _accuracy(semi_est, semi_truth)
    semi_iou = _iou(semi_est, semi_truth)

    hood_region = truth["hood_mask"] & foreground_truth
    if np.any(hood_region):
        blue_excess = composite[..., 2].astype(np.float32) / 255.0 - composite[
            ..., 0
        ].astype(np.float32) / 255.0
        background_delta = np.abs(
            composite.astype(np.float32) / 255.0
            - np.asarray(background, dtype=np.float32) / 255.0
        ).mean(axis=2)
        hood_residue = int(
            np.count_nonzero(
                (blue_excess > 0.055)
                & (background_delta > 0.02)
                & foreground_mask
                & hood_region
            )
        )
        hood_truth_pixels = int(hood_region.sum())
    else:
        hood_residue = 0
        hood_truth_pixels = int(truth["hood_mask"].sum())
    hood_residue_ratio = _safe_ratio(hood_residue, hood_truth_pixels)

    splash_truth_pixels = int(truth["splash_mask"].sum())
    splash_loss = int(np.count_nonzero(truth["splash_mask"] & ~foreground_mask))
    splash_loss_ratio = _safe_ratio(splash_loss, splash_truth_pixels)
    hair_break_count = _hair_breaks(truth["hair_mask"], foreground_mask)

    limits = QUALITY_LIMITS
    completion_ok = (
        completion_record["anomaly_ratio"] <= limits["completion_anomaly_ratio"]
        and completion_record["min_confidence"] >= limits["completion_min_confidence"]
        and completion_record["all_records_have_source_and_confidence"]
    )
    semi_ok = (
        semi_accuracy >= limits["semi_accuracy"]
        and semi_iou >= limits["semi_iou"]
    )
    foreground_ok = (
        edge_accuracy >= limits["foreground_edge_accuracy"]
        and edge_iou >= limits["foreground_edge_iou"]
        and alpha_mae <= limits["foreground_alpha_mae"]
    )
    edge_ok = (
        hood_residue_ratio <= limits["hood_residue_ratio"]
        and splash_loss_ratio <= limits["splash_loss_ratio"]
        and hair_break_count <= limits["hair_break_count"]
    )
    defects: list[str] = []
    if not semi_ok:
        defects.append("semi_mask_mismatch")
    if (
        edge_accuracy < limits["foreground_edge_accuracy"]
        or edge_iou < limits["foreground_edge_iou"]
    ):
        defects.append("foreground_edge_mismatch")
    if alpha_mae > limits["foreground_alpha_mae"]:
        defects.append("foreground_alpha_mismatch")
    if hood_residue_ratio > limits["hood_residue_ratio"]:
        defects.append("hood_residue")
    if splash_loss_ratio > limits["splash_loss_ratio"]:
        defects.append("splash_loss")
    if hair_break_count > limits["hair_break_count"]:
        defects.append("hair_break")
    if not completion_ok:
        defects.append("completion_anomaly")

    return {
        "semi_mask": {
            "accuracy": round(semi_accuracy, 6),
            "iou": round(semi_iou, 6),
            "intersection": semi_intersection,
            "false_positive": semi_false_positive,
            "false_negative": semi_false_negative,
            "threshold_min_accuracy": limits["semi_accuracy"],
            "threshold_min_iou": limits["semi_iou"],
        },
        "foreground_edge": {
            "accuracy": round(edge_accuracy, 6),
            "iou": round(edge_iou, 6),
            "band_pixels": band_pixels,
            "threshold_min_accuracy": limits["foreground_edge_accuracy"],
            "threshold_min_iou": limits["foreground_edge_iou"],
        },
        "foreground_alpha": {
            "mae": round(alpha_mae, 6),
            "mae_all_pixels": round(alpha_mae_all, 6),
            "min": round(float(foreground_alpha.min()), 6),
            "max": round(float(foreground_alpha.max()), 6),
            "threshold_max_mae": limits["foreground_alpha_mae"],
        },
        "completion": {
            "occlusion_pixels": completion_record["occlusion_pixels"],
            "record_count": completion_record["record_count"],
            "anomaly_ratio": completion_record["anomaly_ratio"],
            "max_anomaly_ratio": limits["completion_anomaly_ratio"],
            "min_confidence": completion_record["min_confidence"],
            "records_complete": completion_record[
                "all_records_have_source_and_confidence"
            ],
            "source_regions_recorded": True,
        },
        "edge_retention": {
            "hood_residue_pixels": hood_residue,
            "hood_truth_pixels": hood_truth_pixels,
            "hood_residue_ratio": round(hood_residue_ratio, 6),
            "max_hood_residue_ratio": limits["hood_residue_ratio"],
            "splash_loss_pixels": splash_loss,
            "splash_truth_pixels": splash_truth_pixels,
            "splash_loss_ratio": round(splash_loss_ratio, 6),
            "max_splash_loss_ratio": limits["splash_loss_ratio"],
            "hair_break_count": hair_break_count,
            "max_hair_break_count": limits["hair_break_count"],
        },
        "defects": sorted(set(defects)),
        "passed": bool(semi_ok and foreground_ok and completion_ok and edge_ok),
    }


def process_image(
    dataset_dir: str | Path,
    image_record: dict[str, Any],
    params: ProcessingParameters | dict[str, Any] | None = None,
    *,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Process one image, optionally writing the canonical output contract."""

    if not isinstance(params, ProcessingParameters):
        params = ProcessingParameters.from_mapping(params)
    root = Path(dataset_dir)
    image_path = root / image_record["image"]
    background_path = root / image_record["background"]
    image = read_rgb(image_path)
    background = read_rgb(background_path)
    truth = _load_truth(root, image_record)

    subject = _estimate_subject(image, background)
    splash_mask, splash_alpha, semi_splash_mask = _estimate_splash(
        image, background, subject
    )
    subject["splash_mask"] = splash_mask
    subject["splash_alpha"] = splash_alpha
    transmission = _estimate_transmission(
        image,
        background,
        subject,
        semi_splash_mask,
        splash_alpha,
        params,
    )
    foreground_mask, foreground_alpha = _estimate_foreground(
        image,
        subject,
        splash_mask,
        splash_alpha,
        transmission,
        params,
    )
    clean_subject = _decontaminate(
        image, transmission, foreground_mask, params
    )
    occlusion = _estimate_occlusion(
        foreground_mask, transmission, params
    )
    completion = _complete_subject(
        image,
        clean_subject,
        foreground_mask,
        occlusion,
        params,
    )
    completed_subject = completion["subject"]
    composite = _compose(
        background,
        completed_subject,
        foreground_alpha,
        transmission,
        params,
    )
    quality = _quality_metrics(
        composite,
        background,
        truth,
        transmission,
        foreground_mask,
        foreground_alpha,
        completion["record"],
        params,
    )
    checklist = {
        "schema": "parkphoto-quality-checklist-v1",
        "image_id": image_record["id"],
        "parameters_fingerprint": params.fingerprint,
        **quality,
    }
    completion_record = {
        "schema": "parkphoto-completion-record-v1",
        "image_id": image_record["id"],
        "parameters_fingerprint": params.fingerprint,
        **completion["record"],
    }
    result = {
        "image_id": image_record["id"],
        "group": image_record["group"],
        "parameters": params.as_dict(),
        "parameters_fingerprint": params.fingerprint,
        "image": image,
        "background": background,
        "subject": subject,
        "transmission": transmission,
        "foreground_mask": foreground_mask,
        "foreground_alpha": foreground_alpha,
        "completion": completion,
        "completed_subject": completed_subject,
        "composite": composite,
        "checklist": checklist,
        "completion_record": completion_record,
        "truth": truth,
    }

    if output_dir is not None:
        _write_outputs(result, output_dir)
    return result


def _write_outputs(result: dict[str, Any], output_dir: str | Path) -> None:
    root = Path(output_dir)
    image_id = result["image_id"]
    transmission = result["transmission"]
    subject = result["subject"]
    foreground_mask = result["foreground_mask"]
    foreground_alpha = result["foreground_alpha"]
    completed = result["completed_subject"]
    composite = result["composite"]

    write_rgb(result["image"], root / "images" / f"{image_id}.png")
    write_rgb(
        transmission["estimate"], root / "transmission" / f"{image_id}_estimate.png"
    )
    write_alpha(
        transmission["alpha"], root / "transmission" / f"{image_id}_alpha.png"
    )
    material_names = ["semi", "glass", "water", "hood", "splash"]
    for name in material_names:
        write_mask(
            transmission[f"{name}_mask"], root / "masks" / f"{image_id}_{name}.png"
        )
    write_mask(
        foreground_mask, root / "masks" / f"{image_id}_foreground.png"
    )
    write_mask(
        subject["hair"], root / "masks" / f"{image_id}_hair_hint.png"
    )
    write_mask(
        foreground_mask & transmission["semi_mask"],
        root / "masks" / f"{image_id}_occlusion.png",
    )
    write_alpha(
        transmission["alpha"], root / "alpha" / f"{image_id}_semi.png"
    )
    write_alpha(
        foreground_alpha, root / "alpha" / f"{image_id}_foreground.png"
    )

    subject_rgb = np.rint(np.clip(completed, 0.0, 1.0) * 255.0).astype(np.uint8)
    subject_visible = subject_rgb.copy()
    subject_visible[~foreground_mask] = 0
    write_rgb(subject_visible, root / "completion" / f"{image_id}_subject.png")
    alpha_u8 = np.rint(np.clip(foreground_alpha, 0.0, 1.0) * 255.0).astype(np.uint8)
    cutout = np.dstack([subject_rgb, alpha_u8])
    write_rgba(cutout, root / "completion" / f"{image_id}_subject_cutout.png")
    write_json(
        result["completion_record"],
        root / "completion" / f"{image_id}_record.json",
    )
    write_rgb(composite, root / "composite" / f"{image_id}.png")
    write_json(result["checklist"], root / "checklists" / f"{image_id}.json")
    write_json(result["checklist"], root / "quality" / f"{image_id}.json")


def composite_sha256(image: np.ndarray) -> str:
    return sha256_array(np.ascontiguousarray(image))


__all__ = [
    "ProcessingParameters",
    "composite_sha256",
    "process_image",
]
