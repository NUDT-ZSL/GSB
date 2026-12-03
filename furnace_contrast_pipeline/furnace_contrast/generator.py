from __future__ import annotations

from dataclasses import asdict
from typing import Any

import numpy as np

from .config import Config
from .constants import ANOMALY_TYPE_LABELS, TOTAL_RAW_CHANNELS

TEXTURE_FEATURE_NAMES = ("roughness", "contrast", "uniformity", "edge_density")


def _jsonable(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _add_temperature_ramp(
    temperature: np.ndarray,
    t: np.ndarray,
    start: int,
    duration: int,
    rng: np.random.Generator,
    rule: dict[str, float | int],
) -> dict[str, Any]:
    ramp_rate = float(rng.uniform(float(rule["rate_min"]), float(rule["rate_max"])))
    ramp_minutes = int(rng.integers(max(3, duration // 2), duration - 1))
    recovery_minutes = int(rng.integers(6, 11))
    peak_delta = ramp_rate * ramp_minutes
    u = t.astype(float) - start
    delta = np.zeros_like(u)

    ramp_mask = (u >= 0) & (u < ramp_minutes)
    delta[ramp_mask] = ramp_rate * u[ramp_mask]
    plateau_mask = (u >= ramp_minutes) & (u < duration)
    delta[plateau_mask] = peak_delta
    recovery_mask = (u >= duration) & (u < duration + recovery_minutes)
    recovery_fraction = np.clip((u[recovery_mask] - duration) / recovery_minutes, 0.0, 1.0)
    delta[recovery_mask] = peak_delta * (1.0 - recovery_fraction)

    temperature[:, 0] += delta
    return {
        "anomaly_label": ANOMALY_TYPE_LABELS["temperature_ramp"],
        "ramp_rate_c_per_min": round(ramp_rate, 4),
        "ramp_minutes": ramp_minutes,
        "peak_delta_c": round(float(peak_delta), 4),
        "recovery_minutes": recovery_minutes,
    }


def _add_surface_fluctuation(
    texture: np.ndarray,
    t: np.ndarray,
    start: int,
    duration: int,
    rng: np.random.Generator,
    rule: dict[str, float | int],
) -> dict[str, Any]:
    frequency = float(rng.uniform(float(rule["frequency_min"]), float(rule["frequency_max"])))
    phase = float(rng.uniform(0.0, 2.0 * np.pi))
    amplitude_scale = float(
        rng.uniform(float(rule["amplitude_scale_min"]), float(rule["amplitude_scale_max"]))
    )
    amplitude = np.array([0.22, 0.16, -0.20, 0.18], dtype=float) * amplitude_scale
    u = t.astype(float) - start
    envelope = np.sin(np.pi * np.clip(u / duration, 0.0, 1.0))
    oscillation = 0.72 + 0.28 * np.sin(2.0 * np.pi * frequency * u + phase)
    delta = envelope[:, None] * oscillation[:, None] * amplitude[None, :]

    event_mask = (t >= start) & (t < start + duration)
    texture[event_mask] += rng.normal(0.0, 0.018, size=(int(event_mask.sum()), texture.shape[1]))
    texture += delta
    return {
        "anomaly_label": ANOMALY_TYPE_LABELS["surface_texture_fluctuation"],
        "frequency_cycles_per_minute": round(frequency, 4),
        "phase_rad": round(phase, 4),
        "amplitude": [round(float(v), 4) for v in amplitude],
        "feature_names": list(TEXTURE_FEATURE_NAMES),
        "extra_noise_std": 0.018,
    }


def _add_pressure_drop(
    pressure: np.ndarray,
    t: np.ndarray,
    start: int,
    duration: int,
    rng: np.random.Generator,
    rule: dict[str, float | int],
) -> dict[str, Any]:
    magnitude = float(rng.uniform(float(rule["magnitude_min"]), float(rule["magnitude_max"])))
    drop_minutes = int(
        rng.integers(
            int(rule["drop_minutes_min"]),
            int(rule["drop_minutes_max"]) + 1,
        )
    )
    recovery_minutes = int(rng.integers(5, 9))
    u = t.astype(float) - start
    delta = np.zeros_like(u)

    drop_mask = (u >= 0) & (u < drop_minutes)
    delta[drop_mask] = -magnitude * (u[drop_mask] / drop_minutes)
    low_mask = (u >= drop_minutes) & (u < duration)
    delta[low_mask] = -magnitude
    recovery_mask = (u >= duration) & (u < duration + recovery_minutes)
    recovery_fraction = np.clip((u[recovery_mask] - duration) / recovery_minutes, 0.0, 1.0)
    delta[recovery_mask] = -magnitude * (1.0 - recovery_fraction)

    pressure[:, 0] += delta
    return {
        "anomaly_label": ANOMALY_TYPE_LABELS["pressure_drop"],
        "drop_magnitude_pa": round(magnitude, 4),
        "drop_minutes": drop_minutes,
        "low_duration_minutes": max(0, duration - drop_minutes),
        "recovery_minutes": recovery_minutes,
    }


def generate_dataset(cfg: Config) -> dict[str, Any]:
    """Generate all kiln-minute series, events and separate defect reports."""
    rng = np.random.default_rng(cfg.seed)
    mapping = cfg.defect_mapping
    anomaly_types = list(mapping.keys())
    n_minutes = cfg.minutes_per_kiln
    t = np.arange(n_minutes, dtype=int)

    kiln_series: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    batch_defect_reports: list[dict[str, Any]] = []
    event_serial = 0

    centers = np.linspace(int(n_minutes * 0.16), int(n_minutes * 0.72), cfg.events_per_kiln)

    for kiln_index in range(cfg.n_kilns):
        kiln_id = f"K{kiln_index + 1:02d}"
        temp_phase = float(rng.uniform(0.0, 2.0 * np.pi))
        texture_phase = rng.uniform(0.0, 2.0 * np.pi, size=cfg.texture_dim)
        pressure_phase = float(rng.uniform(0.0, 2.0 * np.pi))

        temperature_base = 1545.0 + float(rng.uniform(-7.0, 7.0))
        temperature = (
            temperature_base
            + 2.5 * np.sin(2.0 * np.pi * t / 100.0 + temp_phase)
            + rng.normal(0.0, 1.0, size=n_minutes)
        )[:, None].astype(float)

        texture_base = np.array([0.43, 0.19, 0.70, 0.30], dtype=float) + rng.normal(
            0.0, 0.015, size=cfg.texture_dim
        )
        texture = (
            texture_base[None, :]
            + 0.025 * np.sin(2.0 * np.pi * t[:, None] / 80.0 + texture_phase[None, :])
            + rng.normal(0.0, 0.011, size=(n_minutes, cfg.texture_dim))
        )

        pressure_base = 36.0 + float(rng.uniform(-3.0, 3.0))
        pressure = (
            pressure_base
            + 1.1 * np.sin(2.0 * np.pi * t / 120.0 + pressure_phase)
            + rng.normal(0.0, 0.22, size=n_minutes)
        )[:, None].astype(float)

        kiln_events: list[str] = []
        for event_slot in range(cfg.events_per_kiln):
            anomaly_type = anomaly_types[(event_slot + kiln_index) % len(anomaly_types)]
            target = mapping[anomaly_type]
            center = float(centers[event_slot] + rng.integers(-5, 6))
            event_rule = cfg.event_rules[anomaly_type]

            duration = int(
                rng.integers(
                    int(event_rule["duration_min"]),
                    int(event_rule["duration_max"]) + 1,
                )
            )

            start = int(round(center - duration / 2.0))
            start = max(6, min(start, n_minutes - duration - 8))
            end = start + duration

            if anomaly_type == "temperature_ramp":
                event_params = _add_temperature_ramp(
                    temperature, t, start, duration, rng, event_rule
                )
            elif anomaly_type == "surface_texture_fluctuation":
                event_params = _add_surface_fluctuation(
                    texture, t, start, duration, rng, event_rule
                )
            else:
                event_params = _add_pressure_drop(
                    pressure, t, start, duration, rng, event_rule
                )

            event_serial += 1
            event_id = f"EV-{kiln_index + 1:02d}-{event_slot + 1:02d}-{event_serial:04d}"
            batch_report_id = f"RPT-{event_serial:04d}"
            defect_record_id = f"DR-CAT-{target['code']}"
            reported_minute = int(min(n_minutes - 1, end + rng.integers(12, 37)))
            event = {
                "event_id": event_id,
                "event_serial": event_serial,
                "kiln_id": kiln_id,
                "kiln_index": kiln_index,
                "event_slot": event_slot,
                "anomaly_type": anomaly_type,
                "anomaly_label": ANOMALY_TYPE_LABELS[anomaly_type],
                "defect_code": target["code"],
                "defect_category": target["name"],
                "defect_record_id": defect_record_id,
                "batch_report_id": batch_report_id,
                "start_minute": start,
                "end_minute": end,
                "duration_minutes": duration,
                "parameters": event_params,
            }
            events.append(event)
            kiln_events.append(event_id)

            batch_defect_reports.append(
                {
                    "batch_report_id": batch_report_id,
                    "defect_record_id": defect_record_id,
                    "batch_id": f"BATCH-{kiln_id}-{event_slot + 1:02d}",
                    "kiln_id": kiln_id,
                    "kiln_index": kiln_index,
                    "defect_code": target["code"],
                    "defect_category": target["name"],
                    "anomaly_type": anomaly_type,
                    "anomaly_label": ANOMALY_TYPE_LABELS[anomaly_type],
                    "event_id": event_id,
                    "reported_minute": reported_minute,
                    "severity": round(float(rng.uniform(0.42, 1.0)), 4),
                    "report_source_system": "defect_report_system",
                    "truth_link_source": "fixed_seed_rule_generator",
                }
            )

        kiln_series.append(
            {
                "kiln_id": kiln_id,
                "kiln_index": kiln_index,
                "minutes": n_minutes,
                "temperature": temperature,
                "texture": texture,
                "pressure": pressure,
                "texture_feature_names": list(TEXTURE_FEATURE_NAMES),
                "event_ids": kiln_events,
            }
        )

    return {
        "seed": cfg.seed,
        "generator": "fixed_seed_glass_furnace_rule_generator_v1",
        "sample_interval_minutes": cfg.sample_interval_minutes,
        "total_raw_channels": TOTAL_RAW_CHANNELS,
        "texture_feature_names": list(TEXTURE_FEATURE_NAMES),
        "defect_mapping": _jsonable(mapping),
        "anomaly_type_labels": _jsonable(ANOMALY_TYPE_LABELS),
        "config": asdict(cfg),
        "kiln_series": kiln_series,
        "events": events,
        "defect_records": [
            {
                "defect_record_id": f"DR-CAT-{target['code']}",
                "record_type": "defect_category_record",
                "defect_code": target["code"],
                "defect_category": target["name"],
                "anomaly_type": anomaly_type,
                "anomaly_label": ANOMALY_TYPE_LABELS[anomaly_type],
                "batch_report_count": sum(
                    1 for event in events if event["defect_code"] == target["code"]
                ),
                "batch_report_ids": [
                    event["batch_report_id"]
                    for event in events
                    if event["defect_code"] == target["code"]
                ],
                "association_granularity": "defect_category",
                "source_system": "defect_report_system_category_index",
                "truth_mapping": "anomaly_type_to_defect_category",
            }
            for anomaly_type, target in mapping.items()
        ],
        "batch_defect_reports": batch_defect_reports,
    }


def save_raw_arrays(dataset: dict[str, Any], path: str) -> None:
    temperature = np.stack([kiln["temperature"] for kiln in dataset["kiln_series"]], axis=0)
    texture = np.stack([kiln["texture"] for kiln in dataset["kiln_series"]], axis=0)
    pressure = np.stack([kiln["pressure"] for kiln in dataset["kiln_series"]], axis=0)
    raw_channels = np.concatenate([temperature, texture, pressure], axis=2)
    np.savez_compressed(
        path,
        temperature=temperature,
        texture=texture,
        pressure=pressure,
        raw_channels=raw_channels,
        seed=np.array(dataset["seed"]),
    )
