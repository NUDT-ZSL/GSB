"""题内固定种子样本生成器（要求 7）。

在本地确定性构造：骨架拓扑、带可见性的逐帧标记点轨迹、遮挡区间、中文动作描述、
运行配置与 ground_truth（已知阶段边界/遮挡/人为注入关节超限帧/足底滑步帧/噪声帧）。
同一配置重复生成的所有文件逐字节一致；不依赖任何外部数据集或网络。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import PipelineConfig, text_sha256
from .motion_lib import build_target_track
from .skeleton import Skeleton, default_humanoid_spec, write_skeleton_file
from .textparse import parse_action_text

SAMPLE_SEED = 20261208
SAMPLE_NUM_FRAMES = 120
SAMPLE_FPS = 30
SAMPLE_RECORD_ID = "JUMP-SAMPLE-001"

# 0-based 含端点的阶段边界（与动作文本中的 1 基“第 a-b 帧”严格对应）
CANONICAL_STAGE_BOUNDARIES = [
    {"stage_id": "prepare", "label_cn": "预备", "start_frame": 0, "end_frame": 29},
    {"stage_id": "takeoff", "label_cn": "起跳", "start_frame": 30, "end_frame": 43},
    {"stage_id": "flight", "label_cn": "腾空", "start_frame": 44, "end_frame": 73},
    {"stage_id": "landing", "label_cn": "落地", "start_frame": 74, "end_frame": 119},
]

CANONICAL_OCCLUSIONS = [
    {"marker": "knee_l", "start_frame": 20, "end_frame": 27, "reason": "深蹲时左膝标记被大腿自遮挡"},
    {"marker": "ankle_r", "start_frame": 60, "end_frame": 67, "reason": "腾空收腿时右踝标记遮挡"},
    {"marker": "wrist_l", "start_frame": 81, "end_frame": 88, "reason": "落地缓冲时左腕标记被躯干遮挡"},
]

# 人为注入的关节超限帧（在干净动作的旋转空间注入后再 FK 生成标记）
INJECTED_OOB = [
    {"joint": "knee_l", "frames": [23, 24], "injected_rx_deg": 166.0, "note": "与左膝遮挡区间重叠的注入超限"},
    {"joint": "knee_l", "frames": [40, 41], "injected_rx_deg": 168.0, "note": "起跳阶段可见帧注入膝超屈"},
    {"joint": "elbow_r", "frames": [56, 57], "injected_rx_deg": 162.0, "note": "腾空阶段可见帧注入肘超屈"},
    {"joint": "knee_r", "frames": [86, 87], "injected_rx_deg": 171.0, "note": "落地缓冲可见帧注入右膝超屈"},
]

# 人为注入的足底滑步帧（标记空间水平平移，高度不变，保持接触）
INJECTED_SLIP = {
    "side": "right",
    "foot_markers": ["ankle_r", "toe_r", "heel_r"],
    "start_frame": 78,
    "end_frame": 85,
    "shift_total_xyz": [0.06, 0.0, 0.30],
    "ramp": "linear_cumulative",
}

# 人为注入的脉冲噪声帧（加速度 + 肢段长度偏差双判据可命中）
INJECTED_NOISE = [
    {"marker": "elbow_r", "frames": [14, 15, 16], "axis_bias": [0.0, -0.12, 0.0], "jitter": 0.035},
    {"marker": "knee_r", "frames": [51, 52], "axis_bias": [0.0, -0.11, 0.0], "jitter": 0.03},
    {"marker": "chest", "frames": [96, 97], "axis_bias": [0.0, 0.09, 0.0], "jitter": 0.025},
]


def build_action_text(num_frames: int = SAMPLE_NUM_FRAMES) -> str:
    """生成与 CANONICAL_STAGE_BOUNDARIES 对应的中文动作描述（1 基帧号）。"""
    lines = [
        "动作样本：原地起跳（固定种子合成轨迹）",
        f"帧率 {SAMPLE_FPS} fps，轨迹共 {num_frames} 帧，帧号以 0 为起点；文本帧区间按人类习惯从 1 计数。",
        "第1-30帧为预备阶段：双脚与肩同宽，朝向正前方，重心下沉，屈膝下蹲，双臂向后摆动，幅度充分。",
        "第31-44帧为起跳阶段：朝向正前方，双腿有力蹬地，双臂由后向前上方快速摆动，起跳幅度大。",
        "第45-74帧为腾空阶段：身体朝向正前方，空中收腿屈膝，双臂上举保持平衡，腾空高度高，幅度充分。",
        "第75-120帧为落地阶段：朝向正前方，双脚前脚掌着地后屈膝缓冲，双臂前伸维持平衡，落地幅度适中。",
        "参考视频关键帧标注：预备最低点约第29帧，蹬伸结束约第43帧，腾空最高点约第58帧，落地缓冲最低点约第90帧。",
    ]
    return "\n".join(lines) + "\n"


@dataclass
class SamplePaths:
    data_dir: Path
    skeleton: Path
    markers: Path
    text: Path
    config: Path
    ground_truth: Path


def generate_sample(
    data_dir: str | Path,
    seed: int = SAMPLE_SEED,
    num_frames: int = SAMPLE_NUM_FRAMES,
    write: bool = True,
) -> tuple[SamplePaths | None, dict[str, Any]]:
    """生成确定性样本目录与真值字典。"""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    skeleton_spec = default_humanoid_spec()
    skeleton = Skeleton(skeleton_spec)
    text = build_action_text(num_frames)
    alignment = parse_action_text(text, num_frames)
    blocking_warnings = [w for w in alignment.warnings if w.severity == "error"]
    if blocking_warnings:
        raise RuntimeError(f"样本动作文本解析出现错误级告警: {[w.code for w in blocking_warnings]}")

    track = build_target_track(alignment.stages, num_frames, skeleton)
    rot_truth = track["rot_target"].copy()
    root_truth = track["root_target"].copy()

    oob_truth: list[dict[str, Any]] = []
    for event in INJECTED_OOB:
        if any(f >= num_frames for f in event["frames"]):
            continue
        j = skeleton.index[event["joint"]]
        for f in event["frames"]:
            rot_truth[f, j, 0] = float(event["injected_rx_deg"])
        oob_truth.append(
            {
                "joint": event["joint"],
                "frames": list(event["frames"]),
                "injected_angle_deg": float(event["injected_rx_deg"]),
                "metric": "bend",
                "limit_deg": skeleton.by_id[event["joint"]].bend_limit_deg,
                "note": event["note"],
            }
        )

    positions = skeleton.forward_kinematics(rot_truth, root_truth)

    seed_sequence = np.random.SeedSequence(int(seed))
    streams = seed_sequence.spawn(3)
    jitter_rng = np.random.default_rng(streams[0])
    impulse_rng = np.random.default_rng(streams[1])
    floor_rng = np.random.default_rng(streams[2])

    slip_truth = dict(INJECTED_SLIP)
    slip_shift = np.array(INJECTED_SLIP["shift_total_xyz"], dtype=float)
    slip_marker_idx = [skeleton.index[m] for m in INJECTED_SLIP["foot_markers"]]
    slip_frame_list = list(range(INJECTED_SLIP["start_frame"], INJECTED_SLIP["end_frame"] + 1))
    for f in slip_frame_list:
        alpha = (f - INJECTED_SLIP["start_frame"] + 1) / len(slip_frame_list)
        positions[f, slip_marker_idx, :] += alpha * slip_shift
    slip_truth["frames"] = slip_frame_list
    slip_truth["actual_total_shift_xyz"] = INJECTED_SLIP["shift_total_xyz"]
    slip_truth["displacement_m"] = round(float(np.linalg.norm(slip_shift)), 6)

    noise_truth: list[dict[str, Any]] = []
    for event in INJECTED_NOISE:
        marker_idx = skeleton.index[event["marker"]]
        offsets: list[list[float]] = []
        bias = np.array(event["axis_bias"], dtype=float)
        for f in event["frames"]:
            offset = bias + impulse_rng.uniform(
                -event["jitter"], event["jitter"], size=3
            )
            positions[f, marker_idx, :] += offset
            offsets.append([round(float(v), 6) for v in offset])
        noise_truth.append(
            {
                "marker": event["marker"],
                "frames": list(event["frames"]),
                "offsets_xyz": offsets,
            }
        )

    # 全标记微小标定底噪（远低于噪声判据阈值）
    positions += floor_rng.normal(0.0, 0.0015, size=positions.shape)

    occ_lookup: dict[tuple[str, int], bool] = {}
    for occ in CANONICAL_OCCLUSIONS:
        for f in range(occ["start_frame"], occ["end_frame"] + 1):
            occ_lookup[(occ["marker"], f)] = True

    frames_payload: list[dict[str, Any]] = []
    for f in range(num_frames):
        pos_map: dict[str, list[float] | None] = {}
        vis_map: dict[str, bool] = {}
        for j, marker in enumerate(skeleton.ids):
            if occ_lookup.get((marker, f), False):
                pos_map[marker] = None
                vis_map[marker] = False
            else:
                pos_map[marker] = [round(float(v), 6) for v in positions[f, j, :]]
                vis_map[marker] = True
        frames_payload.append(
            {"frame": f, "positions": pos_map, "visibility": vis_map}
        )

    markers_payload = {
        "format": "gsb-markers-v1",
        "frame_index_base": 0,
        "fps": SAMPLE_FPS,
        "num_frames": num_frames,
        "markers": list(skeleton.ids),
        "frames": frames_payload,
    }

    config = PipelineConfig(
        record_id=SAMPLE_RECORD_ID,
        seed=int(seed),
        gen_steps=num_frames,
        fps=SAMPLE_FPS,
        db_path="motion_replay.db",
    )
    config_payload = config.to_dict()

    ground_truth = {
        "format": "gsb-ground-truth-v1",
        "seed": int(seed),
        "num_frames": num_frames,
        "fps": SAMPLE_FPS,
        "frame_index_base": 0,
        "skeleton_version": skeleton.version,
        "skeleton_hash": skeleton.topology_hash(),
        "text_hash": alignment.text_hash,
        "stage_boundaries": CANONICAL_STAGE_BOUNDARIES,
        "parsed_stage_summary": alignment.condition_summary(),
        "alignment_warnings": [w.to_dict() for w in alignment.warnings],
        "occlusions": CANONICAL_OCCLUSIONS,
        "injected_oob": oob_truth,
        "injected_slip": slip_truth,
        "injected_noise": noise_truth,
        "keyframe_annotations": {
            "prepare_lowest_frame": 29,
            "takeoff_extension_end_frame": 43,
            "flight_apex_frame": 58,
            "landing_buffer_lowest_frame": 90,
        },
        "note": "仅供验收对照，不参与流水线判定。",
    }

    paths: SamplePaths | None = None
    if write:
        skeleton_path = data_dir / "skeleton.json"
        write_skeleton_file(skeleton_path, skeleton_spec)
        markers_path = data_dir / "markers.json"
        markers_path.write_text(
            json.dumps(markers_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        text_path = data_dir / "action_text.txt"
        text_path.write_text(text, encoding="utf-8")
        config_path = data_dir / "run_config.json"
        config_path.write_text(
            json.dumps(config_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        gt_path = data_dir / "ground_truth.json"
        gt_path.write_text(
            json.dumps(ground_truth, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        paths = SamplePaths(
            data_dir=data_dir,
            skeleton=skeleton_path,
            markers=markers_path,
            text=text_path,
            config=config_path,
            ground_truth=gt_path,
        )

    return paths, ground_truth


def load_ground_truth(data_dir: str | Path) -> dict[str, Any]:
    return json.loads((Path(data_dir) / "ground_truth.json").read_text(encoding="utf-8"))


def sample_input_hashes(data_dir: str | Path) -> dict[str, str]:
    data_dir = Path(data_dir)
    skeleton = Skeleton.from_file(data_dir / "skeleton.json")
    text = (data_dir / "action_text.txt").read_text(encoding="utf-8")
    return {
        "skeleton_hash": skeleton.topology_hash(),
        "text_hash": text_sha256(text),
    }
