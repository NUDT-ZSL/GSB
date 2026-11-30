from __future__ import annotations

from dataclasses import replace
from typing import Any

from .models import (
    Problem,
    TimeWindow,
    format_datetime,
    load_json,
    parse_datetime,
)
from .solver import Assignments, Objective, Scheduler


def _parse_counts(value: Any) -> dict[str, int]:
    if value is None:
        return {}
    if isinstance(value, list):
        return {str(skill): 1 for skill in value}
    if not isinstance(value, dict):
        raise ValueError("技能需求必须是对象或列表")
    result = {}
    for skill, count in value.items():
        number = int(count)
        if number < 0:
            raise ValueError("技能需求人数不能为负数")
        if number:
            result[str(skill)] = number
    return result


def load_changes(path: str) -> dict[str, Any]:
    data = load_json(path)
    if not isinstance(data, dict):
        raise ValueError("变更文件必须是 JSON 对象")
    leaves = data.get("leaves", [])
    updates = data.get("shift_updates", data.get("demand_changes", []))
    if not isinstance(leaves, list) or not isinstance(updates, list):
        raise ValueError("leaves 和 shift_updates 必须是列表")
    return data


def apply_changes(
    problem: Problem, changes: dict[str, Any]
) -> tuple[Problem, dict[str, Any]]:
    updated = problem.clone_shallow()
    changed: dict[str, Any] = {
        "leaves": [],
        "shift_updates": [],
        "availability_updates": [],
    }

    for item in changes.get("leaves", []):
        if not isinstance(item, dict):
            raise ValueError("请假记录必须是对象")
        staff_id = str(item.get("staff_id", ""))
        if staff_id not in updated.staff:
            raise ValueError(f"请假记录中的未知人员: {staff_id}")
        start = parse_datetime(str(item["start"]), updated.config.timezone)
        end = parse_datetime(str(item["end"]), updated.config.timezone)
        if end <= start:
            raise ValueError(f"人员 {staff_id} 的请假结束时间必须晚于开始时间")
        updated.leaves.setdefault(staff_id, []).append(TimeWindow(start, end))
        changed["leaves"].append(
            {
                "staff_id": staff_id,
                "start": format_datetime(start),
                "end": format_datetime(end),
            }
        )

    for item in changes.get("shift_updates", changes.get("demand_changes", [])):
        if not isinstance(item, dict):
            raise ValueError("班次需求变更必须是对象")
        shift_id = str(item.get("shift_id", ""))
        try:
            shift = updated.get_shift(shift_id)
        except KeyError as exc:
            raise ValueError(f"变更记录中的未知班次: {shift_id}") from exc

        update_log: dict[str, Any] = {"shift_id": shift_id}
        replacements: dict[str, Any] = {}
        if "required_people" in item:
            required_people = int(item["required_people"])
            if required_people < 1:
                raise ValueError(f"班次 {shift_id} 的 required_people 必须至少为 1")
            replacements["required_people"] = required_people
            update_log["required_people"] = required_people
        if "required_skills" in item:
            skills = _parse_counts(item["required_skills"])
            replacements["required_skills"] = skills
            update_log["required_skills"] = skills
        if "skill_delta" in item:
            if not isinstance(item["skill_delta"], dict):
                raise ValueError("skill_delta 必须是技能到增量的对象")
            skills = dict(shift.required_skills)
            for skill, delta in item["skill_delta"].items():
                number = skills.get(str(skill), 0) + int(delta)
                if number < 0:
                    raise ValueError(f"班次 {shift_id} 的技能 {skill} 需求不能为负数")
                if number:
                    skills[str(skill)] = number
                else:
                    skills.pop(str(skill), None)
            replacements["required_skills"] = skills
            update_log["required_skills"] = skills
        if "required_levels" in item:
            levels = _parse_counts(item["required_levels"])
            replacements["required_levels"] = levels
            update_log["required_levels"] = levels
        if "label" in item:
            replacements["label"] = str(item["label"])
            update_log["label"] = replacements["label"]

        if replacements:
            new_shift = replace(shift, **replacements)
            updated.shifts = [
                new_shift if candidate.id == shift_id else candidate
                for candidate in updated.shifts
            ]
            changed["shift_updates"].append(update_log)

    return updated, changed


def affected_scope(
    scheduler: Scheduler,
    previous_assignments: Assignments,
    changed: dict[str, Any],
) -> tuple[set[str], set[str], dict[str, list[str]]]:
    problem = scheduler.problem
    shifts_by_id = problem.shift_map()
    direct: set[str] = set()
    reasons: dict[str, list[str]] = {}

    for leave in changed["leaves"]:
        leave_start = parse_datetime(leave["start"], problem.config.timezone)
        leave_end = parse_datetime(leave["end"], problem.config.timezone)
        staff_id = leave["staff_id"]
        for shift_id, staff_ids in previous_assignments.items():
            if staff_id not in staff_ids:
                continue
            shift = shifts_by_id.get(shift_id)
            if shift is None:
                continue
            if leave_start < shift.end and shift.start < leave_end:
                direct.add(shift_id)
                reasons.setdefault(
                    shift_id, []
                ).append(f"人员 {staff_id} 请假直接受影响")

    for update in changed["shift_updates"]:
        shift_id = update["shift_id"]
        if shift_id in shifts_by_id:
            direct.add(shift_id)
            reasons.setdefault(shift_id, []).append("班次需求发生调整")

    expanded = set(direct)
    for direct_shift in list(direct):
        staff_ids = set(previous_assignments.get(direct_shift, []))
        for shift_id, assigned in previous_assignments.items():
            if shift_id == direct_shift or shift_id in expanded:
                continue
            shared = staff_ids.intersection(assigned)
            if shared:
                expanded.add(shift_id)
                reasons.setdefault(shift_id, []).append(
                    f"与 {direct_shift} 共享人员 {', '.join(sorted(shared))}"
                )
    return direct, expanded, reasons


def compare_plans(
    before_problem: Problem,
    after_problem: Problem,
    before_assignments: Assignments,
    after_assignments: Assignments,
    before_objective: Objective,
    after_objective: Objective,
    direct_scope: set[str],
    affected: set[str],
    changed: dict[str, Any],
    reasons: dict[str, list[str]],
) -> dict[str, Any]:
    before_scheduler = Scheduler(before_problem)
    after_scheduler = Scheduler(after_problem)
    changed_rows = []
    for shift in after_problem.shifts:
        before = list(before_assignments.get(shift.id, []))
        after = list(after_assignments.get(shift.id, []))
        if before == after:
            continue
        changed_rows.append(
            {
                "shift_id": shift.id,
                "before": before,
                "after": after,
                "added": [staff for staff in after if staff not in before],
                "removed": [staff for staff in before if staff not in after],
            }
        )

    before_gap = before_scheduler.objective(before_assignments).skill_gap
    after_gap = sum(
        after_scheduler.shift_skill_gap(
            after_problem.get_shift(shift_id), staff_ids
        )
        for shift_id, staff_ids in after_assignments.items()
        if shift_id in after_scheduler.shifts_by_id
    )
    return {
        "label": changed.get("label", "增量重排"),
        "changed_entities": changed,
        "direct_affected_shift_ids": sorted(direct_scope),
        "affected_shift_ids": sorted(affected),
        "recomputed_shift_ids": sorted(affected),
        "scope_reasons": {
            shift_id: value for shift_id, value in sorted(reasons.items())
        },
        "scope_rule": (
            "直接受影响班次，加上与直接受影响班次共享任一当班人员的一跳关联班次；"
            "其余班次保持原排班。"
        ),
        "before": {
            "objective": before_objective.to_dict(),
            "total_coverage_gap": before_gap,
        },
        "after": {
            "objective": after_objective.to_dict(),
            "total_coverage_gap": after_gap,
        },
        "delta": {
            "total_coverage_gap": after_gap - before_gap,
            "headcount_gap": (
                after_objective.headcount_gap - before_objective.headcount_gap
            ),
            "load_variance": (
                float(after_objective.load_variance)
                - float(before_objective.load_variance)
            ),
            "total_assignments": (
                after_objective.total_assignments
                - before_objective.total_assignments
            ),
        },
        "assignment_changes": changed_rows,
    }
