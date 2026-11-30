"""运动状态引导的确定性帧解码。

背景使用分割阶段修复出的纯背景，宠物外观直接复用首帧 sprite（像素不重绘、
不重采样颜色）。转头用头部区域的确定性横向刚性平移表达，像素颜色集合保持
不变，因此主色直方图在所有帧间严格一致。
"""

from __future__ import annotations

import numpy as np
from PIL import Image

from .motion import MotionState
from .vision import Appearance

HEAD_REGION_RATIO = 0.42


def decode_frames(
    appearance: Appearance,
    states: list[MotionState],
) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """返回 (帧序列, 每帧宠物布尔掩码)，掩码与实际贴帧像素严格对应。"""
    background = Image.fromarray(appearance.background, mode="RGB")
    base_sprite = Image.fromarray(appearance.sprite, mode="RGBA")
    sprite_w, sprite_h = base_sprite.size

    frames: list[np.ndarray] = []
    masks: list[np.ndarray] = []
    for state in states:
        frame = background.copy()
        sprite = base_sprite
        if state.head_turn_deg != 0.0:
            sprite = _rotate_head(base_sprite, state.head_turn_deg)
        x0 = int(round(state.center_x - sprite_w / 2.0))
        y0 = int(round(state.center_y - sprite_h / 2.0))
        full_alpha = Image.new("L", (appearance.width, appearance.height), 0)
        full_alpha.paste(sprite.getchannel("A"), (x0, y0))
        mask = np.asarray(full_alpha, dtype=np.uint8) > 0
        frame.paste(sprite, (x0, y0), sprite)
        frames.append(np.asarray(frame, dtype=np.uint8))
        masks.append(mask)
    return frames, masks


def _rotate_head(sprite: Image.Image, angle_deg: float) -> Image.Image:
    """用头部区域的横向刚性平移表达转头，避免重采样产生颜色漂移。"""
    width, height = sprite.size
    head_height = max(1, int(round(height * HEAD_REGION_RATIO)))
    head = sprite.crop((0, 0, width, head_height))
    result = sprite.copy()
    shift = int(round(np.clip(angle_deg / 25.0, -1.0, 1.0) * 3))
    shifted = Image.new("RGBA", (width, head_height), (0, 0, 0, 0))
    shifted.paste(head, (shift, 0), head)
    result.paste(shifted, (0, 0), shifted)
    return result
