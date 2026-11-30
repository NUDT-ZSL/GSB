"""把自然语言行为描述解析为结构化运动参数。

支持的语义：
  动作：坐 / 站立 / 起身 / 行走 / 跑 / 跳跃 / 转头
  方向：左/右/上/下/左上/左下/右上/右下（含"画面/向/朝"前缀）
  幅度：缓慢/小步/正常/快步/大步
  持续：N 帧 / N 秒
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import re

from .errors import ERR_TEXT_DIRECTION, ERR_TEXT_PARSE, PetMotionError


@dataclass(frozen=True)
class TextMotion:
    """文本解析得到的运动参数。"""

    raw_text: str
    primary_action: str                 # sit/stand/turn/walk/run/hop
    all_actions: tuple[str, ...]
    turn_head: bool
    locomotion: bool                    # 是否含位移类动作
    direction_word: str | None          # 原始方向词
    direction_deg: float | None         # 图像坐标系角度，x 向右、y 向下
    dir_x: float
    dir_y: float
    amplitude: float                    # 幅度系数，1.0 为标准
    duration_frames: int | None         # 文本显式指定的持续帧数


# 复合方向必须排在单字方向之前匹配
_DIRECTION_LEXICON = (
    ("左上", "left_up"),
    ("左下", "left_down"),
    ("右上", "right_up"),
    ("右下", "right_down"),
    ("向左", "left"),
    ("朝左", "left"),
    ("往左", "left"),
    ("左", "left"),
    ("向右", "right"),
    ("朝右", "right"),
    ("往右", "right"),
    ("右", "right"),
    ("向上", "up"),
    ("朝上", "up"),
    ("往上", "up"),
    ("上", "up"),
    ("向下", "down"),
    ("朝下", "down"),
    ("往下", "down"),
    ("下", "down"),
)

# 图像坐标（x 右、y 下）下的单位向量与角度
_DIRECTION_VECTORS = {
    "right": (1.0, 0.0, 0.0),
    "left": (-1.0, 0.0, 180.0),
    "down": (0.0, 1.0, 90.0),
    "up": (0.0, -1.0, 270.0),
    "right_down": (math.sqrt(0.5), math.sqrt(0.5), 45.0),
    "right_up": (math.sqrt(0.5), -math.sqrt(0.5), 315.0),
    "left_down": (-math.sqrt(0.5), math.sqrt(0.5), 135.0),
    "left_up": (-math.sqrt(0.5), -math.sqrt(0.5), 225.0),
}

# (关键词, 规范化动作, 是否产生位移)
_ACTION_LEXICON = (
    ("跳跃", "hop", True),
    ("跳", "hop", True),
    ("跑", "run", True),
    ("行走", "walk", True),
    ("走路", "walk", True),
    ("走", "walk", True),
    ("起身", "stand", True),
    ("站起", "stand", True),
    ("站立", "stand", False),
    ("坐着", "sit", False),
    ("坐姿", "sit", False),
    ("坐下", "sit", False),
    ("坐", "sit", False),
)

_AMPLITUDE_LEXICON = (
    ("缓慢", 0.5),
    ("慢速", 0.5),
    ("小步", 0.6),
    ("快步", 1.5),
    ("大步", 1.6),
    ("快速", 1.8),
    ("全速", 2.0),
)

# 动作在标准幅度下每步的像素位移系数（相对于首帧包围盒尺寸）
ACTION_SPEED_FACTOR = {
    "sit": 0.0,
    "stand": 0.02,
    "turn": 0.0,
    "walk": 0.06,
    "run": 0.12,
    "hop": 0.1,
}


def parse_behavior_text(text: str) -> TextMotion:
    """解析中文行为描述，无法解析时抛 PetMotionError。"""
    if not isinstance(text, str) or not text.strip():
        raise PetMotionError(ERR_TEXT_PARSE, "行为描述为空，无法解析运动参数")

    direction_word = None
    for word, canonical in _DIRECTION_LEXICON:
        if word in text:
            direction_word = canonical
            break

    all_actions: list[str] = []
    locomotion = False
    for word, canonical, moves in _ACTION_LEXICON:
        if word in text and canonical not in all_actions:
            all_actions.append(canonical)
            locomotion = locomotion or moves

    turn_head = "转头" in text or "扭头" in text
    if turn_head and "turn" not in all_actions:
        all_actions.append("turn")

    if not all_actions:
        raise PetMotionError(
            ERR_TEXT_PARSE,
            f"行为描述无法解析出动作类型：{text!r}",
        )

    # 位移类动作必须带方向；静态动作允许没有方向
    if locomotion and direction_word is None:
        raise PetMotionError(
            ERR_TEXT_DIRECTION,
            f"位移类动作缺少可解析的方向参数：{text!r}",
        )

    if direction_word is not None:
        dx, dy, deg = _DIRECTION_VECTORS[direction_word]
    else:
        dx, dy, deg = 0.0, 0.0, None

    amplitude = 1.0
    for word, value in _AMPLITUDE_LEXICON:
        if word in text:
            amplitude = value
            break

    duration_frames = _parse_duration(text)

    priority = ["hop", "run", "walk", "stand", "turn", "sit"]
    primary_action = next(
        (name for name in priority if name in all_actions), all_actions[0]
    )

    return TextMotion(
        raw_text=text,
        primary_action=primary_action,
        all_actions=tuple(all_actions),
        turn_head=turn_head,
        locomotion=locomotion,
        direction_word=direction_word,
        direction_deg=deg,
        dir_x=dx,
        dir_y=dy,
        amplitude=amplitude,
        duration_frames=duration_frames,
    )


def _parse_duration(text: str) -> int | None:
    frame_match = re.search(r"(\d+)\s*帧", text)
    if frame_match:
        return int(frame_match.group(1))
    second_match = re.search(r"(\d+(?:\.\d+)?)\s*秒", text)
    if second_match:
        # 合成生成按 8fps 估算，调用方也可显式传帧数覆盖
        return max(1, round(float(second_match.group(1)) * 8))
    return None
