"""Geometrical optics: bilateral Snell refraction, critical angle, Fresnel.

All vectors are unit ``float64`` arrays; normals are the stored outward face
normals and the refraction helper flips them as needed for the side hit.
Refractive indices and absorption parameters are dimensionless (lengths are
in millimetres with a reference length of 1 mm, so ``kappa = alpha[1/mm]*1mm``).
"""
from __future__ import annotations

import math

import numpy as np

EPS = 1e-12


def normalize(v: np.ndarray, axis: int = -1) -> np.ndarray:
    v = np.asarray(v, dtype=np.float64)
    n = np.linalg.norm(v, axis=axis, keepdims=True)
    return v / np.maximum(n, 1e-300)


def critical_angle_deg(n_incident: float, n_transmit: float) -> float | None:
    """Critical angle for going from ``n_incident`` to ``n_transmit``.

    Returns ``None`` when total internal reflection is impossible
    (``n_incident <= n_transmit``).
    """
    if n_incident > n_transmit + 1e-15:
        return math.degrees(math.asin(min(1.0, n_transmit / n_incident)))
    return None


def fresnel_unpolarized(cos_i: float, cos_t: float, n1: float, n2: float) -> tuple[float, float]:
    """Unpolarized Fresnel reflectance/transmittance at a dielectric interface.

    ``cos_i``/``cos_t`` are cosines of the incidence/transmission angles measured
    against the normal pointing into the incident medium.  Absorption is handled
    separately by Beer-Lambert bulk attenuation.
    """
    cos_i = min(1.0, max(-1.0, float(cos_i)))
    if cos_t is None or cos_t <= 0.0:
        return 1.0, 0.0
    ci = max(cos_i, EPS)
    ct = max(cos_t, EPS)
    rs = (n1 * ci - n2 * ct) / (n1 * ci + n2 * ct)
    rp = (n2 * ci - n1 * ct) / (n2 * ci + n1 * ct)
    reflectance = 0.5 * (rs * rs + rp * rp)
    reflectance = min(1.0, max(0.0, reflectance))
    return reflectance, 1.0 - reflectance


def reflect_direction(d: np.ndarray, n: np.ndarray) -> np.ndarray:
    """Specular reflection of propagation vector ``d`` about normal ``n``."""
    return d - 2.0 * float(np.dot(d, n)) * n


def refract_glsl(d: np.ndarray, n_face: np.ndarray, n1: float, n2: float) -> dict:
    """Snell refraction using the vector form used by the kernel.

    ``n_face`` is the stored geometric normal (any orientation); the routine
    selects the normal pointing against the incident ray.  Returns a dict with
    ``tir``, ``out_dir`` (zero vector on TIR), angles and cosines.
    """
    d = normalize(np.asarray(d, dtype=np.float64))
    n0 = normalize(np.asarray(n_face, dtype=np.float64))
    if float(np.dot(d, n0)) > 0.0:
        n = -n0
    else:
        n = n0
    cos_i = min(1.0, max(-1.0, -float(np.dot(d, n))))
    eta = n1 / n2
    sin_i2 = max(0.0, 1.0 - cos_i * cos_i)
    k = 1.0 - eta * eta * sin_i2
    theta_i = math.degrees(math.acos(cos_i))
    theta_c = critical_angle_deg(n1, n2)
    if k < -1e-12 or (n1 > n2 and theta_c is not None and theta_i > theta_c + 1e-9):
        return {
            "tir": True,
            "out_dir": np.zeros(3, dtype=np.float64),
            "cos_i": cos_i,
            "cos_t": 0.0,
            "sin_i2": sin_i2,
            "theta_i_deg": theta_i,
            "theta_t_deg": None,
            "theta_c_deg": theta_c,
            "eta": eta,
            "normal_used": n,
        }
    k = max(0.0, k)
    cos_t = math.sqrt(k)
    out = eta * d - (eta * (-cos_i) + cos_t) * n
    out = normalize(out)
    theta_t = math.degrees(math.acos(min(1.0, max(-1.0, float(-np.dot(out, n))))))
    return {
        "tir": False,
        "out_dir": out,
        "cos_i": cos_i,
        "cos_t": cos_t,
        "sin_i2": sin_i2,
        "theta_i_deg": theta_i,
        "theta_t_deg": theta_t,
        "theta_c_deg": theta_c,
        "eta": eta,
        "normal_used": n,
    }


def refract_angle_form(d: np.ndarray, n_face: np.ndarray, n1: float, n2: float) -> np.ndarray:
    """Independent angle/tangent-basis Snell implementation used by truth/verify.

    Algebraically equivalent to :func:`refract_glsl` but written from
    ``theta_i -> theta_t`` and the in-plane tangent decomposition.
    """
    d = normalize(np.asarray(d, dtype=np.float64))
    n0 = normalize(np.asarray(n_face, dtype=np.float64))
    n = -n0 if float(np.dot(d, n0)) > 0.0 else n0
    cos_i = min(1.0, max(-1.0, -float(np.dot(d, n))))
    sin_i = math.sqrt(max(0.0, 1.0 - cos_i * cos_i))
    eta = n1 / n2
    sin_t = eta * sin_i
    if sin_t >= 1.0 - 1e-15:
        raise ValueError("TIR: no transmitted direction")
    cos_t = math.sqrt(max(0.0, 1.0 - sin_t * sin_t))
    tangent = d + cos_i * n
    t_len = float(np.linalg.norm(tangent))
    if t_len < 1e-14:
        return -n.copy()
    tangent = tangent / t_len
    return normalize(-cos_t * n + sin_t * tangent)


def beer_transmittance(kappa_dimensionless: float, length_mm: float) -> float:
    """Bulk absorption ``exp(-kappa * L / L_ref)`` with ``L_ref = 1 mm``."""
    return math.exp(-max(0.0, float(kappa_dimensionless)) * max(0.0, float(length_mm)))
