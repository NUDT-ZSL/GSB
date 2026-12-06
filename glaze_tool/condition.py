"""Glaze formula and firing-curve normalization.

The condition vector is assembled in a fixed, inspectable order:

1. normalized oxide mass fractions;
2. equally spaced firing temperatures.

Raw mass parts are retained next to normalized values. Every vector element has
an explicit source record so downstream regeneration can map a changed field
back to the user's file.
"""

from __future__ import annotations

import math
import csv
from pathlib import Path
from typing import Any

import numpy as np

from .errors import (
    BusinessError,
    E_CURVE_INVALID_SAMPLES,
    E_CURVE_NONFINITE,
    E_CURVE_TIME_NOT_MONOTONIC,
    E_CURVE_TOO_FEW_POINTS,
    E_FORMULA_DUPLICATE_OXIDE,
    E_FORMULA_EMPTY,
    E_FORMULA_NONFINITE,
    E_FORMULA_NONPOSITIVE,
)
from .io_utils import load_json, write_json

DEFAULT_TARGET_SAMPLES = 25


def _load_formula_payload(path: Path) -> Any:
    if path.suffix.lower() == ".csv":
        try:
            with path.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
        except OSError as exc:
            raise BusinessError(
                E_FORMULA_EMPTY,
                f"Unable to read formula CSV: {path}",
                {"path": str(path), "why": str(exc)},
            ) from exc
        entries = []
        for index, row in enumerate(rows):
            name = row.get("oxide", row.get("symbol", row.get("name")))
            value = row.get("mass_parts", row.get("parts", row.get("mass")))
            if name is None or value is None:
                raise BusinessError(
                    E_FORMULA_EMPTY,
                    "Formula CSV needs oxide/symbol and mass_parts columns",
                    {"path": str(path), "row": index + 2},
                )
            entries.append({"symbol": name, "mass_parts": value})
        return {"oxides": entries}
    return load_json(path)


def _load_curve_payload(path: Path) -> Any:
    if path.suffix.lower() == ".csv":
        try:
            with path.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
        except OSError as exc:
            raise BusinessError(
                E_CURVE_TOO_FEW_POINTS,
                f"Unable to read curve CSV: {path}",
                {"path": str(path), "why": str(exc)},
            ) from exc
        points = []
        for index, row in enumerate(rows):
            time_value = row.get("time", row.get("t"))
            temp_value = row.get("temperature", row.get("temp", row.get("T")))
            if time_value is None or temp_value is None:
                raise BusinessError(
                    E_CURVE_TOO_FEW_POINTS,
                    "Curve CSV needs time and temperature columns",
                    {"path": str(path), "row": index + 2},
                )
            points.append({"time": time_value, "temperature": temp_value})
        return {"target_samples": DEFAULT_TARGET_SAMPLES, "points": points}
    return load_json(path)


def _extract_oxide_entries(payload: Any) -> list[tuple[str, float]]:
    if isinstance(payload, list):
        source: Any = payload
    elif not isinstance(payload, dict):
        raise BusinessError(
            E_FORMULA_EMPTY, "Formula file must contain an object with oxide mass parts"
        )
    else:
        source = payload.get("oxides", payload.get("formula", payload))
    entries: list[tuple[str, Any]] = []
    if isinstance(source, dict):
        entries = [(str(name), value) for name, value in source.items()]
    elif isinstance(source, list):
        for index, item in enumerate(source):
            if isinstance(item, dict):
                name = item.get("symbol", item.get("name", item.get("oxide")))
                value = item.get(
                    "mass_parts",
                    item.get("parts", item.get("mass", item.get("value"))),
                )
                if name is None or value is None:
                    raise BusinessError(
                        E_FORMULA_EMPTY,
                        "Each oxide entry must provide symbol/name and mass_parts",
                        {"entry": index},
                    )
                entries.append((str(name), value))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                entries.append((str(item[0]), item[1]))
            else:
                raise BusinessError(
                    E_FORMULA_EMPTY,
                    "Oxide entry has unsupported shape",
                    {"entry": index},
                )
    else:
        raise BusinessError(
            E_FORMULA_EMPTY, "Formula must provide an oxide object or list"
        )

    if not entries:
        raise BusinessError(E_FORMULA_EMPTY, "Formula contains no oxides")

    result: list[tuple[str, float]] = []
    seen: set[str] = set()
    for position, (name, raw_value) in enumerate(entries):
        clean_name = name.strip()
        if not clean_name:
            raise BusinessError(E_FORMULA_EMPTY, "Oxide symbol/name cannot be empty")
        if clean_name in seen:
            raise BusinessError(
                E_FORMULA_DUPLICATE_OXIDE,
                f"Duplicate oxide entry: {clean_name}",
                {"oxide": clean_name, "entry": position},
            )
        seen.add(clean_name)
        try:
            value = float(raw_value)
        except (TypeError, ValueError) as exc:
            raise BusinessError(
                E_FORMULA_NONFINITE,
                f"Mass parts for {clean_name} must be numeric",
                {"oxide": clean_name, "entry": position},
            ) from exc
        if not math.isfinite(value):
            raise BusinessError(
                E_FORMULA_NONFINITE,
                f"Mass parts for {clean_name} are not finite",
                {"oxide": clean_name},
            )
        if value <= 0.0:
            raise BusinessError(
                E_FORMULA_NONPOSITIVE,
                f"Mass parts for {clean_name} must be positive",
                {"oxide": clean_name, "mass_parts": value},
            )
        result.append((clean_name, value))
    return result


def _extract_curve_points(payload: Any) -> tuple[list[float], list[float], int]:
    if isinstance(payload, list):
        payload = {"points": payload}
    if not isinstance(payload, dict):
        raise BusinessError(
            E_CURVE_TOO_FEW_POINTS, "Firing curve must be a JSON object"
        )

    try:
        target_samples = int(payload.get("target_samples", DEFAULT_TARGET_SAMPLES))
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            E_CURVE_INVALID_SAMPLES,
            "target_samples must be an integer",
            {"target_samples": payload.get("target_samples")},
        ) from exc
    if target_samples < 2:
        raise BusinessError(
            E_CURVE_INVALID_SAMPLES,
            "target_samples must be at least 2",
            {"target_samples": target_samples},
        )

    if isinstance(payload.get("points"), list):
        points = payload["points"]
        times: list[Any] = []
        temperatures: list[Any] = []
        for index, point in enumerate(points):
            if isinstance(point, dict):
                times.append(point.get("time", point.get("t")))
                temperatures.append(
                    point.get("temperature", point.get("temp", point.get("T")))
                )
            elif isinstance(point, (list, tuple)) and len(point) == 2:
                times.append(point[0])
                temperatures.append(point[1])
            else:
                raise BusinessError(
                    E_CURVE_TOO_FEW_POINTS,
                    "Curve point has unsupported shape",
                    {"point": index},
                )
    else:
        times = payload.get("time", payload.get("times", []))
        temperatures = payload.get(
            "temperature",
            payload.get("temperatures", payload.get("temp", payload.get("temps", []))),
        )

    if not isinstance(times, list) or not isinstance(temperatures, list):
        raise BusinessError(
            E_CURVE_TOO_FEW_POINTS, "Curve must provide time and temperature arrays"
        )
    if len(times) < 2 or len(temperatures) < 2:
        raise BusinessError(
            E_CURVE_TOO_FEW_POINTS,
            "Firing curve needs at least two time/temperature points",
            {"point_count": min(len(times), len(temperatures))},
        )
    if len(times) != len(temperatures):
        raise BusinessError(
            E_CURVE_TOO_FEW_POINTS,
            "Curve time and temperature arrays must have equal lengths",
            {"time_count": len(times), "temperature_count": len(temperatures)},
        )

    parsed_times: list[float] = []
    parsed_temperatures: list[float] = []
    for index, (time_value, temp_value) in enumerate(zip(times, temperatures)):
        try:
            time_float = float(time_value)
            temp_float = float(temp_value)
        except (TypeError, ValueError) as exc:
            raise BusinessError(
                E_CURVE_NONFINITE,
                "Curve time and temperature values must be numeric",
                {"point": index},
            ) from exc
        if not math.isfinite(time_float) or not math.isfinite(temp_float):
            raise BusinessError(
                E_CURVE_NONFINITE,
                "Curve time and temperature values must be finite",
                {"point": index},
            )
        parsed_times.append(time_float)
        parsed_temperatures.append(temp_float)

    for index in range(1, len(parsed_times)):
        if parsed_times[index] <= parsed_times[index - 1]:
            raise BusinessError(
                E_CURVE_TIME_NOT_MONOTONIC,
                "Curve times must be strictly increasing",
                {
                    "point": index,
                    "previous_time": parsed_times[index - 1],
                    "time": parsed_times[index],
                },
            )
    return parsed_times, parsed_temperatures, target_samples


def normalize_formula(
    formula_path: str | Path,
    source_path: str | Path | None = None,
) -> dict[str, Any]:
    path = Path(formula_path)
    payload = _load_formula_payload(path)
    entries = _extract_oxide_entries(payload)
    total = sum(value for _, value in entries)
    oxide_order = [name for name, _ in entries]
    raw_parts = {name: value for name, value in entries}
    composition = {name: value / total for name, value in entries}

    source = str(source_path if source_path is not None else path)
    fields: list[dict[str, Any]] = []
    values: list[float] = []
    for index, oxide in enumerate(oxide_order):
        value = composition[oxide]
        values.append(value)
        fields.append(
            {
                "vector_index": index,
                "field": f"composition.{oxide}",
                "kind": "composition_fraction",
                "value": value,
                "raw_mass_parts": raw_parts[oxide],
                "source_file": source,
                "source_path": f"oxides.{oxide}",
                "transform": "mass_parts / total_mass_parts",
            }
        )

    return {
        "oxide_order": oxide_order,
        "raw_mass_parts": raw_parts,
        "total_mass_parts": total,
        "normalization_factor": total,
        "normalization_scale": 1.0 / total,
        "composition": composition,
        "composition_values": values,
        "field_sources": fields,
        "source_file": source,
    }


def normalize_curve(
    curve_path: str | Path,
    source_path: str | Path | None = None,
) -> dict[str, Any]:
    path = Path(curve_path)
    payload = _load_curve_payload(path)
    times, temperatures, target_samples = _extract_curve_points(payload)
    sample_times = np.linspace(times[0], times[-1], target_samples, dtype=np.float64)
    sample_temperatures = np.interp(
        sample_times,
        np.asarray(times, dtype=np.float64),
        np.asarray(temperatures, dtype=np.float64),
    )

    source = str(source_path if source_path is not None else path)
    fields: list[dict[str, Any]] = []
    for index, (sample_time, temperature) in enumerate(
        zip(sample_times.tolist(), sample_temperatures.tolist())
    ):
        interval_start = 0
        for point_index in range(1, len(times)):
            if sample_time <= times[point_index] + 1e-12:
                interval_start = point_index - 1
                break
        fields.append(
            {
                "vector_index": index,
                "field": f"temperature.{index:03d}",
                "kind": "interpolated_temperature",
                "value": float(temperature),
                "sample_time": float(sample_time),
                "source_file": source,
                "source_path": f"points[{interval_start}:{interval_start + 2}]",
                "transform": "linear interpolation on equal time grid",
            }
        )

    return {
        "temperature_values": sample_temperatures.tolist(),
        "sample_times": sample_times.tolist(),
        "original_times": times,
        "original_temperatures": temperatures,
        "target_samples": target_samples,
        "field_sources": fields,
        "source_file": source,
    }


def build_condition(
    formula_path: str | Path,
    curve_path: str | Path,
) -> dict[str, Any]:
    formula = normalize_formula(formula_path)
    curve = normalize_curve(curve_path)
    composition_values = formula["composition_values"]
    temperature_values = curve["temperature_values"]
    vector = [float(value) for value in composition_values] + [
        float(value) for value in temperature_values
    ]

    sources: list[dict[str, Any]] = []
    for index, field in enumerate(formula["field_sources"]):
        record = dict(field)
        record["vector_index"] = index
        sources.append(record)
    offset = len(composition_values)
    for index, field in enumerate(curve["field_sources"]):
        record = dict(field)
        record["vector_index"] = offset + index
        sources.append(record)

    from .truth import palette_bounds

    base_low, base_high = palette_bounds(
        np.asarray(composition_values, dtype=np.float64),
        np.asarray(temperature_values, dtype=np.float64),
        formula["oxide_order"],
    )

    return {
        "schema": "glaze-condition/v1",
        "formula": formula,
        "curve": curve,
        "oxide_order": formula["oxide_order"],
        "composition": formula["composition"],
        "composition_values": composition_values,
        "raw_mass_parts": formula["raw_mass_parts"],
        "normalization_factor": formula["normalization_factor"],
        "normalization_scale": formula["normalization_scale"],
        "temperature_values": temperature_values,
        "sample_times": curve["sample_times"],
        "target_samples": curve["target_samples"],
        "vector": vector,
        "field_sources": sources,
        "base_palette_interval": [base_low.tolist(), base_high.tolist()],
    }


def write_condition(
    formula_path: str | Path,
    curve_path: str | Path,
    out_path: str | Path,
) -> dict[str, Any]:
    condition = build_condition(formula_path, curve_path)
    write_json(out_path, condition)
    return condition

