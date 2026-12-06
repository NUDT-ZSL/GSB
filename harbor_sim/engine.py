"""Deterministic turn engine, adjudication, comparison, diagnostics, snapshots."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Iterable

from .errors import HarborError, schema_error
from .model import (
    ActiveReduction,
    ReductionSourceDef,
    ReleaseRequest,
    RulesConfig,
    Scenario,
    SkillDef,
    SkillState,
    SimulationState,
    TurnSpec,
    UnitState,
)


SNAPSHOT_FORMAT = "harbor-sim-snapshot-v1"


@dataclass
class SimulationRun:
    """A JSON-ready result plus private end-of-turn states for snapshots."""

    data: dict[str, Any]
    states_by_turn: dict[int, SimulationState]
    version_id: str

    def to_dict(self) -> dict[str, Any]:
        return self.data

    def snapshot(self, turn: int) -> dict[str, Any]:
        if turn not in self.states_by_turn:
            raise HarborError(
                "E_SNAPSHOT",
                f"no snapshot state for turn {turn}",
                details={"turn": turn, "available_turns": sorted(self.states_by_turn)},
            )
        return {
            "format": SNAPSHOT_FORMAT,
            "version_id": self.version_id,
            "charge_recovery_policy": self.data["charge_recovery_policy"],
            "scenario_id": self.data["scenario_id"],
            "scenario_seed": self.data["scenario_seed"],
            "turn": turn,
            "state": {
                "units": [
                    {
                        "unit": unit_id,
                        "skills": [
                            unit_state.skills[skill_id].snapshot()
                            for skill_id in sorted(unit_state.skills)
                        ],
                    }
                    for unit_id, unit_state in sorted(
                        self.states_by_turn[turn].units.items()
                    )
                ],
                "active_reductions": [
                    item.snapshot()
                    for item in sorted(
                        self.states_by_turn[turn].active_reductions,
                        key=lambda effect: (
                            effect.target_unit,
                            effect.target_skill,
                            effect.source_id,
                        ),
                    )
                ],
            },
            "final": turn == max(self.states_by_turn),
        }


def _skill_state_from_assignment(
    skill: SkillDef,
    assignment: Any,
) -> SkillState:
    charges = assignment.current_charges
    if charges is None:
        charges = skill.initial_charges if skill.charge_based else 1
    return SkillState(
        definition=skill,
        remaining_cooldown=assignment.remaining_cooldown,
        charges=charges,
        charge_recovery=list(assignment.charge_recovery),
        pending_charges=assignment.pending_charges,
    )


def initial_state(scenario: Scenario) -> SimulationState:
    skill_map = scenario.skill_map()
    units: dict[str, UnitState] = {}
    for unit in scenario.units:
        states: dict[str, SkillState] = {}
        for assignment in unit.skills:
            states[assignment.skill_id] = _skill_state_from_assignment(
                skill_map[assignment.skill_id],
                assignment,
            )
        units[unit.id] = UnitState(definition=unit, skills=states)
    return SimulationState(units=units, active_reductions=[])


class Simulator:
    """Simulate one scenario under one rules version."""

    def __init__(self, scenario: Scenario, rules: RulesConfig) -> None:
        self.scenario = scenario
        self.rules = rules
        self.scenario_skill_map = scenario.skill_map()
        self.scenario_unit_map = scenario.unit_map()

    def run(self) -> SimulationRun:
        return self._execute(
            initial_state(self.scenario),
            after_turn=None,
            data_step_label="full",
        )

    def resume(self, snapshot: dict[str, Any]) -> SimulationRun:
        state, snapshot_turn = self._restore_snapshot(snapshot)
        return self._execute(state, after_turn=snapshot_turn, data_step_label="resume")

    def _execute(
        self,
        state: SimulationState,
        *,
        after_turn: int | None,
        data_step_label: str,
    ) -> SimulationRun:
        frames: list[dict[str, Any]] = []
        states_by_turn: dict[int, SimulationState] = {}
        all_adjudications: list[dict[str, Any]] = []
        all_rejected: list[dict[str, Any]] = []

        for turn_spec in self.scenario.turns:
            if after_turn is not None and turn_spec.turn <= after_turn:
                continue
            frame = self._process_turn(state, turn_spec)
            frames.append(frame)
            all_adjudications.extend(frame["adjudications"])
            all_rejected.extend(frame["rejected_requests"])
            states_by_turn[turn_spec.turn] = state.clone()

        result = {
            "ok": True,
            "version_id": self.rules.version_id,
            "version_label": self.rules.label,
            "charge_recovery_policy": self.rules.charge_recovery_policy,
            "rule_clauses": self.rules.clauses.as_dict(),
            "scenario_seed": self.scenario.seed,
            "scenario_id": self.scenario.scenario_id,
            "mode": data_step_label,
            "frames": frames,
            "adjudications": all_adjudications,
            "rejected_requests": all_rejected,
        }
        return SimulationRun(
            data=result,
            states_by_turn=states_by_turn,
            version_id=self.rules.version_id,
        )

    def _process_turn(
        self,
        state: SimulationState,
        turn_spec: TurnSpec,
    ) -> dict[str, Any]:
        self._advance_effects(state, turn_spec.turn)
        for unit_state in state.units.values():
            for skill_state in unit_state.skills.values():
                self._advance_skill_cooldown(skill_state)

        unit_entries: list[dict[str, Any]] = []
        turn_adjudications: list[dict[str, Any]] = []
        turn_rejected: list[dict[str, Any]] = []

        for unit_id in sorted(state.units):
            unit_state = state.units[unit_id]
            entry = self._build_unit_entry(state, unit_state, turn_spec)
            decisions, accepted = self._adjudicate(
                state,
                unit_state,
                turn_spec,
                entry,
            )
            self._apply_accepted(state, unit_state, accepted)
            entry["requests"] = decisions
            entry["adjudications"] = decisions
            entry["accepted_releases"] = [
                decision for decision in decisions if decision["result"] == "accepted"
            ]
            rejected = [
                decision for decision in decisions if decision["result"] == "rejected"
            ]
            entry["rejected_requests"] = rejected
            turn_adjudications.extend(decisions)
            turn_rejected.extend(rejected)
            self._annotate_preemption(entry, decisions)
            entry["state_after"] = self._build_skill_rows(state, unit_state)
            unit_entries.append(entry)

        return {
            "turn": turn_spec.turn,
            "version_id": self.rules.version_id,
            "units": unit_entries,
            "adjudications": turn_adjudications,
            "rejected_requests": turn_rejected,
        }

    def _advance_effects(self, state: SimulationState, turn: int) -> None:
        survivors: list[ActiveReduction] = []
        for effect in state.active_reductions:
            effect.remaining_segments -= 1
            if effect.remaining_segments > 0:
                survivors.append(effect)
        state.active_reductions = survivors

        existing = {
            (effect.target_unit, effect.target_skill, effect.source_id)
            for effect in state.active_reductions
        }
        new_effects: list[ActiveReduction] = []
        for unit_id in sorted(state.units):
            unit_state = state.units[unit_id]
            for skill_id in sorted(unit_state.skills):
                skill = self.scenario_skill_map[skill_id]
                for source in skill.reduction_sources:
                    key = (unit_id, skill_id, source.id)
                    if source.start_turn != turn or key in existing:
                        continue
                    new_effects.append(
                        ActiveReduction(
                            target_unit=unit_id,
                            target_skill=skill_id,
                            source_id=source.id,
                            source_unit=source.source_unit,
                            amount=source.amount,
                            remaining_segments=source.duration_segments,
                            started_turn=turn,
                        )
                    )
        state.active_reductions.extend(new_effects)

    def _advance_skill_cooldown(self, skill_state: SkillState) -> None:
        if self.rules.charge_recovery_policy == "next_turn":
            if skill_state.pending_charges:
                skill_state.charges = min(
                    skill_state.definition.max_charges,
                    skill_state.charges + skill_state.pending_charges,
                )
                skill_state.pending_charges = 0

        if skill_state.is_charge_based:
            completed = 0
            recovery: list[int] = []
            for remaining in skill_state.charge_recovery:
                next_remaining = max(0, remaining - 1)
                if next_remaining == 0:
                    completed += 1
                else:
                    recovery.append(next_remaining)
            skill_state.charge_recovery = recovery
            if completed:
                if self.rules.charge_recovery_policy == "immediate":
                    skill_state.charges = min(
                        skill_state.definition.max_charges,
                        skill_state.charges + completed,
                    )
                else:
                    skill_state.pending_charges = min(
                        skill_state.definition.max_charges - skill_state.charges,
                        skill_state.pending_charges + completed,
                    )
        else:
            skill_state.remaining_cooldown = max(
                0,
                skill_state.remaining_cooldown - 1,
            )

    def _effective_cooldown(
        self,
        state: SimulationState,
        unit_id: str,
        skill_id: str,
    ) -> tuple[int, int]:
        skill = self.scenario_skill_map[skill_id]
        total = sum(
            effect.amount
            for effect in state.active_reductions
            if effect.target_unit == unit_id and effect.target_skill == skill_id
        )
        applied = min(total, skill.reduction_cap)
        return max(1, skill.base_cooldown - applied), applied

    def _skill_row(
        self,
        state: SimulationState,
        unit_id: str,
        skill_state: SkillState,
    ) -> dict[str, Any]:
        skill = skill_state.definition
        effective, applied = self._effective_cooldown(
            state,
            unit_id,
            skill.id,
        )
        active_reductions = [
            {
                "source_id": effect.source_id,
                "source_unit": effect.source_unit,
                "amount": effect.amount,
                "remaining_segments": effect.remaining_segments,
            }
            for effect in sorted(
                (
                    effect
                    for effect in state.active_reductions
                    if effect.target_unit == unit_id and effect.target_skill == skill.id
                ),
                key=lambda effect: effect.source_id,
            )
        ]
        reason = skill_state.intrinsic_reason()
        return {
            "skill": skill.id,
            "name": skill.name,
            "charge_based": skill.charge_based,
            "available": reason is None,
            "blocked_reason": reason,
            "remaining_cooldown": skill_state.reported_cooldown(),
            "one_shot_remaining_cooldown": (
                None if skill.charge_based else skill_state.remaining_cooldown
            ),
            "charges": skill_state.charges if skill.charge_based else None,
            "pending_charges": (
                skill_state.pending_charges if skill.charge_based else None
            ),
            "max_charges": skill.max_charges if skill.charge_based else None,
            "charge_recovery": (
                list(skill_state.charge_recovery) if skill.charge_based else []
            ),
            "effective_cooldown": effective,
            "reduction_total": sum(
                item["amount"] for item in active_reductions
            ),
            "reduction_applied": applied,
            "active_reductions": active_reductions,
            "shared_group": skill.shared_group,
            "priority": skill.priority,
            "preempted_by": [],
            "contest_object": None,
            "rule_clause": None,
        }

    def _build_skill_rows(
        self,
        state: SimulationState,
        unit_state: UnitState,
    ) -> list[dict[str, Any]]:
        return [
            self._skill_row(state, unit_state.definition.id, unit_state.skills[skill_id])
            for skill_id in sorted(unit_state.skills)
        ]

    def _build_unit_entry(
        self,
        state: SimulationState,
        unit_state: UnitState,
        turn_spec: TurnSpec,
    ) -> dict[str, Any]:
        skills = self._build_skill_rows(state, unit_state)
        available = [row["skill"] for row in skills if row["available"]]
        return {
            "unit": unit_state.definition.id,
            "name": unit_state.definition.name,
            "turn": turn_spec.turn,
            "dispatch_slots": unit_state.definition.dispatch_slots,
            "available_skills": available,
            "skills": skills,
            "requests": [],
            "adjudications": [],
            "accepted_releases": [],
            "rejected_requests": [],
        }

    def _request_record(
        self,
        turn: int,
        unit_id: str,
        request: ReleaseRequest,
        priority: int,
    ) -> dict[str, Any]:
        return {
            "request_index": request.request_index,
            "turn": turn,
            "unit": unit_id,
            "source_unit": unit_id,
            "skill": request.skill_id,
            "priority": priority,
            "source": request.source,
            "result": None,
            "reason": None,
            "rule_clause": None,
            "contest_object": None,
            "contenders": [],
            "preempted_by": [],
            "priority_basis": None,
        }

    def _reject(
        self,
        record: dict[str, Any],
        *,
        reason: str,
        clause: str,
        contest_object: str | None = None,
        contenders: Iterable[dict[str, Any]] = (),
        preempted_by: Iterable[str] = (),
        basis: str | None = None,
    ) -> None:
        record["result"] = "rejected"
        record["reason"] = reason
        record["rule_clause"] = clause
        record["contest_object"] = contest_object
        record["contenders"] = [
            {
                "unit": item["unit"],
                "skill": item["skill"],
                "priority": item["priority"],
            }
            for item in contenders
        ]
        record["preempted_by"] = list(preempted_by)
        record["priority_basis"] = basis

    def _adjudicate(
        self,
        state: SimulationState,
        unit_state: UnitState,
        turn_spec: TurnSpec,
        entry: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        unit_requests = [
            request
            for request in turn_spec.requests
            if request.unit_id == unit_state.definition.id
        ]
        skill_rows = {row["skill"]: row for row in entry["skills"]}
        records: list[dict[str, Any]] = []
        eligible: list[dict[str, Any]] = []

        for request in sorted(unit_requests, key=lambda item: item.request_index):
            skill = self.scenario_skill_map[request.skill_id]
            skill_state = unit_state.skills[request.skill_id]
            record = self._request_record(
                turn_spec.turn,
                unit_state.definition.id,
                request,
                skill.priority,
            )
            reason = skill_state.intrinsic_reason()
            if reason is not None:
                row = skill_rows[request.skill_id]
                clause = (
                    self.rules.clauses.charge_not_ready
                    if reason == "charge_not_ready"
                    else self.rules.clauses.cooldown_not_ready
                )
                self._reject(
                    record,
                    reason=reason,
                    clause=clause,
                    basis=(
                        "request rejected against turn-start cooldown/charge state; "
                        "no dispatch slot consumed"
                    ),
                )
                record["remaining_cooldown"] = row["remaining_cooldown"]
                record["charges"] = row["charges"]
                record["pending_charges"] = row["pending_charges"]
            else:
                record["remaining_cooldown"] = skill_rows[request.skill_id][
                    "remaining_cooldown"
                ]
                record["charges"] = skill_rows[request.skill_id]["charges"]
                record["pending_charges"] = skill_rows[request.skill_id][
                    "pending_charges"
                ]
                eligible.append(record)
            records.append(record)

        eligible_by_skill: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for record in eligible:
            eligible_by_skill[(record["unit"], record["skill"])].append(record)
        duplicate_losers: list[dict[str, Any]] = []
        candidates: list[dict[str, Any]] = []
        for key in sorted(eligible_by_skill):
            group = eligible_by_skill[key]
            candidates.append(group[0])
            for duplicate in group[1:]:
                self._reject(
                    duplicate,
                    reason="duplicate_request",
                    clause=self.rules.clauses.duplicate_request,
                    contest_object=f"same_skill:{key[1]}",
                    contenders=group,
                    preempted_by=[group[0]["skill"]],
                    basis="one release per skill instance per turn",
                )
                duplicate_losers.append(duplicate)

        group_candidates: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        no_group: list[dict[str, Any]] = []
        for candidate in candidates:
            group_name = self.scenario_skill_map[candidate["skill"]].shared_group
            if group_name is None:
                no_group.append(candidate)
            else:
                group_candidates[(candidate["unit"], group_name)].append(candidate)

        after_group: list[dict[str, Any]] = list(no_group)
        for key in sorted(group_candidates):
            group = group_candidates[key]
            if len(group) == 1:
                winner = group[0]
                after_group.append(winner)
                continue
            top_priority = max(item["priority"] for item in group)
            top = [item for item in group if item["priority"] == top_priority]
            if len(top) > 1:
                raise HarborError(
                    "E_CONFLICT",
                    "multiple skills in one shared cooldown group have equal priority",
                    details={
                        "turn": turn_spec.turn,
                        "unit": key[0],
                        "contest_object": f"shared_group:{key[1]}",
                        "contenders": [
                            {
                                "unit": item["unit"],
                                "skill": item["skill"],
                                "priority": item["priority"],
                            }
                            for item in sorted(top, key=lambda item: item["skill"])
                        ],
                        "priority_basis": (
                            "descending declared priority; equal top priority has "
                            "no declared deterministic tie-breaker"
                        ),
                    },
                )
            winner = top[0]
            winner["contest_object"] = f"shared_group:{key[1]}"
            winner["contenders"] = [
                {
                    "unit": item["unit"],
                    "skill": item["skill"],
                    "priority": item["priority"],
                }
                for item in sorted(group, key=lambda item: item["skill"])
            ]
            winner["priority_basis"] = (
                "highest declared priority wins shared cooldown group; "
                "equal top priority is E_CONFLICT"
            )
            after_group.append(winner)
            for loser in group:
                if loser is winner:
                    continue
                self._reject(
                    loser,
                    reason="preempted",
                    clause=self.rules.clauses.mutual_exclusion,
                    contest_object=f"shared_group:{key[1]}",
                    contenders=group,
                    preempted_by=[winner["skill"]],
                    basis=winner["priority_basis"],
                )

        capacity = unit_state.definition.dispatch_slots
        dispatch_candidates = sorted(
            after_group,
            key=lambda item: (-item["priority"], item["skill"]),
        )
        accepted: list[dict[str, Any]] = []
        if capacity <= 0:
            for loser in dispatch_candidates:
                self._reject(
                    loser,
                    reason="preempted",
                    clause=self.rules.clauses.dispatch_window,
                    contest_object="dispatch_window",
                    contenders=dispatch_candidates,
                    preempted_by=[],
                    basis="unit has zero dispatch slots",
                )
        elif len(dispatch_candidates) <= capacity:
            accepted = dispatch_candidates
            for item in accepted:
                item["result"] = "accepted"
                if len(dispatch_candidates) > 1:
                    item["contest_object"] = "dispatch_window"
                    item["contenders"] = [
                        {
                            "unit": other["unit"],
                            "skill": other["skill"],
                            "priority": other["priority"],
                        }
                        for other in dispatch_candidates
                    ]
                    item["priority_basis"] = (
                        "all candidates fit within unit dispatch capacity"
                    )
        else:
            selected = dispatch_candidates[:capacity]
            rejected = dispatch_candidates[capacity:]
            cutoff_priority = selected[-1]["priority"]
            tied = [
                item for item in dispatch_candidates if item["priority"] == cutoff_priority
            ]
            selected_tied = [item for item in selected if item["priority"] == cutoff_priority]
            if len(selected_tied) < len(tied):
                raise HarborError(
                    "E_CONFLICT",
                    "dispatch window cutoff has equal-priority contenders",
                    details={
                        "turn": turn_spec.turn,
                        "unit": unit_state.definition.id,
                        "contest_object": "dispatch_window",
                        "dispatch_slots": capacity,
                        "contenders": [
                            {
                                "unit": item["unit"],
                                "skill": item["skill"],
                                "priority": item["priority"],
                            }
                            for item in sorted(tied, key=lambda item: item["skill"])
                        ],
                        "priority_basis": (
                            "descending declared priority; equal priority at the "
                            "dispatch cutoff has no deterministic tie-breaker"
                        ),
                    },
                )
            accepted = selected
            winner_names = [item["skill"] for item in selected]
            contenders = [
                {
                    "unit": item["unit"],
                    "skill": item["skill"],
                    "priority": item["priority"],
                }
                for item in dispatch_candidates
            ]
            for item in accepted:
                item["result"] = "accepted"
                item["contest_object"] = "dispatch_window"
                item["contenders"] = contenders
                item["priority_basis"] = (
                    "highest declared priority fills dispatch slots; "
                    "invalid or mutually-exclusive requests consume no slot"
                )
            for loser in rejected:
                self._reject(
                    loser,
                    reason="preempted",
                    clause=self.rules.clauses.dispatch_window,
                    contest_object="dispatch_window",
                    contenders=dispatch_candidates,
                    preempted_by=winner_names,
                    basis=(
                        "descending declared priority; equal priority at the "
                        "dispatch cutoff is E_CONFLICT"
                    ),
                )

        for group in group_candidates.values():
            if len(group) == 1 and group[0] in accepted and not group[0]["result"]:
                group[0]["result"] = "accepted"

        if capacity <= 0:
            for candidate in accepted:
                candidate["result"] = "accepted"

        for record in records:
            if record["result"] is None:
                record["result"] = "accepted"
        return records, accepted

    def _apply_accepted(
        self,
        state: SimulationState,
        unit_state: UnitState,
        accepted: list[dict[str, Any]],
    ) -> None:
        for record in accepted:
            skill_state = unit_state.skills[record["skill"]]
            cooldown, _ = self._effective_cooldown(
                state,
                unit_state.definition.id,
                record["skill"],
            )
            if skill_state.is_charge_based:
                if skill_state.charges <= 0:
                    raise HarborError(
                        "E_CONFLICT",
                        "accepted charge release has no charge",
                        details={
                            "unit": unit_state.definition.id,
                            "skill": record["skill"],
                            "turn": record["turn"],
                        },
                    )
                skill_state.charges -= 1
                skill_state.charge_recovery.append(cooldown)
            else:
                skill_state.remaining_cooldown = cooldown
            record["cooldown_after_release"] = cooldown

    def _annotate_preemption(
        self,
        entry: dict[str, Any],
        decisions: list[dict[str, Any]],
    ) -> None:
        rows = {row["skill"]: row for row in entry["skills"]}
        accepted_skills = {
            decision["skill"]
            for decision in decisions
            if decision["result"] == "accepted"
        }
        for decision in decisions:
            if decision["result"] != "rejected":
                continue
            if decision["reason"] not in {
                "preempted",
                "duplicate_request",
            }:
                continue
            if decision["skill"] in accepted_skills:
                continue
            row = rows[decision["skill"]]
            row["preemption_reason"] = decision["reason"]
            row["preempted_by"] = list(decision["preempted_by"])
            row["contest_object"] = decision["contest_object"]
            row["rule_clause"] = decision["rule_clause"]

    def _restore_snapshot(
        self,
        snapshot: dict[str, Any],
    ) -> tuple[SimulationState, int]:
        if not isinstance(snapshot, dict):
            raise HarborError("E_SNAPSHOT", "snapshot must be an object")
        if snapshot.get("format") not in (None, SNAPSHOT_FORMAT):
            raise HarborError(
                "E_SNAPSHOT",
                "unsupported snapshot format",
                details={"format": snapshot.get("format")},
            )
        snapshot_version = snapshot.get("version_id")
        if snapshot_version != self.rules.version_id:
            raise HarborError(
                "E_SNAPSHOT",
                "snapshot rules version does not match requested rules version",
                details={
                    "snapshot_version": snapshot_version,
                    "requested_version": self.rules.version_id,
                },
            )
        snapshot_policy = snapshot.get("charge_recovery_policy")
        if (
            snapshot_policy is not None
            and snapshot_policy != self.rules.charge_recovery_policy
        ):
            raise HarborError(
                "E_SNAPSHOT",
                "snapshot charge recovery policy does not match requested rules",
                details={
                    "snapshot_policy": snapshot_policy,
                    "requested_policy": self.rules.charge_recovery_policy,
                },
            )
        turn = snapshot.get("turn")
        if isinstance(turn, bool) or not isinstance(turn, int):
            raise HarborError(
                "E_SNAPSHOT",
                "snapshot turn must be an integer",
                details={"turn": turn},
            )
        if turn not in {spec.turn for spec in self.scenario.turns}:
            raise HarborError(
                "E_SNAPSHOT",
                "snapshot turn is absent from the scenario sequence",
                details={"turn": turn},
            )
        state_raw = snapshot.get("state")
        if not isinstance(state_raw, dict):
            raise HarborError("E_SNAPSHOT", "snapshot is missing state object")
        units_raw = state_raw.get("units")
        if not isinstance(units_raw, list):
            raise HarborError("E_SNAPSHOT", "snapshot state is missing units")

        state = initial_state(self.scenario)
        restored_units: set[str] = set()
        for unit_index, raw_unit in enumerate(units_raw):
            path = f"snapshot.state.units[{unit_index}]"
            if not isinstance(raw_unit, dict):
                raise HarborError("E_SNAPSHOT", "snapshot unit must be an object", path=path)
            unit_id = raw_unit.get("unit")
            if unit_id not in self.scenario_unit_map:
                raise HarborError(
                    "E_SNAPSHOT",
                    "snapshot contains an unknown unit",
                    path=path,
                    details={"unit": unit_id},
                )
            if unit_id in restored_units:
                raise HarborError(
                    "E_SNAPSHOT",
                    "snapshot contains a duplicate unit",
                    path=path,
                    details={"unit": unit_id},
                )
            restored_units.add(unit_id)
            unit_state = state.units[unit_id]
            skill_items = raw_unit.get("skills")
            if not isinstance(skill_items, list):
                raise HarborError(
                    "E_SNAPSHOT",
                    "snapshot unit is missing skills",
                    path=f"{path}.skills",
                )
            restored_skills: set[str] = set()
            for skill_index, raw_skill in enumerate(skill_items):
                skill_path = f"{path}.skills[{skill_index}]"
                if not isinstance(raw_skill, dict):
                    raise HarborError(
                        "E_SNAPSHOT",
                        "snapshot skill must be an object",
                        path=skill_path,
                    )
                skill_id = raw_skill.get("skill")
                if skill_id not in unit_state.skills:
                    raise HarborError(
                        "E_SNAPSHOT",
                        "snapshot contains a skill not assigned to the unit",
                        path=skill_path,
                        details={"unit": unit_id, "skill": skill_id},
                    )
                if skill_id in restored_skills:
                    raise HarborError(
                        "E_SNAPSHOT",
                        "snapshot contains a duplicate skill",
                        path=skill_path,
                        details={"unit": unit_id, "skill": skill_id},
                    )
                restored_skills.add(skill_id)
                skill_state = unit_state.skills[skill_id]
                skill_state.remaining_cooldown = self._snapshot_int(
                    raw_skill.get("remaining_cooldown"),
                    f"{skill_path}.remaining_cooldown",
                )
                skill_state.charges = self._snapshot_int(
                    raw_skill.get("charges"),
                    f"{skill_path}.charges",
                    minimum=0,
                    maximum=skill_state.definition.max_charges,
                )
                pending = raw_skill.get("pending_charges", 0)
                skill_state.pending_charges = self._snapshot_int(
                    pending,
                    f"{skill_path}.pending_charges",
                    minimum=0,
                    maximum=skill_state.definition.max_charges,
                )
                recovery = raw_skill.get("charge_recovery", [])
                if not isinstance(recovery, list):
                    raise HarborError(
                        "E_SNAPSHOT",
                        "snapshot charge_recovery must be an array",
                        path=f"{skill_path}.charge_recovery",
                    )
                skill_state.charge_recovery = [
                    self._snapshot_int(
                        item,
                        f"{skill_path}.charge_recovery[{index}]",
                        minimum=0,
                    )
                    for index, item in enumerate(recovery)
                ]
                total_slots = (
                    skill_state.charges
                    + skill_state.pending_charges
                    + len(skill_state.charge_recovery)
                )
                if total_slots > skill_state.definition.max_charges:
                    raise HarborError(
                        "E_SNAPSHOT",
                        "snapshot charge state exceeds max_charges",
                        path=skill_path,
                        details={
                            "unit": unit_id,
                            "skill": skill_id,
                            "max_charges": skill_state.definition.max_charges,
                            "represented_slots": total_slots,
                        },
                    )
            missing = set(unit_state.skills) - restored_skills
            if missing:
                raise HarborError(
                    "E_SNAPSHOT",
                    "snapshot is missing skill state",
                    path=f"{path}.skills",
                    details={"unit": unit_id, "missing_skills": sorted(missing)},
                )

        missing_units = set(state.units) - restored_units
        if missing_units:
            raise HarborError(
                "E_SNAPSHOT",
                "snapshot is missing unit state",
                path="snapshot.state.units",
                details={"missing_units": sorted(missing_units)},
            )

        effects_raw = state_raw.get("active_reductions", [])
        if not isinstance(effects_raw, list):
            raise HarborError(
                "E_SNAPSHOT",
                "snapshot active_reductions must be an array",
                path="snapshot.state.active_reductions",
            )
        restored_effects: list[ActiveReduction] = []
        for index, raw_effect in enumerate(effects_raw):
            path = f"snapshot.state.active_reductions[{index}]"
            if not isinstance(raw_effect, dict):
                raise HarborError(
                    "E_SNAPSHOT",
                    "snapshot active reduction must be an object",
                    path=path,
                )
            target_unit = raw_effect.get("target_unit")
            target_skill = raw_effect.get("target_skill")
            if target_unit not in state.units or target_skill not in state.units[
                target_unit
            ].skills:
                raise HarborError(
                    "E_SNAPSHOT",
                    "snapshot active reduction targets an unknown skill instance",
                    path=path,
                    details={"unit": target_unit, "skill": target_skill},
                )
            definition = self.scenario_skill_map[target_skill]
            source_defs = {source.id: source for source in definition.reduction_sources}
            source_id = raw_effect.get("source_id")
            if source_id not in source_defs:
                raise HarborError(
                    "E_SNAPSHOT",
                    "snapshot active reduction references an unknown source",
                    path=path,
                    details={"skill": target_skill, "source": source_id},
                )
            source_def: ReductionSourceDef = source_defs[source_id]
            restored_effects.append(
                ActiveReduction(
                    target_unit=target_unit,
                    target_skill=target_skill,
                    source_id=source_id,
                    source_unit=str(raw_effect.get("source_unit", source_def.source_unit)),
                    amount=self._snapshot_int(
                        raw_effect.get("amount", source_def.amount),
                        f"{path}.amount",
                        minimum=1,
                    ),
                    remaining_segments=self._snapshot_int(
                        raw_effect.get("remaining_segments"),
                        f"{path}.remaining_segments",
                        minimum=1,
                        maximum=source_def.duration_segments,
                    ),
                    started_turn=self._snapshot_int(
                        raw_effect.get("started_turn", 1),
                        f"{path}.started_turn",
                        minimum=1,
                    ),
                )
            )
        state.active_reductions = restored_effects
        return state, turn

    @staticmethod
    def _snapshot_int(
        value: Any,
        path: str,
        *,
        minimum: int | None = None,
        maximum: int | None = None,
    ) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise HarborError(
                "E_SNAPSHOT",
                "snapshot numeric field must be an integer",
                path=path,
                details={"value": value},
            )
        if minimum is not None and value < minimum:
            raise HarborError(
                "E_SNAPSHOT",
                "snapshot numeric field is below its minimum",
                path=path,
                details={"value": value, "minimum": minimum},
            )
        if maximum is not None and value > maximum:
            raise HarborError(
                "E_SNAPSHOT",
                "snapshot numeric field exceeds its maximum",
                path=path,
                details={"value": value, "maximum": maximum},
            )
        return value


def simulate(scenario: Scenario, rules: RulesConfig) -> SimulationRun:
    return Simulator(scenario, rules).run()


def load_snapshot(path: str | Path) -> dict[str, Any]:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except OSError as exc:
        raise HarborError(
            "E_SNAPSHOT",
            f"cannot read snapshot: {exc}",
            details={"path": str(path)},
        ) from exc
    except json.JSONDecodeError as exc:
        raise HarborError(
            "E_SNAPSHOT",
            "snapshot is not valid JSON",
            details={
                "path": str(path),
                "line": exc.lineno,
                "column": exc.colno,
                "message": exc.msg,
            },
        ) from exc
    if not isinstance(value, dict):
        raise HarborError("E_SNAPSHOT", "snapshot must be a JSON object")
    return value


def resume_from_snapshot(
    scenario: Scenario,
    rules: RulesConfig,
    snapshot: dict[str, Any],
) -> SimulationRun:
    return Simulator(scenario, rules).resume(snapshot)


def compare_rules(
    scenario: Scenario,
    rules_a: RulesConfig,
    rules_b: RulesConfig,
) -> dict[str, Any]:
    if rules_a.version_id == rules_b.version_id:
        raise schema_error(
            "the two compared rule versions must have distinct version_id values",
            path="version_id",
            details={"version_id": rules_a.version_id},
        )
    run_a = simulate(scenario, rules_a)
    run_b = simulate(scenario, rules_b)
    frames_a = {frame["turn"]: frame for frame in run_a.data["frames"]}
    frames_b = {frame["turn"]: frame for frame in run_b.data["frames"]}
    sequence = [spec.turn for spec in scenario.turns]
    rows: list[dict[str, Any]] = []
    differences: list[dict[str, Any]] = []

    for turn in sequence:
        frame_a = frames_a[turn]
        frame_b = frames_b[turn]
        units_a = {unit["unit"]: unit for unit in frame_a["units"]}
        units_b = {unit["unit"]: unit for unit in frame_b["units"]}
        for unit_id in sorted(set(units_a) | set(units_b)):
            skills_a = {
                row["skill"]: row for row in units_a[unit_id]["skills"]
            }
            skills_b = {
                row["skill"]: row for row in units_b[unit_id]["skills"]
            }
            for skill_id in sorted(set(skills_a) | set(skills_b)):
                row_a = skills_a.get(skill_id, {})
                row_b = skills_b.get(skill_id, {})
                available_a = bool(row_a.get("available"))
                available_b = bool(row_b.get("available"))
                cooldown_a = row_a.get("remaining_cooldown")
                cooldown_b = row_b.get("remaining_cooldown")
                charges_a = row_a.get("charges")
                charges_b = row_b.get("charges")
                released_a = any(
                    item["skill"] == skill_id
                    for item in units_a[unit_id]["accepted_releases"]
                )
                released_b = any(
                    item["skill"] == skill_id
                    for item in units_b[unit_id]["accepted_releases"]
                )
                availability_diff = None
                if available_a != available_b:
                    availability_diff = (
                        f"{rules_a.version_id}_only"
                        if available_a
                        else f"{rules_b.version_id}_only"
                    )
                cooldown_delta = None
                if isinstance(cooldown_a, int) and isinstance(cooldown_b, int):
                    cooldown_delta = cooldown_b - cooldown_a
                charges_delta = None
                if isinstance(charges_a, int) and isinstance(charges_b, int):
                    charges_delta = charges_b - charges_a
                changed = (
                    available_a != available_b
                    or cooldown_a != cooldown_b
                    or charges_a != charges_b
                    or released_a != released_b
                )
                row = {
                    "turn": turn,
                    "unit": unit_id,
                    "skill": skill_id,
                    "version_a": rules_a.version_id,
                    "version_b": rules_b.version_id,
                    "version_pair": [rules_a.version_id, rules_b.version_id],
                    "availability": {
                        rules_a.version_id: available_a,
                        rules_b.version_id: available_b,
                    },
                    "availability_difference": availability_diff,
                    "remaining_cooldown": {
                        rules_a.version_id: cooldown_a,
                        rules_b.version_id: cooldown_b,
                    },
                    "remaining_cooldown_delta": cooldown_delta,
                    "charges": {
                        rules_a.version_id: charges_a,
                        rules_b.version_id: charges_b,
                    },
                    "charges_delta": charges_delta,
                    "pending_charges": {
                        rules_a.version_id: row_a.get("pending_charges"),
                        rules_b.version_id: row_b.get("pending_charges"),
                    },
                    "cooldown_budget": {
                        rules_a.version_id: {
                            "remaining_cooldown": cooldown_a,
                            "charges": charges_a,
                            "pending_charges": row_a.get("pending_charges"),
                        },
                        rules_b.version_id: {
                            "remaining_cooldown": cooldown_b,
                            "charges": charges_b,
                            "pending_charges": row_b.get("pending_charges"),
                        },
                    },
                    "released": {
                        rules_a.version_id: released_a,
                        rules_b.version_id: released_b,
                    },
                    "changed": changed,
                }
                rows.append(row)
                if changed:
                    differences.append(row)

    return {
        "ok": True,
        "scenario_seed": scenario.seed,
        "versions": {
            rules_a.version_id: {
                "label": rules_a.label,
                "charge_recovery_policy": rules_a.charge_recovery_policy,
                "rule_clauses": rules_a.clauses.as_dict(),
            },
            rules_b.version_id: {
                "label": rules_b.label,
                "charge_recovery_policy": rules_b.charge_recovery_policy,
                "rule_clauses": rules_b.clauses.as_dict(),
            },
        },
        "differences": differences,
        "rows": rows,
        "runs": {
            rules_a.version_id: run_a.data,
            rules_b.version_id: run_b.data,
        },
    }


def diagnose(
    scenario: Scenario,
    rules: RulesConfig,
    turn: int,
    unit_id: str,
    skill_id: str | None = None,
) -> dict[str, Any]:
    if unit_id not in scenario.unit_map():
        raise HarborError(
            "E_SCHEMA",
            f"unknown unit {unit_id!r}",
            path="unit",
            source_unit=unit_id,
        )
    turn_specs = {spec.turn: spec for spec in scenario.turns}
    if turn not in turn_specs:
        raise HarborError(
            "E_SCHEMA",
            f"turn {turn} is absent from the scenario",
            path="turn",
            details={"turn": turn},
        )
    unit_skills = {
        assignment.skill_id for assignment in scenario.unit_map()[unit_id].skills
    }
    if skill_id is not None and skill_id not in unit_skills:
        raise HarborError(
            "E_SCHEMA",
            f"skill {skill_id!r} is not assigned to unit {unit_id!r}",
            path="skill",
            source_unit=unit_id,
            details={"unit": unit_id, "skill": skill_id},
        )

    run = simulate(scenario, rules)
    frame = next(item for item in run.data["frames"] if item["turn"] == turn)
    unit_frame = next(item for item in frame["units"] if item["unit"] == unit_id)
    rows = {row["skill"]: row for row in unit_frame["skills"]}
    selected = [skill_id] if skill_id is not None else sorted(rows)
    diagnostics: list[dict[str, Any]] = []
    for item_id in selected:
        row = rows[item_id]
        decisions = [
            decision
            for decision in unit_frame["requests"]
            if decision["skill"] == item_id
        ]
        rejected = [
            decision for decision in decisions if decision["result"] == "rejected"
        ]
        accepted = [
            decision for decision in decisions if decision["result"] == "accepted"
        ]
        if row["blocked_reason"] == "cooldown_not_ready":
            state = "cooldown_not_ready"
        elif row["blocked_reason"] == "charge_not_ready":
            state = "charge_not_ready"
        elif accepted:
            state = "released"
        elif rejected and rejected[0]["reason"] in {"preempted", "duplicate_request"}:
            state = "preempted"
        elif row["available"]:
            state = "available"
        else:
            state = row["blocked_reason"] or "unavailable"
        primary_rejection = rejected[0] if rejected else None
        diagnostics.append(
            {
                "turn": turn,
                "unit": unit_id,
                "skill": item_id,
                "version_id": rules.version_id,
                "state": state,
                "available_at_turn_start": row["available"],
                "remaining_cooldown": row["remaining_cooldown"],
                "charges": row["charges"],
                "pending_charges": row["pending_charges"],
                "charge_recovery": row["charge_recovery"],
                "effective_cooldown": row["effective_cooldown"],
                "preempted_by": (
                    row["preempted_by"]
                    if row["preempted_by"]
                    else (primary_rejection["preempted_by"] if primary_rejection else [])
                ),
                "contest_object": (
                    row["contest_object"]
                    if row["contest_object"]
                    else (
                        primary_rejection["contest_object"]
                        if primary_rejection
                        else None
                    )
                ),
                "rule_clause": (
                    row["rule_clause"]
                    if row["rule_clause"]
                    else (
                        primary_rejection["rule_clause"]
                        if primary_rejection
                        else None
                    )
                ),
                "basis": (
                    primary_rejection["priority_basis"]
                    if primary_rejection
                    else None
                ),
            }
        )
    return {
        "ok": True,
        "version_id": rules.version_id,
        "turn": turn,
        "unit": unit_id,
        "diagnostics": diagnostics,
        "unavailable": [
            item for item in diagnostics if item["state"] != "available"
            and item["state"] != "released"
        ],
    }
