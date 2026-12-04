from __future__ import annotations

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
XYZ_TO_RGB = np.linalg.inv(RGB_TO_XYZ)
LAB_EPSILON = 1e-12


def _srgb_to_linear(rgb: np.ndarray) -> np.ndarray:
    values = np.asarray(rgb, dtype=np.float64) / 255.0
    return np.where(
        values <= 0.04045,
        values / 12.92,
        ((values + 0.055) / 1.055) ** 2.4,
    )


def _linear_to_srgb(values: np.ndarray) -> np.ndarray:
    clipped = np.clip(values, 0.0, 1.0)
    encoded = np.where(
        clipped <= 0.0031308,
        12.92 * clipped,
        1.055 * np.power(clipped, 1.0 / 2.4) - 0.055,
    )
    return np.clip(np.rint(encoded * 255.0), 0, 255).astype(np.uint8)


def _lab_f(values: np.ndarray) -> np.ndarray:
    return np.where(
        values > 0.008856,
        np.cbrt(values),
        7.787 * values + 16.0 / 116.0,
    )


def _lab_f_inverse(values: np.ndarray) -> np.ndarray:
    cube = values**3
    return np.where(
        cube > 0.008856,
        cube,
        (values - 16.0 / 116.0) / 7.787,
    )


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    rgb_array = np.asarray(rgb, dtype=np.uint8)
    if rgb_array.shape[-1] != 3:
        raise ValueError("RGB input must have three channels.")
    linear = _srgb_to_linear(rgb_array)
    xyz = linear @ RGB_TO_XYZ.T
    xyz_normalized = xyz / D65_WHITE
    f_values = _lab_f(xyz_normalized)
    lightness = 116.0 * f_values[..., 1] - 16.0
    a_axis = 500.0 * (f_values[..., 0] - f_values[..., 1])
    b_axis = 200.0 * (f_values[..., 1] - f_values[..., 2])
    return np.stack((lightness, a_axis, b_axis), axis=-1).astype(np.float64)


def lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    lab_array = np.asarray(lab, dtype=np.float64)
    if lab_array.shape[-1] != 3:
        raise ValueError("Lab input must have three channels.")
    fy = (lab_array[..., 0] + 16.0) / 116.0
    fx = fy + lab_array[..., 1] / 500.0
    fz = fy - lab_array[..., 2] / 200.0
    xyz_normalized = np.stack(
        (_lab_f_inverse(fx), _lab_f_inverse(fy), _lab_f_inverse(fz)),
        axis=-1,
    )
    xyz = xyz_normalized * D65_WHITE
    linear = xyz @ XYZ_TO_RGB.T
    return _linear_to_srgb(linear)


def lab_chroma(lab: np.ndarray) -> np.ndarray:
    values = np.asarray(lab, dtype=np.float64)
    return np.sqrt(values[..., 1] ** 2 + values[..., 2] ** 2)


def lab_hue_degrees(lab: np.ndarray) -> np.ndarray:
    values = np.asarray(lab, dtype=np.float64)
    angle = np.degrees(np.arctan2(values[..., 2], values[..., 1]))
    return np.mod(angle, 360.0)


def hue_shift_degrees(before: np.ndarray, after: np.ndarray) -> np.ndarray:
    delta = np.asarray(after, dtype=np.float64) - np.asarray(before, dtype=np.float64)
    return np.mod(delta + 180.0, 360.0) - 180.0


def rgb_hue_shift_degrees(before_rgb: np.ndarray, after_rgb: np.ndarray) -> np.ndarray:
    return hue_shift_degrees(lab_hue_degrees(rgb_to_lab(before_rgb)), lab_hue_degrees(rgb_to_lab(after_rgb)))
