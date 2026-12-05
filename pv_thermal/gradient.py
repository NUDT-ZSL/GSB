from __future__ import annotations

import numpy as np


def otsu_threshold(values: np.ndarray, bins: int = 128) -> float:
    data = np.asarray(values, dtype=np.float64).ravel()
    data = data[np.isfinite(data)]
    if data.size == 0:
        return float("nan")
    low = float(np.percentile(data, 0.5))
    high = float(np.percentile(data, 99.5))
    if high <= low:
        return low
    histogram, edges = np.histogram(data, bins=bins, range=(low, high))
    centers = (edges[:-1] + edges[1:]) / 2.0
    counts = histogram.astype(np.float64)
    weight_left = np.cumsum(counts)
    weight_right = weight_left[-1] - weight_left
    sum_left = np.cumsum(centers * counts)
    sum_total = float(sum_left[-1])
    denominator = weight_left * weight_right
    numerator = (sum_total * weight_left - sum_left * (weight_left + weight_right)) ** 2
    variance = np.divide(
        numerator,
        denominator,
        out=np.zeros_like(numerator),
        where=denominator > 0,
    )
    index = int(np.argmax(variance))
    return float(centers[index])


def histogram_bimodality(values: np.ndarray, bins: int = 64) -> dict[str, float]:
    data = np.asarray(values, dtype=np.float64).ravel()
    low = float(np.percentile(data, 1.0))
    high = float(np.percentile(data, 99.0))
    histogram, edges = np.histogram(data, bins=bins, range=(low, high))
    smooth = np.convolve(histogram.astype(np.float64), np.ones(5) / 5.0, mode="same")
    centers = (edges[:-1] + edges[1:]) / 2.0
    peak_indices: list[int] = []
    for index in range(1, len(smooth) - 1):
        if smooth[index] >= smooth[index - 1] and smooth[index] > smooth[index + 1]:
            peak_indices.append(index)
    peak_indices.sort(key=lambda item: smooth[item], reverse=True)
    top = sorted(peak_indices[:2])
    if len(top) < 2:
        return {"score": 0.0, "low_peak_c": low / 1000.0, "high_peak_c": high / 1000.0}
    valley = float(np.min(smooth[top[0] : top[1] + 1]))
    weaker_peak = min(float(smooth[top[0]]), float(smooth[top[1]]))
    score = (weaker_peak - valley) / max(weaker_peak, 1.0)
    return {
        "score": float(score),
        "low_peak_c": float(centers[top[0]] / 1000.0),
        "high_peak_c": float(centers[top[1]] / 1000.0),
    }
