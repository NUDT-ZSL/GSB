"""Deterministic irrigation sensor/weather observation generator."""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from typing import Any, Iterable

import numpy as np

from .config import CROP_PROFILES, date_range, validate_config
from .constants import STATE_LABELS, STATE_LABELS_ZH
from .priors import (
    initial_state_prior,
    seasonal_pressure,
    transition_prior_matrix,
)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def config_fingerprint(config: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(config).encode("utf-8")).hexdigest()


def _round_float(value: float | None, digits: int = 6) -> float | None:
    if value is None:
        return None
    value = float(value)
    if not np.isfinite(value):
        return None
    return round(value, digits)


def _round_series(values: Iterable[float], digits: int = 6) -> list[float]:
    return [float(_round_float(value, digits)) for value in values]


def _anomaly_index_range(
    anomaly: dict[str, Any], start: date, days: int
) -> tuple[int, int]:
    begin = date.fromisoformat(anomaly["start_date"])
    end = date.fromisoformat(anomaly["end_date"])
    lo = max(0, (begin - start).days)
    hi = min(days - 1, (end - start).days)
    return lo, hi


def _weather(
    config: dict[str, Any],
    zone: dict[str, Any],
    zone_index: int,
    anomalies: list[dict[str, Any]],
) -> dict[str, Any]:
    seed = int(config["seed"])
    days = int(config["days"])
    start = date.fromisoformat(config["start_date"])
    rng = np.random.default_rng(np.random.SeedSequence([seed, zone_index, 101]))

    dates = [start + timedelta(days=i) for i in range(days)]
    days_of_year = np.array([d.timetuple().tm_yday for d in dates], dtype=int)
    pressure = np.array(
        [seasonal_pressure(int(doy), zone) for doy in days_of_year],
        dtype=float,
    )

    crop = CROP_PROFILES[zone["crop_type"]]
    yearly_phase = 2.0 * np.pi * (days_of_year - 172.0) / 365.0
    temperature_mean = (
        15.0
        + 9.0 * np.sin(yearly_phase)
        + float(crop["temperature_offset"])
        + 1.8 * (pressure - 0.5)
    )
    temperature = np.empty(days, dtype=float)
    temperature_noise = rng.normal(0.0, 1.0, size=days)
    anomaly = 0.0
    for t in range(days):
        anomaly = 0.72 * anomaly + 0.62 * temperature_noise[t]
        temperature[t] = temperature_mean[t] + 2.1 * anomaly

    rain_probability = np.clip(0.18 + 0.16 * pressure, 0.12, 0.38)
    rain_event = rng.random(days) < rain_probability
    rain_amount = np.where(
        rain_event,
        rng.gamma(shape=1.35, scale=5.2, size=days),
        0.0,
    )
    rain_amount = np.clip(rain_amount, 0.0, 55.0)

    evaporation_noise = rng.normal(0.0, 0.65, size=days)
    evaporation = 1.2 + 0.072 * np.maximum(temperature, 0.0) + evaporation_noise
    evaporation[rain_amount > 4.0] *= 0.55
    evaporation = np.clip(evaporation, 0.25, 18.0)

    # Management records are not sensor readings, but they are needed to
    # explain state transitions (irrigation triggers) in the audit trail.
    irrigation = np.zeros(days, dtype=float)
    interval = max(1, int(zone["irrigation"]["interval_days"]))
    offset = int(rng.integers(0, interval))
    application_mm = float(zone["irrigation"]["application_mm"])
    for t in range(days):
        if t % interval == offset and rain_amount[t] < 5.0:
            irrigation[t] = application_mm

    for anomaly_spec in anomalies:
        lo, hi = _anomaly_index_range(anomaly_spec, start, days)
        kind = anomaly_spec["type"]
        if kind == "drought":
            rain_amount[lo : hi + 1] = 0.0
            irrigation[lo : hi + 1] = 0.0
            temperature[lo : hi + 1] += 4.2
            evaporation[lo : hi + 1] *= 1.32
        elif kind == "heavy_rain":
            total = float(anomaly_spec.get("rain_mm", 80.0))
            width = hi - lo + 1
            weights = np.linspace(1.0, 0.45, width)
            weights /= weights.sum()
            rain_amount[lo : hi + 1] = total * weights
            irrigation[lo : hi + 1] = 0.0
            evaporation[lo : hi + 1] *= 0.45
        elif kind == "missing":
            continue

    return {
        "dates": [d.isoformat() for d in dates],
        "days_of_year": days_of_year.tolist(),
        "seasonal_pressure": pressure,
        "temperature": temperature,
        "precipitation": rain_amount,
        "evaporation": np.clip(evaporation, 0.0, 25.0),
        "irrigation_mm": irrigation,
    }


def _state_sequence(
    config: dict[str, Any],
    zone: dict[str, Any],
    weather: dict[str, Any],
    anomalies: list[dict[str, Any]],
    zone_index: int,
) -> np.ndarray:
    days = int(config["days"])
    rng = np.random.default_rng(
        np.random.SeedSequence([int(config["seed"]), zone_index, 202])
    )
    pressure = weather["seasonal_pressure"]
    states = np.empty(days, dtype=int)
    states[0] = int(rng.choice(3, p=initial_state_prior(zone, float(pressure[0]))))

    for t in range(1, days):
        matrix = transition_prior_matrix(
            zone,
            float(pressure[t]),
            weather_rain=float(weather["precipitation"][t]),
            weather_irrigation=float(weather["irrigation_mm"][t]),
            weather_evaporation=float(weather["evaporation"][t]),
        )
        states[t] = int(rng.choice(3, p=matrix[states[t - 1]]))

    start = date.fromisoformat(config["start_date"])
    for anomaly_spec in anomalies:
        lo, hi = _anomaly_index_range(anomaly_spec, start, days)
        if lo > hi:
            continue
        kind = anomaly_spec["type"]
        if kind == "drought":
            states[lo : hi + 1] = 0
        elif kind == "heavy_rain":
            states[lo : hi + 1] = 2
            if hi + 1 < days:
                states[hi + 1] = 1
        elif kind == "missing":
            continue
    return states


def _state_centres(zone: dict[str, Any]) -> np.ndarray:
    soil = zone["soil"]
    values = soil.get("state_moisture_means")
    if values:
        means = [
            float(values["deficit"]),
            float(values["suitable"]),
            float(values["excess"]),
        ]
    else:
        lower = float(soil["lower_threshold"])
        upper = float(soil["upper_threshold"])
        saturation = float(soil["saturation"])
        means = [
            max(0.02, lower * 0.62),
            (lower + upper) / 2.0,
            (upper + saturation) / 2.0,
        ]
    means = np.array(means, dtype=float)
    means.sort()
    means = np.clip(means, 0.01, float(soil["saturation"]) - 0.005)
    return means


def _observations(
    config: dict[str, Any],
    zone: dict[str, Any],
    weather: dict[str, Any],
    states: np.ndarray,
    anomalies: list[dict[str, Any]],
    zone_index: int,
) -> dict[str, Any]:
    days = int(config["days"])
    rng = np.random.default_rng(
        np.random.SeedSequence([int(config["seed"]), zone_index, 303])
    )
    saturation = float(zone["soil"]["saturation"])
    centres = _state_centres(zone)

    latent = np.empty(days, dtype=float)
    latent[0] = centres[states[0]]
    latent_noise = rng.normal(0.0, 1.0, size=days)
    for t in range(1, days):
        target = centres[states[t]]
        latent[t] = (
            0.24 * latent[t - 1]
            + 0.76 * target
            + 0.004 * latent_noise[t]
        )
        latent[t] = np.clip(latent[t], 0.02, saturation - 0.004)

    sensor_noise = rng.normal(0.0, 0.009, size=days)
    rain_effect = np.minimum(0.045, 0.0007 * weather["precipitation"])
    irrigation_effect = np.minimum(
        0.030, 0.0010 * weather["irrigation_mm"]
    )
    evaporation_effect = np.maximum(
        0.0, 0.0008 * (weather["evaporation"] - 3.0)
    )
    sensor = (
        latent
        + sensor_noise
        + rain_effect
        + irrigation_effect
        - evaporation_effect
    )
    sensor = np.clip(sensor, 0.004, saturation - 0.001)

    missing = {
        "soil_moisture": np.zeros(days, dtype=bool),
        "temperature": np.zeros(days, dtype=bool),
        "precipitation": np.zeros(days, dtype=bool),
        "evaporation": np.zeros(days, dtype=bool),
    }
    out_of_range = {name: np.zeros(days, dtype=bool) for name in missing}

    start = date.fromisoformat(config["start_date"])
    for anomaly_spec in anomalies:
        lo, hi = _anomaly_index_range(anomaly_spec, start, days)
        kind = anomaly_spec["type"]
        if kind == "missing":
            names = anomaly_spec.get("variables", missing.keys())
            for name in names:
                if name not in missing:
                    raise ValueError(f"unknown sensor variable {name!r}")
                missing[name][lo : hi + 1] = True
        elif kind in {"out_of_range", "sensor_spike"}:
            name = anomaly_spec.get("variable", "soil_moisture")
            if name not in missing:
                raise ValueError(f"unknown sensor variable {name!r}")
            value = float(anomaly_spec.get("value", 999.0))
            if name == "soil_moisture":
                sensor[lo : hi + 1] = value
            elif name == "temperature":
                weather["temperature"][lo : hi + 1] = value
            elif name == "precipitation":
                weather["precipitation"][lo : hi + 1] = value
            elif name == "evaporation":
                weather["evaporation"][lo : hi + 1] = value
            out_of_range[name][lo : hi + 1] = True

    # Deterministic intermittent sensor dropouts, on top of the long injected
    # blackout.  Rain dropouts are avoided for large storms so that a hidden
    # heavy-rain trigger is not silently converted to "no rain".
    intermittent_rng = np.random.default_rng(
        np.random.SeedSequence([int(config["seed"]), zone_index, 404])
    )
    for name, probability in (
        ("soil_moisture", 0.020),
        ("temperature", 0.012),
        ("precipitation", 0.010),
        ("evaporation", 0.012),
    ):
        chosen = intermittent_rng.random(days) < probability
        if name == "precipitation":
            chosen &= weather["precipitation"] < 3.0
        missing[name] |= chosen

    observations = {
        "soil_moisture": [
            None if missing["soil_moisture"][t] else _round_float(sensor[t])
            for t in range(days)
        ],
        "temperature": [
            None
            if missing["temperature"][t]
            else _round_float(weather["temperature"][t])
            for t in range(days)
        ],
        "precipitation": [
            None
            if missing["precipitation"][t]
            else _round_float(weather["precipitation"][t])
            for t in range(days)
        ],
        "evaporation": [
            None
            if missing["evaporation"][t]
            else _round_float(weather["evaporation"][t])
            for t in range(days)
        ],
    }
    return {
        "observations": observations,
        "missing_mask": {
            name: mask.tolist() for name, mask in missing.items()
        },
        "out_of_range_mask": {
            name: mask.tolist() for name, mask in out_of_range.items()
        },
        "truth": {
            "root_zone_moisture": _round_series(latent),
            "state_index": states.tolist(),
            "state_label": [STATE_LABELS[index] for index in states],
            "state_label_zh": [
                STATE_LABELS_ZH[STATE_LABELS[index]] for index in states
            ],
        },
    }


def _anomaly_intervals(
    config: dict[str, Any],
    zone_id: str,
) -> list[dict[str, Any]]:
    start = date.fromisoformat(config["start_date"])
    days = int(config["days"])
    intervals: list[dict[str, Any]] = []
    for anomaly_spec in config["anomalies"]:
        if anomaly_spec["zone_id"] != zone_id:
            continue
        lo, hi = _anomaly_index_range(anomaly_spec, start, days)
        if lo > hi:
            continue
        interval = {
            "type": anomaly_spec["type"],
            "start_index": lo,
            "end_index": hi,
            "start_date": (start + timedelta(days=lo)).isoformat(),
            "end_date": (start + timedelta(days=hi)).isoformat(),
            "duration_days": hi - lo + 1,
            "description": anomaly_spec.get("description", ""),
        }
        if anomaly_spec["type"] == "missing":
            interval["affected_variables"] = list(
                anomaly_spec.get("variables", ("soil_moisture",))
            )
        elif anomaly_spec["type"] == "heavy_rain":
            interval["affected_variables"] = [
                "precipitation",
                "soil_moisture",
            ]
            interval["rain_mm"] = float(anomaly_spec.get("rain_mm", 80.0))
        elif anomaly_spec["type"] == "drought":
            interval["affected_variables"] = [
                "soil_moisture",
                "temperature",
                "evaporation",
            ]
        else:
            interval["affected_variables"] = [
                anomaly_spec.get("variable", "soil_moisture")
            ]
        intervals.append(interval)
    return intervals


def generate_dataset(config: dict[str, Any]) -> dict[str, Any]:
    """Generate a byte-stable dataset from a validated config."""

    validate_config(config)
    dates = date_range(config)
    zone_payloads: list[dict[str, Any]] = []

    for zone_index, zone in enumerate(config["zones"]):
        relevant_anomalies = [
            anomaly
            for anomaly in config["anomalies"]
            if anomaly["zone_id"] == zone["zone_id"]
        ]
        weather = _weather(config, zone, zone_index, relevant_anomalies)
        states = _state_sequence(
            config, zone, weather, relevant_anomalies, zone_index
        )
        observed = _observations(
            config,
            zone,
            weather,
            states,
            relevant_anomalies,
            zone_index,
        )
        intervals = _anomaly_intervals(config, zone["zone_id"])
        zone_payloads.append(
            {
                "zone_id": zone["zone_id"],
                "name": zone["name"],
                "crop_type": zone["crop_type"],
                "irrigation_regime": zone["irrigation_regime"],
                "area_ha": float(zone["area_ha"]),
                "seasonal_pressure": _round_series(
                    weather["seasonal_pressure"], 5
                ),
                "observations": observed["observations"],
                "missing_mask": observed["missing_mask"],
                "out_of_range_mask": observed["out_of_range_mask"],
                "truth": observed["truth"],
                "anomaly_intervals": intervals,
                "management": {
                    "irrigation_mm": _round_series(
                        weather["irrigation_mm"], 3
                    ),
                },
            }
        )

    fingerprint = config_fingerprint(config)
    dataset: dict[str, Any] = {
        "schema_version": "1.0",
        "dataset_fingerprint": fingerprint,
        "config_fingerprint": fingerprint,
        "seed": int(config["seed"]),
        "start_date": config["start_date"],
        "days": int(config["days"]),
        "dates": dates,
        "states": list(STATE_LABELS),
        "zones": zone_payloads,
        "generation": {
            "generator": "irrigation-deterministic-v1",
            "deterministic": True,
            "rng": "numpy.PCG64 via SeedSequence",
        },
    }
    # Keep the canonical config inside the dataset.  The serialization path
    # below is sort-keyed, so a repeated generation is byte-identical.
    dataset["config"] = config
    return dataset


def dataset_to_json_bytes(dataset: dict[str, Any]) -> bytes:
    text = json.dumps(
        dataset,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def write_dataset(dataset: dict[str, Any], path: str) -> str:
    payload = dataset_to_json_bytes(dataset)
    digest = hashlib.sha256(payload).hexdigest()
    with open(path, "wb") as handle:
        handle.write(payload)
    return digest
