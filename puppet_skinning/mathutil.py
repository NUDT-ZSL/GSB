"""Small, dependency-light rigid transform and dual quaternion helpers.

Quaternions use scalar-first order: ``[w, x, y, z]``.  Homogeneous
transforms are 4x4 column-vector matrices, so ``M @ [x, y, z, 1]`` maps
points.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

IDENTITY_QUAT = np.array([1.0, 0.0, 0.0, 0.0], dtype=float)


def normalize_quat(q: np.ndarray) -> np.ndarray:
    q = np.asarray(q, dtype=float).reshape(4)
    n = float(np.linalg.norm(q))
    if n < 1e-12:
        raise ValueError("cannot normalize a zero quaternion")
    return q / n


def quat_conj(q: np.ndarray) -> np.ndarray:
    q = np.asarray(q, dtype=float).reshape(4)
    return np.array([q[0], -q[1], -q[2], -q[3]], dtype=float)


def quat_mul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    a = np.asarray(a, dtype=float).reshape(4)
    b = np.asarray(b, dtype=float).reshape(4)
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array(
        [
            aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
        ],
        dtype=float,
    )


def quat_from_axis_angle(axis: np.ndarray, angle_rad: float) -> np.ndarray:
    axis = np.asarray(axis, dtype=float).reshape(3)
    n = float(np.linalg.norm(axis))
    if n < 1e-12:
        return IDENTITY_QUAT.copy()
    axis = axis / n
    half = 0.5 * float(angle_rad)
    s = math.sin(half)
    return np.array([math.cos(half), axis[0] * s, axis[1] * s, axis[2] * s], dtype=float)


def quat_rotate(q: np.ndarray, v: np.ndarray) -> np.ndarray:
    q = normalize_quat(q)
    v = np.asarray(v, dtype=float)
    u = q[1:]
    w = float(q[0])
    t = 2.0 * np.cross(u, v)
    return v + w * t + np.cross(u, t)


def quat_to_matrix(q: np.ndarray) -> np.ndarray:
    q = normalize_quat(q)
    w, x, y, z = q
    return np.array(
        [
            [1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)],
            [2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)],
            [2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)],
        ],
        dtype=float,
    )


def quat_from_matrix(matrix: np.ndarray) -> np.ndarray:
    """Convert a proper rotation matrix to a scalar-first unit quaternion."""
    m = np.asarray(matrix, dtype=float)[:3, :3]
    trace = float(np.trace(m))
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * s
        x = (m[2, 1] - m[1, 2]) / s
        y = (m[0, 2] - m[2, 0]) / s
        z = (m[1, 0] - m[0, 1]) / s
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2.0
        w = (m[2, 1] - m[1, 2]) / s
        x = 0.25 * s
        y = (m[0, 1] + m[1, 0]) / s
        z = (m[0, 2] + m[2, 0]) / s
    elif m[1, 1] > m[2, 2]:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2.0
        w = (m[0, 2] - m[2, 0]) / s
        x = (m[0, 1] + m[1, 0]) / s
        y = 0.25 * s
        z = (m[1, 2] + m[2, 1]) / s
    else:
        s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2.0
        w = (m[1, 0] - m[0, 1]) / s
        x = (m[0, 2] + m[2, 0]) / s
        y = (m[1, 2] + m[2, 1]) / s
        z = 0.25 * s
    return normalize_quat(np.array([w, x, y, z], dtype=float))


def transform_matrix(q: np.ndarray, t: np.ndarray) -> np.ndarray:
    m = np.eye(4, dtype=float)
    m[:3, :3] = quat_to_matrix(q)
    m[:3, 3] = np.asarray(t, dtype=float).reshape(3)
    return m


def inverse_rigid_matrix(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=float)
    r = m[:3, :3]
    t = m[:3, 3]
    out = np.eye(4, dtype=float)
    out[:3, :3] = r.T
    out[:3, 3] = -r.T @ t
    return out


def transform_point(m: np.ndarray, p: np.ndarray) -> np.ndarray:
    p = np.asarray(p, dtype=float)
    return m[:3, :3] @ p + m[:3, 3]


def transform_normal(m: np.ndarray, n: np.ndarray) -> np.ndarray:
    n = np.asarray(n, dtype=float)
    v = m[:3, :3] @ n
    length = float(np.linalg.norm(v))
    return v / length if length > 1e-12 else n.copy()


def safe_normalize(v: np.ndarray, fallback: np.ndarray | None = None) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    n = float(np.linalg.norm(v))
    if n > 1e-12:
        return v / n
    if fallback is None:
        return np.zeros_like(v)
    return np.asarray(fallback, dtype=float).copy()


@dataclass(frozen=True)
class DualQuaternion:
    real: np.ndarray
    dual: np.ndarray

    def normalized(self) -> "DualQuaternion":
        n = float(np.linalg.norm(self.real))
        if n < 1e-12:
            return DualQuaternion(IDENTITY_QUAT.copy(), np.zeros(4, dtype=float))
        real = self.real / n
        dual = self.dual / n
        # For a unit dual quaternion the dual part must be orthogonal to
        # the real part.  Re-projecting removes accumulated round-off.
        dual = dual - real * float(np.dot(real, dual))
        return DualQuaternion(real, dual)


def dual_quaternion_from_rigid(q: np.ndarray, t: np.ndarray) -> DualQuaternion:
    q = normalize_quat(q)
    t = np.asarray(t, dtype=float).reshape(3)
    pure_t = np.array([0.0, t[0], t[1], t[2]], dtype=float)
    dual = 0.5 * quat_mul(pure_t, q)
    return DualQuaternion(q, dual)


def blend_dual_quaternions(
    weights: np.ndarray, dual_quaternions: list[DualQuaternion]
) -> DualQuaternion:
    real = np.zeros(4, dtype=float)
    dual = np.zeros(4, dtype=float)
    for w, dq in zip(weights, dual_quaternions):
        real += float(w) * dq.real
        dual += float(w) * dq.dual
    return DualQuaternion(real, dual).normalized()


def dual_quaternion_transform_point(dq: DualQuaternion, p: np.ndarray) -> np.ndarray:
    dq = dq.normalized()
    rotated = quat_rotate(dq.real, p)
    translation = 2.0 * quat_mul(dq.dual, quat_conj(dq.real))[1:]
    return rotated + translation


def dual_quaternion_rotate_normal(dq: DualQuaternion, n: np.ndarray) -> np.ndarray:
    dq = dq.normalized()
    return quat_rotate(dq.real, n)


def decompose_skinning_matrix(m: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(rotation_quat, translation)`` for a rigid 4x4 matrix."""
    m = np.asarray(m, dtype=float)
    q = quat_from_matrix(m[:3, :3])
    t = m[:3, 3].copy()
    return q, t


def rotation_angle_deg(q_from: np.ndarray, q_to: np.ndarray) -> float:
    """Smallest signed-ish angle between two orientations, in degrees."""
    q0 = normalize_quat(q_from)
    q1 = normalize_quat(q_to)
    dot = abs(float(np.dot(q0, q1)))
    dot = min(1.0, max(-1.0, dot))
    return math.degrees(2.0 * math.acos(dot))

