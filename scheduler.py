#!/usr/bin/env python3
"""Deterministic staged scheduler for partitioned query plans.

The implementation deliberately uses only the Python standard library.  It
parses a physical operator tree, cuts shuffle/stage boundaries, builds task
layout from per-partition statistics, simulates slot-constrained execution,
and compares a fault-injected run with a fault-free baseline.
"""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import os
import statistics
import sys
from dataclasses import dataclass, field
from typing import Any, Iterable


SCHEMA_VERSION = 1
DEFAULT_SPECULATION_THRESHOLD = 1.5
REPARTITION_TYPES = {
    "exchange",
    "hash_repartition",
    "repartition",
    "shuffle",
    "shuffle_exchange",
}


class InputValidationError(Exception):
    """Raised when any input document is structurally invalid."""

    def __init__(self, issues: list[dict[str, Any]]):
        super().__init__("input validation failed")
        self.issues = issues


def issue(path: str, code: str, message: str) -> dict[str, Any]:
    return {"path": path, "code": code, "message": message}


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def as_positive_int(value: Any) -> bool:
    return is_int(value) and value > 0


def ceil_div(value: float, divisor: float) -> int:
    if value <= 0:
        return 1
    return max(1, int(math.ceil(value / divisor)))


def sorted_number_map(values: dict[str, float]) -> dict[str, float]:
    return {key: values[key] for key in sorted(values)}


@dataclass
class Operator:
    id: str
    type: str
    input_partitions: int
    output_partitions: int
    children: list[str]
    index: int


@dataclass
class PlanModel:
    query_id: str
    root: str
    operators: dict[str, Operator]
    child_order: dict[str, list[str]]


@dataclass
class Stage:
    id: str = ""
    operators: list[Operator] = field(default_factory=list)
    dependency_stages: list["Stage"] = field(default_factory=list)
    parent_ids: list[str] = field(default_factory=list)
    boundary_reason: str = ""
    first_operator_id: str = ""
    input_partitions: int = 0
    output_partitions: int = 0
    index: int = 0


@dataclass
class StageGraph:
    stages: list[Stage]
    dependencies: list[dict[str, Any]]
    operator_to_stage: dict[str, str]


@dataclass
class SlotSpec:
    id: str
    capacity: int
    throughput: float
    order: int


@dataclass
class PartitionStat:
    partition: int
    rows: int
    bytes: int


@dataclass
class TaskSpec:
    id: str
    stage_id: str
    partition: int
    split_index: int
    rows: int
    bytes: int


@dataclass
class StageLayout:
    stage: Stage
    stats: list[PartitionStat]
    tasks: list[TaskSpec]
    splits: list[dict[str, Any]]
    parallelism: int
    task_assignment: list[dict[str, Any]]
    estimated_slot_by_task: dict[str, str]
    estimated_makespan_ticks: float


@dataclass
class ScheduledEvent:
    index: int
    type: str
    at: float
    stage: str
    task: str
    partition: int
    retryable: bool | None
    category: str
    extra_ticks: float
    threshold: float
    raw: dict[str, Any]


@dataclass
class EventStream:
    events: list[ScheduledEvent]
    speculation_threshold: float


@dataclass
class Attempt:
    number: int
    id: str
    task_id: str
    stage_id: str
    partition: int
    split_index: int
    kind: str
    slot_id: str
    started_at: float
    end_at: float
    planned_end_at: float
    status: str = "running"
    finished_at: float | None = None
    failure_kind: str | None = None
    failure_at: float | None = None
    void_reason: str | None = None
    slow_extension_ticks: float = 0
    sequence: int = 0

    def duration(self) -> float:
        if self.finished_at is None:
            return 0.0
        return max(0.0, self.finished_at - self.started_at)


@dataclass
class TaskRuntime:
    spec: TaskSpec
    status: str = "pending"
    attempts: list[Attempt] = field(default_factory=list)
    winner_attempt_id: str | None = None
    speculation_started: bool = False

    @property
    def id(self) -> str:
        return self.spec.id


@dataclass
class StageRuntime:
    stage: Stage
    tasks: list[TaskRuntime]
    status: str = "pending"
    started_at: float | None = None
    finished_at: float | None = None
    completed_durations: list[float] = field(default_factory=list)


@dataclass
class SimulationResult:
    attempts: list[Attempt]
    event_logs: list[dict[str, Any]]
    failure_logs: list[dict[str, Any]]
    speculations: list[dict[str, Any]]
    slow_observations: list[dict[str, Any]]
    stage_runtimes: dict[str, StageRuntime]
    task_runtimes: dict[str, TaskRuntime]
    slot_specs: list[SlotSpec]
    final_time: float


def _load_json(path: str, label: str, issues: list[dict[str, Any]]) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        issues.append(issue(label, "file_not_found", f"file not found: {path}"))
    except PermissionError:
        issues.append(issue(label, "file_not_readable", f"file is not readable: {path}"))
    except json.JSONDecodeError as exc:
        issues.append(
            issue(
                label,
                "invalid_json",
                f"{path}:{exc.lineno}:{exc.colno}: {exc.msg}",
            )
        )
    except OSError as exc:
        issues.append(issue(label, "file_read_error", f"{path}: {exc}"))
    return None


def load_input_documents(
    plan_path: str,
    stats_path: str,
    slots_path: str,
    events_path: str,
) -> tuple[Any, Any, Any, Any]:
    issues: list[dict[str, Any]] = []
    plan = _load_json(plan_path, "plan", issues)
    stats = _load_json(stats_path, "partition_stats", issues)
    slots = _load_json(slots_path, "slots", issues)
    events = _load_json(events_path, "events", issues)
    if issues:
        raise InputValidationError(issues)
    return plan, stats, slots, events


def validate_plan(plan: Any) -> PlanModel:
    issues: list[dict[str, Any]] = []
    if not isinstance(plan, dict):
        raise InputValidationError(
            [issue("plan", "invalid_type", "plan must be a JSON object")]
        )

    query_id = plan.get("query_id", "query")
    if not isinstance(query_id, str) or not query_id.strip():
        issues.append(
            issue("plan.query_id", "invalid_query_id", "query_id must be a non-empty string")
        )
        query_id = "query"

    operators_raw = plan.get("operators")
    if not isinstance(operators_raw, list) or not operators_raw:
        raise InputValidationError(
            issues
            + [
                issue(
                    "plan.operators",
                    "invalid_operators",
                    "operators must be a non-empty array",
                )
            ]
        )

    operators: dict[str, Operator] = {}
    child_order: dict[str, list[str]] = {}
    positions: dict[str, int] = {}
    for index, raw in enumerate(operators_raw):
        path = f"plan.operators[{index}]"
        if not isinstance(raw, dict):
            issues.append(issue(path, "invalid_operator", "operator must be an object"))
            continue
        op_id = raw.get("id")
        if not isinstance(op_id, str) or not op_id.strip():
            issues.append(
                issue(f"{path}.id", "invalid_operator_id", "operator id must be a non-empty string")
            )
            continue
        path = f"{path} (id={op_id!r})"
        if op_id in operators:
            issues.append(
                issue(
                    f"{path}.id",
                    "duplicate_operator_id",
                    f"duplicate operator id {op_id!r}; first declared at index {positions[op_id]}",
                )
            )
            continue
        op_type = raw.get("type")
        if not isinstance(op_type, str) or not op_type.strip():
            issues.append(
                issue(f"{path}.type", "invalid_operator_type", "type must be a non-empty string")
            )
            op_type = ""
        in_parts = raw.get("input_partitions")
        out_parts = raw.get("output_partitions")
        if not is_int(in_parts) or in_parts < 0:
            issues.append(
                issue(
                    f"{path}.input_partitions",
                    "invalid_partition_count",
                    "input_partitions must be a non-negative integer",
                )
            )
        if not is_int(out_parts) or out_parts <= 0:
            issues.append(
                issue(
                    f"{path}.output_partitions",
                    "invalid_partition_count",
                    "output_partitions must be a positive integer",
                )
            )
        children_raw = raw.get("children")
        if not isinstance(children_raw, list):
            issues.append(
                issue(f"{path}.children", "invalid_children", "children must be an array")
            )
            children_raw = []
        children: list[str] = []
        seen_children: set[str] = set()
        for child_index, child in enumerate(children_raw):
            if not isinstance(child, str) or not child:
                issues.append(
                    issue(
                        f"{path}.children[{child_index}]",
                        "invalid_child_reference",
                        "child reference must be a non-empty string",
                    )
                )
                continue
            if child in seen_children:
                issues.append(
                    issue(
                        f"{path}.children[{child_index}]",
                        "duplicate_child_reference",
                        f"child {child!r} is listed more than once",
                    )
                )
                continue
            seen_children.add(child)
            children.append(child)
        if is_int(in_parts) and is_int(out_parts) and in_parts >= 0 and out_parts > 0:
            operators[op_id] = Operator(
                id=op_id,
                type=op_type,
                input_partitions=in_parts,
                output_partitions=out_parts,
                children=children,
                index=index,
            )
            child_order[op_id] = children
            positions[op_id] = index

    if not operators:
        raise InputValidationError(
            issues
            + [issue("plan.operators", "no_valid_operators", "no valid operators were declared")]
        )

    parent_of: dict[str, str] = {}
    for op in operators.values():
        op_path = f"plan.operators[{op.index}] (id={op.id!r})"
        for child_index, child_id in enumerate(op.children):
            child_path = f"{op_path}.children[{child_index}]"
            child = operators.get(child_id)
            if child is None:
                issues.append(
                    issue(
                        child_path,
                        "unknown_child",
                        f"child operator {child_id!r} does not exist",
                    )
                )
                continue
            if child_id in parent_of:
                issues.append(
                    issue(
                        child_path,
                        "multiple_parents",
                        f"operator {child_id!r} is a child of both "
                        f"{parent_of[child_id]!r} and {op.id!r}; the plan must be a tree",
                    )
                )
            else:
                parent_of[child_id] = op.id
            if child.output_partitions != op.input_partitions:
                issues.append(
                    issue(
                        child_path,
                        "parent_child_partition_mismatch",
                        f"parent {op.id!r} input_partitions={op.input_partitions} does not "
                        f"match child {child_id!r} output_partitions={child.output_partitions}",
                    )
                )

    root = plan.get("root")
    inferred_roots = [
        op.id for op in operators.values() if op.id not in parent_of
    ]
    if root is None:
        if len(inferred_roots) != 1:
            issues.append(
                issue(
                    "plan.root",
                    "invalid_root_count",
                    f"expected exactly one root operator, found {len(inferred_roots)}: "
                    f"{inferred_roots}",
                )
            )
            root = inferred_roots[0] if inferred_roots else None
        else:
            root = inferred_roots[0]
    elif not isinstance(root, str):
        issues.append(issue("plan.root", "invalid_root", "root must be an operator id string"))
        root = None
    elif root not in operators:
        issues.append(
            issue("plan.root", "unknown_root", f"root operator {root!r} does not exist")
        )
        root = None
    elif root in parent_of:
        issues.append(
            issue(
                "plan.root",
                "root_has_parent",
                f"root operator {root!r} is a child of {parent_of[root]!r}",
            )
        )

    if root is not None:
        visiting: set[str] = set()
        visited: set[str] = set()

        def walk(op_id: str, path: str) -> None:
            if op_id in visiting:
                issues.append(
                    issue(path, "cycle", f"cycle detected while visiting operator {op_id!r}")
                )
                return
            if op_id in visited:
                return
            visiting.add(op_id)
            op = operators.get(op_id)
            if op is None:
                return
            for child_index, child_id in enumerate(op.children):
                if child_id in operators:
                    walk(child_id, f"plan.operators[{op.index}] (id={op.id!r}).children[{child_index}]")
            visiting.remove(op_id)
            visited.add(op_id)

        walk(root, "plan.root")
        for op in operators.values():
            if op.id not in visited:
                issues.append(
                    issue(
                        f"plan.operators[{op.index}] (id={op.id!r})",
                        "unreachable_operator",
                        f"operator {op.id!r} is not reachable from root {root!r}",
                    )
                )

    if issues:
        raise InputValidationError(issues)
    assert root is not None
    return PlanModel(
        query_id=query_id,
        root=root,
        operators=operators,
        child_order=child_order,
    )


def _is_repartition(op: Operator) -> bool:
    return op.type.strip().lower() in REPARTITION_TYPES


def _is_boundary(op: Operator) -> bool:
    return op.input_partitions != op.output_partitions or _is_repartition(op)


def _boundary_reason(op: Operator) -> str:
    if op.input_partitions != op.output_partitions:
        return "partition_count_change"
    if _is_repartition(op):
        return "explicit_repartition"
    return ""


def build_stage_graph(plan: PlanModel) -> StageGraph:
    """Build maximal single-input, non-shuffle stage chains.

    A multi-input operator starts a stage barrier even when partition counts are
    unchanged.  This keeps every stage's parent dependency explicit and avoids
    merging two independent input branches into one stage.
    """

    created: list[Stage] = []
    built: dict[str, Stage] = {}

    def visit(op_id: str) -> Stage:
        op = plan.operators[op_id]
        child_stages = [visit(child) for child in plan.child_order[op_id]]
        boundary = _is_boundary(op)
        if len(child_stages) == 1 and not boundary:
            stage = child_stages[0]
            stage.operators.append(op)
            stage.output_partitions = op.output_partitions
            built[op_id] = stage
            return stage

        if not child_stages:
            reason = "source"
        elif len(child_stages) > 1:
            reason = _boundary_reason(op) or "multi_input_barrier"
        elif boundary:
            reason = _boundary_reason(op)
        else:
            reason = "source"
        stage = Stage(
            operators=[op],
            dependency_stages=list(child_stages),
            boundary_reason=reason,
            first_operator_id=op.id,
            input_partitions=op.input_partitions,
            output_partitions=op.output_partitions,
        )
        created.append(stage)
        built[op_id] = stage
        return stage

    visit(plan.root)
    for index, stage in enumerate(created, start=1):
        stage.index = index
        stage.id = f"stage_{index}"

    dependencies: list[dict[str, Any]] = []
    operator_to_stage: dict[str, str] = {}
    for stage in created:
        stage.parent_ids = [
            dep.id
            for dep in sorted(
                stage.dependency_stages, key=lambda item: item.index
            )
        ]
        for op in stage.operators:
            operator_to_stage[op.id] = stage.id
        for parent in stage.dependency_stages:
            dependencies.append(
                {
                    "parent": parent.id,
                    "child": stage.id,
                    "reason": stage.boundary_reason,
                    "parent_output_partitions": parent.output_partitions,
                    "child_input_partitions": stage.input_partitions,
                }
            )
    stage_index = {stage.id: stage.index for stage in created}
    dependencies.sort(
        key=lambda item: (
            stage_index[item["child"]],
            stage_index[item["parent"]],
        )
    )
    return StageGraph(
        stages=created,
        dependencies=dependencies,
        operator_to_stage=operator_to_stage,
    )


def validate_slots(document: Any) -> list[SlotSpec]:
    issues: list[dict[str, Any]] = []
    if isinstance(document, dict):
        raw_slots = document.get("slots")
    elif isinstance(document, list):
        raw_slots = document
    else:
        raw_slots = None
    if not isinstance(raw_slots, list) or not raw_slots:
        raise InputValidationError(
            [
                issue(
                    "slots",
                    "invalid_slots",
                    "slots must be a non-empty array (or an object containing slots)",
                )
            ]
        )

    slots: list[SlotSpec] = []
    seen: dict[str, int] = {}
    for index, raw in enumerate(raw_slots):
        path = f"slots[{index}]"
        if not isinstance(raw, dict):
            issues.append(issue(path, "invalid_slot", "slot must be an object"))
            continue
        slot_id = raw.get("id")
        if not isinstance(slot_id, str) or not slot_id.strip():
            issues.append(
                issue(f"{path}.id", "invalid_slot_id", "slot id must be a non-empty string")
            )
            continue
        path = f"{path} (id={slot_id!r})"
        if slot_id in seen:
            issues.append(
                issue(
                    f"{path}.id",
                    "duplicate_slot_id",
                    f"duplicate slot id {slot_id!r}; first declared at index {seen[slot_id]}",
                )
            )
            continue
        seen[slot_id] = index
        capacity = raw.get("task_capacity", raw.get("capacity", raw.get("concurrency")))
        throughput = raw.get(
            "throughput_bytes_per_tick", raw.get("throughput")
        )
        if not as_positive_int(capacity):
            issues.append(
                issue(
                    f"{path}.task_capacity",
                    "invalid_slot_capacity",
                    "task_capacity must be a positive integer",
                )
            )
        if not is_number(throughput) or not math.isfinite(float(throughput)) or throughput <= 0:
            issues.append(
                issue(
                    f"{path}.throughput_bytes_per_tick",
                    "invalid_slot_throughput",
                    "throughput_bytes_per_tick must be a positive finite number",
                )
            )
        if as_positive_int(capacity) and is_number(throughput) and math.isfinite(float(throughput)) and throughput > 0:
            slots.append(
                SlotSpec(
                    id=slot_id,
                    capacity=int(capacity),
                    throughput=float(throughput),
                    order=index,
                )
            )
    if issues:
        raise InputValidationError(issues)
    return slots


def validate_and_layout(
    graph: StageGraph,
    stats_document: Any,
    slots: list[SlotSpec],
) -> dict[str, StageLayout]:
    issues: list[dict[str, Any]] = []
    if not isinstance(stats_document, dict):
        raise InputValidationError(
            [
                issue(
                    "partition_stats",
                    "invalid_partition_stats",
                    "partition statistics must be an object keyed by stage id",
                )
            ]
        )

    known_stages = {stage.id for stage in graph.stages}
    for key in stats_document:
        if key not in known_stages:
            issues.append(
                issue(
                    f"partition_stats.{key}",
                    "unknown_stage",
                    f"partition statistics reference unknown stage {key!r}",
                )
            )

    max_throughput = max(slot.throughput for slot in slots)
    total_capacity = sum(slot.capacity for slot in slots)
    layouts: dict[str, StageLayout] = {}
    for stage in graph.stages:
        stage_path = f"partition_stats.{stage.id}"
        raw_stats = stats_document.get(stage.id)
        if raw_stats is None:
            issues.append(
                issue(stage_path, "missing_stage_stats", f"missing statistics for {stage.id}")
            )
            continue
        if not isinstance(raw_stats, list):
            issues.append(
                issue(stage_path, "invalid_stage_stats", "stage statistics must be an array")
            )
            continue
        by_partition: dict[int, PartitionStat] = {}
        for index, raw in enumerate(raw_stats):
            path = f"{stage_path}[{index}]"
            if not isinstance(raw, dict):
                issues.append(issue(path, "invalid_partition_stat", "entry must be an object"))
                continue
            partition = raw.get("partition")
            rows = raw.get("rows")
            byte_count = raw.get("bytes")
            valid = True
            if not is_int(partition) or partition < 0:
                issues.append(
                    issue(
                        f"{path}.partition",
                        "invalid_partition",
                        "partition must be a non-negative integer",
                    )
                )
                valid = False
            if not is_int(rows) or rows < 0:
                issues.append(
                    issue(
                        f"{path}.rows",
                        "invalid_rows",
                        "rows must be a non-negative integer",
                    )
                )
                valid = False
            if not is_int(byte_count) or byte_count < 0:
                issues.append(
                    issue(
                        f"{path}.bytes",
                        "invalid_bytes",
                        "bytes must be a non-negative integer",
                    )
                )
                valid = False
            if not valid:
                continue
            if partition >= stage.output_partitions:
                issues.append(
                    issue(
                        f"{path}.partition",
                        "partition_out_of_range",
                        f"partition {partition} is outside stage {stage.id} output range "
                        f"0..{stage.output_partitions - 1}",
                    )
                )
                continue
            if partition in by_partition:
                issues.append(
                    issue(
                        f"{path}.partition",
                        "duplicate_partition",
                        f"partition {partition} appears more than once for {stage.id}",
                    )
                )
                continue
            by_partition[partition] = PartitionStat(
                partition=partition,
                rows=int(rows),
                bytes=int(byte_count),
            )
        missing = [
            partition
            for partition in range(stage.output_partitions)
            if partition not in by_partition
        ]
        if missing:
            issues.append(
                issue(
                    stage_path,
                    "missing_partitions",
                    f"{stage.id} is missing output partitions: {missing}",
                )
            )
            continue

        stats = [by_partition[i] for i in range(stage.output_partitions)]
        tasks: list[TaskSpec] = []
        splits: list[dict[str, Any]] = []
        for stat in stats:
            split_count = ceil_div(stat.bytes, max_throughput)
            if split_count > 1:
                splits.append(
                    {
                        "partition": stat.partition,
                        "rows": stat.rows,
                        "bytes": stat.bytes,
                        "threshold_bytes_per_tick": max_throughput,
                        "split_count": split_count,
                        "reason": (
                            f"partition bytes {stat.bytes} > max slot throughput "
                            f"{max_throughput:g}; ceil({stat.bytes}/{max_throughput:g}) = "
                            f"{split_count} tasks"
                        ),
                    }
                )
            row_base, row_rem = divmod(stat.rows, split_count)
            byte_base, byte_rem = divmod(stat.bytes, split_count)
            for split_index in range(split_count):
                task_rows = row_base + (1 if split_index < row_rem else 0)
                task_bytes = byte_base + (1 if split_index < byte_rem else 0)
                tasks.append(
                    TaskSpec(
                        id=f"{stage.id}-p{stat.partition}-t{split_index}",
                        stage_id=stage.id,
                        partition=stat.partition,
                        split_index=split_index,
                        rows=task_rows,
                        bytes=task_bytes,
                    )
                )

        lanes: list[tuple[float, int, int, SlotSpec]] = []
        for slot in slots:
            for lane_index in range(slot.capacity):
                heapq.heappush(lanes, (0.0, slot.order, lane_index, slot))
        estimated_slot_by_task: dict[str, str] = {}
        assignment_order: dict[str, list[dict[str, Any]]] = {
            slot.id: [] for slot in slots
        }
        task_load: dict[str, dict[str, Any]] = {
            slot.id: {
                "slot": slot.id,
                "task_capacity": slot.capacity,
                "task_ids": [],
                "assigned_bytes": 0,
                "busy_ticks": 0.0,
                "peak_concurrent": 0,
            }
            for slot in slots
        }
        for task in sorted(tasks, key=lambda item: (-item.bytes, item.id)):
            available, _, lane_index, slot = heapq.heappop(lanes)
            duration = max(1.0, math.ceil(task.bytes / slot.throughput))
            estimated_slot_by_task[task.id] = slot.id
            assignment_order[slot.id].append(
                {
                    "task_id": task.id,
                    "estimated_start_at": available,
                    "estimated_end_at": available + duration,
                }
            )
            task_load[slot.id]["task_ids"].append(task.id)
            task_load[slot.id]["assigned_bytes"] += task.bytes
            task_load[slot.id]["busy_ticks"] += duration
            heapq.heappush(
                lanes,
                (available + duration, slot.order, lane_index, slot),
            )
        estimated_makespan = max((item[0] for item in lanes), default=0.0)
        for slot in slots:
            task_load[slot.id]["task_ids"].sort()
            assignment_order[slot.id].sort(
                key=lambda item: (
                    item["estimated_start_at"],
                    item["task_id"],
                )
            )
            assignment_order[slot.id] = [
                {
                    "wave": (
                        index // slot.capacity
                        if slot.capacity > 0
                        else index
                    )
                    + 1,
                    **item,
                }
                for index, item in enumerate(assignment_order[slot.id])
            ]
            task_load[slot.id]["peak_concurrent"] = min(
                slot.capacity, len(task_load[slot.id]["task_ids"])
            )
            task_load[slot.id]["estimated_timeline"] = assignment_order[slot.id]
            task_load[slot.id]["waves"] = [
                [
                    item["task_id"]
                    for item in assignment_order[slot.id]
                    if item["wave"] == wave
                ]
                for wave in sorted(
                    {item["wave"] for item in assignment_order[slot.id]}
                )
            ]

        parallelism = min(len(tasks), total_capacity)
        layouts[stage.id] = StageLayout(
            stage=stage,
            stats=stats,
            tasks=tasks,
            splits=splits,
            parallelism=parallelism,
            task_assignment=[task_load[slot.id] for slot in slots],
            estimated_slot_by_task=estimated_slot_by_task,
            estimated_makespan_ticks=estimated_makespan,
        )
    if issues:
        raise InputValidationError(issues)
    return layouts


def _event_time(raw: dict[str, Any], path: str, issues: list[dict[str, Any]]) -> float | None:
    value = raw.get("at", raw.get("time"))
    if not is_number(value) or not math.isfinite(float(value)) or value < 0:
        issues.append(
            issue(
                f"{path}.at",
                "invalid_event_time",
                "event time must be a non-negative finite number",
            )
        )
        return None
    return float(value)


def validate_events(
    document: Any,
    graph: StageGraph,
    layouts: dict[str, StageLayout],
) -> EventStream:
    issues: list[dict[str, Any]] = []
    if isinstance(document, dict):
        raw_events = document.get("events", [])
        threshold = document.get(
            "speculation_threshold", DEFAULT_SPECULATION_THRESHOLD
        )
    elif isinstance(document, list):
        raw_events = document
        threshold = DEFAULT_SPECULATION_THRESHOLD
    else:
        raise InputValidationError(
            [
                issue(
                    "events",
                    "invalid_events",
                    "events must be an array or an object containing events",
                )
            ]
        )
    if not is_number(threshold) or not math.isfinite(float(threshold)) or threshold <= 0:
        issues.append(
            issue(
                "events.speculation_threshold",
                "invalid_speculation_threshold",
                "speculation_threshold must be a positive finite number",
            )
        )
        threshold = DEFAULT_SPECULATION_THRESHOLD
    threshold = float(threshold)
    if not isinstance(raw_events, list):
        raise InputValidationError(
            issues
            + [issue("events.events", "invalid_events", "events must be an array")]
        )

    task_map = {
        task.id: task for layout in layouts.values() for task in layout.tasks
    }
    stage_ids = {stage.id for stage in graph.stages}
    parsed: list[ScheduledEvent] = []
    previous_time: float | None = None
    for index, raw in enumerate(raw_events):
        issue_count_before_event = len(issues)
        path = f"events.events[{index}]"
        if not isinstance(raw, dict):
            issues.append(issue(path, "invalid_event", "event must be an object"))
            continue
        at = _event_time(raw, path, issues)
        if at is not None:
            if previous_time is not None and at < previous_time:
                issues.append(
                    issue(
                        f"{path}.at",
                        "event_time_regression",
                        f"event time {at:g} is earlier than previous event time "
                        f"{previous_time:g}",
                    )
                )
            previous_time = at if previous_time is None else max(previous_time, at)
        raw_type = raw.get("type")
        if raw_type in {"task_failure", "failure"}:
            event_type = "task_failure"
        elif raw_type in {"slow_task", "slow"}:
            event_type = "slow_task"
        else:
            issues.append(
                issue(
                    f"{path}.type",
                    "unknown_event_type",
                    f"unsupported event type {raw_type!r}; expected task_failure or slow_task",
                )
            )
            continue
        stage_id = raw.get("stage")
        task_id = raw.get("task")
        partition = raw.get("partition")
        valid_refs = True
        if not isinstance(stage_id, str) or stage_id not in stage_ids:
            issues.append(
                issue(
                    f"{path}.stage",
                    "unknown_stage_reference",
                    f"event references unknown stage {stage_id!r}",
                )
            )
            valid_refs = False
        if not isinstance(task_id, str) or task_id not in task_map:
            issues.append(
                issue(
                    f"{path}.task",
                    "unknown_task_reference",
                    f"event references unknown task {task_id!r}",
                )
            )
            valid_refs = False
        if not is_int(partition) or partition < 0:
            issues.append(
                issue(
                    f"{path}.partition",
                    "invalid_event_partition",
                    "event partition must be a non-negative integer",
                )
            )
            valid_refs = False
        if valid_refs:
            task = task_map[task_id]
            if task.stage_id != stage_id:
                issues.append(
                    issue(
                        f"{path}.stage",
                        "event_stage_task_mismatch",
                        f"task {task_id!r} belongs to {task.stage_id}, not {stage_id!r}",
                    )
                )
                valid_refs = False
            if task.partition != partition:
                issues.append(
                    issue(
                        f"{path}.partition",
                        "event_partition_task_mismatch",
                        f"task {task_id!r} belongs to partition {task.partition}, not {partition}",
                    )
                )
                valid_refs = False

        retryable: bool | None = None
        category = ""
        extra_ticks = 0.0
        event_threshold = threshold
        if event_type == "task_failure":
            if "retryable" in raw:
                if not isinstance(raw["retryable"], bool):
                    issues.append(
                        issue(
                            f"{path}.retryable",
                            "invalid_retryable",
                            "retryable must be a boolean",
                        )
                    )
                else:
                    retryable = raw["retryable"]
            raw_category = raw.get("category")
            if raw_category is not None and not isinstance(raw_category, str):
                issues.append(
                    issue(
                        f"{path}.category",
                        "invalid_failure_category",
                        "category must be a string",
                    )
                )
            elif isinstance(raw_category, str):
                lowered = raw_category.strip().lower()
                if lowered in {"terminal", "fatal", "non_retryable", "non-retryable"}:
                    category_retryable = False
                elif lowered in {"retryable", "transient", "recoverable"}:
                    category_retryable = True
                else:
                    category_retryable = None
                    issues.append(
                        issue(
                            f"{path}.category",
                            "unknown_failure_category",
                            f"unsupported failure category {raw_category!r}",
                        )
                    )
                if category_retryable is not None:
                    if retryable is not None and retryable != category_retryable:
                        issues.append(
                            issue(
                                f"{path}.retryable",
                                "contradictory_retryable",
                                "retryable and category disagree",
                            )
                        )
                    else:
                        retryable = category_retryable
            if retryable is None:
                issues.append(
                    issue(
                        f"{path}.retryable",
                        "missing_retryable",
                        "task_failure requires retryable or a recognised category",
                    )
                )
                retryable = True
            category = "retryable" if retryable else "terminal"
        else:
            extra = raw.get("extra_ticks", 0)
            if not is_number(extra) or not math.isfinite(float(extra)) or extra < 0:
                issues.append(
                    issue(
                        f"{path}.extra_ticks",
                        "invalid_slow_extension",
                        "extra_ticks must be a non-negative finite number",
                    )
                )
            else:
                extra_ticks = float(extra)
            if "threshold" in raw:
                raw_threshold = raw["threshold"]
                if (
                    not is_number(raw_threshold)
                    or not math.isfinite(float(raw_threshold))
                    or raw_threshold <= 0
                ):
                    issues.append(
                        issue(
                            f"{path}.threshold",
                            "invalid_speculation_threshold",
                            "threshold must be a positive finite number",
                        )
                    )
                else:
                    event_threshold = float(raw_threshold)
        if at is None or not valid_refs or len(issues) > issue_count_before_event:
            continue
        parsed.append(
            ScheduledEvent(
                index=index,
                type=event_type,
                at=at,
                stage=stage_id,
                task=task_id,
                partition=int(partition),
                retryable=retryable,
                category=category,
                extra_ticks=extra_ticks,
                threshold=event_threshold,
                raw=raw,
            )
        )
    if issues:
        raise InputValidationError(issues)
    return EventStream(events=parsed, speculation_threshold=threshold)


def _task_content_digest(stage: Stage, stat: PartitionStat) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "stage": stage.id,
        "operators": [op.id for op in stage.operators],
        "partition": stat.partition,
        "rows": stat.rows,
        "bytes": stat.bytes,
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class Simulator:
    def __init__(
        self,
        graph: StageGraph,
        layouts: dict[str, StageLayout],
        slots: list[SlotSpec],
        events: EventStream,
    ):
        self.graph = graph
        self.layouts = layouts
        self.slots = slots
        self.events = events
        self.stages: dict[str, StageRuntime] = {
            stage.id: StageRuntime(
                stage=stage,
                tasks=[
                    TaskRuntime(spec=task) for task in layouts[stage.id].tasks
                ],
            )
            for stage in graph.stages
        }
        self.tasks: dict[str, TaskRuntime] = {
            task.id: task
            for runtime in self.stages.values()
            for task in runtime.tasks
        }
        self.children: dict[str, list[str]] = {
            stage.id: [] for stage in graph.stages
        }
        for stage in graph.stages:
            for parent_id in stage.parent_ids:
                self.children[parent_id].append(stage.id)
        for stage_id in self.children:
            self.children[stage_id].sort(
                key=lambda value: self.stages[value].stage.index
            )
        self.attempts: list[Attempt] = []
        self.sequence = 0
        self.event_logs: list[dict[str, Any]] = []
        self.failure_logs: list[dict[str, Any]] = []
        self.speculations: list[dict[str, Any]] = []
        self.slow_observations: list[dict[str, Any]] = []
        self.now = 0.0
        self._mark_roots_ready()

    def _mark_roots_ready(self) -> None:
        for runtime in self.stages.values():
            if not runtime.stage.parent_ids:
                runtime.status = "ready"

    def _attempts_by_slot(self, slot_id: str) -> list[Attempt]:
        return [
            attempt
            for attempt in self.attempts
            if attempt.slot_id == slot_id and attempt.status == "running"
        ]

    def _slot_load(self, slot: SlotSpec) -> int:
        return len(self._attempts_by_slot(slot.id))

    def _choose_slot(self, exclude_slot: str | None = None) -> SlotSpec | None:
        available = [
            slot for slot in self.slots if self._slot_load(slot) < slot.capacity
        ]
        if not available:
            return None
        if exclude_slot is not None:
            alternatives = [slot for slot in available if slot.id != exclude_slot]
            if alternatives:
                available = alternatives

        def key(slot: SlotSpec) -> tuple[float, float, int]:
            utilization = self._slot_load(slot) / slot.capacity
            return (utilization, -slot.throughput, slot.order)

        return min(available, key=key)

    def _new_attempt(
        self,
        task: TaskRuntime,
        slot: SlotSpec,
        kind: str,
        started_at: float,
        description: str = "",
    ) -> Attempt:
        self.sequence += 1
        number = len(task.attempts) + 1
        duration = max(1.0, math.ceil(task.spec.bytes / slot.throughput))
        attempt = Attempt(
            number=number,
            id=f"{task.id}#{number}",
            task_id=task.id,
            stage_id=task.spec.stage_id,
            partition=task.spec.partition,
            split_index=task.spec.split_index,
            kind=kind,
            slot_id=slot.id,
            started_at=started_at,
            end_at=started_at + duration,
            planned_end_at=started_at + duration,
            sequence=self.sequence,
        )
        task.attempts.append(attempt)
        task.status = "running"
        self.attempts.append(attempt)
        stage = self.stages[task.spec.stage_id]
        if stage.started_at is None:
            stage.started_at = started_at
        if stage.status in {"ready", "pending"}:
            stage.status = "running"
        return attempt

    def _running_attempts_for_task(self, task: TaskRuntime) -> list[Attempt]:
        return [
            attempt for attempt in task.attempts if attempt.status == "running"
        ]

    def _finish_attempt(
        self,
        attempt: Attempt,
        status: str,
        finished_at: float,
        *,
        failure_kind: str | None = None,
        void_reason: str | None = None,
    ) -> None:
        attempt.status = status
        attempt.finished_at = finished_at
        if failure_kind is not None:
            attempt.failure_kind = failure_kind
            attempt.failure_at = finished_at
        if void_reason is not None:
            attempt.void_reason = void_reason

    def _complete_attempts(self, now: float) -> list[TaskRuntime]:
        completed_attempts = [
            attempt
            for attempt in self.attempts
            if attempt.status == "running" and attempt.end_at <= now
        ]
        if not completed_attempts:
            return []
        by_task: dict[str, list[Attempt]] = {}
        for attempt in completed_attempts:
            by_task.setdefault(attempt.task_id, []).append(attempt)

        completed_tasks: list[TaskRuntime] = []
        for task_id in sorted(
            by_task, key=lambda value: (self.tasks[value].spec.stage_id, value)
        ):
            task = self.tasks[task_id]
            due = sorted(by_task[task_id], key=lambda item: (item.end_at, item.sequence))
            if task.status == "succeeded":
                for attempt in due:
                    self._finish_attempt(
                        attempt,
                        "void",
                        now,
                        void_reason="task already had a winning attempt",
                    )
                continue
            if task.status in {"failed_terminal", "cancelled", "blocked"}:
                for attempt in due:
                    self._finish_attempt(
                        attempt,
                        "cancelled",
                        now,
                        void_reason=f"task is {task.status}",
                    )
                continue
            winner = due[0]
            self._finish_attempt(winner, "succeeded", winner.end_at)
            task.status = "succeeded"
            task.winner_attempt_id = winner.id
            completed_tasks.append(task)
            stage_runtime = self.stages[task.spec.stage_id]
            stage_runtime.completed_durations.append(winner.duration())
            for attempt in task.attempts:
                if attempt.id == winner.id or attempt.status != "running":
                    continue
                self._finish_attempt(
                    attempt,
                    "void",
                    now,
                    void_reason="another attempt completed first",
                )
            for attempt in due[1:]:
                if attempt.status == "running":
                    self._finish_attempt(
                        attempt,
                        "void",
                        now,
                        void_reason="another attempt completed first",
                    )
        return completed_tasks

    def _stage_finished(self, runtime: StageRuntime) -> bool:
        return all(task.status == "succeeded" for task in runtime.tasks)

    def _promote_stages(self, now: float) -> None:
        changed = True
        while changed:
            changed = False
            for stage in self.graph.stages:
                runtime = self.stages[stage.id]
                if runtime.status != "pending":
                    continue
                parent_states = {
                    self.stages[parent_id].status for parent_id in stage.parent_ids
                }
                if any(
                    state in {"failed", "blocked", "cancelled"}
                    for state in parent_states
                ):
                    runtime.status = "blocked"
                    for task in runtime.tasks:
                        if task.status == "pending":
                            task.status = "blocked"
                    for child_id in self.children[stage.id]:
                        child = self.stages[child_id]
                        if child.status == "pending":
                            child.status = "blocked"
                            for task in child.tasks:
                                if task.status == "pending":
                                    task.status = "blocked"
                    changed = True
                elif parent_states and not all(
                    state == "succeeded" for state in parent_states
                ):
                    continue
                else:
                    runtime.status = "ready"
                    changed = True
            for stage in self.graph.stages:
                runtime = self.stages[stage.id]
                if (
                    runtime.status in {"ready", "running"}
                    and runtime.tasks
                    and self._stage_finished(runtime)
                ):
                    runtime.status = "succeeded"
                    runtime.finished_at = now
                    changed = True

    def _block_descendants(self, stage_id: str) -> list[str]:
        blocked: list[str] = []
        queue = list(self.children.get(stage_id, []))
        seen: set[str] = set()
        while queue:
            child_id = queue.pop(0)
            if child_id in seen:
                continue
            seen.add(child_id)
            child = self.stages[child_id]
            if child.status not in {"succeeded", "failed"}:
                child.status = "blocked"
                for task in child.tasks:
                    if task.status == "pending":
                        task.status = "blocked"
                    for attempt in task.attempts:
                        if attempt.status == "running":
                            self._finish_attempt(
                                attempt,
                                "cancelled",
                                self.now,
                                void_reason="upstream stage failed",
                            )
                blocked.append(child_id)
            queue.extend(self.children.get(child_id, []))
        return sorted(blocked, key=lambda value: self.stages[value].stage.index)

    def _fail_stage(self, stage_id: str) -> list[str]:
        runtime = self.stages[stage_id]
        runtime.status = "failed"
        runtime.finished_at = self.now
        for task in runtime.tasks:
            for attempt in task.attempts:
                if attempt.status == "running":
                    self._finish_attempt(
                        attempt,
                        "cancelled",
                        self.now,
                        void_reason="stage failed terminally",
                    )
            if task.status == "pending":
                task.status = "cancelled"
            elif task.status == "running":
                task.status = "cancelled"
        return self._block_descendants(stage_id)

    def _event_log(
        self,
        event: ScheduledEvent,
        action: str,
        *,
        attempt: Attempt | None = None,
        detail: str = "",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        record: dict[str, Any] = {
            "event_index": event.index,
            "type": event.type,
            "at": event.at,
            "stage": event.stage,
            "task": event.task,
            "partition": event.partition,
            "action": action,
        }
        if attempt is not None:
            record["attempt"] = attempt.id
        if detail:
            record["detail"] = detail
        if extra:
            record.update(extra)
        self.event_logs.append(record)
        return record

    def _handle_failure(self, event: ScheduledEvent) -> None:
        task = self.tasks[event.task]
        running = sorted(
            self._running_attempts_for_task(task),
            key=lambda item: (0 if item.kind in {"first", "retry"} else 1, item.sequence),
        )
        if task.status == "succeeded":
            record = self._event_log(
                event,
                "ignored_task_already_completed",
                detail="task completed before the failure event arrived",
            )
            self.failure_logs.append(record)
            return
        if task.status in {"cancelled", "blocked", "failed_terminal"}:
            record = self._event_log(
                event,
                "ignored_task_not_runnable",
                detail=f"task state is {task.status}",
            )
            self.failure_logs.append(record)
            return

        if not running:
            if event.retryable:
                action = (
                    "already_queued"
                    if task.status == "pending"
                    else "requeued_task"
                )
                if task.status != "pending":
                    task.status = "pending"
                record = self._event_log(
                    event,
                    action,
                    detail=(
                        "no attempt was running; task remains queued"
                        if action == "already_queued"
                        else "task returned to its stage queue"
                    ),
                )
            else:
                task.status = "failed_terminal"
                blocked = self._fail_stage(event.stage)
                record = self._event_log(
                    event,
                    "stage_failed_terminal",
                    detail="non-retryable failure while task was queued",
                    extra={"blocked_stages": blocked},
                )
            self.failure_logs.append(record)
            return

        affected = running[0]
        failure_kind = "retryable" if event.retryable else "terminal"
        self._finish_attempt(
            affected,
            "failed_retryable" if event.retryable else "failed_terminal",
            event.at,
            failure_kind=failure_kind,
        )
        remaining_running = self._running_attempts_for_task(task)
        if event.retryable:
            if remaining_running:
                action = "attempt_failed_no_requeue"
                detail = (
                    "the failed attempt was replaced by another running attempt"
                )
            else:
                task.status = "pending"
                action = "requeued_task"
                detail = "only this task was returned to its stage queue"
            record = self._event_log(
                event,
                action,
                attempt=affected,
                detail=detail,
                extra={"retryable": True},
            )
        else:
            task.status = "failed_terminal"
            blocked = self._fail_stage(event.stage)
            record = self._event_log(
                event,
                "stage_failed_terminal",
                attempt=affected,
                detail="non-retryable failure; downstream stages are blocked",
                extra={"retryable": False, "blocked_stages": blocked},
            )
        self.failure_logs.append(record)

    def _handle_slow(self, event: ScheduledEvent) -> None:
        task = self.tasks[event.task]
        stage_runtime = self.stages[event.stage]
        running = sorted(
            self._running_attempts_for_task(task),
            key=lambda item: (0 if item.kind in {"first", "retry"} else 1, item.sequence),
        )
        if task.status != "running" or not running:
            record = {
                "event_index": event.index,
                "type": "slow_task",
                "at": event.at,
                "stage": event.stage,
                "task": event.task,
                "partition": event.partition,
                "triggered": False,
                "reason": f"task is not running (state={task.status})",
            }
            self.slow_observations.append(record)
            self.event_logs.append(
                {
                    "event_index": event.index,
                    "type": "slow_task",
                    "at": event.at,
                    "stage": event.stage,
                    "task": event.task,
                    "partition": event.partition,
                    "action": "ignored_task_not_running",
                    "detail": record["reason"],
                }
            )
            return
        primary = running[0]
        primary.end_at += event.extra_ticks
        primary.slow_extension_ticks += event.extra_ticks
        projected_duration = primary.end_at - primary.started_at
        observation_base = {
            "event_index": event.index,
            "type": "slow_task",
            "at": event.at,
            "stage": event.stage,
            "task": event.task,
            "partition": event.partition,
            "attempt": primary.id,
            "slot": primary.slot_id,
            "extra_ticks": event.extra_ticks,
            "projected_end_at": primary.end_at,
            "projected_duration_ticks": projected_duration,
        }
        if task.speculation_started:
            record = dict(observation_base)
            record.update(
                {
                    "triggered": False,
                    "reason": "a speculative copy has already been launched",
                }
            )
            self.slow_observations.append(record)
            self.event_logs.append(
                {
                    "event_index": event.index,
                    "type": "slow_task",
                    "at": event.at,
                    "stage": event.stage,
                    "task": event.task,
                    "partition": event.partition,
                    "action": "ignored_already_speculated",
                    "detail": record["reason"],
                }
            )
            return
        if not stage_runtime.completed_durations:
            record = dict(observation_base)
            record.update(
                {
                    "triggered": False,
                    "reason": "no completed task in this stage to establish a median",
                }
            )
            self.slow_observations.append(record)
            self.event_logs.append(
                {
                    "event_index": event.index,
                    "type": "slow_task",
                    "at": event.at,
                    "stage": event.stage,
                    "task": event.task,
                    "partition": event.partition,
                    "action": "ignored_no_median",
                    "detail": record["reason"],
                }
            )
            return

        median_duration = float(statistics.median(stage_runtime.completed_durations))
        threshold_value = median_duration * event.threshold
        triggered = projected_duration > threshold_value
        observation: dict[str, Any] = dict(observation_base)
        observation.update(
            {
            "completed_task_count": len(stage_runtime.completed_durations),
            "completed_median_duration_ticks": median_duration,
            "threshold_factor": event.threshold,
            "trigger_threshold_ticks": threshold_value,
            "triggered": triggered,
            }
        )
        if not triggered:
            observation["reason"] = (
                f"projected duration {projected_duration:g} did not exceed "
                f"median {median_duration:g} * threshold {event.threshold:g}"
            )
            self.slow_observations.append(observation)
            self.event_logs.append(
                {
                    "event_index": event.index,
                    "type": "slow_task",
                    "at": event.at,
                    "stage": event.stage,
                    "task": event.task,
                    "partition": event.partition,
                    "attempt": primary.id,
                    "action": "speculation_not_triggered",
                    "detail": observation["reason"],
                }
            )
            return

        slot = self._choose_slot(exclude_slot=primary.slot_id)
        if slot is None:
            observation["reason"] = "no slot had free task capacity"
            self.slow_observations.append(observation)
            self.event_logs.append(
                {
                    "event_index": event.index,
                    "type": "slow_task",
                    "at": event.at,
                    "stage": event.stage,
                    "task": event.task,
                    "partition": event.partition,
                    "attempt": primary.id,
                    "action": "speculation_skipped_no_idle_slot",
                    "detail": observation["reason"],
                }
            )
            return

        task.speculation_started = True
        copy = self._new_attempt(
            task, slot, "speculative", event.at, "straggler mitigation"
        )
        observation.update(
            {
                "triggered": True,
                "reason": "projected duration exceeded speculation threshold",
                "speculative_attempt": copy.id,
                "speculative_slot": copy.slot_id,
            }
        )
        self.slow_observations.append(observation)
        speculation = {
            "event_index": event.index,
            "stage": event.stage,
            "task": event.task,
            "partition": event.partition,
            "trigger": {
                "observed_at": event.at,
                "projected_duration_ticks": projected_duration,
                "completed_median_duration_ticks": median_duration,
                "threshold_factor": event.threshold,
                "threshold_ticks": threshold_value,
                "rule": (
                    "projected_duration_ticks > "
                    "completed_median_duration_ticks * threshold_factor"
                ),
            },
            "original_attempt": primary.id,
            "original_slot": primary.slot_id,
            "copy_attempt": copy.id,
            "copy_slot": copy.slot_id,
            "started_at": event.at,
            "scheduled_end_at": copy.end_at,
            "winner_attempt": None,
            "winner_slot": None,
            "void_attempt": None,
            "void_reason": None,
        }
        self.speculations.append(speculation)
        self.event_logs.append(
            {
                "event_index": event.index,
                "type": "slow_task",
                "at": event.at,
                "stage": event.stage,
                "task": event.task,
                "partition": event.partition,
                "attempt": primary.id,
                "action": "speculative_copy_launched",
                "detail": (
                    f"copy {copy.id} started on {copy.slot_id} at {event.at:g}"
                ),
            }
        )

    def _process_events_at(self, now: float) -> None:
        for event in self.events.events:
            if event.at != now:
                continue
            if event.type == "task_failure":
                self._handle_failure(event)
                self._promote_stages(now)
            elif event.type == "slow_task":
                self._handle_slow(event)
            else:
                raise AssertionError(f"unhandled event type: {event.type}")

    def _next_pending_task(self) -> TaskRuntime | None:
        candidates: list[TaskRuntime] = []
        for stage in self.graph.stages:
            runtime = self.stages[stage.id]
            if runtime.status not in {"ready", "running"}:
                continue
            for task in runtime.tasks:
                if (
                    task.status == "pending"
                    and not self._running_attempts_for_task(task)
                ):
                    candidates.append(task)
        if not candidates:
            return None
        return min(
            candidates,
            key=lambda task: (
                self.stages[task.spec.stage_id].stage.index,
                task.spec.partition,
                task.spec.split_index,
                task.id,
            ),
        )

    def _schedule(self, now: float) -> int:
        launched = 0
        while True:
            task = self._next_pending_task()
            if task is None:
                break
            slot = self._choose_slot()
            if slot is None:
                break
            kind = "first" if not task.attempts else "retry"
            self._new_attempt(task, slot, kind, now)
            launched += 1
        return launched

    def _next_time(self, now: float) -> float | None:
        times: list[float] = [
            attempt.end_at
            for attempt in self.attempts
            if attempt.status == "running" and attempt.end_at > now
        ]
        times.extend(event.at for event in self.events.events if event.at > now)
        return min(times) if times else None

    def run(self) -> SimulationResult:
        while True:
            self._complete_attempts(self.now)
            self._promote_stages(self.now)
            self._process_events_at(self.now)
            self._promote_stages(self.now)
            self._schedule(self.now)

            next_time = self._next_time(self.now)
            if next_time is None:
                next_pending = self._next_pending_task()
                if next_pending is not None:
                    raise RuntimeError(
                        "scheduler deadlock: pending tasks exist but no runnable slot "
                        "or future event is available"
                    )
                break
            self.now = next_time
        self._finalize_speculations()
        return SimulationResult(
            attempts=self.attempts,
            event_logs=self.event_logs,
            failure_logs=self.failure_logs,
            speculations=self.speculations,
            slow_observations=self.slow_observations,
            stage_runtimes=self.stages,
            task_runtimes=self.tasks,
            slot_specs=self.slots,
            final_time=self.now,
        )

    def _finalize_speculations(self) -> None:
        for record in self.speculations:
            task = self.tasks[record["task"]]
            winner = task.winner_attempt_id
            record["winner_attempt"] = winner
            if winner is not None:
                winner_attempt = next(
                    (attempt for attempt in task.attempts if attempt.id == winner), None
                )
                record["winner_slot"] = (
                    winner_attempt.slot_id if winner_attempt is not None else None
                )
            for attempt in task.attempts:
                if attempt.id == winner:
                    continue
                if attempt.status == "void":
                    record["void_attempt"] = attempt.id
                    record["void_reason"] = attempt.void_reason
                    break
            if record["void_attempt"] is None:
                for attempt in task.attempts:
                    if attempt.id != winner and attempt.status.startswith("failed"):
                        record["discarded_attempt"] = attempt.id
                        record["discarded_reason"] = attempt.failure_kind
                        break


def attempt_to_dict(attempt: Attempt) -> dict[str, Any]:
    return {
        "attempt_id": attempt.id,
        "task_id": attempt.task_id,
        "stage": attempt.stage_id,
        "partition": attempt.partition,
        "split_index": attempt.split_index,
        "kind": attempt.kind,
        "slot": attempt.slot_id,
        "start_at": attempt.started_at,
        "end_at": attempt.finished_at,
        "planned_end_at": attempt.planned_end_at,
        "slow_extension_ticks": attempt.slow_extension_ticks,
        "status": attempt.status,
        "failure_kind": attempt.failure_kind,
        "void_reason": attempt.void_reason,
    }


def capacity_audit(
    attempts: Iterable[Attempt], slots: list[SlotSpec]
) -> dict[str, Any]:
    audits: list[dict[str, Any]] = []
    all_ok = True
    max_global = 0
    global_points: list[tuple[float, int]] = []
    for slot in slots:
        intervals = [
            (attempt.started_at, attempt.finished_at)
            for attempt in attempts
            if attempt.slot_id == slot.id
            and attempt.finished_at is not None
            and attempt.finished_at > attempt.started_at
        ]
        points: list[tuple[float, int]] = []
        for start, end in intervals:
            points.append((start, 1))
            points.append((end, -1))
            global_points.append((start, 1))
            global_points.append((end, -1))
        points.sort(key=lambda item: (item[0], item[1]))
        current = 0
        maximum = 0
        for _, delta in points:
            current += delta
            maximum = max(maximum, current)
        ok = maximum <= slot.capacity
        all_ok = all_ok and ok
        audits.append(
            {
                "slot": slot.id,
                "capacity": slot.capacity,
                "max_observed_concurrent_tasks": maximum,
                "attempt_count": len(intervals),
                "ok": ok,
            }
        )
    global_points.sort(key=lambda item: (item[0], item[1]))
    current = 0
    for _, delta in global_points:
        current += delta
        max_global = max(max_global, current)
    total_capacity = sum(slot.capacity for slot in slots)
    all_ok = all_ok and max_global <= total_capacity
    return {
        "ok": all_ok,
        "max_observed_concurrent_tasks": max_global,
        "total_declared_task_capacity": total_capacity,
        "slots": audits,
    }


def build_ledger(
    graph: StageGraph,
    result: SimulationResult,
) -> dict[str, Any]:
    by_stage: dict[str, Any] = {}
    global_slot_ticks: dict[str, float] = {
        slot.id: 0.0 for slot in result.slot_specs
    }
    for stage in graph.stages:
        runtime = result.stage_runtimes[stage.id]
        attempts = [
            attempt for attempt in result.attempts if attempt.stage_id == stage.id
        ]
        slot_ticks: dict[str, float] = {
            slot.id: 0.0 for slot in result.slot_specs
        }
        for attempt in attempts:
            duration = attempt.duration()
            slot_ticks[attempt.slot_id] += duration
            global_slot_ticks[attempt.slot_id] += duration
        failed_retryable = sum(
            1 for attempt in attempts if attempt.status == "failed_retryable"
        )
        failed_terminal = sum(
            1 for attempt in attempts if attempt.status == "failed_terminal"
        )
        affected_partitions = sorted(
            {
                record["partition"]
                for record in result.failure_logs
                if record.get("stage") == stage.id
                and not record.get("action", "").startswith("ignored_")
            }
        )
        by_stage[stage.id] = {
            "execution_status": runtime.status,
            "first_execution_count": sum(
                1
                for task in runtime.tasks
                if any(attempt.kind == "first" for attempt in task.attempts)
            ),
            "retry_count": sum(
                1 for attempt in attempts if attempt.kind == "retry"
            ),
            "speculative_copy_count": sum(
                1 for attempt in attempts if attempt.kind == "speculative"
            ),
            "void_count": sum(1 for attempt in attempts if attempt.status == "void"),
            "failed_attempt_count": {
                "retryable": failed_retryable,
                "terminal": failed_terminal,
            },
            "succeeded_task_count": sum(
                1 for task in runtime.tasks if task.status == "succeeded"
            ),
            "total_task_count": len(runtime.tasks),
            "slot_occupied_ticks": sorted_number_map(slot_ticks),
            "affected_partitions_by_failures": affected_partitions,
            "attempt_count": len(attempts),
        }
    return {
        "by_stage": by_stage,
        "slot_occupied_ticks": sorted_number_map(global_slot_ticks),
    }


def build_static_stage_report(
    graph: StageGraph,
    layouts: dict[str, StageLayout],
    slots: list[SlotSpec],
) -> dict[str, Any]:
    stages: list[dict[str, Any]] = []
    shuffle_boundaries: list[dict[str, Any]] = []
    for stage in graph.stages:
        layout = layouts[stage.id]
        stage_record = {
            "id": stage.id,
            "first_operator": stage.first_operator_id,
            "operators": [op.id for op in stage.operators],
            "operator_types": [op.type for op in stage.operators],
            "input_partitions": stage.input_partitions,
            "output_partitions": stage.output_partitions,
            "parents": stage.parent_ids,
            "boundary_reason": stage.boundary_reason,
            "parallelism": layout.parallelism,
            "total_task_count": len(layout.tasks),
            "estimated_makespan_ticks": layout.estimated_makespan_ticks,
            "task_splits": layout.splits,
            "estimated_assignment": layout.task_assignment,
            "tasks": [
                {
                    "task_id": task.id,
                    "partition": task.partition,
                    "split_index": task.split_index,
                    "rows": task.rows,
                    "bytes": task.bytes,
                    "estimated_slot": layout.estimated_slot_by_task[task.id],
                }
                for task in layout.tasks
            ],
        }
        stages.append(stage_record)
        if stage.boundary_reason in {
            "partition_count_change",
            "explicit_repartition",
        }:
            shuffle_boundaries.append(
                {
                    "stage": stage.id,
                    "operator": stage.first_operator_id,
                    "reason": stage.boundary_reason,
                    "input_partitions": stage.input_partitions,
                    "output_partitions": stage.output_partitions,
                    "parents": stage.parent_ids,
                }
            )
    return {
        "query_id": "",
        "stages": stages,
        "stage_dependencies": graph.dependencies,
        "shuffle_boundaries": shuffle_boundaries,
        "slot_capacity": [
            {
                "slot": slot.id,
                "task_capacity": slot.capacity,
                "throughput_bytes_per_tick": slot.throughput,
            }
            for slot in slots
        ],
    }


def build_schedule_report(result: SimulationResult) -> list[dict[str, Any]]:
    schedule: list[dict[str, Any]] = []
    for attempt in sorted(
        result.attempts, key=lambda item: (item.started_at, item.sequence)
    ):
        schedule.append(
            {
                "sequence": attempt.sequence,
                "attempt_id": attempt.id,
                "task_id": attempt.task_id,
                "stage": attempt.stage_id,
                "partition": attempt.partition,
                "split_index": attempt.split_index,
                "kind": attempt.kind,
                "slot": attempt.slot_id,
                "start_at": attempt.started_at,
                "end_at": attempt.finished_at,
                "planned_end_at": attempt.planned_end_at,
                "status": attempt.status,
                "failure_kind": attempt.failure_kind,
                "void_reason": attempt.void_reason,
            }
        )
    return schedule


def build_stage_execution_report(
    graph: StageGraph, result: SimulationResult
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for stage in graph.stages:
        runtime = result.stage_runtimes[stage.id]
        attempts = [
            attempt for attempt in result.attempts if attempt.stage_id == stage.id
        ]
        records.append(
            {
                "stage": stage.id,
                "status": runtime.status,
                "started_at": runtime.started_at,
                "finished_at": runtime.finished_at,
                "task_count": len(runtime.tasks),
                "attempt_count": len(attempts),
                "style": "stage_barrier",
            }
        )
    return records


def _partition_attempts(
    result: SimulationResult,
    stage_id: str,
    partition: int,
) -> list[dict[str, Any]]:
    attempts = [
        attempt
        for attempt in result.attempts
        if attempt.stage_id == stage_id and attempt.partition == partition
    ]
    attempts.sort(key=lambda item: (item.started_at, item.sequence))
    return [attempt_to_dict(attempt) for attempt in attempts]


def _partition_adoption(
    layout: StageLayout,
    runtime: StageRuntime,
    result: SimulationResult,
    partition: int,
) -> dict[str, Any]:
    tasks = [task for task in layout.tasks if task.partition == partition]
    runtime_tasks = [runtime_task for runtime_task in runtime.tasks if runtime_task.spec.partition == partition]
    adopted: list[str] = []
    missing_tasks: list[str] = []
    duplicate_adoptions: list[str] = []
    adopted_seen: set[str] = set()
    all_succeeded = True
    for task in runtime_tasks:
        winner = task.winner_attempt_id
        if task.status != "succeeded" or winner is None:
            all_succeeded = False
            missing_tasks.append(task.id)
            continue
        if winner in adopted_seen:
            duplicate_adoptions.append(winner)
            continue
        adopted_seen.add(winner)
        adopted.append(winner)
    present = runtime.status == "succeeded" and all_succeeded
    stat = next(item for item in layout.stats if item.partition == partition)
    return {
        "present": present,
        "digest": _task_content_digest(layout.stage, stat) if present else None,
        "adopted_attempts": sorted(adopted),
        "expected_task_count": len(tasks),
        "missing_tasks": sorted(missing_tasks),
        "duplicate_adoptions": sorted(duplicate_adoptions),
        "attempts": _partition_attempts(result, layout.stage.id, partition),
    }


def build_consistency_report(
    graph: StageGraph,
    layouts: dict[str, StageLayout],
    actual: SimulationResult,
    baseline: SimulationResult,
) -> dict[str, Any]:
    partitions: list[dict[str, Any]] = []
    missing_partitions: list[dict[str, Any]] = []
    baseline_missing_partitions: list[dict[str, Any]] = []
    duplicate_adoptions: list[dict[str, Any]] = []
    digest_mismatches: list[dict[str, Any]] = []
    for stage in graph.stages:
        layout = layouts[stage.id]
        actual_stage = actual.stage_runtimes[stage.id]
        baseline_stage = baseline.stage_runtimes[stage.id]
        for stat in layout.stats:
            actual_info = _partition_adoption(
                layout, actual_stage, actual, stat.partition
            )
            baseline_info = _partition_adoption(
                layout, baseline_stage, baseline, stat.partition
            )
            content_consistent = (
                actual_info["present"]
                and baseline_info["present"]
                and actual_info["digest"] == baseline_info["digest"]
                and not actual_info["duplicate_adoptions"]
                and not baseline_info["duplicate_adoptions"]
            )
            if not actual_info["present"]:
                missing_partitions.append(
                    {
                        "stage": stage.id,
                        "partition": stat.partition,
                        "missing_tasks": actual_info["missing_tasks"],
                        "stage_status": actual_stage.status,
                    }
                )
            if not baseline_info["present"]:
                baseline_missing_partitions.append(
                    {
                        "stage": stage.id,
                        "partition": stat.partition,
                        "missing_tasks": baseline_info["missing_tasks"],
                        "stage_status": baseline_stage.status,
                    }
                )
            if actual_info["duplicate_adoptions"]:
                duplicate_adoptions.append(
                    {
                        "stage": stage.id,
                        "partition": stat.partition,
                        "attempt_ids": actual_info["duplicate_adoptions"],
                    }
                )
            if (
                actual_info["present"]
                and baseline_info["present"]
                and actual_info["digest"] != baseline_info["digest"]
            ):
                digest_mismatches.append(
                    {
                        "stage": stage.id,
                        "partition": stat.partition,
                        "baseline_digest": baseline_info["digest"],
                        "actual_digest": actual_info["digest"],
                    }
                )
            adoption_changed = (
                actual_info["adopted_attempts"] != baseline_info["adopted_attempts"]
            )
            note = ""
            if content_consistent and adoption_changed:
                note = (
                    "adopted attempt ids changed (retry/speculation), but the "
                    "partition content digest is unchanged"
                )
            elif not content_consistent:
                note = "partition adoption is not content-consistent with baseline"
            partitions.append(
                {
                    "stage": stage.id,
                    "partition": stat.partition,
                    "rows": stat.rows,
                    "bytes": stat.bytes,
                    "present": actual_info["present"],
                    "baseline_present": baseline_info["present"],
                    "digest": actual_info["digest"],
                    "baseline_digest": baseline_info["digest"],
                    "content_consistent": content_consistent,
                    "adopted_attempts": actual_info["adopted_attempts"],
                    "baseline_adopted_attempts": baseline_info["adopted_attempts"],
                    "adoption_changed": adoption_changed,
                    "attempts": actual_info["attempts"],
                    "note": note,
                }
            )
    issues = bool(
        missing_partitions
        or baseline_missing_partitions
        or duplicate_adoptions
        or digest_mismatches
    )
    return {
        "status": "inconsistent" if issues else "consistent",
        "statement": (
            "Retries and speculative executions may change the adopted attempt "
            "id, but must not change the per-partition content digest."
        ),
        "summary": {
            "partitions_checked": len(partitions),
            "content_consistent": sum(
                1 for item in partitions if item["content_consistent"]
            ),
            "missing_partition_count": len(missing_partitions),
            "baseline_missing_partition_count": len(baseline_missing_partitions),
            "duplicate_adoption_count": len(duplicate_adoptions),
            "digest_mismatch_count": len(digest_mismatches),
        },
        "missing_partitions": missing_partitions,
        "baseline_missing_partitions": baseline_missing_partitions,
        "duplicate_adoptions": duplicate_adoptions,
        "digest_mismatches": digest_mismatches,
        "partitions": partitions,
    }


def execute(
    plan_document: Any,
    stats_document: Any,
    slots_document: Any,
    events_document: Any,
) -> dict[str, Any]:
    plan = validate_plan(plan_document)
    graph = build_stage_graph(plan)
    slots = validate_slots(slots_document)
    layouts = validate_and_layout(graph, stats_document, slots)
    events = validate_events(events_document, graph, layouts)

    baseline_events = EventStream(
        events=[], speculation_threshold=events.speculation_threshold
    )
    baseline = Simulator(graph, layouts, slots, baseline_events).run()
    actual = Simulator(graph, layouts, slots, events).run()

    stage_report = build_static_stage_report(graph, layouts, slots)
    stage_report["query_id"] = plan.query_id
    consistency = build_consistency_report(graph, layouts, actual, baseline)
    ledger = build_ledger(graph, actual)
    audit = capacity_audit(actual.attempts, slots)
    stage_statuses = {
        runtime.status for runtime in actual.stage_runtimes.values()
    }
    query_status = (
        "succeeded"
        if stage_statuses and stage_statuses == {"succeeded"}
        else "failed"
    )
    if not audit["ok"]:
        query_status = "failed"
    total_tasks = sum(len(layout.tasks) for layout in layouts.values())
    return {
        "schema_version": SCHEMA_VERSION,
        "status": query_status,
        "summary": {
            "stage_count": len(graph.stages),
            "slot_count": len(slots),
            "total_task_count": total_tasks,
            "attempt_count": len(actual.attempts),
            "failure_event_count": len(actual.failure_logs),
            "speculative_copy_count": len(actual.speculations),
            "final_logical_time": actual.final_time,
            "consistency_status": consistency["status"],
            "slot_capacity_ok": audit["ok"],
        },
        "stage_graph": stage_report,
        "schedule": build_schedule_report(actual),
        "stage_execution": build_stage_execution_report(graph, actual),
        "event_log": actual.event_logs,
        "failures": actual.failure_logs,
        "slow_observations": actual.slow_observations,
        "speculations": actual.speculations,
        "ledger": ledger,
        "slot_capacity_audit": audit,
        "consistency": consistency,
    }


def _sample_path(filename: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples", filename)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Build and simulate a deterministic stage/task scheduler from a "
            "partitioned physical query plan."
        )
    )
    parser.add_argument(
        "--plan",
        default=_sample_path("physical_plan.json"),
        help="physical plan JSON (default: samples/physical_plan.json)",
    )
    parser.add_argument(
        "--stats",
        default=_sample_path("partition_stats.json"),
        help="partition statistics JSON (default: samples/partition_stats.json)",
    )
    parser.add_argument(
        "--slots",
        default=_sample_path("slots.json"),
        help="executor slot capacity JSON (default: samples/slots.json)",
    )
    parser.add_argument(
        "--events",
        default=_sample_path("events.json"),
        help="failure/slow-task event stream JSON (default: samples/events.json)",
    )
    parser.add_argument(
        "--output",
        help="also write the complete JSON result to this path",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="emit compact JSON instead of indented JSON",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="show a Python traceback for unexpected internal errors",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        plan_document, stats_document, slots_document, events_document = (
            load_input_documents(args.plan, args.stats, args.slots, args.events)
        )
        result = execute(
            plan_document, stats_document, slots_document, events_document
        )
    except InputValidationError as exc:
        payload = {"status": "error", "errors": exc.issues}
        print(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False),
            file=sys.stderr,
        )
        return 2
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        if args.debug:
            raise
        payload = {
            "status": "error",
            "errors": [
                issue(
                    "scheduler",
                    "internal_error",
                    f"{type(exc).__name__}: {exc}",
                )
            ],
        }
        print(
            json.dumps(payload, ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
        return 1

    if args.compact:
        rendered = json.dumps(
            result, ensure_ascii=False, separators=(",", ":")
        )
    else:
        rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        try:
            with open(args.output, "w", encoding="utf-8") as handle:
                handle.write(rendered)
                handle.write("\n")
        except OSError as exc:
            payload = {
                "status": "error",
                "errors": [
                    issue(
                        "output",
                        "output_write_error",
                        f"cannot write {args.output}: {exc}",
                    )
                ],
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
            return 1
    print(rendered)
    if (
        result.get("status") != "succeeded"
        or result.get("consistency", {}).get("status") != "consistent"
    ):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
