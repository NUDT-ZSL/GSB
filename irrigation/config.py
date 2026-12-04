"""Configuration objects and deterministic default scenario."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any


CROP_PROFILES: dict[str, dict[str, Any]] = {
    "wheat": {
        "name_zh": "小麦",
        "water_demand": 0.82,
        "drought_sensitivity": 0.85,
        "excess_sensitivity": 0.65,
        "season_start_doy": 80,
        "season_end_doy": 205,
        "temperature_offset": -1.0,
    },
    "maize": {
        "name_zh": "玉米",
        "water_demand": 1.08,
        "drought_sensitivity": 1.12,
        "excess_sensitivity": 0.80,
        "season_start_doy": 100,
        "season_end_doy": 245,
        "temperature_offset": 1.5,
    },
    "rice": {
        "name_zh": "水稻",
        "water_demand": 1.22,
        "drought_sensitivity": 1.35,
        "excess_sensitivity": 1.10,
        "season_start_doy": 105,
        "season_end_doy": 240,
        "temperature_offset": 2.0,
    },
    "cotton": {
        "name_zh": "棉花",
        "water_demand": 0.92,
        "drought_sensitivity": 0.72,
        "excess_sensitivity": 0.85,
        "season_start_doy": 95,
        "season_end_doy": 260,
        "temperature_offset": 2.5,
    },
}

IRRIGATION_PROFILES: dict[str, dict[str, float]] = {
    "deficit": {
        "intensity": 0.45,
        "recovery_boost": 0.055,
        "deficit_persistence": 0.045,
        "excess_risk": -0.035,
        "maintenance_fraction": 0.20,
    },
    "scheduled": {
        "intensity": 0.72,
        "recovery_boost": 0.095,
        "deficit_persistence": 0.005,
        "excess_risk": 0.025,
        "maintenance_fraction": 0.30,
    },
    "full": {
        "intensity": 1.00,
        "recovery_boost": 0.135,
        "deficit_persistence": -0.035,
        "excess_risk": 0.070,
        "maintenance_fraction": 0.42,
    },
    "rainfed": {
        "intensity": 0.05,
        "recovery_boost": 0.010,
        "deficit_persistence": 0.095,
        "excess_risk": -0.050,
        "maintenance_fraction": 0.05,
    },
}


def _zone(
    zone_id: str,
    name: str,
    crop_type: str,
    regime: str,
    area_ha: float,
    saturation: float,
    field_capacity: float,
    lower_threshold: float,
    upper_threshold: float,
    state_means: tuple[float, float, float],
    root_depth_mm: float,
    interval_days: int,
    application_mm: float,
    efficiency: float,
    target_moisture: float,
    max_application_mm: float,
) -> dict[str, Any]:
    return {
        "zone_id": zone_id,
        "name": name,
        "crop_type": crop_type,
        "irrigation_regime": regime,
        "area_ha": area_ha,
        "root_zone_depth_mm": root_depth_mm,
        "soil": {
            "saturation": saturation,
            "field_capacity": field_capacity,
            "lower_threshold": lower_threshold,
            "upper_threshold": upper_threshold,
            "state_moisture_means": {
                "deficit": state_means[0],
                "suitable": state_means[1],
                "excess": state_means[2],
            },
        },
        "irrigation": {
            "interval_days": interval_days,
            "application_mm": application_mm,
            "efficiency": efficiency,
            "target_moisture": target_moisture,
            "max_application_mm": max_application_mm,
        },
        "physical_ranges": {
            "soil_moisture": [0.0, saturation],
            "temperature": [-25.0, 60.0],
            "precipitation": [0.0, 300.0],
            "evaporation": [0.0, 25.0],
        },
    }


def build_default_config(
    *,
    seed: int = 20240601,
    start_date: str = "2024-04-01",
    days: int = 120,
) -> dict[str, Any]:
    """Build a complete, reproducible demonstration scenario.

    Anomaly windows are expressed as inclusive ISO dates.  They are placed
    relative to ``start_date`` so a longer/shorter observation window keeps a
    valid scenario.
    """

    start = date.fromisoformat(start_date)
    if days < 1:
        raise ValueError("days must be positive")

    drought_start = min(days - 1, max(0, int(days * 0.24)))
    drought_end = min(days - 1, drought_start + 14)
    rain_start = min(days - 1, max(0, int(days * 0.46)))
    rain_end = min(days - 1, rain_start + 2)
    missing_start = min(days - 1, max(0, int(days * 0.59)))
    missing_end = min(days - 1, missing_start + 9)

    config: dict[str, Any] = {
        "schema_version": "1.0",
        "seed": int(seed),
        "start_date": start_date,
        "days": int(days),
        "confidence_floor": 0.58,
        "hmm": {
            "max_iterations": 40,
            "convergence_tolerance": 1e-5,
            "transition_prior_strength": 7.0,
            "emission_variance_floor": 1e-4,
            "missing_variance_inflation": 1.8,
            "interpolated_emission_weight": 0.55,
        },
        "decision": {
            "rain_trigger_mm": 3.0,
            "missing_context_radius_days": 3,
            "transition_min_posterior_delta": 0.15,
            "parameter_drift_mean_moisture": 0.025,
            "parameter_drift_transition": 0.08,
        },
        "anomalies": [
            {
                "type": "drought",
                "zone_id": "Z1",
                "start_date": (start + timedelta(days=drought_start)).isoformat(),
                "end_date": (start + timedelta(days=drought_end)).isoformat(),
                "description": "持续高温少雨，根区含水状态连续进入缺水档",
            },
            {
                "type": "heavy_rain",
                "zone_id": "Z2",
                "start_date": (start + timedelta(days=rain_start)).isoformat(),
                "end_date": (start + timedelta(days=rain_end)).isoformat(),
                "rain_mm": 82.0,
                "description": "强降水后土壤湿度骤升并进入过湿档",
            },
            {
                "type": "missing",
                "zone_id": "Z3",
                "start_date": (
                    start + timedelta(days=missing_start)
                ).isoformat(),
                "end_date": (start + timedelta(days=missing_end)).isoformat(),
                "variables": list(
                    (
                        "soil_moisture",
                        "temperature",
                        "precipitation",
                        "evaporation",
                    )
                ),
                "description": "连续传感器缺测，用于检查插补与跃迁可信度标注",
            },
        ],
        "zones": [
            _zone(
                "Z1",
                "东区-小麦",
                "wheat",
                "deficit",
                12.5,
                0.44,
                0.30,
                0.20,
                0.34,
                (0.14, 0.27, 0.39),
                900,
                12,
                22.0,
                0.72,
                0.285,
                35.0,
            ),
            _zone(
                "Z2",
                "南区-玉米",
                "maize",
                "scheduled",
                18.0,
                0.46,
                0.32,
                0.21,
                0.35,
                (0.15, 0.285, 0.405),
                800,
                8,
                28.0,
                0.78,
                0.305,
                45.0,
            ),
            _zone(
                "Z3",
                "西区-水稻",
                "rice",
                "full",
                10.0,
                0.50,
                0.38,
                0.30,
                0.42,
                (0.24, 0.36, 0.46),
                550,
                5,
                35.0,
                0.80,
                0.375,
                55.0,
            ),
            _zone(
                "Z4",
                "北区-棉花",
                "cotton",
                "deficit",
                15.0,
                0.45,
                0.30,
                0.19,
                0.33,
                (0.13, 0.265, 0.395),
                1000,
                14,
                24.0,
                0.70,
                0.29,
                38.0,
            ),
        ],
    }
    validate_config(config)
    return config


def clone_default_config() -> dict[str, Any]:
    return copy.deepcopy(DEFAULT_CONFIG)


def validate_config(config: dict[str, Any]) -> None:
    required = ("seed", "start_date", "days", "zones", "anomalies")
    missing = [key for key in required if key not in config]
    if missing:
        raise ValueError(f"config missing required keys: {missing}")
    if not config["zones"]:
        raise ValueError("config must contain at least one zone")
    date.fromisoformat(config["start_date"])
    if int(config["days"]) < 1:
        raise ValueError("days must be positive")
    zone_ids = {zone["zone_id"] for zone in config["zones"]}
    if len(zone_ids) != len(config["zones"]):
        raise ValueError("zone_id values must be unique")
    for anomaly in config["anomalies"]:
        if anomaly["zone_id"] not in zone_ids:
            raise ValueError(
                f"anomaly references unknown zone {anomaly['zone_id']!r}"
            )
        start = date.fromisoformat(anomaly["start_date"])
        end = date.fromisoformat(anomaly["end_date"])
        if end < start:
            raise ValueError("anomaly end_date must not precede start_date")

    for zone in config["zones"]:
        if zone["crop_type"] not in CROP_PROFILES:
            raise ValueError(f"unknown crop_type {zone['crop_type']!r}")
        if zone["irrigation_regime"] not in IRRIGATION_PROFILES:
            raise ValueError(
                f"unknown irrigation_regime {zone['irrigation_regime']!r}"
            )
        soil = zone["soil"]
        if not (
            0.0
            < soil["lower_threshold"]
            < soil["field_capacity"]
            < soil["saturation"]
        ):
            raise ValueError(f"invalid soil thresholds for {zone['zone_id']}")
        if soil["upper_threshold"] <= soil["lower_threshold"]:
            raise ValueError(
                f"upper_threshold must exceed lower_threshold for {zone['zone_id']}"
            )
        if soil["upper_threshold"] >= soil["saturation"]:
            raise ValueError(f"upper_threshold must be below saturation for {zone['zone_id']}")


def zone_config(config: dict[str, Any], zone_id: str) -> dict[str, Any]:
    for zone in config["zones"]:
        if zone["zone_id"] == zone_id:
            return zone
    raise KeyError(f"unknown zone_id {zone_id!r}")


def date_range(config: dict[str, Any]) -> list[str]:
    start = date.fromisoformat(config["start_date"])
    return [(start + timedelta(days=i)).isoformat() for i in range(int(config["days"]))]


DEFAULT_CONFIG = build_default_config()
