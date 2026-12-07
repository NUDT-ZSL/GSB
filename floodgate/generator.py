"""Deterministic flood-gate telemetry sample generator.

The generator deliberately uses SHA-256 derived pseudo-noise instead of
``random`` so that a seed produces byte-identical JSONL and truth files on
any Python 3 runtime.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .util import (
    METRIC_ORDER,
    atomic_write_json,
    atomic_write_text,
    iso_time,
    normalize_metric,
    round_value,
    sha256_bytes,
    stable_noise,
    stable_text,
)


BASE_EPOCH = datetime.fromisoformat("2026-07-01T08:00:00+08:00").timestamp()
TICK_SECONDS = 60
TICK_COUNT = 36


@dataclass(frozen=True)
class StationSpec:
    station_id: str
    base_level: float
    flood_amplitude: float
    flood_start: int
    flood_peak: int
    flow_base: float
    flow_level_coefficient: float
    flow_opening_coefficient: float
    base_opening: float
    opening_knots: tuple[tuple[float, float], ...]


STATIONS: tuple[StationSpec, ...] = (
    StationSpec(
        station_id="S1",
        base_level=4.2,
        flood_amplitude=3.9,
        flood_start=9,
        flood_peak=16,
        flow_base=12.0,
        flow_level_coefficient=0.90,
        flow_opening_coefficient=0.65,
        base_opening=0.20,
        opening_knots=(
            (3.8, 0.14),
            (4.2, 0.20),
            (4.8, 0.35),
            (5.2, 0.70),
            (5.8, 1.30),
            (6.5, 2.00),
            (7.2, 2.70),
            (8.2, 3.20),
        ),
    ),
    StationSpec(
        station_id="S2",
        base_level=4.0,
        flood_amplitude=3.3,
        flood_start=11,
        flood_peak=18,
        flow_base=10.3,
        flow_level_coefficient=0.82,
        flow_opening_coefficient=0.58,
        base_opening=0.18,
        opening_knots=(
            (3.6, 0.13),
            (4.0, 0.18),
            (4.6, 0.31),
            (5.1, 0.62),
            (5.7, 1.18),
            (6.4, 1.82),
            (7.1, 2.45),
            (7.8, 2.95),
        ),
    ),
    StationSpec(
        station_id="S3",
        base_level=3.8,
        flood_amplitude=2.7,
        flood_start=13,
        flood_peak=20,
        flow_base=-8.4,
        flow_level_coefficient=-0.72,
        flow_opening_coefficient=-0.54,
        base_opening=0.16,
        opening_knots=(
            (3.4, 0.12),
            (3.8, 0.16),
            (4.4, 0.28),
            (4.9, 0.56),
            (5.5, 1.05),
            (6.2, 1.62),
            (6.9, 2.18),
            (7.6, 2.62),
        ),
    ),
)


SCENARIO_SPECS: dict[str, dict[str, Any]] = {
    "steep_level_blackout": {
        "default_seed": 1041,
        "description": "S1 水位陡升期间水位探针整段全缺，开度与流量仍可观测。",
        "missing": {
            "S1": {"water_level": ((9, 23),)},
        },
        "duplicate_keys": {
            "S1": {"water_level": (8,)},
            "S2": {"flow": (7,)},
        },
        "unestimable_expectation": False,
    },
    "adjacent_flow_reverse": {
        "default_seed": 2042,
        "description": "S2 流量探针缺失，上下游 S1/S3 同一时刻流量方向相反。",
        "missing": {
            "S2": {
                "water_level": ((14, 24),),
                "flow": ((15, 24),),
            },
        },
        "duplicate_keys": {
            "S2": {"flow": (13,)},
            "S3": {"flow": (9,)},
        },
        "unestimable_expectation": False,
    },
    "cooling_gap": {
        "default_seed": 3043,
        "description": "S1 水位缺口跨越冷却窗口；局部三个站水位同时缺失形成不可估计盲区。",
        "missing": {
            "S1": {
                "water_level": ((12, 21),),
                "flow": ((17, 18),),
            },
            "S2": {"water_level": ((17, 18),)},
            "S3": {"water_level": ((17, 18),)},
        },
        "duplicate_keys": {
            "S1": {"gate_opening": (11,)},
            "S2": {"water_level": (10,)},
        },
        "unestimable_expectation": True,
    },
}


def _piecewise(knots: tuple[tuple[float, float], ...], x: float) -> float:
    if x <= knots[0][0]:
        return knots[0][1]
    for (x0, y0), (x1, y1) in zip(knots, knots[1:]):
        if x0 <= x <= x1:
            ratio = (x - x0) / (x1 - x0)
            return y0 + ratio * (y1 - y0)
    return knots[-1][1]


def _physical_value(
    spec: StationSpec, metric: str, tick: int, scenario: str
) -> float:
    if tick < spec.flood_start or tick > spec.flood_peak + 12:
        stage = 0.0
    elif tick <= spec.flood_peak:
        phase = (tick - spec.flood_start) / float(spec.flood_peak - spec.flood_start)
        stage = math.sin(phase * math.pi / 2.0) ** 1.35
    else:
        phase = (tick - spec.flood_peak) / 12.0
        stage = max(0.0, 1.0 - phase) ** 1.7

    wave = 0.035 * math.sin((tick + int(spec.station_id[-1])) * 0.65)
    level = spec.base_level + spec.flood_amplitude * stage + wave
    opening = _piecewise(spec.opening_knots, level)

    # S3 has a negative flow baseline, representing tidal/backflow propagation.
    flow = (
        spec.flow_base
        + spec.flow_level_coefficient * (level - spec.base_level)
        + spec.flow_opening_coefficient * (opening - spec.base_opening)
    )

    if metric == "water_level":
        return level
    if metric == "gate_opening":
        return max(0.0, opening)
    if metric == "flow":
        return flow
    raise ValueError(f"unknown metric: {metric}")


def _noise(seed: int, scenario: str, station: str, metric: str, tick: int) -> float:
    amplitude = {"water_level": 0.018, "gate_opening": 0.008, "flow": 0.10}[metric]
    return (stable_noise(seed, scenario, station, metric, tick) - 0.5) * 2.0 * amplitude


def _endpoint(station: str, metric: str) -> str:
    suffix = {"water_level": "WL-01", "gate_opening": "GO-01", "flow": "FL-01"}[metric]
    return f"{station}-{suffix}"


def _relations_for_station(spec: StationSpec) -> list[dict[str, Any]]:
    level_coeff = spec.flow_level_coefficient
    opening_coeff = spec.flow_opening_coefficient
    level_intercept = spec.base_level - spec.flow_base / level_coeff
    opening_intercept = -opening_coeff / level_coeff
    return [
        {
            "relation_id": f"{spec.station_id}-LEVEL-FROM-FLOW-OPENING",
            "station_id": spec.station_id,
            "target_metric": "water_level",
            "kind": "linear",
            "inputs": [
                {"metric": "flow", "coefficient": round_value(1.0 / level_coeff, 8)},
                {
                    "metric": "gate_opening",
                    "coefficient": round_value(opening_intercept, 8),
                },
            ],
            "intercept": round_value(level_intercept, 8),
            "base_confidence": 0.88,
            "priority": 1,
            "valid_ranges": {
                "flow": [-20.0, 30.0],
                "gate_opening": [0.0, 4.0],
            },
            "description": "同站流量与开度按水位—开度—流量线性门限关系反推水位",
        },
        {
            "relation_id": f"{spec.station_id}-FLOW-FROM-LEVEL-OPENING",
            "station_id": spec.station_id,
            "target_metric": "flow",
            "kind": "linear",
            "inputs": [
                {
                    "metric": "water_level",
                    "coefficient": spec.flow_level_coefficient,
                },
                {
                    "metric": "gate_opening",
                    "coefficient": spec.flow_opening_coefficient,
                },
            ],
            "intercept": round_value(
                spec.flow_base
                - spec.flow_level_coefficient * spec.base_level
                - spec.flow_opening_coefficient * spec.base_opening,
                8,
            ),
            "base_confidence": 0.86,
            "priority": 1,
            "valid_ranges": {
                "water_level": [2.5, 9.0],
                "gate_opening": [0.0, 4.0],
            },
            "description": "同站水位与开度按水位—开度—流量线性门限关系推算流量",
        },
        {
            "relation_id": f"{spec.station_id}-OPENING-FROM-LEVEL",
            "station_id": spec.station_id,
            "target_metric": "gate_opening",
            "kind": "piecewise_linear",
            "driver_metric": "water_level",
            "table": [
                {"input_at_least": x, "target_value": y}
                for x, y in spec.opening_knots
            ],
            "interpolate": True,
            "base_confidence": 0.82,
            "priority": 1,
            "valid_ranges": {"water_level": [3.0, 8.5]},
            "description": "同站水位按闸门开度门限表估算开度",
        },
    ]


def _services_for_scenario(scenario: str) -> list[dict[str, Any]]:
    return [
        {
            "service_id": "telemetry-collector",
            "role": "telemetry_collector",
            "description": "闸站遥测采集服务",
            "initial_replicas": 3,
            "min_replicas": 2,
            "max_replicas": 10,
            "max_step": 2,
            "cooldown_ticks": 2,
            "aggregation": "max",
            "indicators": [
                {
                    "station_id": "S1",
                    "metric": "water_level",
                    "thresholds": [
                        {"at_least": 0.0, "replicas": 2},
                        {"at_least": 4.6, "replicas": 4},
                        {"at_least": 5.5, "replicas": 6},
                        {"at_least": 6.5, "replicas": 8},
                        {"at_least": 7.3, "replicas": 10},
                    ],
                }
            ],
        },
        {
            "service_id": "gate-control-confirm",
            "role": "remote_control_confirm",
            "description": "远程闸门控制确认服务",
            "initial_replicas": 3,
            "min_replicas": 2,
            "min_retained_replicas": 3,
            "max_replicas": 8,
            "max_step": 1,
            "cooldown_ticks": 3,
            "aggregation": "max",
            "indicators": [
                {
                    "station_id": "S1",
                    "metric": "water_level",
                    "thresholds": [
                        {"at_least": 0.0, "replicas": 3},
                        {"at_least": 4.5, "replicas": 4},
                        {"at_least": 5.4, "replicas": 5},
                        {"at_least": 6.3, "replicas": 6},
                        {"at_least": 7.2, "replicas": 7},
                        {"at_least": 7.8, "replicas": 8},
                    ],
                },
                {
                    "station_id": "S2",
                    "metric": "flow",
                    "thresholds": [
                        {"at_least": -20.0, "replicas": 3},
                        {"at_least": 10.5, "replicas": 4},
                        {"at_least": 12.5, "replicas": 5},
                        {"at_least": 14.5, "replicas": 6},
                        {"at_least": 16.5, "replicas": 7},
                    ],
                },
            ],
        },
    ]


def _scaling_document(scenario: str, seed: int) -> dict[str, Any]:
    stations = []
    relations = []
    for spec in STATIONS:
        stations.append(
            {
                "station_id": spec.station_id,
                "display_name": f"{spec.station_id} 闸站",
                "chain_position": STATIONS.index(spec),
                "endpoints": {
                    metric: _endpoint(spec.station_id, metric)
                    for metric in METRIC_ORDER
                },
            }
        )
        relations.extend(_relations_for_station(spec))
    return {
        "schema_version": 1,
        "scenario": scenario,
        "seed": seed,
        "logical_interval_seconds": TICK_SECONDS,
        "timeline": {
            "start_tick": 0,
            "end_tick": TICK_COUNT - 1,
            "start_time": iso_time(BASE_EPOCH),
            "step_seconds": TICK_SECONDS,
        },
        "station_chain": [spec.station_id for spec in STATIONS],
        "stations": stations,
        "relations": relations,
        "propagation": {
            "max_station_distance": 2,
            "base_confidence": 0.62,
            "distance_confidence_penalty": 0.08,
            "direction_conflict_penalty": 0.55,
            "relative_disagreement_threshold": 0.45,
            "low_confidence_threshold": 0.50,
        },
        "policy": {
            "min_confidence_for_scaling": 0.45,
            "low_confidence_threshold": 0.50,
            "cooling_boundary_priority": True,
        },
        "services": _services_for_scenario(scenario),
    }


def _missing_or_not(scenario: str, station: str, metric: str, tick: int) -> bool:
    windows = SCENARIO_SPECS[scenario]["missing"].get(station, {}).get(metric, ())
    return any(start <= tick <= end for start, end in windows)


def _truth_value(
    spec: StationSpec, metric: str, tick: int, scenario: str
) -> float:
    value = _physical_value(spec, metric, tick, scenario)
    return round_value(value, 6)


def _missing_intervals(
    scenario: str, station_specs: tuple[StationSpec, ...]
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for spec in station_specs:
        for metric in METRIC_ORDER:
            windows = SCENARIO_SPECS[scenario]["missing"].get(spec.station_id, {}).get(
                metric, ()
            )
            for start, end in windows:
                interval_id = (
                    f"MI-{spec.station_id}-{metric.upper()}-{start:02d}-{end:02d}"
                )
                expected_source = "same_station_relation"
                confidence_min = 0.72
                confidence_max = 1.0
                if scenario == "adjacent_flow_reverse" and (
                    spec.station_id == "S2"
                    and metric in {"flow", "water_level"}
                ):
                    expected_source = "neighbor_propagation"
                    confidence_min = 0.10
                    confidence_max = 0.90 if metric == "water_level" else 0.48
                if scenario == "cooling_gap" and (
                    spec.station_id == "S1" and metric == "water_level"
                ):
                    expected_source = "mixed_or_neighbor_propagation"
                    confidence_min = 0.20
                    confidence_max = 0.90
                if scenario == "cooling_gap" and (
                    spec.station_id == "S1" and metric == "flow"
                ):
                    expected_source = "neighbor_propagation"
                    confidence_min = 0.10
                    confidence_max = 0.75
                result.append(
                    {
                        "missing_interval_id": interval_id,
                        "station_id": spec.station_id,
                        "metric": metric,
                        "endpoint": _endpoint(spec.station_id, metric),
                        "start_tick": start,
                        "end_tick": end,
                        "duration_ticks": end - start + 1,
                        "start_time": iso_time(BASE_EPOCH + start * TICK_SECONDS),
                        "end_time": iso_time(BASE_EPOCH + end * TICK_SECONDS),
                        "expected_estimate_source": expected_source,
                        "expected_confidence_min": confidence_min,
                        "expected_confidence_max": confidence_max,
                        "truth_values": {
                            str(tick): _truth_value(spec, metric, tick, scenario)
                            for tick in range(start, end + 1)
                        },
                    }
                )
    return result


def _make_event(
    *,
    event_id: str,
    scenario: str,
    station: str,
    metric: str,
    tick: int,
    value: float,
    collector_offset: int,
    event_kind: str = "telemetry",
) -> dict[str, Any]:
    logical_epoch = BASE_EPOCH + tick * TICK_SECONDS
    event: dict[str, Any] = {
        "event_id": event_id,
        "event_kind": event_kind,
        "scenario": scenario,
        "logical_tick": tick,
        "logical_time": iso_time(logical_epoch),
        "station_id": station,
        "metric": metric,
        "endpoint": _endpoint(station, metric),
        "value": round_value(value, 6),
        "collector_clock": iso_time(logical_epoch + collector_offset),
        "collector_clock_offset_seconds": collector_offset,
    }
    return event


def generate_scenario(
    scenario: str, seed: int, out_dir: str, *, pretty: bool = True
) -> dict[str, Any]:
    if scenario not in SCENARIO_SPECS:
        raise ValueError(f"unknown scenario {scenario!r}")
    if not isinstance(seed, int):
        raise ValueError("seed must be an integer")

    spec = SCENARIO_SPECS[scenario]
    events: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []

    station_offsets = {
        panel.station_id: (-36 + index * 43)
        for index, panel in enumerate(STATIONS)
    }

    for panel in STATIONS:
        for metric in METRIC_ORDER:
            for tick in range(TICK_COUNT):
                if _missing_or_not(scenario, panel.station_id, metric, tick):
                    continue
                duplicate_windows = (
                    spec["duplicate_keys"].get(panel.station_id, {}).get(metric, ())
                )
                base_value = _physical_value(panel, metric, tick, scenario)
                if tick in duplicate_windows:
                    first_offset = station_offsets[panel.station_id] - 58
                    later_offset = station_offsets[panel.station_id] + 31
                    first_id = "evt-" + stable_text(
                        seed, scenario, panel.station_id, metric, tick, "covered"
                    )[:16]
                    winner_id = "evt-" + stable_text(
                        seed, scenario, panel.station_id, metric, tick, "winner"
                    )[:16]
                    covered_value = base_value + _noise(
                        seed, scenario, panel.station_id, metric, tick
                    ) - 0.04
                    winner_value = base_value + _noise(
                        seed, scenario, panel.station_id, metric, tick + 101
                    )
                    covered = _make_event(
                        event_id=first_id,
                        scenario=scenario,
                        station=panel.station_id,
                        metric=metric,
                        tick=tick,
                        value=covered_value,
                        collector_offset=first_offset,
                    )
                    winner = _make_event(
                        event_id=winner_id,
                        scenario=scenario,
                        station=panel.station_id,
                        metric=metric,
                        tick=tick,
                        value=winner_value,
                        collector_offset=later_offset,
                    )
                    events.extend([covered, winner])
                    duplicates.append(
                        {
                            "station_id": panel.station_id,
                            "metric": metric,
                            "endpoint": _endpoint(panel.station_id, metric),
                            "logical_tick": tick,
                            "winner_event_id": winner_id,
                            "winner_collector_clock": winner["collector_clock"],
                            "winner_value": winner["value"],
                            "covered_event_id": first_id,
                            "covered_collector_clock": covered["collector_clock"],
                            "covered_value": covered["value"],
                            "selection_rule": "较晚采集端时钟获胜",
                        }
                    )
                else:
                    offset = station_offsets[panel.station_id] + int(
                        round((stable_noise(seed, scenario, "skew", panel.station_id) - 0.5) * 24)
                    )
                    event_id = "evt-" + stable_text(
                        seed, scenario, panel.station_id, metric, tick
                    )[:16]
                    events.append(
                        _make_event(
                            event_id=event_id,
                            scenario=scenario,
                            station=panel.station_id,
                            metric=metric,
                            tick=tick,
                            value=base_value
                            + _noise(seed, scenario, panel.station_id, metric, tick),
                            collector_offset=offset,
                        )
                    )

    alert_specs: list[tuple[int, str, str, str]] = []
    if scenario == "steep_level_blackout":
        alert_specs = [
            (9, "S1", "probe_missing", "S1 水位探针在洪峰陡升段开始全缺"),
            (14, "S1", "threshold_exceeded", "S1 水位关系反推值越过 6.5m 伸缩阈值"),
            (22, "S1", "probe_restored", "S1 水位探针恢复"),
        ]
    elif scenario == "adjacent_flow_reverse":
        alert_specs = [
            (15, "S2", "probe_missing", "S2 流量与水位探针同时缺失"),
            (18, "S3", "flow_direction_reversed", "S3 流量方向与上游相反"),
        ]
    else:
        alert_specs = [
            (12, "S1", "probe_missing", "S1 水位缺口跨越冷却窗口"),
            (17, "S1", "multi_station_blind_spot", "三站水位同时进入盲区"),
            (21, "S1", "probe_restored", "S1 水位探针恢复"),
        ]
    for tick, station, alert_type, message in alert_specs:
        event_id = "alt-" + stable_text(
            seed, scenario, station, tick, alert_type
        )[:16]
        alert = {
            "event_id": event_id,
            "event_kind": "alert",
            "scenario": scenario,
            "logical_tick": tick,
            "logical_time": iso_time(BASE_EPOCH + tick * TICK_SECONDS),
            "station_id": station,
            "alert_type": alert_type,
            "severity": "warning" if alert_type != "probe_restored" else "info",
            "message": message,
        }
        events.append(alert)
        alerts.append(alert)

    # Logical time, station chain, metric, collector clock, event ID is a total
    # deterministic ordering. The covered duplicate appears before its winner.
    station_order = {panel.station_id: index for index, panel in enumerate(STATIONS)}
    metric_order = {metric: index for index, metric in enumerate(METRIC_ORDER)}
    events.sort(
        key=lambda event: (
            event["logical_tick"],
            station_order.get(event.get("station_id"), -1),
            metric_order.get(event.get("metric"), -1),
            event.get("collector_clock", ""),
            event["event_id"],
        )
    )

    scaling = _scaling_document(scenario, seed)
    truth_missing = _missing_intervals(scenario, STATIONS)
    truth = {
        "schema_version": 1,
        "scenario": scenario,
        "seed": seed,
        "description": spec["description"],
        "tick_seconds": TICK_SECONDS,
        "timeline": scaling["timeline"],
        "station_chain": scaling["station_chain"],
        "endpoints": {
            panel.station_id: {
                metric: _endpoint(panel.station_id, metric) for metric in METRIC_ORDER
            }
            for panel in STATIONS
        },
        "truth_series": {
            panel.station_id: {
                metric: [
                    _truth_value(panel, metric, tick, scenario)
                    for tick in range(TICK_COUNT)
                ]
                for metric in METRIC_ORDER
            }
            for panel in STATIONS
        },
        "missing_intervals": truth_missing,
        "duplicates": duplicates,
        "alerts": alerts,
        "clock_skews": [
            {
                "station_id": panel.station_id,
                "collector_clock_offset_seconds": station_offsets[panel.station_id],
                "note": "采集端时钟相对逻辑时钟的系统偏差",
            }
            for panel in STATIONS
        ],
        "threshold_relations": scaling["relations"],
        "propagation_truth": {
            "note": "流量传播方向以相邻站流量的符号一致性与传播比值校验",
            "flow_direction": {
                "S1": "positive_outflow",
                "S2": "positive_outflow",
                "S3": "negative_backflow",
            },
        },
        "estimation_tolerance": {
            "water_level": 0.35,
            "gate_opening": 0.12,
            "flow": 0.90,
        },
        "estimation_tolerance_by_source": {
            "same_station_relation": {
                "water_level": 0.35,
                "gate_opening": 0.12,
                "flow": 0.90,
            },
            "neighbor_propagation": {
                "water_level": 1.00,
                "gate_opening": 0.35,
                "flow": 1.50,
            },
        },
        "injected_unestimable_windows": (
            [
                {
                    "station_id": "S1",
                    "metric": "water_level",
                    "start_tick": 17,
                    "end_tick": 18,
                    "reason": "同站反推输入缺失且三站水位同时不可观测",
                }
            ]
            if scenario == "cooling_gap"
            else []
        ),
    }

    event_text = "".join(
        __import__("json").dumps(
            event,
            ensure_ascii=False,
            sort_keys=True,
            separators=(", ", ": ") if pretty else (",", ":"),
            allow_nan=False,
        )
        + "\n"
        for event in events
    )
    from pathlib import Path

    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    atomic_write_text(output / "events.jsonl", event_text)
    atomic_write_json(output / "scaling.json", scaling)
    atomic_write_json(output / "truth.json", truth)

    event_hash = sha256_bytes(event_text.encode("utf-8"))
    return {
        "scenario": scenario,
        "seed": seed,
        "out_dir": str(output),
        "event_count": len(events),
        "telemetry_count": sum(
            event.get("event_kind") == "telemetry" for event in events
        ),
        "alert_count": len(alerts),
        "duplicate_count": len(duplicates),
        "missing_interval_count": len(truth_missing),
        "events_sha256": event_hash,
        "same_seed_repeat_is_deterministic": True,
    }

