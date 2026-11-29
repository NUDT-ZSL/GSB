"""Deterministic counter-based randomness for procedural studio textures.

All random material is derived from a 64-bit hash of an explicit coordinate
tuple ``(seed, layer, frame, ix, iy)``.  There is no shared mutable PRNG
stream, so block generation order and thread scheduling cannot influence the
result: re-rendering the same skin/frame always yields identical pixels.
"""

from __future__ import annotations

import numpy as np

_MASK64 = np.uint64(0xFFFFFFFFFFFFFFFF)
_UINT64_ONE = np.uint64(1)


def _u64(value: int) -> np.uint64:
    return np.uint64(value & _MASK64)


def splitmix64(key):
    """Apply the SplitMix64 mixing function to unsigned 64-bit inputs."""
    with np.errstate(over="ignore"):
        z = np.uint64(key) + np.uint64(0x9E3779B97F4A7C15)
        z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        return z ^ (z >> np.uint64(31))


def hash_unit(keys: np.ndarray) -> np.ndarray:
    """Map 64-bit keys to uniform float64 values in ``[0, 1)``."""
    mixed = splitmix64(keys)
    return (mixed >> np.uint64(11)).astype(np.float64) * np.float64(2.0 ** -53)


def stream_key(seed: int, layer: int, frame: int, ix: np.ndarray,
               iy: np.ndarray) -> np.ndarray:
    """Combine stream coordinates into a single 64-bit lattice key.

    Each coordinate is mixed independently before combination so nearby
    integer coordinates never alias into the same key.
    """
    base = splitmix64(_u64(seed))
    base = base ^ splitmix64(_u64(layer) + _UINT64_ONE)
    base = base ^ splitmix64(_u64(frame) + np.uint64(2))
    base = base ^ splitmix64(np.uint64(ix) + np.uint64(3))
    base = base ^ splitmix64(np.uint64(iy) + np.uint64(5))
    return base & _MASK64


def lattice_noise(seed: int, layer: int, frame: int, gx: np.ndarray,
                  gy: np.ndarray) -> np.ndarray:
    """Scalar white-noise value in ``[0, 1)`` for an integer lattice node."""
    return hash_unit(stream_key(seed, layer, frame, gx, gy))


def gradient(seed: int, layer: int, frame: int, gx: np.ndarray,
             gy: np.ndarray):
    """Deterministic 2-D unit gradient vector for an integer lattice node."""
    key_a = stream_key(seed, layer, frame, gx, gy)
    key_b = stream_key(seed, layer, frame, gx + np.uint64(17),
                       gy + np.uint64(29))
    angle = hash_unit(key_a) * (2.0 * np.pi)
    radius = np.sqrt(hash_unit(key_b) * 0.75 + 0.25)
    return np.cos(angle) * radius, np.sin(angle) * radius


def _smoothstep(t: np.ndarray) -> np.ndarray:
    return t * t * (3.0 - 2.0 * t)


def value_noise_2d(seed: int, layer: int, frame: int, x: np.ndarray,
                   y: np.ndarray) -> np.ndarray:
    """Bilinearly interpolated value noise sampled at float coordinates."""
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = _smoothstep(x - x0)
    fy = _smoothstep(y - y0)

    def node(dx: int, dy: int) -> np.ndarray:
        return lattice_noise(seed, layer, frame,
                             (x0 + dx).astype(np.uint64),
                             (y0 + dy).astype(np.uint64))

    v00 = node(0, 0)
    v10 = node(1, 0)
    v01 = node(0, 1)
    v11 = node(1, 1)
    top = v00 + (v10 - v00) * fx
    bottom = v01 + (v11 - v01) * fx
    return top + (bottom - top) * fy


def gradient_noise_2d(seed: int, layer: int, frame: int, x: np.ndarray,
                      y: np.ndarray) -> np.ndarray:
    """Perlin-style gradient noise in roughly ``[-1, 1]``."""
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = x - x0
    fy = y - y0
    ux = _smoothstep(fx)
    uy = _smoothstep(fy)
    ux0 = x0.astype(np.uint64)
    uy0 = y0.astype(np.uint64)
    ux1 = (x0 + 1).astype(np.uint64)
    uy1 = (y0 + 1).astype(np.uint64)

    total = np.zeros_like(x, dtype=np.float64)
    corners = ((ux0, uy0, fx, fy), (ux1, uy0, fx - 1.0, fy),
               (ux0, uy1, fx, fy - 1.0), (ux1, uy1, fx - 1.0, fy - 1.0))
    weights = ((1.0 - ux) * (1.0 - uy), ux * (1.0 - uy),
               (1.0 - ux) * uy, ux * uy)
    for (cx, cy, ox, oy), weight in zip(corners, weights):
        gx, gy = gradient(seed, layer, frame, cx, cy)
        total = total + weight * (gx * ox + gy * oy)
    return total * 1.5
