from __future__ import annotations

import math
from typing import Iterable

import numpy as np


def clamped_knots(control_count: int, degree: int) -> np.ndarray:
    """Return a clamped uniform knot vector on [0, 1]."""
    if control_count <= degree:
        raise ValueError("control_count must be greater than degree")
    interior_count = control_count - degree - 1
    interior = (
        np.linspace(0.0, 1.0, interior_count + 2)[1:-1]
        if interior_count
        else np.array([], dtype=float)
    )
    return np.concatenate(
        [
            np.zeros(degree + 1, dtype=float),
            interior,
            np.ones(degree + 1, dtype=float),
        ]
    )


def greville_abscissae(knots: np.ndarray, degree: int) -> np.ndarray:
    n = len(knots) - degree - 1
    return np.array(
        [np.mean(knots[i + 1 : i + degree + 1]) for i in range(n)],
        dtype=float,
    )


def find_span(knots: np.ndarray, degree: int, parameter: float) -> int:
    n = len(knots) - degree - 2
    if parameter <= knots[degree]:
        return degree
    if parameter >= knots[n + 1]:
        return n
    low = degree
    high = n + 1
    mid = (low + high) // 2
    while parameter >= knots[mid + 1] or parameter < knots[mid]:
        if parameter < knots[mid]:
            high = mid
        else:
            low = mid
        mid = (low + high) // 2
    return mid


def basis_values(
    knots: np.ndarray, degree: int, parameter: float, span: int | None = None
) -> np.ndarray:
    """Evaluate all nonzero B-spline basis functions, padded with zeros."""
    n = len(knots) - degree - 1
    result = np.zeros(n, dtype=float)
    if span is None:
        span = find_span(knots, degree, parameter)
    local = np.zeros(degree + 1, dtype=float)
    local[0] = 1.0
    left = np.zeros(degree + 1, dtype=float)
    right = np.zeros(degree + 1, dtype=float)
    for j in range(1, degree + 1):
        left[j] = parameter - knots[span + 1 - j]
        right[j] = knots[span + j] - parameter
        saved = 0.0
        for r in range(j):
            denom = right[r + 1] + left[j - r]
            temp = 0.0 if abs(denom) < 1.0e-15 else local[r] / denom
            local[r] = saved + right[r + 1] * temp
            saved = left[j - r] * temp
        local[j] = saved
    result[span - degree : span + 1] = local
    return result


def basis_derivatives(
    knots: np.ndarray, degree: int, parameter: float, order: int = 2
) -> np.ndarray:
    """Return derivatives d^k N_i(t), k=0..order, as an (order+1, n) array."""
    if degree < order:
        raise ValueError("degree must be >= derivative order")
    n = len(knots) - degree - 1
    span = find_span(knots, degree, parameter)
    b0 = basis_values(knots, degree, parameter, span)
    values = np.zeros((order + 1, n), dtype=float)
    values[0] = b0
    if order >= 1:
        bm1 = basis_values(knots, degree - 1, parameter)
        first = np.zeros(n, dtype=float)
        for i in range(n):
            denom_a = knots[i + degree] - knots[i]
            denom_b = knots[i + degree + 1] - knots[i + 1]
            term_a = bm1[i] / denom_a if abs(denom_a) > 1.0e-15 else 0.0
            term_b = bm1[i + 1] / denom_b if abs(denom_b) > 1.0e-15 else 0.0
            first[i] = degree * (term_a - term_b)
        values[1] = first
    if order >= 2:
        bm2 = basis_values(knots, degree - 2, parameter)
        dbm1 = np.zeros(n, dtype=float)
        second = np.zeros(n, dtype=float)
        lower_degree = degree - 1
        for i in range(n):
            denom_a = knots[i + lower_degree] - knots[i]
            denom_b = knots[i + lower_degree + 1] - knots[i + 1]
            term_a = bm2[i] / denom_a if abs(denom_a) > 1.0e-15 else 0.0
            term_b = bm2[i + 1] / denom_b if abs(denom_b) > 1.0e-15 else 0.0
            dbm1[i] = lower_degree * (term_a - term_b)
        for i in range(n):
            denom_a = knots[i + degree] - knots[i]
            denom_b = knots[i + degree + 1] - knots[i + 1]
            term_a = dbm1[i] / denom_a if abs(denom_a) > 1.0e-15 else 0.0
            term_b = dbm1[i + 1] / denom_b if abs(denom_b) > 1.0e-15 else 0.0
            second[i] = degree * (term_a - term_b)
        values[2] = second
    if order > 2:
        raise NotImplementedError("only derivatives through second order are supported")
    return values


def evaluate_curve(
    control_points: np.ndarray,
    knots: np.ndarray,
    degree: int,
    parameter: float | Iterable[float],
) -> np.ndarray:
    params = np.atleast_1d(np.asarray(parameter, dtype=float))
    out = np.empty((len(params), 3), dtype=float)
    for index, value in enumerate(params):
        if value < 0.0 or value > 1.0:
            raise ValueError("curve parameter outside [0, 1]")
        basis = basis_values(knots, degree, float(value))
        out[index] = basis @ control_points
    return out[0] if np.ndim(parameter) == 0 else out


def curve_derivatives(
    control_points: np.ndarray,
    knots: np.ndarray,
    degree: int,
    parameter: float,
) -> tuple[np.ndarray, np.ndarray]:
    b = basis_derivatives(knots, degree, parameter, order=1)
    point = b[0] @ control_points
    tangent = b[1] @ control_points
    return point, tangent


def surface_derivatives(
    control_points: np.ndarray,
    knot_u: np.ndarray,
    knot_v: np.ndarray,
    degree_u: int,
    degree_v: int,
    u: float,
    v: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return S, Su, Sv, Suu, Suv, Svv of a tensor-product B-spline surface."""
    bu = basis_derivatives(knot_u, degree_u, u, order=2)
    bv = basis_derivatives(knot_v, degree_v, v, order=2)
    s = np.einsum("i,j,ijc->c", bu[0], bv[0], control_points)
    su = np.einsum("i,j,ijc->c", bu[1], bv[0], control_points)
    sv = np.einsum("i,j,ijc->c", bu[0], bv[1], control_points)
    suu = np.einsum("i,j,ijc->c", bu[2], bv[0], control_points)
    suv = np.einsum("i,j,ijc->c", bu[1], bv[1], control_points)
    svv = np.einsum("i,j,ijc->c", bu[0], bv[2], control_points)
    return s, su, sv, suu, suv, svv


def safe_normal(su: np.ndarray, sv: np.ndarray) -> np.ndarray:
    normal = np.cross(su, sv)
    length = np.linalg.norm(normal)
    if length < 1.0e-14:
        return np.array([0.0, 0.0, 1.0])
    return normal / length


def principal_curvatures(
    su: np.ndarray,
    sv: np.ndarray,
    suu: np.ndarray,
    suv: np.ndarray,
    svv: np.ndarray,
) -> tuple[float, float, float, float, np.ndarray, np.ndarray]:
    """Return k1, k2, k_min, k_max, and principal directions (3D)."""
    normal = safe_normal(su, sv)
    e = float(np.dot(su, su))
    f = float(np.dot(su, sv))
    g = float(np.dot(sv, sv))
    l = float(np.dot(normal, suu))
    m = float(np.dot(normal, suv))
    n = float(np.dot(normal, svv))
    metric = np.array([[e, f], [f, g]], dtype=float)
    shape = np.array([[l, m], [m, n]], dtype=float)
    denominator = e * g - f * f
    if denominator < 1.0e-14:
        tangent_u = su / max(np.linalg.norm(su), 1.0e-14)
        tangent_v = sv / max(np.linalg.norm(sv), 1.0e-14)
        return 0.0, 0.0, 0.0, 0.0, tangent_u, tangent_v
    operator = np.linalg.solve(metric, shape)
    eigenvalues, eigenvectors = np.linalg.eig(operator)
    order = np.argsort(np.real(eigenvalues))
    eigenvectors = np.real(eigenvectors[:, order])
    eigenvalues = np.real(eigenvalues[order])
    directions = []
    for column in range(2):
        du, dv = eigenvectors[:, column]
        direction = su * du + sv * dv
        length = np.linalg.norm(direction)
        if length < 1.0e-14:
            direction = su if column == 0 else sv
            length = max(np.linalg.norm(direction), 1.0e-14)
        directions.append(direction / length)
    k_min, k_max = eigenvalues
    return (
        float(eigenvalues[1]),
        float(eigenvalues[0]),
        float(k_min),
        float(k_max),
        directions[1],
        directions[0],
    )


def chord_error_at(actual: np.ndarray, linear: np.ndarray) -> float:
    return float(math.dist(actual, linear))
