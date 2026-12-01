"""Small deterministic 2-D two-bone inverse kinematics shared by the
generator (to build anatomically consistent arm poses) and the tracker
(to reconstruct elbow joints from shoulder anchors and hand observations).

Coordinates are image pixels with x pointing right and y pointing down.
"""

from __future__ import annotations

import numpy as np


def ik_two_bone(shoulder: np.ndarray, wrist: np.ndarray,
                upper_length: float, fore_length: float,
                previous_elbow: np.ndarray | None = None,
                prefer_dir: tuple[float, float] = (1.0, 0.4)
                ) -> np.ndarray:
    """Return the elbow position for a two-bone chain ``S -> E -> W``.

    The elbow is the intersection of circles around ``S`` (radius
    ``upper_length``) and ``W`` (radius ``fore_length``). When
    ``previous_elbow`` is given the solution closest to it is chosen
    (temporal branch continuity); otherwise the solution most aligned with
    ``prefer_dir`` (relative to the shoulder) is chosen.
    """
    s = np.asarray(shoulder, dtype=np.float64)
    w = np.asarray(wrist, dtype=np.float64)
    delta = w - s
    dist = float(np.hypot(delta[0], delta[1]))
    reach_min = abs(upper_length - fore_length) + 1e-3
    reach_max = upper_length + fore_length - 1e-3
    dist = float(np.clip(dist, reach_min, reach_max))
    phi = np.arctan2(delta[1], delta[0])
    cos_alpha = ((upper_length ** 2 + dist ** 2 - fore_length ** 2)
                 / (2.0 * upper_length * dist))
    alpha = float(np.arccos(np.clip(cos_alpha, -1.0, 1.0)))
    candidates = []
    for angle in (phi + alpha, phi - alpha):
        elbow = s + upper_length * np.array([np.cos(angle), np.sin(angle)])
        candidates.append(elbow)
    if previous_elbow is not None:
        prev = np.asarray(previous_elbow, dtype=np.float64)
        return min(candidates, key=lambda e: float(np.hypot(e[0] - prev[0],
                                                            e[1] - prev[1])))
    prefer = np.asarray(prefer_dir, dtype=np.float64)
    prefer /= max(float(np.hypot(prefer[0], prefer[1])), 1e-9)
    return max(candidates, key=lambda e: float(np.dot(e - s, prefer)))


def canonical_to_pixel(u0: float, v0: float, camera: dict[str, float]
                      ) -> np.ndarray:
    """Map a canonical 256x192 / fx=fy=320 / principal (128,96) coordinate
    into the configured camera frame (anisotropic focal lengths supported)."""
    scale_x = float(camera["fx"]) / 320.0
    scale_y = float(camera["fy"]) / 320.0
    return np.array([
        float(camera["cx"]) + (u0 - 128.0) * scale_x,
        float(camera["cy"]) + (v0 - 96.0) * scale_y,
    ])
