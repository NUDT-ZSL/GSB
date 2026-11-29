"""Business error registry shared by every entry point and output document."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


ERROR_CODES: dict[str, dict[str, str]] = {
    "DIVE-E001": {
        "name": "INPUT_UNREADABLE",
        "message": "输入文件不存在、不是合法 JSON，或根节点类型不符合预期。",
    },
    "DIVE-E002": {
        "name": "SCHEMA_VERSION_UNSUPPORTED",
        "message": "工程 schema_version 不受支持。",
    },
    "DIVE-E003": {
        "name": "DIMENSION_MISMATCH",
        "message": "地形网格、时间序列或字段维度不一致。",
    },
    "DIVE-E004": {
        "name": "MISSING_REFERENCE",
        "message": "动作、事件或修订引用了不存在的节点。",
    },
    "DIVE-E005": {
        "name": "DUPLICATE_ID",
        "message": "同一类实体出现重复 id。",
    },
    "DIVE-E006": {
        "name": "DEPTH_OUT_OF_BOUNDS",
        "message": "计划深度越界、超出地形水深或超出训练深度上限。",
    },
    "DIVE-E007": {
        "name": "TIME_NOT_MONOTONIC",
        "message": "同一路线或事件内时间不严格单调。",
    },
    "DIVE-E008": {
        "name": "ROUTE_INTERVAL_INVALID",
        "message": "路线分段区间重叠、断裂或边界不连续。",
    },
    "DIVE-E009": {
        "name": "EVENT_INTERVAL_INVALID",
        "message": "浑浊事件区间非法，或同一浑浊区事件重叠。",
    },
    "DIVE-E010": {
        "name": "PARAMETER_OUT_OF_RANGE",
        "message": "物理参数、阈值或等级边界非法。",
    },
    "DIVE-E011": {
        "name": "ACTION_OUTSIDE_SEGMENT",
        "message": "动作计划时刻不在其所属路线分段内。",
    },
    "DIVE-E012": {
        "name": "REVISION_UNKNOWN_TARGET",
        "message": "修订条目的目标节点或路径不存在。",
    },
    "DIVE-E013": {
        "name": "REVISION_INVALID",
        "message": "修订值类型或取值使工程失去业务合法性。",
    },
    "DIVE-E014": {
        "name": "INVALIDATION_MISMATCH",
        "message": "声明的失效范围与独立逐点差异推演不相符。",
    },
    "DIVE-E015": {
        "name": "LOCAL_FULL_DIVERGENCE",
        "message": "局部重算结果与全量重算结果不一致。",
    },
    "DIVE-E016": {
        "name": "OUTPUT_WRITE_ERROR",
        "message": "输出目录创建或文件写入失败。",
    },
    "DIVE-E017": {
        "name": "PHYSICS_MONOTONICITY_VIOLATION",
        "message": "可视距离相对浑浊浓度或深度的单调性检查失败。",
    },
}


@dataclass
class BusinessError(Exception):
    """Structured error that can be emitted as JSON by the CLI."""

    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.code not in ERROR_CODES:
            raise ValueError(f"unknown business error code: {self.code}")
        Exception.__init__(self, self.message)

    @property
    def name(self) -> str:
        return ERROR_CODES[self.code]["name"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "error",
            "error": {
                "code": self.code,
                "name": self.name,
                "message": self.message,
                "details": self.details,
            },
        }


def fail(code: str, message: str, **details: Any) -> "BusinessError":
    return BusinessError(code=code, message=message, details=details)
