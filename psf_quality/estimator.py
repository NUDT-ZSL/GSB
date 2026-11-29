from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .errors import PipelineError
from .generator import gaussian_kernel, motion_kernel
from .util import (
    angular_range,
    circular_angle_difference,
    ensure_odd_kernel,
    normalize_kernel,
)


def assess_noise(noise: dict[str, Any], bit_depth: int) -> dict[str, Any]:
    level = float(noise["level"])
    measured_snr = noise.get("snr_db")
    if measured_snr is None:
        signal_snr_db = 20.0 * math.log10(1.0 / max(level, 1e-12))
    else:
        signal_snr_db = float(measured_snr)
    quantization_snr = 20.0 * math.log10(float((1 << bit_depth) - 1))

    if level >= 0.08 or signal_snr_db < 22.0:
        severity = "high"
    elif level >= 0.03 or signal_snr_db < 30.0:
        severity = "medium"
    else:
        severity = "low"

    if bit_depth == 8 and level < 0.01:
        limiting_factor = "quantization"
    elif severity == "high":
        limiting_factor = "noise"
    elif bit_depth == 8:
        limiting_factor = "noise_and_quantization"
    else:
        limiting_factor = "noise"

    explanation = (
        f"Normalized Gaussian noise level {level:.5f} gives {signal_snr_db:.1f} dB "
        f"full-scale SNR; {bit_depth}-bit quantization has an ideal "
        f"{quantization_snr:.1f} dB SNR. "
    )
    if severity == "high":
        explanation += (
            "At this level, tail samples are close to the noise floor: expect false "
            "support sidelobes unless the kernel mask is thresholded and restricted "
            "to the component connected to the peak. Direction estimates from small "
            "subsets can rotate substantially."
        )
    elif severity == "medium":
        explanation += (
            "Noise is visible in kernel tails; use a 2-4 sigma support threshold and "
            "combined subregion estimates. Mild direction drift is expected."
        )
    else:
        explanation += (
            "The support estimate should be dominated by the designed PSF; repeated "
            "subregions are expected to agree closely."
        )
    return {
        "noise_level": level,
        "bit_depth": int(bit_depth),
        "snr_db_full_scale": float(signal_snr_db),
        "quantization_snr_db": float(quantization_snr),
        "severity": severity,
        "limiting_factor": limiting_factor,
        "explanation": explanation,
        "before_kernel_estimation": True,
    }


def _crop_patch(image: np.ndarray, x: int, y: int, radius: int) -> np.ndarray:
    h, w = image.shape
    x0, x1 = x - radius, x + radius + 1
    y0, y1 = y - radius, y + radius + 1
    py0, py1 = max(0, -y0), max(0, y1 - h)
    px0, px1 = max(0, -x0), max(0, x1 - w)
    if py0 or py1 or px0 or px1:
        padded = np.pad(image, ((py0, py1), (px0, px1)), mode="edge")
        return padded[y0 + py0 : y1 + py0, x0 + px0 : x1 + px0]
    return image[y0:y1, x0:x1]


def _robust_sigma(values: np.ndarray) -> float:
    center = float(np.median(values))
    mad = float(np.median(np.abs(values - center)))
    return 1.4826 * mad


def _align_patch(patch: np.ndarray) -> np.ndarray:
    size = patch.shape[0]
    center = size // 2
    yy, xx = np.mgrid[-center : size - center, -center : size - center]
    positive = np.maximum(patch, 0.0)
    inner = (xx * xx + yy * yy) <= min(center, 8) ** 2
    weights = positive * inner
    total = float(weights.sum())
    if total <= 0.0:
        return patch
    cx = float((weights * xx).sum() / total)
    cy = float((weights * yy).sum() / total)
    shift_x = int(round(-cx))
    shift_y = int(round(-cy))
    if shift_x == 0 and shift_y == 0:
        return patch
    return np.roll(np.roll(patch, shift_y, axis=0), shift_x, axis=1)


def _normalize_patch(patch: np.ndarray, background: float) -> tuple[np.ndarray, float, float]:
    signal = patch - background
    border = np.concatenate(
        [
            patch[0, :],
            patch[-1, :],
            patch[:, 0],
            patch[:, -1],
        ]
    )
    noise_sigma = _robust_sigma(border)
    aligned = _align_patch(signal)
    total = float(np.maximum(aligned, 0.0).sum())
    if total <= 0.0:
        return aligned, noise_sigma, 0.0
    peak = float(aligned.max())
    return aligned, noise_sigma, peak


def _connected_support(values: np.ndarray, threshold: float) -> np.ndarray:
    candidate = values >= threshold
    if not candidate.any():
        return candidate
    size = values.shape[0]
    center = size // 2
    if not candidate[center, center]:
        maximum = np.unravel_index(int(np.argmax(values)), values.shape)
        center = int(maximum[0] * size + maximum[1])
        center_y, center_x = divmod(center, size)
    else:
        center_y = center_x = center

    visited = np.zeros_like(candidate, dtype=bool)
    stack = [(center_y, center_x)]
    while stack:
        y, x = stack.pop()
        if y < 0 or y >= size or x < 0 or x >= size:
            continue
        if visited[y, x] or not candidate[y, x]:
            continue
        visited[y, x] = True
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                stack.append((y + dy, x + dx))
    return visited


def _support_bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    ys, xs = np.nonzero(mask)
    if ys.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def _kernel_moments(kernel: np.ndarray, mask: np.ndarray) -> dict[str, Any]:
    size = kernel.shape[0]
    center = size // 2
    yy, xx = np.mgrid[-center : size - center, -center : size - center]
    weights = np.where(mask, np.maximum(kernel, 0.0), 0.0)
    total = float(weights.sum())
    if total <= 0.0:
        return {
            "angle_deg": 0.0,
            "anisotropy": 1.0,
            "lambda_major": 0.0,
            "lambda_minor": 0.0,
            "sigma_equivalent": 0.0,
            "length_equivalent": 0.0,
        }
    mx = float((weights * xx).sum() / total)
    my = float((weights * yy).sum() / total)
    cxx = float((weights * (xx - mx) ** 2).sum() / total)
    cyy = float((weights * (yy - my) ** 2).sum() / total)
    cxy = float((weights * (xx - mx) * (yy - my)).sum() / total)
    trace = cxx + cyy
    discriminant = math.sqrt(max((cxx - cyy) ** 2 + 4.0 * cxy * cxy, 0.0))
    lambda_major = max(0.5 * (trace + discriminant), 1e-9)
    lambda_minor = max(0.5 * (trace - discriminant), 1e-9)
    theta_array = 0.5 * math.atan2(2.0 * cxy, cxx - cyy)
    # Convert from array coordinates (y down) to display coordinates (y up).
    angle_display = (-math.degrees(theta_array)) % 180.0
    anisotropy = math.sqrt(lambda_major / lambda_minor)
    return {
        "angle_deg": float(angle_display),
        "anisotropy": float(anisotropy),
        "lambda_major": float(lambda_major),
        "lambda_minor": float(lambda_minor),
        "sigma_equivalent": float(math.sqrt(max(0.5 * trace, 0.0))),
        "length_equivalent": float(math.sqrt(max(12.0 * lambda_major, 0.0))),
    }


def _model_correlations(
    kernel: np.ndarray, mask: np.ndarray, moments: dict[str, Any]
) -> dict[str, float]:
    size = kernel.shape[0]
    gaussian_sigma = max(moments["sigma_equivalent"], 0.55)
    gaussian = gaussian_kernel(size, gaussian_sigma)
    motion_length = int(round(max(moments["length_equivalent"], 3.0)))
    motion_length = min(max(motion_length, 3), max(size - 2, 3))
    motion = motion_kernel(
        motion_length,
        moments["angle_deg"],
        thickness=max(math.sqrt(moments["lambda_minor"]), 0.55),
    )
    if motion.shape != kernel.shape:
        motion = ensure_odd_kernel(motion, kernel.shape)
    template = kernel * mask
    template = normalize_kernel(template)
    gaussian = normalize_kernel(gaussian)
    motion = normalize_kernel(motion)
    return {
        "gaussian": float(np.sum(template * gaussian)),
        "motion": float(np.sum(template * motion)),
    }


def _amplitude_fit_sse(signal: np.ndarray, candidate: np.ndarray) -> tuple[float, float]:
    candidate = normalize_kernel(candidate)
    denominator = float(np.sum(candidate * candidate))
    amplitude = float(np.sum(signal * candidate) / max(denominator, 1e-12))
    residual = signal - amplitude * candidate
    return float(np.sum(residual * residual)), amplitude


def _radial_gaussian_sigma(signal: np.ndarray) -> float | None:
    side = signal.shape[0]
    center = side // 2
    yy, xx = np.mgrid[-center : side - center, -center : side - center]
    radius = np.hypot(xx, yy)
    squared_radius: list[float] = []
    log_profile: list[float] = []
    for ring in np.arange(0.5, 6.0, 0.5):
        annulus = (radius >= ring - 0.5) & (radius < ring + 0.5)
        value = float(signal[annulus].mean())
        if value > 0.0:
            squared_radius.append(float(ring * ring))
            log_profile.append(math.log(value))
    if len(squared_radius) < 4:
        return None
    slope, _ = np.polyfit(np.asarray(squared_radius), np.asarray(log_profile), 1)
    if slope >= -1e-6:
        return None
    sigma = math.sqrt(-1.0 / (2.0 * float(slope)))
    if not (0.5 <= sigma <= 5.0):
        return None
    return sigma


def _fit_parametric_model(
    signal: np.ndarray,
    moments: dict[str, Any],
    forced_type: str | None = None,
) -> dict[str, Any]:
    side = signal.shape[0]
    gaussian_best: tuple[float, float] | None = None
    for sigma in np.arange(0.55, 5.01, 0.05):
        candidate = gaussian_kernel(side, float(sigma))
        sse, amplitude = _amplitude_fit_sse(signal, candidate)
        if gaussian_best is None or sse < gaussian_best[0]:
            gaussian_best = (sse, float(sigma), amplitude)
    assert gaussian_best is not None

    motion_best: tuple[float, int, float, float, float] | None = None
    for length in range(3, min(24, side - 2) + 1, 2):
        for angle in np.arange(0.0, 180.0, 5.0):
            for thickness in (0.45, 0.70, 1.00, 1.30):
                candidate = motion_kernel(length, float(angle), thickness)
                if candidate.shape != signal.shape:
                    candidate = ensure_odd_kernel(candidate, signal.shape)
                sse, amplitude = _amplitude_fit_sse(signal, candidate)
                if motion_best is None or sse < motion_best[0]:
                    motion_best = (
                        sse,
                        int(length),
                        float(angle),
                        float(thickness),
                        amplitude,
                    )
    assert motion_best is not None
    for length in range(max(3, motion_best[1] - 2), motion_best[1] + 3):
        for angle in np.arange(motion_best[2] - 4.0, motion_best[2] + 4.1, 1.0):
            for thickness in np.arange(0.40, 1.41, 0.15):
                candidate = motion_kernel(length, float(angle % 180.0), float(thickness))
                if candidate.shape != signal.shape:
                    candidate = ensure_odd_kernel(candidate, signal.shape)
                sse, amplitude = _amplitude_fit_sse(signal, candidate)
                if sse < motion_best[0]:
                    motion_best = (
                        sse,
                        int(length),
                        float(angle % 180.0),
                        float(thickness),
                        amplitude,
                    )

    gaussian_sse = gaussian_best[0]
    motion_sse = motion_best[0]
    if forced_type is not None:
        kernel_type = forced_type
    elif motion_sse < gaussian_sse * 0.90:
        kernel_type = "motion"
    elif moments["anisotropy"] >= 1.55 and motion_sse < gaussian_sse * 1.05:
        kernel_type = "motion"
    else:
        kernel_type = "gaussian"
    if kernel_type == "gaussian":
        radial_sigma = _radial_gaussian_sigma(signal)
        fitted_sigma = (
            radial_sigma
            if radial_sigma is not None and radial_sigma > gaussian_best[1]
            else gaussian_best[1]
        )
        kernel = gaussian_kernel(side, fitted_sigma)
        angle = 0.0
        sigma = fitted_sigma
        length = None
        thickness = None
        sse = gaussian_sse
    else:
        kernel = motion_kernel(motion_best[1], motion_best[2], motion_best[3])
        if kernel.shape != signal.shape:
            kernel = ensure_odd_kernel(kernel, signal.shape)
        angle = motion_best[2]
        sigma = None
        length = motion_best[1]
        thickness = motion_best[3]
        sse = motion_sse
    return {
        "kernel": normalize_kernel(kernel),
        "kernel_type": kernel_type,
        "angle_deg": float(angle),
        "sigma": sigma,
        "motion_length": length,
        "motion_thickness": thickness,
        "gaussian_sse": float(gaussian_sse),
        "motion_sse": float(motion_sse),
        "selected_sse": float(sse),
    }


def _estimate_from_fiducials(
    observed: np.ndarray,
    fiducials: Iterable[dict[str, Any]],
    *,
    patch_radius: int,
    support_threshold: float,
    forced_type: str | None = None,
) -> dict[str, Any] | None:
    all_ids = [str(item["id"]) for item in fiducials]
    patches: list[np.ndarray] = []
    used_ids: list[str] = []
    noise_estimates: list[float] = []
    peaks: list[float] = []
    rejected: list[dict[str, Any]] = []
    saturated_ids: list[str] = []
    for fiducial in fiducials:
        x = int(fiducial["x"])
        y = int(fiducial["y"])
        patch = _crop_patch(observed, x, y, patch_radius)
        border = np.concatenate([patch[0, :], patch[-1, :], patch[:, 0], patch[:, -1]])
        background = float(np.median(border))
        if float(patch.max()) >= 1.0 - 1e-9:
            saturated_ids.append(str(fiducial["id"]))
        normalized, noise_sigma, peak = _normalize_patch(patch, background)
        if peak <= 0.75 * max(noise_sigma, 1e-6):
            rejected.append(
                {
                    "id": str(fiducial["id"]),
                    "reason": "peak_below_noise_floor",
                    "peak": peak,
                    "noise_sigma": noise_sigma,
                }
            )
            continue
        patches.append(normalized)
        used_ids.append(str(fiducial["id"]))
        noise_estimates.append(noise_sigma)
        peaks.append(peak)
    if len(patches) < 3:
        return None

    stack = np.stack(patches, axis=0)
    aggregate = np.mean(stack, axis=0)
    peak_value = float(aggregate.max())
    if peak_value <= 0.0:
        return None
    noise_aggregate = float(np.median(noise_estimates)) / math.sqrt(len(patches))
    aggregate_border = np.concatenate(
        [aggregate[0, :], aggregate[-1, :], aggregate[:, 0], aggregate[:, -1]]
    )
    aggregate_noise = max(_robust_sigma(aggregate_border), noise_aggregate)
    moment_threshold = max(peak_value * 0.04, 2.0 * aggregate_noise)
    moment_mask = _connected_support(aggregate, moment_threshold)
    if int(moment_mask.sum()) < 5:
        moment_mask = _connected_support(
            aggregate, max(peak_value * 0.01, 1e-8)
        )
    if int(moment_mask.sum()) == 0:
        return None
    signed_signal = np.maximum(aggregate - aggregate_noise, 0.0)
    if float(signed_signal.sum()) <= 0.0:
        signed_signal = np.maximum(aggregate, 0.0)
    moments = _kernel_moments(np.maximum(aggregate, 0.0), moment_mask)
    fitted = _fit_parametric_model(signed_signal, moments, forced_type=forced_type)
    kernel = fitted["kernel"]
    kernel_type = fitted["kernel_type"]
    angle = fitted["angle_deg"]
    fitted_peak = float(kernel.max())
    threshold = max(fitted_peak * support_threshold, 1e-12)
    mask = _connected_support(kernel, threshold)
    if int(mask.sum()) < 5:
        mask = _connected_support(kernel, max(fitted_peak * support_threshold * 0.5, 1e-12))
    if int(mask.sum()) == 0:
        return None
    kernel = normalize_kernel(np.where(mask, kernel, 0.0))
    model_scores = _model_correlations(kernel, mask, moments)
    bbox = _support_bbox(mask)
    assert bbox is not None
    x0, y0, x1, y1 = bbox
    support_width = x1 - x0 + 1
    support_height = y1 - y0 + 1
    return {
        "method": "isolated_fiducial_psf",
        "kernel": kernel,
        "support_mask": mask,
        "kernel_type": kernel_type,
        "angle_deg": float(angle) % 180.0,
        "anisotropy": moments["anisotropy"],
        "sigma_equivalent": moments["sigma_equivalent"],
        "motion_length_equivalent": moments["length_equivalent"],
        "fitted_sigma": fitted["sigma"],
        "fitted_motion_length": fitted["motion_length"],
        "fitted_motion_thickness": fitted["motion_thickness"],
        "gaussian_fit_sse": fitted["gaussian_sse"],
        "motion_fit_sse": fitted["motion_sse"],
        "model_correlations": model_scores,
        "support_area": int(mask.sum()),
        "support_bbox": [x0, y0, x1, y1],
        "support_size": int(max(support_width, support_height)),
        "support_width": int(support_width),
        "support_height": int(support_height),
        "patch_shape": [int(aggregate.shape[0]), int(aggregate.shape[1])],
        "used_fiducials": used_ids,
        "all_fiducials": all_ids,
        "rejected_fiducials": rejected,
        "saturated_fiducials": saturated_ids,
        "patch_count": len(patches),
        "noise_sigma": aggregate_noise,
        "support_threshold_used": threshold,
        "support_threshold_fraction": support_threshold,
    }


def _reference_assisted_kernel(
    observed: np.ndarray,
    reference: np.ndarray,
    patch_radius: int,
    support_threshold: float,
) -> dict[str, Any]:
    """Fallback used only when annotations contain no usable point sources."""
    h, w = observed.shape
    size = min(256, h, w)
    y0 = max(0, h // 2 - size // 2)
    x0 = max(0, w // 2 - size // 2)
    observed_patch = observed[y0 : y0 + size, x0 : x0 + size]
    reference_patch = reference[y0 : y0 + size, x0 : x0 + size]
    fh = 1 << int(math.ceil(math.log2(observed_patch.shape[0] + patch_radius * 2 + 1)))
    fw = 1 << int(math.ceil(math.log2(observed_patch.shape[1] + patch_radius * 2 + 1)))
    regularizer = 1e-3 * float(np.var(reference_patch)) + 1e-8
    observed_f = np.fft.rfft2(observed_patch - float(observed_patch.mean()), s=(fh, fw))
    reference_f = np.fft.rfft2(reference_patch - float(reference_patch.mean()), s=(fh, fw))
    kernel_f = np.conj(reference_f) * observed_f / (
        np.abs(reference_f) ** 2 + regularizer
    )
    kernel_full = np.fft.irfft2(kernel_f, s=(fh, fw))
    kernel_full = np.fft.fftshift(kernel_full)
    peak = np.unravel_index(int(np.argmax(kernel_full)), kernel_full.shape)
    side = patch_radius * 2 + 1
    cy, cx = int(peak[0]), int(peak[1])
    extracted = np.zeros((side, side), dtype=np.float64)
    y_start = cy - patch_radius
    x_start = cx - patch_radius
    for out_y in range(side):
        source_y = y_start + out_y
        if source_y < 0 or source_y >= fh:
            continue
        for out_x in range(side):
            source_x = x_start + out_x
            if source_x < 0 or source_x >= fw:
                continue
            extracted[out_y, out_x] = kernel_full[source_y, source_x]
    extracted = np.maximum(extracted, 0.0)
    if float(extracted.sum()) <= 0.0:
        raise PipelineError(
            "KERNEL_ESTIMATION_FAILED",
            "images.observed",
            "Could not estimate a non-zero blur kernel",
        )
    peak_value = float(extracted.max())
    mask = _connected_support(extracted, max(peak_value * support_threshold, 1e-8))
    kernel = normalize_kernel(np.where(mask, extracted, 0.0))
    moments = _kernel_moments(kernel, mask)
    model_scores = _model_correlations(kernel, mask, moments)
    kernel_type = "motion" if moments["anisotropy"] >= 1.55 else "gaussian"
    bbox = _support_bbox(mask)
    assert bbox is not None
    x_min, y_min, x_max, y_max = bbox
    return {
        "method": "reference_assisted_fallback",
        "kernel": kernel,
        "support_mask": mask,
        "kernel_type": kernel_type,
        "angle_deg": float(moments["angle_deg"] if kernel_type == "motion" else 0.0),
        "anisotropy": moments["anisotropy"],
        "sigma_equivalent": moments["sigma_equivalent"],
        "motion_length_equivalent": moments["length_equivalent"],
        "model_correlations": model_scores,
        "support_area": int(mask.sum()),
        "support_bbox": [x_min, y_min, x_max, y_max],
        "support_size": int(max(x_max - x_min + 1, y_max - y_min + 1)),
        "support_width": int(x_max - x_min + 1),
        "support_height": int(y_max - y_min + 1),
        "patch_shape": [side, side],
        "used_fiducials": [],
        "all_fiducials": [],
        "rejected_fiducials": [],
        "saturated_fiducials": [],
        "patch_count": 0,
        "noise_sigma": 0.0,
        "support_threshold_used": max(peak_value * support_threshold, 1e-8),
        "support_threshold_fraction": support_threshold,
    }


def _subregion_stability(
    observed: np.ndarray,
    fiducials: list[dict[str, Any]],
    *,
    patch_radius: int,
    support_threshold: float,
    forced_type: str | None = None,
) -> dict[str, Any]:
    if len(fiducials) < 4:
        return {
            "available": False,
            "reason": "fewer_than_four_fiducials",
            "folds": [],
            "angle_min_deg": None,
            "angle_max_deg": None,
            "angle_range_deg": None,
        }
    fold_count = min(4, max(2, len(fiducials) // 3))
    folds: list[dict[str, Any]] = []
    for fold_index in range(fold_count):
        subset = [
            fiducial
            for index, fiducial in enumerate(fiducials)
            if index % fold_count == fold_index
        ]
        estimate = _estimate_from_fiducials(
            observed,
            subset,
            patch_radius=patch_radius,
            support_threshold=support_threshold,
            forced_type=forced_type,
        )
        if estimate is None:
            folds.append(
                {
                    "fold": fold_index,
                    "fiducial_ids": [item["id"] for item in subset],
                    "available": False,
                }
            )
            continue
        folds.append(
            {
                "fold": fold_index,
                "fiducial_ids": [item["id"] for item in subset],
                "available": True,
                "kernel_type": estimate["kernel_type"],
                "angle_deg": estimate["angle_deg"],
                "support_area": estimate["support_area"],
                "anisotropy": estimate["anisotropy"],
            }
        )
    available = [fold for fold in folds if fold.get("available")]
    angles = [float(fold["angle_deg"]) for fold in available]
    angle_range = angular_range(angles) if len(angles) >= 2 else 0.0
    if angles:
        angle_min = min(angles)
        angle_max = max(angles)
    else:
        angle_min = angle_max = None
    return {
        "available": len(available) >= 2,
        "fold_count": fold_count,
        "available_fold_count": len(available),
        "folds": folds,
        "angle_min_deg": angle_min,
        "angle_max_deg": angle_max,
        "angle_range_deg": float(angle_range),
        "definition": "maximum circular distance from the fold mean in [0, 180)",
    }


def _truth_support(
    truth: np.ndarray, support_threshold: float
) -> tuple[np.ndarray, np.ndarray]:
    normalized = normalize_kernel(truth)
    threshold = float(normalized.max()) * float(support_threshold)
    mask = normalized >= threshold
    connected = _connected_support(normalized, threshold)
    if connected.any():
        mask = connected
    return normalized, mask


def compare_kernel_to_truth(
    estimated: np.ndarray,
    truth: np.ndarray,
    *,
    estimated_type: str,
    truth_params: dict[str, Any] | None,
    estimated_angle: float,
    tolerances: dict[str, Any],
) -> dict[str, Any]:
    support_threshold = 0.01
    truth_type = None
    truth_angle = None
    if truth_params is not None:
        support_threshold = float(truth_params.get("support_threshold", 0.01))
        truth_type = str(truth_params.get("type"))
        truth_angle = float(truth_params.get("angle_deg", 0.0))
    truth_norm, truth_mask = _truth_support(truth, support_threshold)
    height = max(estimated.shape[0], truth_norm.shape[0])
    width = max(estimated.shape[1], truth_norm.shape[1])
    height = height if height % 2 == 1 else height + 1
    width = width if width % 2 == 1 else width + 1
    estimated_aligned = ensure_odd_kernel(normalize_kernel(estimated), (height, width))
    truth_aligned = ensure_odd_kernel(truth_norm, (height, width))
    estimate_norm = float(np.sqrt(np.sum(estimated_aligned * estimated_aligned)))
    truth_norm_l2 = float(np.sqrt(np.sum(truth_aligned * truth_aligned)))
    similarity = float(
        np.sum(estimated_aligned * truth_aligned)
        / max(estimate_norm * truth_norm_l2, 1e-12)
    )
    bhattacharyya = float(np.sum(np.sqrt(np.maximum(estimated_aligned * truth_aligned, 0.0))))
    mse = float(np.mean((estimated_aligned - truth_aligned) ** 2))
    bbox = _support_bbox(truth_mask)
    assert bbox is not None
    x0, y0, x1, y1 = bbox
    truth_area = int(truth_mask.sum())
    truth_size = int(max(x1 - x0 + 1, y1 - y0 + 1))
    estimated_area = int((estimated > 0).sum())
    estimated_bbox = _support_bbox(estimated > 0)
    assert estimated_bbox is not None
    ex0, ey0, ex1, ey1 = estimated_bbox
    estimated_size = int(max(ex1 - ex0 + 1, ey1 - ey0 + 1))
    area_ratio = estimated_area / max(truth_area, 1)
    angle_error = None
    if truth_angle is not None and estimated_type == "motion" and truth_type == "motion":
        angle_error = float(circular_angle_difference(estimated_angle, truth_angle))
    checks = {
        "size_in_range": int(tolerances.get("size_min", 7))
        <= estimated_size
        <= int(tolerances.get("size_max", 35)),
        "support_area_in_range": int(tolerances.get("support_area_min", 5))
        <= estimated_area
        <= int(tolerances.get("support_area_max", 700)),
        "area_ratio_in_range": float(tolerances.get("area_ratio_min", 0.35))
        <= area_ratio
        <= float(tolerances.get("area_ratio_max", 3.0)),
        "similarity_meets_minimum": similarity
        >= float(tolerances.get("similarity_min", 0.58)),
        "mse_within_maximum": mse <= float(tolerances.get("mse_max", 0.018)),
        "type_matches": truth_type is None or estimated_type == truth_type,
    }
    if angle_error is not None:
        checks["angle_within_tolerance"] = angle_error <= float(
            tolerances.get("angle_tolerance_deg", 7.0)
        )
    return {
        "available": True,
        "similarity": similarity,
        "similarity_definition": "cosine similarity of L2-normalized kernels",
        "bhattacharyya_similarity": bhattacharyya,
        "mse": mse,
        "mse_definition": "mean squared error of energy-normalized kernels on a common centered grid",
        "estimated_type": estimated_type,
        "truth_type": truth_type,
        "estimated_angle_deg": float(estimated_angle),
        "truth_angle_deg": truth_angle,
        "angle_error_deg": angle_error,
        "estimated_size": estimated_size,
        "truth_size": truth_size,
        "estimated_support_area": estimated_area,
        "truth_support_area": truth_area,
        "support_area_ratio": area_ratio,
        "common_grid_shape": [height, width],
        "truth_support_mask": truth_mask,
        "aligned_estimated": estimated_aligned,
        "aligned_truth": truth_aligned,
        "checks": checks,
        "passed": all(checks.values()),
    }


def estimate_kernel(
    observed: np.ndarray,
    reference: np.ndarray,
    fiducials: list[dict[str, Any]],
    *,
    truth: np.ndarray | None,
    truth_params: dict[str, Any] | None,
    tolerances: dict[str, Any],
    noise: dict[str, Any],
    bit_depth: int,
) -> dict[str, Any]:
    support_threshold = (
        float(truth_params.get("support_threshold", 0.01))
        if truth_params is not None
        else 0.01
    )
    patch_radius = 12
    estimation = _estimate_from_fiducials(
        observed,
        fiducials,
        patch_radius=patch_radius,
        support_threshold=support_threshold,
    )
    if estimation is None:
        estimation = _reference_assisted_kernel(
            observed, reference, patch_radius, support_threshold
        )
        estimation["warning"] = (
            "No usable point-source annotations; reference-assisted fallback was used. "
            "The normal single-observation estimator requires at least three isolated fiducials."
        )

    stability = _subregion_stability(
        observed,
        fiducials,
        patch_radius=patch_radius,
        support_threshold=support_threshold,
        forced_type=estimation["kernel_type"],
    )
    angle_stability_max = float(tolerances.get("angle_stability_max_deg", 12.0))
    angle_stability_applicable = estimation["kernel_type"] == "motion"
    matching_folds = [
        fold
        for fold in stability.get("folds", [])
        if fold.get("available")
        and fold.get("kernel_type") == estimation["kernel_type"]
    ]
    if angle_stability_applicable and len(matching_folds) >= 2:
        matching_angles = [float(fold["angle_deg"]) for fold in matching_folds]
        matching_range = angular_range(matching_angles)
        stability.update(
            {
                "available": True,
                "matching_type_fold_count": len(matching_folds),
                "angle_min_deg": min(matching_angles),
                "angle_max_deg": max(matching_angles),
                "angle_range_deg": float(matching_range),
                "angle_source": "subsets_classified_as_selected_kernel_type",
            }
        )
    elif angle_stability_applicable:
        stability.update(
            {
                "available": False,
                "matching_type_fold_count": len(matching_folds),
                "angle_range_deg": None,
                "angle_source": "subsets_classified_as_selected_kernel_type",
            }
        )
    else:
        stability.update(
            {
                "matching_type_fold_count": len(matching_folds),
                "angle_source": "not_applicable",
            }
        )
    angle_range = stability.get("angle_range_deg")
    stability["applicability"] = (
        "applicable"
        if angle_stability_applicable
        else "not_applicable_for_isotropic_gaussian_kernel"
    )
    reasons: list[str] = []
    if (
        angle_stability_applicable
        and angle_range is not None
        and float(angle_range) > angle_stability_max
    ):
        reasons.append("kernel_direction_fluctuation")
    if estimation["support_area"] < int(tolerances.get("support_area_min", 5)):
        reasons.append("support_area_below_design_minimum")
    if estimation["method"] != "isolated_fiducial_psf":
        reasons.append("single_image_estimate_unavailable")
    trusted = not reasons

    comparison: dict[str, Any] = {
        "available": False,
        "reason": "truth_kernel_not_loaded",
    }
    if truth is not None:
        comparison = compare_kernel_to_truth(
            estimation["kernel"],
            truth,
            estimated_type=estimation["kernel_type"],
            truth_params=truth_params,
            estimated_angle=estimation["angle_deg"],
            tolerances=tolerances,
        )
        if not comparison["checks"].get("similarity_meets_minimum", True):
            reasons.append("truth_similarity_below_design_minimum")
        if not comparison["checks"].get("mse_within_maximum", True):
            reasons.append("truth_mse_above_design_maximum")
        if not comparison["checks"].get("type_matches", True):
            reasons.append("kernel_type_mismatch")
        trusted = not reasons

    if (
        angle_stability_applicable
        and angle_range is not None
        and float(angle_range) > angle_stability_max
    ):
        stability["trust_decision"] = "untrusted"
        stability["reason"] = (
            f"Kernel direction range {float(angle_range):.2f} deg exceeds "
            f"{angle_stability_max:.2f} deg"
        )
    else:
        stability["trust_decision"] = "trusted" if trusted else "untrusted"
        stability["reason"] = None if trusted else ", ".join(reasons)

    return {
        "method": estimation["method"],
        "warning": estimation.get("warning"),
        "kernel": estimation["kernel"],
        "support_mask": estimation["support_mask"],
        "kernel_type": estimation["kernel_type"],
        "size": int(estimation["support_size"]),
        "shape": [int(estimation["kernel"].shape[0]), int(estimation["kernel"].shape[1])],
        "angle_deg": float(estimation["angle_deg"]),
        "anisotropy": float(estimation["anisotropy"]),
        "sigma_equivalent": float(estimation["sigma_equivalent"]),
        "motion_length_equivalent": float(estimation["motion_length_equivalent"]),
        "fitted_sigma": estimation.get("fitted_sigma"),
        "fitted_motion_length": estimation.get("fitted_motion_length"),
        "fitted_motion_thickness": estimation.get("fitted_motion_thickness"),
        "gaussian_fit_sse": estimation.get("gaussian_fit_sse"),
        "motion_fit_sse": estimation.get("motion_fit_sse"),
        "model_correlations": estimation["model_correlations"],
        "support_area": int(estimation["support_area"]),
        "support_bbox": estimation["support_bbox"],
        "support_width": int(estimation["support_width"]),
        "support_height": int(estimation["support_height"]),
        "patch_shape": estimation["patch_shape"],
        "used_fiducials": estimation["used_fiducials"],
        "rejected_fiducials": estimation["rejected_fiducials"],
        "saturated_fiducials": estimation["saturated_fiducials"],
        "patch_count": int(estimation["patch_count"]),
        "noise_sigma_estimate": float(estimation["noise_sigma"]),
        "support_threshold": float(estimation["support_threshold_used"]),
        "support_threshold_fraction": float(estimation["support_threshold_fraction"]),
        "angle_stability": stability,
        "trusted": bool(trusted),
        "untrusted_reasons": reasons,
        "truth_comparison": comparison,
        "noise_impact": assess_noise(noise, bit_depth),
    }
