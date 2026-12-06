"""Embedded ground-truth pigment mapping and deterministic noise primitives.

The oxide-to-pigment weights below are deliberately part of the repository
instead of being learned from an external service. They define both the
condition-dependent RGB interval and the ideal colour centre used by the
acceptance verifier.
"""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np

OXIDE_ORDER = ("SiO2", "Al2O3", "B2O3", "Fe2O3", "CaO", "MgO", "K2O", "Na2O")

OXIDE_PIGMENT_WEIGHTS: dict[str, tuple[float, float, float]] = {
    "SiO2": (0.73, 0.80, 0.72),
    "Al2O3": (0.62, 0.72, 0.84),
    "B2O3": (0.70, 0.78, 0.82),
    "Fe2O3": (0.72, 0.34, 0.19),
    "CaO": (0.88, 0.83, 0.72),
    "MgO": (0.70, 0.77, 0.67),
    "K2O": (0.84, 0.69, 0.48),
    "Na2O": (0.76, 0.79, 0.88),
}

NEUTRAL_PIGMENT = np.asarray([0.70, 0.71, 0.70], dtype=np.float64)


def _weights_for_order(oxide_order: tuple[str, ...] | list[str] | None) -> np.ndarray:
    if oxide_order is None or len(oxide_order) == 0:
        return np.asarray([OXIDE_PIGMENT_WEIGHTS.get(name, (0.70, 0.71, 0.70)) for name in OXIDE_ORDER])
    return np.asarray(
        [OXIDE_PIGMENT_WEIGHTS.get(str(name), (0.70, 0.71, 0.70)) for name in oxide_order],
        dtype=np.float64,
    )


def pigment_center(
    composition: np.ndarray,
    temperatures: np.ndarray,
    oxide_order: tuple[str, ...] | list[str] | None = None,
) -> np.ndarray:
    """Return the condition-dependent ideal pigment centre in RGB [0, 1]."""

    comp = np.asarray(composition, dtype=np.float64).reshape(-1)
    weights = _weights_for_order(oxide_order)
    if comp.shape[0] != weights.shape[0]:
        raise ValueError(
            f"composition length {comp.shape[0]} does not match oxide order length {weights.shape[0]}"
        )
    total = float(np.sum(comp))
    if total <= 0.0:
        comp = np.full_like(comp, 1.0 / comp.shape[0])
    else:
        comp = comp / total

    temp = np.asarray(temperatures, dtype=np.float64).reshape(-1)
    mean_temp = float(np.mean(temp)) if temp.size else 1000.0
    temp_std = float(np.std(temp)) if temp.size else 0.0
    maturity = float(np.clip((mean_temp - 780.0) / 620.0, 0.0, 1.0))
    thermal_warmth = float(np.clip((mean_temp - 1080.0) / 360.0, -0.35, 0.35))

    weighted = comp @ weights
    centre = 0.78 * weighted + 0.22 * NEUTRAL_PIGMENT
    centre = centre + np.asarray(
        [0.075 * maturity + 0.055 * thermal_warmth,
         0.018 * maturity,
         -0.030 * maturity - 0.025 * thermal_warmth],
        dtype=np.float64,
    )
    centre[0] += 0.012 * float(np.clip(temp_std / 180.0, 0.0, 1.0))
    return np.clip(centre, 0.08, 0.92)


def palette_bounds(
    composition: np.ndarray,
    temperatures: np.ndarray,
    oxide_order: tuple[str, ...] | list[str] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Return lower/upper RGB bounds for a composition and firing history."""

    centre = pigment_center(composition, temperatures, oxide_order)
    temp = np.asarray(temperatures, dtype=np.float64).reshape(-1)
    temp_std = float(np.std(temp)) if temp.size else 0.0
    spread = np.asarray(
        [0.060, 0.052, 0.065], dtype=np.float64
    ) + 0.018 * float(np.clip(temp_std / 220.0, 0.0, 1.0))
    low = np.clip(centre - spread, 0.02, 0.98)
    high = np.clip(centre + spread, low + 0.035, 0.985)
    return low, high


def stable_noise(seed: int, step: int, vertex: int, channel: int) -> float:
    """Stateless noise in [-1, 1], keyed by seed, step, vertex and channel."""

    key = f"{int(seed)}|{int(step)}|{int(vertex)}|{int(channel)}".encode("ascii")
    digest = hashlib.sha256(key).digest()
    integer = int.from_bytes(digest[:8], byteorder="big", signed=False)
    return float(integer / ((1 << 63) - 1) - 1.0)


def stable_unit(seed: int, step: int, vertex: int, channel: int) -> float:
    return 0.5 * (stable_noise(seed, step, vertex, channel) + 1.0)


def truth_summary(
    composition: np.ndarray,
    temperatures: np.ndarray,
    oxide_order: tuple[str, ...] | list[str] | None = None,
) -> dict[str, Any]:
    centre = pigment_center(composition, temperatures, oxide_order)
    low, high = palette_bounds(composition, temperatures, oxide_order)
    return {
        "mapping": "embedded-oxide-pigment-v1",
        "center_rgb01": centre.tolist(),
        "interval_rgb01": [low.tolist(), high.tolist()],
    }

