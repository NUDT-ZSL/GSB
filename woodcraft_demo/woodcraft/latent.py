"""轨迹条件编码与确定性潜变量推进。

每步把关键帧位置、步进方向、循环计数/相位编码为条件向量，由固定种子初始化
的随机源驱动潜状态沿时间步推进；解码残差叠加到参照轨迹上（约束模式下残差
为亚像素级有界扰动），并据方向与循环相位做工具姿态条件修正。同一种子与
配置下潜变量序列、残差、姿态与最终帧逐位一致。
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any, Optional

import numpy as np

from .config import FRAME_H, FRAME_W
from .trajectories import StepTrajectory

LATENT_DIM = 8
COND_DIM = 8
RESIDUAL_GAIN = 1.6


@dataclass
class LatentTrace:
    step_no: int
    seed: int
    mode: str
    z_seq: np.ndarray
    residual: np.ndarray
    theta: np.ndarray
    condition: np.ndarray
    latent_sha256: str

    def summary(self) -> dict[str, Any]:
        return {
            "step_no": self.step_no,
            "seed": self.seed,
            "mode": self.mode,
            "latent_dim": LATENT_DIM,
            "condition_dim": COND_DIM,
            "frames": int(self.z_seq.shape[0]),
            "z0": [round(float(v), 6) for v in self.z_seq[0]],
            "z_last": [round(float(v), 6) for v in self.z_seq[-1]],
            "residual_rms_px": round(float(np.sqrt(np.mean(self.residual ** 2))), 6),
            "residual_max_abs_px": round(float(np.max(np.abs(self.residual))), 6),
            "theta_min_deg": round(float(np.degrees(self.theta.min())), 4),
            "theta_max_deg": round(float(np.degrees(self.theta.max())), 4),
            "latent_sha256": self.latent_sha256,
        }

    def save_npz(self, path: str) -> None:
        np.savez_compressed(
            path,
            z_seq=self.z_seq,
            residual=self.residual,
            theta=self.theta,
            condition=self.condition,
        )


def _condition_vector(traj: StepTrajectory, t: int) -> np.ndarray:
    kf = traj.keyframes[t]
    f = traj.step.frames_per_stroke
    within_cycle = t % (2 * f)
    return np.asarray([
        kf[0] / FRAME_W,
        kf[1] / FRAME_H,
        traj.direction_img[0],
        traj.direction_img[1],
        traj.cycle_index[t] / max(1, traj.step.cycles - 1),
        traj.stroke_phase[t],
        float(traj.pass_sign[t]),
        within_cycle / max(1, 2 * f - 1),
    ], dtype=np.float64)


def build_latent_trace(
    traj: StepTrajectory,
    seed: int,
    mode: str = "constrained",
    position_override: Optional[np.ndarray] = None,
) -> LatentTrace:
    """生成单步潜变量序列与解码后的端点位置/姿态。

    position_override 仅用于故障注入场景（如漂移演示），直接给定每帧端点。
    """
    step = traj.step
    n = traj.frame_count
    rng = np.random.default_rng(
        np.random.SeedSequence([int(seed) & 0xFFFFFFFF, int(step.step_no), 0x5EED])
    )
    w_cond = rng.normal(0.0, 0.35, size=(LATENT_DIM, COND_DIM))
    w_dec = rng.normal(0.0, 0.22, size=(2, LATENT_DIM))

    condition = np.stack([_condition_vector(traj, t) for t in range(n)], axis=0)
    z_seq = np.zeros((n, LATENT_DIM), dtype=np.float64)
    residual = np.zeros((n, 2), dtype=np.float64)
    theta = np.zeros(n, dtype=np.float64)

    z = rng.normal(0.0, 0.25, size=LATENT_DIM)
    walk = np.zeros(2, dtype=np.float64)
    f = step.frames_per_stroke

    for t in range(n):
        if mode == "legacy":
            # 无轨迹约束的旧图生视频式缓慢漂移：随机游走 + 极弱回归
            walk = walk + rng.normal(0.0, 1.35, size=2) - 0.01 * walk
            res_t = walk
        else:
            z = 0.82 * z + 0.18 * (w_cond @ condition[t]) + rng.normal(0.0, 0.04, size=LATENT_DIM)
            z_seq[t] = z
            res_t = RESIDUAL_GAIN * (w_dec @ z)
        residual[t] = res_t

        cycle_phase = (t % (2 * f)) / max(1, 2 * f)
        rhythm = 0.05 * math.sin(2.0 * math.pi * cycle_phase)
        latent_pose = 0.02 * float(z[0]) if mode != "legacy" else 0.0
        theta[t] = traj.theta_base + rhythm + latent_pose

    if mode != "legacy":
        z_hash = hashlib.sha256(z_seq.tobytes()).hexdigest()
    else:
        z_hash = hashlib.sha256(residual.tobytes()).hexdigest()

    trace = LatentTrace(
        step_no=step.step_no, seed=int(seed), mode=mode,
        z_seq=z_seq, residual=residual, theta=theta, condition=condition,
        latent_sha256=z_hash,
    )

    if position_override is not None:
        override = np.asarray(position_override, dtype=np.float64)
        if override.shape != (n, 2):
            raise ValueError(f"position_override 形状应为 ({n},2)，实际 {override.shape}")
        trace.residual = override - traj.keyframes
    return trace


def decode_positions(traj: StepTrajectory, trace: LatentTrace) -> np.ndarray:
    """解码：参照关键帧 + 潜变量残差 = 生成帧端点位置。"""
    return traj.keyframes + trace.residual
