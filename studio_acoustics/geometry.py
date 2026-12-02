from __future__ import annotations

import math
from typing import Any

import numpy as np


SPEED_OF_SOUND_M_S = 343.0


def distance(a: dict[str, float], b: dict[str, float]) -> float:
    return math.sqrt((a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2 + (a["z"] - b["z"]) ** 2)


def horizontal_azimuth_deg(origin: dict[str, float], target: dict[str, float]) -> float:
    """Return -180..180 degrees with 0 facing the front wall (-x)."""

    dx = target["x"] - origin["x"]
    dy = target["y"] - origin["y"]
    value = math.degrees(math.atan2(dy, -dx))
    return ((value + 180.0) % 360.0) - 180.0


def angular_difference_deg(a: float, b: float) -> float:
    return abs(((a - b + 180.0) % 360.0) - 180.0)


def direct_delay_samples(
    source: dict[str, float], receiver: dict[str, float], sample_rate_hz: float
) -> dict[str, float]:
    path = distance(source, receiver)
    delay_seconds = path / SPEED_OF_SOUND_M_S
    total_samples = delay_seconds * sample_rate_hz
    integer = math.floor(total_samples)
    return {
        "distance_m": path,
        "delay_seconds": delay_seconds,
        "total_samples": total_samples,
        "sample_index": integer,
        "fractional_offset": total_samples - integer,
    }


def first_order_reflections(
    source: dict[str, float], receiver: dict[str, float], room: dict[str, float]
) -> list[dict[str, Any]]:
    """Return first-order image-source reflections with plane classification."""

    length = room["length_m"]
    width = room["width_m"]
    height = room["height_m"]
    images = {
        "front_wall": ("horizontal", {**source, "x": -source["x"]}),
        "rear_wall": ("horizontal", {**source, "x": 2.0 * length - source["x"]}),
        "left_wall": ("horizontal", {**source, "y": -source["y"]}),
        "right_wall": ("horizontal", {**source, "y": 2.0 * width - source["y"]}),
        "ceiling": ("vertical", {**source, "z": 2.0 * height - source["z"]}),
        "floor": ("vertical", {**source, "z": -source["z"]}),
    }
    result: list[dict[str, Any]] = []
    for surface, (plane, image) in images.items():
        path = distance(image, receiver)
        result.append(
            {
                "surface": surface,
                "plane": plane,
                "image_position_m": image,
                "distance_m": path,
                "delay_seconds": path / SPEED_OF_SOUND_M_S,
            }
        )
    result.sort(key=lambda item: item["delay_seconds"])
    return result


def surface_areas(room: dict[str, float]) -> dict[str, float]:
    length = room["length_m"]
    width = room["width_m"]
    height = room["height_m"]
    return {
        "front_wall": width * height,
        "rear_wall": width * height,
        "left_wall": length * height,
        "right_wall": length * height,
        "ceiling": length * width,
        "floor": length * width,
    }


def room_volume(room: dict[str, float]) -> float:
    return room["length_m"] * room["width_m"] * room["height_m"]


def sabine_rt60_seconds(room: dict[str, float], absorption: dict[str, dict[str, float]]) -> dict[int, float]:
    areas = surface_areas(room)
    volume = room_volume(room)
    bands = sorted({int(band) for table in absorption.values() for band in table})
    result: dict[int, float] = {}
    for band in bands:
        total_absorption = sum(areas[surface] * absorption[surface][str(band)] for surface in areas)
        result[band] = math.inf if total_absorption <= 1e-12 else 0.161 * volume / total_absorption
    return result


def reflection_coefficient(alpha: float) -> float:
    return math.sqrt(max(0.0, min(1.0, 1.0 - alpha)))


def axial_room_modes_hz(room: dict[str, float], max_hz: float = 300.0) -> list[float]:
    modes: set[float] = set()
    dimensions = (room["length_m"], room["width_m"], room["height_m"])
    for length in dimensions:
        for order in range(1, 8):
            frequency = SPEED_OF_SOUND_M_S * order / (2.0 * length)
            if frequency <= max_hz:
                modes.add(round(frequency, 3))
    return sorted(modes)


def layout_is_symmetric(speakers: list[dict], room_width_m: float, explicit: str = "auto") -> bool:
    if explicit == "symmetric":
        return True
    if explicit == "asymmetric":
        return False
    center_y = room_width_m / 2.0
    by_id = {speaker["id"]: speaker for speaker in speakers}
    tolerance_m = max(0.03, room_width_m * 0.005)
    for left, right in (("FL", "FR"), ("RL", "RR")):
        if left not in by_id or right not in by_id:
            return False
        lhs = by_id[left]["position_m"]
        rhs = by_id[right]["position_m"]
        if (
            abs(lhs["x"] - rhs["x"]) > tolerance_m
            or abs(lhs["z"] - rhs["z"]) > tolerance_m
            or abs((lhs["y"] + rhs["y"]) / 2.0 - center_y) > tolerance_m
        ):
            return False
    return True


def speaker_azimuths_at_point(speakers: list[dict], point: dict[str, float]) -> dict[str, float]:
    return {
        speaker["id"]: horizontal_azimuth_deg(point, speaker["position_m"])
        for speaker in speakers
        if speaker["id"] != "LFE"
    }


def db_energy(value: float) -> float:
    return 10.0 * math.log10(max(value, 1e-30))


def amplitude_from_db(value_db: float) -> float:
    return 10.0 ** (value_db / 20.0)


def energy_from_db(value_db: float) -> float:
    return 10.0 ** (value_db / 10.0)


def weighted_circular_mean(angles_deg: np.ndarray, weights: np.ndarray) -> float:
    radians = np.deg2rad(angles_deg)
    x = float(np.sum(weights * np.cos(radians)))
    y = float(np.sum(weights * np.sin(radians)))
    return ((math.degrees(math.atan2(y, x)) + 180.0) % 360.0) - 180.0
