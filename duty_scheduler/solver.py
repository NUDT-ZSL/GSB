from __future__ import annotations

import itertools
from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Optional

from .models import Problem, Shift


Assignments = dict[str, list[str]]


@dataclass(frozen=True)
class Objective:
    skill_gap: int
    headcount_gap: int
    load_variance: Fraction
    total_assignments: int

    def rank(self) -> tuple[int, Fraction]:
        return (self.skill_gap, self.load_variance)

    def to_dict(self) -> dict[str, object]:
        return {
            "total_coverage_gap": self.skill_gap,
            "headcount_gap": self.headcount_gap,
            "total_assignments": self.total_assignments,
            "load_variance": float(self.load_variance),
            "load_variance_fraction": (
                f"{self.load_variance.numerator}/{self.load_variance.denominator}"
            ),
        }


@dataclass
class SearchTrace:
    iterations: int = 0
    initial_objective: Optional[Objective] = None
    final_objective: Optional[Objective] = None
    neighbours_examined: int = 0


@dataclass
class BruteForceResult:
    assignments: Assignments
    objective: Objective
    states_explored: int


class SolverLimitError(RuntimeError):
    pass


def _consecutive_night_violation(night_days: list, maximum: int) -> int:
    if not night_days:
        return 0
    longest = 1
    current = 1
    ordered = sorted(set(night_days))
    for previous, current_day in zip(ordered, ordered[1:]):
        if (current_day - previous).days == 1:
            current += 1
            longest = max(longest, current)
        else:
            current = 1
    return max(0, longest - maximum)


class Scheduler:
    def __init__(self, problem: Problem):
        self.problem = problem
        self.shifts_by_id = problem.shift_map()
        self._validate_problem()

    def _validate_problem(self) -> None:
        if not self.problem.shifts:
            raise ValueError("没有可排班班次")
        if not self.problem.staff:
            raise ValueError("没有值班人员")
        for shift in self.problem.shifts:
            if shift.target_headcount < 1:
                raise ValueError(f"班次 {shift.id} 的目标人数无效")

    def empty_assignments(self) -> Assignments:
        return {shift.id: [] for shift in self.problem.shifts}

    def normalize_assignments(self, raw: dict[str, Iterable[str]]) -> Assignments:
        assignments = self.empty_assignments()
        for shift_id, staff_ids in raw.items():
            if shift_id not in assignments:
                continue
            assignments[shift_id] = list(dict.fromkeys(str(item) for item in staff_ids))
        return assignments

    def _other_assignments(
        self, staff_id: str, assignments: Assignments, exclude_shift: str
    ) -> list[Shift]:
        result = []
        for shift_id, staff_ids in assignments.items():
            if shift_id == exclude_shift or staff_id not in staff_ids:
                continue
            result.append(self.shifts_by_id[shift_id])
        result.sort(key=lambda item: (item.start, item.id))
        return result

    def _level_ok_after_change(
        self,
        shift: Shift,
        current_staff: Iterable[str],
        candidate: Optional[str] = None,
        replacing: Optional[str] = None,
    ) -> bool:
        if not shift.required_levels:
            return True
        staff_ids = list(current_staff)
        if replacing is not None and replacing in staff_ids:
            staff_ids.remove(replacing)
        if candidate is not None and candidate not in staff_ids:
            staff_ids.append(candidate)
        counts: dict[str, int] = {}
        for staff_id in staff_ids:
            level = self.problem.staff[staff_id].level
            if level is not None:
                counts[level] = counts.get(level, 0) + 1
        for level, required in shift.required_levels.items():
            if counts.get(level, 0) > required:
                return False
        generic_slots = max(0, shift.target_headcount - sum(shift.required_levels.values()))
        generic_used = 0
        for staff_id in staff_ids:
            level = self.problem.staff[staff_id].level
            if level is None or level not in shift.required_levels:
                generic_used += 1
        return generic_used <= generic_slots

    def _can_place(
        self,
        staff_id: str,
        shift: Shift,
        assignments: Assignments,
        replacing: Optional[str] = None,
    ) -> bool:
        if staff_id not in self.problem.staff:
            return False
        if staff_id in assignments.get(shift.id, []) and replacing != staff_id:
            return False
        if not self.problem.staff_is_available(staff_id, shift.start):
            return False

        others = self._other_assignments(staff_id, assignments, shift.id)
        for other in others:
            if other.day == shift.day:
                return False

        intervals = [(other.start, other.end) for other in others]
        intervals.append((shift.start, shift.end))
        intervals.sort(key=lambda item: item[0])
        for previous, current in zip(intervals, intervals[1:]):
            rest_minutes = (current[0] - previous[1]).total_seconds() / 60
            if rest_minutes < self.problem.config.min_rest_minutes:
                return False

        night_days = [other.day for other in others if other.is_night]
        if shift.is_night:
            night_days.append(shift.day)
        violation = _consecutive_night_violation(
            night_days, self.problem.max_nights_for(staff_id)
        )
        if violation:
            return False

        current_staff = assignments.get(shift.id, [])
        return self._level_ok_after_change(
            shift,
            current_staff,
            candidate=staff_id,
            replacing=replacing,
        )

    def is_valid(self, assignments: Assignments) -> bool:
        for shift_id, staff_ids in assignments.items():
            shift = self.shifts_by_id.get(shift_id)
            if shift is None:
                return False
            if len(staff_ids) > shift.target_headcount:
                return False
            if len(set(staff_ids)) != len(staff_ids):
                return False
            if not self._level_ok_after_change(shift, staff_ids):
                return False
            for staff_id in staff_ids:
                if staff_id not in self.problem.staff:
                    return False
                if not self.problem.staff_is_available(staff_id, shift.start):
                    return False

        day_slots: dict[tuple[str, object], int] = {}
        for shift_id, staff_ids in assignments.items():
            shift = self.shifts_by_id[shift_id]
            for staff_id in staff_ids:
                key = (staff_id, shift.day)
                day_slots[key] = day_slots.get(key, 0) + 1
                if day_slots[key] > 1:
                    return False

        for staff_id in self.problem.staff:
            staff_shifts = [
                self.shifts_by_id[shift_id]
                for shift_id, staff_ids in assignments.items()
                if staff_id in staff_ids
            ]
            staff_shifts.sort(key=lambda item: (item.start, item.id))
            for previous, current in zip(staff_shifts, staff_shifts[1:]):
                rest_minutes = (current.start - previous.end).total_seconds() / 60
                if rest_minutes < self.problem.config.min_rest_minutes:
                    return False
            night_days = [shift.day for shift in staff_shifts if shift.is_night]
            if _consecutive_night_violation(
                night_days, self.problem.max_nights_for(staff_id)
            ):
                return False
        return True

    def shift_skill_gap(self, shift: Shift, staff_ids: list[str]) -> int:
        covered: dict[str, set[str]] = {}
        for staff_id in staff_ids:
            staff = self.problem.staff.get(staff_id)
            if staff is None:
                continue
            for skill in staff.skills:
                covered.setdefault(skill, set()).add(staff_id)
        gap = 0
        for skill, required in shift.required_skills.items():
            gap += max(0, required - len(covered.get(skill, set())))
        return gap

    def _load_counts(self, assignments: Assignments) -> dict[str, int]:
        counts = {staff_id: 0 for staff_id in self.problem.staff}
        for staff_ids in assignments.values():
            for staff_id in staff_ids:
                if staff_id in counts:
                    counts[staff_id] += 1
        return counts

    def load_variance(self, assignments: Assignments) -> Fraction:
        count = len(self.problem.staff)
        if count == 0:
            return Fraction(0, 1)
        loads = list(self._load_counts(assignments).values())
        total = sum(loads)
        mean = Fraction(total, count)
        variance = sum((Fraction(item) - mean) ** 2 for item in loads) / count
        return variance

    def objective(self, assignments: Assignments) -> Objective:
        gap = 0
        headcount_gap = 0
        total_assignments = 0
        for shift_id, staff_ids in assignments.items():
            shift = self.shifts_by_id[shift_id]
            gap += self.shift_skill_gap(shift, staff_ids)
            headcount_gap += max(0, shift.target_headcount - len(staff_ids))
            total_assignments += len(staff_ids)
        return Objective(
            skill_gap=gap,
            headcount_gap=headcount_gap,
            load_variance=self.load_variance(assignments),
            total_assignments=total_assignments,
        )

    def _eligible_available_count(
        self, shift: Shift, assignments: Assignments
    ) -> int:
        return sum(
            1
            for staff_id in self.problem.staff
            if self._can_place(staff_id, shift, assignments)
        )

    def greedy_fill(
        self, assignments: Assignments, shift_ids: Optional[Iterable[str]] = None
    ) -> Assignments:
        target_ids = list(shift_ids) if shift_ids is not None else list(self.shifts_by_id)
        target_ids.sort(
            key=lambda shift_id: (
                self._eligible_available_count(
                    self.shifts_by_id[shift_id], assignments
                )
                - self.shifts_by_id[shift_id].target_headcount,
                -self.shifts_by_id[shift_id].target_headcount,
                self.shifts_by_id[shift_id].start,
                shift_id,
            )
        )
        for shift_id in target_ids:
            shift = self.shifts_by_id[shift_id]
            while len(assignments[shift_id]) < shift.target_headcount:
                candidates = []
                current_gap = self.shift_skill_gap(shift, assignments[shift_id])
                current_loads = self._load_counts(assignments)
                for staff_id in self.problem.staff:
                    if not self._can_place(staff_id, shift, assignments):
                        continue
                    after_gap = self.shift_skill_gap(
                        shift, assignments[shift_id] + [staff_id]
                    )
                    reduction = current_gap - after_gap
                    matched = sum(
                        1
                        for skill in shift.required_skills
                        if skill in self.problem.staff[staff_id].skills
                    )
                    candidates.append(
                        (
                            -reduction,
                            -matched,
                            current_loads.get(staff_id, 0),
                            staff_id,
                        )
                    )
                if not candidates:
                    break
                candidates.sort()
                assignments[shift_id].append(candidates[0][3])
        return assignments

    def _copy_assignments(self, assignments: Assignments) -> Assignments:
        return {shift_id: list(staff_ids) for shift_id, staff_ids in assignments.items()}

    def _better_candidate(
        self,
        candidate: Assignments,
        current_objective: Objective,
        best: Optional[Assignments],
        best_objective: Optional[Objective],
    ) -> tuple[Optional[Assignments], Optional[Objective], bool]:
        if not self.is_valid(candidate):
            return best, best_objective, False
        candidate_objective = self.objective(candidate)
        if candidate_objective.rank() < current_objective.rank():
            if best_objective is None or candidate_objective.rank() < best_objective.rank():
                return candidate, candidate_objective, True
        return best, best_objective, False

    def local_search(
        self,
        assignments: Assignments,
        shift_ids: Optional[Iterable[str]] = None,
        max_iterations: int = 500,
    ) -> tuple[Assignments, SearchTrace]:
        trace = SearchTrace()
        mutable_ids = list(shift_ids) if shift_ids is not None else list(self.shifts_by_id)
        current = self._copy_assignments(assignments)
        current_objective = self.objective(current)
        trace.initial_objective = current_objective
        trace.final_objective = current_objective

        for iteration in range(max_iterations):
            best_assignments: Optional[Assignments] = None
            best_objective: Optional[Objective] = None
            found = False

            for shift_id in mutable_ids:
                shift = self.shifts_by_id[shift_id]
                assigned = current[shift_id]
                for position, old_staff in enumerate(assigned):
                    for staff_id in self.problem.staff:
                        if staff_id in assigned:
                            continue
                        candidate = self._copy_assignments(current)
                        candidate[shift_id][position] = staff_id
                        trace.neighbours_examined += 1
                        best_assignments, best_objective, improved = self._better_candidate(
                            candidate,
                            current_objective,
                            best_assignments,
                            best_objective,
                        )
                        found = found or improved

                if len(assigned) < shift.target_headcount:
                    for staff_id in self.problem.staff:
                        if staff_id in assigned:
                            continue
                        candidate = self._copy_assignments(current)
                        candidate[shift_id].append(staff_id)
                        trace.neighbours_examined += 1
                        best_assignments, best_objective, improved = self._better_candidate(
                            candidate,
                            current_objective,
                            best_assignments,
                            best_objective,
                        )
                        found = found or improved

            mutable_shifts = [self.shifts_by_id[shift_id] for shift_id in mutable_ids]
            for left_index, left in enumerate(mutable_shifts):
                for right in mutable_shifts[left_index + 1 :]:
                    left_staff = current[left.id]
                    right_staff = current[right.id]
                    if not left_staff or not right_staff:
                        continue
                    for left_position, left_person in enumerate(left_staff):
                        for right_position, right_person in enumerate(right_staff):
                            if left_person == right_person:
                                continue
                            candidate = self._copy_assignments(current)
                            candidate[left.id][left_position] = right_person
                            candidate[right.id][right_position] = left_person
                            trace.neighbours_examined += 1
                            best_assignments, best_objective, improved = self._better_candidate(
                                candidate,
                                current_objective,
                                best_assignments,
                                best_objective,
                            )
                            found = found or improved

            if not found or best_assignments is None or best_objective is None:
                break
            current = best_assignments
            current_objective = best_objective
            trace.iterations = iteration + 1

        trace.final_objective = current_objective
        return current, trace

    def solve(
        self,
        initial_assignments: Optional[Assignments] = None,
        shift_ids: Optional[Iterable[str]] = None,
        max_local_iterations: int = 500,
    ) -> tuple[Assignments, SearchTrace]:
        if initial_assignments is None:
            assignments = self.empty_assignments()
            scope = None
        else:
            assignments = self.normalize_assignments(initial_assignments)
            scope = list(shift_ids) if shift_ids is not None else list(assignments)
            for shift_id in scope:
                assignments[shift_id] = []
        assignments = self.greedy_fill(assignments, scope)
        assignments, trace = self.local_search(
            assignments, scope, max_iterations=max_local_iterations
        )
        return assignments, trace


def brute_force_solve(
    problem: Problem, max_states: int = 2_000_000
) -> BruteForceResult:
    scheduler = Scheduler(problem)
    shifts = sorted(problem.shifts, key=lambda item: (item.start, item.id))
    options_by_shift: list[list[tuple[str, ...]]] = []
    for shift in shifts:
        available = [
            staff_id
            for staff_id in problem.staff
            if problem.staff_is_available(staff_id, shift.start)
        ]
        options = [()]
        for size in range(1, shift.target_headcount + 1):
            options.extend(itertools.combinations(available, size))
        options_by_shift.append(options)

    best_objective: Optional[Objective] = None
    best_assignments: Optional[Assignments] = None
    states = 0

    def recurse(index: int, current: Assignments) -> None:
        nonlocal best_objective, best_assignments, states
        states += 1
        if states > max_states:
            raise SolverLimitError(
                f"穷举状态数超过上限 {max_states}，请缩小案例或提高 --max-states"
            )
        if index == len(shifts):
            if not scheduler.is_valid(current):
                return
            objective = scheduler.objective(current)
            if best_objective is None or objective.rank() < best_objective.rank():
                best_objective = objective
                best_assignments = scheduler._copy_assignments(current)
            return

        shift = shifts[index]
        for option in options_by_shift[index]:
            current[shift.id] = list(option)
            partial = {
                key: value
                for key, value in current.items()
                if key in {item.id for item in shifts[: index + 1]}
            }
            if scheduler.is_valid(partial):
                recurse(index + 1, current)

    recurse(0, scheduler.empty_assignments())
    if best_assignments is None or best_objective is None:
        raise SolverLimitError("穷举未找到可行排班")
    return BruteForceResult(best_assignments, best_objective, states)
