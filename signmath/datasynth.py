"""固定整数种子驱动的手语教学样本生成。

不依赖外部数据集、真实视频或网络：所有帧阵列、真值矩形、词汇片段、
字幕文本/字号、视角参数与规则阈值均由本模块在本机确定性生成。
同一种子两次生成的帧数据与真值逐字节一致（由测试固化）。

注意：手部关键区域真值（``HandTruth``）仅用于定位结果的交并比核对与
遮挡部位的事后标注，候选字幕矩形的计算一律使用检测框。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import DEFAULT_RULES, Rules
from .geometry import Rect, union_bbox

DEFAULT_SEED = 20261206
FRAMES_PER_SEGMENT = 13

BACKGROUND_BASE = 32
BACKGROUND_NOISE = 6
SENSOR_NOISE = 4
HAND_BASE = 200
HAND_NOISE = 10


@dataclass(frozen=True)
class HandTruth:
    """单帧手部真值：并集框 + 掌根框 + 指尖框（仅供核对/标注）。"""

    union: Rect
    palm: Rect
    fingertip: Rect


@dataclass(frozen=True)
class SegmentSpec:
    """词汇片段：标签给出的起止帧（含端点）与标签、默认字号/视角档。"""

    index: int
    start: int
    end: int
    label: str
    font_name: str
    view_name: str
    base_y: float
    amp_x: float
    amp_y: float
    sweep: float

    @property
    def frames(self) -> range:
        return range(self.start, self.end + 1)


@dataclass(frozen=True)
class SegmentConfig:
    """片段可修订参数：字号档 + 视角档。"""

    font_name: str
    view_name: str


@dataclass
class Sample:
    seed: int
    rules: Rules
    frames: np.ndarray  # shape (N, H, W), uint8
    background: np.ndarray  # shape (H, W), uint8
    segments: tuple[SegmentSpec, ...]
    hand_truth: tuple[HandTruth, ...]
    configs: dict

    @property
    def frame_count(self) -> int:
        return self.frames.shape[0]

    def config_of(self, segment_index: int) -> SegmentConfig:
        return self.configs[segment_index]


# 六个数学词汇片段的运动学参数：纵向基准位置不同，制造压字幕 / 高机位等情形
SEGMENT_TABLE = (
    # 标签, 默认字号, 默认视角, 基准 cy, 横向振幅, 纵向振幅, 摆动周期数
    ("加法", "中号", "近景机位", 78.0, 16.0, 6.0, 1.00),
    ("减法", "中号", "标准机位", 72.0, 12.0, 5.0, 0.85),
    ("等于", "中号", "近景机位", 52.0, 14.0, 6.0, 1.10),
    ("乘法", "中号", "标准机位", 30.0, 18.0, 7.0, 1.25),
    ("除法", "中号", "近景机位", 26.0, 10.0, 4.0, 0.75),
    ("分数", "中号", "标准机位", 56.0, 15.0, 6.0, 1.00),
)

PALM_W = 26
PALM_H = 18
TIP_W = 10
TIP_H = 10
TIP_OVERLAP = 2


def _build_segments(rules: Rules) -> tuple[SegmentSpec, ...]:
    segments = []
    for index, row in enumerate(SEGMENT_TABLE):
        label, font_name, view_name, base_y, amp_x, amp_y, sweep = row
        start = index * FRAMES_PER_SEGMENT
        end = start + FRAMES_PER_SEGMENT - 1
        segments.append(
            SegmentSpec(
                index=index,
                start=start,
                end=end,
                label=label,
                font_name=font_name,
                view_name=view_name,
                base_y=base_y,
                amp_x=amp_x,
                amp_y=amp_y,
                sweep=sweep,
            )
        )
    return tuple(segments)


def _hand_rects(
    spec: SegmentSpec, t: int, width: int, height: int
) -> tuple[Rect, Rect, Rect]:
    """按片段运动学参数计算第 t 帧的掌根框、指尖框与并集框。"""
    phase = 2.0 * np.pi * spec.sweep * t / FRAMES_PER_SEGMENT
    cx = width / 2.0 + spec.amp_x * np.sin(phase)
    cy = spec.base_y + spec.amp_y * np.cos(phase)

    px = int(round(cx - PALM_W / 2.0))
    py = int(round(cy - PALM_H / 2.0))
    palm = Rect(px, py, PALM_W, PALM_H).clipped(width, height)

    tx = int(round(cx - TIP_W / 2.0))
    ty = py - TIP_H + TIP_OVERLAP
    tip = Rect(tx, ty, TIP_W, TIP_H).clipped(width, height)
    return palm, tip, union_bbox([palm, tip])


def _fill_hand(frame: np.ndarray, rect: Rect, rng: np.random.Generator) -> None:
    if rect.is_empty:
        return
    noise = rng.integers(-HAND_NOISE, HAND_NOISE + 1, size=(rect.h, rect.w))
    values = np.clip(HAND_BASE + noise, 0, 255).astype(np.uint8)
    frame[rect.y : rect.y2, rect.x : rect.x2] = values


def generate_sample(seed: int = DEFAULT_SEED, rules: Rules = DEFAULT_RULES) -> Sample:
    """按固定整数种子生成整套样本。"""
    rng = np.random.default_rng(seed)
    width, height = rules.frame_width, rules.frame_height
    segments = _build_segments(rules)
    n_frames = segments[-1].end + 1

    # 静态背景基线：固定灰度 + 一次性散粒噪声
    bg_noise = rng.integers(
        -BACKGROUND_NOISE, BACKGROUND_NOISE + 1, size=(height, width)
    )
    background = np.clip(BACKGROUND_BASE + bg_noise, 0, 255).astype(np.uint8)

    frames = np.empty((n_frames, height, width), dtype=np.uint8)
    truth: list[HandTruth] = []

    for spec in segments:
        for t in range(FRAMES_PER_SEGMENT):
            sensor = rng.integers(
                -SENSOR_NOISE, SENSOR_NOISE + 1, size=(height, width)
            )
            frame = np.clip(
                background.astype(np.int16) + sensor.astype(np.int16), 0, 255
            ).astype(np.uint8)

            palm, tip, union = _hand_rects(spec, t, width, height)
            # 两块手部区域分别取随机数，保证绘制顺序固定、字节可复现
            _fill_hand(frame, palm, rng)
            _fill_hand(frame, tip, rng)

            frames[spec.start + t] = frame
            truth.append(HandTruth(union=union, palm=palm, fingertip=tip))

    configs = {
        spec.index: SegmentConfig(spec.font_name, spec.view_name)
        for spec in segments
    }
    return Sample(
        seed=seed,
        rules=rules,
        frames=frames,
        background=background,
        segments=segments,
        hand_truth=tuple(truth),
        configs=configs,
    )
