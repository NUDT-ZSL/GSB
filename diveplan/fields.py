"""Terrain interpolation, turbidity events, and optical visibility physics."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .util import clamp


def terrain_axes(terrain: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    x = np.asarray(terrain["grid"]["x_m"], dtype=float)
    y = np.asarray(terrain["grid"]["y_m"], dtype=float)
    depth = np.asarray(terrain["grid"]["depth_m"], dtype=float)
    return x, y, depth


def in_terrain_domain(terrain: dict[str, Any], x: float, y: float) -> bool:
    x_axis, y_axis, _ = terrain_axes(terrain)
    return (
        float(x_axis[0]) - 1e-9 <= float(x) <= float(x_axis[-1]) + 1e-9
        and float(y_axis[0]) - 1e-9 <= float(y) <= float(y_axis[-1]) + 1e-9
    )


def terrain_depth_at(terrain: dict[str, Any], x: float, y: float) -> float:
    """Bilinear interpolation of the seabed depth grid."""
    x_axis, y_axis, grid = terrain_axes(terrain)
    x = float(np.clip(x, x_axis[0], x_axis[-1]))
    y = float(np.clip(y, y_axis[0], y_axis[-1]))

    ix = int(np.searchsorted(x_axis, x, side="right") - 1)
    iy = int(np.searchsorted(y_axis, y, side="right") - 1)
    ix = min(max(ix, 0), len(x_axis) - 2)
    iy = min(max(iy, 0), len(y_axis) - 2)

    x0, x1 = float(x_axis[ix]), float(x_axis[ix + 1])
    y0, y1 = float(y_axis[iy]), float(y_axis[iy + 1])
    tx = 0.0 if x1 == x0 else (x - x0) / (x1 - x0)
    ty = 0.0 if y1 == y0 else (y - y0) / (y1 - y0)

    z00 = float(grid[iy, ix])
    z10 = float(grid[iy, ix + 1])
    z01 = float(grid[iy + 1, ix])
    z11 = float(grid[iy + 1, ix + 1])
    top = z00 * (1.0 - tx) + z10 * tx
    bottom = z01 * (1.0 - tx) + z11 * tx
    return top * (1.0 - ty) + bottom * ty


def zone_contains(zone: dict[str, Any], x: float, y: float, depth: float) -> bool:
    return (
        zone["x_min_m"] <= x <= zone["x_max_m"]
        and zone["y_min_m"] <= y <= zone["y_max_m"]
        and zone["depth_min_m"] <= depth <= zone["depth_max_m"]
    )


def zone_concentration(zone: dict[str, Any], x: float, depth: float) -> float:
    value = (
        float(zone["base_ntu"])
        + float(zone["vertical_gradient_ntu_per_m"])
        * (float(depth) - float(zone["depth_min_m"]))
        + float(zone["lateral_gradient_ntu_per_m"])
        * (float(x) - float(zone["x_min_m"]))
    )
    return max(0.0, value)


def active_events(project: dict[str, Any], t_s: float) -> list[dict[str, Any]]:
    """Return events whose half-open interval [start_s, end_s) contains t_s."""
    active = []
    for event in project["events"]:
        if float(event["start_s"]) <= float(t_s) < float(event["end_s"]):
            active.append(event)
    return active


def grade_for(concentration_ntu: float, thresholds: list[dict[str, Any]]) -> str:
    concentration = float(concentration_ntu)
    for item in thresholds:
        maximum = item["max_ntu"]
        if maximum is None:
            return str(item["grade"])
        if concentration <= float(maximum):
            return str(item["grade"])
    return str(thresholds[-1]["grade"])


def visibility_band_for(distance_m: float, bands: list[dict[str, Any]]) -> str:
    distance = float(distance_m)
    for item in bands:
        if distance >= float(item["min_m"]):
            return str(item["band"])
    return str(bands[-1]["band"])


def attenuation_for(concentration_ntu: float, water: dict[str, Any]) -> float:
    return float(water["clear_water_attenuation_per_m"]) + float(
        water["turbidity_attenuation_per_ntu_per_m"]
    ) * max(0.0, float(concentration_ntu))


def raw_visible_range(
    concentration_ntu: float,
    depth_m: float,
    water: dict[str, Any],
) -> float:
    """Beer-Lambert range before capping.

    The contrast budget is reduced by depth light attenuation, then divided by
    the total water attenuation.  The result has metres as its physical unit.
    """
    ln_contrast = math.log(
        float(water["reference_contrast"]) / float(water["contrast_threshold"])
    )
    depth_light_loss = float(water["depth_light_attenuation_per_m"]) * max(
        0.0, float(depth_m)
    )
    numerator = ln_contrast - depth_light_loss
    attenuation = attenuation_for(concentration_ntu, water)
    if attenuation <= 0.0:
        return float(water["max_visual_distance_m"])
    return numerator / attenuation


def visual_distance(
    concentration_ntu: float,
    depth_m: float,
    water: dict[str, Any],
) -> float:
    value = raw_visible_range(concentration_ntu, depth_m, water)
    return clamp(value, 0.0, float(water["max_visual_distance_m"]))


def clear_depth_reference(depth_m: float, water: dict[str, Any]) -> dict[str, float]:
    """Clear-water references used only for cause attribution."""
    return {
        "surface_clear_m": raw_visible_range(0.0, 0.0, water),
        "depth_clear_m": raw_visible_range(0.0, depth_m, water),
    }


def turbidity_sample(
    project: dict[str, Any],
    x_m: float,
    y_m: float,
    depth_m: float,
    t_s: float,
) -> dict[str, Any]:
    """Evaluate concentration, active events, attenuation, and optical range."""
    water = project["water"]
    active = active_events(project, t_s)
    event_by_zone: dict[str, dict[str, Any]] = {}
    for event in active:
        event_by_zone[str(event["zone_id"])] = event

    zone_contributions: dict[str, float] = {}
    zones_active: list[str] = []
    events_active: list[str] = []
    for zone in project["turbidity"]["zones"]:
        if not zone_contains(zone, x_m, y_m, depth_m):
            continue
        contribution = zone_concentration(zone, x_m, depth_m)
        event = event_by_zone.get(str(zone["id"]))
        if event is not None:
            contribution = (
                contribution * float(event.get("scale", 1.0))
                + float(event.get("delta_ntu", 0.0))
            )
            events_active.append(str(event["id"]))
            contribution = max(0.0, contribution)
        zones_active.append(str(zone["id"]))
        if contribution > 0.0:
            zone_contributions[str(zone["id"])] = contribution

    background = float(water["background_ntu"])
    concentration = max(0.0, background + sum(zone_contributions.values()))
    attenuation = attenuation_for(concentration, water)
    distance = visual_distance(concentration, depth_m, water)

    return {
        "concentration_ntu": concentration,
        "attenuation_per_m": attenuation,
        "visual_distance_m": distance,
        "turbidity_grade": grade_for(concentration, water["grade_thresholds"]),
        "visibility_band": visibility_band_for(distance, water["visibility_bands"]),
        "zones_active": zones_active,
        "zone_contributions_ntu": zone_contributions,
        "events_active": events_active,
    }


def interpolate_route_position(segment: dict[str, Any], t_s: float) -> tuple[float, float, float]:
    samples = segment["samples"]
    times = np.asarray([float(item["t_s"]) for item in samples], dtype=float)
    x = np.asarray([float(item["x_m"]) for item in samples], dtype=float)
    y = np.asarray([float(item["y_m"]) for item in samples], dtype=float)
    depth = np.asarray([float(item["depth_m"]) for item in samples], dtype=float)
    t = float(np.clip(t_s, times[0], times[-1]))
    return (
        float(np.interp(t, times, x)),
        float(np.interp(t, times, y)),
        float(np.interp(t, times, depth)),
    )


def sample_times_for_segment(
    project: dict[str, Any],
    segment: dict[str, Any],
    actions: list[dict[str, Any]],
) -> list[float]:
    start = float(segment["start_s"])
    end = float(segment["end_s"])
    interval = float(project["training"]["sampling_interval_s"])
    if interval <= 0.0:
        interval = 1.0

    count = int(math.floor((end - start) / interval + 1e-9))
    times = [start + index * interval for index in range(count + 1)]
    if not times or times[-1] < end - 1e-9:
        times.append(end)

    for action in actions:
        t_s = float(action["t_s"])
        if start - 1e-9 <= t_s <= end + 1e-9:
            times.append(t_s)

    unique = sorted({round(float(t), 9) for t in times if start - 1e-9 <= t <= end + 1e-9})
    unique[0] = start
    if abs(unique[-1] - end) <= 1e-9:
        unique[-1] = end
    else:
        unique.append(end)
    return unique
