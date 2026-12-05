"""NumPy-only separable filtering, kernels and FFT deconvolution."""

from __future__ import annotations

import numpy as np


def gaussian_kernel_1d(sigma: float, *, radius_factor: float = 4.0) -> np.ndarray:
    sigma = float(max(0.0, sigma))
    if sigma <= 0.05:
        return np.ones(1, dtype=np.float64)
    radius = max(1, int(np.ceil(radius_factor * sigma)))
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    weights = np.exp(-(x * x) / (2.0 * sigma * sigma))
    return weights / weights.sum()


def gaussian_filter(image: np.ndarray, sigma: float, *, reflect: bool = True) -> np.ndarray:
    arr = np.asarray(image, dtype=np.float64)
    if sigma <= 0.05:
        return arr.copy()
    weights = gaussian_kernel_1d(sigma)
    radius = len(weights) // 2
    mode = "reflect" if reflect else "constant"
    out = arr
    if out.ndim == 2:
        padded = np.pad(out, ((radius, radius), (0, 0)), mode=mode)
        out = np.zeros_like(out)
        for index, weight in enumerate(weights):
            out += weight * padded[index : index + out.shape[0], :]
        padded = np.pad(out, ((0, 0), (radius, radius)), mode=mode)
        out = np.zeros_like(out)
        for index, weight in enumerate(weights):
            out += weight * padded[:, index : index + out.shape[1]]
        return out
    if out.ndim == 3:
        resized = np.zeros_like(out)
        for channel in range(out.shape[2]):
            resized[:, :, channel] = gaussian_filter(out[:, :, channel], sigma, reflect=reflect)
        return resized
    raise ValueError(f"unsupported image rank {out.ndim}")


def luminance(image: np.ndarray) -> np.ndarray:
    arr = np.asarray(image, dtype=np.float64)
    if arr.ndim == 2:
        return arr
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("expected HxW or HxWx3 image")
    return 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]


def gradient_energy(image: np.ndarray, sigma: float = 0.0) -> np.ndarray:
    smoothed = gaussian_filter(luminance(image), sigma)
    gx = np.zeros_like(smoothed)
    gy = np.zeros_like(smoothed)
    gx[:, 1:-1] = (smoothed[:, 2:] - smoothed[:, :-2]) * 0.5
    gy[1:-1, :] = (smoothed[2:, :] - smoothed[:-2, :]) * 0.5
    return gx * gx + gy * gy


def weighted_mean(values: np.ndarray, weights: np.ndarray) -> float:
    values = np.asarray(values, dtype=np.float64)
    weights = np.asarray(weights, dtype=np.float64)
    denominator = float(weights.sum())
    if denominator <= 1e-12:
        return float("nan")
    return float((values * weights).sum() / denominator)


def weighted_variance(values: np.ndarray, weights: np.ndarray) -> float:
    mean = weighted_mean(values, weights)
    if not np.isfinite(mean):
        return float("nan")
    return weighted_mean((values - mean) ** 2, weights)


def disk_kernel(radius: float, *, anti_alias: bool = True) -> np.ndarray:
    radius = max(0.0, float(radius))
    if radius <= 0.05:
        return np.ones((1, 1), dtype=np.float64)
    size = 2 * int(np.ceil(radius)) + 1
    center = (size - 1) / 2.0
    yy, xx = np.mgrid[0:size, 0:size]
    distance = np.sqrt((xx - center) ** 2 + (yy - center) ** 2)
    if anti_alias:
        kernel = np.clip(radius - distance + 0.5, 0.0, 1.0)
    else:
        kernel = (distance <= radius).astype(np.float64)
    total = kernel.sum()
    if total <= 0.0:
        return np.ones((1, 1), dtype=np.float64)
    return kernel / total


def convolve2d(image: np.ndarray, kernel: np.ndarray, *, reflect: bool = True) -> np.ndarray:
    arr = np.asarray(image, dtype=np.float64)
    ker = np.asarray(kernel, dtype=np.float64)
    if ker.shape == (1, 1):
        return arr.copy()
    if ker.ndim != 2:
        raise ValueError("kernel must be two-dimensional")
    radius_y, radius_x = ker.shape[0] // 2, ker.shape[1] // 2
    mode = "reflect" if reflect else "constant"
    if arr.ndim == 2:
        padded = np.pad(arr, ((radius_y, radius_y), (radius_x, radius_x)), mode=mode)
        out = np.zeros_like(arr)
        for ky in range(ker.shape[0]):
            for kx in range(ker.shape[1]):
                weight = ker[ky, kx]
                if weight:
                    out += weight * padded[ky : ky + arr.shape[0], kx : kx + arr.shape[1]]
        return out
    if arr.ndim == 3:
        return np.stack(
            [convolve2d(arr[:, :, channel], ker, reflect=reflect) for channel in range(arr.shape[2])],
            axis=2,
        )
    raise ValueError(f"unsupported image rank {arr.ndim}")


def pad_reflect(image: np.ndarray, padding: int) -> np.ndarray:
    if padding <= 0:
        return np.asarray(image, dtype=np.float64).copy()
    pad = ((padding, padding), (padding, padding))
    if np.ndim(image) == 3:
        pad = pad + ((0, 0),)
    return np.pad(np.asarray(image, dtype=np.float64), pad, mode="reflect")


def fft_wiener_deconvolve(
    image: np.ndarray,
    gaussian_sigma: float,
    *,
    regularization: float = 0.006,
    edge_taper: int = 6,
) -> np.ndarray:
    """Deconvolve a Gaussian PSF with a deterministic FFT Wiener filter.

    The image is reflect-padded, tapered before the FFT and cropped afterwards. This
    keeps ringing away from layer interiors where the refocus blend is evaluated.
    """

    arr = np.asarray(image, dtype=np.float64)
    sigma = float(max(0.0, gaussian_sigma))
    if sigma < 0.35:
        return arr.copy()

    if arr.ndim not in (2, 3):
        raise ValueError("expected a two- or three-dimensional image")
    if arr.ndim == 3:
        return np.stack(
            [
                fft_wiener_deconvolve(
                    arr[:, :, channel],
                    sigma,
                    regularization=regularization,
                    edge_taper=edge_taper,
                )
                for channel in range(arr.shape[2])
            ],
            axis=2,
        )

    height, width = arr.shape
    padding = max(16, int(np.ceil(4.0 * sigma)))
    padded = pad_reflect(arr, padding)
    py, px = padded.shape

    fringe = min(edge_taper, py // 8, px // 8)
    if fringe > 0:
        wy = np.ones(py)
        wx = np.ones(px)
        ramp = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, fringe, endpoint=True))
        wy[:fringe] = ramp
        wy[-fringe:] = ramp[::-1]
        wx[:fringe] = ramp
        wx[-fringe:] = ramp[::-1]
        window = np.outer(wy, wx)
    else:
        window = np.ones((py, px))

    yy = np.arange(py, dtype=np.float64)
    xx = np.arange(px, dtype=np.float64)
    yy = np.minimum(yy, py - yy)
    xx = np.minimum(xx, px - xx)
    sy = np.exp(-(yy * yy) / (2.0 * sigma * sigma))
    sx = np.exp(-(xx * xx) / (2.0 * sigma * sigma))
    psf = np.outer(sy, sx)
    psf /= psf.sum()

    def transfer(size_a: int, size_b: int, psf_array: np.ndarray) -> np.ndarray:
        shifted = np.fft.ifftshift(psf_array)
        return np.fft.fft2(shifted, s=(size_a, size_b))

    h = transfer(py, px, psf)
    data = np.fft.fft2(padded * window)
    filt = np.conj(h) / (np.abs(h) ** 2 + regularization)
    restored = np.fft.ifft2(data * filt).real
    restored = restored / np.maximum(window, 1e-3)
    return restored[padding : padding + height, padding : padding + width]


def richardson_lucy_deconvolve(
    image: np.ndarray,
    gaussian_sigma: float,
    *,
    iterations: int = 12,
    damping: float = 1.0,
    clip_min: float = -0.08,
    clip_max: float = 1.08,
) -> np.ndarray:
    """Bounded, non-negative Richardson-Lucy recovery for a Gaussian PSF."""

    arr = np.asarray(image, dtype=np.float64)
    sigma = float(max(0.0, gaussian_sigma))
    if sigma < 0.35:
        return arr.copy()
    if arr.ndim == 3:
        return np.stack(
            [
                richardson_lucy_deconvolve(
                    arr[:, :, channel],
                    sigma,
                    iterations=iterations,
                    damping=damping,
                    clip_min=clip_min,
                    clip_max=clip_max,
                )
                for channel in range(arr.shape[2])
            ],
            axis=2,
        )
    if arr.ndim != 2:
        raise ValueError("expected image rank 2 or 3")
    height, width = arr.shape
    padding = max(12, int(np.ceil(3.0 * sigma)))
    padded = pad_reflect(np.clip(arr, 0.0, 1.0), padding)
    kernel_1d = gaussian_kernel_1d(sigma)
    radius = len(kernel_1d) // 2
    size = 2 * radius + 1
    psf = np.outer(kernel_1d, kernel_1d)
    h = np.fft.fft2(np.fft.ifftshift(psf), s=padded.shape)
    measured = padded
    estimate = np.clip(padded, 1e-4, 1.0)
    epsilon = 1e-6
    for _ in range(max(1, int(iterations))):
        blurred = np.fft.ifft2(np.fft.fft2(estimate) * h).real
        ratio = measured / np.maximum(blurred, epsilon)
        correction = np.fft.ifft2(np.fft.fft2(ratio) * np.conj(h)).real
        estimate = np.clip(estimate * np.maximum(correction, 0.0), 0.0, 1.25)
        if damping != 1.0:
            estimate = (1.0 - damping) * padded + damping * estimate
    return np.clip(
        estimate[padding : padding + height, padding : padding + width],
        clip_min,
        clip_max,
    )


def normalized_extract(image: np.ndarray, weights: np.ndarray, fill_sigma: float = 2.0) -> np.ndarray:
    """Extract a layer with normalized convolution, filling nearby unknown pixels."""

    arr = np.asarray(image, dtype=np.float64)
    mask = np.asarray(weights, dtype=np.float64)
    if arr.ndim == 2:
        numerator = gaussian_filter(arr * mask, fill_sigma)
        denominator = gaussian_filter(mask, fill_sigma)
        filled = numerator / np.maximum(denominator, 1e-4)
        return mask * filled + (1.0 - mask) * gaussian_filter(arr, fill_sigma)
    if arr.ndim == 3:
        return np.stack(
            [normalized_extract(arr[:, :, channel], mask, fill_sigma) for channel in range(arr.shape[2])],
            axis=2,
        )
    raise ValueError("expected image rank 2 or 3")


def clipped_laplacian_energy(image: np.ndarray, weights: np.ndarray) -> float:
    smooth = gaussian_filter(luminance(image), 1.0)
    lap = np.zeros_like(smooth)
    lap[1:-1, 1:-1] = (
        4.0 * smooth[1:-1, 1:-1]
        - smooth[:-2, 1:-1]
        - smooth[2:, 1:-1]
        - smooth[1:-1, :-2]
        - smooth[1:-1, 2:]
    )
    return weighted_variance(lap, weights)

