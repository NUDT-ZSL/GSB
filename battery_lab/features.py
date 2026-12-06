"""Curve feature extraction and chemistry-wise robust normalization."""

from __future__ import annotations

import math
from statistics import median
from typing import Any, Iterable, Mapping, Sequence

import numpy as np


FEATURE_NAMES = (
    "platform_voltage_offset_mv",
    "resistance_rise_rate_mohm_per_100_cycles",
    "abnormal_spike_frequency_per_100_cycles",
    "temperature_rise_rate_c_per_cycle",
)

FEATURE_LABELS = {
    "platform_voltage_offset_mv": "平台电压偏移",
    "resistance_rise_rate_mohm_per_100_cycles": "内阻上升速率",
    "abnormal_spike_frequency_per_100_cycles": "异常尖峰频次",
    "temperature_rise_rate_c_per_cycle": "温升速率",
}

_EPSILON = 1e-12


def _as_float_list(values: Any) -> list[float]:
    if values is None:
        return []
    result: list[float] = []
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            result.append(number)
    return result


def _curve_list(curve_summary: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    for key in ("discharge_curves", "charge_discharge_curves", "curves"):
        value = curve_summary.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, Mapping)]
    return []


def _curve_voltage(curve: Mapping[str, Any]) -> list[float]:
    for key in ("voltage_v", "discharge_voltage_v", "voltage"):
        value = _as_float_list(curve.get(key))
        if value:
            return value
    return []


def _curve_soc(curve: Mapping[str, Any], length: int) -> list[float]:
    for key in ("soc_fraction", "soc", "state_of_charge"):
        value = _as_float_list(curve.get(key))
        if len(value) == length:
            return value
    if length > 0:
        return list(np.linspace(0.0, 1.0, length))
    return []


def _curve_time(curve: Mapping[str, Any], length: int) -> list[float]:
    for key in ("elapsed_s", "timestamps_s", "time_s"):
        value = _as_float_list(curve.get(key))
        if len(value) == length:
            return value
    return []


def _curve_temperature(curve: Mapping[str, Any]) -> list[float]:
    for key in ("temperature_c", "temperatures_c", "temperature"):
        value = _as_float_list(curve.get(key))
        if value:
            return value
    return []


def _cycle_numbers(curve_summary: Mapping[str, Any], curves: Sequence[Mapping[str, Any]]) -> list[float]:
    explicit = _as_float_list(curve_summary.get("cycle_numbers"))
    if explicit:
        return explicit

    result: list[float] = []
    for index, curve in enumerate(curves):
        try:
            result.append(float(curve.get("cycle", index + 1)))
        except (TypeError, ValueError):
            result.append(float(index + 1))
    return result


def _resistance_values(curve_summary: Mapping[str, Any]) -> list[float]:
    for key in (
        "resistance_mohm_by_cycle",
        "internal_resistance_mohm_by_cycle",
        "resistance_mohm",
        "internal_resistance_mohm",
    ):
        values = _as_float_list(curve_summary.get(key))
        if values:
            return values
    return []


def curve_is_complete(curve_summary: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """Return whether the mandatory curve payload is structurally usable.

    Temperature observations are intentionally optional: a missing temperature
    trace lowers recommendation confidence and produces a supplemental
    observation hint instead of a hard 422 response.
    """

    if not isinstance(curve_summary, Mapping):
        return False, ["curve_summary_missing"]

    reasons: list[str] = []
    if curve_summary.get("curve_complete") is False:
        reasons.append("curve_complete_false")

    curves = _curve_list(curve_summary)
    if not curves:
        reasons.append("discharge_curves_missing")

    for index, curve in enumerate(curves):
        voltage = _curve_voltage(curve)
        if len(voltage) < 4:
            reasons.append(f"curve_{index}_voltage_points_lt_4")

    if reasons:
        return False, reasons
    return True, []


def _robust_spike_count(voltage: Sequence[float]) -> int:
    """Count isolated voltage spikes using a local median residual detector."""

    values = np.asarray(voltage, dtype=float)
    if values.size < 5:
        return 0

    residuals: list[float] = []
    for index in range(2, values.size - 2):
        neighbours = values[index - 2 : index + 3]
        expected = float(np.median(neighbours))
        residuals.append(abs(float(values[index]) - expected))

    if not residuals:
        return 0

    residual_array = np.asarray(residuals, dtype=float)
    centre = float(np.median(residual_array))
    mad = float(np.median(np.abs(residual_array - centre)))
    threshold = max(0.02, centre + 6.0 * 1.4826 * mad)

    active = residual_array > threshold
    count = 0
    previous = False
    for flag in active.tolist():
        if flag and not previous:
            count += 1
        previous = flag
    return count


def _median_filter(values: Sequence[float], window: int = 5) -> list[float]:
    """Small local median filter used only for test/helper visibility."""

    if window <= 1 or len(values) < window:
        return [float(value) for value in values]
    half = window // 2
    filtered: list[float] = []
    for index, value in enumerate(values):
        start = max(0, index - half)
        stop = min(len(values), index + half + 1)
        filtered.append(float(median(values[start:stop])))
    return filtered


def _platform_offset(
    chemistry: str,
    curves: Sequence[Mapping[str, Any]],
    chemistry_profiles: Mapping[str, Any],
    availability: dict[str, dict[str, Any]],
) -> float | None:
    if len(curves) < 3:
        availability["platform_voltage_offset_mv"] = {
            "available": False,
            "reason": "insufficient_cycles_for_platform_stability",
            "observations": len(curves),
        }
        return None

    profile = chemistry_profiles.get(chemistry, {})
    try:
        nominal = float(profile["nominal_platform_v"])
    except (KeyError, TypeError, ValueError):
        availability["platform_voltage_offset_mv"] = {
            "available": False,
            "reason": "missing_chemistry_reference_platform",
            "observations": len(curves),
        }
        return None

    plateau_values: list[float] = []
    for curve in curves:
        voltage = _curve_voltage(curve)
        soc = _curve_soc(curve, len(voltage))
        if len(voltage) < 4:
            continue
        middle = [v for v, s in zip(voltage, soc) if 0.2 <= s <= 0.8]
        if not middle:
            middle = voltage[len(voltage) // 5 : max(len(voltage) * 4 // 5, len(voltage) // 5 + 1)]
        if middle:
            plateau_values.append(float(np.median(middle)))

    if not plateau_values:
        availability["platform_voltage_offset_mv"] = {
            "available": False,
            "reason": "platform_region_missing",
            "observations": 0,
        }
        return None

    offset = (float(np.median(plateau_values)) - nominal) * 1000.0
    availability["platform_voltage_offset_mv"] = {
        "available": True,
        "reason": None,
        "observations": len(plateau_values),
    }
    return offset


def _resistance_rate(
    cycles: Sequence[float],
    resistances: Sequence[float],
    availability: dict[str, dict[str, Any]],
) -> float | None:
    length = min(len(cycles), len(resistances))
    if length < 2:
        availability["resistance_rise_rate_mohm_per_100_cycles"] = {
            "available": False,
            "reason": "insufficient_cycles_for_resistance_slope",
            "observations": length,
        }
        return None

    x = np.asarray(cycles[:length], dtype=float)
    y = np.asarray(resistances[:length], dtype=float)
    if float(np.ptp(x)) <= _EPSILON:
        availability["resistance_rise_rate_mohm_per_100_cycles"] = {
            "available": False,
            "reason": "cycle_axis_not_varying",
            "observations": length,
        }
        return None

    slope = float(np.polyfit(x, y, 1)[0]) * 100.0
    availability["resistance_rise_rate_mohm_per_100_cycles"] = {
        "available": True,
        "reason": None,
        "observations": length,
    }
    return slope


def _spike_frequency(
    curves: Sequence[Mapping[str, Any]],
    availability: dict[str, dict[str, Any]],
) -> float | None:
    explicit_total = 0
    explicit_present = False
    detected_total = 0
    analysed = 0

    for curve in curves:
        if "spike_count" in curve:
            try:
                explicit_total += max(0, int(curve["spike_count"]))
                explicit_present = True
            except (TypeError, ValueError):
                pass

        voltage = _curve_voltage(curve)
        if len(voltage) >= 5:
            detected_total += _robust_spike_count(voltage)
            analysed += 1

    if not analysed:
        availability["abnormal_spike_frequency_per_100_cycles"] = {
            "available": False,
            "reason": "no_analysable_voltage_curves",
            "observations": 0,
        }
        return None

    total = explicit_total if explicit_present else detected_total
    frequency = total / float(analysed) * 100.0
    availability["abnormal_spike_frequency_per_100_cycles"] = {
        "available": True,
        "reason": None,
        "observations": analysed,
    }
    return frequency


def _temperature_rate(
    curves: Sequence[Mapping[str, Any]],
    availability: dict[str, dict[str, Any]],
) -> float | None:
    slopes: list[float] = []
    temperature_cycles = 0

    for curve in curves:
        voltage_length = len(_curve_voltage(curve))
        temperature = _curve_temperature(curve)
        if not temperature:
            continue
        temperature_cycles += 1
        length = len(temperature)

        axis = _curve_time(curve, length)
        if not axis:
            axis = _curve_soc(curve, length)
        if not axis or len(axis) < 3:
            continue

        x = np.asarray(axis, dtype=float)
        y = np.asarray(temperature, dtype=float)
        if x.size != y.size:
            size = min(x.size, y.size)
            x, y = x[:size], y[:size]
        span = float(np.ptp(x))
        if span <= _EPSILON:
            continue
        order = np.argsort(x)
        x = (x[order] - float(np.min(x))) / span
        y = y[order]
        slopes.append(float(np.polyfit(x, y, 1)[0]))

    if not slopes:
        availability["temperature_rise_rate_c_per_cycle"] = {
            "available": False,
            "reason": "missing_temperature_observations"
            if temperature_cycles == 0
            else "temperature_axis_incomplete",
            "observations": temperature_cycles,
        }
        return None

    rate = float(np.median(np.asarray(slopes, dtype=float)))
    availability["temperature_rise_rate_c_per_cycle"] = {
        "available": True,
        "reason": None,
        "observations": len(slopes),
    }
    return rate


def extract_features(
    chemistry: str,
    curve_summary: Mapping[str, Any],
    chemistry_profiles: Mapping[str, Any],
) -> dict[str, Any]:
    """Extract the four abnormal features and an availability audit trail."""

    curves = _curve_list(curve_summary)
    cycles = _cycle_numbers(curve_summary, curves)
    resistances = _resistance_values(curve_summary)
    availability: dict[str, dict[str, Any]] = {}

    features = {
        "platform_voltage_offset_mv": _platform_offset(
            chemistry, curves, chemistry_profiles, availability
        ),
        "resistance_rise_rate_mohm_per_100_cycles": _resistance_rate(
            cycles, resistances, availability
        ),
        "abnormal_spike_frequency_per_100_cycles": _spike_frequency(curves, availability),
        "temperature_rise_rate_c_per_cycle": _temperature_rate(curves, availability),
    }

    if cycles:
        cycle_range = [int(min(cycles)), int(max(cycles))]
    else:
        cycle_range = None

    return {
        "cycle_range": cycle_range,
        "features": {name: features[name] for name in FEATURE_NAMES},
        "availability": availability,
    }


def _feature_values(rows: Iterable[Mapping[str, Any]]) -> dict[str, list[float]]:
    result: dict[str, list[float]] = {name: [] for name in FEATURE_NAMES}
    for row in rows:
        features = row.get("features", row)
        if not isinstance(features, Mapping):
            continue
        for name in FEATURE_NAMES:
            try:
                value = float(features[name])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(value):
                result[name].append(value)
    return result


def build_normalizers(history_records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Build median/IQR normalizers independently for each chemistry."""

    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for record in history_records:
        chemistry = str(record.get("chemistry", ""))
        if chemistry:
            grouped.setdefault(chemistry, []).append(record)

    normalizers: dict[str, Any] = {}
    for chemistry, records in sorted(grouped.items()):
        values = _feature_values(records)
        chemistry_normalizers: dict[str, Any] = {}
        for name in FEATURE_NAMES:
            samples = values[name]
            if not samples:
                chemistry_normalizers[name] = {
                    "median": None,
                    "iqr": None,
                    "scale": None,
                    "fallback": "no_samples",
                    "sample_count": 0,
                }
                continue

            array = np.asarray(samples, dtype=float)
            centre = float(np.median(array))
            iqr = float(np.percentile(array, 75) - np.percentile(array, 25))
            fallback = "median_iqr"
            scale = iqr

            if scale <= _EPSILON:
                mad = float(np.median(np.abs(array - centre)))
                scale = mad * 1.4826
                fallback = "median_absolute_deviation"
            if scale <= _EPSILON:
                scale = float(np.std(array))
                fallback = "standard_deviation"
            if scale <= _EPSILON:
                scale = 1.0
                fallback = "unit_scale"

            chemistry_normalizers[name] = {
                "median": centre,
                "iqr": iqr,
                "scale": scale,
                "fallback": fallback,
                "sample_count": int(array.size),
            }
        normalizers[chemistry] = chemistry_normalizers

    return normalizers


def normalize_features(
    chemistry: str,
    raw_features: Mapping[str, Any],
    normalizers: Mapping[str, Any],
) -> dict[str, Any]:
    """Robustly normalize features with the chemistry's historical scale."""

    chemistry_normalizers = normalizers.get(chemistry)
    normalized: dict[str, float | None] = {}
    values: dict[str, Any] = {}

    for name in FEATURE_NAMES:
        try:
            raw = float(raw_features[name])
        except (KeyError, TypeError, ValueError):
            raw = None

        if raw is None or not math.isfinite(raw):
            normalized[name] = None
            values[name] = {"raw": None, "normalized": None}
            continue

        if not chemistry_normalizers:
            normalized[name] = None
            values[name] = {
                "raw": raw,
                "normalized": None,
                "reason": "missing_same_chemistry_normalizer",
            }
            continue

        parameters = chemistry_normalizers.get(name, {})
        centre = parameters.get("median")
        scale = parameters.get("scale")
        if centre is None or scale is None:
            normalized[name] = None
            values[name] = {
                "raw": raw,
                "normalized": None,
                "reason": "feature_normalizer_missing",
            }
            continue

        value = (raw - float(centre)) / float(scale)
        normalized[name] = value
        values[name] = {"raw": raw, "normalized": value}

    return {
        "chemistry": chemistry,
        "normalized": normalized,
        "values": values,
    }


def round_feature_results(result: Mapping[str, Any], digits: int = 6) -> dict[str, Any]:
    """Create JSON-stable rounded feature output without mutating internals."""

    rounded = dict(result)
    rounded["features"] = {
        name: None if result["features"].get(name) is None else round(float(result["features"][name]), digits)
        for name in FEATURE_NAMES
    }
    return rounded
