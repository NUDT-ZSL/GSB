"""确定性手势轨迹与浑浊参数生成器。

按固定整数种子产出带已知关节真值与浑浊度标注的样本，
并支持注入三类退化样本：轨迹缺失、关节越界、浑浊度超范围。
"""

from __future__ import annotations

import numpy as np

from .config import GESTURES, JOINTS, RunConfig, TURBIDITY_MAX
from .errors import InputError

DEGRADE_KINDS = ["missing-trajectory", "joint-out-of-bounds", "turbidity-out-of-range"]

# 各手势类别的基础手型（局部坐标，单位米），行与 JOINTS 一一对应
_BASE_POSES = {
    # wrist, palm, thumb, index, middle, ring, pinky
    "ok": np.array(
        [
            [0.00, 0.00, 0.00],
            [0.00, 0.10, 0.00],
            [0.06, 0.14, 0.02],
            [0.03, 0.20, 0.02],
            [-0.02, 0.24, 0.00],
            [-0.05, 0.22, 0.00],
            [-0.08, 0.19, 0.00],
        ]
    ),
    "thumbs_up": np.array(
        [
            [0.00, 0.00, 0.00],
            [0.00, 0.10, 0.00],
            [0.02, 0.22, 0.02],
            [0.07, 0.12, -0.02],
            [0.06, 0.09, -0.02],
            [0.05, 0.06, -0.02],
            [0.04, 0.03, -0.02],
        ]
    ),
    "point": np.array(
        [
            [0.00, 0.00, 0.00],
            [0.00, 0.10, 0.00],
            [0.06, 0.12, 0.00],
            [0.01, 0.26, 0.02],
            [0.05, 0.10, -0.02],
            [0.04, 0.07, -0.02],
            [0.03, 0.04, -0.02],
        ]
    ),
    "wave": np.array(
        [
            [0.00, 0.00, 0.00],
            [0.00, 0.10, 0.00],
            [0.07, 0.13, 0.01],
            [0.04, 0.24, 0.01],
            [0.00, 0.26, 0.01],
            [-0.04, 0.24, 0.01],
            [-0.08, 0.21, 0.01],
        ]
    ),
    "stop": np.array(
        [
            [0.00, 0.00, 0.00],
            [0.00, 0.10, 0.00],
            [0.08, 0.14, 0.00],
            [0.05, 0.26, 0.00],
            [0.01, 0.28, 0.00],
            [-0.03, 0.26, 0.00],
            [-0.07, 0.22, 0.00],
        ]
    ),
}


class GestureSample:
    """一个带真值标注的生成样本。"""

    def __init__(
        self,
        gesture: str,
        trajectory: np.ndarray,
        turbidity: np.ndarray,
        light: np.ndarray,
        distance: np.ndarray,
    ):
        self.gesture = gesture
        self.trajectory = trajectory  # (frames, n_joints, 3) 世界坐标
        self.turbidity = turbidity  # (frames,)
        self.light = light  # (frames,)
        self.distance = distance  # (frames,)

    def validate(self, config: RunConfig) -> None:
        """业务要求 1：轨迹行列数与帧数不符时抛出 E_INPUT。"""
        traj = np.asarray(self.trajectory)
        if traj.ndim != 3 or traj.shape[2] != 3:
            raise InputError(
                "trajectory",
                f"轨迹须为 (frames, joints, 3) 三维数组，得到形状 {traj.shape}",
            )
        if traj.shape[0] != config.frames:
            raise InputError(
                "trajectory.frames",
                f"轨迹帧数 {traj.shape[0]} 与配置帧数 {config.frames} 不符",
            )
        if traj.shape[1] != len(JOINTS):
            raise InputError(
                "trajectory.joints",
                f"轨迹关节数 {traj.shape[1]} 与定义 {len(JOINTS)} 不符",
            )
        if not np.all(np.isfinite(traj)):
            raise InputError("trajectory", "轨迹包含缺失（非有限）数值")
        for name, arr in (
            ("turbidity", self.turbidity),
            ("light", self.light),
            ("distance", self.distance),
        ):
            arr = np.asarray(arr)
            if arr.shape != (config.frames,):
                raise InputError(
                    name, f"{name} 须为 (frames,) 向量，得到形状 {arr.shape}"
                )
        if np.any(self.turbidity < 0) or np.any(self.turbidity > TURBIDITY_MAX):
            raise InputError(
                "turbidity",
                f"浑浊度超范围 [0, {TURBIDITY_MAX}]，"
                f"得到 [{self.turbidity.min()}, {self.turbidity.max()}]",
            )


def generate_sample(config: RunConfig) -> GestureSample:
    """按固定种子生成平滑手势轨迹与逐帧浑浊/光照/距离参数。"""
    rng = np.random.default_rng(config.seed)
    gesture = config.gesture or GESTURES[rng.integers(0, len(GESTURES))]
    base = _BASE_POSES[gesture] * 1.3  # 放大手型，保证关节在屏幕上可分辨
    base = base.copy()
    base[:, 1] *= -1.0  # 图像坐标 y 向下，翻转使手指朝上
    frames = config.frames
    t = np.arange(frames, dtype=np.float64)

    # 手部中心沿平滑三维轨迹运动（低频正弦叠加，保证相邻帧位移平滑）
    amp = rng.uniform(0.04, 0.08, size=3)
    freq = rng.uniform(0.5, 1.0, size=3)  # 整个片段内的周期数
    phase = rng.uniform(0, 2 * np.pi, size=3)
    center = np.stack(
        [amp[i] * np.sin(2 * np.pi * freq[i] * t / frames + phase[i]) for i in range(3)],
        axis=-1,
    )
    depth0 = rng.uniform(1.0, 1.6)
    center[:, 2] += depth0

    # 手部绕竖直轴缓慢摆动
    swing = 0.2 * np.sin(2 * np.pi * t / frames + phase[0])
    cos_s, sin_s = np.cos(swing), np.sin(swing)
    trajectory = np.empty((frames, len(JOINTS), 3))
    for f in range(frames):
        rot = np.array(
            [[cos_s[f], 0.0, sin_s[f]], [0.0, 1.0, 0.0], [-sin_s[f], 0.0, cos_s[f]]]
        )
        trajectory[f] = base @ rot.T + center[f]

    # 逐帧浑浊度围绕基线缓慢波动，光照与目标距离同理
    turb_wave = 0.05 * config.turbidity * np.sin(2 * np.pi * t / frames + phase[1])
    turbidity = np.clip(config.turbidity + turb_wave, 0.0, TURBIDITY_MAX)
    light = rng.uniform(0.8, 1.0) * (1.0 + 0.05 * np.sin(2 * np.pi * t / frames))
    distance = np.linalg.norm(center, axis=-1)

    return GestureSample(gesture, trajectory, turbidity, light, distance)


def inject_degradation(
    sample: GestureSample, kind: str, config: RunConfig
) -> GestureSample:
    """按类型注入退化样本，供各核验环节使用（业务要求 6）。"""
    if kind not in DEGRADE_KINDS:
        raise InputError("degrade", f"未知退化类型 {kind!r}，可选 {DEGRADE_KINDS}")
    traj = sample.trajectory.copy()
    turb = sample.turbidity.copy()
    if kind == "missing-trajectory":
        # 轨迹缺失：尾部帧丢失，行数与配置帧数不符
        traj = traj[: max(1, config.frames - max(1, config.frames // 4))]
    elif kind == "joint-out-of-bounds":
        # 关节越界：部分帧关节被推出画面（世界坐标大幅平移）
        n_bad = max(1, config.frames // 5)
        traj[:n_bad, :, 0] += 50.0
    elif kind == "turbidity-out-of-range":
        # 浑浊度超范围
        turb[: max(1, config.frames // 3)] = TURBIDITY_MAX + 1.0
    return GestureSample(sample.gesture, traj, turb, sample.light, sample.distance)
