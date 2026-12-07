"""Array-to-plan registration and 2D acoustic map construction (req 1).

A robust (iteratively reweighted) affine transform is estimated from the
component control points of the plan.  Per-point residuals are computed
for every ledger entry so that a single injected position offset raises
the residual statistics and is localised to the offending point instead
of being absorbed into the fit or smoothed away by interpolation.
"""

from dataclasses import dataclass, field

import numpy as np
from scipy.interpolate import griddata

from .constants import GRID_RESOLUTION_M, N_BANDS


def _fit_affine_weighted(src, dst, weights):
    """Weighted least-squares 2D affine transform (2x3 matrix)."""
    n = src.shape[0]
    a = np.column_stack([src, np.ones(n)])
    w = np.sqrt(weights)
    aw = a * w[:, None]
    matrix = np.zeros((2, 3))
    for row in range(2):
        coeff, *_ = np.linalg.lstsq(aw, dst[:, row] * w, rcond=None)
        matrix[row] = coeff
    return matrix


def fit_robust_affine(src, dst, iterations=8):
    """IRLS affine fit; gross outliers are down-weighted, not absorbed."""
    src = np.asarray(src, dtype=float)
    dst = np.asarray(dst, dtype=float)
    weights = np.ones(len(src))
    matrix = _fit_affine_weighted(src, dst, weights)
    for _ in range(iterations):
        residual = np.linalg.norm(src @ matrix[:, :2].T + matrix[:, 2] - dst, axis=1)
        med = np.median(residual)
        mad = 1.4826 * np.median(np.abs(residual - med)) + 1e-9
        weights = 1.0 / (1.0 + (residual / (3.0 * mad)) ** 2)
        matrix = _fit_affine_weighted(src, dst, weights)
    return matrix


def apply_transform(matrix, points):
    points = np.asarray(points, dtype=float)
    return points @ matrix[:, :2].T + matrix[:, 2]


@dataclass
class AcousticMaps:
    grid_x: np.ndarray  # 1D plan-frame x coordinates of columns
    grid_y: np.ndarray  # 1D plan-frame y coordinates of rows
    spl: np.ndarray  # 2D SPL map (dB)
    bands: np.ndarray  # 3D (n_bands, ny, nx) third-octave maps


@dataclass
class RegistrationResult:
    transform: list  # 2x3 affine matrix, array frame -> plan frame
    residuals: list  # per-point residual records
    stats: dict
    outliers: list  # point ids whose residual is a statistical outlier
    maps: AcousticMaps = field(default=None)


def register_survey(survey, grid_resolution=GRID_RESOLUTION_M):
    components = survey["components"]
    ctrl_src, ctrl_dst = [], []
    for comp in components:
        for cp in comp["control_points"]:
            ctrl_src.append(cp["array_xy"])
            ctrl_dst.append(cp["plan_xy"])
    matrix = fit_robust_affine(np.array(ctrl_src), np.array(ctrl_dst))

    residuals = []
    entries = []
    for comp in components:
        for cp in comp["control_points"]:
            entries.append((cp["control_id"], "control", cp["array_xy"], cp["plan_xy"]))
    for point in survey["measurement_points"]:
        entries.append(
            (point["point_id"], "measurement", point["array_xy"], point["plan_xy"])
        )
    values = []
    for point_id, kind, array_xy, plan_xy in entries:
        projected = apply_transform(matrix, [array_xy])[0]
        error = float(np.linalg.norm(projected - np.asarray(plan_xy, dtype=float)))
        residuals.append(
            {
                "point_id": point_id,
                "kind": kind,
                "residual_m": round(error, 6),
                "flagged": False,
            }
        )
        values.append(error)

    values = np.asarray(values)
    med = float(np.median(values))
    mad = float(1.4826 * np.median(np.abs(values - med)))
    threshold = max(0.25, med + 5.0 * mad)
    outliers = []
    for record in residuals:
        if record["residual_m"] > threshold:
            record["flagged"] = True
            outliers.append(record["point_id"])
    stats = {
        "mean_m": round(float(values.mean()), 6),
        "max_m": round(float(values.max()), 6),
        "std_m": round(float(values.std()), 6),
        "median_m": round(med, 6),
        "mad_m": round(mad, 6),
        "outlier_threshold_m": round(threshold, 6),
    }

    # Interpolate onto a regular plan-frame grid.  Linear interpolation
    # without extra smoothing: a displaced point stays a localised
    # artefact instead of being smoothed away.
    room = survey["room"]
    gx = np.arange(0.0, room["width"] + 1e-9, grid_resolution)
    gy = np.arange(0.0, room["height"] + 1e-9, grid_resolution)
    grid_xx, grid_yy = np.meshgrid(gx, gy)
    meas = survey["measurement_points"]
    positions = apply_transform(matrix, [p["array_xy"] for p in meas])
    spl = _interpolate(positions, np.array([p["spl_db"] for p in meas]), grid_xx, grid_yy)
    spectra = np.array([p["spectrum_db"] for p in meas])
    bands = np.stack(
        [_interpolate(positions, spectra[:, b], grid_xx, grid_yy) for b in range(N_BANDS)]
    )
    maps = AcousticMaps(grid_x=gx, grid_y=gy, spl=spl, bands=bands)

    return RegistrationResult(
        transform=[[round(float(v), 9) for v in row] for row in matrix],
        residuals=residuals,
        stats=stats,
        outliers=outliers,
        maps=maps,
    )


def _interpolate(positions, values, grid_xx, grid_yy):
    linear = griddata(positions, values, (grid_xx, grid_yy), method="linear")
    nearest = griddata(positions, values, (grid_xx, grid_yy), method="nearest")
    return np.where(np.isnan(linear), nearest, linear)
