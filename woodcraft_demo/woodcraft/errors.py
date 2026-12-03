"""业务异常与结构化问题记录。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .config import BusinessCode


class BusinessError(Exception):
    """携带业务码的流水线错误。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        line_no: Optional[int] = None,
        field_name: Optional[str] = None,
        frame_no: Optional[int] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.line_no = line_no
        self.field_name = field_name
        self.frame_no = frame_no
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "line_no": self.line_no,
            "field": self.field_name,
            "frame_no": self.frame_no,
            "details": self.details,
        }


@dataclass
class ParseIssue:
    """单行工序解析问题。line_no 为文本文件中的 1-based 行号。"""

    code: str
    line_no: int
    field_name: str
    message: str
    raw_line: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "line_no": self.line_no,
            "field": self.field_name,
            "message": self.message,
            "raw_line": self.raw_line,
        }


@dataclass
class MetaGap:
    """未归属帧记录。frame_no 为教师侧使用的 1-based 帧号。"""

    frame_index: int
    frame_no: int
    reason: str
    step_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "frame_index": self.frame_index,
            "frame_no": self.frame_no,
            "reason": self.reason,
            "step_id": self.step_id,
        }
