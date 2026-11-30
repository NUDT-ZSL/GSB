"""从生成日志重放生成过程，并校验帧序列与指标完全一致。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .condition import fuse_conditions
from .decoder import decode_frames
from .errors import ERR_REPLAY, PetMotionError
from .motion import MotionState, generate_motion_states
from .pipeline import LOG_NAME
from .text_parser import parse_behavior_text
from .vision import load_rgb, segment_pet


def replay_from_log(log_path: str) -> dict:
    """按日志输入重放，返回帧/指标校验结果；不一致时抛 E1007。"""
    path = Path(log_path)
    with path.open("r", encoding="utf-8") as handle:
        log = json.load(handle)

    inputs = log["inputs"]
    image = load_rgb(inputs["image_path"])
    appearance = segment_pet(image)
    text_motion = parse_behavior_text(inputs["behavior_text"])
    condition = fuse_conditions(appearance, text_motion, inputs["seed"])

    recorded_states = [MotionState(**item) for item in log["motion_states"]]
    states = generate_motion_states(
        condition=condition,
        text_motion=text_motion,
        appearance=appearance,
        num_frames=inputs["num_frames"],
        step_length=inputs["step_length"],
    )

    state_mismatches = _diff_states(recorded_states, states)
    frames, _ = decode_frames(appearance, states)
    checksums = [hashlib.sha256(frame.tobytes()).hexdigest() for frame in frames]
    frame_mismatches = [
        index
        for index, (actual, expected) in enumerate(
            zip(checksums, log["frame_checksums"])
        )
        if actual != expected
    ]

    if state_mismatches or frame_mismatches or len(checksums) != len(
        log["frame_checksums"]
    ):
        raise PetMotionError(
            ERR_REPLAY,
            "日志重放与记录不一致："
            f"运动状态不匹配步骤 {state_mismatches[:10]}，"
            f"帧校验和不匹配 {frame_mismatches[:10]}",
        )

    return {
        "log_path": str(path),
        "frames_replayed": len(frames),
        "motion_states_match": True,
        "frame_checksums_match": True,
        "frame_checksums": checksums,
        "recorded_metrics": log["metrics"],
    }


def _diff_states(
    expected: list[MotionState], actual: list[MotionState]
) -> list[int]:
    mismatches: list[int] = []
    for index, (exp, act) in enumerate(zip(expected, actual)):
        if exp.step != act.step:
            mismatches.append(index)
            continue
        if abs(exp.center_x - act.center_x) > 1e-9:
            mismatches.append(index)
            continue
        if abs(exp.center_y - act.center_y) > 1e-9:
            mismatches.append(index)
            continue
        if len(exp.latent) != len(act.latent) or any(
            abs(a - b) > 1e-8 for a, b in zip(exp.latent, act.latent)
        ):
            mismatches.append(index)
    if len(expected) != len(actual):
        mismatches.append(-1)
    return mismatches


def default_log_path(output_dir: str) -> Path:
    return Path(output_dir) / LOG_NAME
