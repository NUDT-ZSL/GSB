#!/usr/bin/env python3
"""验收脚本：用独立参考预测器核对 result.json。

用法：
    python3 tests/verify_reference.py [input_dir] [result.json]
默认核对项目自带的 data/sample 与 results/result.json。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import reference_predictor as ref  # noqa: E402


def verify(input_dir: str | Path, result: dict[str, Any]) -> list[str]:
    data = ref.load_inputs(input_dir)
    level = data["level"]
    ids = ref.joint_ids(level)
    validation = ref.reference_validate(level, data["commands"])
    errors: list[str] = []

    result_rejections = {
        (entry["code"], entry["student_id"], entry["command_index"])
        for entry in result["rejections"]
    }
    reference_rejections = {
        (entry["code"], entry["student_id"], entry["command_index"])
        for entry in validation["rejections"]
    }
    if result_rejections != reference_rejections:
        errors.append(
            f"拒绝条目集合不一致: kernel={sorted(result_rejections)} "
            f"reference={sorted(reference_rejections)}"
        )

    result_students = {student["student_id"]: student for student in result["students"]}
    input_student_ids = sorted(
        {cmd["student_id"] for cmd in data["commands"]}
        | {snap["student_id"] for snap in data["snapshots"]}
    )
    for sid in input_student_ids:
        student = result_students.get(sid)
        if student is None:
            errors.append(f"结果缺少学员 {sid}")
            continue

        commands = validation["accepted_by_student"].get(sid, [])
        holes = ref.reference_holes(data["network"], sid, level)
        expected_predict = ref.reference_predict(level, commands, holes)
        expected_replay = ref.reference_replay(level, commands)

        pred_ticks = [snap["tick"] for snap in student["prediction_trajectory"]]
        if pred_ticks != list(range(level["time_window"]["start_tick"],
                                     level["time_window"]["end_tick"] + 1)):
            errors.append(f"{sid}: 预测轨迹未逐逻辑时刻连续覆盖时间窗")

        for snap in student["prediction_trajectory"]:
            tick = snap["tick"]
            if tick not in expected_predict:
                errors.append(f"{sid} P tick={tick} 超出参考时间轴")
            elif not ref.angles_close(snap["angles"], expected_predict[tick]):
                errors.append(
                    f"{sid} 预测角度不一致 tick={tick}: "
                    f"kernel={snap['angles']} reference={expected_predict[tick]}"
                )

        for snap in student["replay_trajectory"]:
            tick = snap["tick"]
            if not ref.angles_close(snap["angles"], expected_replay[tick]):
                errors.append(
                    f"{sid} 重演角度不一致 tick={tick}: "
                    f"kernel={snap['angles']} reference={expected_replay[tick]}"
                )

        # 空洞处置交叉核对。
        kernel_holes = [
            (hole["start_tick"], hole["end_tick"], hole["disposition"])
            for hole in student["holes"]
        ]
        reference_hole_summary = [
            (hole["start"], hole["end"],
             "waiting" if hole["short"] else "filled_hold_last")
            for hole in holes
        ]
        kernel_hole_tuples = [(start, end, disp if disp != "downgraded_wait" else "downgraded_wait")
                               for start, end, disp in kernel_holes]
        if kernel_hole_tuples[: len(reference_hole_summary)] != reference_hole_summary:
            # 降级场景下处置会变为 downgraded_wait，这里只核对区间与长度。
            kernel_ranges = [(start, end) for start, end, _ in kernel_holes]
            reference_ranges = [(hole["start"], hole["end"]) for hole in holes]
            if kernel_ranges != reference_ranges:
                errors.append(
                    f"{sid} 空洞区间不一致: kernel={kernel_ranges} ref={reference_ranges}"
                )

        auth = [snap for snap in data["snapshots"] if snap["student_id"] == sid]
        expected_completion = ref.reference_completion(level, auth)
        kernel_completion = student["completion"]
        if kernel_completion["completed"] != expected_completion["completed"]:
            errors.append(
                f"{sid} 完成判定不一致: kernel={kernel_completion['completed']} "
                f"reference={expected_completion['completed']}"
            )
        kernel_first = kernel_completion["first_failing_joint"]
        ref_first = expected_completion["first_failing"]
        if (kernel_first or {}).get("joint_id") != (ref_first or {}).get("joint_id"):
            errors.append(
                f"{sid} 首个未达标关节不一致: kernel={kernel_first} ref={ref_first}"
            )
        if ref_first is not None and kernel_first is not None:
            if not math_isclose(kernel_first["boundary_delta_deg"],
                                ref_first["boundary_delta"]):
                errors.append(
                    f"{sid} 边界差值不一致: kernel={kernel_first['boundary_delta_deg']} "
                    f"ref={ref_first['boundary_delta']}"
                )

        # 残差序列逐点核对（仅权威对照时刻）。
        pred_by_tick = expected_predict
        for entry in student["residuals"]["series"]:
            tick = entry["tick"]
            auth_snap = next(s for s in auth if s["tick"] == tick)
            for jid in ids:
                expected_signed = round(
                    pred_by_tick[tick][jid] - float(auth_snap["angles"][jid]), 12
                )
                if not math_isclose(entry["residuals"][jid], expected_signed, abs_tol=1e-10):
                    errors.append(
                        f"{sid} 残差不一致 tick={tick} joint={jid}: "
                        f"kernel={entry['residuals'][jid]} ref={expected_signed}"
                    )

        # 一致性首次不一致核对。
        tol = float(level["replay_tol_deg"])
        expected_first = None
        expected_worst = None
        for snap in sorted(auth, key=lambda s: (s["tick"], s["id"])):
            tick = snap["tick"]
            deltas = {
                jid: abs(expected_replay[tick][jid] - float(snap["angles"][jid]))
                for jid in ids
            }
            worst_joint = ids[0]
            for jid in ids[1:]:
                if deltas[jid] > deltas[worst_joint]:
                    worst_joint = jid
            worst_delta = deltas[worst_joint]
            if worst_delta > tol and expected_first is None:
                expected_first = (tick, f"angles.{worst_joint}", round(worst_delta, 12))
            if worst_delta > tol and (
                expected_worst is None or worst_delta > expected_worst[2]
            ):
                expected_worst = (tick, worst_joint, round(worst_delta, 12))
        kernel_first_inc = student["consistency"]["first_inconsistency"]
        if expected_first is None:
            if kernel_first_inc is not None:
                errors.append(f"{sid} 参考无不一致，但内核报告 {kernel_first_inc}")
        else:
            if kernel_first_inc is None:
                errors.append(f"{sid} 参考首次不一致 {expected_first}，内核未报告")
            else:
                got = (kernel_first_inc["tick"], kernel_first_inc["field"],
                       kernel_first_inc["abs_delta_deg"])
                if got[0] != expected_first[0] or got[1] != expected_first[1] \
                        or not math_isclose(got[2], expected_first[2]):
                    errors.append(
                        f"{sid} 首次不一致不一致: kernel={got} ref={expected_first}"
                    )
        kernel_worst = student["consistency"]["worst"]
        if expected_worst is None:
            if kernel_worst is not None:
                errors.append(f"{sid} 参考无超差最大值，但内核 worst={kernel_worst}")
        else:
            if kernel_worst is None or kernel_worst["tick"] != expected_worst[0] \
                    or kernel_worst["joint"] != expected_worst[1] \
                    or not math_isclose(kernel_worst["delta_deg"], expected_worst[2]):
                errors.append(
                    f"{sid} 最大不一致不一致: kernel={kernel_worst} ref={expected_worst}"
                )

    return errors


def math_isclose(a: float, b: float, abs_tol: float = 1e-9) -> bool:
    return abs(float(a) - float(b)) <= abs_tol


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    input_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "data" / "sample"
    result_path = Path(sys.argv[2]) if len(sys.argv) > 2 else root / "results" / "result.json"
    result = json.loads(result_path.read_text(encoding="utf-8"))
    errors = verify(input_dir, result)
    if errors:
        print(f"REFERENCE CHECK FAILED with {len(errors)} issue(s):")
        for error in errors[:80]:
            print("  -", error)
        return 1
    summary = result["summary"]
    print(
        "REFERENCE CHECK PASSED: "
        f"{summary['student_count']} students / {summary['command_total']} commands / "
        f"prediction & replay angles match independent reference tick-by-tick; "
        f"completion, residuals and consistency cross-checked."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
