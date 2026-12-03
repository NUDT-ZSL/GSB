"""由步骤表与平面标定结果构建每步工具端点关键帧序列。"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .calibration import PlaneConstraint
from .model import Step
from .tools import get_tool


@dataclass
class StepTrajectory:
    step: Step
    start_px: tuple[float, float]
    direction_img: tuple[float, float]
    dir_scale_px_per_mm: float
    stroke_required_px: float
    travel_max_px: float
    stroke_effective_px: float
    crop_px: float
    crop_mm: float
    keyframes: np.ndarray          # (N,2) 参照端点像素
    cycle_index: np.ndarray        # (N,)
    stroke_phase: np.ndarray       # (N,)  当前单程 0->1（返回段 1->0）
    pass_sign: np.ndarray          # (N,) +1 工作行程 / -1 返回
    theta_base: float               # 工具姿态基准角（弧度）
    crop_record: dict[str, Any] = field(default_factory=dict)

    @property
    def frame_count(self) -> int:
        return int(self.keyframes.shape[0])

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_no": self.step.step_no,
            "tool_id": self.step.tool_id,
            "start_px": [round(v, 3) for v in self.start_px],
            "direction_img_unit": [round(v, 6) for v in self.direction_img],
            "dir_scale_px_per_mm": round(self.dir_scale_px_per_mm, 6),
            "stroke_required_px": round(self.stroke_required_px, 3),
            "travel_max_px": round(self.travel_max_px, 3),
            "stroke_effective_px": round(self.stroke_effective_px, 3),
            "crop_px": round(self.crop_px, 3),
            "crop_mm": round(self.crop_mm, 3),
            "crop_record": self.crop_record,
            "theta_base_rad": round(self.theta_base, 6),
            "frame_count": self.frame_count,
            "keyframes": [[round(float(x), 3), round(float(y), 3)] for x, y in self.keyframes],
            "cycle_index": [int(v) for v in self.cycle_index],
            "stroke_phase": [round(float(v), 4) for v in self.stroke_phase],
            "pass_sign": [int(v) for v in self.pass_sign],
        }


def build_step_trajectory(step: Step, plane: PlaneConstraint) -> StepTrajectory:
    assert step.anchor is not None
    start = plane.map_norm(step.anchor[0], step.anchor[1])
    mapped = plane.direction_to_image(step.direction_w)
    if mapped is None:
        raise ValueError(
            f"步骤 {step.step_no} 主方向 {step.direction_w} 垂直于接触面，"
            "无法在平面上形成端点行程；请使用平面内方向（±X/±Y 或 XY 斜向）"
        )
    direction_img, scale = mapped
    stroke_req = step.stroke_mm * scale
    travel_max = plane.max_travel_px(start, direction_img)
    if travel_max is None:
        travel_max = stroke_req
    stroke_eff = min(stroke_req, travel_max)
    crop_px = max(0.0, stroke_req - stroke_eff)
    crop_mm = crop_px / scale if scale > 0 else 0.0
    crop_record = {
        "clipped": crop_px > 1e-6,
        "requested_stroke_mm": step.stroke_mm,
        "available_travel_px": round(travel_max, 3),
        "requested_stroke_px": round(stroke_req, 3),
        "effective_stroke_px": round(stroke_eff, 3),
        "cropped_px": round(crop_px, 3),
        "cropped_mm": round(crop_mm, 3),
        "note": "行程超出平面可见范围，已沿方向裁剪到可用上限并记录裁剪量",
    }

    f = step.frames_per_stroke
    cycles = step.cycles
    n_frames = cycles * 2 * f
    keyframes = np.zeros((n_frames, 2), dtype=np.float64)
    cycle_arr = np.zeros(n_frames, dtype=np.int64)
    phase_arr = np.zeros(n_frames, dtype=np.float64)
    sign_arr = np.zeros(n_frames, dtype=np.int64)
    for j in range(n_frames):
        cycle = j // (2 * f)
        within = j % (2 * f)
        cycle_arr[j] = cycle
        if within < f:
            r = within
            q = r / (f - 1) if f > 1 else 0.0
            sign_arr[j] = 1
        else:
            r = within - f
            q = 1.0 - (r / (f - 1) if f > 1 else 0.0)
            sign_arr[j] = -1
        phase_arr[j] = q
        keyframes[j, 0] = start[0] + direction_img[0] * stroke_eff * q
        keyframes[j, 1] = start[1] + direction_img[1] * stroke_eff * q

    tool = get_tool(step.tool_id)
    theta_base = math.atan2(direction_img[1], direction_img[0]) + math.radians(tool.rake_deg)
    return StepTrajectory(
        step=step,
        start_px=start,
        direction_img=direction_img,
        dir_scale_px_per_mm=scale,
        stroke_required_px=stroke_req,
        travel_max_px=travel_max,
        stroke_effective_px=stroke_eff,
        crop_px=crop_px,
        crop_mm=crop_mm,
        keyframes=keyframes,
        cycle_index=cycle_arr,
        stroke_phase=phase_arr,
        pass_sign=sign_arr,
        theta_base=theta_base,
        crop_record=crop_record,
    )


def build_all_trajectories(steps: list[Step], plane: PlaneConstraint) -> list[StepTrajectory]:
    trajs: list[StepTrajectory] = []
    cursor = 0
    for step in steps:
        traj = build_step_trajectory(step, plane)
        step.frame_start = cursor
        step.frame_end = cursor + traj.frame_count
        cursor = step.frame_end
        trajs.append(traj)
    return trajs


def concatenate_reference(trajs: list[StepTrajectory]) -> np.ndarray:
    return np.concatenate([t.keyframes for t in trajs], axis=0)
