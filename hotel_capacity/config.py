from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import CategorySpec
from .timeutil import parse_config_time


DEFAULT_CONFIG: dict[str, Any] = {
    "date": "2026-11-15",
    "timezone": "Asia/Shanghai",
    "simulation_window": {"start": "08:00", "end": "22:00"},
    "analysis_window": {"start": "16:00", "end": "20:00"},
    "known_skills": ["delivery", "cleaning", "maintenance"],
    "categories": {},
    "preemption": {"enabled": False},
    "agent_selection": "earliest_shift_end_then_id",
    "max_total_additions": 12,
    "max_addition_per_shift": 6,
    "search_max_nodes": 30000,
    "exponentiality_alpha": 0.05,
    "min_test_samples": 30,
    "quantile_method": "linear",
    "reference_tolerance_minutes": 1e-6,
    "sensitivity": {
        "categories": "auto",
        "top_n": 2,
        "multipliers": [0.8, 0.9, 1.0, 1.1, 1.2],
        "seed": 20261115,
    },
}


@dataclass(frozen=True)
class AppConfig:
    raw: dict[str, Any]
    config_path: Path | None
    config_date: str
    timezone: str
    simulation_start: Any
    simulation_end: Any
    analysis_start: Any
    analysis_end: Any
    known_skills: tuple[str, ...]
    categories: dict[str, CategorySpec]
    preemption_enabled: bool
    agent_selection: str
    max_total_additions: int
    max_addition_per_shift: int
    search_max_nodes: int
    exponentiality_alpha: float
    min_test_samples: int
    quantile_method: str
    reference_tolerance_minutes: float
    sensitivity: dict[str, Any]

    @property
    def analysis_origin_minutes(self) -> float:
        return (self.analysis_start - self.simulation_start).total_seconds() / 60.0

    @property
    def analysis_end_minutes(self) -> float:
        return (self.analysis_end - self.simulation_start).total_seconds() / 60.0

    @property
    def simulation_end_minutes(self) -> float:
        return (self.simulation_end - self.simulation_start).total_seconds() / 60.0

    @property
    def analysis_hours(self) -> float:
        return (self.analysis_end - self.analysis_start).total_seconds() / 3600.0


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    result = json.loads(json.dumps(base))
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config(path: str | Path | None) -> AppConfig:
    raw = json.loads(json.dumps(DEFAULT_CONFIG))
    config_path = Path(path) if path is not None else None
    if config_path is not None:
        raw = _deep_merge(raw, json.loads(config_path.read_text(encoding="utf-8")))

    timezone = str(raw["timezone"])
    config_date = str(raw["date"])
    sim_start = parse_config_time(raw["simulation_window"]["start"], config_date, timezone)
    sim_end = parse_config_time(raw["simulation_window"]["end"], config_date, timezone)
    peak_start = parse_config_time(raw["analysis_window"]["start"], config_date, timezone)
    peak_end = parse_config_time(raw["analysis_window"]["end"], config_date, timezone)
    if sim_start >= sim_end:
        raise ValueError("simulation_window start must be before end")
    if peak_start >= peak_end:
        raise ValueError("analysis_window start must be before end")
    if peak_start < sim_start or peak_end > sim_end:
        raise ValueError("analysis_window must be contained in simulation_window")

    categories: dict[str, CategorySpec] = {}
    for name, spec in raw["categories"].items():
        target = float(spec["sla_target"])
        wait = float(spec["sla_wait_minutes"])
        if not 0 < target <= 1:
            raise ValueError(f"category {name}: sla_target must be in (0, 1]")
        if wait <= 0:
            raise ValueError(f"category {name}: sla_wait_minutes must be positive")
        categories[str(name)] = CategorySpec(
            name=str(name),
            display_name=str(spec.get("display_name", name)),
            required_skill=str(spec["required_skill"]),
            priority=int(spec.get("priority", 0)),
            sla_wait_minutes=wait,
            sla_target=target,
        )
    if not categories:
        raise ValueError("at least one category must be configured")

    known_skills = tuple(sorted(set(str(item) for item in raw["known_skills"])))
    unknown_category_skills = sorted(
        {spec.required_skill for spec in categories.values()} - set(known_skills)
    )
    if unknown_category_skills:
        raise ValueError(f"category skills absent from known_skills: {unknown_category_skills}")

    return AppConfig(
        raw=raw,
        config_path=config_path,
        config_date=config_date,
        timezone=timezone,
        simulation_start=sim_start,
        simulation_end=sim_end,
        analysis_start=peak_start,
        analysis_end=peak_end,
        known_skills=known_skills,
        categories=categories,
        preemption_enabled=bool(raw["preemption"]["enabled"]),
        agent_selection=str(raw["agent_selection"]),
        max_total_additions=int(raw["max_total_additions"]),
        max_addition_per_shift=int(raw["max_addition_per_shift"]),
        search_max_nodes=int(raw["search_max_nodes"]),
        exponentiality_alpha=float(raw["exponentiality_alpha"]),
        min_test_samples=int(raw["min_test_samples"]),
        quantile_method=str(raw["quantile_method"]),
        reference_tolerance_minutes=float(raw["reference_tolerance_minutes"]),
        sensitivity=dict(raw["sensitivity"]),
    )
