from __future__ import annotations

from typing import Any

import numpy as np

from .image_ops import gaussian_smooth


def _hann_window(height: int, width: int) -> np.ndarray:
    if height > 1:
        wy = 0.5 * (1.0 - np.cos(2.0 * np.pi * np.arange(height) / (height - 1)))
    else:
        wy = np.ones(height)
    if width > 1:
        wx = 0.5 * (1.0 - np.cos(2.0 * np.pi * np.arange(width) / (width - 1)))
    else:
        wx = np.ones(width)
    return np.outer(wy, wx)


def frequency_grids(height: int, width: int) -> tuple[np.ndarray, np.ndarray]:
    fy = np.fft.fftshift(np.fft.fftfreq(height, d=1.0)).reshape(height, 1)
    fx = np.fft.fftshift(np.fft.fftfreq(width, d=1.0)).reshape(1, width)
    return fx, fy


def _json_float(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def estimate_texture(scan: np.ndarray, analysis: dict[str, Any]) -> dict[str, Any]:
    """Estimate dominant fiber period and folded stripe direction.

    Energy is binned jointly in radial frequency and folded angular orientation.
    The selected bin is refined with a local power-weighted centroid.
    """
    image = np.asarray(scan, dtype=np.float64)
    height, width = image.shape
    radial_bins = int(analysis.get("radial_bins", 120))
    angular_bins = int(analysis.get("angular_bins", 72))
    r_min = float(analysis.get("radial_min_cycles_per_px", 0.018))
    r_max = float(analysis.get("radial_max_cycles_per_px", 0.22))
    ratio_threshold = float(analysis.get("texture_peak_ratio_threshold", 4.0))

    highpass_sigma = float(analysis.get("texture_highpass_sigma_px", 5.0))
    if highpass_sigma > 0.0:
        spectral_image = image - gaussian_smooth(image, highpass_sigma)
    else:
        spectral_image = image
    window = _hann_window(height, width)
    centered = spectral_image - float(np.mean(spectral_image))
    spectrum = np.fft.fft2(centered * window)
    shifted = np.fft.fftshift(spectrum)
    power = np.abs(shifted) ** 2
    fx, fy = frequency_grids(height, width)
    radius = np.sqrt(fx * fx + fy * fy)
    wave_angle = np.arctan2(fy, fx)
    wave_orientation = np.mod(wave_angle, np.pi)
    stripe_orientation = np.mod(wave_orientation + np.pi / 2.0, np.pi)

    radial_edges = np.linspace(r_min, r_max, radial_bins + 1)
    angular_edges = np.linspace(0.0, np.pi, angular_bins + 1)
    radial_index = np.digitize(radius, radial_edges) - 1
    angular_index = np.digitize(stripe_orientation, angular_edges) - 1

    valid = (radius >= r_min) & (radius < r_max)
    valid_flat = valid.ravel()
    ri = np.clip(radial_index, 0, radial_bins - 1)
    ai = np.clip(angular_index, 0, angular_bins - 1)

    energy_sum = np.zeros((radial_bins, angular_bins), dtype=np.float64)
    energy_count = np.zeros((radial_bins, angular_bins), dtype=np.int64)
    flat_power = power.ravel()
    np.add.at(energy_sum, (ri[valid], ai[valid]), flat_power[valid_flat])
    np.add.at(energy_count, (ri[valid], ai[valid]), 1)
    energy_mean = np.divide(
        energy_sum,
        energy_count,
        out=np.zeros_like(energy_sum),
        where=energy_count > 0,
    )

    occupied = energy_count > 0
    background_mean_energy = float(energy_sum[occupied].mean()) if np.any(occupied) else 0.0
    peak_r, peak_a = np.unravel_index(int(np.argmax(energy_sum)), energy_sum.shape)
    peak_energy = float(energy_sum[peak_r, peak_a])
    peak_bin_mean = float(energy_mean[peak_r, peak_a])
    background_mean_power = float(energy_mean[occupied].mean()) if np.any(occupied) else 0.0
    ratio = peak_energy / background_mean_energy if background_mean_energy > 0 else 0.0

    radial_profile = []
    for index in range(radial_bins):
        center = 0.5 * (radial_edges[index] + radial_edges[index + 1])
        radial_profile.append(
            {
                "radial_bin": index,
                "frequency_cycles_per_px": round(float(center), 6),
                "period_px": round(float(1.0 / center), 4) if center > 0 else None,
                "energy": float(energy_sum[index, :].sum()),
                "mean_power": float(energy_mean[index, :][energy_count[index, :] > 0].mean())
                if np.any(energy_count[index, :] > 0)
                else 0.0,
            }
        )
    angular_profile = []
    for index in range(angular_bins):
        center_deg = float(np.rad2deg(0.5 * (angular_edges[index] + angular_edges[index + 1])))
        angular_profile.append(
            {
                "angular_bin": index,
                "direction_deg": round(center_deg, 4),
                "energy": float(energy_sum[:, index].sum()),
                "mean_power": float(energy_mean[:, index][energy_count[:, index] > 0].mean())
                if np.any(energy_count[:, index] > 0)
                else 0.0,
            }
        )

    top_bins = []
    flat_order = np.argsort(energy_sum.ravel())[::-1][:10]
    for flat_index in flat_order:
        pr, pa = np.unravel_index(int(flat_index), energy_sum.shape)
        center_r = 0.5 * (radial_edges[pr] + radial_edges[pr + 1])
        center_a = float(np.rad2deg(0.5 * (angular_edges[pa] + angular_edges[pa + 1])))
        top_bins.append(
            {
                "radial_bin": int(pr),
                "angular_bin": int(pa),
                "period_px": round(float(1.0 / center_r), 4),
                "direction_deg": round(center_a, 4),
                "energy": float(energy_sum[pr, pa]),
                "peak_to_background": round(float(energy_sum[pr, pa] / background_mean_energy), 3)
                if background_mean_energy > 0
                else None,
            }
        )

    spectrum_summary = {
        "radial_bins": radial_bins,
        "angular_bins": angular_bins,
        "radial_range_cycles_per_px": [r_min, r_max],
        "angular_range_deg": [0.0, 180.0],
        "frequency_resolution_cycles_per_px": 1.0 / float(min(height, width)),
        "background_mean_bin_energy": background_mean_energy,
        "background_mean_bin_power": background_mean_power,
        "peak_bin_energy": peak_energy,
        "peak_bin_mean_power": peak_bin_mean,
        "peak_to_background": round(float(ratio), 4),
        "ratio_threshold": ratio_threshold,
        "radial_profile": radial_profile,
        "angular_profile": angular_profile,
        "top_bins": top_bins,
    }

    if ratio < ratio_threshold or peak_energy <= 0:
        reason = (
            f"主峰能量/背景均值={ratio:.3f} 低于给定倍数 {ratio_threshold:.3f}，"
            "频域未出现可验证的周期纤维主峰"
        )
        return {
            "status": "E_LOWTEXTURE",
            "code": "E_LOWTEXTURE",
            "reason": reason,
            "period_px": None,
            "direction_deg": None,
            "peak_frequency_cycles_per_px": None,
            "wavevector_xy_cycles_per_px": None,
            "period_error_estimate_px": None,
            "direction_uncertainty_deg": None,
            "spectrum": spectrum_summary,
        }

    peak_bin_mask = (ri == peak_r) & (ai == peak_a)
    candidate_coords = np.argwhere(peak_bin_mask)
    candidate_values = power[peak_bin_mask]
    best_row, best_col = candidate_coords[int(np.argmax(candidate_values))]
    radius_window = 3
    y0 = max(0, int(best_row) - radius_window)
    y1 = min(height, int(best_row) + radius_window + 1)
    x0 = max(0, int(best_col) - radius_window)
    x1 = min(width, int(best_col) + radius_window + 1)
    window_power = np.maximum(power[y0:y1, x0:x1], 0.0)
    weight_sum = float(window_power.sum())
    fx_window = fx[0, x0:x1]
    fy_window = fy[y0:y1, 0]
    fx_hat = float((window_power * fx_window[None, :]).sum() / weight_sum)
    fy_hat = float((window_power * fy_window[:, None]).sum() / weight_sum)
    radius_hat = float(np.hypot(fx_hat, fy_hat))
    period_hat = 1.0 / radius_hat
    wave_angle_hat = float(np.arctan2(fy_hat, fx_hat))
    direction_hat = float(np.rad2deg(np.mod(wave_angle_hat + np.pi / 2.0, np.pi)))

    local_radius = np.sqrt(fx_window[None, :] ** 2 + fy_window[:, None] ** 2)
    radial_variance = float((window_power * (local_radius - radius_hat) ** 2).sum() / weight_sum)
    radial_std = float(np.sqrt(max(0.0, radial_variance)))
    local_angle = np.arctan2(fy_window[:, None], fx_window[None, :])
    angle_center = np.arctan2(fy_hat, fx_hat)
    angle_delta = np.arctan2(np.sin(local_angle - angle_center), np.cos(local_angle - angle_center))
    angular_std_rad = float(np.sqrt((window_power * angle_delta**2).sum() / weight_sum))
    frequency_resolution = 1.0 / float(min(height, width))
    period_uncertainty = float(
        max(
            0.08,
            period_hat * period_hat * (radial_std + 0.5 * frequency_resolution),
        )
    )
    direction_uncertainty = float(max(0.8, np.rad2deg(angular_std_rad)))

    return {
        "status": "OK",
        "code": "OK",
        "reason": None,
        "period_px": round(period_hat, 4),
        "direction_deg": round(direction_hat, 4),
        "peak_frequency_cycles_per_px": round(radius_hat, 8),
        "wavevector_xy_cycles_per_px": [round(fx_hat, 8), round(fy_hat, 8)],
        "peak_energy": peak_energy,
        "background_mean_energy": background_mean_energy,
        "peak_to_background": round(float(ratio), 4),
        "radial_spectral_std_cycles_per_px": radial_std,
        "angular_spectral_std_deg": round(direction_uncertainty, 4),
        "period_error_estimate_px": round(period_uncertainty, 4),
        "direction_uncertainty_deg": round(direction_uncertainty, 4),
        "spectrum": spectrum_summary,
    }
