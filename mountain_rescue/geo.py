from __future__ import annotations

import math

from .inputs import angle_delta, wrap_deg


EARTH_RADIUS_M = 6_371_008.8


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dlambda = math.radians(lon2 - lon1)
    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(
        dlambda
    )
    return wrap_deg(math.degrees(math.atan2(y, x)))


def destination_point(
    lat: float, lon: float, bearing: float, distance_m: float
) -> tuple[float, float]:
    angular = distance_m / EARTH_RADIUS_M
    phi1 = math.radians(lat)
    lambda1 = math.radians(lon)
    theta = math.radians(bearing)
    phi2 = math.asin(
        math.sin(phi1) * math.cos(angular)
        + math.cos(phi1) * math.sin(angular) * math.cos(theta)
    )
    lambda2 = lambda1 + math.atan2(
        math.sin(theta) * math.sin(angular) * math.cos(phi1),
        math.cos(angular) - math.sin(phi1) * math.sin(phi2),
    )
    return math.degrees(phi2), wrap_deg(math.degrees(lambda2))


def project_to_frame(
    target_bearing_deg: float,
    center_azimuth_deg: float,
    horizontal_fov_deg: float,
    width_px: int,
) -> dict[str, float | bool]:
    delta = angle_delta(target_bearing_deg, center_azimuth_deg)
    inside = abs(delta) <= horizontal_fov_deg / 2.0
    x_norm = 0.5 + delta / horizontal_fov_deg
    if inside:
        x_norm = min(1.0, max(0.0, x_norm))
    return {
        "relative_deg": delta,
        "inside_frame": inside,
        "x_norm": x_norm,
        "x_px": x_norm * width_px,
        "measured_bearing_deg": wrap_deg(
            center_azimuth_deg + (x_norm - 0.5) * horizontal_fov_deg
        ),
    }


def visibility_state(description: str) -> str:
    text = (description or "").strip().lower()
    if not text:
        return "missing"
    hidden_terms = ("不可见", "遮挡", "看不见", "背坡", "hidden", "occluded", "blocked")
    if any(term in text for term in hidden_terms):
        return "hidden"
    visible_terms = ("可见", "清晰", "醒目", "visible", "clear", "exposed")
    if any(term in text for term in visible_terms):
        return "visible"
    return "described"
