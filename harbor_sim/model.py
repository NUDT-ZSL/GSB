"""Immutable scenario/rule models and mutable simulation state."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ReductionSourceDef:
    id: str
    source_unit: str
    amount: int
    duration_segments: int
    start_turn: int = 1


@dataclass(frozen=True)
class SkillDef:
    id: str
    name: str
    base_cooldown: int
    max_charges: int
    charge_based: bool
    initial_charges: int
    reduction_cap: int
    shared_group: str | None
    priority: int
    reduction_sources: tuple[ReductionSourceDef, ...]


@dataclass(frozen=True)
class SkillAssignment:
    skill_id: str
    remaining_cooldown: int = 0
    current_charges: int | None = None
    charge_recovery: tuple[int, ...] = ()
    pending_charges: int = 0


@dataclass(frozen=True)
class UnitDef:
    id: str
    name: str
    dispatch_slots: int
    skills: tuple[SkillAssignment, ...]


@dataclass(frozen=True)
class ReleaseRequest:
    unit_id: str
    skill_id: str
    request_index: int = 0
    source: str | None = None


@dataclass(frozen=True)
class TurnSpec:
    turn: int
    requests: tuple[ReleaseRequest, ...] = ()


@dataclass(frozen=True)
class Scenario:
    seed: int
    units: tuple[UnitDef, ...]
    skills: tuple[SkillDef, ...]
    turns: tuple[TurnSpec, ...]
    scenario_id: str = ""
    expected: dict[str, Any] | None = None

    def skill_map(self) -> dict[str, SkillDef]:
        return {skill.id: skill for skill in self.skills}

    def unit_map(self) -> dict[str, UnitDef]:
        return {unit.id: unit for unit in self.units}


@dataclass(frozen=True)
class RuleClauses:
    cooldown_not_ready: str
    charge_not_ready: str
    mutual_exclusion: str
    dispatch_window: str
    duplicate_request: str

    def as_dict(self) -> dict[str, str]:
        return {
            "cooldown_not_ready": self.cooldown_not_ready,
            "charge_not_ready": self.charge_not_ready,
            "mutual_exclusion": self.mutual_exclusion,
            "dispatch_window": self.dispatch_window,
            "duplicate_request": self.duplicate_request,
        }


@dataclass(frozen=True)
class RulesConfig:
    version_id: str
    label: str
    charge_recovery_policy: str
    clauses: RuleClauses


@dataclass
class ActiveReduction:
    target_unit: str
    target_skill: str
    source_id: str
    source_unit: str
    amount: int
    remaining_segments: int
    started_turn: int

    def snapshot(self) -> dict[str, Any]:
        return {
            "target_unit": self.target_unit,
            "target_skill": self.target_skill,
            "source_id": self.source_id,
            "source_unit": self.source_unit,
            "amount": self.amount,
            "remaining_segments": self.remaining_segments,
            "started_turn": self.started_turn,
        }


@dataclass
class SkillState:
    definition: SkillDef
    remaining_cooldown: int = 0
    charges: int = 0
    charge_recovery: list[int] = field(default_factory=list)
    pending_charges: int = 0

    @property
    def is_charge_based(self) -> bool:
        return self.definition.charge_based

    def clone(self) -> "SkillState":
        return SkillState(
            definition=self.definition,
            remaining_cooldown=self.remaining_cooldown,
            charges=self.charges,
            charge_recovery=list(self.charge_recovery),
            pending_charges=self.pending_charges,
        )

    def next_charge_cooldown(self) -> int:
        if not self.charge_recovery:
            return 0
        return min(self.charge_recovery)

    def reported_cooldown(self) -> int:
        if self.is_charge_based:
            return self.next_charge_cooldown()
        return self.remaining_cooldown

    def intrinsic_reason(self) -> str | None:
        if self.is_charge_based:
            if self.charges <= 0:
                return "charge_not_ready"
            return None
        if self.remaining_cooldown > 0:
            return "cooldown_not_ready"
        return None

    def is_intrinsically_available(self) -> bool:
        return self.intrinsic_reason() is None

    def snapshot(self) -> dict[str, Any]:
        return {
            "skill": self.definition.id,
            "remaining_cooldown": self.remaining_cooldown,
            "charges": self.charges,
            "charge_recovery": list(self.charge_recovery),
            "pending_charges": self.pending_charges,
        }


@dataclass
class UnitState:
    definition: UnitDef
    skills: dict[str, SkillState]

    def clone(self) -> "UnitState":
        return UnitState(
            definition=self.definition,
            skills={key: value.clone() for key, value in self.skills.items()},
        )


@dataclass
class SimulationState:
    units: dict[str, UnitState]
    active_reductions: list[ActiveReduction]

    def clone(self) -> "SimulationState":
        return SimulationState(
            units={key: value.clone() for key, value in self.units.items()},
            active_reductions=[
                ActiveReduction(
                    target_unit=item.target_unit,
                    target_skill=item.target_skill,
                    source_id=item.source_id,
                    source_unit=item.source_unit,
                    amount=item.amount,
                    remaining_segments=item.remaining_segments,
                    started_turn=item.started_turn,
                )
                for item in self.active_reductions
            ],
        )
