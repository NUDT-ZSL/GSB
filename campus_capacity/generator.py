"""Deterministic sample data generator.

The generated data deliberately contains a small number of recoverable
quality problems.  The evaluator must report them without rejecting all valid
teaching-week/time-slot buckets.
"""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any


DAILY_SLOTS = [
    {"id": "AM", "name": "上午", "start": "08:00", "end": "11:00", "minutes": 180},
    {"id": "PM", "name": "下午", "start": "13:00", "end": "16:00", "minutes": 180},
    {"id": "EVE", "name": "晚间", "start": "18:00", "end": "21:00", "minutes": 180},
]

BATCH_SIZE_BANDS = [
    {"id": "small", "name": "小规模", "min": 1, "max": 24},
    {"id": "medium", "name": "中规模", "min": 25, "max": 48},
    {"id": "large", "name": "大规模", "min": 49, "max": 96},
]

TYPE_DEFINITIONS = [
    {
        "id": "basic-python",
        "name": "Python 基础实验",
        "route": {
            "lab_room_id": "room-a",
            "compute_node_id": "node-2",
            "storage_volume_id": "vol-2",
        },
        "batch_size_range": [8, 72],
        "input_ratio": 0.55,
        "base_storage_gb": 4.0,
        "storage_gb_per_student": 1.6,
        "base_compute_gpu_hours": 0.8,
        "compute_gpu_hours_per_student": 0.85,
    },
    {
        "id": "data-analysis",
        "name": "数据分析课程项目",
        "route": {
            "lab_room_id": "room-b",
            "compute_node_id": "node-2",
            "storage_volume_id": "vol-2",
        },
        "batch_size_range": [8, 80],
        "input_ratio": 0.70,
        "base_storage_gb": 10.0,
        "storage_gb_per_student": 3.6,
        "base_compute_gpu_hours": 1.2,
        "compute_gpu_hours_per_student": 1.4,
    },
    {
        "id": "gpu-training",
        "name": "模型训练实验",
        "route": {
            "lab_room_id": "room-a",
            "compute_node_id": "node-1",
            "storage_volume_id": "vol-1",
        },
        "batch_size_range": [8, 64],
        "input_ratio": 0.60,
        "base_storage_gb": 35.0,
        "storage_gb_per_student": 14.0,
        "base_compute_gpu_hours": 6.0,
        "compute_gpu_hours_per_student": 4.0,
    },
    {
        "id": "embedded-lab",
        "name": "嵌入式综合实验",
        "route": {
            "lab_room_id": "room-b",
            "compute_node_id": "node-3",
            "storage_volume_id": "vol-3",
        },
        "batch_size_range": [8, 64],
        "input_ratio": 0.45,
        "base_storage_gb": 8.0,
        "storage_gb_per_student": 2.7,
        "base_compute_gpu_hours": 1.5,
        "compute_gpu_hours_per_student": 1.1,
    },
]


def _json_dump(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _resource(
    resource_id: str,
    kind: str,
    name: str,
    parent_id: str | None,
    spec: dict[str, Any],
    expansion_limit: dict[str, Any] | None,
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "id": resource_id,
        "kind": kind,
        "name": name,
        "parent_id": parent_id,
        "spec": spec,
    }
    if expansion_limit is not None:
        value["expansion_limit"] = expansion_limit
    return value


def _ledger_payload(seed: int) -> dict[str, Any]:
    resources = [
        _resource("campus-main", "campus", "示例校区", None, {}, {}),
        _resource(
            "room-a",
            "lab_room",
            "A 实验机房",
            "campus-main",
            {"seats": 60},
            {"seats": 20},
        ),
        _resource(
            "room-b",
            "lab_room",
            "B 实验机房",
            "campus-main",
            {"seats": 48},
            {"seats": 12},
        ),
        _resource(
            "node-1",
            "compute_node",
            "共享 GPU 节点 N1",
            "room-a",
            {"compute_gpu_hours_per_bin": 220},
            {"compute_gpu_hours_per_bin": 120},
        ),
        _resource(
            "node-2",
            "compute_node",
            "共享 CPU/GPU 节点 N2",
            "room-b",
            {"compute_gpu_hours_per_bin": 170},
            {"compute_gpu_hours_per_bin": 90},
        ),
        # This node intentionally lacks expansion_limit.  It can still be
        # evaluated at its specification limit.
        _resource(
            "node-3",
            "compute_node",
            "共享边缘节点 N3",
            "room-b",
            {"compute_gpu_hours_per_bin": 120},
            None,
        ),
        _resource(
            "vol-1",
            "storage_volume",
            "训练数据共享卷 V1",
            "room-a",
            {"storage_gb_per_bin": 1500},
            {"storage_gb_per_bin": 700},
        ),
        _resource(
            "vol-2",
            "storage_volume",
            "课程项目共享卷 V2",
            "room-b",
            {"storage_gb_per_bin": 850},
            {"storage_gb_per_bin": 400},
        ),
        # Duplicate ID with a conflicting specification.  The first declaration
        # is used provisionally so the rest of the forecast remains available.
        _resource(
            "vol-2",
            "storage_volume",
            "课程项目共享卷 V2（重复台账）",
            "room-b",
            {"storage_gb_per_bin": 900},
            {"storage_gb_per_bin": 450},
        ),
        # Parent intentionally points to a nonexistent room.
        _resource(
            "vol-3",
            "storage_volume",
            "嵌入式实验共享卷 V3",
            "room-missing",
            {"storage_gb_per_bin": 600},
            {"storage_gb_per_bin": 250},
        ),
    ]
    return {
        "schema_version": 1,
        "seed": seed,
        "campus": {"id": "campus-main", "name": "示例校区"},
        "teaching_weeks": {"min": 1, "max": 16},
        "daily_slots": DAILY_SLOTS,
        "batch_size_bands": BATCH_SIZE_BANDS,
        "resources": resources,
        "experiment_types": TYPE_DEFINITIONS,
    }


def _history_payload(seed: int) -> dict[str, Any]:
    rng = random.Random(seed + 1009)
    batches: list[dict[str, Any]] = []
    counter = 0
    sizes = [18, 26, 34, 42, 50, 58]
    durations = [120, 150, 180, 210]
    for week in range(1, 9):
        for slot_index, slot in enumerate(DAILY_SLOTS):
            for type_index, type_def in enumerate(TYPE_DEFINITIONS):
                counter += 1
                size = sizes[(week + slot_index * 2 + type_index * 3) % len(sizes)]
                size += (slot_index + type_index) % 5
                duration = durations[(week + slot_index + type_index) % len(durations)]
                true_storage = (
                    float(type_def["base_storage_gb"])
                    + float(type_def["storage_gb_per_student"]) * size
                )
                true_compute = (
                    float(type_def["base_compute_gpu_hours"])
                    + float(type_def["compute_gpu_hours_per_student"]) * size
                )
                storage_noise = 1.0 + rng.uniform(-0.035, 0.035)
                compute_noise = 1.0 + rng.uniform(-0.035, 0.035)
                storage = round(true_storage * storage_noise, 3)
                input_gb = round(storage * float(type_def["input_ratio"]), 3)
                output_gb = round(storage - input_gb, 3)
                batches.append(
                    {
                        "batch_id": f"H{counter:04d}",
                        "type_id": type_def["id"],
                        "week": week,
                        "slot": slot["id"],
                        "batch_size": size,
                        "duration_minutes": duration,
                        "input_gb": input_gb,
                        "output_gb": output_gb,
                        "compute_gpu_hours": round(true_compute * compute_noise, 3),
                    }
                )
    return {
        "schema_version": 1,
        "seed": seed,
        "history_weeks": {"min": 1, "max": 8},
        "batches": batches,
    }


def _plan_batch(
    plan_id: str,
    type_id: str,
    week: int,
    slot: str,
    batch_size: int,
    max_shift_weeks: int = 2,
) -> dict[str, Any]:
    return {
        "plan_id": plan_id,
        "type_id": type_id,
        "week": week,
        "slot": slot,
        "batch_size": batch_size,
        "duration_minutes": 180,
        "adjustment": {
            "max_shift_weeks": max_shift_weeks,
            "allowed_slots": ["AM", "PM", "EVE"],
            "max_split_parts": 2,
        },
    }


def _plan_payload() -> dict[str, Any]:
    batches = [
        _plan_batch("P-W09-AM-GPU-A", "gpu-training", 9, "AM", 42),
        _plan_batch("P-W09-AM-GPU-B", "gpu-training", 9, "AM", 40),
        _plan_batch("P-W09-PM-BASIC-A", "basic-python", 9, "PM", 56),
        _plan_batch("P-W09-EVE-DATA-A", "data-analysis", 9, "EVE", 50),
        _plan_batch("P-W10-AM-GPU-A", "gpu-training", 10, "AM", 44),
        _plan_batch("P-W10-PM-DATA-A", "data-analysis", 10, "PM", 52),
        _plan_batch("P-W10-PM-DATA-B", "data-analysis", 10, "PM", 50),
        _plan_batch("P-W10-PM-BASIC-A", "basic-python", 10, "PM", 54),
        _plan_batch("P-W11-AM-GPU-A", "gpu-training", 11, "AM", 46),
        _plan_batch("P-W11-PM-EMB-A", "embedded-lab", 11, "PM", 44),
        _plan_batch("P-W11-PM-EMB-B", "embedded-lab", 11, "PM", 42),
        _plan_batch("P-W11-EVE-DATA-A", "data-analysis", 11, "EVE", 54),
        _plan_batch("P-W11-EVE-DATA-B", "data-analysis", 11, "EVE", 52),
        _plan_batch("P-W12-AM-GPU-A", "gpu-training", 12, "AM", 48, 1),
        _plan_batch("P-W12-AM-GPU-B", "gpu-training", 12, "AM", 47, 1),
        _plan_batch("P-W12-AM-GPU-C", "gpu-training", 12, "AM", 45, 1),
        _plan_batch("P-W12-PM-BASIC-A", "basic-python", 12, "PM", 58),
        _plan_batch("P-W12-PM-BASIC-B", "basic-python", 12, "PM", 56),
        _plan_batch("P-W12-EVE-EMB-A", "embedded-lab", 12, "EVE", 46),
        _plan_batch("P-W13-AM-GPU-A", "gpu-training", 13, "AM", 50, 1),
        _plan_batch("P-W13-AM-GPU-B", "gpu-training", 13, "AM", 49, 1),
        _plan_batch("P-W13-PM-DATA-A", "data-analysis", 13, "PM", 56),
        _plan_batch("P-W13-PM-DATA-B", "data-analysis", 13, "PM", 54),
        _plan_batch("P-W13-EVE-EMB-A", "embedded-lab", 13, "EVE", 48),
        _plan_batch("P-W13-EVE-EMB-B", "embedded-lab", 13, "EVE", 46),
        _plan_batch("P-W14-AM-GPU-A", "gpu-training", 14, "AM", 52),
        _plan_batch("P-W14-PM-BASIC-A", "basic-python", 14, "PM", 60),
        _plan_batch("P-W14-EVE-DATA-A", "data-analysis", 14, "EVE", 58),
        _plan_batch("P-W15-AM-GPU-A", "gpu-training", 15, "AM", 54, 1),
        _plan_batch("P-W15-AM-GPU-B", "gpu-training", 15, "AM", 52, 1),
        _plan_batch("P-W15-PM-EMB-A", "embedded-lab", 15, "PM", 55, 1),
        _plan_batch("P-W15-PM-EMB-B", "embedded-lab", 15, "PM", 52, 1),
        _plan_batch("P-W15-EVE-BASIC-A", "basic-python", 15, "EVE", 62, 1),
        _plan_batch("P-W15-EVE-BASIC-B", "basic-python", 15, "EVE", 60, 1),
        _plan_batch("P-BAD-TYPE", "quantum-lab", 10, "AM", 30),
        _plan_batch("P-BAD-WEEK", "basic-python", 20, "AM", 40),
    ]
    return {
        "schema_version": 1,
        "cycle_id": "NEXT-CYCLE-2026H2",
        "description": "下一教学周期基线批次计划",
        "batches": batches,
    }


def _cost_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "currency": "CNY",
        "storage_expansion_cost_per_gb": 0.8,
        "compute_expansion_cost_per_gpu_hour": 1.4,
        "defer_cost_per_student_per_week": 1.2,
        "defer_cost_per_student_per_slot": 0.45,
        "split_cost_per_student": 0.25,
        "max_schedule_actions": 8,
        "max_scheme_results": 8,
        "optimizer_state_limit": 20000,
        "optimizer_bundle_limit": 512,
    }


def _change_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "change_id": "CR-2026H2-01",
        "description": "周 9 GPU 班扩员、周 10 数据分析增加并行班，并取消周 14 一个基础实验班",
        "operations": [
            {
                "op": "update",
                "plan_id": "P-W09-AM-GPU-A",
                "set": {"batch_size": 58},
            },
            {
                "op": "add_parallel_class",
                "source_plan_id": "P-W10-PM-DATA-A",
                "new_plan_id": "P-CHG-W10-PM-DATA-C",
                "week": 10,
                "slot": "PM",
                "batch_size": 50,
            },
            {"op": "remove", "plan_id": "P-W14-PM-BASIC-A"},
            # These two operations deliberately exercise structured errors while
            # the legal operations above and all unaffected buckets continue.
            {
                "op": "add_batch",
                "batch": _plan_batch("P-CHG-BAD-TYPE", "unknown-course", 11, "AM", 20),
            },
            {
                "op": "add_batch",
                "batch": _plan_batch("P-CHG-BAD-WEEK", "basic-python", 20, "AM", 20),
            },
        ],
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate_samples(output_dir: str | Path, seed: int = 20261130) -> dict[str, Any]:
    """Write the fixed-seed data set and return its manifest."""

    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    payloads = {
        "ledger.json": _ledger_payload(seed),
        "history.json": _history_payload(seed),
        "plan.json": _plan_payload(),
        "costs.json": _cost_payload(),
        "change_request.json": _change_payload(),
    }
    for filename, payload in payloads.items():
        _json_dump(directory / filename, payload)

    manifest = {
        "schema_version": 1,
        "seed": seed,
        "files": {
            filename: _sha256(directory / filename)
            for filename in sorted(payloads)
        },
        "generation_command": (
            f"python3 main.py generate --output-dir {directory.as_posix()} --seed {seed}"
        ),
    }
    _json_dump(directory / "manifest.json", manifest)
    return manifest
