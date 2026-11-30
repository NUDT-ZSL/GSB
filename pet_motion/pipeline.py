"""生成流水线主入口：校验 -> 解析 -> 融合 -> 时序 -> 解码 -> 指标 -> 落盘。

异常输入在任何输出文件创建前抛出业务错误码；正常输出通过临时目录 +
原子替换写入，保证不会产生部分帧或未初始化指标。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np
from PIL import Image

from .condition import fuse_conditions
from .consistency import LOW_CONFIDENCE_THRESHOLD, evaluate_consistency
from .decoder import decode_frames
from .errors import ERR_CONFIG, ERR_FRAME_RANGE, ERR_STATE, PetMotionError
from .metrics import (
    compute_all_flows,
    flow_smoothness_report,
    trajectory_report,
)
from .motion import MotionState, generate_motion_states
from .text_parser import parse_behavior_text
from .vision import (
    Appearance,
    color_histogram,
    detect_bbox,
    histogram_distance,
    load_rgb,
    segment_pet,
)

MIN_FRAMES = 2
MAX_FRAMES = 240
DEFAULT_HIST_THRESHOLD = 0.05
LOG_NAME = "generation_log.json"
STATE_NAME = "incremental_state.json"
REPORT_NAME = "metrics_report.json"


@dataclass
class GenerationConfig:
    image_path: str
    behavior_text: str
    seed: int
    num_frames: int
    step_length: float = 1.0
    hist_threshold: float = DEFAULT_HIST_THRESHOLD
    output_dir: str = "output"
    consistency_threshold: float = LOW_CONFIDENCE_THRESHOLD

    def validate(self) -> None:
        if not isinstance(self.seed, int) or self.seed < 0:
            raise PetMotionError(ERR_CONFIG, "随机种子必须是非负整数")
        if not isinstance(self.num_frames, int) or not (
            MIN_FRAMES <= self.num_frames <= MAX_FRAMES
        ):
            raise PetMotionError(
                ERR_FRAME_RANGE,
                f"输出帧数 {self.num_frames} 超出允许范围 "
                f"[{MIN_FRAMES}, {MAX_FRAMES}]",
            )
        if not isinstance(self.step_length, (int, float)) or self.step_length <= 0:
            raise PetMotionError(ERR_CONFIG, "步长 step_length 必须为正数")
        if not (0.0 < self.hist_threshold <= 1.0):
            raise PetMotionError(ERR_CONFIG, "直方图阈值必须位于 (0, 1]")
        if not (0.0 < self.consistency_threshold <= 1.0):
            raise PetMotionError(ERR_CONFIG, "一致性阈值必须位于 (0, 1]")

    def input_signature(self, appearance_digest: str, text_digest: str) -> dict:
        return {
            "image_path": str(self.image_path),
            "appearance_digest": appearance_digest,
            "behavior_text": self.behavior_text,
            "text_digest": text_digest,
            "seed": self.seed,
            "step_length": round(float(self.step_length), 10),
            "hist_threshold": self.hist_threshold,
            # num_frames 不参与缓存复用判定：帧数增减只影响尾部时间段
        }


def run_generation(config: GenerationConfig) -> dict:
    """执行一次完整/增量生成，返回生成日志字典。"""
    config.validate()
    image = load_rgb(config.image_path)
    appearance = segment_pet(image)              # E1001 在此抛出
    text_motion = parse_behavior_text(config.behavior_text)  # E1002/E1003
    condition = fuse_conditions(appearance, text_motion, config.seed)

    output_path = Path(config.output_dir)
    prior = _load_prior_state(output_path)
    signature = config.input_signature(
        condition.visual_digest, condition.text_digest
    )

    reusable_states: list[MotionState] = []
    reusable_frames: list[np.ndarray] = []
    recompute_from_step = 0
    reuse_note = "全量生成"
    if prior is not None:
        check = _compare_signature(prior["input_signature"], signature)
        if check is None:
            cached_states = [MotionState(**item) for item in prior["motion_states"]]
            if config.num_frames >= len(cached_states):
                recompute_from_step = len(cached_states)
            else:
                # 帧数缩短：保留仍需要的前缀，截断多余状态
                recompute_from_step = config.num_frames
            reusable_states = cached_states[:recompute_from_step]
            reusable_frames = _load_cached_frames(
                output_path, prior["frame_checksums"], recompute_from_step
            )
            reusable_frames = reusable_frames[: config.num_frames]
            if len(reusable_frames) != recompute_from_step:
                reusable_states, reusable_frames = [], []
                recompute_from_step = 0
                reuse_note = "缓存帧校验失败，回退全量重算"
            else:
                reuse_note = (
                    f"增量重算：复用 step 0..{recompute_from_step - 1}，"
                    f"从 step {recompute_from_step} 起重新生成"
                )
        else:
            reuse_note = f"输入发生变化（{check}），执行全量重算"

    states = generate_motion_states(
        condition=condition,
        text_motion=text_motion,
        appearance=appearance,
        num_frames=config.num_frames,
        step_length=config.step_length,
        previous=reusable_states,
    )
    new_frames, new_masks = decode_frames(
        appearance, states[recompute_from_step:]
    )
    frames = reusable_frames + new_frames
    # 复用帧的掩码由全部状态重新解码得到，保证掩码与状态一一对应
    _, all_masks = decode_frames(appearance, states)
    masks = all_masks

    bboxes = [detect_bbox(frame, appearance) for frame in frames]
    appearance_report = _appearance_report(
        frames, masks, appearance, config.hist_threshold
    )
    flows = compute_all_flows(frames)
    smoothness = flow_smoothness_report(flows)
    trajectory = trajectory_report(bboxes, text_motion)
    consistency = evaluate_consistency(
        text_motion,
        states,
        appearance,
        bboxes,
        threshold=config.consistency_threshold,
    )

    log = _build_log(
        config=config,
        appearance=appearance,
        signature=signature,
        condition_summary=condition.summary(),
        text_motion=text_motion,
        states=states,
        flows=flows,
        smoothness=smoothness,
        trajectory=trajectory,
        consistency=consistency,
        appearance_report=appearance_report,
        recompute_from_step=recompute_from_step,
        reuse_note=reuse_note,
        frames=frames,
    )
    _atomic_persist(output_path, frames, log)
    return log


def _appearance_report(
    frames: list[np.ndarray],
    masks: list[np.ndarray],
    appearance: Appearance,
    threshold: float,
) -> dict:
    distances: list[float] = []
    max_distance = 0.0
    for frame, mask in zip(frames, masks):
        # 直接使用解码阶段输出的逐帧真实宠物掩码，避免采样错位
        histogram = color_histogram(frame, mask)
        distance = histogram_distance(appearance.color_histogram, histogram)
        distances.append(distance)
        max_distance = max(max_distance, distance)
    return {
        "hist_distance_per_frame": [round(d, 8) for d in distances],
        "hist_distance_max": round(max_distance, 8),
        "hist_distance_mean": round(float(np.mean(distances)), 8),
        "threshold": threshold,
        "within_threshold": bool(max_distance <= threshold),
        "main_color_first_frame": list(appearance.main_color),
    }


def _build_log(
    config: GenerationConfig,
    appearance: Appearance,
    signature: dict,
    condition_summary: dict,
    text_motion,
    states: list[MotionState],
    flows: list[dict],
    smoothness: dict,
    trajectory: dict,
    consistency: dict,
    appearance_report: dict,
    recompute_from_step: int,
    reuse_note: str,
    frames: list[np.ndarray],
) -> dict:
    checksums = [_sha256_bytes(frame.tobytes()) for frame in frames]
    return {
        "schema_version": 1,
        "inputs": asdict(config),
        "input_signature": signature,
        "parsed_text_motion": {
            "raw_text": text_motion.raw_text,
            "primary_action": text_motion.primary_action,
            "all_actions": list(text_motion.all_actions),
            "turn_head": text_motion.turn_head,
            "locomotion": text_motion.locomotion,
            "direction_word": text_motion.direction_word,
            "direction_deg": text_motion.direction_deg,
            "dir_x": text_motion.dir_x,
            "dir_y": text_motion.dir_y,
            "amplitude": text_motion.amplitude,
            "duration_frames": text_motion.duration_frames,
        },
        "appearance": {
            "width": appearance.width,
            "height": appearance.height,
            "bbox": list(appearance.bbox),
            "main_color": list(appearance.main_color),
            "pixel_count": appearance.pixel_count,
        },
        "condition_latent_summary": condition_summary,
        "motion_states": [state.to_log() for state in states],
        "metrics": {
            "optical_flow_per_pair": flows,
            "flow_smoothness": smoothness,
            "trajectory_continuity": trajectory,
            "appearance_preservation": appearance_report,
            "condition_consistency": consistency,
        },
        "incremental": {
            "recompute_from_step": recompute_from_step,
            "reused_steps": recompute_from_step,
            "recomputed_steps": len(frames) - recompute_from_step,
            "range_note": reuse_note,
        },
        "frame_checksums": checksums,
        "frame_files": [f"frames/frame_{index:04d}.png" for index in range(len(frames))],
    }


def _atomic_persist(output_path: Path, frames: list[np.ndarray], log: dict) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix=".pet_motion_", dir=str(output_path.parent)))
    try:
        frames_dir = temp_dir / "frames"
        frames_dir.mkdir()
        for index, frame in enumerate(frames):
            Image.fromarray(frame, mode="RGB").save(
                frames_dir / f"frame_{index:04d}.png", format="PNG"
            )
        with (temp_dir / REPORT_NAME).open("w", encoding="utf-8") as handle:
            json.dump(log["metrics"], handle, ensure_ascii=False, indent=2)
        with (temp_dir / LOG_NAME).open("w", encoding="utf-8") as handle:
            json.dump(log, handle, ensure_ascii=False, indent=2)
        state = {
            "input_signature": log["input_signature"],
            "motion_states": log["motion_states"],
            "frame_checksums": log["frame_checksums"],
        }
        with (temp_dir / STATE_NAME).open("w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, indent=2)

        backup = output_path.with_name(output_path.name + ".bak")
        if output_path.exists():
            if backup.exists():
                shutil.rmtree(backup)
            os.replace(output_path, backup)
        os.replace(temp_dir, output_path)
        if backup.exists():
            shutil.rmtree(backup)
    except BaseException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def _load_prior_state(output_path: Path) -> dict | None:
    state_file = output_path / STATE_NAME
    if not state_file.exists():
        return None
    try:
        with state_file.open("r", encoding="utf-8") as handle:
            state = json.load(handle)
        for key in ("input_signature", "motion_states", "frame_checksums"):
            if key not in state:
                raise KeyError(key)
        return state
    except (json.JSONDecodeError, KeyError, OSError) as exc:
        raise PetMotionError(
            ERR_STATE, f"增量状态文件损坏：{state_file}（{exc}）"
        ) from exc


def _compare_signature(previous: dict, current: dict) -> str | None:
    """返回变化字段说明；完全一致时返回 None。"""
    for key in current:
        if previous.get(key) != current[key]:
            return f"{key} 变化"
    return None


def _load_cached_frames(
    output_path: Path,
    checksums: list[str],
    count: int,
) -> list[np.ndarray]:
    frames: list[np.ndarray] = []
    for index in range(count):
        file_path = output_path / "frames" / f"frame_{index:04d}.png"
        if not file_path.exists():
            return []
        frame = load_rgb(str(file_path))
        if _sha256_bytes(frame.tobytes()) != checksums[index]:
            return []
        frames.append(frame)
    return frames


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()
