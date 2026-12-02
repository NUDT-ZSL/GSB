"""Non-uniform smoke concentration field and Beer-Lambert path integration.

The field is a node-centred regular grid of extinction coefficients
``beta`` [1/m] (legal range ``[BETA_MIN, BETA_MAX]``) with bilinear
interpolation.  Transmittance along a 3-D segment is
``T = exp(-tau)`` with ``tau = integral beta(x,y) ds``.

Three independent computations are provided per path:

* composite Simpson / trapezoid sampling with configurable sample counts
  (used by the main pipeline and the sample-count sensitivity table);
* an exact piecewise-quadratic integration over the bilinear grid obtained by
  splitting the segment at every grid line (independent reference ``T_ref``);
* grid-cell traversal records used by the incremental engine to locate the
  paths affected by a concentration revision.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from . import BETA_MAX, BETA_MIN
from .errors import ExtinctionError


@dataclass
class SmokeField:
    version: str
    seed: int
    xs: np.ndarray                      # node x coordinates (nx,)
    ys: np.ndarray                      # node y coordinates (ny,)
    beta: np.ndarray                    # extinction [1/m], shape (ny, nx)
    generator_params: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ io
    def metadata(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "seed": int(self.seed),
            "grid": {
                "nx": int(self.xs.size),
                "ny": int(self.ys.size),
                "x_min": float(self.xs[0]),
                "x_max": float(self.xs[-1]),
                "y_min": float(self.ys[0]),
                "y_max": float(self.ys[-1]),
                "dx": float(self.xs[1] - self.xs[0]),
                "dy": float(self.ys[1] - self.ys[0]),
            },
            "beta_min": float(self.beta.min()),
            "beta_max_observed": float(self.beta.max()),
            "legal_range": [BETA_MIN, BETA_MAX],
            "generator_params": self.generator_params,
            "content_sha256": self.content_hash(),
        }

    def content_hash(self) -> str:
        payload = json.dumps(
            {
                "xs": np.round(self.xs, 9).tolist(),
                "ys": np.round(self.ys, 9).tolist(),
                "beta": np.round(self.beta, 10).tolist(),
                "params": self.generator_params,
            },
            sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def version_id(self, revision: int = 1) -> str:
        return f"smoke-v{revision}-{self.content_hash()[:10]}"

    def save(self, scene_dir: str | Path) -> None:
        scene_path = Path(scene_dir)
        scene_path.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            scene_path / "smoke_field.npz",
            xs=self.xs, ys=self.ys, beta=self.beta,
        )
        grid_csv = scene_path / "smoke_field_grid.csv"
        with grid_csv.open("w", encoding="utf-8") as handle:
            handle.write("iy,ix,x,y,beta\n")
            for iy, y in enumerate(self.ys):
                for ix, x in enumerate(self.xs):
                    handle.write(f"{iy},{ix},{x:.6f},{y:.6f},{self.beta[iy, ix]:.8f}\n")

    @classmethod
    def load(cls, scene_dir: str | Path, metadata: dict[str, Any] | None = None) -> "SmokeField":
        data = np.load(Path(scene_dir) / "smoke_field.npz")
        xs = data["xs"]
        ys = data["ys"]
        beta = data["beta"]
        meta = metadata or {}
        version = str(meta.get("version", "smoke-unknown"))
        seed = int(meta.get("seed", 0))
        params = dict(meta.get("generator_params", {}))
        return cls(version=version, seed=seed, xs=xs, ys=ys, beta=beta,
                   generator_params=params)

    # ------------------------------------------------------------ evaluation
    def validate_range(self) -> None:
        bad_low = int(np.sum(self.beta < BETA_MIN - 1e-12))
        bad_high = int(np.sum(self.beta > BETA_MAX + 1e-12))
        non_finite = int(np.sum(~np.isfinite(self.beta)))
        if bad_low or bad_high or non_finite:
            examples = []
            ys_idx, xs_idx = np.where(
                (self.beta < BETA_MIN - 1e-12) | (self.beta > BETA_MAX + 1e-12)
                | (~np.isfinite(self.beta)))
            for k in range(min(5, len(xs_idx))):
                iy, ix = int(ys_idx[k]), int(xs_idx[k])
                examples.append({
                    "iy": iy, "ix": ix,
                    "x": float(self.xs[ix]), "y": float(self.ys[iy]),
                    "beta": float(self.beta[iy, ix]),
                })
            raise ExtinctionError(
                f"烟尘消光系数越界：合法范围 [{BETA_MIN}, {BETA_MAX}] 1/m，"
                f"越界节点 low={bad_low} high={bad_high} non_finite={non_finite}",
                details={"legal_range": [BETA_MIN, BETA_MAX],
                         "bad_low": bad_low, "bad_high": bad_high,
                         "non_finite": non_finite, "examples": examples},
            )

    def beta_at(self, points: np.ndarray) -> np.ndarray:
        """Bilinear beta at points with shape ``(..., 3)`` or ``(..., 2)``."""
        pts = np.asarray(points, dtype=float)
        x = pts[..., 0]
        y = pts[..., 1]
        ix = np.searchsorted(self.xs, x, side="right") - 1
        iy = np.searchsorted(self.ys, y, side="right") - 1
        ix = np.clip(ix, 0, self.xs.size - 2)
        iy = np.clip(iy, 0, self.ys.size - 2)
        x0 = self.xs[ix]
        x1 = self.xs[ix + 1]
        y0 = self.ys[iy]
        y1 = self.ys[iy + 1]
        xi = (x - x0) / np.where(x1 - x0 == 0, 1.0, x1 - x0)
        eta = (y - y0) / np.where(y1 - y0 == 0, 1.0, y1 - y0)
        xi = np.clip(xi, 0.0, 1.0)
        eta = np.clip(eta, 0.0, 1.0)
        b00 = self.beta[iy, ix]
        b10 = self.beta[iy, ix + 1]
        b01 = self.beta[iy + 1, ix]
        b11 = self.beta[iy + 1, ix + 1]
        return (b00 * (1 - xi) * (1 - eta)
                + b10 * xi * (1 - eta)
                + b01 * (1 - xi) * eta
                + b11 * xi * eta)


# ---------------------------------------------------------------------------
# Segment integration
# ---------------------------------------------------------------------------


def path_lengths(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.linalg.norm(np.asarray(b, float) - np.asarray(a, float), axis=1)


def optical_depth_quad(a: np.ndarray, b: np.ndarray, field: SmokeField,
                       intervals: int, method: str = "simpson") -> np.ndarray:
    """Batched optical depth for P segments with uniform sampling in t.

    ``intervals`` is the number of sub-intervals (sample points = intervals+1).
    Simpson requires an even interval count; trapezoid accepts any.
    """
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    p_count = a.shape[0]
    n = int(intervals)
    if method == "simpson":
        if n % 2 == 1:
            n += 1
        t = np.linspace(0.0, 1.0, n + 1)
        pts = a[:, None, :] + t[None, :, None] * (b - a)[:, None, :]
        beta = field.beta_at(pts)
        weights = np.ones(n + 1)
        weights[1:-1:2] = 4.0
        weights[2:-1:2] = 2.0
        integral_t = np.sum(weights[None, :] * beta, axis=1) / (3.0 * n)
    elif method == "trapezoid":
        t = np.linspace(0.0, 1.0, n + 1)
        pts = a[:, None, :] + t[None, :, None] * (b - a)[:, None, :]
        beta = field.beta_at(pts)
        integral_t = (1.0 / n) * (
            0.5 * beta[:, 0] + beta[:, 1:-1].sum(axis=1) + 0.5 * beta[:, -1])
    else:
        raise ValueError(f"unknown integration method: {method}")
    return path_lengths(a, b) * integral_t


def transmittance_from_tau(tau: np.ndarray) -> np.ndarray:
    return np.exp(-np.maximum(np.asarray(tau, dtype=float), 0.0))


def exact_tau_segment(a: Sequence[float], b: Sequence[float],
                      field: SmokeField) -> tuple[float, set[tuple[int, int]]]:
    """Exact optical depth for one segment under the bilinear grid field.

    Splits the segment at every grid-line crossing; within each node cell the
    bilinear field restricted to the straight segment is quadratic in the
    local parameter, so its integral is evaluated exactly from the three
    values at lambda = 0, 1/2, 1.  Returns ``(tau, traversed_cells)`` where
    cells are ``(iy, ix)`` node-cell indices.
    """
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    delta = b - a
    ts = [0.0, 1.0]
    if abs(delta[0]) > 1e-14:
        for xg in field.xs:
            t = (float(xg) - a[0]) / delta[0]
            if 1e-12 < t < 1.0 - 1e-12:
                ts.append(float(t))
    if abs(delta[1]) > 1e-14:
        for yg in field.ys:
            t = (float(yg) - a[1]) / delta[1]
            if 1e-12 < t < 1.0 - 1e-12:
                ts.append(float(t))
    ts = sorted({round(t, 12) for t in ts})

    tau = 0.0
    cells: set[tuple[int, int]] = set()
    for k in range(len(ts) - 1):
        t0, t1 = ts[k], ts[k + 1]
        tm = 0.5 * (t0 + t1)
        pm = a + tm * delta
        ix = int(np.searchsorted(field.xs, pm[0], side="right") - 1)
        iy = int(np.searchsorted(field.ys, pm[1], side="right") - 1)
        ix = max(0, min(ix, field.xs.size - 2))
        iy = max(0, min(iy, field.ys.size - 2))
        cells.add((iy, ix))

        x0, x1 = float(field.xs[ix]), float(field.xs[ix + 1])
        y0, y1 = float(field.ys[iy]), float(field.ys[iy + 1])
        b00 = float(field.beta[iy, ix])
        b10 = float(field.beta[iy, ix + 1])
        b01 = float(field.beta[iy + 1, ix])
        b11 = float(field.beta[iy + 1, ix + 1])
        dx_cell = x1 - x0
        dy_cell = y1 - y0

        def beta_at_t(t: float) -> float:
            p = a + t * delta
            xi = (p[0] - x0) / dx_cell if dx_cell else 0.0
            eta = (p[1] - y0) / dy_cell if dy_cell else 0.0
            xi = min(1.0, max(0.0, xi))
            eta = min(1.0, max(0.0, eta))
            return (b00 * (1 - xi) * (1 - eta) + b10 * xi * (1 - eta)
                    + b01 * (1 - xi) * eta + b11 * xi * eta)

        q0 = beta_at_t(t0)
        qh = beta_at_t(0.5 * (t0 + t1))
        q1 = beta_at_t(t1)
        c2 = 2.0 * (q1 - 2.0 * qh + q0)
        c1 = q1 - q0 - c2
        c0 = q0
        integral_lambda = c0 + 0.5 * c1 + c2 / 3.0
        sub_length = float(np.linalg.norm(delta * (t1 - t0)))
        tau += sub_length * integral_lambda
    return max(tau, 0.0), cells


def exact_tau_batch(a: np.ndarray, b: np.ndarray,
                    field: SmokeField) -> tuple[np.ndarray, list[set[tuple[int, int]]]]:
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    taus = np.zeros(a.shape[0])
    cells_list: list[set[tuple[int, int]]] = []
    for i in range(a.shape[0]):
        tau, cells = exact_tau_segment(a[i], b[i], field)
        taus[i] = tau
        cells_list.append(cells)
    return taus, cells_list


def changed_cells(old: SmokeField, new_beta: np.ndarray) -> set[tuple[int, int]]:
    """Node cells whose bilinear field can change after a beta revision.

    A cell is marked when any of its four corner nodes changed.
    """
    changed_nodes = np.argwhere(np.abs(new_beta - old.beta) > 1e-12)
    cells: set[tuple[int, int]] = set()
    ny, nx = old.beta.shape
    for iy, ix in changed_nodes:
        for cy in (iy - 1, iy):
            for cx in (ix - 1, ix):
                if 0 <= cy < ny - 1 and 0 <= cx < nx - 1:
                    cells.add((int(cy), int(cx)))
    return cells


def path_is_dirty(traversed: set[tuple[int, int]], changed: set[tuple[int, int]]) -> bool:
    return bool(traversed & changed)
