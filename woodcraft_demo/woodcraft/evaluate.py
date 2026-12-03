"""轨迹贴合度评估：帧上端点定位 + 逐帧欧氏偏差 + E_TRACK_DRIFT 标记。"""
from __future__ import annotations

import math
import os
from typing import Any, Sequence

import numpy as np

from .config import BusinessCode, DRIFT_TOL_PX, frame_file_name
from .vision import load_rgb, locate_endpoint


def locate_frame_endpoint(frames_dir: str, frame_index: int) -> dict[str, Any]:
    path = os.path.join(frames_dir, frame_file_name(frame_index))
    arr = load_rgb(path)
    return locate_endpoint(arr)


def evaluate_sequence(
    frames_dir: str,
    ref_positions: np.ndarray,
    frame_step: Sequence[int],
    steps: Sequence[Any],
    tolerance_px: float = DRIFT_TOL_PX,
    *,
    locate: bool = True,
    observed_positions: np.ndarray | None = None,
) -> dict[str, Any]:
    """逐帧定位端点并与参照轨迹比较。

    ref_positions: (N,2) 参照关键帧（全局帧序）。
    frame_step:   每全局帧所属步骤编号（1-based）。
    steps:        Step 列表（含 step_no / tool_name）。
    observed_positions: 若提供则跳过图像定位（故障注入/测试用），形状 (N,2)。
    """
    n = int(ref_positions.shape[0])
    obs = np.zeros((n, 2), dtype=np.float64)
    loc_methods: list[str] = []
    for f in range(n):
        if observed_positions is not None:
            obs[f] = observed_positions[f]
            loc_methods.append("injected")
        elif locate:
            info = locate_frame_endpoint(frames_dir, f)
            obs[f] = (info["x"], info["y"])
            loc_methods.append(info["method"])
        else:
            obs[f] = ref_positions[f]
            loc_methods.append("reference")

    deviations = np.linalg.norm(obs - ref_positions, axis=1)
    step_map = {s.step_no: s for s in steps}
    per_step: list[dict[str, Any]] = []
    drift_steps: list[dict[str, Any]] = []
    curve_rows: list[dict[str, Any]] = []

    for step in steps:
        mask = np.asarray(frame_step) == step.step_no
        indices = np.nonzero(mask)[0]
        if len(indices) == 0:
            per_step.append({
                "step_no": step.step_no, "tool_id": step.tool_id, "tool_name": step.tool_name,
                "frame_count": 0, "mean_dev_px": None, "max_dev_px": None,
                "max_frame_index": None, "max_frame_no": None,
                "drift": False, "code": None,
            })
            continue
        devs = deviations[indices]
        local_max = int(np.argmax(devs))
        max_global_index = int(indices[local_max])
        mean_dev = float(devs.mean())
        max_dev = float(devs[local_max])
        drifted = max_dev > tolerance_px
        record = {
            "step_no": step.step_no,
            "tool_id": step.tool_id,
            "tool_name": step.tool_name,
            "frame_count": int(len(indices)),
            "frame_start_index": int(indices[0]),
            "frame_end_index": int(indices[-1]),
            "mean_dev_px": round(mean_dev, 4),
            "max_dev_px": round(max_dev, 4),
            "max_frame_index": max_global_index,
            "max_frame_no": max_global_index + 1,
            "tolerance_px": tolerance_px,
            "drift": drifted,
            "code": BusinessCode.E_TRACK_DRIFT if drifted else None,
        }
        per_step.append(record)
        if drifted:
            drift_steps.append({
                "code": BusinessCode.E_TRACK_DRIFT,
                "step_no": step.step_no,
                "tool_name": step.tool_name,
                "max_dev_px": record["max_dev_px"],
                "max_frame_no": record["max_frame_no"],
                "tolerance_px": tolerance_px,
                "message": f"步骤 {step.step_no}（{step.tool_name}）最大偏差 "
                           f"{max_dev:.2f}px 超过容差 {tolerance_px:.1f}px，"
                           f"峰值位于第 {max_global_index + 1} 帧",
            })

    for f in range(n):
        curve_rows.append({
            "frame_index": f,
            "frame_no": f + 1,
            "step_no": int(frame_step[f]),
            "ref_x": round(float(ref_positions[f, 0]), 3),
            "ref_y": round(float(ref_positions[f, 1]), 3),
            "obs_x": round(float(obs[f, 0]), 3),
            "obs_y": round(float(obs[f, 1]), 3),
            "deviation_px": round(float(deviations[f]), 4),
            "loc_method": loc_methods[f],
        })

    return {
        "tolerance_px": tolerance_px,
        "total_frames": n,
        "per_step": per_step,
        "drift_steps": drift_steps,
        "curve": curve_rows,
        "observed": obs,
        "deviations": deviations,
    }


def write_curve_csv(evaluation: dict[str, Any], csv_path: str) -> str:
    import csv
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
    fields = ["frame_index", "frame_no", "step_no", "ref_x", "ref_y",
              "obs_x", "obs_y", "deviation_px", "loc_method"]
    with open(csv_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in evaluation["curve"]:
            writer.writerow(row)
    return csv_path
