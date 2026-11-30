"""基于融合条件潜变量的确定性时序运动生成。

每一步使用由 (seed, step) 独立派生的 RNG 注入确定性运动扰动；
相邻潜变量的变化率被裁剪到文本幅度约束内，输出逐帧运动状态向量。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np

from .condition import FusedCondition, LATENT_DIM, deterministic_rng
from .text_parser import ACTION_SPEED_FACTOR, TextMotion
from .vision import Appearance


@dataclass
class MotionState:
    step: int
    latent: list[float]
    latent_delta_norm: float
    delta_rate: float                 # 相对幅度约束的比例，<=1
    center_x: float
    center_y: float
    velocity_x: float
    velocity_y: float
    head_turn_deg: float
    clamped: bool
    latent_clipped: bool
    position_clamped: bool

    def to_log(self) -> dict:
        data = asdict(self)
        data["latent"] = [round(v, 8) for v in self.latent]
        return data


def base_step_pixels(text_motion: TextMotion, appearance: Appearance) -> float:
    """文本标准幅度下每步的像素位移（按宠物包围盒尺寸归一化）。"""
    x0, y0, x1, y1 = appearance.bbox
    scale = float(max(x1 - x0, y1 - y0))
    return ACTION_SPEED_FACTOR[text_motion.primary_action] * scale


def max_latent_step(text_motion: TextMotion, step_length: float) -> float:
    """潜变量单步最大变化范数：文本幅度 × 步长。"""
    return max(1e-6, 0.35 * text_motion.amplitude * step_length)


def generate_motion_states(
    condition: FusedCondition,
    text_motion: TextMotion,
    appearance: Appearance,
    num_frames: int,
    step_length: float = 1.0,
    previous: list[MotionState] | None = None,
) -> list[MotionState]:
    """生成 num_frames 个运动状态（step 0 为首帧静止状态）。

    previous 存在时复用其状态，并从 len(previous) 继续，保证增量重算时
       RNG 序列与全量生成完全一致。
    """
    if num_frames < 2:
        raise ValueError("num_frames 至少为 2")
    if step_length <= 0:
        raise ValueError("step_length 必须为正数")

    states: list[MotionState] = list(previous) if previous else []
    limit = max_latent_step(text_motion, step_length)
    speed = base_step_pixels(text_motion, appearance) * text_motion.amplitude
    x0, y0, x1, y1 = appearance.bbox
    sprite_w, sprite_h = x1 - x0, y1 - y0

    if not states:
        center_x, center_y = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        states.append(
            MotionState(
                step=0,
                latent=[float(v) for v in condition.latent],
                latent_delta_norm=0.0,
                delta_rate=0.0,
                center_x=center_x,
                center_y=center_y,
                velocity_x=0.0,
                velocity_y=0.0,
                head_turn_deg=0.0,
                clamped=False,
                latent_clipped=False,
                position_clamped=False,
            )
        )

    for step in range(len(states), num_frames):
        rng = deterministic_rng("motion", str(condition.seed), str(step))
        noise = rng.normal(0.0, 1.0, size=LATENT_DIM)
        raw_delta = noise * (0.12 * step_length)
        delta_norm = float(np.linalg.norm(raw_delta))
        latent_clipped = delta_norm > limit
        delta = raw_delta * (min(1.0, limit / delta_norm) if delta_norm > 0 else 1.0)
        rate = float(min(1.0, delta_norm / limit))

        prev = states[-1]
        latent = np.array(prev.latent) + delta

        # 速度：文本方向为主，确定性扰动为小的横向/纵向抖动
        jitter_x = rng.normal(0.0, 1.0) * speed * 0.06
        jitter_y = rng.normal(0.0, 1.0) * speed * 0.06
        velocity_x = text_motion.dir_x * speed + jitter_x
        velocity_y = text_motion.dir_y * speed + jitter_y

        center_x = prev.center_x + velocity_x
        center_y = prev.center_y + velocity_y
        center_x, center_y, position_clamped = _clamp_center(
            center_x, center_y, sprite_w, sprite_h, appearance.width, appearance.height
        )

        head_turn = 0.0
        if text_motion.turn_head:
            head_turn = float(25.0 * np.sin(step * np.pi / 4.0))

        states.append(
            MotionState(
                step=step,
                latent=[float(v) for v in latent],
                latent_delta_norm=float(np.linalg.norm(delta)),
                delta_rate=rate,
                center_x=float(center_x),
                center_y=float(center_y),
                velocity_x=float(velocity_x),
                velocity_y=float(velocity_y),
                head_turn_deg=head_turn,
                latent_clipped=bool(latent_clipped),
                position_clamped=bool(position_clamped),
                clamped=bool(latent_clipped or position_clamped),
            )
        )

    return states


def _clamp_center(
    center_x: float,
    center_y: float,
    sprite_w: int,
    sprite_h: int,
    width: int,
    height: int,
) -> tuple[float, float, bool]:
    min_x, max_x = sprite_w / 2.0, width - sprite_w / 2.0
    min_y, max_y = sprite_h / 2.0, height - sprite_h / 2.0
    clamped = not (min_x <= center_x <= max_x and min_y <= center_y <= max_y)
    if max_x < min_x:
        min_x = max_x = width / 2.0
    if max_y < min_y:
        min_y = max_y = height / 2.0
    return (
        float(np.clip(center_x, min_x, max_x)),
        float(np.clip(center_y, min_y, max_y)),
        clamped,
    )
