"""预测-回滚内核编排：输入目录 -> 固定字段顺序的结构化结果字典。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import constants as C
from .gaps import build_holes
from .judge import judge_completion
from .loader import load_scenario, validate_commands
from .predictor import predict_student
from .residuals import compare_replay_consistency, compute_residuals
from .rollback import build_rollback_ledger, replay_full
from .io_utils import sha256_file


def _student_ids(scenario: dict[str, Any], validation: dict[str, Any]) -> list[str]:
    ids: set[str] = set(validation["accepted_by_student"].keys())
    for command in scenario["raw_commands"]:
        if isinstance(command, dict) and isinstance(command.get("student_id"), str):
            ids.add(command["student_id"])
    for snapshot in scenario["snapshots"]:
        ids.add(str(snapshot["student_id"]))
    for event in scenario["network"].get("events", []):
        if isinstance(event, dict) and isinstance(event.get("student_id"), str):
            ids.add(event["student_id"])
    roster = {member["student_id"] for member in scenario["level"]["students"]}
    ids |= roster
    return sorted(ids)


def _build_replay_error(
    student_id: str, consistency: dict[str, Any]
) -> dict[str, Any]:
    first = consistency["first_inconsistency"]
    worst = consistency["worst"]
    return {
        "code": C.CODE_REPLAY,
        "student_id": student_id,
        "limit_deg": consistency["replay_tol_deg"],
        "confirmation_count": consistency["confirmation_count"],
        "inconsistent_count": consistency["inconsistent_count"],
        "first_inconsistency": first,
        "worst": worst,
        "message": (
            f"学员 {student_id} 回滚重演轨迹与权威轨迹在 tick "
            f"{first['tick']} 字段 {first['field']} 首次不一致，"
            f"最大偏差 {first['abs_delta_deg']} 度超过容差 "
            f"{consistency['replay_tol_deg']} 度"
        ),
    }


def run_kernel(input_dir: str | Path) -> dict[str, Any]:
    """运行完整内核，返回可直接序列化的结果字典（字段顺序固定）。"""
    scenario = load_scenario(input_dir)
    level = scenario["level"]
    directory = scenario["input_dir"]
    validation = validate_commands(level, scenario["raw_commands"])

    roster_names = {
        member["student_id"]: member["name"] for member in level["students"]
    }
    start_tick = level["time_window"]["start_tick"]
    end_tick = level["time_window"]["end_tick"]
    short_max = int(level["gap_policy"]["short_hole_max_length"])

    snapshots_by_student: dict[str, list[dict[str, Any]]] = {}
    for snapshot in scenario["snapshots"]:
        snapshots_by_student.setdefault(str(snapshot["student_id"]), []).append(snapshot)

    rejection_counts = {code: 0 for code in C.REJECTION_CODES}
    for entry in validation["rejections"]:
        rejection_counts[entry["code"]] = rejection_counts.get(entry["code"], 0) + 1
    rejected_by_code = {
        code: [entry for entry in validation["rejections"] if entry["code"] == code]
        for code in C.REJECTION_CODES
    }

    event_type_counts = {"latency": 0, "loss_interval": 0, "snapshot_arrival": 0}
    for event in scenario["network"].get("events", []):
        if isinstance(event, dict) and event.get("type") in event_type_counts:
            event_type_counts[event["type"]] += 1

    student_results: list[dict[str, Any]] = []
    consistency_summary: list[dict[str, Any]] = []
    replay_errors_all: list[dict[str, Any]] = []
    network_holes: list[dict[str, Any]] = []
    disposition_counts = {
        C.HOLE_WAITING: 0,
        C.HOLE_FILLED: 0,
        C.HOLE_DOWNGRADED: 0,
    }
    completed_count = 0
    residual_exceed_students = 0
    replay_error_students = 0

    for student_id in _student_ids(scenario, validation):
        commands = validation["accepted_by_student"].get(student_id, [])
        auth_snapshots = snapshots_by_student.get(student_id, [])

        holes = build_holes(
            scenario["network"], student_id, start_tick, end_tick, short_max
        )
        prediction = predict_student(level, student_id, commands, holes)
        replay = replay_full(level, commands)
        ledger = build_rollback_ledger(
            level, student_id, scenario["network"], auth_snapshots, commands
        )
        residuals = compute_residuals(
            level, prediction["trajectory"], auth_snapshots
        )
        consistency = compare_replay_consistency(
            level, replay["trajectory"], auth_snapshots
        )
        completion = judge_completion(level, auth_snapshots)

        student_replay_errors: list[dict[str, Any]] = []
        if not consistency["all_consistent"]:
            error = _build_replay_error(student_id, consistency)
            student_replay_errors.append(error)
            replay_errors_all.append(error)
            replay_error_students += 1

        for hole in holes:
            network_holes.append(hole)
            disposition_counts[hole["disposition"]] = (
                disposition_counts.get(hole["disposition"], 0) + 1
            )

        if completion["completed"]:
            completed_count += 1
        if residuals["exceed_periods"]:
            residual_exceed_students += 1

        consistency_summary.append(
            {
                "student_id": student_id,
                "all_consistent": consistency["all_consistent"],
                "confirmation_count": consistency["confirmation_count"],
                "inconsistent_count": consistency["inconsistent_count"],
                "first_inconsistency": consistency["first_inconsistency"],
                "worst": consistency["worst"],
                "replay_error": bool(student_replay_errors),
            }
        )

        student_results.append(
            {
                "student_id": student_id,
                "name": roster_names.get(student_id, student_id),
                "accepted_command_count": len(commands),
                "accepted_commands": commands,
                "holes": holes,
                "prediction_trajectory": prediction["trajectory"],
                "replay_trajectory": replay["trajectory"],
                "rollback_ledger": ledger,
                "residuals": residuals,
                "consistency": consistency,
                "completion": completion,
                "replay_errors": student_replay_errors,
            }
        )

    total_students = len(student_results)
    summary = {
        "student_count": total_students,
        "command_total": len(scenario["raw_commands"]),
        "command_accepted": len(validation["accepted"]),
        "commands_with_rejections": len(validation["rejected_indexes"]),
        "rejection_entries": len(validation["rejections"]),
        "rejection_counts": rejection_counts,
        "hole_total": len(network_holes),
        "hole_disposition_counts": disposition_counts,
        "completed_count": completed_count,
        "not_completed_count": total_students - completed_count,
        "replay_error_student_count": replay_error_students,
        "residual_exceed_student_count": residual_exceed_students,
        "all_consistency_students": sum(
            1 for item in consistency_summary if item["all_consistent"]
        ),
    }

    input_files = [
        {"file": name, "sha256": sha256_file(directory / name)}
        for name in C.INPUT_FILES
    ]

    return {
        "schema": C.RESULT_SCHEMA,
        "kernel": {"name": C.KERNEL_NAME, "version": C.KERNEL_VERSION},
        "run": {
            "seed": scenario["seed"],
            "input_dir": str(directory.resolve()),
            "input_files": input_files,
            "deterministic": True,
        },
        "level": level,
        "summary": summary,
        "rejections": validation["rejections"],
        "rejected_commands_by_code": rejected_by_code,
        "network_report": {
            "latency_tiers": scenario["network"].get("latency_tiers", []),
            "event_type_counts": event_type_counts,
            "holes": network_holes,
        },
        "consistency_summary": consistency_summary,
        "replay_errors": replay_errors_all,
        "students": student_results,
    }
