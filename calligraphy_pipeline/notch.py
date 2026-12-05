from __future__ import annotations

from typing import Any

import numpy as np

from .io_utils import clip_uint8
from .texture import frequency_grids


def apply_adaptive_notch(scan: np.ndarray, texture: dict[str, Any], analysis: dict[str, Any]) -> dict[str, Any]:
    """Apply two elliptical directional notches around the fiber frequency lobes."""
    image = np.asarray(scan, dtype=np.float64)
    height, width = image.shape

    if texture.get("status") != "OK" or texture.get("period_px") is None:
        zero = np.zeros_like(image)
        return {
            "status": "E_LOWTEXTURE",
            "restored_float": image.copy(),
            "suppressed_image": clip_uint8(image),
            "removed_response": zero,
            "suppression_magnitude": zero,
            "notch_gain": np.ones_like(image),
            "radial_sigma_cycles_per_px": None,
            "tangential_sigma_cycles_per_px": None,
            "bandwidth_adaptation": "未估计出纹理参数，未施加陷波",
        }

    fx, fy = frequency_grids(height, width)
    fx0, fy0 = (float(v) for v in texture["wavevector_xy_cycles_per_px"])
    radius0 = float(texture["peak_frequency_cycles_per_px"])
    radial_axis = np.array([fx0 / radius0, fy0 / radius0], dtype=np.float64)
    tangential_axis = np.array([-radial_axis[1], radial_axis[0]], dtype=np.float64)

    period = float(texture["period_px"])
    period_uncertainty = float(texture.get("period_error_estimate_px") or 0.0)
    base_radial_sigma = float(analysis.get("notch_base_radial_sigma", 0.0030))
    uncertainty_scale = float(analysis.get("period_uncertainty_scale", 1.15))
    angular_sigma_deg = float(analysis.get("notch_angular_sigma_deg", 2.2))
    direction_uncertainty_deg = float(texture.get("direction_uncertainty_deg") or 0.0)
    effective_angular_sigma_rad = np.deg2rad(angular_sigma_deg + 0.25 * direction_uncertainty_deg)
    angular_tangent = float(np.tan(effective_angular_sigma_rad))

    projection_radial = fx * radial_axis[0] + fy * radial_axis[1]
    projection_tangent = fx * tangential_axis[0] + fy * tangential_axis[1]

    multipliers = [int(value) for value in analysis.get("notch_harmonic_multipliers", [1])]
    q_layers: list[np.ndarray] = []
    fundamental_radial_sigma: float | None = None
    fundamental_tangential_sigma: float | None = None
    for multiplier in multipliers:
        harmonic_radius = radius0 * multiplier
        radial_sigma = (
            base_radial_sigma
            + uncertainty_scale * multiplier * period_uncertainty / (period * period)
        )
        tangential_sigma = harmonic_radius * angular_tangent
        if multiplier == 1:
            fundamental_radial_sigma = float(radial_sigma)
            fundamental_tangential_sigma = float(tangential_sigma)
        q_positive = ((projection_radial - harmonic_radius) / radial_sigma) ** 2 + (
            projection_tangent / tangential_sigma
        ) ** 2
        q_negative = ((projection_radial + harmonic_radius) / radial_sigma) ** 2 + (
            projection_tangent / tangential_sigma
        ) ** 2
        q_layers.append(np.minimum(q_positive, q_negative))
    q = np.minimum.reduce(q_layers)
    depth = float(analysis.get("notch_depth", 0.985))
    notch_gain = 1.0 - depth * np.exp(-0.5 * q)

    spectrum = np.fft.fft2(image)
    shifted_spectrum = np.fft.fftshift(spectrum)
    filtered_shifted = shifted_spectrum * notch_gain
    filtered_spectrum = np.fft.ifftshift(filtered_shifted)
    restored = np.real(np.fft.ifft2(filtered_spectrum))
    removed = image - restored

    return {
        "status": "OK",
        "restored_float": restored,
        "suppressed_image": clip_uint8(restored),
        "removed_response": removed,
        "suppression_magnitude": np.abs(removed),
        "notch_gain": notch_gain,
        "radial_sigma_cycles_per_px": fundamental_radial_sigma,
        "tangential_sigma_cycles_per_px": fundamental_tangential_sigma,
        "angular_sigma_deg_effective": float(np.rad2deg(effective_angular_sigma_rad)),
        "harmonic_multipliers": multipliers,
        "bandwidth_adaptation": (
            f"基频径向高斯 sigma={fundamental_radial_sigma:.6f} cycles/px；"
            f"周期不确定度 {period_uncertainty:.3f} px 按 δf≈δP/P² 自适应展宽"
            f"；同时抑制谐波倍数 {multipliers}"
        ),
    }
