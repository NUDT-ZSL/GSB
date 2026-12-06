from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class LabConfig:
    ledger_version: str
    event_stream_path: str
    database_path: str
    simulation_end_tick: int
    priority_retention_factor: float
    priority_wait_factor: float
    eviction_retention_factor: float
    eviction_wait_factor: float
    residual_fill_enabled: bool
    residual_fill_short_by_one_only: bool
    residual_fill_max_candidates: int
    eviction_cooldown_ticks: int
    idle_utilization_ratio: float
    idle_min_consecutive_ticks: int
    backlog_wait_ticks: int
    default_limit: int


def _get(mapping: dict[str, Any], path: tuple[str, ...], default: Any) -> Any:
    current: Any = mapping
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current


def load_config(path: str | Path) -> LabConfig:
    with open(path, "r", encoding="utf-8") as handle:
        raw = json.load(handle)
    return LabConfig(
        ledger_version=str(raw["ledger_version"]),
        event_stream_path=str(raw.get("event_stream_path", "data/events.json")),
        database_path=str(raw.get("database_path", "data/ledger.db")),
        simulation_end_tick=int(raw.get("simulation_end_tick", 32)),
        priority_retention_factor=float(
            _get(raw, ("priority", "retention_weight_factor"), 10.0)
        ),
        priority_wait_factor=float(
            _get(raw, ("priority", "waiting_tick_factor"), 1.0)
        ),
        eviction_retention_factor=float(
            _get(raw, ("eviction", "retention_weight_factor"), 10.0)
        ),
        eviction_wait_factor=float(
            _get(raw, ("eviction", "waiting_tick_factor"), 0.5)
        ),
        residual_fill_enabled=bool(
            _get(raw, ("residual_fill", "enabled"), True)
        ),
        residual_fill_short_by_one_only=bool(
            _get(raw, ("residual_fill", "only_when_short_by_one"), True)
        ),
        residual_fill_max_candidates=int(
            _get(raw, ("residual_fill", "max_candidates"), 12)
        ),
        eviction_cooldown_ticks=int(
            _get(raw, ("reuse", "eviction_cooldown_ticks"), 0)
        ),
        idle_utilization_ratio=float(
            _get(raw, ("thresholds", "idle_utilization_ratio"), 0.2)
        ),
        idle_min_consecutive_ticks=int(
            _get(raw, ("thresholds", "idle_min_consecutive_ticks"), 5)
        ),
        backlog_wait_ticks=int(
            _get(raw, ("thresholds", "backlog_wait_ticks"), 5)
        ),
        default_limit=int(_get(raw, ("api", "default_limit"), 500)),
    )

