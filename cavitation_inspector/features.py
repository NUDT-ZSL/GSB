"""Morphology features and transparent rule-based cavitation type decisions."""

import math

import numpy as np


TYPE_LABELS = {
    "independent_pit": "独立空蚀坑",
    "cluster": "群聚空蚀区",
    "spall_confusion": "剥落混淆",
}


def _binary_erode_four(mask, iterations=1):
    result = np.asarray(mask, dtype=bool).copy()
    for _ in range(int(iterations)):
        padded = np.pad(result, 1, mode="constant", constant_values=False)
        result = (
            result
            & padded[:-2, 1:-1]
            & padded[2:, 1:-1]
            & padded[1:-1, :-2]
            & padded[1:-1, 2:]
        )
    return result


def _boundary_pixels(mask):
    binary = np.asarray(mask, dtype=bool)
    return binary & ~_binary_erode_four(binary, 1)


def _perimeter_4(mask):
    binary = np.asarray(mask, dtype=bool)
    padded = np.pad(binary, 1, mode="constant", constant_values=False)
    edges = 0
    edges += int(np.logical_and(binary, ~padded[:-2, 1:-1]).sum())
    edges += int(np.logical_and(binary, ~padded[2:, 1:-1]).sum())
    edges += int(np.logical_and(binary, ~padded[1:-1, :-2]).sum())
    edges += int(np.logical_and(binary, ~padded[1:-1, 2:]).sum())
    return edges


def _box_counting_dimension(boundary):
    ys, xs = np.nonzero(boundary)
    if len(xs) < 4:
        return 1.0, []
    min_x, max_x = int(xs.min()), int(xs.max())
    min_y, max_y = int(ys.min()), int(ys.max())
    span = max(max_x - min_x + 1, max_y - min_y + 1)
    sizes = []
    size = 1
    while size < span and size <= 32:
        sizes.append(size)
        size *= 2
    if len(sizes) < 2:
        return 1.0, []
    samples = []
    for size in sizes:
        coords = np.column_stack(((ys - min_y) // size, (xs - min_x) // size))
        boxes = np.unique(coords, axis=0)
        count = int(len(boxes))
        if count > 0:
            samples.append((math.log(1.0 / size), math.log(float(count))))
    if len(samples) < 2:
        return 1.0, []
    x_values = np.asarray([sample[0] for sample in samples], dtype=np.float64)
    y_values = np.asarray([sample[1] for sample in samples], dtype=np.float64)
    x_centered = x_values - x_values.mean()
    denominator = float(np.sum(x_centered * x_centered))
    if denominator <= 1e-12:
        return 1.0, []
    slope = float(np.sum(x_centered * (y_values - y_values.mean())) / denominator)
    return slope, []


def _sobel_gradients(image):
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
    return gx, gy


def mask_area(mask):
    return int(np.asarray(mask, dtype=bool).sum())


def edge_fractal_dimension(mask):
    boundary = _boundary_pixels(mask)
    slope, _ = _box_counting_dimension(boundary)
    return slope


def edge_roughness(mask):
    area = mask_area(mask)
    if area <= 0:
        return 0.0
    perimeter = _perimeter_4(mask)
    circular_baseline = 2.0 * math.sqrt(math.pi * area)
    return perimeter / max(circular_baseline, 1e-9)


def shadow_direction_gradient(image, mask):
    """Directional gradient coherence and mean orientation inside a pit mask."""

    binary = np.asarray(mask, dtype=bool)
    inner = _binary_erode_four(binary, 1)
    if int(inner.sum()) < 8:
        inner = binary
    gx, gy = _sobel_gradients(image)
    if int(inner.sum()) == 0:
        return {
            "shadow_direction_gradient": 0.0,
            "shadow_gradient_energy": 0.0,
            "shadow_direction_deg": 0.0,
            "shadow_gradient_pixels": 0,
        }
    local_gx = gx[inner]
    local_gy = gy[inner]
    magnitude = np.sqrt(local_gx * local_gx + local_gy * local_gy)
    total_magnitude = float(magnitude.sum())
    sum_x = float(local_gx.sum())
    sum_y = float(local_gy.sum())
    vector_norm = math.sqrt(sum_x * sum_x + sum_y * sum_y)
    coherence = vector_norm / max(total_magnitude, 1e-9)
    direction = math.degrees(math.atan2(sum_y, sum_x))
    return {
        "shadow_direction_gradient": round(float(coherence), 6),
        "shadow_gradient_energy": round(total_magnitude / max(inner.sum(), 1), 6),
        "shadow_direction_deg": round(float(direction), 4),
        "shadow_gradient_pixels": int(inner.sum()),
    }


def _radial_lobes(mask):
    """Count coarse radial protrusions as an interpretable cluster clue."""

    binary = np.asarray(mask, dtype=bool)
    ys, xs = np.nonzero(binary)
    if len(xs) < 8:
        return 0
    center_x = float(xs.mean())
    center_y = float(ys.mean())
    angles = np.linspace(0.0, 2.0 * math.pi, 180, endpoint=False)
    radii = []
    boundary = _boundary_pixels(binary)
    bys, bxs = np.nonzero(boundary)
    for angle in angles:
        projection = (
            (bxs - center_x) * math.cos(angle) + (bys - center_y) * math.sin(angle)
        )
        radii.append(float(projection.max()) if len(projection) else 0.0)
    values = np.asarray(radii, dtype=np.float64)
    smoothed = np.convolve(values, np.ones(9, dtype=np.float64) / 9.0, mode="same")
    threshold = float(smoothed.mean() + 0.18 * smoothed.std())
    peaks = 0
    for index in range(len(smoothed)):
        previous = smoothed[index - 1]
        current = smoothed[index]
        following = smoothed[(index + 1) % len(smoothed)]
        if current > threshold and current >= previous and current > following:
            peaks += 1
    return int(max(0, min(peaks, 12)))


def compute_features(image, mask):
    binary = np.asarray(mask, dtype=bool)
    area = mask_area(binary)
    threshold_gradient = shadow_direction_gradient(image, binary)
    return {
        "area_px": int(area),
        "edge_fractal_dimension": round(float(edge_fractal_dimension(binary)), 6),
        "edge_roughness": round(float(edge_roughness(binary)), 6),
        "radial_lobe_count": int(_radial_lobes(binary)),
        **threshold_gradient,
    }


def _importance(value, low, high):
    if high <= low:
        return 0.0
    return float(np.clip((value - low) / (high - low), 0.0, 1.0))


def _softmax(scores, temperature=0.24):
    prepared = np.asarray(scores, dtype=np.float64) / max(temperature, 1e-6)
    prepared -= prepared.max()
    exponentials = np.exp(prepared)
    return exponentials / max(exponentials.sum(), 1e-9)


def classify_features(features, classification_config):
    """Return top type, confidence, alternative, and feature rule evidence."""

    area = float(features["area_px"])
    fd = float(features["edge_fractal_dimension"])
    roughness = float(features["edge_roughness"])
    shadow = float(features["shadow_direction_gradient"])
    lobes = int(features["radial_lobe_count"])

    cluster_score = (
        0.55 * _importance(area, 380.0, 650.0)
        + 0.34 * _importance(roughness, 1.55, 1.95)
        + 0.11 * _importance(fd, 1.00, 1.25)
    )
    independent_score = (
        0.55 * _importance(650.0 - area, 80.0, 250.0)
        + 0.25 * _importance(1.90 - roughness, 0.0, 0.55)
        + 0.18 * _importance(shadow, 0.04, 0.30)
        + 0.05 * _importance(float(lobes), 1.0, 7.0)
    )
    spall_score = (
        0.45 * _importance(0.30 - shadow, -0.05, 0.25)
        + 0.20 * _importance(1.40 - roughness, -0.10, 0.50)
        + 0.12 * _importance(1.25 - fd, -0.05, 0.30)
        + 0.23 * _importance(area, 200.0, 500.0)
    )

    score_by_type = {
        "cluster": float(cluster_score),
        "independent_pit": float(independent_score),
        "spall_confusion": float(spall_score),
    }
    probabilities = _softmax([score_by_type[key] for key in TYPE_LABELS])
    ordered_types = sorted(
        score_by_type,
        key=lambda key: (-score_by_type[key], key),
    )
    top_type = ordered_types[0]
    second_type = ordered_types[1]
    confidence = float(probabilities[list(TYPE_LABELS).index(top_type)])
    top_score = score_by_type[top_type]
    second_score = score_by_type[second_type]

    near_boundary_reasons = []
    if (
        abs(area - float(classification_config["cluster_area_px"]))
        <= float(classification_config["cluster_area_soft_band_px"])
    ):
        near_boundary_reasons.append("area_near_cluster_boundary")
    if (
        abs(fd - float(classification_config["cluster_edge_fd"]))
        <= float(classification_config["cluster_edge_fd_band"])
    ):
        near_boundary_reasons.append("edge_fd_near_cluster_boundary")
    if (
        abs(shadow - float(classification_config["spall_shadow_gradient"]))
        <= float(classification_config["spall_shadow_gradient_band"])
    ):
        near_boundary_reasons.append("shadow_gradient_near_spall_boundary")
    if (
        abs(roughness - float(classification_config["spall_edge_roughness"]))
        <= float(classification_config["spall_edge_roughness_band"])
    ):
        near_boundary_reasons.append("edge_roughness_near_spall_boundary")
    if abs(top_score - second_score) < 0.11:
        near_boundary_reasons.append("type_score_margin_small")

    if near_boundary_reasons:
        confidence = min(
            confidence, float(classification_config["boundary_confidence_cap"])
        )
    alternative_type = second_type if (
        near_boundary_reasons
        or top_score - second_score < 0.18
        or confidence < float(classification_config["low_confidence_threshold"])
    ) else None

    return {
        "type": top_type,
        "type_label_zh": TYPE_LABELS[top_type],
        "confidence": round(float(confidence), 6),
        "alternative_type": alternative_type,
        "alternative_type_label_zh": (
            TYPE_LABELS[alternative_type] if alternative_type else None
        ),
        "near_decision_boundary": bool(near_boundary_reasons),
        "boundary_reasons": near_boundary_reasons,
        "type_scores": {key: round(float(value), 6) for key, value in score_by_type.items()},
        "probabilities": {
            key: round(float(probabilities[index]), 6)
            for index, key in enumerate(TYPE_LABELS)
        },
        "rules_version": "feature_rules.v1",
        "rule_thresholds": {
            "cluster_area_px": float(
                classification_config["cluster_area_px"]
            ),
            "cluster_edge_fd": float(
                classification_config["cluster_edge_fd"]
            ),
            "spall_shadow_gradient": float(
                classification_config["spall_shadow_gradient"]
            ),
            "spall_edge_fd": float(classification_config["spall_edge_fd"]),
            "spall_edge_roughness": float(
                classification_config["spall_edge_roughness"]
            ),
        },
    }
