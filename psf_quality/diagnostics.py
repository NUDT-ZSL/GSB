from __future__ import annotations

from typing import Any, Iterable

import numpy as np

from .metrics import sobel_magnitude


def residual_diagnostics(
    reference: np.ndarray,
    observed: np.ndarray,
    restored: np.ndarray,
    regions: Iterable[dict[str, Any]],
    *,
    noise_level: float,
) -> dict[str, Any]:
    residual = restored.astype(np.float64) - reference.astype(np.float64)
    absolute = np.abs(residual)
    amplitude = max(float(absolute.max()), 1e-12)
    reference_edges = sobel_magnitude(reference)
    edge_threshold = float(np.percentile(reference_edges, 88.0))
    edge_mask = reference_edges >= max(edge_threshold, 0.02)
    dilated_edges = _dilate(edge_mask, iterations=3)
    edge_values = absolute[dilated_edges]
    background_values = absolute[~dilated_edges]
    region_stats: list[dict[str, Any]] = []
    for region in regions:
        x0, y0, x1, y1 = region["bbox"]
        local = absolute[y0:y1, x0:x1]
        local_residual = residual[y0:y1, x0:x1]
        local_edges = dilated_edges[y0:y1, x0:x1]
        local_flat = ~local_edges
        regions_edge_values = local[local_edges]
        regions_flat_values = local[local_flat]
        ys, xs = np.nonzero(local)
        top: list[dict[str, Any]] = []
        if ys.size:
            order = np.argsort(local[ys, xs])[-8:][::-1]
            for rank, position in enumerate(order, start=1):
                y = int(ys[position])
                x = int(xs[position])
                top.append(
                    {
                        "rank": rank,
                        "x": int(x0 + x),
                        "y": int(y0 + y),
                        "region_x": x,
                        "region_y": y,
                        "abs_residual": float(local[y, x]),
                        "signed_residual": float(local_residual[y, x]),
                    }
                )
        flat_noise_amplification = None
        if regions_flat_values.size and noise_level > 0.0:
            flat_noise_amplification = float(
                np.sqrt(np.mean(regions_flat_values**2)) / noise_level
            )
        region_stats.append(
            {
                "region_id": region["id"],
                "bbox": list(region["bbox"]),
                "residual_mean": float(local_residual.mean()),
                "residual_std": float(local_residual.std()),
                "mean_abs_residual": float(local.mean()),
                "p95_abs_residual": float(np.percentile(local, 95.0)),
                "p99_abs_residual": float(np.percentile(local, 99.0)),
                "edge_band_abs_mean": (
                    float(regions_edge_values.mean())
                    if regions_edge_values.size
                    else None
                ),
                "flat_area_abs_rms": (
                    float(np.sqrt(np.mean(regions_flat_values**2)))
                    if regions_flat_values.size
                    else None
                ),
                "flat_noise_amplification": flat_noise_amplification,
                "hotspots": top,
            }
        )

    ringing_score = None
    if edge_values.size and background_values.size:
        ringing_score = float(
            edge_values.mean() / max(background_values.mean(), 1e-12)
        )
    return {
        "residual_definition": "restored - reference, computed in normalized [0,1] units",
        "residual_amplitude": amplitude,
        "residual_std": float(residual.std()),
        "mean_abs_residual": float(absolute.mean()),
        "p95_abs_residual": float(np.percentile(absolute, 95.0)),
        "p99_abs_residual": float(np.percentile(absolute, 99.0)),
        "edge_band_abs_mean": (
            float(edge_values.mean()) if edge_values.size else None
        ),
        "background_abs_mean": (
            float(background_values.mean()) if background_values.size else None
        ),
        "ringing_band_score": ringing_score,
        "ringing_score_definition": (
            "mean |restored-reference| within 3 pixels of strong reference edges, "
            "divided by the corresponding off-edge mean"
        ),
        "edge_band_pixel_count": int(edge_values.size),
        "regions": region_stats,
        "residual_unsigned_path": "residual_absolute.png",
        "residual_signed_path": "residual_signed.png",
        "residual_array_path": "residual.npy",
        "viewing_hint": (
            "Use residual_signed.png to see bright/dark ringing on opposite sides "
            "of edges; use residual_absolute.png and region hotspots for flat-area "
            "noise amplification."
        ),
    }


def _dilate(mask: np.ndarray, iterations: int) -> np.ndarray:
    output = mask.copy()
    for _ in range(max(int(iterations), 0)):
        padded = np.pad(output, 1, mode="constant", constant_values=False)
        grown = output.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                grown |= padded[1 + dy : 1 + dy + output.shape[0], 1 + dx : 1 + dx + output.shape[1]]
        output = grown
    return output


def kernel_diagnostic_summary(
    estimated: np.ndarray,
    truth: np.ndarray | None,
    support_mask: np.ndarray,
    comparison: dict[str, Any] | None,
) -> dict[str, Any]:
    bbox = _mask_bbox(support_mask)
    payload: dict[str, Any] = {
        "estimated_shape": [int(estimated.shape[0]), int(estimated.shape[1])],
        "estimated_support_bbox": bbox,
        "estimated_support_area": int(support_mask.sum()),
        "estimated_peak": float(estimated.max()),
        "estimated_energy": float(estimated.sum()),
        "estimated_npy_path": "kernel_estimated.npy",
        "estimated_support_path": "kernel_support.png",
        "heatmap_path": "kernel_estimated.png",
        "difference_path": "kernel_difference.npy",
    }
    if truth is not None and comparison is not None and comparison.get("available"):
        difference = (
            np.asarray(comparison["aligned_estimated"], dtype=np.float64)
            - np.asarray(comparison["aligned_truth"], dtype=np.float64)
        )
        payload.update(
            {
                "truth_shape": [int(truth.shape[0]), int(truth.shape[1])],
                "similarity": comparison["similarity"],
                "mse": comparison["mse"],
                "difference_max_abs": float(np.max(np.abs(difference))),
                "difference_rms": float(np.sqrt(np.mean(difference**2))),
                "difference_npy_path": "kernel_difference.npy",
                "comparison_json_path": "kernel_comparison.json",
                "side_by_side_path": "kernel_side_by_side.png",
            }
        )
        difference = difference
    else:
        difference = np.zeros_like(estimated)
    return payload, difference


def _mask_bbox(mask: np.ndarray) -> list[int] | None:
    ys, xs = np.nonzero(mask)
    if ys.size == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def kernel_side_by_side(
    estimated: np.ndarray,
    truth: np.ndarray | None,
    comparison: dict[str, Any] | None,
) -> np.ndarray:
    if truth is not None and comparison is not None and comparison.get("available"):
        left = np.asarray(comparison["aligned_estimated"], dtype=np.float64)
        right = np.asarray(comparison["aligned_truth"], dtype=np.float64)
    else:
        left = estimated
        right = np.zeros_like(estimated)
    scale = max(float(left.max()), float(right.max()), 1e-12)
    left_u8 = np.rint(np.clip(left / scale, 0.0, 1.0) * 255.0).astype(np.uint8)
    right_u8 = np.rint(np.clip(right / scale, 0.0, 1.0) * 255.0).astype(np.uint8)
    gap = np.full((left_u8.shape[0], 3), 127, dtype=np.uint8)
    return np.concatenate([left_u8, gap, right_u8], axis=1)


def residual_maps(restored: np.ndarray, reference: np.ndarray) -> dict[str, np.ndarray]:
    residual = restored - reference
    absolute = np.abs(residual)
    amplitude = max(float(absolute.max()), 1e-12)
    return {
        "residual": residual,
        "absolute": absolute / amplitude,
        "signed": 0.5 + 0.5 * residual / amplitude,
        "amplitude": np.asarray(amplitude),
    }
