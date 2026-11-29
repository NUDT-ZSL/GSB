"""Deterministic sample and boundary-fixture generation."""

from __future__ import annotations

import hashlib
import random
import shutil
from copy import deepcopy
from pathlib import Path
from typing import Any

from .util import canonical_json, read_json, write_json


DEFAULT_SEED = 20261130
FORMAT_VERSION = 1

VIEW_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "mv_course_type",
        "description": "课程与实验类型的结束会话计数及耗材汇总",
        "freshness_tolerance_sec": 900,
        "cost_weight": 1.0,
        "refresh_budget": 5.0,
        "sql": """SELECT
  s.course_id AS course_id,
  s.experiment_type AS experiment_type,
  COUNT(*) AS session_count,
  SUM(s.consumable) AS consumable_sum,
  AVG(s.consumable) AS consumable_avg
FROM lab_sessions s
JOIN dim_course c ON c.course_id = s.course_id
WHERE c.enabled = 1
  AND s.end_ts IS NOT NULL
  AND s.status IN ('completed', 'aborted')
GROUP BY s.course_id, s.experiment_type""",
    },
    {
        "name": "mv_time_slot",
        "description": "按小时时段、课程与实验类型聚合的完成会话",
        "freshness_tolerance_sec": 600,
        "cost_weight": 2.0,
        "refresh_budget": 8.0,
        "sql": """SELECT
  strftime('%Y-%m-%dT%H:00:00', s.start_ts) AS time_bucket,
  s.course_id AS course_id,
  s.experiment_type AS experiment_type,
  COUNT(*) AS session_count,
  SUM(s.consumable) AS consumable_sum,
  AVG(s.consumable) AS consumable_avg
FROM lab_sessions s
JOIN dim_course c ON c.course_id = s.course_id
WHERE c.enabled = 1
  AND s.end_ts IS NOT NULL
  AND s.status = 'completed'
GROUP BY strftime('%Y-%m-%dT%H:00:00', s.start_ts), s.course_id, s.experiment_type""",
    },
    {
        "name": "mv_lab_neighbor",
        "description": "实验台近邻组、实验台与运行状态的会话计数及耗材汇总",
        "freshness_tolerance_sec": 1200,
        "cost_weight": 1.5,
        "refresh_budget": 4.5,
        "sql": """SELECT
  l.neighbor_group AS lab_neighbor,
  s.lab_id AS lab_id,
  s.status AS status,
  COUNT(*) AS session_count,
  SUM(s.consumable) AS consumable_sum,
  AVG(s.consumable) AS consumable_avg
FROM lab_sessions s
JOIN dim_course c ON c.course_id = s.course_id
JOIN dim_lab l ON l.lab_id = s.lab_id
WHERE c.enabled = 1
  AND l.enabled = 1
  AND s.end_ts IS NOT NULL
GROUP BY l.neighbor_group, s.lab_id, s.status""",
    },
]


COURSES = [
    {"course_id": "C001", "course_name": "大学物理实验", "department": "物理系", "enabled": 1},
    {"course_id": "C002", "course_name": "程序设计实验", "department": "计算机系", "enabled": 1},
    {"course_id": "C003", "course_name": "分子生物实验", "department": "生物系", "enabled": 1},
    {"course_id": "C004", "course_name": "分析化学实验", "department": "化学系", "enabled": 1},
]

LABS = [
    {"lab_id": "L01", "room": "A-101", "lab_kind": "光学", "neighbor_group": "N-A", "enabled": 1},
    {"lab_id": "L02", "room": "A-103", "lab_kind": "电学", "neighbor_group": "N-A", "enabled": 1},
    {"lab_id": "L03", "room": "A-105", "lab_kind": "力学", "neighbor_group": "N-A", "enabled": 1},
    {"lab_id": "L04", "room": "B-201", "lab_kind": "计算", "neighbor_group": "N-B", "enabled": 1},
    {"lab_id": "L05", "room": "B-203", "lab_kind": "网络", "neighbor_group": "N-B", "enabled": 1},
    {"lab_id": "L06", "room": "B-205", "lab_kind": "嵌入式", "neighbor_group": "N-B", "enabled": 1},
    {"lab_id": "L07", "room": "C-301", "lab_kind": "显微", "neighbor_group": "N-C", "enabled": 1},
    {"lab_id": "L08", "room": "C-303", "lab_kind": "离心", "neighbor_group": "N-C", "enabled": 1},
]

EXPERIMENT_TYPES = ["基础实验", "设计实验", "综合实验"]
SESSION_FIELDS = [
    "session_id",
    "student_id",
    "course_id",
    "lab_id",
    "experiment_type",
    "start_ts",
    "end_ts",
    "status",
    "consumable",
    "grade_mark",
    "event_ts",
]


def _session_row(**values: Any) -> dict[str, Any]:
    row = {field: None for field in SESSION_FIELDS}
    row.update(values)
    row["consumable"] = round(float(row["consumable"]), 3)
    return row


def _copy_with(row: dict[str, Any], event_ts: str, **changes: Any) -> dict[str, Any]:
    updated = deepcopy(row)
    updated.update(changes)
    updated["event_ts"] = event_ts
    updated["consumable"] = round(float(updated["consumable"]), 3)
    return updated


def _minute_time(hour: int, minute: int) -> tuple[int, int]:
    total = hour * 60 + minute
    return total // 60, total % 60


def build_regular_samples(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    rng = random.Random(seed)
    courses = deepcopy(COURSES)
    labs = deepcopy(LABS)
    view_defs = deepcopy(VIEW_DEFINITIONS)

    sessions: list[dict[str, Any]] = []
    for index in range(84):
        course = courses[index % len(courses)]
        lab = labs[(index * 3 + index // 7) % len(labs)]
        experiment_type = EXPERIMENT_TYPES[(index * 2 + index // 5) % len(EXPERIMENT_TYPES)]
        minute_of_day = 8 * 60 + index * 8
        hour, minute = _minute_time(minute_of_day // 60, minute_of_day % 60)
        start_ts = f"2026-03-02T{hour:02d}:{minute:02d}:00"
        status = rng.choices(
            ["completed", "aborted", "running", "not_started"],
            weights=[70, 8, 14, 8],
            k=1,
        )[0]
        end_hour, end_minute = _minute_time(hour, minute + 50)
        if end_hour > 23:
            end_hour, end_minute = 23, 59
        end_ts = f"2026-03-02T{end_hour:02d}:{end_minute:02d}:00"
        if status in {"running", "not_started"}:
            end_ts = None
        elif index % 29 == 0:
            end_ts = None
        grade_mark = None
        if status in {"completed", "aborted"}:
            grade_mark = rng.choice(["A", "B", "C", "PASS", "FAIL"])
        event_ts = end_ts or start_ts
        sessions.append(
            _session_row(
                session_id=f"S{index + 1:04d}",
                student_id=f"ST{index // 3 + 1:03d}",
                course_id=course["course_id"],
                lab_id=lab["lab_id"],
                experiment_type=experiment_type,
                start_ts=start_ts,
                end_ts=end_ts,
                status=status,
                consumable=round(rng.uniform(2.0, 96.0), 3),
                grade_mark=grade_mark,
                event_ts=event_ts,
            )
        )

    completed = [
        row
        for row in sessions
        if row["status"] == "completed" and row["end_ts"] is not None
    ]
    if not completed:
        raise RuntimeError("sample generation produced no completed sessions")

    def completed_at(index: int) -> dict[str, Any]:
        return completed[index % len(completed)]

    batches: list[dict[str, Any]] = []
    queries: list[dict[str, Any]] = []

    def batch(
        batch_id: str,
        logical_ts: str,
        operations: list[dict[str, Any]],
    ) -> None:
        for op_seq, operation in enumerate(operations, start=1):
            operation["op_seq"] = op_seq
        batches.append(
            {
                "batch_id": batch_id,
                "logical_ts": logical_ts,
                "operations": operations,
            }
        )

    def operation(session: dict[str, Any]) -> dict[str, Any]:
        return {"op": "upsert", "session_id": session["session_id"], "session": session}

    target_b01 = completed_at(0)
    row_b01 = _copy_with(
        target_b01,
        "2026-03-03T08:50:00",
        consumable=target_b01["consumable"] + 7.5,
        grade_mark="A",
    )
    batch("B01", "2026-03-03T09:15:00", [operation(row_b01)])
    queries.append(
        {
            "query_id": "Q01",
            "at_batch": "B01",
            "at_ts": "2026-03-03T09:15:00",
            "group_by": ["course_id", "experiment_type"],
            "metrics": ["session_count", "consumable_sum", "consumable_avg"],
            "filters": {
                "course_id": [target_b01["course_id"]],
                "experiment_type": [target_b01["experiment_type"]],
            },
        }
    )

    group_targets: dict[tuple[str, str], dict[str, Any]] = {}
    for row in completed[2:]:
        group_targets.setdefault((row["course_id"], row["experiment_type"]), row)
        if len(group_targets) == 6:
            break
    b02_targets = list(group_targets.values())
    b02_operations: list[dict[str, Any]] = []
    for row in b02_targets:
        b02_operations.append(
            operation(
                _copy_with(
                    row,
                    "2026-03-03T09:50:00",
                    consumable=row["consumable"] + 4.0,
                )
            )
        )
    duplicate_target = b02_targets[0]
    b02_operations.append(
        operation(
            _copy_with(
                duplicate_target,
                "2026-03-03T09:51:00",
                consumable=duplicate_target["consumable"] + 1.0,
            )
        )
    )
    b02_operations.append(
        operation(
            _copy_with(
                duplicate_target,
                "2026-03-03T09:52:00",
                consumable=duplicate_target["consumable"] + 9.0,
            )
        )
    )
    batch("B02", "2026-03-03T10:00:00", b02_operations)
    queries.append(
        {
            "query_id": "Q02",
            "at_batch": "B02",
            "at_ts": "2026-03-03T12:30:00",
            "group_by": ["course_id"],
            "metrics": ["session_count", "consumable_sum", "consumable_avg"],
            "filters": {},
        }
    )
    queries.append(
        {
            "query_id": "Q03",
            "at_batch": "B02",
            "at_ts": "2026-03-03T12:30:00",
            "group_by": ["course_id", "experiment_type"],
            "metrics": ["session_count", "consumable_sum", "consumable_avg"],
            "filters": {
                "course_id": [duplicate_target["course_id"]],
                "experiment_type": [duplicate_target["experiment_type"]],
            },
        }
    )

    target_b03 = completed_at(24)
    time_bucket = target_b03["start_ts"][:13] + ":00:00"
    row_b03 = _copy_with(
        target_b03,
        "2026-03-03T10:55:00",
        consumable=target_b03["consumable"] + 2.0,
    )
    batch("B03", "2026-03-03T11:00:00", [operation(row_b03)])
    queries.append(
        {
            "query_id": "Q04",
            "at_batch": "B03",
            "at_ts": "2026-03-03T11:00:00",
            "group_by": ["time_bucket", "course_id", "experiment_type"],
            "metrics": ["session_count", "consumable_sum", "consumable_avg"],
            "filters": {
                "course_id": [target_b03["course_id"]],
                "experiment_type": [target_b03["experiment_type"]],
            },
            "time_range": {"start": time_bucket, "end": time_bucket},
        }
    )

    target_b04 = completed_at(36)
    new_lab = next(lab for lab in labs if lab["lab_id"] != target_b04["lab_id"])
    row_b04 = _copy_with(
        target_b04,
        "2026-03-03T12:50:00",
        lab_id=new_lab["lab_id"],
        consumable=target_b04["consumable"] + 3.0,
    )
    stale_target = completed_at(37)
    stale_row = _copy_with(
        stale_target,
        "2026-03-01T00:00:00",
        consumable=stale_target["consumable"] + 1000.0,
    )
    batch("B04", "2026-03-03T13:00:00", [operation(row_b04), operation(stale_row)])
    queries.append(
        {
            "query_id": "Q05",
            "at_batch": "B04",
            "at_ts": "2026-03-03T13:30:00",
            "group_by": ["lab_neighbor", "lab_id", "status"],
            "metrics": ["session_count", "consumable_sum", "consumable_avg"],
            "filters": {
                "lab_id": [new_lab["lab_id"]],
                "status": ["completed"],
            },
        }
    )

    target_b05a = completed_at(48)
    target_b05b = completed_at(49)
    row_b05a = _copy_with(
        target_b05a,
        "2026-03-03T13:50:00",
        status="completed",
        end_ts=None,
        consumable=target_b05a["consumable"] + 1.5,
    )
    row_b05b = _copy_with(
        target_b05b,
        "2026-03-03T13:51:00",
        status="not_started",
        end_ts=None,
        grade_mark=None,
    )
    batch("B05", "2026-03-03T14:00:00", [operation(row_b05a), operation(row_b05b)])
    queries.append(
        {
            "query_id": "Q06",
            "at_batch": "B05",
            "at_ts": "2026-03-03T14:00:00",
            "group_by": ["course_id", "lab_id", "status"],
            "metrics": ["session_count", "consumable_avg"],
            "filters": {},
        }
    )

    target_b06 = completed_at(55)
    identical_replay = deepcopy(target_b06)
    new_lab_b06 = next(lab for lab in labs if lab["lab_id"] != target_b06["lab_id"])
    row_b06 = _copy_with(
        target_b06,
        "2026-03-03T14:50:00",
        lab_id=new_lab_b06["lab_id"],
    )
    batch(
        "B06",
        "2026-03-03T15:00:00",
        [operation(identical_replay), operation(row_b06)],
    )
    untouched = next(
        row
        for row in completed
        if (row["course_id"], row["experiment_type"])
        != (target_b06["course_id"], target_b06["experiment_type"])
    )
    queries.append(
        {
            "query_id": "Q07",
            "at_batch": "B06",
            "at_ts": "2026-03-03T15:00:00",
            "group_by": ["course_id", "experiment_type"],
            "metrics": ["session_count", "consumable_sum", "consumable_avg"],
            "filters": {
                "course_id": [untouched["course_id"]],
                "experiment_type": [untouched["experiment_type"]],
            },
        }
    )

    return {
        "seed": seed,
        "base_as_of": "2026-03-02T23:00:00",
        "courses": courses,
        "labs": labs,
        "views": view_defs,
        "sessions": sessions,
        "batches": batches,
        "queries": queries,
        "boundary": _build_boundary_cases(),
    }


def _build_boundary_cases() -> dict[str, Any]:
    boundary_courses = [
        {"course_id": "C1", "course_name": "边界课程一", "department": "测试", "enabled": 1},
        {"course_id": "C2", "course_name": "边界课程二", "department": "测试", "enabled": 1},
        {"course_id": "C3", "course_name": "边界课程三", "department": "测试", "enabled": 1},
    ]
    boundary_labs = [
        {"lab_id": "L1", "room": "T-1", "lab_kind": "测试", "neighbor_group": "N1", "enabled": 1},
        {"lab_id": "L2", "room": "T-2", "lab_kind": "测试", "neighbor_group": "N2", "enabled": 1},
        {"lab_id": "L3", "room": "T-3", "lab_kind": "测试", "neighbor_group": "N3", "enabled": 1},
    ]

    def row(
        session_id: str,
        course_id: str,
        experiment_type: str,
        lab_id: str,
        start_ts: str,
        end_ts: str | None,
        status: str,
        consumable: float,
        event_ts: str,
    ) -> dict[str, Any]:
        return _session_row(
            session_id=session_id,
            student_id=f"BST-{session_id}",
            course_id=course_id,
            lab_id=lab_id,
            experiment_type=experiment_type,
            start_ts=start_ts,
            end_ts=end_ts,
            status=status,
            consumable=consumable,
            grade_mark="PASS" if status in {"completed", "aborted"} else None,
            event_ts=event_ts,
        )

    initial = [
        row("BD-S1", "C1", "T1", "L1", "2026-04-01T09:05:00", "2026-04-01T09:55:00", "completed", 10, "2026-04-01T08:00:00"),
        row("BD-S2", "C3", "T3", "L3", "2026-04-01T11:05:00", "2026-04-01T11:55:00", "completed", 5, "2026-04-01T10:00:00"),
        row("BD-S3", "C1", "T3", "L1", "2026-04-01T12:05:00", None, "not_started", 7, "2026-04-01T11:00:00"),
        row("BD-S4", "C2", "T1", "L2", "2026-04-01T13:05:00", "2026-04-01T13:55:00", "running", 8, "2026-04-01T12:00:00"),
        row("BD-S5", "C3", "T2", "L3", "2026-04-01T14:05:00", "2026-04-01T14:55:00", "completed", 12, "2026-04-01T14:00:00"),
        row("BD-S6", "C3", "T2", "L3", "2026-04-01T15:05:00", "2026-04-01T15:55:00", "completed", 13, "2026-04-01T15:00:00"),
        row("BD-S7", "C1", "T1", "L1", "2026-04-01T16:05:00", None, "completed", 14, "2026-04-01T15:30:00"),
        row("BD-S8", "C1", "T2", "L1", "2026-04-01T17:05:00", "2026-04-01T17:55:00", "completed", 16, "2026-04-01T16:30:00"),
        row("BD-S9", "C2", "T2", "L2", "2026-04-01T18:05:00", "2026-04-01T18:55:00", "aborted", 17, "2026-04-01T17:30:00"),
    ]
    initial_by_id = {session["session_id"]: session for session in initial}

    ops: list[dict[str, Any]] = []

    def op(session: dict[str, Any]) -> None:
        ops.append({"op": "upsert", "session_id": session["session_id"], "session": session})

    op(
        _copy_with(
            initial_by_id["BD-S1"],
            "2026-04-01T10:00:00",
            course_id="C2",
            experiment_type="T2",
            lab_id="L2",
            start_ts="2026-04-01T10:05:00",
            end_ts="2026-04-01T10:55:00",
            consumable=20,
        )
    )
    op(
        _copy_with(
            initial_by_id["BD-S2"],
            "2026-04-01T11:59:00",
            status="not_started",
            end_ts=None,
            consumable=6,
            grade_mark=None,
        )
    )
    op(
        _copy_with(
            initial_by_id["BD-S3"],
            "2026-04-01T12:30:00",
            status="completed",
            end_ts="2026-04-01T12:55:00",
            consumable=7.5,
            grade_mark="PASS",
        )
    )
    op(
        _copy_with(
            initial_by_id["BD-S4"],
            "2026-04-01T13:20:00",
            status="completed",
            consumable=9,
            grade_mark="PASS",
        )
    )
    op(
        _copy_with(
            initial_by_id["BD-S4"],
            "2026-04-01T13:25:00",
            status="completed",
            consumable=11,
            grade_mark="PASS",
        )
    )
    op(
        _copy_with(
            initial_by_id["BD-S5"],
            "2026-03-30T00:00:00",
            course_id="C1",
            experiment_type="T1",
            lab_id="L1",
            consumable=999,
        )
    )
    op(deepcopy(initial_by_id["BD-S6"]))
    op(
        _copy_with(
            initial_by_id["BD-S7"],
            "2026-04-01T16:20:00",
            consumable=15,
        )
    )
    op(
        _copy_with(
            initial_by_id["BD-S8"],
            "2026-04-01T17:20:00",
            lab_id="L3",
        )
    )
    op(
        _copy_with(
            initial_by_id["BD-S9"],
            "2026-04-01T18:20:00",
            consumable=18,
        )
    )
    for op_seq, operation in enumerate(ops, start=1):
        operation["op_seq"] = op_seq

    expected_groups = {
        "mv_course_type": [
            {"course_id": "C1", "experiment_type": "T1"},
            {"course_id": "C2", "experiment_type": "T2"},
            {"course_id": "C3", "experiment_type": "T3"},
            {"course_id": "C1", "experiment_type": "T3"},
            {"course_id": "C2", "experiment_type": "T1"},
            {"course_id": "C1", "experiment_type": "T2"},
        ],
        "mv_time_slot": [
            {"time_bucket": "2026-04-01T09:00:00", "course_id": "C1", "experiment_type": "T1"},
            {"time_bucket": "2026-04-01T10:00:00", "course_id": "C2", "experiment_type": "T2"},
            {"time_bucket": "2026-04-01T11:00:00", "course_id": "C3", "experiment_type": "T3"},
            {"time_bucket": "2026-04-01T12:00:00", "course_id": "C1", "experiment_type": "T3"},
            {"time_bucket": "2026-04-01T13:00:00", "course_id": "C2", "experiment_type": "T1"},
            {"time_bucket": "2026-04-01T17:00:00", "course_id": "C1", "experiment_type": "T2"},
        ],
        "mv_lab_neighbor": [
            {"lab_neighbor": "N1", "lab_id": "L1", "status": "completed"},
            {"lab_neighbor": "N2", "lab_id": "L2", "status": "completed"},
            {"lab_neighbor": "N3", "lab_id": "L3", "status": "completed"},
            {"lab_neighbor": "N2", "lab_id": "L2", "status": "running"},
            {"lab_neighbor": "N2", "lab_id": "L2", "status": "aborted"},
        ],
    }
    expected_sources = {
        "mv_course_type": {
            canonical_json({"course_id": "C1", "experiment_type": "T1"}): ["BD-S1"],
            canonical_json({"course_id": "C2", "experiment_type": "T2"}): ["BD-S1", "BD-S9"],
            canonical_json({"course_id": "C3", "experiment_type": "T3"}): ["BD-S2"],
            canonical_json({"course_id": "C1", "experiment_type": "T3"}): ["BD-S3"],
            canonical_json({"course_id": "C2", "experiment_type": "T1"}): ["BD-S4"],
            canonical_json({"course_id": "C1", "experiment_type": "T2"}): ["BD-S8"],
        },
        "mv_time_slot": {
            canonical_json({"time_bucket": "2026-04-01T09:00:00", "course_id": "C1", "experiment_type": "T1"}): ["BD-S1"],
            canonical_json({"time_bucket": "2026-04-01T10:00:00", "course_id": "C2", "experiment_type": "T2"}): ["BD-S1"],
            canonical_json({"time_bucket": "2026-04-01T11:00:00", "course_id": "C3", "experiment_type": "T3"}): ["BD-S2"],
            canonical_json({"time_bucket": "2026-04-01T12:00:00", "course_id": "C1", "experiment_type": "T3"}): ["BD-S3"],
            canonical_json({"time_bucket": "2026-04-01T13:00:00", "course_id": "C2", "experiment_type": "T1"}): ["BD-S4"],
            canonical_json({"time_bucket": "2026-04-01T17:00:00", "course_id": "C1", "experiment_type": "T2"}): ["BD-S8"],
        },
        "mv_lab_neighbor": {
            canonical_json({"lab_neighbor": "N1", "lab_id": "L1", "status": "completed"}): ["BD-S1", "BD-S3", "BD-S8"],
            canonical_json({"lab_neighbor": "N2", "lab_id": "L2", "status": "completed"}): ["BD-S1", "BD-S4"],
            canonical_json({"lab_neighbor": "N3", "lab_id": "L3", "status": "completed"}): ["BD-S2", "BD-S8"],
            canonical_json({"lab_neighbor": "N2", "lab_id": "L2", "status": "running"}): ["BD-S4"],
            canonical_json({"lab_neighbor": "N2", "lab_id": "L2", "status": "aborted"}): ["BD-S9"],
        },
    }
    return {
        "case_id": "boundary_group_changes_v1",
        "courses": boundary_courses,
        "labs": boundary_labs,
        "initial_sessions": initial,
        "batch": {
            "batch_id": "BD-B01",
            "logical_ts": "2026-04-01T20:00:00",
            "operations": ops,
        },
        "expected_affected_groups": expected_groups,
        "expected_sources": expected_sources,
        "expected_deduped": [
            {
                "session_id": "BD-S4",
                "op_seq": 4,
                "reason": "DUPLICATE_IN_BATCH",
            },
            {
                "session_id": "BD-S5",
                "op_seq": 6,
                "reason": "STALE_OUT_OF_ORDER",
            },
            {
                "session_id": "BD-S6",
                "op_seq": 7,
                "reason": "IDENTICAL_REPLAY",
            },
        ],
    }


def generate_sample_directory(
    sample_dir: str | Path,
    seed: int = DEFAULT_SEED,
    *,
    reset: bool = False,
) -> dict[str, Any]:
    target = Path(sample_dir)
    if target.exists() and reset:
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    data = build_regular_samples(seed)

    files = {
        "courses.json": data["courses"],
        "labs.json": data["labs"],
        "views.json": data["views"],
        "sessions.json": data["sessions"],
        "updates.json": data["batches"],
        "queries.json": data["queries"],
        "boundary_cases.json": data["boundary"],
    }
    for filename, value in files.items():
        write_json(target / filename, value)

    sql_lines = [
        "-- Generated view definitions. Materialized tables are maintained by lab_ops.",
        "",
    ]
    for view in data["views"]:
        sql_lines.extend(
            [
                f"-- {view['name']}: {view['description']}",
                f"-- tolerance={view['freshness_tolerance_sec']}s "
                f"cost_weight={view['cost_weight']} budget={view['refresh_budget']}",
                f"CREATE VIEW {view['name']}_source AS",
                view["sql"].strip() + ";",
                "",
            ]
        )
    (target / "views.sql").write_text("\n".join(sql_lines), encoding="utf-8")

    hashes: dict[str, str] = {}
    for filename in sorted(list(files) + ["views.sql"]):
        hashes[filename] = hashlib.sha256((target / filename).read_bytes()).hexdigest()
    fingerprint = hashlib.sha256(
        canonical_json({"seed": seed, "format_version": FORMAT_VERSION, "files": hashes}).encode(
            "utf-8"
        )
    ).hexdigest()
    manifest = {
        "format_version": FORMAT_VERSION,
        "seed": seed,
        "fingerprint": fingerprint,
        "base_as_of": data["base_as_of"],
        "files": hashes,
    }
    write_json(target / "manifest.json", manifest)
    return manifest


def load_sample_directory(sample_dir: str | Path) -> dict[str, Any]:
    target = Path(sample_dir)
    required = [
        "manifest.json",
        "courses.json",
        "labs.json",
        "views.json",
        "sessions.json",
        "updates.json",
        "queries.json",
        "boundary_cases.json",
    ]
    missing = [name for name in required if not (target / name).is_file()]
    if missing:
        raise FileNotFoundError(
            f"sample directory {target} is incomplete; missing: {', '.join(missing)}"
        )
    manifest = read_json(target / "manifest.json")
    return {
        "manifest": manifest,
        "base_as_of": manifest["base_as_of"],
        "courses": read_json(target / "courses.json"),
        "labs": read_json(target / "labs.json"),
        "views": read_json(target / "views.json"),
        "sessions": read_json(target / "sessions.json"),
        "batches": read_json(target / "updates.json"),
        "queries": read_json(target / "queries.json"),
        "boundary": read_json(target / "boundary_cases.json"),
        "fingerprint": manifest["fingerprint"],
    }
