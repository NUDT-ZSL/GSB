"""Connected-region attribution of true mirror aberrations versus sampling noise."""

from __future__ import annotations

from typing import Any

import numpy as np


def _dilate(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    result = mask.copy()
    for _ in range(radius):
        grown = result.copy()
        grown[1:, :] |= result[:-1, :]
        grown[:-1, :] |= result[1:, :]
        grown[:, 1:] |= result[:, :-1]
        grown[:, :-1] |= result[:, 1:]
        result = grown
    return result


def local_background(values: np.ndarray, radius: int = 4) -> np.ndarray:
    height, width = values.shape
    padded = np.pad(values, radius, mode="edge")
    stack = []
    for dy in range(2 * radius + 1):
        for dx in range(2 * radius + 1):
            stack.append(padded[dy : dy + height, dx : dx + width])
    return np.median(np.stack(stack, axis=-1), axis=-1)


def connected_components(mask: np.ndarray, min_pixels: int = 1) -> list[np.ndarray]:
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    components: list[np.ndarray] = []
    for y in range(height):
        for x in range(width):
            if not mask[y, x] or visited[y, x]:
                continue
            queue = [(y, x)]
            visited[y, x] = True
            coords: list[tuple[int, int]] = []
            while queue:
                cy, cx = queue.pop()
                coords.append((cy, cx))
                for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        queue.append((ny, nx))
            if len(coords) >= min_pixels:
                components.append(np.asarray(coords, dtype=np.int64))
    return components


def _region_record(
    coords: np.ndarray,
    classification: str,
    source: str,
    reference: np.ndarray,
    aberr_brightness: np.ndarray,
    error: np.ndarray,
    initial_variance: np.ndarray,
    final_se: np.ndarray,
    sample_count: np.ndarray,
    points: np.ndarray,
    valid: np.ndarray,
    tolerance: float,
    region_index: int,
) -> dict[str, Any]:
    ys = coords[:, 0]
    xs = coords[:, 1]
    keep = valid[ys, xs]
    ys = ys[keep]
    xs = xs[keep]
    if ys.size == 0:
        ys = coords[:, 0]
        xs = coords[:, 1]
    values = reference[ys, xs]
    errors = error[ys, xs]
    variances = initial_variance[ys, xs]
    se = final_se[ys, xs]
    counts = sample_count[ys, xs]
    signal = aberr_brightness[ys, xs]

    if classification == "true_aberration":
        peak_index = int(np.argmax(values))
    else:
        peak_index = int(np.argmax(errors)) if np.max(errors) > tolerance else int(np.argmax(variances))
    peak_x = int(xs[peak_index])
    peak_y = int(ys[peak_index])
    surface_peak = points[peak_y, peak_x].astype(float).tolist() if valid[peak_y, peak_x] else None
    converged_fraction = float(np.mean(errors <= tolerance)) if errors.size else 0.0

    if classification == "true_aberration":
        explanation = (
            "解析参考差分显示该区域存在由局部法线扰动形成的真实亮度异常；"
            "重采样后误差保持在容差附近，归因为镜面像差亮点，不是随机闪烁。"
        )
    elif converged_fraction >= 0.75:
        explanation = (
            "该区域初始样本方差/标准误超过阈值，重采样后与解析参考收敛；"
            "归因为反射方向采样不足造成的蒙特卡洛噪声，不是镜面缺陷。"
        )
    else:
        explanation = (
            "该区域初始样本方差高且重采样后仍有超差像素；"
            "解析参考没有对应像差亮度信号，归因为残留采样噪声，建议继续增加样本。"
        )

    return {
        "region_id": f"R{region_index:03d}",
        "classification": classification,
        "source": source,
        "bbox_xy": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())],
        "pixel_count": int(ys.size),
        "peak_xy": [peak_x, peak_y],
        "surface_peak": surface_peak,
        "peak_reference_irradiance": float(reference[peak_y, peak_x]),
        "peak_error": float(error[peak_y, peak_x]),
        "peak_initial_variance": float(initial_variance[peak_y, peak_x]),
        "mean_error": float(np.mean(errors)),
        "max_error": float(np.max(errors)),
        "mean_aberration_brightness": float(np.mean(signal)),
        "max_aberration_brightness": float(np.max(signal)),
        "mean_initial_variance": float(np.mean(variances)),
        "max_initial_variance": float(np.max(variances)),
        "mean_final_standard_error": float(np.mean(se)),
        "sample_count_range": [int(np.min(counts)), int(np.max(counts))],
        "converged_fraction": converged_fraction,
        "attribution": explanation,
    }


def attribute_regions(
    reference: np.ndarray,
    aberration_brightness: np.ndarray,
    estimate: np.ndarray,
    error: np.ndarray,
    initial_variance: np.ndarray,
    final_standard_error: np.ndarray,
    sample_count: np.ndarray,
    initial_insufficient: np.ndarray,
    high_variance: np.ndarray,
    points: np.ndarray,
    valid: np.ndarray,
    tolerance: float,
    min_region_pixels: int,
    signal_threshold: float,
) -> dict[str, Any]:
    """Build a non-overlapping true-aberration/noise region inventory."""

    signal_mask = (aberration_brightness >= signal_threshold) & valid
    signal_dilated = _dilate(signal_mask, radius=1)
    noise_mask = (initial_insufficient | high_variance) & valid & ~signal_dilated
    residual_mask = (error > tolerance) & valid

    regions: list[dict[str, Any]] = []
    for coords in connected_components(signal_mask, min_region_pixels):
        regions.append(
            _region_record(
                coords,
                "true_aberration",
                "analytic_reference_brightness",
                reference,
                aberration_brightness,
                error,
                initial_variance,
                final_standard_error,
                sample_count,
                points,
                valid,
                tolerance,
                len(regions) + 1,
            )
        )
    for coords in connected_components(noise_mask, min_region_pixels):
        regions.append(
            _region_record(
                coords,
                "sampling_noise",
                "initial_variance_or_standard_error",
                reference,
                aberration_brightness,
                error,
                initial_variance,
                final_standard_error,
                sample_count,
                points,
                valid,
                tolerance,
                len(regions) + 1,
            )
        )
    for coords in connected_components(residual_mask, min_region_pixels):
        if np.any(signal_mask[coords[:, 0], coords[:, 1]]):
            classification = "true_aberration"
            source = "residual_error_with_aberration_signal"
        else:
            classification = "sampling_noise"
            source = "residual_error_without_aberration_signal"
        regions.append(
            _region_record(
                coords,
                classification,
                source,
                reference,
                aberration_brightness,
                error,
                initial_variance,
                final_standard_error,
                sample_count,
                points,
                valid,
                tolerance,
                len(regions) + 1,
            )
        )

    true_regions = [region for region in regions if region["classification"] == "true_aberration"]
    noise_regions = [region for region in regions if region["classification"] == "sampling_noise"]
    return {
        "classification_rule": (
            "positive local normal-defect signal in the analytic reference => true_aberration; "
            "high initial variance/standard error without that signal => sampling_noise; "
            "post-resampling residual error is classified by overlap with the aberration signal"
        ),
        "regions": regions,
        "true_aberration_regions": true_regions,
        "sampling_noise_regions": noise_regions,
        "summary": {
            "region_count": len(regions),
            "true_aberration_region_count": len(true_regions),
            "sampling_noise_region_count": len(noise_regions),
            "true_aberration_pixels": int(signal_mask.sum()),
            "noise_pixels": int(noise_mask.sum()),
            "residual_error_pixels": int(residual_mask.sum()),
        },
    }
