"""Color conversion, monotone polynomial fitting, and color-difference metrics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np


D65_WHITE = np.array([0.95047, 1.0, 1.08883], dtype=np.float64)
RGB_TO_XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)


def clip01(image: np.ndarray) -> np.ndarray:
    return np.clip(image, 0.0, 1.0)


def srgb_to_linear(rgb: np.ndarray) -> np.ndarray:
    rgb = np.asarray(rgb, dtype=np.float64)
    return np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(rgb: np.ndarray) -> np.ndarray:
    rgb = np.asarray(rgb, dtype=np.float64)
    return np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * (rgb ** (1.0 / 2.4)) - 0.055)


def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """Convert sRGB in [0, 1] to CIE L*a*b* under D65."""

    rgb = clip01(np.asarray(rgb, dtype=np.float64))
    linear = srgb_to_linear(rgb)
    xyz = linear @ RGB_TO_XYZ.T
    xyz_ratio = xyz / D65_WHITE
    delta = 6.0 / 29.0
    f = np.where(
        xyz_ratio > delta**3,
        np.cbrt(xyz_ratio),
        xyz_ratio / (3.0 * delta**2) + 4.0 / 29.0,
    )
    return np.stack(
        [
            116.0 * f[..., 1] - 16.0,
            500.0 * (f[..., 0] - f[..., 1]),
            200.0 * (f[..., 1] - f[..., 2]),
        ],
        axis=-1,
    )


def delta_e_76(lab_a: np.ndarray, lab_b: np.ndarray) -> np.ndarray:
    a = np.asarray(lab_a, dtype=np.float64)
    b = np.asarray(lab_b, dtype=np.float64)
    return np.sqrt(np.sum((a - b) ** 2, axis=-1))


def delta_e_2000(lab_a: np.ndarray, lab_b: np.ndarray) -> np.ndarray:
    """Vectorized CIEDE2000 implementation (Sharma et al. formulation)."""

    a = np.asarray(lab_a, dtype=np.float64)
    b = np.asarray(lab_b, dtype=np.float64)
    if a.shape != b.shape or a.shape[-1] != 3:
        raise ValueError("CIEDE2000 expects two arrays with a final dimension of 3")

    l1, a1, b1 = np.moveaxis(a, -1, 0)
    l2, a2, b2 = np.moveaxis(b, -1, 0)
    c1 = np.hypot(a1, b1)
    c2 = np.hypot(a2, b2)
    c_bar = (c1 + c2) / 2.0
    c_bar7 = c_bar**7
    g = 0.5 * (1.0 - np.sqrt(c_bar7 / (c_bar7 + 25.0**7)))
    a1p = (1.0 + g) * a1
    a2p = (1.0 + g) * a2
    c1p = np.hypot(a1p, b1)
    c2p = np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360.0
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360.0
    h1p = np.where(c1p == 0.0, 0.0, h1p)
    h2p = np.where(c2p == 0.0, 0.0, h2p)

    delta_l = l2 - l1
    delta_c = c2p - c1p
    delta_h_raw = h2p - h1p
    delta_h_angle = np.where(
        c1p * c2p == 0.0,
        0.0,
        np.where(
            delta_h_raw > 180.0,
            delta_h_raw - 360.0,
            np.where(delta_h_raw < -180.0, delta_h_raw + 360.0, delta_h_raw),
        ),
    )
    delta_h = 2.0 * np.sqrt(c1p * c2p) * np.sin(np.radians(delta_h_angle) / 2.0)

    l_bar = (l1 + l2) / 2.0
    c_bar_p = (c1p + c2p) / 2.0
    h_sum = h1p + h2p
    h_bar = np.where(
        c1p * c2p == 0.0,
        h_sum,
        np.where(
            np.abs(h1p - h2p) <= 180.0,
            h_sum / 2.0,
            np.where(h_sum < 360.0, (h_sum + 360.0) / 2.0, (h_sum - 360.0) / 2.0),
        ),
    )
    t = (
        1.0
        - 0.17 * np.cos(np.radians(h_bar - 30.0))
        + 0.24 * np.cos(np.radians(2.0 * h_bar))
        + 0.32 * np.cos(np.radians(3.0 * h_bar + 6.0))
        - 0.20 * np.cos(np.radians(4.0 * h_bar - 63.0))
    )
    sl = 1.0 + 0.015 * (l_bar - 50.0) ** 2 / np.sqrt(20.0 + (l_bar - 50.0) ** 2)
    sc = 1.0 + 0.045 * c_bar_p
    sh = 1.0 + 0.015 * c_bar_p * t
    delta_theta = 30.0 * np.exp(-((h_bar - 275.0) / 25.0) ** 2)
    c_bar_p7 = c_bar_p**7
    rc = 2.0 * np.sqrt(c_bar_p7 / (c_bar_p7 + 25.0**7))
    rt = -np.sin(np.radians(2.0 * delta_theta)) * rc
    return np.sqrt(
        (delta_l / sl) ** 2
        + (delta_c / sc) ** 2
        + (delta_h / sh) ** 2
        + rt * (delta_c / sc) * (delta_h / sh)
    )


def quadratic_feature_names(include_cross_terms: bool = True) -> list[str]:
    names = ["intercept", "r", "g", "b", "r2", "g2", "b2"]
    if include_cross_terms:
        names.extend(["rg", "rb", "gb"])
    return names


def polynomial_features(rgb: np.ndarray, include_cross_terms: bool = True) -> np.ndarray:
    rgb = np.asarray(rgb, dtype=np.float64)
    flat = rgb.reshape(-1, 3)
    r, g, b = flat[:, 0], flat[:, 1], flat[:, 2]
    columns = [
        np.ones(flat.shape[0], dtype=np.float64),
        r,
        g,
        b,
        r * r,
        g * g,
        b * b,
    ]
    if include_cross_terms:
        columns.extend([r * g, r * b, g * b])
    return np.stack(columns, axis=1)


def _nnls_centered(
    design: np.ndarray,
    target: np.ndarray,
    ridge_lambda: float,
    iterations: int,
    tolerance: float,
) -> np.ndarray:
    """Solve a small nonnegative least-squares problem by coordinate descent."""

    columns = design.shape[1]
    coef = np.zeros(columns, dtype=np.float64)
    if columns == 0:
        return coef
    norms = np.sum(design * design, axis=0) + ridge_lambda
    residual = target.copy()
    for _ in range(iterations):
        max_change = 0.0
        for index in range(columns):
            column = design[:, index]
            old = coef[index]
            gradient = column @ residual + old * (column @ column)
            updated = max(0.0, gradient / norms[index])
            change = updated - old
            if change != 0.0:
                coef[index] = updated
                residual -= change * column
                max_change = max(max_change, abs(change))
        if max_change <= tolerance:
            break
    return coef


@dataclass(frozen=True)
class PolynomialCorrection:
    coefficients: np.ndarray
    feature_names: tuple[str, ...]
    include_cross_terms: bool
    ridge_lambda: float

    def apply(self, rgb: np.ndarray) -> np.ndarray:
        features = polynomial_features(rgb, self.include_cross_terms)
        corrected = features @ self.coefficients.T
        return clip01(corrected.reshape(np.asarray(rgb).shape))

    @property
    def intercepts(self) -> np.ndarray:
        return self.coefficients[:, 0]


def fit_monotone_polynomial(
    observed_rgb: np.ndarray,
    reference_rgb: np.ndarray,
    *,
    ridge_lambda: float = 1e-6,
    iterations: int = 3000,
    tolerance: float = 1e-9,
    include_cross_terms: bool = True,
) -> PolynomialCorrection:
    """
    Fit each output channel with quadratic features and an intercept.

    All non-intercept coefficients are constrained to be nonnegative. Every
    feature except the intercept is nondecreasing on the RGB unit cube, so the
    fitted mapping is monotone in every input channel and cannot reverse a
    channel through polynomial overshoot. A final [0, 1] clamp only flattens
    saturated values and preserves that ordering.
    """

    observed = np.asarray(observed_rgb, dtype=np.float64).reshape(-1, 3)
    reference = np.asarray(reference_rgb, dtype=np.float64).reshape(-1, 3)
    if observed.shape != reference.shape or observed.shape[0] < 3:
        raise ValueError("at least three paired RGB observations are required")
    if not np.all(np.isfinite(observed)) or not np.all(np.isfinite(reference)):
        raise ValueError("correction observations must be finite")
    features = polynomial_features(observed, include_cross_terms)
    design = features[:, 1:]
    mean_design = design.mean(axis=0)
    centered_design = design - mean_design
    coefficients = np.zeros((3, features.shape[1]), dtype=np.float64)
    coefficients[:, 0] = 0.0
    for channel in range(3):
        target = reference[:, channel]
        target_mean = float(target.mean())
        centered_target = target - target_mean
        nonnegative = _nnls_centered(
            centered_design,
            centered_target,
            float(ridge_lambda),
            int(iterations),
            float(tolerance),
        )
        coefficients[channel, 1:] = nonnegative
        coefficients[channel, 0] = target_mean - mean_design @ nonnegative
    return PolynomialCorrection(
        coefficients=coefficients,
        feature_names=tuple(quadratic_feature_names(include_cross_terms)),
        include_cross_terms=bool(include_cross_terms),
        ridge_lambda=float(ridge_lambda),
    )


def channel_monotonicity_check(
    correction: PolynomialCorrection,
    *,
    samples: int = 101,
) -> dict[str, object]:
    """Numerically audit output-channel ordering on axis-aligned RGB sweeps."""

    axis = np.linspace(0.0, 1.0, samples)
    worst_step = 0.0
    monotone = True
    tested = 0
    for output_channel in range(3):
        for input_channel in range(3):
            for fixed in (0.0, 0.5, 1.0):
                rgb = np.full((samples, 3), fixed, dtype=np.float64)
                rgb[:, input_channel] = axis
                values = correction.apply(rgb)[:, output_channel]
                steps = np.diff(values)
                worst_step = min(worst_step, float(steps.min()))
                if float(steps.min()) < -1e-12:
                    monotone = False
                tested += 1
    return {
        "monotonic": bool(monotone),
        "max_negative_step": worst_step,
        "sweeps_tested": tested,
        "samples_per_sweep": samples,
    }


def patch_lab_statistics(
    patch_ids: Iterable[str],
    roles: Iterable[str],
    measured_rgb: np.ndarray,
    reference_rgb: np.ndarray,
) -> dict[str, object]:
    """Build per-patch CIEDE2000 records and role-specific statistics."""

    ids = list(patch_ids)
    role_list = list(roles)
    measured = np.asarray(measured_rgb, dtype=np.float64).reshape(-1, 3)
    reference = np.asarray(reference_rgb, dtype=np.float64).reshape(-1, 3)
    measured_lab = srgb_to_lab(measured)
    reference_lab = srgb_to_lab(reference)
    de00 = delta_e_2000(measured_lab, reference_lab)
    de76 = delta_e_76(measured_lab, reference_lab)
    residual = measured - reference
    records = []
    for index, patch_id in enumerate(ids):
        records.append(
            {
                "patch_id": patch_id,
                "role": role_list[index],
                "delta_e_00": float(de00[index]),
                "delta_e_76": float(de76[index]),
                "channel_residual_rgb": [float(value) for value in residual[index]],
                "channel_residual_norm": float(np.linalg.norm(residual[index])),
            }
        )
    max_index = int(np.argmax(de00))
    stats: dict[str, object] = {
        "metric": "CIEDE2000",
        "overall": _array_stats(de00),
        "paper": _array_stats(de00[[i for i, role in enumerate(role_list) if role == "paper"]]),
        "ink": _array_stats(de00[[i for i, role in enumerate(role_list) if role == "ink"]]),
        "delta_e_76_overall": _array_stats(de76),
        "patches": records,
        "max_error_patch": {
            "patch_id": ids[max_index],
            "role": role_list[max_index],
            "delta_e_00": float(de00[max_index]),
            "channel_residual_rgb": [float(value) for value in residual[max_index]],
            "channel_residual_norm": float(np.linalg.norm(residual[max_index])),
        },
    }
    return stats


def _array_stats(values: np.ndarray) -> dict[str, object]:
    if values.size == 0:
        return {"count": 0, "mean": None, "max": None, "min": None, "std": None}
    return {
        "count": int(values.size),
        "mean": float(values.mean()),
        "max": float(values.max()),
        "min": float(values.min()),
        "std": float(values.std(ddof=0)),
    }

