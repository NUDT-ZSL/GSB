from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .units import UnitSystem


@dataclass(frozen=True)
class Axis:
    id: str
    label: str
    position_m: tuple[float, float, float]
    initial_angle_rad: float


@dataclass(frozen=True)
class Gear:
    id: str
    axis_id: str
    teeth: int
    module_m: float
    role: str


@dataclass(frozen=True)
class Mesh:
    id: str
    branch_id: str
    driver_gear_id: str
    driven_gear_id: str
    engagement: str
    direction_sign: int
    design_ratio: float


@dataclass(frozen=True)
class Escapement:
    id: str
    axis_id: str
    wheel_gear_id: str
    inertia_kg_m2: float
    stiffness_nm_per_rad: float
    wheel_step_rad: float
    releases_per_period: int
    release_phases_rad: tuple[float, ...]

    @property
    def period_s(self) -> float:
        return 2.0 * math.pi * math.sqrt(
            self.inertia_kg_m2 / self.stiffness_nm_per_rad
        )

    @property
    def releases_per_second(self) -> float:
        return self.releases_per_period / self.period_s

    @property
    def wheel_rpm(self) -> float:
        return (
            self.releases_per_second
            * math.degrees(self.wheel_step_rad)
            / 360.0
            * 60.0
        )


@dataclass(frozen=True)
class Hand:
    id: str
    name: str
    axis_id: str
    offset_angle_rad: float = 0.0


@dataclass(frozen=True)
class Operation:
    id: str
    sequence: int
    segment_id: str
    type: str
    amount_turns: float | None = None
    target_axis_id: str | None = None
    target_angle_rad: float | None = None
    enabled: bool | None = None
    raw: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class Segment:
    id: str
    sequence: int
    label: str
    duration_s: float
    operations: tuple[Operation, ...]


@dataclass(frozen=True)
class InitialState:
    mainspring_turns: float
    oscillating: bool
    oscillator_phase_rad: float


@dataclass(frozen=True)
class Timeline:
    initial_state: InitialState
    segments: tuple[Segment, ...]


@dataclass(frozen=True)
class DesignEscapement:
    inertia_kg_m2: float
    stiffness_nm_per_rad: float
    wheel_step_rad: float
    releases_per_period: int
    release_phases_rad: tuple[float, ...]

    @property
    def period_s(self) -> float:
        return 2.0 * math.pi * math.sqrt(
            self.inertia_kg_m2 / self.stiffness_nm_per_rad
        )

    @property
    def releases_per_second(self) -> float:
        return self.releases_per_period / self.period_s

    @property
    def wheel_rpm(self) -> float:
        return (
            self.releases_per_second
            * math.degrees(self.wheel_step_rad)
            / 360.0
            * 60.0
        )


@dataclass(frozen=True)
class DesignReference:
    mesh_ratios: dict[str, float]
    escapement: DesignEscapement
    timekeeping_axis_id: str


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    schema_version: str
    units: UnitSystem
    root_axis_id: str
    axes: dict[str, Axis]
    gears: dict[str, Gear]
    meshes: dict[str, Mesh]
    escapement: Escapement
    hands: tuple[Hand, ...]
    timeline: Timeline
    design_reference: DesignReference
    generator: dict[str, Any]
    raw: dict[str, Any] = field(compare=False, repr=False)

    @property
    def design_esc_parameters(self) -> DesignEscapement:
        return self.design_reference.escapement


@dataclass(frozen=True)
class RevisionChange:
    id: str
    order: int
    target_type: str
    target_id: str
    field: str
    old_value: Any
    new_value: Any
    unit: str | None
    old_normalized: Any
    new_normalized: Any
    reason: str


@dataclass(frozen=True)
class RevisionSet:
    project_id: str | None
    schema_version: str
    changes: tuple[RevisionChange, ...]
    raw: dict[str, Any] = field(compare=False, repr=False)

