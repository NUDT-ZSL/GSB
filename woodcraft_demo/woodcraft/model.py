"""流水线各环节共用的数据结构与序列化辅助。"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Optional


@dataclass
class WorkpieceDims:
    length_mm: float
    width_mm: float
    thickness_mm: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "length_mm": self.length_mm,
            "width_mm": self.width_mm,
            "thickness_mm": self.thickness_mm,
        }


@dataclass
class Step:
    """解析后的一道工序（步骤表一行）。"""

    step_no: int                     # 按书写顺序的 1-based 编号
    declared_no: Optional[int]       # 文本行首手写编号（可能与顺序号不同）
    line_no: int                     # 在工序文本文件中的 1-based 行号
    raw_text: str
    verb: str
    tool_id: str
    tool_name: str
    part_text: str
    anchor: Optional[tuple[float, float]]   # 接触面归一化坐标 (s 沿长 X, t 沿宽 Y)
    anchor_source: str                       # "text" | "keyword" | "default"
    direction_w: tuple[float, float, float]  # 工件坐标系单位向量
    direction_label: str
    cycles: int
    stroke_mm: float
    frames_per_stroke: int           # 单次单程帧数 f
    expected_frames: int             # cycles * 2 * f（每循环含工作行程+返回）
    frame_start: int = 0             # 全局帧区间 [start, end)，0-based
    frame_end: int = 0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["anchor"] = list(self.anchor) if self.anchor is not None else None
        data["direction_w"] = list(self.direction_w)
        return data


@dataclass
class ParseResult:
    steps: list[Step] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    workpiece: Optional[WorkpieceDims] = None
    text_sha256: str = ""

    @property
    def ok(self) -> bool:
        return not self.issues

    def step_by_no(self, step_no: int) -> Optional[Step]:
        for step in self.steps:
            if step.step_no == step_no:
                return step
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "text_sha256": self.text_sha256,
            "workpiece": self.workpiece.to_dict() if self.workpiece else None,
            "steps": [s.to_dict() for s in self.steps],
            "issues": self.issues,
        }
