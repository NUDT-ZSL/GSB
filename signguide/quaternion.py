from __future__ import annotations

import numpy as np


EPSILON = 1e-12


def normalize(quaternion: np.ndarray) -> np.ndarray:
    value = np.asarray(quaternion, dtype=np.float64)
    norm = float(np.linalg.norm(value))
    if norm <= EPSILON:
        raise ValueError("cannot normalize a zero quaternion")
    return value / norm


def multiply(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    lw, lx, ly, lz = np.asarray(left, dtype=np.float64)
    rw, rx, ry, rz = np.asarray(right, dtype=np.float64)
    return np.array(
        [
            lw * rw - lx * rx - ly * ry - lz * rz,
            lw * rx + lx * rw + ly * rz - lz * ry,
            lw * ry - lx * rz + ly * rw + lz * rx,
            lw * rz + lx * ry - ly * rx + lz * rw,
        ],
        dtype=np.float64,
    )


def conjugate(quaternion: np.ndarray) -> np.ndarray:
    w, x, y, z = np.asarray(quaternion, dtype=np.float64)
    return np.array([w, -x, -y, -z], dtype=np.float64)


def rotate_vector(quaternion: np.ndarray, vector: np.ndarray) -> np.ndarray:
    q = normalize(quaternion)
    v = np.asarray(vector, dtype=np.float64)
    qv = q[1:]
    cross = np.cross(qv, v)
    return v + 2.0 * (q[0] * cross + np.cross(qv, cross))


def slerp(left: np.ndarray, right: np.ndarray, amount: float) -> np.ndarray:
    """Shortest-arc, normalized spherical linear interpolation."""

    q0 = normalize(left)
    q1 = normalize(right)
    dot = float(np.dot(q0, q1))
    if dot < 0.0:
        q1 = -q1
        dot = -dot
    dot = min(1.0, max(-1.0, dot))
    if 1.0 - dot <= 1e-12:
        return normalize(q0 + (q1 - q0) * amount)
    angle = np.arccos(dot)
    sine = np.sin(angle)
    return normalize(np.sin((1.0 - amount) * angle) / sine * q0 + np.sin(amount * angle) / sine * q1)


def axis_angle(axis: str, degrees: float) -> np.ndarray:
    radians = np.deg2rad(degrees)
    half = radians / 2.0
    component = np.zeros(3, dtype=np.float64)
    component[{"x": 0, "y": 1, "z": 2}[axis]] = 1.0
    return np.concatenate(([np.cos(half)], np.sin(half) * component))


def from_euler_xyz(degrees: tuple[float, float, float]) -> np.ndarray:
    qx = axis_angle("x", degrees[0])
    qy = axis_angle("y", degrees[1])
    qz = axis_angle("z", degrees[2])
    return normalize(multiply(multiply(qz, qy), qx))

