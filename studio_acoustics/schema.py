"""Validation and canonicalization of studio acoustic design packages."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .errors import DesignValidationError, validation_error


DEFAULT_BANDS_HZ = (125, 250, 500, 1000, 2000, 4000)
SURFACES = ("front_wall", "rear_wall", "left_wall", "right_wall", "ceiling", "floor")
SPEAKER_CHANNEL_IDS = ("FL", "FR", "C", "LFE", "RL", "RR")
CHANNEL_ALIASES = {
    "LEFT": "FL",
    "RIGHT": "FR",
    "CENTER": "C",
    "CENTRE": "C",
    "SUB": "LFE",
    "SURROUND_LEFT": "RL",
    "SURROUND_RIGHT": "RR",
    "SL": "RL",
    "SR": "RR",
}
SYMMETRIC_PAIR_MAP = {
    "FL": "FR",
    "FR": "FL",
    "RL": "RR",
    "RR": "RL",
}

DEFAULT_TOLERANCES = {
    "direct_delay_samples": 2.0,
    "fractional_delay_samples": 0.35,
    "reflection_delay_samples": 3.0,
    "rt60_seconds": 0.10,
    "panning_azimuth_deg": 5.0,
    "reproduction_azimuth_deg": 8.0,
    "coverage_uniformity_min": 0.80,
    "coverage_level_range_db": 4.0,
    "reflection_match_window_ms": 30.0,
}

DEFAULT_CONSTRAINTS = {
    "bands_hz": list(DEFAULT_BANDS_HZ),
    "early_reflection_window_ms": 30.0,
    "reflection_energy_threshold_db": -18.0,
    "direct_window_ms": 5.0,
    "late_start_ms": 25.0,
    "edc_fit_start_db": -5.0,
    "edc_fit_end_db": -35.0,
    "eq_max_boost_db": 6.0,
    "eq_max_cut_db": 9.0,
    "total_gain_margin_db": 3.0,
    "target_drr_db": 8.0,
}

REQUIRED_SPEAKER_POSITION_KEYS = ("x", "y", "z")


def _as_mapping(value: Any, field: str, code: str = "INVALID_DESIGN_PACKAGE") -> dict:
    if not isinstance(value, dict):
        raise validation_error(code, field, "field must be a JSON object")
    return value


def _as_list(value: Any, field: str) -> list:
    if not isinstance(value, list):
        raise validation_error("INVALID_DESIGN_PACKAGE", field, "field must be a JSON array")
    return value


def _number(value: Any, field: str, code: str = "INVALID_NUMERIC_FIELD") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise validation_error(code, field, "field must be numeric")
    result = float(value)
    if not math.isfinite(result):
        raise validation_error(code, field, "field must be finite")
    return result


def _position(value: Any, field: str) -> dict[str, float]:
    obj = _as_mapping(value, field)
    aliases = {
        "x": ("x", "length", "length_m"),
        "y": ("y", "width", "width_m"),
        "z": ("z", "height", "height_m"),
    }
    result: dict[str, float] = {}
    for axis, names in aliases.items():
        found = next((name for name in names if name in obj), None)
        if found is None:
            raise validation_error("INVALID_COORDINATE", f"{field}.{axis}", "missing coordinate")
        result[axis] = _number(obj[found], f"{field}.{found}", "INVALID_COORDINATE")
    return result


def _band_key(value: Any) -> int:
    try:
        band = int(str(value).strip())
    except (TypeError, ValueError):
        raise validation_error("INVALID_ABSORPTION_BAND", "room.absorption_coefficients", "band key must be an integer Hz")
    if band <= 0:
        raise validation_error("INVALID_ABSORPTION_BAND", "room.absorption_coefficients", "band must be positive")
    return band


def _normalize_room(data: dict) -> tuple[dict, list[int]]:
    room = _as_mapping(data.get("room"), "room")
    dimensions = room.get("dimensions_m", room.get("dimensions"))
    if dimensions is None:
        # The compact form room.length_m / width_m / height_m is also accepted.
        dimensions = room
    dims = _as_mapping(dimensions, "room.dimensions_m")
    dim_aliases = {
        "length_m": ("length_m", "length", "x"),
        "width_m": ("width_m", "width", "y"),
        "height_m": ("height_m", "height", "z"),
    }
    canonical_dims: dict[str, float] = {}
    for canonical, aliases in dim_aliases.items():
        found = next((key for key in aliases if key in dims), None)
        if found is None:
            raise validation_error("MISSING_FIELD", f"room.dimensions_m.{canonical}", "missing room dimension")
        value = _number(dims[found], f"room.dimensions_m.{found}", "INVALID_ROOM_DIMENSION")
        if value <= 0:
            raise validation_error(
                "INVALID_ROOM_DIMENSION",
                f"room.dimensions_m.{canonical}",
                "room dimension must be greater than zero",
            )
        canonical_dims[canonical] = value

    absorption = room.get("absorption_coefficients", room.get("absorption"))
    if absorption is None:
        raise validation_error(
            "MISSING_FIELD",
            "room.absorption_coefficients",
            "absorption coefficient table is required",
        )
    absorption = _as_mapping(absorption, "room.absorption_coefficients")
    normalized_absorption: dict[str, dict[str, float]] = {}
    all_bands: set[int] = set()
    for surface in SURFACES:
        if surface not in absorption:
            raise validation_error(
                "MISSING_ABSORPTION_BAND",
                f"room.absorption_coefficients.{surface}",
                "missing surface absorption band table",
            )
        table = _as_mapping(absorption[surface], f"room.absorption_coefficients.{surface}")
        normalized: dict[str, float] = {}
        for raw_band, raw_value in table.items():
            band = _band_key(raw_band)
            coefficient = _number(
                raw_value,
                f"room.absorption_coefficients.{surface}.{band}",
                "ABSORPTION_COEFFICIENT_OUT_OF_RANGE",
            )
            if coefficient < 0.0 or coefficient > 1.0:
                raise validation_error(
                    "ABSORPTION_COEFFICIENT_OUT_OF_RANGE",
                    f"room.absorption_coefficients.{surface}.{band}",
                    "absorption coefficient must be between 0 and 1 inclusive",
                )
            normalized[str(band)] = coefficient
            all_bands.add(band)
        normalized_absorption[surface] = normalized

    if not all_bands:
        raise validation_error(
            "MISSING_ABSORPTION_BAND",
            "room.absorption_coefficients",
            "at least one absorption band is required",
        )
    bands = sorted(all_bands)
    for surface in SURFACES:
        for band in bands:
            if str(band) not in normalized_absorption[surface]:
                raise validation_error(
                    "MISSING_ABSORPTION_BAND",
                    f"room.absorption_coefficients.{surface}.{band}",
                    "all surfaces must provide the same absorption bands",
                )
    return {**canonical_dims, "absorption_coefficients": normalized_absorption}, bands


def _point_id(raw: dict, field: str, fallback: str) -> str:
    value = raw.get("id", raw.get("point_id", fallback))
    if not isinstance(value, str) or not value.strip():
        raise validation_error("INVALID_GRID_POINT", f"{field}.id", "point id must be a non-empty string")
    return value.strip()


def _normalize_listening_area(data: dict, room: dict, bands: list[int]) -> dict:
    area = data.get("listening_area", data.get("listening_grid"))
    if area is None:
        raise validation_error("MISSING_FIELD", "listening_area", "listening area is required")
    area = _as_mapping(area, "listening_area")
    grid = area.get("grid", area)
    grid = _as_mapping(grid, "listening_area.grid")
    rows = int(_number(grid.get("rows", 0), "listening_area.grid.rows", "INVALID_GRID_GEOMETRY"))
    cols = int(_number(grid.get("cols", grid.get("columns", 0)), "listening_area.grid.cols", "INVALID_GRID_GEOMETRY"))
    if rows <= 0 or cols <= 0:
        raise validation_error(
            "INVALID_GRID_GEOMETRY",
            "listening_area.grid.rows",
            "grid rows and cols must be positive integers",
        )

    raw_points = area.get("points")
    if raw_points is None:
        raise validation_error(
            "GRID_POINT_MISSING",
            "listening_area.points",
            "grid points are required",
        )
    raw_points = _as_list(raw_points, "listening_area.points")
    expected = rows * cols
    if len(raw_points) != expected:
        raise validation_error(
            "GRID_POINT_MISSING",
            "listening_area.points",
            f"grid declares {expected} points but {len(raw_points)} were supplied",
        )
    points: list[dict] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_points):
        path = f"listening_area.points[{index}]"
        point = _as_mapping(raw, path, "INVALID_GRID_POINT")
        point_id = _point_id(point, path, f"LP-{index + 1}")
        if point_id in seen:
            raise validation_error("GRID_POINT_DUPLICATE", f"{path}.id", f"duplicate point id {point_id}")
        seen.add(point_id)
        position = _position(point.get("position_m", point.get("position")), f"{path}.position_m")
        if not (
            0.0 <= position["x"] <= room["length_m"]
            and 0.0 <= position["y"] <= room["width_m"]
            and 0.0 <= position["z"] <= room["height_m"]
        ):
            raise validation_error(
                "INVALID_COORDINATE",
                f"{path}.position_m",
                "grid point must be inside the room",
            )
        row = int(point.get("row", index // cols))
        col = int(point.get("col", index % cols))
        if not (0 <= row < rows and 0 <= col < cols):
            raise validation_error("INVALID_GRID_POINT", f"{path}.row", "grid indices out of range")
        points.append(
            {
                "id": point_id,
                "position_m": position,
                "row": row,
                "col": col,
            }
        )

    explicit_center = area.get("center_point_id", grid.get("center_point_id"))
    if explicit_center is not None:
        if explicit_center not in seen:
            raise validation_error(
                "GRID_POINT_MISSING",
                "listening_area.center_point_id",
                "center point id does not exist in the listening grid",
            )
        center_id = explicit_center
    elif rows % 2 == 1 and cols % 2 == 1:
        center_id = points[(rows // 2) * cols + cols // 2]["id"]
    else:
        cx = np.mean([p["position_m"]["x"] for p in points])
        cy = np.mean([p["position_m"]["y"] for p in points])
        center_id = min(
            points,
            key=lambda p: (p["position_m"]["x"] - cx) ** 2 + (p["position_m"]["y"] - cy) ** 2,
        )["id"]

    center_x = next(p["position_m"]["x"] for p in points if p["id"] == center_id)
    for index, point in enumerate(points):
        supplied_zone = raw_points[index].get("zone") if isinstance(raw_points[index], dict) else None
        if supplied_zone in ("front", "rear", "center"):
            point["zone"] = supplied_zone
        elif rows > 1:
            point["zone"] = "front" if point["position_m"]["x"] < center_x - 1e-9 else (
                "rear" if point["position_m"]["x"] > center_x + 1e-9 else "center"
            )
        else:
            point["zone"] = "center"

    return {
        "grid": {"rows": rows, "cols": cols},
        "points": points,
        "center_point_id": center_id,
        "bands_hz": bands,
    }


def _normalize_speakers(data: dict, room: dict, center_position: dict) -> dict:
    raw_speakers = data.get("speakers")
    if isinstance(raw_speakers, list):
        layout = data.get("speaker_layout", "5.1")
        symmetry = data.get("layout_symmetry", "auto")
        items = raw_speakers
    elif isinstance(raw_speakers, dict):
        layout = raw_speakers.get("layout", data.get("speaker_layout", "5.1"))
        symmetry = raw_speakers.get("symmetry", data.get("layout_symmetry", "auto"))
        items = raw_speakers.get("items", raw_speakers.get("speakers"))
    else:
        raise validation_error("MISSING_FIELD", "speakers", "speaker layout is required")
    if not isinstance(layout, str) or not layout.strip():
        raise validation_error("INVALID_SPEAKER_LAYOUT", "speakers.layout", "layout name is required")
    if layout.lower() not in ("5.1", "5_1", "5.1 surround"):
        raise validation_error("INVALID_SPEAKER_LAYOUT", "speakers.layout", "only a 5.1 layout is supported")
    if symmetry not in ("auto", "symmetric", "asymmetric"):
        raise validation_error("INVALID_SPEAKER_LAYOUT", "speakers.symmetry", "symmetry must be auto, symmetric or asymmetric")
    if items is None:
        raise validation_error("MISSING_FIELD", "speakers.items", "speaker items are required")
    items = _as_list(items, "speakers.items")
    if len(items) != 6:
        raise validation_error(
            "INVALID_SPEAKER_LAYOUT",
            "speakers.items",
            "a 5.1 layout requires exactly six speaker channels",
        )
    normalized: list[dict] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(items):
        path = f"speakers.items[{index}]"
        item = _as_mapping(raw, path, "INVALID_SPEAKER_LAYOUT")
        channel = item.get("id", item.get("channel"))
        if not isinstance(channel, str) or not channel.strip():
            raise validation_error("INVALID_SPEAKER_LAYOUT", f"{path}.id", "speaker channel id is required")
        channel = CHANNEL_ALIASES.get(channel.strip().upper(), channel.strip().upper())
        if channel in seen_ids:
            raise validation_error("INVALID_SPEAKER_LAYOUT", f"{path}.id", "duplicate speaker channel id")
        seen_ids.add(channel)
        position = _position(item.get("position_m", item.get("position")), f"{path}.position_m")
        if not (
            0.0 <= position["x"] <= room["length_m"]
            and 0.0 <= position["y"] <= room["width_m"]
            and 0.0 <= position["z"] <= room["height_m"]
        ):
            raise validation_error("INVALID_COORDINATE", f"{path}.position_m", "speaker must be inside the room")

        orientation_raw = item.get("orientation_deg", item.get("orientation"))
        if isinstance(orientation_raw, (int, float)) and not isinstance(orientation_raw, bool):
            orientation = {"azimuth_deg": float(orientation_raw), "elevation_deg": 0.0}
        elif isinstance(orientation_raw, dict):
            orientation = {
                "azimuth_deg": _number(
                    orientation_raw.get("azimuth_deg", orientation_raw.get("azimuth", 0.0)),
                    f"{path}.orientation_deg.azimuth_deg",
                ),
                "elevation_deg": _number(
                    orientation_raw.get("elevation_deg", orientation_raw.get("elevation", 0.0)),
                    f"{path}.orientation_deg.elevation_deg",
                ),
            }
        elif isinstance(orientation_raw, list) and len(orientation_raw) == 2:
            orientation = {
                "azimuth_deg": _number(orientation_raw[0], f"{path}.orientation[0]"),
                "elevation_deg": _number(orientation_raw[1], f"{path}.orientation[1]"),
            }
        else:
            orientation = {"azimuth_deg": 0.0, "elevation_deg": 0.0}

        # Actual horizontal direction from the listening center to this speaker.
        dx = position["x"] - center_position["x"]
        dy = position["y"] - center_position["y"]
        azimuth = math.degrees(math.atan2(dy, -dx))
        azimuth = ((azimuth + 180.0) % 360.0) - 180.0
        distance_to_center = math.sqrt(dx * dx + dy * dy + (position["z"] - center_position["z"]) ** 2)
        normalized.append(
            {
                "id": channel,
                "role": item.get("role", channel.lower()),
                "position_m": position,
                "orientation_deg": orientation,
                "resolved_azimuth_deg": round(azimuth, 8),
                "distance_to_center_m": round(distance_to_center, 8),
            }
        )
    required = set(SPEAKER_CHANNEL_IDS)
    if seen_ids != required:
        missing = sorted(required - seen_ids)
        extra = sorted(seen_ids - required)
        raise validation_error(
            "INVALID_SPEAKER_LAYOUT",
            "speakers.items",
            "5.1 layout requires FL, FR, C, LFE, RL and RR channels",
            details=[
                *([{"field": "speakers.items", "message": f"missing channel {item}"} for item in missing]),
                *([{"field": "speakers.items", "message": f"unsupported channel {item}"} for item in extra]),
            ],
        )
    return {"layout": "5.1", "symmetry": symmetry, "items": normalized}


def _object_azimuth_for_channel(channel: str, speakers: list[dict]) -> float:
    speaker = next(s for s in speakers if s["id"] == channel)
    if channel == "LFE":
        return 0.0
    return float(speaker["resolved_azimuth_deg"])


def _normalize_objects(data: dict, speakers: list[dict], sources: list[dict] | None) -> list[dict]:
    raw_objects = data.get("objects", data.get("surround_objects"))
    if raw_objects is None:
        raw_objects = [
            {
                "id": f"OBJ-{speaker['id']}",
                "channel": speaker["id"],
                "azimuth_deg": _object_azimuth_for_channel(speaker["id"], speakers),
            }
            for speaker in speakers
        ]
    raw_objects = _as_list(raw_objects, "objects")
    if not raw_objects:
        raise validation_error("INVALID_OBJECT", "objects", "at least one surround object is required")
    objects: list[dict] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_objects):
        path = f"objects[{index}]"
        obj = _as_mapping(raw, path, "INVALID_OBJECT")
        object_id = obj.get("id", obj.get("object_id", f"OBJ-{index + 1}"))
        if not isinstance(object_id, str) or not object_id.strip():
            raise validation_error("INVALID_OBJECT", f"{path}.id", "object id must be a non-empty string")
        object_id = object_id.strip()
        if object_id in seen:
            raise validation_error("INVALID_OBJECT", f"{path}.id", "duplicate object id")
        seen.add(object_id)
        channel = obj.get("channel", obj.get("speaker_id"))
        if not isinstance(channel, str):
            raise validation_error("INVALID_OBJECT", f"{path}.channel", "object channel is required")
        channel = CHANNEL_ALIASES.get(channel.strip().upper(), channel.strip().upper())
        if channel not in SPEAKER_CHANNEL_IDS:
            raise validation_error("INVALID_OBJECT", f"{path}.channel", "object channel is not part of the 5.1 layout")
        azimuth_value = obj.get("azimuth_deg", obj.get("azimuth"))
        if azimuth_value is None:
            azimuth = _object_azimuth_for_channel(channel, speakers)
        else:
            azimuth = _number(azimuth_value, f"{path}.azimuth_deg", "INVALID_OBJECT_AZIMUTH")
        azimuth = ((azimuth + 180.0) % 360.0) - 180.0
        directional = bool(obj.get("directional", channel != "LFE"))
        if channel == "LFE":
            directional = False
        source_position = obj.get("source_position_m", obj.get("source_position"))
        source_position = _position(source_position, f"{path}.source_position_m") if source_position is not None else None
        objects.append(
            {
                "id": object_id,
                "channel": channel,
                "azimuth_deg": round(azimuth, 8),
                "directional": directional,
                "source_position_m": source_position,
            }
        )
    return objects


def _normalize_sources(data: dict) -> list[dict] | None:
    raw = data.get("sources", data.get("source_positions"))
    if raw is None:
        return None
    raw = _as_list(raw, "sources")
    result: list[dict] = []
    for index, item in enumerate(raw):
        path = f"sources[{index}]"
        item = _as_mapping(item, path, "INVALID_SOURCE")
        source_id = item.get("id", f"SRC-{index + 1}")
        if not isinstance(source_id, str) or not source_id.strip():
            raise validation_error("INVALID_SOURCE", f"{path}.id", "source id must be a non-empty string")
        result.append(
            {
                "id": source_id.strip(),
                "position_m": _position(item.get("position_m", item.get("position")), f"{path}.position_m"),
            }
        )
    return result


def _normalize_constraints(data: dict, room_bands: list[int]) -> dict:
    raw = data.get("constraints", {})
    raw = _as_mapping(raw, "constraints")
    constraints = dict(DEFAULT_CONSTRAINTS)
    constraints.update({k: v for k, v in raw.items() if k in DEFAULT_CONSTRAINTS})
    bands = constraints.get("bands_hz", room_bands)
    if not isinstance(bands, list) or not bands:
        raise validation_error("INVALID_CONSTRAINT", "constraints.bands_hz", "bands must be a non-empty array")
    try:
        bands = [int(band) for band in bands]
    except (TypeError, ValueError) as exc:
        raise validation_error("INVALID_CONSTRAINT", "constraints.bands_hz", "band centers must be integer Hz") from exc
    if any(band <= 0 for band in bands) or len(set(bands)) != len(bands):
        raise validation_error("INVALID_CONSTRAINT", "constraints.bands_hz", "band centers must be unique positive values")
    for item in room_bands:
        if item not in bands:
            bands.append(item)
    constraints["bands_hz"] = sorted(bands)
    for key in (
        "early_reflection_window_ms",
        "reflection_energy_threshold_db",
        "direct_window_ms",
        "late_start_ms",
        "edc_fit_start_db",
        "edc_fit_end_db",
        "eq_max_boost_db",
        "eq_max_cut_db",
        "total_gain_margin_db",
        "target_drr_db",
    ):
        constraints[key] = _number(constraints[key], f"constraints.{key}", "INVALID_CONSTRAINT")
    if constraints["early_reflection_window_ms"] <= 0 or constraints["direct_window_ms"] <= 0:
        raise validation_error("INVALID_CONSTRAINT", "constraints.early_reflection_window_ms", "time windows must be positive")
    if constraints["reflection_energy_threshold_db"] > 0:
        raise validation_error(
            "INVALID_CONSTRAINT",
            "constraints.reflection_energy_threshold_db",
            "reflection threshold must be at or below 0 dB",
        )
    constraints["eq_max_cut_db"] = abs(constraints["eq_max_cut_db"])
    if (
        constraints["eq_max_boost_db"] < 0
        or constraints["eq_max_cut_db"] < 0
        or constraints["total_gain_margin_db"] < 0
    ):
        raise validation_error(
            "INVALID_CONSTRAINT",
            "constraints.eq_max_boost_db",
            "EQ and gain limits must be non-negative magnitudes",
        )
    return constraints


def _normalize_tolerances(data: dict) -> dict:
    raw = data.get("tolerances", {})
    raw = _as_mapping(raw, "tolerances")
    result = dict(DEFAULT_TOLERANCES)
    result.update({key: value for key, value in raw.items() if key in DEFAULT_TOLERANCES})
    for key, value in result.items():
        result[key] = _number(value, f"tolerances.{key}", "INVALID_TOLERANCE")
        if key != "reflection_match_window_ms" and result[key] < 0:
            raise validation_error("INVALID_TOLERANCE", f"tolerances.{key}", "tolerance must not be negative")
    if not (0.0 <= result["coverage_uniformity_min"] <= 1.0):
        raise validation_error(
            "INVALID_TOLERANCE",
            "tolerances.coverage_uniformity_min",
            "uniformity threshold must be between 0 and 1",
        )
    return result


def _normalize_impulse_responses(data: dict, speakers: list[dict], points: list[dict]) -> dict:
    raw = data.get("impulse_responses", data.get("rirs"))
    if raw is None:
        raise validation_error("MISSING_FIELD", "impulse_responses", "impulse responses are required")
    raw = _as_mapping(raw, "impulse_responses")
    package_rate_raw = raw.get("sample_rate_hz", raw.get("sample_rate", raw.get("sampleRateHz")))
    package_rate = (
        _number(package_rate_raw, "impulse_responses.sample_rate_hz", "INVALID_SAMPLE_RATE")
        if package_rate_raw is not None
        else None
    )
    responses_raw = raw.get("responses", raw.get("rir"))
    if responses_raw is None:
        raise validation_error("MISSING_FIELD", "impulse_responses.responses", "speaker responses are required")
    responses_raw = _as_mapping(responses_raw, "impulse_responses.responses")
    speaker_ids = [s["id"] for s in speakers]
    point_ids = [p["id"] for p in points]
    normalized: dict[str, dict[str, list[float]]] = {}
    rates: set[float] = set()
    first_rate_field = "impulse_responses.sample_rate_hz"
    for speaker_id in speaker_ids:
        if speaker_id not in responses_raw:
            raise validation_error(
                "MISSING_IMPULSE_RESPONSE",
                f"impulse_responses.responses.{speaker_id}",
                "missing impulse responses for speaker channel",
            )
        speaker_table = _as_mapping(
            responses_raw[speaker_id],
            f"impulse_responses.responses.{speaker_id}",
            "MISSING_IMPULSE_RESPONSE",
        )
        normalized[speaker_id] = {}
        for point_id in point_ids:
            if point_id not in speaker_table:
                raise validation_error(
                    "MISSING_IMPULSE_RESPONSE",
                    f"impulse_responses.responses.{speaker_id}.{point_id}",
                    "missing impulse response for listening grid point",
                )
            response = speaker_table[point_id]
            response_field = f"impulse_responses.responses.{speaker_id}.{point_id}"
            response_rate = None
            if isinstance(response, dict):
                rate_raw = response.get("sample_rate_hz", response.get("sample_rate", response.get("sampleRateHz")))
                if rate_raw is not None:
                    response_rate = _number(rate_raw, f"{response_field}.sample_rate_hz", "INVALID_SAMPLE_RATE")
                samples_raw = response.get("samples", response.get("values"))
            else:
                samples_raw = response
            if samples_raw is None:
                raise validation_error(
                    "MISSING_IMPULSE_RESPONSE",
                    f"{response_field}.samples",
                    "impulse response samples are required",
                )
            if not isinstance(samples_raw, list) or not samples_raw:
                raise validation_error(
                    "INVALID_IMPULSE_RESPONSE",
                    f"{response_field}.samples",
                    "impulse response samples must be a non-empty array",
                )
            try:
                samples = np.asarray(samples_raw, dtype=np.float64)
            except (TypeError, ValueError) as exc:
                raise validation_error(
                    "INVALID_IMPULSE_RESPONSE",
                    f"{response_field}.samples",
                    "impulse response samples must all be numeric",
                ) from exc
            if samples.ndim != 1 or not np.all(np.isfinite(samples)):
                raise validation_error(
                    "INVALID_IMPULSE_RESPONSE",
                    f"{response_field}.samples",
                    "impulse response must be a finite one-dimensional sequence",
                )
            if float(np.max(np.abs(samples))) == 0.0:
                raise validation_error(
                    "INVALID_IMPULSE_RESPONSE",
                    f"{response_field}.samples",
                    "impulse response must contain non-zero energy",
                )
            rate = response_rate if response_rate is not None else package_rate
            if rate is None:
                raise validation_error(
                    "INVALID_SAMPLE_RATE",
                    f"{response_field}.sample_rate_hz",
                    "sample rate is missing; it must be declared per response or for the package",
                )
            if rate <= 0:
                raise validation_error("INVALID_SAMPLE_RATE", f"{response_field}.sample_rate_hz", "sample rate must be positive")
            rates.add(round(rate, 10))
            first_rate_field = f"{response_field}.sample_rate_hz"
            normalized[speaker_id][point_id] = [float(value) for value in samples]
    if len(rates) > 1:
        raise validation_error(
            "INCONSISTENT_SAMPLE_RATE",
            first_rate_field,
            "all impulse responses must use one sample rate",
            details=[{"field": f"impulse_responses.sample_rate_hz={rate / 1000000:.1f}MHz", "message": "rate observed"} for rate in sorted(rates)],
        )
    sample_rate = rates.pop()
    return {
        "sample_rate_hz": float(sample_rate),
        "length_samples": max(len(value) for table in normalized.values() for value in table.values()),
        "responses": normalized,
    }


def canonicalize_design(data: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a design package.

    Unknown additive fields are kept, while the acoustic fields below are
    rewritten into a deterministic canonical representation.
    """

    if not isinstance(data, dict):
        raise validation_error("INVALID_DESIGN_PACKAGE", "$", "request body must be a JSON object")
    package = copy.deepcopy(data)
    if "design_package" in package:
        package = _as_mapping(package["design_package"], "design_package")
        package = copy.deepcopy(package)
    room, room_bands = _normalize_room(package)
    listening_area = _normalize_listening_area(package, room, room_bands)
    center = next(p for p in listening_area["points"] if p["id"] == listening_area["center_point_id"])
    speakers = _normalize_speakers(package, room, center["position_m"])
    sources = _normalize_sources(package)
    objects = _normalize_objects(package, speakers["items"], sources)
    constraints = _normalize_constraints(package, room_bands)
    tolerances = _normalize_tolerances(package)
    impulse_responses = _normalize_impulse_responses(package, speakers["items"], listening_area["points"])
    if impulse_responses["sample_rate_hz"] / 2.0 < max(constraints["bands_hz"]) * 1.42:
        band = max(constraints["bands_hz"])
        raise validation_error(
            "INVALID_SAMPLE_RATE",
            "impulse_responses.sample_rate_hz",
            f"sample rate is too low to analyze the {band} Hz octave band",
        )
    design_id = package.get("design_id", package.get("id"))
    if design_id is None:
        design_id = "studio-design-" + hashlib.sha256(
            json.dumps(room, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:12]
    elif not isinstance(design_id, str) or not design_id.strip():
        raise validation_error("INVALID_DESIGN_ID", "design_id", "design id must be a non-empty string")
    canonical = {
        "schema_version": "studio-acoustics/1.0",
        "design_id": design_id.strip(),
        "seed": package.get("seed"),
        "room": room,
        "listening_area": listening_area,
        "speakers": speakers,
        "sources": sources or [],
        "objects": objects,
        "constraints": constraints,
        "tolerances": tolerances,
        "impulse_responses": impulse_responses,
        "analytic_truth": package.get("analytic_truth", package.get("reference_truth")),
        "metadata": package.get("metadata", {}),
    }
    return canonical


def canonical_json_bytes(design: dict[str, Any], include_truth: bool = True) -> bytes:
    value = dict(design)
    if not include_truth:
        value.pop("analytic_truth", None)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def design_fingerprint(design: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(design, include_truth=True)).hexdigest()


def load_design_package(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    return canonicalize_design(data)


def serialize_design(design: dict[str, Any]) -> dict[str, Any]:
    """Return a JSON-safe canonical package (NumPy values already converted)."""

    return copy.deepcopy(design)
