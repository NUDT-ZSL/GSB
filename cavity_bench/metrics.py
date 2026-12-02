"""Independent reference metrics: edge gradient retention and flat-area variance amp."""

from __future__ import annotations

import numpy as np

from .config import MetricConfig
from .imaging import dilate_mask, local_mean_var, resize_mask_nearest, sobel_magnitude


def build_region_masks(clean_u8: np.ndarray, edge_mask: np.ndarray,
                       cfg: MetricConfig) -> dict[str, np.ndarray]:
    """Full-resolution edge band and genuinely flat regions.

    Flat regions are outside the dilated structural edge band and have low
    local standard deviation in the clean reference (smooth wood areas).
    """
    clean_f = clean_u8.astype(np.float64)
    _mean, var_clean = local_mean_var(clean_f, cfg.flat_window)
    local_std = np.sqrt(np.maximum(var_clean, 0.0))
    edge_band = dilate_mask(edge_mask.astype(bool), cfg.edge_dilate)
    flat_mask = (~edge_band) & (local_std <= cfg.flat_std_max)
    return {
        "edge_mask": edge_mask.astype(bool),
        "edge_band": edge_band,
        "flat": flat_mask,
        "clean_local_std": local_std,
    }


def level_variance_stats(detail_before: np.ndarray, detail_after: np.ndarray,
                        regions: dict[str, np.ndarray], level_shape: tuple[int, int],
                        window: int = 5) -> dict:
    """Local variance transform of one detail layer in flat vs edge zones."""
    flat_k = resize_mask_nearest(regions["flat"], level_shape)
    edge_k = resize_mask_nearest(regions["edge_band"], level_shape)

    _m0, var_before = local_mean_var(detail_before, window)
    _m1, var_after = local_mean_var(detail_after, window)

    def agg(var_map: np.ndarray, mask: np.ndarray) -> float:
        if int(mask.sum()) == 0:
            return float("nan")
        return float(var_map[mask].mean())

    flat_before = agg(var_before, flat_k)
    flat_after = agg(var_after, flat_k)
    edge_before = agg(var_before, edge_k)
    edge_after = agg(var_after, edge_k)

    suppression_factor = flat_before / max(flat_after, 1e-12)
    suppression_rate = 1.0 - flat_after / max(flat_before, 1e-12)
    edge_retention_var = edge_after / max(edge_before, 1e-12)
    return {
        "level_shape": {"width": level_shape[1], "height": level_shape[0]},
        "mapped_mask_pixels": {"flat": int(flat_k.sum()), "edge_band": int(edge_k.sum())},
        "flat_local_var_before": flat_before,
        "flat_local_var_after": flat_after,
        "noise_suppression_factor": float(suppression_factor),
        "noise_suppression_rate": float(np.clip(suppression_rate, -1e9, 1.0)),
        "edge_local_var_before": edge_before,
        "edge_local_var_after": edge_after,
        "edge_variance_retention": float(edge_retention_var),
    }


def global_quality_metrics(enhanced_u8: np.ndarray, cavity_u8: np.ndarray,
                          clean_u8: np.ndarray, regions: dict[str, np.ndarray],
                          cfg: MetricConfig) -> dict:
    enhanced_f = enhanced_u8.astype(np.float64)
    clean_f = clean_u8.astype(np.float64)
    cavity_f = cavity_u8.astype(np.float64)

    edge_band = regions["edge_band"]
    flat = regions["flat"]
    eps = cfg.sobel_eps

    grad_enh = sobel_magnitude(enhanced_f)
    grad_clean = sobel_magnitude(clean_f)
    grad_cavity = sobel_magnitude(cavity_f)

    edge_energy_enh = float(grad_enh[edge_band].sum())
    edge_energy_clean = float(grad_clean[edge_band].sum())
    edge_energy_input = float(grad_cavity[edge_band].sum())
    edge_retention = edge_energy_enh / max(edge_energy_clean, eps)
    edge_retention_input = edge_energy_input / max(edge_energy_clean, eps)

    _me, var_enh = local_mean_var(enhanced_f, cfg.flat_window)
    _mc, var_clean = local_mean_var(clean_f, cfg.flat_window)
    _mi, var_input = local_mean_var(cavity_f, cfg.flat_window)

    flat_var_enh = float(var_enh[flat].mean()) if flat.any() else float("nan")
    flat_var_clean = float(var_clean[flat].mean()) if flat.any() else float("nan")
    flat_var_input = float(var_input[flat].mean()) if flat.any() else float("nan")
    flat_amp = flat_var_enh / max(flat_var_clean, eps)
    flat_amp_input = flat_var_input / max(flat_var_clean, eps)

    # Gradient-direction cosine agreement inside the edge band (supplementary).
    gx_e = _sobel_x(enhanced_f)
    gy_e = _sobel_y(enhanced_f)
    gx_c = _sobel_x(clean_f)
    gy_c = _sobel_y(clean_f)
    dot = (gx_e * gx_c + gy_e * gy_c)[edge_band].sum()
    norm_e = np.sqrt((gx_e * gx_e + gy_e * gy_e)[edge_band].sum())
    norm_c = np.sqrt((gx_c * gx_c + gy_c * gy_c)[edge_band].sum())
    gradient_cosine = float(dot / max(norm_e * norm_c, eps))

    return {
        "thresholds": {
            "edge_retention_min": cfg.edge_retention_min,
            "flat_amp_max": cfg.flat_amp_max,
        },
        "edge_zone_pixels": int(edge_band.sum()),
        "flat_zone_pixels": int(flat.sum()),
        "edge_gradient_retention": float(edge_retention),
        "edge_gradient_retention_input": float(edge_retention_input),
        "edge_gradient_cosine": gradient_cosine,
        "edge_gradient_energy_enhanced": edge_energy_enh,
        "edge_gradient_energy_clean": edge_energy_clean,
        "flat_local_variance_enhanced": flat_var_enh,
        "flat_local_variance_clean": flat_var_clean,
        "flat_local_variance_input": flat_var_input,
        "flat_noise_amplification": float(flat_amp),
        "flat_noise_amplification_input": float(flat_amp_input),
        "edge_retention_pass": bool(edge_retention >= cfg.edge_retention_min),
        "flat_amp_pass": bool(flat_amp <= cfg.flat_amp_max),
        "overall_pass": bool(
            edge_retention >= cfg.edge_retention_min and flat_amp <= cfg.flat_amp_max
        ),
    }


def _sobel_x(a: np.ndarray) -> np.ndarray:
    p = np.pad(a, 1, mode="edge")
    return (
        (-p[:-2, :-2] + p[:-2, 2:])
        + 2.0 * (-p[1:-1, :-2] + p[1:-1, 2:])
        + (-p[2:, :-2] + p[2:, 2:])
    ) / 8.0


def _sobel_y(a: np.ndarray) -> np.ndarray:
    p = np.pad(a, 1, mode="edge")
    return (
        (-p[:-2, :-2] - 2.0 * p[:-2, 1:-1] - p[:-2, 2:])
        + (p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:])
    ) / 8.0
