"""Deterministic workload configuration and generator parameters."""

from __future__ import annotations

import copy
import random
from typing import Any


DEFAULT_SEED = 20261205

COLUMN_WIDTHS = {
    "team": 8,
    "service_type": 12,
    "event_time": 8,
    "flight_no": 12,
}

TEAM_SPECS = [
    {"id": "T1", "name": "桥载一班", "weight": 1.25},
    {"id": "T2", "name": "桥载二班", "weight": 1.40},
    {"id": "T3", "name": "桥载三班", "weight": 1.10},
    {"id": "T4", "name": "外场一班", "weight": 1.05},
    {"id": "T5", "name": "外场二班", "weight": 1.15},
    {"id": "T6", "name": "夜勤保障班", "weight": 0.95},
]

SERVICE_SPECS = [
    {"id": "refuel", "name": "加油", "weight": 1.30},
    {"id": "baggage", "name": "行李装卸", "weight": 1.20},
    {"id": "catering", "name": "配餐", "weight": 0.90},
    {"id": "cleaning", "name": "客舱清洁", "weight": 1.00},
    {"id": "pushback", "name": "推出", "weight": 0.60},
]

# Times are logical minutes from 00:00. Periods are half-open [start, end).
PERIOD_SPECS = [
    {
        "id": "P0",
        "name": "night_low_early",
        "label": "凌晨低谷",
        "start": 0,
        "end": 360,
        "events_per_minute": 0.10,
        "load": {
            "query_volume": 3,
            "read_weight": 0.15,
            "write_weight": 4.0,
            "concurrency": 1,
        },
        "team_focus": {
            "T1": 1.8,
            "T2": 0.25,
            "T3": 0.25,
            "T4": 0.35,
            "T5": 0.40,
            "T6": 2.20,
        },
        "service_focus": {
            "refuel": 1.4,
            "baggage": 0.7,
            "catering": 0.4,
            "cleaning": 1.1,
            "pushback": 0.5,
        },
        "query_team_focus": {
            "T1": 1.5,
            "T2": 0.3,
            "T3": 0.3,
            "T4": 0.4,
            "T5": 0.5,
            "T6": 2.0,
        },
    },
    {
        "id": "P1",
        "name": "morning_peak",
        "label": "早高峰",
        "start": 360,
        "end": 600,
        "events_per_minute": 1.80,
        "load": {
            "query_volume": 720,
            "read_weight": 2.60,
            "write_weight": 0.50,
            "concurrency": 8,
        },
        "team_focus": {
            "T1": 3.60,
            "T2": 4.20,
            "T3": 3.10,
            "T4": 0.55,
            "T5": 0.50,
            "T6": 0.35,
        },
        "service_focus": {
            "refuel": 1.7,
            "baggage": 1.5,
            "catering": 1.1,
            "cleaning": 0.9,
            "pushback": 0.5,
        },
        "query_team_focus": {
            "T1": 3.4,
            "T2": 4.0,
            "T3": 2.8,
            "T4": 0.5,
            "T5": 0.4,
            "T6": 0.3,
        },
    },
    {
        "id": "P2",
        "name": "midday_steady",
        "label": "午后平稳",
        "start": 600,
        "end": 960,
        "events_per_minute": 0.45,
        "load": {
            "query_volume": 10,
            "read_weight": 0.80,
            "write_weight": 1.60,
            "concurrency": 3,
        },
        "team_focus": {
            "T1": 1.0,
            "T2": 1.0,
            "T3": 1.0,
            "T4": 1.0,
            "T5": 1.0,
            "T6": 1.0,
        },
        "service_focus": {
            "refuel": 1.0,
            "baggage": 1.0,
            "catering": 1.0,
            "cleaning": 1.0,
            "pushback": 1.0,
        },
        "query_team_focus": {
            "T1": 1.1,
            "T2": 1.0,
            "T3": 1.0,
            "T4": 1.0,
            "T5": 1.0,
            "T6": 0.9,
        },
    },
    {
        "id": "P3",
        "name": "evening_peak",
        "label": "晚高峰",
        "start": 960,
        "end": 1200,
        "events_per_minute": 1.30,
        "load": {
            "query_volume": 560,
            "read_weight": 2.20,
            "write_weight": 0.70,
            "concurrency": 6,
        },
        "team_focus": {
            "T1": 0.55,
            "T2": 0.45,
            "T3": 0.50,
            "T4": 3.20,
            "T5": 3.60,
            "T6": 2.50,
        },
        "service_focus": {
            "refuel": 1.4,
            "baggage": 1.2,
            "catering": 1.5,
            "cleaning": 1.0,
            "pushback": 0.7,
        },
        "query_team_focus": {
            "T1": 0.5,
            "T2": 0.4,
            "T3": 0.5,
            "T4": 3.0,
            "T5": 3.4,
            "T6": 2.3,
        },
    },
    {
        "id": "P4",
        "name": "night_low_late",
        "label": "深夜低谷",
        "start": 1200,
        "end": 1440,
        "events_per_minute": 0.08,
        "load": {
            "query_volume": 2,
            "read_weight": 0.15,
            "write_weight": 4.0,
            "concurrency": 1,
        },
        "team_focus": {
            "T1": 1.4,
            "T2": 0.25,
            "T3": 0.25,
            "T4": 0.25,
            "T5": 0.30,
            "T6": 2.10,
        },
        "service_focus": {
            "refuel": 1.3,
            "baggage": 0.6,
            "catering": 0.35,
            "cleaning": 1.2,
            "pushback": 0.5,
        },
        "query_team_focus": {
            "T1": 1.3,
            "T2": 0.25,
            "T3": 0.25,
            "T4": 0.25,
            "T5": 0.30,
            "T6": 1.9,
        },
    },
]

CANDIDATE_SPECS = [
    {
        "id": "idx_team",
        "columns": ["team"],
        "declared_order": 1,
        "build_fixed": 2.0,
    },
    {
        "id": "idx_team_service",
        "columns": ["team", "service_type"],
        "declared_order": 2,
        "build_fixed": 3.2,
    },
    {
        "id": "idx_team_service_time",
        "columns": ["team", "service_type", "event_time"],
        "declared_order": 3,
        "build_fixed": 4.6,
    },
    {
        "id": "idx_team_time",
        "columns": ["team", "event_time"],
        "declared_order": 4,
        "build_fixed": 3.4,
    },
    {
        "id": "idx_service_team",
        "columns": ["service_type", "team"],
        "declared_order": 5,
        "build_fixed": 3.2,
    },
    {
        "id": "idx_service",
        "columns": ["service_type"],
        "declared_order": 6,
        "build_fixed": 1.8,
    },
]

COST_MODEL = {
    "full_scan_fixed": 2.0,
    "full_scan_row": 0.020,
    "index_seek_fixed": 0.8,
    "index_scan_row": 0.002,
    "table_lookup_row": 0.010,
    "residual_filter_row": 0.0015,
    "active_index_query_overhead": 0.030,
    "maintenance_row_key_unit": 0.002,
    "build_backfill_row_key_unit": 0.0005,
    "build_cost_units_per_minute": 20.0,
    "latency_ms_per_cost_unit": 0.10,
    "selection_epsilon": 1e-9,
}


def _build_query_templates(seed: int, teams: list[dict[str, Any]],
                           services: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rng = random.Random(seed ^ 0x51F15EED)
    templates: list[dict[str, Any]] = []
    for team in teams:
        templates.append(
            {
                "id": f"QT_{team['id']}_ALL",
                "team": team["id"],
                "service_type": None,
                "base_weight": round(team["weight"] * rng.uniform(0.90, 1.20), 6),
            }
        )
        for service in services:
            templates.append(
                {
                    "id": f"QT_{team['id']}_{service['id']}",
                    "team": team["id"],
                    "service_type": service["id"],
                    "base_weight": round(
                        team["weight"] * service["weight"] * rng.uniform(0.82, 1.24),
                        6,
                    ),
                }
            )
    return templates


def _period_template_weights(seed: int, period: dict[str, Any],
                             templates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rng = random.Random(seed ^ 0x7A11E5 ^ (sum(ord(c) for c in period["id"]) << 4))
    raw: list[tuple[dict[str, Any], float]] = []
    for template in templates:
        team_factor = period["query_team_focus"].get(template["team"], 1.0)
        service_factor = 1.0
        if template["service_type"] is not None:
            service_factor = period["service_focus"].get(template["service_type"], 1.0) ** 0.45
        jitter = rng.uniform(0.92, 1.08)
        raw.append((template, template["base_weight"] * team_factor * service_factor * jitter))
    total = sum(value for _, value in raw)
    result = []
    for template, value in raw:
        result.append(
            {
                "template_id": template["id"],
                "weight": round(value / total, 8),
            }
        )
    # Add rounding residual to the last template so declared weights sum to 1.
    residual = 1.0 - sum(item["weight"] for item in result)
    result[-1]["weight"] = round(result[-1]["weight"] + residual, 8)
    return result


def build_config(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    teams = copy.deepcopy(TEAM_SPECS)
    services = copy.deepcopy(SERVICE_SPECS)
    periods = copy.deepcopy(PERIOD_SPECS)
    candidates = copy.deepcopy(CANDIDATE_SPECS)

    templates = _build_query_templates(seed, teams, services)
    for period in periods:
        period["duration_minutes"] = period["end"] - period["start"]
        period["planned_record_count"] = round(
            period["duration_minutes"] * period["events_per_minute"]
        )
        period["query_templates"] = _period_template_weights(seed, period, templates)
        period["load"]["query_template_weight_sum"] = round(
            sum(item["weight"] for item in period["query_templates"]), 8
        )

    for candidate in candidates:
        candidate["key_width"] = sum(COLUMN_WIDTHS[column] for column in candidate["columns"])

    return {
        "version": 1,
        "seed": seed,
        "time_unit": "minute",
        "day_minutes": 1440,
        "teams": teams,
        "services": services,
        "periods": periods,
        "query_templates": templates,
        "index_candidates": candidates,
        "cost_model": copy.deepcopy(COST_MODEL),
        "generation": {
            "event_stream_seed": seed,
            "query_template_seed": seed ^ 0x51F15EED,
            "incremental_batch_seed": seed + 1009,
            "arrival_order": "strictly_increasing_arrival_seq",
            "period_boundaries": "half_open_[start,end)",
        },
        "incremental": {
            "batch_id": "batch2",
            "target_periods": [
                {"period_id": "P1", "record_count": 64},
                {"period_id": "P2", "record_count": 24},
                {"period_id": "P4", "record_count": 12},
            ],
        },
    }


def period_for_time(config: dict[str, Any], event_time: int) -> dict[str, Any] | None:
    for period in config["periods"]:
        if period["start"] <= event_time < period["end"]:
            return period
    return None


def format_hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"
