"""固定配置：安全区规则、字号档、视角档与判定阈值。

所有阈值均为业务规则的单一事实来源（single source of truth），
数据生成、检测、候选枚举与达标判定共用本模块，避免魔法数字散落各处。
"""
from __future__ import annotations

from dataclasses import dataclass, field

# 帧阵列尺寸（整数像素灰度帧）
FRAME_WIDTH = 128
FRAME_HEIGHT = 96

# 前景分割阈值（背景基线差值 / 相邻帧差值）
BG_DIFF_THRESHOLD = 25
FRAME_DIFF_THRESHOLD = 18

# 真值核对：交并比容差
IOU_TOLERANCE = 0.80

# 合成评分权重（重叠比例 + 视线跳变角）
OVERLAP_WEIGHT = 100.0
GAZE_WEIGHT = 1.0

# 达标判定：等效跳动角阈值（度）
GAZE_PASS_THRESHOLD_DEG = 1.2


@dataclass(frozen=True)
class FontTier:
    """字号档：行高（像素）与每字宽（像素，按全角字估算）。"""

    name: str
    line_height: int
    char_width: int


@dataclass(frozen=True)
class ViewProfile:
    """观看视角档：观看距离与单像素物理尺寸，单位毫米。"""

    name: str
    distance_mm: float
    pixel_pitch_mm: float


@dataclass(frozen=True)
class Slot:
    """安全区允许的字幕位置。

    v_anchor 取 "top" 或 "bottom"，表示字幕矩形的顶边或底边对齐
    安全区内的纵向位置 y；h_anchor 取 "left" / "center" / "right"。
    """

    name: str
    v_anchor: str
    h_anchor: str
    y: int


@dataclass(frozen=True)
class SafeArea:
    """字幕安全区（相对画面四边的内缩像素）。"""

    margin_x: int
    margin_top: int
    margin_bottom: int

    @property
    def left(self) -> int:
        return self.margin_x

    @property
    def right(self) -> int:
        return FRAME_WIDTH - self.margin_x

    @property
    def top(self) -> int:
        return self.margin_top

    @property
    def bottom(self) -> int:
        return FRAME_HEIGHT - self.margin_bottom


@dataclass(frozen=True)
class Rules:
    """整套业务规则配置。"""

    frame_width: int = FRAME_WIDTH
    frame_height: int = FRAME_HEIGHT
    # 允许枚举的字幕位置名称；固定底部字幕条模式只保留底部三档
    allowed_slot_names: tuple[str, ...] = (
        "顶部左",
        "顶部中",
        "顶部右",
        "中部左",
        "中部中",
        "中部右",
        "底部左",
        "底部中",
        "底部右",
    )
    # 非空时表示成片把字幕条固定在该位置，评估只保留此槽位的候选
    fixed_slot: str | None = None
    bg_diff_threshold: int = BG_DIFF_THRESHOLD
    frame_diff_threshold: int = FRAME_DIFF_THRESHOLD
    iou_tolerance: float = IOU_TOLERANCE
    overlap_weight: float = OVERLAP_WEIGHT
    gaze_weight: float = GAZE_WEIGHT
    gaze_pass_threshold_deg: float = GAZE_PASS_THRESHOLD_DEG
    safe_area: SafeArea = field(
        default_factory=lambda: SafeArea(margin_x=6, margin_top=6, margin_bottom=6)
    )
    font_tiers: tuple[FontTier, ...] = (
        FontTier("小号", line_height=10, char_width=10),
        FontTier("中号", line_height=14, char_width=14),
        FontTier("大号", line_height=18, char_width=18),
    )
    default_font: str = "中号"
    view_profiles: tuple[ViewProfile, ...] = (
        ViewProfile("近景机位", distance_mm=400.0, pixel_pitch_mm=0.30),
        ViewProfile("标准机位", distance_mm=600.0, pixel_pitch_mm=0.30),
        ViewProfile("远景机位", distance_mm=900.0, pixel_pitch_mm=0.30),
    )
    default_view: str = "标准机位"
    slots: tuple[Slot, ...] = (
        Slot("顶部左", "top", "left", 8),
        Slot("顶部中", "top", "center", 8),
        Slot("顶部右", "top", "right", 8),
        Slot("中部左", "top", "left", 41),
        Slot("中部中", "top", "center", 41),
        Slot("中部右", "top", "right", 41),
        Slot("底部左", "bottom", "left", 88),
        Slot("底部中", "bottom", "center", 88),
        Slot("底部右", "bottom", "right", 88),
    )

    @property
    def allowed_slots(self) -> tuple[Slot, ...]:
        names = set(self.allowed_slot_names)
        slots = tuple(slot for slot in self.slots if slot.name in names)
        if self.fixed_slot is not None:
            slots = tuple(slot for slot in slots if slot.name == self.fixed_slot)
        return slots

    def font(self, name: str) -> FontTier:
        for tier in self.font_tiers:
            if tier.name == name:
                return tier
        raise KeyError(f"未知字号档: {name}")

    def view(self, name: str) -> ViewProfile:
        for profile in self.view_profiles:
            if profile.name == name:
                return profile
        raise KeyError(f"未知视角档: {name}")

    def slot(self, name: str) -> Slot:
        for slot in self.slots:
            if slot.name == name:
                return slot
        raise KeyError(f"未知字幕位置: {name}")


DEFAULT_RULES = Rules()


def bottom_anchored_rules() -> Rules:
    """固定底部字幕条规则：复现家长复看的成片。

    教师当前成片把字幕条固定在底部中央（``fixed_slot`` 非空），
    候选枚举仍覆盖该位置下的全部字号档；重排时可切换到多位置规则。
    """
    return Rules(
        allowed_slot_names=("底部左", "底部中", "底部右"),
        fixed_slot="底部中",
    )
