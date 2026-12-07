"""Independent truth-mask morphology reference implementation.

This module intentionally does not import the segmenter. It only receives an
already supplied truth mask and the original grayscale image, then recomputes
the two morphology features from first principles.
"""

import math

import numpy as np

from .features import classify_features


def _reference_boundary(mask):
    binary = np.asarray(mask, dtype=bool)
    padded = np.pad(binary, 1, mode="constant", constant_values=False)
    core = (
        padded[1:-1, 1:-1]
        & padded[:-2, 1:-1]
        & padded[2:, 1:-1]
        & padded[1:-1, :-2]
        & padded[1:-1, 2:]
    )
    return binary & ~core


def reference_edge_fractal_dimension(mask):
    boundary = _reference_boundary(mask)
    ys, xs = np.nonzero(boundary)
    if len(xs) < 4:
        return 1.0
    min_x = int(xs.min())
    min_y = int(ys.min())
    span = max(
        int(xs.max()) - min_x + 1,
        int(ys.max()) - min_y + 1,
    )
    sizes = []
    current = 1
    while current < span and current <= 32:
        sizes.append(current)
        current *= 2
    points = []
    for size in sizes:
        occupied = set()
        for y, x in zip(ys, xs):
            occupied.add(((int(y) - min_y) // size, (int(x) - min_x) // size))
        if occupied:
            points.append((math.log(1.0 / size), math.log(float(len(occupied)))))
    if len(points) < 2:
        return 1.0
    log_inverse = np.asarray([point[0] for point in points], dtype=np.float64)
    log_count = np.asarray([point[1] for point in points], dtype=np.float64)
    centered = log_inverse - log_inverse.mean()
    denominator = float((centered * centered).sum())
    if denominator <= 1e-12:
        return 1.0
    return float(
        (centered * (log_count - log_count.mean())).sum() / denominator
    )


def reference_shadow_direction_gradient(image, mask):
    binary = np.asarray(mask, dtype=bool)
    padded_mask = np.pad(binary, 1, mode="constant", constant_values=False)
    inner = (
        padded_mask[1:-1, 1:-1]
        & padded_mask[:-2, 1:-1]
        & padded_mask[2:, 1:-1]
        & padded_mask[1:-1, :-2]
        & padded_mask[1:-1, 2:]
    )
    if int(inner.sum()) < 8:
        inner = binary
    values = np.asarray(image, dtype=np.float64)
    padded = np.pad(values, 1, mode="edge")
    gx = (
        padded[:-2, 2:]
        + 2.0 * padded[1:-1, 2:]
        + padded[2:, 2:]
        - padded[:-2, :-2]
        - 2.0 * padded[1:-1, :-2]
        - padded[2:, :-2]
    )
    gy = (
        padded[2:, :-2]
        + 2.0 * padded[2:, 1:-1]
        + padded[2:, 2:]
        - padded[:-2, :-2]
        - 2.0 * padded[:-2, 1:-1]
        - padded[:-2, 2:]
    )
    local_x = gx[inner]
    local_y = gy[inner]
    magnitudes = np.sqrt(local_x * local_x + local_y * local_y)
    denominator = float(magnitudes.sum())
    vector_length = math.sqrt(
        float(local_x.sum()) ** 2 + float(local_y.sum()) ** 2
    )
    coherence = vector_length / max(denominator, 1e-9)
    return {
        "shadow_direction_gradient": round(float(coherence), 6),
        "shadow_gradient_energy": round(
            float(denominator / max(int(inner.sum()), 1)), 6
        ),
        "shadow_direction_deg": round(
            float(
                math.degrees(
                    math.atan2(float(local_y.sum()), float(local_x.sum()))
                )
            ),
            4,
        ),
        "shadow_gradient_pixels": int(inner.sum()),
    }


def _reference_edge_roughness(mask):
    binary = np.asarray(mask, dtype=bool)
    area = int(binary.sum())
    if area <= 0:
        return 0.0
    padded = np.pad(binary, 1, mode="constant", constant_values=False)
    perimeter = 0
    perimeter += int(np.logical_and(binary, ~padded[:-2, 1:-1]).sum())
    perimeter += int(np.logical_and(binary, ~padded[2:, 1:-1]).sum())
    perimeter += int(np.logical_and(binary, ~padded[1:-1, :-2]).sum())
    perimeter += int(np.logical_and(binary, ~padded[1:-1, 2:]).sum())
    return perimeter / max(2.0 * math.sqrt(math.pi * area), 1e-9)


def _reference_radial_lobes(mask):
    binary = np.asarray(mask, dtype=bool)
    ys, xs = np.nonzero(binary)
    if len(xs) < 8:
        return 0
    center_x = float(xs.mean())
    center_y = float(ys.mean())
    boundary = _reference_boundary(binary)
    bys, bxs = np.nonzero(boundary)
    angles = np.linspace(0.0, 2.0 * math.pi, 180, endpoint=False)
    values = []
    for angle in angles:
        projection = (
            (bxs - center_x) * math.cos(angle)
            + (bys - center_y) * math.sin(angle)
        )
        values.append(float(projection.max()) if len(projection) else 0.0)
    values = np.asarray(values, dtype=np.float64)
    smoothed = np.convolve(values, np.ones(9, dtype=np.float64) / 9.0, mode="same")
    threshold = float(smoothed.mean() + 0.18 * smoothed.std())
    peaks = 0
    for index in range(len(smoothed)):
        if (
            smoothed[index] > threshold
            and smoothed[index] >= smoothed[index - 1]
            and smoothed[index] > smoothed[(index + 1) % len(smoothed)]
        ):
            peaks += 1
    return int(max(0, min(peaks, 12)))


def reference_mask_features(image, truth_mask):
    mask = np.asarray(truth_mask, dtype=bool)
    return {
        "area_px": int(mask.sum()),
        "edge_fractal_dimension": round(
            float(reference_edge_fractal_dimension(mask)), 6
        ),
        "edge_roughness": round(float(_reference_edge_roughness(mask)), 6),
        "radial_lobe_count": _reference_radial_lobes(mask),
        **reference_shadow_direction_gradient(image, mask),
    }


def reference_type(features, classification_config):
    return classify_features(features, classification_config)
