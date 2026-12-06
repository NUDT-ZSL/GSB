from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np


def _bezier_terms(t: float, degree: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    t = float(t)
    value = np.zeros(degree + 1)
    first = np.zeros(degree + 1)
    second = np.zeros(degree + 1)
    for index in range(degree + 1):
        coefficient = math.comb(degree, index)
        value[index] = coefficient * t**index * (1.0 - t) ** (degree - index)
        if index > 0:
            first[index] += coefficient * index * t ** (index - 1) * (1.0 - t) ** (degree - index)
        if index < degree:
            first[index] -= coefficient * (degree - index) * t**index * (1.0 - t) ** (degree - index - 1)
        if index > 1:
            second[index] += coefficient * index * (index - 1) * t ** (index - 2) * (1.0 - t) ** (degree - index)
        if 1 <= index <= degree - 1:
            second[index] -= (
                coefficient * 2.0 * index * (degree - index) * t ** (index - 1) * (1.0 - t) ** (degree - index - 1)
            )
        if index < degree - 1:
            second[index] += (
                coefficient
                * (degree - index)
                * (degree - index - 1)
                * t**index
                * (1.0 - t) ** (degree - index - 2)
            )
    return value, first, second


def _bezier_matrix(t: np.ndarray, degree: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    t = np.asarray(t, dtype=np.float64)
    value = np.zeros((len(t), degree + 1), dtype=np.float64)
    first = np.zeros_like(value)
    second = np.zeros_like(value)
    for index in range(degree + 1):
        coefficient = math.comb(degree, index)
        value[:, index] = coefficient * t**index * (1.0 - t) ** (degree - index)
        if index > 0:
            first[:, index] += coefficient * index * t ** (index - 1) * (1.0 - t) ** (degree - index)
        if index < degree:
            first[:, index] -= coefficient * (degree - index) * t**index * (1.0 - t) ** (degree - index - 1)
        if index > 1:
            second[:, index] += coefficient * index * (index - 1) * t ** (index - 2) * (1.0 - t) ** (degree - index)
        if 1 <= index <= degree - 1:
            second[:, index] -= (
                coefficient * 2.0 * index * (degree - index) * t ** (index - 1) * (1.0 - t) ** (degree - index - 1)
            )
        if index < degree - 1:
            second[:, index] += (
                coefficient
                * (degree - index)
                * (degree - index - 1)
                * t**index
                * (1.0 - t) ** (degree - index - 2)
            )
    return value, first, second


@dataclass(frozen=True)
class SurfaceDerivatives:
    position: np.ndarray
    du: np.ndarray
    dv: np.ndarray
    duu: np.ndarray
    duv: np.ndarray
    dvv: np.ndarray


class BezierSurface:
    """Tensor-product Bezier surface with analytic first/second derivatives."""

    def __init__(self, control_grid: np.ndarray, degree_u: int = 4, degree_v: int = 4):
        control = np.asarray(control_grid, dtype=np.float64)
        if control.shape != (degree_u + 1, degree_v + 1, 3):
            raise ValueError(f"control grid shape {control.shape} does not match degrees ({degree_u}, {degree_v})")
        self.control = control
        self.degree_u = int(degree_u)
        self.degree_v = int(degree_v)

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> "BezierSurface":
        surface = config["surface"]
        return cls(
            np.asarray(surface["control_grid"], dtype=np.float64),
            int(surface.get("u_degree", 4)),
            int(surface.get("v_degree", 4)),
        )

    def derivatives(self, u: float, v: float) -> SurfaceDerivatives:
        bu, du, duu = _bezier_terms(u, self.degree_u)
        bv, dv, dvv = _bezier_terms(v, self.degree_v)

        def evaluate(pu: np.ndarray, pv: np.ndarray) -> np.ndarray:
            return np.einsum("i,j,ijk->k", pu, pv, self.control)

        return SurfaceDerivatives(
            position=evaluate(bu, bv),
            du=evaluate(du, bv),
            dv=evaluate(bu, dv),
            duu=evaluate(duu, bv),
            duv=evaluate(du, dv),
            dvv=evaluate(bu, dvv),
        )

    def evaluate(self, uv: np.ndarray) -> np.ndarray:
        points = np.asarray(uv, dtype=np.float64)
        if points.ndim != 2 or points.shape[1] != 2:
            raise ValueError("uv must have shape (N, 2)")
        u_basis = _bezier_matrix(points[:, 0], self.degree_u)[0]
        v_basis = _bezier_matrix(points[:, 1], self.degree_v)[0]
        return np.einsum("ni,nj,ijk->nk", u_basis, v_basis, self.control)

    def normals(self, uv: np.ndarray) -> np.ndarray:
        points = np.asarray(uv, dtype=np.float64)
        if len(points) == 0:
            return np.empty((0, 3), dtype=np.float64)
        bu, du, _ = _bezier_matrix(points[:, 0], self.degree_u)
        bv, dv, _ = _bezier_matrix(points[:, 1], self.degree_v)
        tangent_u = np.einsum("ni,nj,ijk->nk", du, bv, self.control)
        tangent_v = np.einsum("ni,nj,ijk->nk", bu, dv, self.control)
        normal = np.cross(tangent_u, tangent_v)
        lengths = np.linalg.norm(normal, axis=1)
        result = normal / np.maximum(lengths[:, None], 1e-15)
        result[lengths <= 1e-15] = np.array([0.0, 0.0, 1.0])
        return result

    def curvatures(self, uv: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Return k1, k2, |k|max, H and K for each parameter point.

        The first two values follow the deterministic ``numpy.linalg.eig``
        branch used when the sample truth was generated.
        """
        points = np.asarray(uv, dtype=np.float64)
        count = len(points)
        k1 = np.empty(count)
        k2 = np.empty(count)
        maximum = np.empty(count)
        mean = np.empty(count)
        gaussian = np.empty(count)
        for index, (u, v) in enumerate(points):
            d = self.derivatives(float(u), float(v))
            normal = np.cross(d.du, d.dv)
            normal /= np.linalg.norm(normal)
            e = float(d.du @ d.du)
            f = float(d.du @ d.dv)
            g = float(d.dv @ d.dv)
            ell = float(normal @ d.duu)
            m = float(normal @ d.duv)
            n = float(normal @ d.dvv)
            first = np.array([[e, f], [f, g]], dtype=np.float64)
            second = np.array([[ell, m], [m, n]], dtype=np.float64)
            shape = np.linalg.solve(first, second)
            eigenvalues = np.linalg.eig(shape)[0].real
            value_a, value_b = float(eigenvalues[0]), float(eigenvalues[1])
            k1[index] = value_a
            k2[index] = value_b
            maximum[index] = max(abs(value_a), abs(value_b))
            mean[index] = 0.5 * (value_a + value_b)
            gaussian[index] = value_a * value_b
        return k1, k2, maximum, mean, gaussian

    def uv_to_flatten(self, uv: np.ndarray, mapping: dict[str, Any]) -> np.ndarray:
        points = np.asarray(uv, dtype=np.float64)
        u_min = float(mapping.get("u_min", 0.0))
        u_max = float(mapping.get("u_max", 1.0))
        v_min = float(mapping.get("v_min", 0.0))
        v_max = float(mapping.get("v_max", 1.0))
        x_min = float(mapping["flat_x_min_mm"])
        x_max = float(mapping["flat_x_max_mm"])
        y_min = float(mapping["flat_y_min_mm"])
        y_max = float(mapping["flat_y_max_mm"])
        flat = np.empty_like(points)
        flat[:, 0] = x_min + (points[:, 0] - u_min) / (u_max - u_min) * (x_max - x_min)
        flat[:, 1] = y_min + (points[:, 1] - v_min) / (v_max - v_min) * (y_max - y_min)
        return flat


def regular_sample_grid(config: dict[str, Any]) -> dict[str, np.ndarray]:
    grid = config["sampling_grid"]
    u_steps = int(grid.get("u_samples", 33))
    v_steps = int(grid.get("v_samples", 21))
    u = np.linspace(0.0, 1.0, u_steps)
    v = np.linspace(0.0, 1.0, v_steps)
    vv, uu = np.meshgrid(v, u, indexing="ij")
    uv = np.column_stack([uu.ravel(), vv.ravel()])
    surface = BezierSurface.from_config(config)
    positions = surface.evaluate(uv)
    normals = surface.normals(uv)
    k1, k2, kmax, _mean, _gaussian = surface.curvatures(uv)
    return {
        "uv": uv,
        "positions": positions,
        "normals": normals,
        "k1": k1,
        "k2": k2,
        "kmax": kmax,
    }


def triangulate_parametric_points(
    surface: BezierSurface,
    u_resolution: int,
    v_resolution: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Create a regular triangulation for OBJ/debug output."""
    u = np.linspace(0.0, 1.0, u_resolution)
    v = np.linspace(0.0, 1.0, v_resolution)
    vv, uu = np.meshgrid(v, u, indexing="ij")
    uv = np.column_stack([uu.ravel(), vv.ravel()])
    positions = surface.evaluate(uv)
    normals = surface.normals(uv)
    faces = []
    for j in range(v_resolution - 1):
        for i in range(u_resolution - 1):
            a = j * u_resolution + i
            b = a + 1
            c = a + u_resolution
            d = c + 1
            faces.append([a, b, d])
            faces.append([a, d, c])
    return uv, positions, normals, np.asarray(faces, dtype=np.int64)
