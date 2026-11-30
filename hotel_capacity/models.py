from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CategorySpec:
    name: str
    display_name: str
    required_skill: str
    priority: int
    sla_wait_minutes: float
    sla_target: float


@dataclass(frozen=True)
class Request:
    request_id: str
    category: str
    arrival_minutes: float
    service_minutes: float
    required_skill: str
    priority: int
    source_index: int


@dataclass(frozen=True)
class Shift:
    shift_id: str
    start_minutes: float
    end_minutes: float
    headcount: int
    skills: tuple[str, ...]
    source_index: int


@dataclass(frozen=True)
class Agent:
    agent_id: str
    shift_id: str
    start_minutes: float
    end_minutes: float
    skills: frozenset[str]


@dataclass
class ServiceJob:
    request: Request
    queued_since_minutes: float
    remaining_minutes: float
    job_id: int
    preempted_count: int = 0


@dataclass
class SimulationResult:
    category_metrics: dict[str, dict[str, Any]]
    assignments: dict[str, dict[str, Any]]
    per_request: list[dict[str, Any]]
    unresolved_requests: list[dict[str, Any]]
    stats: dict[str, Any]


@dataclass
class ValidationResult:
    requests: list[Request]
    shifts: list[Shift]
    rejections: list[dict[str, Any]]
    coverage_gaps: list[dict[str, Any]]
    request_count: int
    shift_count: int
    valid_shift_count: int
