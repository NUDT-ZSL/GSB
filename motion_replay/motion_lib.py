"""确定性跳跃动作模板库。

样本生成器用本库构造“干净真值动作”，流水线生成器用同一套阶段语义先验作为
条件目标；两者共享语义映射（朝向/幅度关键词），因此正确文本解析出的条件与
样本内嵌阶段边界天然一致，而错误/矛盾文本会使目标轨迹偏离标记真值。
"""
from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from .skeleton import Skeleton

STAGE_IDS = ("prepare", "takeoff", "flight", "landing")
STAGE_CANONICAL_ORDER = {stage: i for i, stage in enumerate(STAGE_IDS)}
STAGE_CN = {
    "prepare": "预备",
    "takeoff": "起跳",
    "flight": "腾空",
    "landing": "落地",
}

# 朝向语义 -> 根节点偏航角（度，绕 Y；+Z 为角色前方，+X 为右侧）
ORIENTATION_KEYWORDS: tuple[tuple[str, float], ...] = (
    ("正前方", 0.0),
    ("面朝前方", 0.0),
    ("朝向正前", 0.0),
    ("朝前", 0.0),
    ("向前", 0.0),
    ("正面", 0.0),
    ("前方", 0.0),
    ("左前方", -25.0),
    ("右前方", 25.0),
    ("左侧", -90.0),
    ("向左转", -90.0),
    ("向左", -90.0),
    ("左边", -90.0),
    ("右侧", 90.0),
    ("向右转", 90.0),
    ("向右", 90.0),
    ("右边", 90.0),
    ("向后", 180.0),
    ("背对", 180.0),
    ("后方", 180.0),
)

# 幅度语义 -> 幅度系数（0..1），长词优先由调用方按顺序匹配
AMPLITUDE_KEYWORDS: tuple[tuple[str, float], ...] = (
    ("充分", 1.0),
    ("全力", 1.0),
    ("有力", 1.0),
    ("大幅度", 1.0),
    ("幅度大", 1.0),
    ("很高", 1.0),
    ("高度高", 1.0),
    ("高", 1.0),
    ("大", 1.0),
    ("快速", 1.0),
    ("适中", 0.75),
    ("中等", 0.7),
    ("一般", 0.65),
    ("轻微", 0.45),
    ("轻柔", 0.4),
    ("较小", 0.45),
    ("小", 0.45),
    ("低", 0.45),
)

# 阶段动作语义 -> 链门控关键词（根链恒激活）
CHAIN_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("leg", ("屈膝", "下蹲", "蹬地", "蹬伸", "双腿", "双脚", "收腿", "着地", "缓冲", "起跳", "落地", "腿")),
    ("arm", ("摆臂", "双臂", "手臂", "上举", "前伸", "摆动", "臂")),
)

GROUND_TARGET_FOOT_Y = 0.02


def match_orientation(text: str) -> tuple[float | None, str | None]:
    for word, yaw in ORIENTATION_KEYWORDS:
        if word in text:
            return yaw, word
    return None, None


def match_amplitude(text: str) -> tuple[float, str]:
    for word, value in AMPLITUDE_KEYWORDS:
        if word in text:
            return value, word
    return 0.8, "default"


def chain_gates_from_text(text: str, stage_id: str) -> dict[str, float]:
    """返回 root/left/right 三链与左右上下肢门控。"""
    gates = {"root": 1.0, "left": 1.0, "right": 1.0}
    has_leg = any(k in text for _, kws in CHAIN_KEYWORDS for k in kws if _ == "leg")
    has_arm = any(k in text for _, kws in CHAIN_KEYWORDS for k in kws if _ == "arm")
    # 阶段默认先验：跳跃四阶段均含腿；腾空/起跳/落地含臂部摆动
    stage_leg = stage_id in STAGE_IDS
    stage_arm = stage_id in ("prepare", "takeoff", "flight", "landing")
    leg_on = 1.0 if (has_leg or stage_leg) else 0.0
    arm_on = 1.0 if (has_arm or stage_arm) else 0.0
    gates.update(
        {
            "arm_l": arm_on,
            "arm_r": arm_on,
            "leg_l": leg_on,
            "leg_r": leg_on,
        }
    )
    return gates


def _smoothstep(s: float) -> float:
    s = min(1.0, max(0.0, s))
    return s * s * (3.0 - 2.0 * s)


# 每个阶段的关键帧 Knot：(u, 关节Euler字典, 根位置xyz, 根Euler)
# 角度单位度；符号遵循 skeleton.py 的 FK 约定（膝/肘 rx 正值为屈曲折角）。
KNOTS: dict[str, list[tuple[float, dict[str, tuple[float, float, float]], tuple[float, float, float], tuple[float, float, float]]]] = {
    "prepare": [
        (
            0.0,
            {
                "root": (0.0, 0.0, 0.0),
                "hip_l": (-8.0, 0.0, 0.0), "hip_r": (-8.0, 0.0, 0.0),
                "knee_l": (10.0, 0.0, 0.0), "knee_r": (10.0, 0.0, 0.0),
                "ankle_l": (2.0, 0.0, 0.0), "ankle_r": (2.0, 0.0, 0.0),
                "shoulder_l": (10.0, 0.0, 0.0), "shoulder_r": (10.0, 0.0, 0.0),
                "elbow_l": (8.0, 0.0, 0.0), "elbow_r": (8.0, 0.0, 0.0),
            },
            (0.0, 0.90, 0.0), (0.0, 0.0, 0.0),
        ),
        (
            0.55,
            {
                "root": (8.0, 0.0, 0.0),
                "hip_l": (-38.0, 0.0, 0.0), "hip_r": (-38.0, 0.0, 0.0),
                "knee_l": (72.0, 0.0, 0.0), "knee_r": (72.0, 0.0, 0.0),
                "ankle_l": (-18.0, 0.0, 0.0), "ankle_r": (-18.0, 0.0, 0.0),
                "shoulder_l": (28.0, 0.0, 0.0), "shoulder_r": (28.0, 0.0, 0.0),
                "elbow_l": (25.0, 0.0, 0.0), "elbow_r": (25.0, 0.0, 0.0),
                "chest": (6.0, 0.0, 0.0),
            },
            (0.0, 0.74, -0.02), (8.0, 0.0, 0.0),
        ),
        (
            1.0,
            {
                "root": (14.0, 0.0, 0.0),
                "hip_l": (-62.0, 0.0, 0.0), "hip_r": (-62.0, 0.0, 0.0),
                "knee_l": (128.0, 0.0, 0.0), "knee_r": (128.0, 0.0, 0.0),
                "ankle_l": (-34.0, 0.0, 0.0), "ankle_r": (-34.0, 0.0, 0.0),
                "shoulder_l": (38.0, 0.0, 0.0), "shoulder_r": (38.0, 0.0, 0.0),
                "elbow_l": (34.0, 0.0, 0.0), "elbow_r": (34.0, 0.0, 0.0),
                "chest": (10.0, 0.0, 0.0),
            },
            (0.0, 0.60, -0.05), (14.0, 0.0, 0.0),
        ),
    ],
    "takeoff": [
        (
            0.0,
            {  # 与 prepare 终点连续（深蹲蓄力）
                "root": (14.0, 0.0, 0.0),
                "hip_l": (-62.0, 0.0, 0.0), "hip_r": (-62.0, 0.0, 0.0),
                "knee_l": (128.0, 0.0, 0.0), "knee_r": (128.0, 0.0, 0.0),
                "ankle_l": (-34.0, 0.0, 0.0), "ankle_r": (-34.0, 0.0, 0.0),
                "shoulder_l": (38.0, 0.0, 0.0), "shoulder_r": (38.0, 0.0, 0.0),
                "elbow_l": (34.0, 0.0, 0.0), "elbow_r": (34.0, 0.0, 0.0),
                "chest": (10.0, 0.0, 0.0),
            },
            (0.0, 0.60, -0.05), (14.0, 0.0, 0.0),
        ),
        (
            0.5,
            {
                "root": (6.0, 0.0, 0.0),
                "hip_l": (-28.0, 0.0, 0.0), "hip_r": (-28.0, 0.0, 0.0),
                "knee_l": (52.0, 0.0, 0.0), "knee_r": (52.0, 0.0, 0.0),
                "ankle_l": (-6.0, 0.0, 0.0), "ankle_r": (-6.0, 0.0, 0.0),
                "shoulder_l": (-70.0, 0.0, 0.0), "shoulder_r": (-70.0, 0.0, 0.0),
                "elbow_l": (22.0, 0.0, 0.0), "elbow_r": (22.0, 0.0, 0.0),
                "chest": (4.0, 0.0, 0.0),
            },
            (0.0, 0.80, 0.12), (6.0, 0.0, 0.0),
        ),
        (
            1.0,
            {  # 蹬伸完成、脚尖离地
                "root": (-2.0, 0.0, 0.0),
                "hip_l": (-6.0, 0.0, 0.0), "hip_r": (-6.0, 0.0, 0.0),
                "knee_l": (8.0, 0.0, 0.0), "knee_r": (8.0, 0.0, 0.0),
                "ankle_l": (28.0, 0.0, 0.0), "ankle_r": (28.0, 0.0, 0.0),
                "shoulder_l": (-150.0, 0.0, 0.0), "shoulder_r": (-150.0, 0.0, 0.0),
                "elbow_l": (18.0, 0.0, 0.0), "elbow_r": (18.0, 0.0, 0.0),
                "chest": (-2.0, 0.0, 0.0),
            },
            (0.0, 1.02, 0.28), (-2.0, 0.0, 0.0),
        ),
    ],
    "flight": [
        (
            0.0,
            {  # 与 takeoff 终点连续
                "root": (-2.0, 0.0, 0.0),
                "hip_l": (-6.0, 0.0, 0.0), "hip_r": (-6.0, 0.0, 0.0),
                "knee_l": (8.0, 0.0, 0.0), "knee_r": (8.0, 0.0, 0.0),
                "ankle_l": (28.0, 0.0, 0.0), "ankle_r": (28.0, 0.0, 0.0),
                "shoulder_l": (-150.0, 0.0, 0.0), "shoulder_r": (-150.0, 0.0, 0.0),
                "elbow_l": (18.0, 0.0, 0.0), "elbow_r": (18.0, 0.0, 0.0),
            },
            (0.0, 1.02, 0.28), (-2.0, 0.0, 0.0),
        ),
        (
            0.5,
            {  # 空中收腿屈膝、双臂上举
                "root": (4.0, 0.0, 0.0),
                "hip_l": (-72.0, 0.0, 0.0), "hip_r": (-72.0, 0.0, 0.0),
                "knee_l": (112.0, 0.0, 0.0), "knee_r": (112.0, 0.0, 0.0),
                "ankle_l": (10.0, 0.0, 0.0), "ankle_r": (10.0, 0.0, 0.0),
                "shoulder_l": (-165.0, 0.0, 0.0), "shoulder_r": (-165.0, 0.0, 0.0),
                "elbow_l": (42.0, 0.0, 0.0), "elbow_r": (42.0, 0.0, 0.0),
                "chest": (5.0, 0.0, 0.0),
            },
            (0.0, 1.33, 0.52), (4.0, 0.0, 0.0),
        ),
        (
            1.0,
            {  # 展开准备落地
                "root": (6.0, 0.0, 0.0),
                "hip_l": (-30.0, 0.0, 0.0), "hip_r": (-30.0, 0.0, 0.0),
                "knee_l": (38.0, 0.0, 0.0), "knee_r": (38.0, 0.0, 0.0),
                "ankle_l": (6.0, 0.0, 0.0), "ankle_r": (6.0, 0.0, 0.0),
                "shoulder_l": (-120.0, 0.0, 0.0), "shoulder_r": (-120.0, 0.0, 0.0),
                "elbow_l": (30.0, 0.0, 0.0), "elbow_r": (30.0, 0.0, 0.0),
                "chest": (4.0, 0.0, 0.0),
            },
            (0.0, 1.05, 0.72), (6.0, 0.0, 0.0),
        ),
    ],
    "landing": [
        (
            0.0,
            {  # 与 flight 终点连续，前脚触地
                "root": (6.0, 0.0, 0.0),
                "hip_l": (-30.0, 0.0, 0.0), "hip_r": (-30.0, 0.0, 0.0),
                "knee_l": (38.0, 0.0, 0.0), "knee_r": (38.0, 0.0, 0.0),
                "ankle_l": (6.0, 0.0, 0.0), "ankle_r": (6.0, 0.0, 0.0),
                "shoulder_l": (-120.0, 0.0, 0.0), "shoulder_r": (-120.0, 0.0, 0.0),
                "elbow_l": (30.0, 0.0, 0.0), "elbow_r": (30.0, 0.0, 0.0),
            },
            (0.0, 1.05, 0.72), (6.0, 0.0, 0.0),
        ),
        (
            0.35,
            {  # 屈膝缓冲最深点
                "root": (12.0, 0.0, 0.0),
                "hip_l": (-66.0, 0.0, 0.0), "hip_r": (-66.0, 0.0, 0.0),
                "knee_l": (128.0, 0.0, 0.0), "knee_r": (128.0, 0.0, 0.0),
                "ankle_l": (-30.0, 0.0, 0.0), "ankle_r": (-30.0, 0.0, 0.0),
                "shoulder_l": (-70.0, 0.0, 0.0), "shoulder_r": (-70.0, 0.0, 0.0),
                "elbow_l": (52.0, 0.0, 0.0), "elbow_r": (52.0, 0.0, 0.0),
                "chest": (9.0, 0.0, 0.0),
            },
            (0.0, 0.62, 0.82), (12.0, 0.0, 0.0),
        ),
        (
            1.0,
            {  # 恢复直立
                "root": (0.0, 0.0, 0.0),
                "hip_l": (-6.0, 0.0, 0.0), "hip_r": (-6.0, 0.0, 0.0),
                "knee_l": (8.0, 0.0, 0.0), "knee_r": (8.0, 0.0, 0.0),
                "ankle_l": (2.0, 0.0, 0.0), "ankle_r": (2.0, 0.0, 0.0),
                "shoulder_l": (6.0, 0.0, 0.0), "shoulder_r": (6.0, 0.0, 0.0),
                "elbow_l": (10.0, 0.0, 0.0), "elbow_r": (10.0, 0.0, 0.0),
                "chest": (0.0, 0.0, 0.0),
            },
            (0.0, 0.90, 0.90), (0.0, 0.0, 0.0),
        ),
    ],
}

NEUTRAL_ROOT_Y = 0.90


def sample_stage_knots(stage_id: str, u: float) -> tuple[dict[str, tuple[float, float, float]], np.ndarray, np.ndarray]:
    """在阶段关键帧轨道上按 smoothstep 采样，返回关节 Euler 字典、根位置、根 Euler。"""
    knots = KNOTS[stage_id]
    u = min(1.0, max(0.0, float(u)))
    if u <= knots[0][0]:
        _, rot_dict, root_pos, root_rot = knots[0]
        return dict(rot_dict), np.array(root_pos, dtype=float), np.array(root_rot, dtype=float)
    if u >= knots[-1][0]:
        _, rot_dict, root_pos, root_rot = knots[-1]
        return dict(rot_dict), np.array(root_pos, dtype=float), np.array(root_rot, dtype=float)
    for i in range(len(knots) - 1):
        u0, d0, p0, r0 = knots[i]
        u1, d1, p1, r1 = knots[i + 1]
        if u0 <= u <= u1:
            s = _smoothstep((u - u0) / max(1e-9, u1 - u0))
            rot_dict: dict[str, tuple[float, float, float]] = {}
            for joint_id, triple in d0.items():
                other = d1.get(joint_id, triple)
                rot_dict[joint_id] = tuple(
                    float(a + s * (b - a)) for a, b in zip(triple, other)
                )  # type: ignore[return-value]
            # 目标关键帧中新增的关节按零补全
            for joint_id, triple in d1.items():
                rot_dict.setdefault(joint_id, tuple(float(v) for v in triple))  # type: ignore[arg-type]
            root_pos = np.array(p0, dtype=float) + s * (
                np.array(p1, dtype=float) - np.array(p0, dtype=float)
            )
            root_rot = np.array(r0, dtype=float) + s * (
                np.array(r1, dtype=float) - np.array(r0, dtype=float)
            )
            return rot_dict, root_pos, root_rot
    raise RuntimeError(f"阶段 {stage_id} 关键帧采样失败 u={u}")


def _apply_semantics(
    rot_dict: dict[str, tuple[float, float, float]],
    root_pos: np.ndarray,
    root_rot: np.ndarray,
    amplitude: float,
    yaw_deg: float,
) -> tuple[dict[str, tuple[float, float, float]], np.ndarray, np.ndarray]:
    """幅度系数相对中性姿态缩放关节行程与根高度起伏；朝向偏航作用于根。"""
    scaled: dict[str, tuple[float, float, float]] = {}
    for joint_id, triple in rot_dict.items():
        if joint_id == "root":
            continue
        scaled[joint_id] = tuple(float(v) * amplitude for v in triple)  # type: ignore[return-value]
    root_pos = root_pos.copy()
    root_pos[1] = NEUTRAL_ROOT_Y + amplitude * (root_pos[1] - NEUTRAL_ROOT_Y)
    root_rot = root_rot.copy()
    root_rot[0] = root_rot[0] * amplitude
    root_rot[1] = root_rot[1] + yaw_deg
    if abs(yaw_deg) > 1e-9:
        yaw_rad = np.deg2rad(yaw_deg)
        cos_y, sin_y = np.cos(yaw_rad), np.sin(yaw_rad)
        x, z = root_pos[0], root_pos[2]
        root_pos[0] = cos_y * x + sin_y * z
        root_pos[2] = -sin_y * x + cos_y * z
    if "root" in rot_dict:
        root_triple = rot_dict["root"]
        root_rot[0] = root_triple[0] * amplitude + root_rot[0] * 0.0
        root_rot[1] = root_triple[1] + yaw_deg
    return scaled, root_pos, root_rot


def build_target_track(
    stages: Sequence[Any],
    num_frames: int,
    skeleton: Skeleton,
) -> dict[str, np.ndarray]:
    """把解析出的阶段条件展开为逐帧条件目标轨道。

    stages 元素需具备 ``stage_id/start_frame/end_frame/amplitude/yaw_deg`` 属性或键。
    返回 ``rot_target (N,J,3)``、``root_target (N,3)``、``frame_stage (N,)``、
    ``frame_u (N,)``、``ground_flag (N,)``。
    """
    joint_ids = skeleton.ids
    j_index = {jid: i for i, jid in enumerate(joint_ids)}
    rot_target = np.zeros((num_frames, len(joint_ids), 3), dtype=float)
    # 未被文本阶段覆盖的帧保持中性站立根位（对齐模块另行告警，不静默补阶段）
    root_target = np.tile(
        np.array([0.0, NEUTRAL_ROOT_Y, 0.0], dtype=float), (num_frames, 1)
    )
    frame_stage = np.full(num_frames, -1, dtype=int)
    frame_u = np.zeros(num_frames, dtype=float)
    ground_flag = np.zeros(num_frames, dtype=bool)

    ordered = sorted(stages, key=lambda s: _get(s, "ordinal", _get(s, "start_frame", 0)))
    for stage in ordered:
        stage_id = _get(stage, "stage_id")
        start = int(_get(stage, "start_frame"))
        end = int(_get(stage, "end_frame"))
        amplitude = float(_get(stage, "amplitude", 0.8))
        yaw = float(_get(stage, "yaw_deg", 0.0) or 0.0)
        if stage_id not in KNOTS or end < start:
            continue
        start = max(0, start)
        end = min(num_frames - 1, end)
        for f in range(start, end + 1):
            u = 0.0 if end == start else (f - start) / (end - start)
            rot_dict, root_pos, root_rot = sample_stage_knots(stage_id, u)
            rot_dict, root_pos, root_rot = _apply_semantics(
                rot_dict, root_pos, root_rot, amplitude, yaw
            )
            # 根节点自身的 Euler 以根轨道为准
            rot_target[f, j_index[skeleton.root_id], :] = root_rot
            for joint_id, triple in rot_dict.items():
                if joint_id in j_index and joint_id != skeleton.root_id:
                    rot_target[f, j_index[joint_id], :] = triple
            root_target[f, :] = root_pos
            frame_stage[f] = STAGE_CANONICAL_ORDER.get(stage_id, -1)
            frame_u[f] = u
            if stage_id in ("prepare", "landing"):
                ground_flag[f] = True
            elif stage_id == "takeoff" and u <= 0.45:
                ground_flag[f] = True

    # 未被任何阶段覆盖的帧保持中性目标（对齐模块会另行告警，不静默补阶段）
    _apply_grounding(root_target, rot_target, ground_flag, skeleton)
    return {
        "rot_target": rot_target,
        "root_target": root_target,
        "frame_stage": frame_stage,
        "frame_u": frame_u,
        "ground_flag": ground_flag,
    }


def _apply_grounding(
    root_target: np.ndarray,
    rot_target: np.ndarray,
    ground_flag: np.ndarray,
    skeleton: Skeleton,
) -> None:
    """对着地阶段做根高度修正，使最低足部标记接近地面目标高度。"""
    if not np.any(ground_flag):
        return
    positions = skeleton.forward_kinematics(rot_target, root_target)
    foot_idx = [skeleton.index[m] for m in skeleton.foot_markers if m in skeleton.index]
    foot_min_y = positions[:, foot_idx, 1].min(axis=1)
    correction = np.clip(GROUND_TARGET_FOOT_Y - foot_min_y, -0.22, 0.22)
    correction[~ground_flag] = 0.0
    root_target[:, 1] += correction


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)
