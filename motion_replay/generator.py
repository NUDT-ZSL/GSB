"""固定种子条件潜变量生成器（要求 3）。

每一步：读取该帧对应的文本条件向量 -> 条件目标姿态（motion_lib 模板）->
以种子 RNG 驱动 AR(1) 潜变量 -> 产生关节旋转增量（目标趋近增量 + 潜变量增量，
并按三链门控调制）-> 积分得到逐帧 Euler 旋转与根位移 -> 骨架 FK 解码关键点。
同一输入与同一种子的输出逐位一致。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import PipelineConfig
from .motion_lib import build_target_track
from .skeleton import Skeleton
from .textparse import CONDITION_COMPONENTS, AlignmentResult


@dataclass
class GeneratedPose:
    num_frames: int
    joint_ids: list[str]
    rotations_deg: np.ndarray  # (M, J, 3)
    increments_deg: np.ndarray  # (M, J, 3)
    root_positions: np.ndarray  # (M, 3)
    latent_trace: np.ndarray  # (M, latent_dim)
    latent_summary: list[dict[str, Any]] = field(default_factory=list)
    condition_matrix_steps: np.ndarray | None = None
    mapped_marker_frames: np.ndarray | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "num_frames": self.num_frames,
            "gen_steps": self.num_frames,
            "joint_ids": self.joint_ids,
            "fps": 30,
            "rotations_deg": self.rotations_deg.tolist(),
            "increments_deg": self.increments_deg.tolist(),
            "root_positions": self.root_positions.tolist(),
            "latent_summary": self.latent_summary,
        }


def _component_index(name: str) -> int:
    return CONDITION_COMPONENTS.index(name)


def generate_pose(
    alignment: AlignmentResult,
    skeleton: Skeleton,
    config: PipelineConfig,
) -> GeneratedPose:
    """运行 gen_steps 步确定性生成。"""
    n_marker_frames = alignment.num_frames or config.gen_steps
    m_steps = int(config.gen_steps)
    if m_steps < 2:
        raise ValueError("gen_steps 至少为 2")

    target_track = build_target_track(alignment.stages, n_marker_frames, skeleton)
    target_rot_full = target_track["rot_target"]
    target_root_full = target_track["root_target"]
    condition_full = alignment.condition_matrix(n_marker_frames)

    # 生成步网格 -> 标记帧网格的确定性映射（样本中二者相等即为恒等）
    mapped = np.rint(np.linspace(0, n_marker_frames - 1, m_steps)).astype(int)
    target_rot = target_rot_full[mapped]  # (M, J, 3)
    target_root = target_root_full[mapped]  # (M, 3)
    cond_steps = condition_full[mapped]  # (M, D)

    rng = np.random.default_rng(int(config.seed))
    j_count = len(skeleton.ids)
    latent_dim = int(config.latent_dim)
    # 固定投影矩阵由种子 RNG 一次性抽取，保证可复现
    projection = (
        rng.standard_normal((j_count * 3, latent_dim))
        * config.latent_projection_scale_deg
        / np.sqrt(max(1, latent_dim))
    )

    chain_gate_idx = {
        "root": _component_index("chain_root"),
        "left": _component_index("chain_left"),
        "right": _component_index("chain_right"),
    }
    joint_chain_gate = np.ones(j_count)
    for j, joint_id in enumerate(skeleton.ids):
        chain = skeleton.by_id[joint_id].chain
        joint_chain_gate[j] = 1.0
        # 门控在每步条件中给出，这里仅记录链映射；逐帧取值在循环内完成

    rotations = np.zeros((m_steps, j_count, 3), dtype=float)
    increments = np.zeros((m_steps, j_count, 3), dtype=float)
    roots = np.zeros((m_steps, 3), dtype=float)
    latent_trace = np.zeros((m_steps, latent_dim), dtype=float)
    latent_summary: list[dict[str, Any]] = []

    z_prev = np.zeros(latent_dim, dtype=float)
    rot_prev = np.zeros((j_count, 3), dtype=float)
    root_prev = np.array([0.0, 0.90, 0.0], dtype=float)
    decay = float(config.latent_decay)
    innovation_scale = np.sqrt(max(0.0, 1.0 - decay * decay))
    energy_idx = _component_index("semantic_energy")

    for t in range(m_steps):
        noise = rng.standard_normal(latent_dim)
        z = decay * z_prev + innovation_scale * noise
        latent_trace[t] = z

        cond = cond_steps[t]
        energy = float(cond[energy_idx])
        condition_scale = 0.55 + 0.9 * energy

        # 潜变量 -> 关节轴增量，并按所属链的条件门控调制
        latent_axis = (projection @ z).reshape(j_count, 3)
        chain_scales = np.array(
            [float(cond[chain_gate_idx[skeleton.by_id[jid].chain]]) for jid in skeleton.ids]
        )
        latent_delta = (
            config.latent_gain
            * condition_scale
            * chain_scales[:, None]
            * latent_axis
        )

        # 条件目标趋近增量（限幅，避免单步突变）
        diff = target_rot[t] - rot_prev
        target_delta = np.clip(diff * config.follow_rate, -config.max_step_deg, config.max_step_deg)
        delta = target_delta + latent_delta
        rotations[t] = rot_prev + delta
        increments[t] = delta

        # 根位移：向条件根轨迹趋近 + 种子潜变量小幅漂移
        root_diff = target_root[t] - root_prev
        root_target_delta = np.clip(root_diff * config.follow_rate, -0.06, 0.06)
        root_drift = config.root_drift_m * z[:3]
        roots[t] = root_prev + root_target_delta + root_drift

        dz_norm = float(np.linalg.norm(z - z_prev))
        latent_summary.append(
            {
                "step": t,
                "mapped_marker_frame": int(mapped[t]),
                "z_mean": round(float(np.mean(z)), 6),
                "z_std": round(float(np.std(z)), 6),
                "z_norm": round(float(np.linalg.norm(z)), 6),
                "dz_norm": round(dz_norm, 6),
                "condition_energy": round(energy, 6),
            }
        )

        z_prev = z
        rot_prev = rotations[t]
        root_prev = roots[t]

    return GeneratedPose(
        num_frames=m_steps,
        joint_ids=list(skeleton.ids),
        rotations_deg=rotations,
        increments_deg=increments,
        root_positions=roots,
        latent_trace=latent_trace,
        latent_summary=latent_summary,
        condition_matrix_steps=cond_steps,
        mapped_marker_frames=mapped,
    )


def decode_generated_positions(
    pose: GeneratedPose, skeleton: Skeleton
) -> np.ndarray:
    """对生成旋转与根位移做层级 FK，得到逐帧关键点 (M, J, 3)。"""
    return skeleton.forward_kinematics(pose.rotations_deg, pose.root_positions)
