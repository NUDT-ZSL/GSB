"""Load and validate local JSON scenario and rule files."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import HarborError, schema_error
from .model import (
    ReductionSourceDef,
    ReleaseRequest,
    RuleClauses,
    RulesConfig,
    Scenario,
    SkillAssignment,
    SkillDef,
    TurnSpec,
    UnitDef,
)


def _read_json(path: str | Path, kind: str) -> Any:
    source_path = str(path)
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise schema_error(
            f"cannot read {kind} file: {exc}",
            path=source_path,
        ) from exc
    except json.JSONDecodeError as exc:
        raise schema_error(
            f"invalid JSON in {kind} file: {exc.msg}",
            path=f"{source_path}:{exc.lineno}:{exc.colno}",
        ) from exc


def _object(value: Any, path: str, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise schema_error(f"{what} must be an object", path=path)
    return value


def _list(value: Any, path: str, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise schema_error(f"{what} must be an array", path=path)
    return value


def _integer(
    value: Any,
    path: str,
    what: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise schema_error(f"{what} must be an integer", path=path)
    if minimum is not None and value < minimum:
        raise schema_error(f"{what} must be >= {minimum}", path=path)
    if maximum is not None and value > maximum:
        raise schema_error(f"{what} must be <= {maximum}", path=path)
    return value


def _string(value: Any, path: str, what: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise schema_error(f"{what} must be a non-empty string", path=path)
    return value


def _first(data: dict[str, Any], names: tuple[str, ...], default: Any = None) -> Any:
    for name in names:
        if name in data:
            return data[name]
    return default


def _parse_reduction_sources(
    raw: Any,
    skill_path: str,
) -> tuple[ReductionSourceDef, ...]:
    if raw is None:
        return ()
    source_list = _list(raw, f"{skill_path}.reduction_sources", "reduction_sources")
    parsed: list[ReductionSourceDef] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(source_list):
        path = f"{skill_path}.reduction_sources[{index}]"
        obj = _object(item, path, "reduction source")
        source_id = _string(_first(obj, ("id", "source_id")), f"{path}.id", "source id")
        if source_id in seen_ids:
            raise schema_error(
                f"duplicate reduction source id {source_id!r}",
                path=f"{path}.id",
            )
        seen_ids.add(source_id)
        source_unit = _string(
            _first(obj, ("source_unit", "unit", "unit_id")),
            f"{path}.source_unit",
            "source unit",
        )
        amount = _integer(
            _first(obj, ("amount", "reduction", "turns"), 1),
            f"{path}.amount",
            "reduction amount",
            minimum=1,
        )
        duration = _integer(
            _first(obj, ("duration_segments", "duration", "active_segments"), 1),
            f"{path}.duration_segments",
            "effect duration",
            minimum=1,
        )
        start_turn = _integer(
            _first(obj, ("start_turn", "activate_turn"), 1),
            f"{path}.start_turn",
            "effect start turn",
            minimum=1,
        )
        parsed.append(
            ReductionSourceDef(
                id=source_id,
                source_unit=source_unit,
                amount=amount,
                duration_segments=duration,
                start_turn=start_turn,
            )
        )
    return tuple(parsed)


def _parse_skills(raw: Any, root_key: str = "skills") -> tuple[SkillDef, ...]:
    if raw is None:
        return ()
    skills_raw = _list(raw, root_key, "skills")
    parsed: list[SkillDef] = []
    seen: set[str] = set()
    for index, item in enumerate(skills_raw):
        path = f"{root_key}[{index}]"
        obj = _object(item, path, "skill definition")
        skill_id = _string(obj.get("id"), f"{path}.id", "skill id")
        if skill_id in seen:
            raise schema_error(
                f"duplicate skill id {skill_id!r}",
                path=f"{path}.id",
                details={"skill": skill_id},
            )
        seen.add(skill_id)
        base_cooldown = _integer(
            _first(obj, ("base_cooldown", "cooldown"), None),
            f"{path}.base_cooldown",
            "base cooldown",
            minimum=1,
        )
        max_charges = _integer(
            _first(obj, ("max_charges", "charge_cap"), 1),
            f"{path}.max_charges",
            "maximum charges",
            minimum=1,
        )
        charge_based_value = obj.get("charge_based", max_charges > 1)
        if not isinstance(charge_based_value, bool):
            raise schema_error(
                "charge_based must be a boolean",
                path=f"{path}.charge_based",
            )
        charge_based = charge_based_value
        if not charge_based and max_charges != 1:
            raise schema_error(
                "a one-shot skill must have max_charges = 1",
                path=f"{path}.max_charges",
            )
        initial_charges = _integer(
            _first(obj, ("initial_charges", "start_charges"), max_charges),
            f"{path}.initial_charges",
            "initial charges",
            minimum=0,
            maximum=max_charges,
        )
        reduction_cap = _integer(
            _first(
                obj,
                ("reduction_cap", "cooldown_reduction_cap", "max_reduction"),
                max(0, base_cooldown - 1),
            ),
            f"{path}.reduction_cap",
            "cooldown reduction cap",
            minimum=0,
            maximum=max(0, base_cooldown - 1),
        )
        shared_group_raw = _first(
            obj,
            ("shared_group", "shared_cooldown_group", "cooldown_group"),
        )
        if shared_group_raw is not None:
            shared_group = _string(
                shared_group_raw,
                f"{path}.shared_group",
                "shared cooldown group",
            )
        else:
            shared_group = None
        priority = _integer(
            _first(obj, ("priority", "release_priority"), 0),
            f"{path}.priority",
            "priority",
        )
        sources = _parse_reduction_sources(
            _first(obj, ("reduction_sources", "cooldown_reductions")),
            path,
        )
        parsed.append(
            SkillDef(
                id=skill_id,
                name=str(obj.get("name", skill_id)),
                base_cooldown=base_cooldown,
                max_charges=max_charges,
                charge_based=charge_based,
                initial_charges=initial_charges,
                reduction_cap=reduction_cap,
                shared_group=shared_group,
                priority=priority,
                reduction_sources=sources,
            )
        )
    return tuple(parsed)


def _parse_assignment(
    raw: Any,
    path: str,
    skill_map: dict[str, SkillDef],
) -> SkillAssignment:
    if isinstance(raw, str):
        obj: dict[str, Any] = {"skill": raw}
    else:
        obj = _object(raw, path, "skill assignment")
    skill_id = _string(
        _first(obj, ("skill_id", "skill", "id")),
        f"{path}.skill",
        "assigned skill id",
    )
    if skill_id not in skill_map:
        raise schema_error(
            f"unit references undefined skill {skill_id!r}",
            path=f"{path}.skill",
            details={"skill": skill_id},
        )
    skill_def = skill_map[skill_id]
    remaining = _integer(
        _first(obj, ("remaining_cooldown", "cooldown_remaining"), 0),
        f"{path}.remaining_cooldown",
        "remaining cooldown",
        minimum=0,
    )
    default_charges = skill_def.initial_charges if skill_def.charge_based else 1
    current_charges = _integer(
        _first(obj, ("current_charges", "charges", "initial_charges"), default_charges),
        f"{path}.current_charges",
        "current charges",
        minimum=0,
        maximum=skill_def.max_charges,
    )
    pending = _integer(
        _first(obj, ("pending_charges", "deferred_charges"), 0),
        f"{path}.pending_charges",
        "pending charges",
        minimum=0,
        maximum=skill_def.max_charges,
    )
    if current_charges + pending > skill_def.max_charges:
        raise schema_error(
            "current plus pending charges exceed max_charges",
            path=f"{path}.current_charges",
        )
    recovery_raw = _first(obj, ("charge_recovery", "recovery", "charge_progress"), None)
    if recovery_raw is None:
        missing = skill_def.max_charges - current_charges - pending
        recovery = tuple(0 for _ in range(missing))
    else:
        recovery_items = _list(
            recovery_raw,
            f"{path}.charge_recovery",
            "charge recovery progress",
        )
        recovery_values: list[int] = []
        for index, value in enumerate(recovery_items):
            recovery_values.append(
                _integer(
                    value,
                    f"{path}.charge_recovery[{index}]",
                    "charge recovery remaining turns",
                    minimum=0,
                )
            )
        if len(recovery_values) > skill_def.max_charges - current_charges - pending:
            raise schema_error(
                "charge_recovery has more entries than recoverable charge slots",
                path=f"{path}.charge_recovery",
            )
        recovery_values.extend(
            0
            for _ in range(
                skill_def.max_charges - current_charges - pending - len(recovery_values)
            )
        )
        recovery = tuple(recovery_values)
    return SkillAssignment(
        skill_id=skill_id,
        remaining_cooldown=remaining,
        current_charges=current_charges,
        charge_recovery=recovery,
        pending_charges=pending,
    )


def _parse_dispatch_slots(raw: Any, path: str) -> int:
    if raw is None:
        return 1
    if isinstance(raw, dict):
        raw = _first(raw, ("slots", "skills_per_turn", "capacity"), 1)
    return _integer(
        raw,
        path,
        "dispatch slots",
        minimum=0,
    )


def _parse_units(raw: Any, skill_map: dict[str, SkillDef]) -> tuple[UnitDef, ...]:
    units_raw = _list(raw, "units", "units")
    parsed: list[UnitDef] = []
    seen: set[str] = set()
    for index, item in enumerate(units_raw):
        path = f"units[{index}]"
        obj = _object(item, path, "unit")
        unit_id = _string(obj.get("id"), f"{path}.id", "unit id")
        if unit_id in seen:
            raise schema_error(
                f"duplicate unit id {unit_id!r}",
                path=f"{path}.id",
                details={"unit": unit_id},
            )
        seen.add(unit_id)
        dispatch_slots = _parse_dispatch_slots(
            _first(obj, ("dispatch_slots", "dispatch_window")),
            f"{path}.dispatch_slots",
        )
        assignments_raw = _first(obj, ("skills", "skill_assignments"), [])
        assignments_list = _list(
            assignments_raw,
            f"{path}.skills",
            "unit skill assignments",
        )
        assignments: list[SkillAssignment] = []
        assigned_skills: set[str] = set()
        for assignment_index, assignment_raw in enumerate(assignments_list):
            assignment = _parse_assignment(
                assignment_raw,
                f"{path}.skills[{assignment_index}]",
                skill_map,
            )
            if assignment.skill_id in assigned_skills:
                raise schema_error(
                    f"duplicate skill assignment {assignment.skill_id!r} on unit {unit_id!r}",
                    path=f"{path}.skills[{assignment_index}].skill",
                    details={"unit": unit_id, "skill": assignment.skill_id},
                )
            assigned_skills.add(assignment.skill_id)
            assignments.append(assignment)
        parsed.append(
            UnitDef(
                id=unit_id,
                name=str(obj.get("name", unit_id)),
                dispatch_slots=dispatch_slots,
                skills=tuple(assignments),
            )
        )
    return tuple(parsed)


def _parse_requests(
    raw: Any,
    *,
    turn: int,
    turn_path: str,
    unit_map: dict[str, UnitDef],
) -> tuple[ReleaseRequest, ...]:
    if raw is None:
        return ()
    requests_list = _list(raw, f"{turn_path}.requests", "release requests")
    parsed: list[ReleaseRequest] = []
    for index, item in enumerate(requests_list):
        path = f"{turn_path}.requests[{index}]"
        obj = _object(item, path, "release request")
        unit_id = _string(
            _first(obj, ("unit", "unit_id")),
            f"{path}.unit",
            "requesting unit",
        )
        if unit_id not in unit_map:
            raise schema_error(
                f"request references undefined unit {unit_id!r}",
                path=f"{path}.unit",
                source_unit=unit_id,
            )
        skill_id = _string(
            _first(obj, ("skill", "skill_id")),
            f"{path}.skill",
            "requested skill",
        )
        assigned = {assignment.skill_id for assignment in unit_map[unit_id].skills}
        if skill_id not in assigned:
            raise schema_error(
                f"request references skill {skill_id!r} not assigned to unit {unit_id!r}",
                path=f"{path}.skill",
                source_unit=unit_id,
                details={"turn": turn, "unit": unit_id, "skill": skill_id},
            )
        source = obj.get("source")
        if source is not None and not isinstance(source, str):
            raise schema_error("request source must be a string", path=f"{path}.source")
        parsed.append(
            ReleaseRequest(
                unit_id=unit_id,
                skill_id=skill_id,
                request_index=index,
                source=source,
            )
        )
    return tuple(parsed)


def _parse_turns(
    data: dict[str, Any],
    unit_map: dict[str, UnitDef],
) -> tuple[TurnSpec, ...]:
    turns_raw = _first(data, ("turns", "turn_sequence", "sequence"))
    if turns_raw is None:
        raise schema_error("scenario is missing turns/turn_sequence", path="turns")
    if not isinstance(turns_raw, list):
        raise schema_error("turns must be an array", path="turns")
    turn_values: list[tuple[int, dict[str, Any] | None, str]] = []
    for index, item in enumerate(turns_raw):
        path = f"turns[{index}]"
        if isinstance(item, int) and not isinstance(item, bool):
            turn = item
            obj = None
        else:
            obj = _object(item, path, "turn")
            turn = _integer(obj.get("turn"), f"{path}.turn", "turn number", minimum=1)
        if turn < 1:
            raise schema_error("turn number must be >= 1", path=f"{path}.turn")
        turn_values.append((turn, obj, path))
    if not turn_values:
        raise schema_error("turn sequence must not be empty", path="turns")
    seen_turns: set[int] = set()
    last_turn = 0
    for turn, _, path in turn_values:
        if turn in seen_turns:
            raise schema_error(f"duplicate turn {turn}", path=f"{path}.turn")
        if turn < last_turn:
            raise schema_error("turn sequence must be strictly increasing", path=path)
        seen_turns.add(turn)
        last_turn = turn

    external_requests = _first(data, ("requests", "release_requests"), None)
    if external_requests is not None:
        req_list = _list(external_requests, "requests", "release requests")
        for index, raw_request in enumerate(req_list):
            path = f"requests[{index}]"
            obj = _object(raw_request, path, "release request")
            turn = _integer(obj.get("turn"), f"{path}.turn", "request turn", minimum=1)
            if turn not in seen_turns:
                raise schema_error(
                    f"request targets turn {turn} which is absent from turn sequence",
                    path=f"{path}.turn",
                )
            for turn_index, (sequence_turn, turn_obj, turn_path) in enumerate(turn_values):
                if sequence_turn == turn:
                    if turn_obj is None:
                        turn_obj = {}
                        turn_values[turn_index] = (turn, turn_obj, turn_path)
                    merged = {key: value for key, value in obj.items() if key != "turn"}
                    existing = turn_obj.setdefault("requests", [])
                    if not isinstance(existing, list):
                        raise schema_error(
                            "turn requests must be an array",
                            path=sequence_turn_path(turn_path),
                        )
                    existing.append(merged)
                    break

    parsed_turns: list[TurnSpec] = []
    for turn, obj, path in turn_values:
        requests_raw = None
        if obj is not None:
            requests_raw = _first(obj, ("requests", "release_requests"))
        requests = _parse_requests(
            requests_raw,
            turn=turn,
            turn_path=path,
            unit_map=unit_map,
        )
        parsed_turns.append(TurnSpec(turn=turn, requests=requests))
    return tuple(parsed_turns)


def sequence_turn_path(path: str) -> str:
    return f"{path}.requests"


def parse_scenario(data: Any, *, source: str = "scenario") -> Scenario:
    obj = _object(data, source, "scenario")
    seed = _integer(obj.get("seed", 0), "seed", "random seed", minimum=0)
    scenario_id_raw = _first(obj, ("scenario_id", "id"), source)
    scenario_id = str(scenario_id_raw)
    skills_key = "skills" if "skills" in obj or "skill_definitions" not in obj else "skill_definitions"
    skills = _parse_skills(obj.get(skills_key), root_key=skills_key)
    skill_map = {skill.id: skill for skill in skills}
    units = _parse_units(obj.get("units"), skill_map)
    unit_map = {unit.id: unit for unit in units}

    for skill_index, skill in enumerate(skills):
        for source_index, reduction in enumerate(skill.reduction_sources):
            if reduction.source_unit not in unit_map:
                path = (
                    f"{skills_key}[{skill_index}].reduction_sources"
                    f"[{source_index}].source_unit"
                )
                raise schema_error(
                    f"reduction source {reduction.id!r} references undefined unit "
                    f"{reduction.source_unit!r}",
                    path=path,
                    source_unit=reduction.source_unit,
                    details={
                        "skill": skill.id,
                        "source": reduction.id,
                        "source_unit": reduction.source_unit,
                    },
                )

    turns = _parse_turns(obj, unit_map)
    expected_raw = obj.get("expected")
    if expected_raw is not None and not isinstance(expected_raw, dict):
        raise schema_error(
            "scenario expected block must be an object",
            path="expected",
        )
    return Scenario(
        seed=seed,
        units=units,
        skills=skills,
        turns=turns,
        scenario_id=scenario_id,
        expected=expected_raw,
    )


def load_scenario(path: str | Path) -> Scenario:
    return parse_scenario(_read_json(path, "scenario"), source=str(path))


def parse_rules(data: Any, *, source: str = "rules") -> RulesConfig:
    obj = _object(data, source, "rules")
    version_value = _first(obj, ("version_id", "version", "id"))
    if version_value is None:
        raise schema_error("rules are missing version_id", path="version_id")
    version_id = _string(version_value, "version_id", "rules version id")
    label = str(obj.get("label", version_id))
    policy_value = _first(
        obj,
        ("charge_recovery_policy", "charge_policy", "recovery_policy"),
    )
    if policy_value is None:
        nested = obj.get("rules")
        if isinstance(nested, dict):
            policy_value = _first(
                nested,
                ("charge_recovery_policy", "charge_policy", "recovery_policy"),
            )
    if policy_value is None:
        raise schema_error(
            "rules are missing charge_recovery_policy",
            path="charge_recovery_policy",
        )
    policy_text = _string(
        policy_value,
        "charge_recovery_policy",
        "charge recovery policy",
    ).strip().lower()
    aliases = {
        "immediate": "immediate",
        "full_immediate": "immediate",
        "instant": "immediate",
        "same_turn": "immediate",
        "next_turn": "next_turn",
        "next_turn_start": "next_turn",
        "deferred": "next_turn",
        "delayed": "next_turn",
    }
    if policy_text not in aliases:
        raise schema_error(
            "unsupported charge_recovery_policy",
            path="charge_recovery_policy",
            details={"value": policy_text},
        )
    policy = aliases[policy_text]
    clauses_raw = obj.get("clauses", {})
    if clauses_raw is None:
        clauses_raw = {}
    clauses_obj = _object(clauses_raw, "clauses", "rules clauses")

    def clause(key: str, default: str) -> str:
        value = clauses_obj.get(key, default)
        return _string(value, f"clauses.{key}", f"rule clause {key}")

    clauses = RuleClauses(
        cooldown_not_ready=clause("cooldown_not_ready", f"{version_id}-CD"),
        charge_not_ready=clause("charge_not_ready", f"{version_id}-CHARGE"),
        mutual_exclusion=clause("mutual_exclusion", f"{version_id}-EXCLUSION"),
        dispatch_window=clause("dispatch_window", f"{version_id}-DISPATCH"),
        duplicate_request=clause("duplicate_request", f"{version_id}-DUPLICATE"),
    )
    return RulesConfig(
        version_id=version_id,
        label=label,
        charge_recovery_policy=policy,
        clauses=clauses,
    )


def load_rules(path: str | Path) -> RulesConfig:
    return parse_rules(_read_json(path, "rules"), source=str(path))
