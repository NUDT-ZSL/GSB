from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from .util import angle_diff_deg, normalize_angle_deg


def expected_bearing_deg(point_x: float, point_y: float, origin: Sequence[float] = (0.0, 0.0)) -> float:
    return normalize_angle_deg(math.degrees(math.atan2(point_y - origin[1], point_x - origin[0])))


def pair_distance_m(mic_a: dict[str, Any], mic_b: dict[str, Any]) -> float:
    return math.hypot(mic_a["x"] - mic_b["x"], mic_a["y"] - mic_b["y"])


def solve_azimuth_grid(
    observations: Sequence[tuple[int, int, float, float]],
    mics: Sequence[dict[str, Any]],
    sound_speed: float = 343.0,
    grid_step_deg: float = 0.025,
) -> dict[str, Any]:
    """Solve ``tau_j-i = (p_i-p_j).u(theta)/c`` by weighted grid search.

    The convention is intentionally explicit: GCC delay returned for pair
    ``(i, j)`` is ``t_j - t_i``.
    """
    angles = np.deg2rad(np.arange(0.0, 360.0, grid_step_deg))
    cosines = np.cos(angles)
    sines = np.sin(angles)
    costs = np.zeros_like(angles)
    residual_ms = []
    for i, j, tau, weight in observations:
        mic_i = mics[i]
        mic_j = mics[j]
        dx = mic_i["x"] - mic_j["x"]
        dy = mic_i["y"] - mic_j["y"]
        predicted = (dx * cosines + dy * sines) / sound_speed
        costs += float(weight) * (tau - predicted) ** 2
        best_index = int(np.argmin(costs)) if False else 0

    best_index = int(np.argmin(costs))
    theta = float(angles[best_index])
    best_cost = float(costs[best_index])

    # Golden-section refinement on the local periodic cost.
    span = math.radians(grid_step_deg * 4.0)
    left = theta - span
    right = theta + span
    gr = (math.sqrt(5.0) - 1.0) / 2.0
    c = right - gr * (right - left)
    d = left + gr * (right - left)

    def cost_at(rad: float) -> float:
        total = 0.0
        ux, uy = math.cos(rad), math.sin(rad)
        for i, j, tau, weight in observations:
            predicted = ((mics[i]["x"] - mics[j]["x"]) * ux + (mics[i]["y"] - mics[j]["y"]) * uy) / sound_speed
            total += float(weight) * (tau - predicted) ** 2
        return total

    cost_c = cost_at(c)
    cost_d = cost_at(d)
    for _ in range(35):
        if cost_c < cost_d:
            right = d
            d = c
            cost_d = cost_c
            c = right - gr * (right - left)
            cost_c = cost_at(c)
        else:
            left = c
            c = d
            cost_c = cost_d
            d = left + gr * (right - left)
            cost_d = cost_at(d)
    refined = (left + right) / 2.0
    if cost_at(refined) < best_cost:
        theta = refined

    for i, j, tau, _weight in observations:
        predicted = ((mics[i]["x"] - mics[j]["x"]) * math.cos(theta)
                     + (mics[i]["y"] - mics[j]["y"]) * math.sin(theta)) / sound_speed
        residual_ms.append((tau - predicted) * 1000.0)
    rms_ms = float(np.sqrt(np.mean(np.square(residual_ms)))) if residual_ms else 0.0

    # A separated second minimum gives a simple delay-ambiguity indicator.
    local_min = []
    for index in range(1, len(costs) - 1):
        if costs[index] < costs[index - 1] and costs[index] <= costs[index + 1]:
            local_min.append((float(costs[index]), float(np.rad2deg(angles[index]))))
    local_min.sort()
    second = next((item for item in local_min if abs(angle_diff_deg(item[1], math.degrees(theta))) > 20.0), None)
    ambiguity_ratio = float(second[0] / (best_cost + 1e-18)) if second else 1.0

    return {
        "azimuth_deg": normalize_angle_deg(math.degrees(theta)),
        "cost": best_cost,
        "residual_rms_ms": rms_ms,
        "ambiguity_second_cost_ratio": ambiguity_ratio,
    }


def independent_position_azimuth(
    observations: Sequence[tuple[int, int, float, float]],
    mics: Sequence[dict[str, Any]],
    sound_speed: float = 343.0,
    origin: Sequence[float] = (0.0, 0.0),
) -> dict[str, Any]:
    """Independent exact-distance grid check using coordinates and TDOAs."""
    def search(step: float, radius: float, center_x: float = 0.0, center_y: float = 0.0) -> tuple[float, float, float]:
        xs = np.arange(center_x - radius, center_x + radius + 1e-9, step)
        ys = np.arange(center_y - radius, center_y + radius + 1e-9, step)
        grid_x, grid_y = np.meshgrid(xs, ys)
        cost = np.zeros(grid_x.shape, dtype=np.float64)
        for i, j, tau, weight in observations:
            dist_i = np.hypot(grid_x - mics[i]["x"], grid_y - mics[i]["y"])
            dist_j = np.hypot(grid_x - mics[j]["x"], grid_y - mics[j]["y"])
            predicted = (dist_j - dist_i) / sound_speed
            cost += float(weight) * (tau - predicted) ** 2
        flat = int(np.argmin(cost))
        row, col = np.unravel_index(flat, cost.shape)
        return float(grid_x[row, col]), float(grid_y[row, col]), float(cost[row, col])

    source_x, source_y, _ = search(0.5, 22.0)
    source_x, source_y, _ = search(0.05, 1.2, source_x, source_y)
    azimuth = normalize_angle_deg(math.degrees(math.atan2(source_y - origin[1], source_x - origin[0])))
    return {
        "azimuth_deg": azimuth,
        "source_x_m": source_x,
        "source_y_m": source_y,
    }
