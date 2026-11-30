"""生成序列与文本行为描述的条件一致性校验。"""

from __future__ import annotations

import math

import numpy as np

from .metrics import trajectory_report
from .motion import MotionState
from .text_parser import TextMotion
from .vision import Appearance

LOW_CONFIDENCE_THRESHOLD = 0.75


def _angle_difference(angle_a: float, angle_b: float) -> float:
    diff = abs(angle_a - angle_b) % 360.0
    return min(diff, 360.0 - diff)


def detect_motion(
    states: list[MotionState],
    appearance: Appearance,
) -> dict:
    """从生成轨迹反推检测到的方向角度与运动强度。"""
    centers = np.array([[s.center_x, s.center_y] for s in states])
    net = centers[-1] - centers[0]
    net_distance = float(np.linalg.norm(net))
    if net_distance > 0.5:
        angle = float(np.degrees(np.arctan2(net[1], net[0])) % 360.0)
    else:
        angle = None
    x0, y0, x1, y1 = appearance.bbox
    bbox_scale = float(max(x1 - x0, y1 - y0))
    normalized_motion = net_distance / bbox_scale
    return {
        "net_displacement": net_distance,
        "detected_direction_deg": angle,
        "normalized_motion": normalized_motion,
        "head_turn_detected": any(abs(s.head_turn_deg) > 1.0 for s in states),
    }


def evaluate_consistency(
    text_motion: TextMotion,
    states: list[MotionState],
    appearance: Appearance,
    bboxes: list[tuple[int, int, int, int]],
    threshold: float = LOW_CONFIDENCE_THRESHOLD,
) -> dict:
    """返回匹配分数、各子项分数与低置信原因。"""
    detection = detect_motion(states, appearance)
    trajectory = trajectory_report(bboxes, text_motion)
    reasons: list[str] = []

    # 1) 方向匹配（仅位移类动作）
    if text_motion.locomotion:
        if detection["detected_direction_deg"] is None or text_motion.direction_deg is None:
            direction_score = 0.0
            reasons.append("生成序列未产生可检测位移，无法匹配文本方向")
        else:
            angle_gap = _angle_difference(
                detection["detected_direction_deg"], text_motion.direction_deg
            )
            direction_score = max(0.0, math.cos(math.radians(angle_gap)))
            if angle_gap > 45.0:
                reasons.append(
                    f"检测方向 {detection['detected_direction_deg']:.1f}° "
                    f"与文本方向 {text_motion.direction_deg:.1f}° 偏差 {angle_gap:.1f}°"
                )
    else:
        direction_score = 1.0 if detection["net_displacement"] <= 0.5 else 0.5
        if direction_score < 1.0:
            reasons.append("静态动作却检测到明显位移")

    # 2) 动作类型匹配
    action_score = 1.0
    if text_motion.locomotion and detection["normalized_motion"] < 0.05:
        action_score = 0.4
        reasons.append("位移类动作的实际位移幅度过小")
    if text_motion.turn_head and not detection["head_turn_detected"]:
        action_score = min(action_score, 0.5)
        reasons.append("文本要求转头但未检测到头部旋转")

    # 3) 幅度匹配：检测位移与文本速度 × 步数的预期量比较
    if text_motion.locomotion:
        expected = (
            trajectory["mean_step_distance"] * max(1, len(states) - 1)
        )
        ratio = (
            detection["net_displacement"] / expected
            if expected > 1e-6
            else 0.0
        )
        amplitude_score = float(np.clip(ratio, 0.0, 1.0))
        if amplitude_score < 0.6:
            reasons.append("实际位移幅度显著低于文本幅度预期（边界截断会降低该值）")
    else:
        amplitude_score = 1.0

    total_score = (
        0.5 * direction_score
        + 0.3 * action_score
        + 0.2 * amplitude_score
    )
    low_confidence = total_score < threshold
    if low_confidence and not reasons:
        reasons.append("综合匹配分数低于阈值但无单项显著失败")

    return {
        "match_score": round(float(total_score), 6),
        "threshold": threshold,
        "low_confidence": bool(low_confidence),
        "sub_scores": {
            "direction_score": round(float(direction_score), 6),
            "action_score": round(float(action_score), 6),
            "amplitude_score": round(float(amplitude_score), 6),
            "trajectory_direction_consistency": round(
                trajectory["direction_consistency"], 6
            ),
        },
        "detected": detection,
        "reasons": reasons,
        "text_reference": {
            "primary_action": text_motion.primary_action,
            "all_actions": list(text_motion.all_actions),
            "direction_word": text_motion.direction_word,
            "direction_deg": text_motion.direction_deg,
            "amplitude": text_motion.amplitude,
        },
    }
