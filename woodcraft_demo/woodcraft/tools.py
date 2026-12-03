"""已知木作工具注册表与名称匹配。

注册表是解析器认定的“已知工具”集合；文本中出现注册表之外的工具名时
产生 E_STEP_PARSE（unknown_tool）。每个工具同时携带程序化绘制所需的
形态参数与默认主运动方向（工件坐标系单位向量）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class ToolSpec:
    tool_id: str
    name: str
    aliases: tuple[str, ...]
    category: str
    nominal_length_mm: float
    default_direction: tuple[float, float, float]
    rake_deg: float
    tip_description: str


TOOL_REGISTRY: dict[str, ToolSpec] = {
    "mortise_chisel": ToolSpec(
        tool_id="mortise_chisel",
        name="榫凿",
        aliases=("榫眼凿", "榫凿", "木凿", "平凿", "凿子", "凿"),
        category="凿削工具",
        nominal_length_mm=170.0,
        default_direction=(1.0, 0.0, 0.0),
        rake_deg=0.0,
        tip_description="凿刃中点（细长钢制刀身的工作端）",
    ),
    "hand_saw": ToolSpec(
        tool_id="hand_saw",
        name="手锯",
        aliases=("框锯", "木工锯", "手锯", "锯子", "锯"),
        category="锯切工具",
        nominal_length_mm=300.0,
        default_direction=(1.0, 0.0, 0.0),
        rake_deg=0.0,
        tip_description="锯条前端尖梢（齿列延伸的远端）",
    ),
    "hand_plane": ToolSpec(
        tool_id="hand_plane",
        name="木工刨",
        aliases=("木工刨", "手刨", "木刨", "刨子", "刨"),
        category="刨削工具",
        nominal_length_mm=240.0,
        default_direction=(1.0, 0.0, 0.0),
        rake_deg=2.0,
        tip_description="刨刀出刃口（刨底前下端接触点）",
    ),
    "sanding_block": ToolSpec(
        tool_id="sanding_block",
        name="打磨块",
        aliases=("砂纸打磨块", "打磨块", "砂纸板", "砂纸块", "砂纸", "磨光块"),
        category="打磨工具",
        nominal_length_mm=120.0,
        default_direction=(1.0, 0.0, 0.0),
        rake_deg=0.0,
        tip_description="砂纸面前端接触中点",
    ),
    "marking_knife": ToolSpec(
        tool_id="marking_knife",
        name="划线刀",
        aliases=("划线刀", "划线规", "划线器", "勒刀"),
        category="划线工具",
        nominal_length_mm=150.0,
        default_direction=(1.0, 0.0, 0.0),
        rake_deg=0.0,
        tip_description="划线刀刃尖",
    ),
}

# 动作动词 -> 工序语义（用于无显式方向时的兜底方向与报告展示）
ACTION_DEFAULT_DIRECTION: dict[str, tuple[float, float, float]] = {
    "开凿": (1.0, 0.0, 0.0),
    "凿": (1.0, 0.0, 0.0),
    "榫眼": (1.0, 0.0, 0.0),
    "锯切": (1.0, 0.0, 0.0),
    "锯": (1.0, 0.0, 0.0),
    "修边": (1.0, 0.0, 0.0),
    "刨削": (1.0, 0.0, 0.0),
    "找平": (1.0, 0.0, 0.0),
    "刨": (1.0, 0.0, 0.0),
    "打磨": (1.0, 0.0, 0.0),
    "收光": (1.0, 0.0, 0.0),
    "磨光": (1.0, 0.0, 0.0),
    "砂": (1.0, 0.0, 0.0),
    "划线": (1.0, 0.0, 0.0),
}

# 加工部位关键词 -> 归一化平面锚点 (s along board length X, t along width Y)
PART_ANCHOR_KEYWORDS: tuple[tuple[str, tuple[float, float]], ...] = (
    ("左端榫眼", (0.10, 0.50)),
    ("右端榫眼", (0.90, 0.50)),
    ("端部榫眼", (0.10, 0.50)),
    ("榫眼", (0.12, 0.50)),
    ("左端", (0.08, 0.50)),
    ("右端", (0.92, 0.50)),
    ("板边", (0.50, 0.08)),
    ("边缘", (0.50, 0.10)),
    ("侧边", (0.50, 0.08)),
    ("板面中部", (0.50, 0.50)),
    ("板面", (0.50, 0.50)),
    ("中部", (0.50, 0.50)),
    ("表面", (0.55, 0.50)),
    ("全长", (0.10, 0.50)),
)


def all_alias_pairs() -> list[tuple[str, str]]:
    """返回 (别名, tool_id)，按别名长度降序，保证最长匹配优先。"""
    pairs: list[tuple[str, str]] = []
    for spec in TOOL_REGISTRY.values():
        for alias in spec.aliases:
            pairs.append((alias, spec.tool_id))
        pairs.append((spec.name, spec.tool_id))
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    return pairs


_ALIAS_PAIRS = all_alias_pairs()


def match_tool(text: str) -> Optional[ToolSpec]:
    """在文本中按最长别名匹配已知工具；未命中返回 None。"""
    for alias, tool_id in _ALIAS_PAIRS:
        if alias in text:
            return TOOL_REGISTRY[tool_id]
    return None


def get_tool(tool_id: str) -> ToolSpec:
    return TOOL_REGISTRY[tool_id]
