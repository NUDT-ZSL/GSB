"""Camera calibration validation and deterministic lens correction.

The project deliberately uses a small, explicit Brown-Conrady radial model
instead of an image-processing dependency.  Every output pixel is produced by
the same inverse mapping and bilinear lookup, which makes the correction
pixel-for-pixel reproducible.

Model
-----
For an undistorted normalized point ``(xu, yu)`` and ``r2 = xu**2 + yu**2``:

    scale = 1 + k1 * r2 + k2 * r2**2
    xd = xu * scale
    yd = yu * scale

The image projection adds ``fx/fy`` and the principal point.  Correction maps
an output (undistorted) pixel to the corresponding distorted source coordinate
and samples there.  The residual map reports the inverse-mapping round-trip
error in pixels.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

import numpy as np

E_GEOM = "E_GEOM"


@dataclass
class GeometryError(Exception):
    """Structured geometry failure surfaced as a business error code."""

    parameter: str
    message: str
    code: str = E_GEOM

    def __str__(self) -> str:
        return f"{self.code}: {self.parameter}: {self.message}"

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "parameter": self.parameter,
            "message": self.message,
        }


def _first(mapping: Mapping[str, Any], names: Iterable[str], default: Any = None) -> Any:
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    return default


def canonicalize_calibration(calibration: Mapping[str, Any], *, validate: bool = True) -> dict[str, Any]:
    """Return a canonical calibration dictionary.

    Aliases are accepted to make the public API convenient, but all downstream
    files use the canonical ``fx, fy, cx, cy, k1, k2`` names.
    """

    if not isinstance(calibration, Mapping):
        raise GeometryError("calibration", "标定参数必须是对象")

    principal = calibration.get("principal_point")
    if principal is not None and not isinstance(principal, (list, tuple)):
        principal = None
    if principal is not None and len(principal) < 2:
        principal = None

    fx = _first(calibration, ("fx", "focal_x_px", "focal_length_px", "focal_px"))
    fy = _first(calibration, ("fy", "focal_y_px", "focal_length_px", "focal_px"))
    cx = _first(calibration, ("cx", "principal_x_px"))
    cy = _first(calibration, ("cy", "principal_y_px"))
    if cx is None and principal is not None:
        cx = principal[0]
    if cy is None and principal is not None:
        cy = principal[1]
    k1 = _first(calibration, ("k1", "radial_k1", "distortion_k1"))
    k2 = _first(calibration, ("k2", "radial_k2", "distortion_k2"), 0.0)

    result = {
        "fx": fx,
        "fy": fy,
        "cx": cx,
        "cy": cy,
        "k1": k1,
        "k2": k2,
        "distortion_model": calibration.get("distortion_model", "brown_conrady_radial"),
    }
    if validate:
        validate_calibration(result)
    return result


def _as_float(calibration: Mapping[str, Any], name: str) -> float:
    value = calibration.get(name)
    if value is None:
        raise GeometryError(name, f"缺少标定参数 {name}")
    try:
        value = float(value)
    except (TypeError, ValueError) as exc:
        raise GeometryError(name, f"标定参数 {name} 不是数值") from exc
    if not math.isfinite(value):
        raise GeometryError(name, f"标定参数 {name} 不是有限数值")
    return value


def validate_calibration(
    calibration: Mapping[str, Any],
    *,
    image_shape: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Validate calibration and raise ``E_GEOM`` with the offending key.

    A missing coefficient is always an error.  A radial model is also rejected
    when its mapping is non-monotonic over the image (which would make the
    inverse correction multi-valued or non-invertible).
    """

    if not isinstance(calibration, Mapping):
        raise GeometryError("calibration", "标定参数必须是对象")

    values = {name: _as_float(calibration, name) for name in ("fx", "fy", "cx", "cy", "k1", "k2")}
    if values["fx"] <= 0:
        raise GeometryError("fx", "焦距 fx 必须为正")
    if values["fy"] <= 0:
        raise GeometryError("fy", "焦距 fy 必须为正")
    if values["cx"] < 0 or values["cy"] < 0:
        raise GeometryError("cx" if values["cx"] < 0 else "cy", "主点坐标不能为负")
    if abs(values["k1"]) < 1e-12 and abs(values["k2"]) < 1e-12:
        raise GeometryError(
            "k1",
            "径向畸变系数全为 0，标定退化；无法进行可验证的畸变校正",
        )

    if image_shape is not None:
        height, width = int(image_shape[0]), int(image_shape[1])
        if height <= 1 or width <= 1:
            raise GeometryError("image_shape", "图像尺寸无效")
        dx = max(abs(values["cx"]), abs(width - 1 - values["cx"])) / values["fx"]
        dy = max(abs(values["cy"]), abs(height - 1 - values["cy"])) / values["fy"]
        r_max = float(math.hypot(dx, dy))
    else:
        r_max = 1.2
    # Monotonicity of rd(r_u) = r_u + k1*r_u^3 + k2*r_u^5.  When the image
    # geometry is unknown, a conservative unit-normalized range is checked so
    # point-only callers still receive E_GEOM for obviously degenerate data.
    samples = np.linspace(0.02, max(r_max, 0.02), 1024, dtype=np.float64)
    derivative = 1.0 + 3.0 * values["k1"] * samples**2 + 5.0 * values["k2"] * samples**4
    if np.any(derivative <= 0.0):
        raise GeometryError(
            "k1",
            "径向畸变在图像范围内非单调，无法稳定求逆；请检查 k1/k2",
        )
    test_r = float(np.clip(r_max, 0.01, 0.75))
    scale = 1.0 + values["k1"] * test_r**2 + values["k2"] * test_r**4
    if scale <= 0.05:
        raise GeometryError(
            "k2",
            "径向畸变缩放退化，校正映射不可用",
        )

    return {**values, "distortion_model": calibration.get("distortion_model", "brown_conrady_radial")}


def _validate_from_shape(calibration: Mapping[str, Any], image_shape: tuple[int, int]) -> dict[str, Any]:
    canonical = canonicalize_calibration(calibration, validate=False)
    return validate_calibration(canonical, image_shape=image_shape)


def distortion_scale(r2: np.ndarray | float, k1: float, k2: float) -> np.ndarray:
    return 1.0 + k1 * r2 + k2 * r2 * r2


def distort_points(
    points: np.ndarray | Iterable[Iterable[float]],
    calibration: Mapping[str, Any],
    *,
    validate: bool = True,
) -> np.ndarray:
    """Apply the forward camera distortion to an ``N x 2`` point array."""

    calib = canonicalize_calibration(calibration, validate=validate)
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    xn = (pts[:, 0] - calib["cx"]) / calib["fx"]
    yn = (pts[:, 1] - calib["cy"]) / calib["fy"]
    r2 = xn * xn + yn * yn
    scale = distortion_scale(r2, calib["k1"], calib["k2"])
    result = np.empty_like(pts)
    result[:, 0] = calib["cx"] + calib["fx"] * xn * scale
    result[:, 1] = calib["cy"] + calib["fy"] * yn * scale
    return result


def _inverse_radial(rd: np.ndarray, k1: float, k2: float, iterations: int = 20) -> tuple[np.ndarray, np.ndarray]:
    """Invert the scalar radial polynomial with Newton iterations.

    Returns ``(ru, roundtrip_error)`` where roundtrip_error is
    ``abs(rd(ru) - rd)`` in normalized units.
    """

    target = np.asarray(rd, dtype=np.float64)
    ru = np.where(target > 0.0, target, 0.0).copy()

    # Newton on f(ru)=ru+k1*ru^3+k2*ru^5-target.
    for _ in range(iterations):
        ru2 = ru * ru
        f = ru + k1 * ru * ru2 + k2 * ru * ru2 * ru2 - target
        fp = 1.0 + 3.0 * k1 * ru2 + 5.0 * k2 * ru2 * ru2
        safe = np.where(np.abs(fp) > 1e-12, fp, 1e-12)
        step = f / safe
        # Damping prevents a pathological Newton step from leaving the valid
        # positive radius branch.
        ru = np.maximum(0.0, ru - np.clip(step, -0.25 * np.maximum(target, 0.01), 0.25 * np.maximum(target, 0.01)))

    ru2 = ru * ru
    mapped = ru + k1 * ru * ru2 + k2 * ru * ru2 * ru2
    error = np.abs(mapped - target)

    # Robust fallback for very unusual coefficients: bisection on a monotonic
    # branch.  The normal path above converges to machine precision.
    if np.any(error > 1e-9):
        bad = error > 1e-9
        lo = np.zeros_like(target)
        hi = np.maximum(target * 2.0 + 0.5, 1.0)
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            mid2 = mid * mid
            fmid = mid + k1 * mid * mid2 + k2 * mid * mid2 * mid2
            low_mask = fmid < target
            lo = np.where(low_mask, mid, lo)
            hi = np.where(low_mask, hi, mid)
        fallback = 0.5 * (lo + hi)
        ru = np.where(bad, fallback, ru)
        ru2 = ru * ru
        mapped = ru + k1 * ru * ru2 + k2 * ru * ru2 * ru2
        error = np.abs(mapped - target)

    return ru, error


def undistort_points(
    points: np.ndarray | Iterable[Iterable[float]],
    calibration: Mapping[str, Any],
    *,
    validate: bool = True,
    return_info: bool = False,
) -> np.ndarray | tuple[np.ndarray, dict[str, Any]]:
    """Invert the camera distortion for an ``N x 2`` point array."""

    calib = canonicalize_calibration(calibration, validate=validate)
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    xd = (pts[:, 0] - calib["cx"]) / calib["fx"]
    yd = (pts[:, 1] - calib["cy"]) / calib["fy"]
    rd = np.hypot(xd, yd)
    ru, radial_error = _inverse_radial(rd, calib["k1"], calib["k2"])
    ratio = np.divide(ru, rd, out=np.zeros_like(ru), where=rd > 0.0)
    xn = xd * ratio
    yn = yd * ratio
    result = np.empty_like(pts)
    result[:, 0] = calib["cx"] + calib["fx"] * xn
    result[:, 1] = calib["cy"] + calib["fy"] * yn
    if return_info:
        info = {
            "iterations": 20,
            "max_radial_error_normalized": float(np.max(radial_error)) if radial_error.size else 0.0,
            "mean_radial_error_normalized": float(np.mean(radial_error)) if radial_error.size else 0.0,
        }
        return result, info
    return result


def _bilinear_sample_u8_or_float(
    image: np.ndarray,
    source_x: np.ndarray,
    source_y: np.ndarray,
    *,
    fill: float = 0.0,
) -> np.ndarray:
    """Bilinear sample a 2-D array at floating-point source coordinates."""

    height, width = image.shape
    x0 = np.floor(source_x).astype(np.int64)
    y0 = np.floor(source_y).astype(np.int64)
    fx = source_x - x0
    fy = source_y - y0
    valid = (x0 >= 0) & (x0 < width - 1) & (y0 >= 0) & (y0 < height - 1)
    x0c = np.clip(x0, 0, width - 1)
    x1c = np.clip(x0 + 1, 0, width - 1)
    y0c = np.clip(y0, 0, height - 1)
    y1c = np.clip(y0 + 1, 0, height - 1)
    top = image[y0c, x0c] * (1.0 - fx) + image[y0c, x1c] * fx
    bottom = image[y1c, x0c] * (1.0 - fx) + image[y1c, x1c] * fx
    sampled = top * (1.0 - fy) + bottom * fy
    return np.where(valid, sampled, fill)


def _distorted_grid(
    shape: tuple[int, int],
    calib: Mapping[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    height, width = shape
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    xn = (xx - calib["cx"]) / calib["fx"]
    yn = (yy - calib["cy"]) / calib["fy"]
    r2 = xn * xn + yn * yn
    scale = distortion_scale(r2, calib["k1"], calib["k2"])
    sx = calib["cx"] + calib["fx"] * xn * scale
    sy = calib["cy"] + calib["fy"] * yn * scale
    return sx, sy


def undistort_image(
    image: np.ndarray,
    calibration: Mapping[str, Any],
    *,
    return_residual: bool = False,
) -> tuple[np.ndarray, np.ndarray] | np.ndarray:
    """Correct a 2-D grayscale image and optionally return its residual map.

    The source image is sampled at the forward-distorted location for every
    output pixel.  The residual map is the pixel round-trip error
    ``||undistort(source_coordinate) - output_coordinate||`` and is therefore
    a direct measure of the inverse/forward calibration mismatch.
    """

    arr = np.asarray(image)
    if arr.ndim != 2:
        raise ValueError("undistort_image expects a 2-D grayscale array")
    shape = arr.shape
    calib = _validate_from_shape(calibration, shape)
    sx, sy = _distorted_grid(shape, calib)
    fill = 0.0
    sampled = _bilinear_sample_u8_or_float(arr.astype(np.float64, copy=False), sx, sy, fill=fill)
    if arr.dtype == np.uint8:
        corrected = np.clip(np.rint(sampled), 0, 255).astype(np.uint8)
    else:
        corrected = sampled.astype(arr.dtype, copy=False)

    if not return_residual:
        return corrected

    # Compute the inverse mapping for every distorted source coordinate.
    # Doing this on flattened arrays keeps the exact same routine used for
    # control points and feature observations.
    flat = np.column_stack((sx.ravel(), sy.ravel()))
    undist, _ = undistort_points(flat, calib, validate=False, return_info=True)
    dx = undist[:, 0].reshape(shape) - np.mgrid[0 : shape[0], 0 : shape[1]][1]
    dy = undist[:, 1].reshape(shape) - np.mgrid[0 : shape[0], 0 : shape[1]][0]
    residual = np.hypot(dx, dy).astype(np.float32)
    return corrected, residual


def undistort_mask(
    mask: np.ndarray,
    calibration: Mapping[str, Any],
    *,
    threshold: float = 0.5,
) -> np.ndarray:
    """Map a raw-frame mask into corrected-frame coordinates."""

    arr = np.asarray(mask)
    if arr.ndim != 2:
        raise ValueError("undistort_mask expects a 2-D array")
    calib = _validate_from_shape(calibration, arr.shape)
    sx, sy = _distorted_grid(arr.shape, calib)
    sampled = _bilinear_sample_u8_or_float(arr.astype(np.float64, copy=False) / 255.0, sx, sy, fill=0.0)
    return np.where(sampled >= threshold, 255, 0).astype(np.uint8)


def inverse_warp_ideal(
    ideal: np.ndarray,
    calibration: Mapping[str, Any],
    *,
    supersample: int = 1,
    output_shape: tuple[int, int] | None = None,
) -> np.ndarray:
    """Render a raw camera frame from an ideal (undistorted) image.

    For every raw pixel the corresponding ideal coordinate is obtained by
    inverting the forward distortion.  ``supersample`` allows the generator to
    evaluate an anti-aliased ideal scene.
    """

    arr = np.asarray(ideal)
    if arr.ndim != 2:
        raise ValueError("inverse_warp_ideal expects a 2-D image")
    if output_shape is None:
        if arr.shape[0] % supersample or arr.shape[1] % supersample:
            raise ValueError("supersampled ideal shape is not divisible by supersample")
        output_shape = (arr.shape[0] // supersample, arr.shape[1] // supersample)
    shape = (int(output_shape[0]), int(output_shape[1]))
    calib = _validate_from_shape(calibration, shape)
    yy, xx = np.mgrid[0:shape[0], 0:shape[1]].astype(np.float64)
    flat = np.column_stack((xx.ravel(), yy.ravel()))
    undist, _ = undistort_points(flat, calib, validate=False)
    ux = undist[:, 0].reshape(shape)
    uy = undist[:, 1].reshape(shape)
    if supersample > 1:
        ux = ux * supersample
        uy = uy * supersample
    sampled = _bilinear_sample_u8_or_float(arr.astype(np.float64, copy=False), ux, uy, fill=0.0)
    if arr.dtype == np.uint8:
        return np.clip(np.rint(sampled), 0, 255).astype(np.uint8)
    return sampled.astype(arr.dtype, copy=False)
