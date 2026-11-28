"""Dependency-constrained forward/backward pipeline scheduling."""

from __future__ import annotations

from typing import Any

from .errors import EXIT_INVALID, PipelineError
from .memory import stage_duration_units
from .model import validate_plan


def _task_id(direction: str, stage_index: int, micro_batch: int) -> str:
    prefix = "F" if direction == "forward" else "B"
    return f"{prefix}-S{stage_index:02d}-M{micro_batch:03d}"


def _build_tasks(
    project: dict[str, Any], plan: dict[str, Any], microbatch_count: int
) -> list[dict[str, Any]]:
    stage_count = plan["stage_count"]
    durations = [
        stage_duration_units(project, plan, stage_index)
        for stage_index in range(stage_count)
    ]
    tasks: list[dict[str, Any]] = []
    for micro_batch in range(microbatch_count):
        for stage_index in range(stage_count):
            task = {
                "task_id": _task_id("forward", stage_index, micro_batch),
                "direction": "forward",
                "stage_id": f"stage-{stage_index}",
                "stage_index": stage_index,
                "node_id": plan["node_ids"][stage_index],
                "micro_batch_index": micro_batch,
                "duration_units": durations[stage_index],
                "depends_on": [],
            }
            if stage_index > 0:
                task["depends_on"].append(
                    _task_id("forward", stage_index - 1, micro_batch)
                )
            if micro_batch > 0:
                task["depends_on"].append(
                    _task_id("forward", stage_index, micro_batch - 1)
                )
            tasks.append(task)
    for micro_batch in range(microbatch_count):
        for stage_index in reversed(range(stage_count)):
            task = {
                "task_id": _task_id("backward", stage_index, micro_batch),
                "direction": "backward",
                "stage_id": f"stage-{stage_index}",
                "stage_index": stage_index,
                "node_id": plan["node_ids"][stage_index],
                "micro_batch_index": micro_batch,
                "duration_units": durations[stage_index],
                "depends_on": [_task_id("forward", stage_index, micro_batch)],
            }
            if stage_index < stage_count - 1:
                task["depends_on"].append(
                    _task_id("backward", stage_index + 1, micro_batch)
                )
            if micro_batch > 0:
                task["depends_on"].append(
                    _task_id("backward", stage_index, micro_batch - 1)
                )
            else:
                # A stage drains all of its forward work before starting backward.
                task["depends_on"].append(
                    _task_id("forward", stage_index, microbatch_count - 1)
                )
            tasks.append(task)
    return tasks


def _schedule_tasks(tasks: list[dict[str, Any]], stage_count: int) -> dict[str, Any]:
    by_stage: list[list[dict[str, Any]]] = [[] for _ in range(stage_count)]
    task_map: dict[str, dict[str, Any]] = {}
    for task in tasks:
        if task["task_id"] in task_map:
            raise PipelineError(
                "INTERNAL_TASK_ID",
                f"Duplicate task id: {task['task_id']}",
                EXIT_INVALID,
            )
        task_map[task["task_id"]] = task
        by_stage[task["stage_index"]].append(task)

    for stage_tasks in by_stage:
        stage_tasks.sort(
            key=lambda task: (
                0 if task["direction"] == "forward" else 1,
                task["micro_batch_index"],
            )
        )

    completed: dict[str, dict[str, Any]] = {}
    busy_until = [0] * stage_count
    current_time = 0
    total_tasks = len(tasks)

    while len(completed) < total_tasks:
        for stage_index in range(stage_count):
            if busy_until[stage_index] > current_time:
                continue
            ready: list[dict[str, Any]] = []
            for task in by_stage[stage_index]:
                if task["task_id"] in completed:
                    continue
                dependencies = task["depends_on"]
                if all(
                    dependency in completed
                    and completed[dependency]["end_unit"] <= current_time
                    for dependency in dependencies
                ):
                    ready.append(task)
            if not ready:
                continue
            task = ready[0]
            start = current_time
            end = start + task["duration_units"]
            scheduled = {
                "task_id": task["task_id"],
                "direction": task["direction"],
                "stage_id": task["stage_id"],
                "stage_index": task["stage_index"],
                "node_id": task["node_id"],
                "micro_batch_index": task["micro_batch_index"],
                "duration_units": task["duration_units"],
                "start_unit": start,
                "end_unit": end,
                "depends_on": list(task["depends_on"]),
            }
            completed[task["task_id"]] = scheduled
            busy_until[stage_index] = end

        if len(completed) >= total_tasks:
            break
        future_ends = [end for end in busy_until if end > current_time]
        if not future_ends:
            unscheduled = [
                task["task_id"] for task in tasks if task["task_id"] not in completed
            ]
            raise PipelineError(
                "SCHEDULE_DEADLOCK",
                "The dependency graph could not be scheduled.",
                EXIT_INVALID,
                {"unscheduled_task_ids": unscheduled[:20]},
            )
        current_time = min(future_ends)

    scheduled_tasks = sorted(
        completed.values(),
        key=lambda task: (
            task["start_unit"],
            task["stage_index"],
            0 if task["direction"] == "forward" else 1,
            task["micro_batch_index"],
        ),
    )
    total_duration = max((task["end_unit"] for task in scheduled_tasks), default=0)
    return {
        "tasks": scheduled_tasks,
        "total_duration_units": total_duration,
        "scheduled_task_count": len(scheduled_tasks),
    }


def verify_schedule(schedule: dict[str, Any]) -> dict[str, Any]:
    """Re-check all dependency, duration, and stage-exclusivity constraints."""

    tasks = schedule["tasks"]
    by_id = {task["task_id"]: task for task in tasks}
    errors: list[dict[str, Any]] = []
    for task in tasks:
        if task["end_unit"] - task["start_unit"] != task["duration_units"]:
            errors.append(
                {
                    "code": "TASK_DURATION",
                    "task_id": task["task_id"],
                    "message": "end_unit - start_unit must equal duration_units.",
                }
            )
        if task["start_unit"] < 0:
            errors.append(
                {
                    "code": "TASK_START",
                    "task_id": task["task_id"],
                    "message": "start_unit must be non-negative.",
                }
            )
        for dependency_id in task["depends_on"]:
            dependency = by_id.get(dependency_id)
            if dependency is None:
                errors.append(
                    {
                        "code": "TASK_DEPENDENCY_MISSING",
                        "task_id": task["task_id"],
                        "dependency": dependency_id,
                        "message": "A declared dependency is missing.",
                    }
                )
            elif dependency["end_unit"] > task["start_unit"]:
                errors.append(
                    {
                        "code": "TASK_DEPENDENCY_ORDER",
                        "task_id": task["task_id"],
                        "dependency": dependency_id,
                        "message": "A task starts before its dependency ends.",
                    }
                )

    stage_groups: dict[int, list[dict[str, Any]]] = {}
    for task in tasks:
        stage_groups.setdefault(task["stage_index"], []).append(task)
    for stage_index, stage_tasks in stage_groups.items():
        ordered = sorted(stage_tasks, key=lambda task: (task["start_unit"], task["end_unit"]))
        for previous, current in zip(ordered, ordered[1:]):
            if current["start_unit"] < previous["end_unit"]:
                errors.append(
                    {
                        "code": "STAGE_OVERLAP",
                        "stage_index": stage_index,
                        "first_task": previous["task_id"],
                        "second_task": current["task_id"],
                        "message": "Only one task may execute on a stage at a time.",
                    }
                )
    return {"ok": not errors, "errors": errors}


def build_schedule(
    project: dict[str, Any],
    plan: dict[str, Any],
    microbatch_count: int,
) -> dict[str, Any]:
    """Build an integer-unit pipeline timeline for every micro-batch and stage."""

    plan_issues = validate_plan(project, plan)
    if plan_issues:
        raise PipelineError(
            "INVALID_PLAN",
            "Cannot schedule an invalid stage plan.",
            EXIT_INVALID,
            {"plan_id": plan.get("id"), "issues": plan_issues},
        )
    if (
        not isinstance(microbatch_count, int)
        or isinstance(microbatch_count, bool)
        or microbatch_count <= 0
    ):
        raise PipelineError(
            "INVALID_MICRO_BATCH_COUNT",
            "micro_batch_count must be a positive integer.",
            EXIT_INVALID,
            {"micro_batch_count": microbatch_count},
        )

    durations = [
        stage_duration_units(project, plan, stage_index)
        for stage_index in range(plan["stage_count"])
    ]
    tasks = _build_tasks(project, plan, microbatch_count)
    scheduled = _schedule_tasks(tasks, plan["stage_count"])
    stage_durations = [
        {
            "stage_id": f"stage-{stage_index}",
            "stage_index": stage_index,
            "node_id": plan["node_ids"][stage_index],
            "compute_units": sum(
                layer["compute_units"]
                for layer in project["layers"][
                    plan["layer_ranges"][stage_index][0] : plan["layer_ranges"][stage_index][1] + 1
                ]
            ),
            "compute_weight": next(
                node["compute_weight"]
                for node in project["nodes"]
                if node["id"] == plan["node_ids"][stage_index]
            ),
            "duration_units": durations[stage_index],
        }
        for stage_index in range(plan["stage_count"])
    ]
    result = {
        "plan_id": plan["id"],
        "micro_batch_count": microbatch_count,
        "stage_count": plan["stage_count"],
        "duration_formula": (
            "duration_units = max(1, ceil(sum(layer compute_units) / node compute_weight))"
        ),
        "stage_durations": stage_durations,
        **scheduled,
    }
    result["verification"] = verify_schedule(result)
    return result
