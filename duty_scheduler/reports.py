from __future__ import annotations

import math
from datetime import datetime
from fractions import Fraction
from typing import Optional

from .models import Problem, Shift, format_datetime
from .solver import Assignments, Objective, SearchTrace, Scheduler


def _minutes_between(earlier_end: datetime, later_start: datetime) -> int:
    return int(round((later_start - earlier_end).total_seconds() / 60))


def _staff_shifts(problem: Problem, assignments: Assignments, staff_id: str) -> list[Shift]:
    shifts = [
        shift
        for shift in problem.shifts
        if staff_id in assignments.get(shift.id, [])
    ]
    shifts.sort(key=lambda item: (item.start, item.id))
    return shifts


def coverage_table(
    problem: Problem,
    assignments: Assignments,
    replanned_shift_ids: Optional[set[str]] = None,
) -> list[dict[str, object]]:
    replanned_shift_ids = replanned_shift_ids or set()
    rows: list[dict[str, object]] = []
    for shift in problem.shifts:
        assigned = assignments.get(shift.id, [])
        covered_by_skill: dict[str, set[str]] = {}
        for staff_id in assigned:
            staff = problem.staff.get(staff_id)
            if staff is None:
                continue
            for skill in staff.skills:
                covered_by_skill.setdefault(skill, set()).add(staff_id)

        skill_rows: dict[str, dict[str, int]] = {}
        total_skill_gap = 0
        for skill, required in sorted(shift.required_skills.items()):
            covered = len(covered_by_skill.get(skill, set()))
            gap = max(0, required - covered)
            total_skill_gap += gap
            skill_rows[skill] = {
                "required": required,
                "covered": covered,
                "gap": gap,
            }

        level_rows: dict[str, dict[str, int]] = {}
        total_level_gap = 0
        if shift.required_levels:
            level_counts: dict[str, int] = {}
            for staff_id in assigned:
                level = problem.staff.get(staff_id).level
                if level is not None:
                    level_counts[level] = level_counts.get(level, 0) + 1
            for level, required in sorted(shift.required_levels.items()):
                covered = level_counts.get(level, 0)
                gap = max(0, required - covered)
                total_level_gap += gap
                level_rows[level] = {
                    "required": required,
                    "covered": covered,
                    "gap": gap,
                }

        headcount_gap = max(0, shift.target_headcount - len(assigned))
        rows.append(
            {
                "shift_id": shift.id,
                "date": shift.day.isoformat(),
                "type": shift.shift_type,
                "label": shift.label,
                "start": format_datetime(shift.start),
                "end": format_datetime(shift.end),
                "required_people": shift.target_headcount,
                "assigned_count": len(assigned),
                "headcount_gap": headcount_gap,
                "skills": skill_rows,
                "level_coverage": level_rows,
                "total_skill_gap": total_skill_gap,
                "total_level_gap": total_level_gap,
                "meets_all_skills": total_skill_gap == 0,
                "replanned": shift.id in replanned_shift_ids,
            }
        )
    return rows


def schedule_table(
    problem: Problem,
    assignments: Assignments,
    replanned_shift_ids: Optional[set[str]] = None,
) -> list[dict[str, object]]:
    replanned_shift_ids = replanned_shift_ids or set()
    rows: list[dict[str, object]] = []
    for shift in problem.shifts:
        staff_rows = []
        for position, staff_id in enumerate(assignments.get(shift.id, []), start=1):
            staff = problem.staff[staff_id]
            role = "一级值班" if position == 1 else "二级值班" if position == 2 else "增援"
            matched = sorted(staff.skills.intersection(shift.required_skills))
            staff_rows.append(
                {
                    "position": position,
                    "duty_role": role,
                    "staff_id": staff.id,
                    "name": staff.name,
                    "level": staff.level,
                    "skills": sorted(staff.skills),
                    "matched_required_skills": matched,
                }
            )
        rows.append(
            {
                "shift_id": shift.id,
                "date": shift.day.isoformat(),
                "type": shift.shift_type,
                "label": shift.label,
                "start": format_datetime(shift.start),
                "end": format_datetime(shift.end),
                "is_night": shift.is_night,
                "required_people": shift.target_headcount,
                "required_skills": sorted(shift.required_skills.items()),
                "required_levels": sorted(shift.required_levels.items()),
                "assigned": staff_rows,
                "assigned_count": len(staff_rows),
                "replanned": shift.id in replanned_shift_ids,
            }
        )
    return rows


def escalation_contacts(
    problem: Problem, assignments: Assignments
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for shift in problem.shifts:
        assigned = assignments.get(shift.id, [])
        scored = []
        for staff_id in assigned:
            staff = problem.staff[staff_id]
            matched = sorted(staff.skills.intersection(shift.required_skills))
            score = len(matched)
            scored.append(
                (
                    -score,
                    -len(staff.skills),
                    staff_id,
                    staff,
                    matched,
                )
            )
        scored.sort()
        contacts = []
        for rank, (negative_score, _, staff_id, staff, matched) in enumerate(
            scored[:2], start=1
        ):
            maximum = max(1, len(shift.required_skills))
            contacts.append(
                {
                    "rank": rank,
                    "staff_id": staff_id,
                    "name": staff.name,
                    "match_score": -negative_score,
                    "max_match_score": maximum,
                    "match_ratio": round((-negative_score) / maximum, 4),
                    "matched_skills": matched,
                }
            )
        rows.append(
            {
                "shift_id": shift.id,
                "date": shift.day.isoformat(),
                "type": shift.shift_type,
                "contacts": contacts,
                "contact_slots_filled": len(contacts),
            }
        )
    return rows


def _longest_night_streak(night_shifts: list[Shift]) -> int:
    if not night_shifts:
        return 0
    ordered = sorted(set(shift.day for shift in night_shifts))
    longest = 1
    current = 1
    for previous, current_day in zip(ordered, ordered[1:]):
        if (current_day - previous).days == 1:
            current += 1
            longest = max(longest, current)
        else:
            current = 1
    return longest


def _night_streak_groups(night_shifts: list[Shift]) -> list[list[Shift]]:
    ordered = sorted(night_shifts, key=lambda item: (item.day, item.start, item.id))
    groups: list[list[Shift]] = []
    for shift in ordered:
        if (
            groups
            and (shift.day - groups[-1][-1].day).days == 1
        ):
            groups[-1].append(shift)
        else:
            groups.append([shift])
    return groups


def fatigue_analysis(
    problem: Problem, assignments: Assignments
) -> dict[str, object]:
    warnings: list[dict[str, object]] = []
    statuses: list[dict[str, object]] = []
    for staff_id, staff in problem.staff.items():
        shifts = _staff_shifts(problem, assignments, staff_id)
        minimum_rest: Optional[int] = None
        rest_pairs: list[tuple[Shift, Shift, int]] = []
        for previous, current in zip(shifts, shifts[1:]):
            rest = _minutes_between(previous.end, current.start)
            rest_pairs.append((previous, current, rest))
            minimum_rest = rest if minimum_rest is None else min(minimum_rest, rest)

        for previous, current, rest in rest_pairs:
            required = problem.config.min_rest_minutes
            if rest < required:
                warnings.append(
                    {
                        "staff_id": staff_id,
                        "staff_name": staff.name,
                        "type": "rest_interval",
                        "type_label": "休息间隔不足",
                        "shift_ids": [previous.id, current.id],
                        "shift_labels": [previous.label, current.label],
                        "actual_rest_minutes": rest,
                        "required_rest_minutes": required,
                        "remaining_interval_minutes": rest,
                        "shortfall_minutes": required - rest,
                    }
                )

        night_shifts = [shift for shift in shifts if shift.is_night]
        longest_nights = _longest_night_streak(night_shifts)
        maximum_nights = problem.max_nights_for(staff_id)
        for group in _night_streak_groups(night_shifts):
            if len(group) <= maximum_nights:
                continue
            group_ids = [shift.id for shift in group]
            preceding_rest = None
            following_rest = None
            first_index = shifts.index(group[0])
            last_index = shifts.index(group[-1])
            if first_index > 0:
                preceding_rest = _minutes_between(
                    shifts[first_index - 1].end, group[0].start
                )
            if last_index + 1 < len(shifts):
                following_rest = _minutes_between(
                    group[-1].end, shifts[last_index + 1].start
                )
            remaining_interval = None
            if preceding_rest is not None and following_rest is not None:
                remaining_interval = min(preceding_rest, following_rest)
            elif preceding_rest is not None:
                remaining_interval = preceding_rest
            elif following_rest is not None:
                remaining_interval = following_rest
            warnings.append(
                {
                    "staff_id": staff_id,
                    "staff_name": staff.name,
                    "type": "night_streak",
                    "type_label": "连续夜班超限",
                    "shift_ids": group_ids,
                    "shift_labels": [shift.label for shift in group],
                    "night_streak_length": len(group),
                    "max_consecutive_nights": maximum_nights,
                    "excess_nights": len(group) - maximum_nights,
                    "remaining_allowed_nights": max(0, maximum_nights - len(group)),
                    "remaining_interval_minutes": remaining_interval,
                }
            )

        statuses.append(
            {
                "staff_id": staff_id,
                "name": staff.name,
                "shift_count": len(shifts),
                "minimum_rest_minutes": minimum_rest,
                "required_rest_minutes": problem.config.min_rest_minutes,
                "longest_night_streak": longest_nights,
                "max_consecutive_nights": maximum_nights,
                "compliant": not any(
                    warning["staff_id"] == staff_id for warning in warnings
                ),
            }
        )

    return {
        "compliant": not warnings,
        "warning_count": len(warnings),
        "violations": warnings,
        "staff_status": statuses,
    }


def load_distribution(
    problem: Problem,
    assignments: Assignments,
    trace: Optional[SearchTrace] = None,
) -> dict[str, object]:
    scheduler = Scheduler(problem)
    counts = scheduler._load_counts(assignments)
    values = list(counts.values())
    count = len(values)
    total = sum(values)
    mean = Fraction(total, count) if count else Fraction(0, 1)
    variance = scheduler.load_variance(assignments)
    variance_float = float(variance)
    standard_deviation = math.sqrt(variance_float)
    staff_rows = []
    max_load = max(values, default=0)
    min_load = min(values, default=0)
    for staff_id, load in sorted(
        counts.items(), key=lambda item: (-item[1], item[0])
    ):
        staff = problem.staff[staff_id]
        deviation = Fraction(load, 1) - mean
        if load == max_load and max_load != min_load:
            reason = "当前负载最高"
        elif load == min_load and max_load != min_load:
            reason = "当前负载最低"
        elif load > mean:
            reason = "高于均值"
        elif load < mean:
            reason = "低于均值"
        else:
            reason = "处于均值"
        staff_rows.append(
            {
                "staff_id": staff_id,
                "name": staff.name,
                "shift_count": load,
                "deviation_from_mean": round(float(deviation), 4),
                "load_reason": reason,
            }
        )

    if trace is not None and trace.initial_objective is not None:
        initial = trace.initial_objective
        if initial.skill_gap == trace.final_objective.skill_gap:
            balance_text = (
                "技能覆盖缺口未变化，局部搜索以全体人员班次负载方差的字典序"
                "第二目标继续交换，优先选择方差更低的方案。"
            )
        else:
            balance_text = (
                "局部搜索首先降低技能覆盖缺口；在缺口相同的候选方案中，"
                "再以全体人员班次负载方差作为均衡目标。"
            )
    else:
        balance_text = (
            "求解按字典序最小化技能覆盖缺口，随后在同等缺口下最小化"
            "全体人员班次负载方差。"
        )
    return {
        "basis": "all_roster_staff",
        "basis_label": "全体值班人员（含本周未排班人员）",
        "mean": round(float(mean), 4),
        "variance": round(variance_float, 4),
        "variance_fraction": f"{variance.numerator}/{variance.denominator}",
        "standard_deviation": round(standard_deviation, 4),
        "min_shift_count": min_load,
        "max_shift_count": max_load,
        "spread": max_load - min_load,
        "staff": staff_rows,
        "reason": balance_text,
    }


def coverage_summary(coverage_rows: list[dict[str, object]]) -> dict[str, object]:
    per_skill: dict[str, dict[str, int]] = {}
    shifts_with_gap = []
    for row in coverage_rows:
        if row["total_skill_gap"]:
            shifts_with_gap.append(
                {
                    "shift_id": row["shift_id"],
                    "type": row["type"],
                    "total_skill_gap": row["total_skill_gap"],
                }
            )
        for skill, values in row["skills"].items():
            aggregate = per_skill.setdefault(
                skill, {"required": 0, "covered": 0, "gap": 0}
            )
            aggregate["required"] += values["required"]
            aggregate["covered"] += values["covered"]
            aggregate["gap"] += values["gap"]
    return {
        "total_skill_gap": sum(
            row["total_skill_gap"] for row in coverage_rows
        ),
        "headcount_gap": sum(row["headcount_gap"] for row in coverage_rows),
        "shifts_with_skill_gap": len(shifts_with_gap),
        "gap_shifts": shifts_with_gap,
        "per_skill": per_skill,
        "all_skills_covered": all(row["meets_all_skills"] for row in coverage_rows),
    }


def build_result(
    problem: Problem,
    assignments: Assignments,
    objective: Objective,
    trace: SearchTrace,
    mode: str,
    replanned_shift_ids: Optional[set[str]] = None,
) -> dict[str, object]:
    replanned_shift_ids = replanned_shift_ids or set()
    coverage_rows = coverage_table(problem, assignments, replanned_shift_ids)
    fatigue = fatigue_analysis(problem, assignments)
    result: dict[str, object] = {
        "schema_version": "1.0",
        "mode": mode,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "objective": objective.to_dict(),
        "coverage_summary": coverage_summary(coverage_rows),
        "schedule": schedule_table(problem, assignments, replanned_shift_ids),
        "coverage_check": coverage_rows,
        "load_distribution": load_distribution(problem, assignments, trace),
        "fatigue": fatigue,
        "escalation_contacts": escalation_contacts(problem, assignments),
        "hard_constraint_check": {
            "schedule_valid": Scheduler(problem).is_valid(assignments),
            "no_fatigue_violation": fatigue["compliant"],
        },
        "solver": {
            "method": "greedy+local_search",
            "local_search_iterations": trace.iterations,
            "neighbours_examined": trace.neighbours_examined,
            "initial_objective": (
                trace.initial_objective.to_dict()
                if trace.initial_objective is not None
                else None
            ),
            "final_objective": (
                trace.final_objective.to_dict()
                if trace.final_objective is not None
                else None
            ),
            "lexicographic_order": [
                "total_coverage_gap",
                "load_variance",
            ],
        },
    }
    return result
