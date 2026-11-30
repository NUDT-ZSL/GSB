"""结构化业务错误码与异常类型。

所有面向调用方的错误均使用 :class:`TtsError` 抛出，携带稳定的业务错误码，
保证流水线不会静默失败或写出半截波形。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ErrorCode:
    E1001_EMPTY_TEXT = "E1001"            # 空文本（致命）
    E1002_NO_PRONOUNCEABLE = "E1002"      # 规范化后无可发音内容（致命）
    E1003_UNREGISTERED_GLYPH = "E1003"    # 未登录汉字/非法字符（可跳过，非致命）
    E2001_REFERENCE_TOO_SHORT = "E2001"   # 参考音色不足一帧（致命或降级）
    E2002_REFERENCE_MISSING = "E2002"     # 参考音色文件缺失（致命或降级）
    E2003_SAMPLE_RATE_MISMATCH = "E2003"  # 采样率与配置不一致（致命）
    E2004_VOICE_DEGRADED = "E2004"        # 触发默认音色降级（非致命，需标注）
    E3001_SIMILARITY_BELOW_THRESHOLD = "E3001"  # 相似度低于阈值（非致命，回退建议）
    E3002_LOW_CONFIDENCE_ALIGNMENT = "E3002"    # 低置信对齐（非致命，人工复核）
    E1004_CANONICAL_MISSING = "E1004"          # 标准发音表缺少条目（致命）


FATAL_CODES = frozenset(
    {
        ErrorCode.E1001_EMPTY_TEXT,
        ErrorCode.E1002_NO_PRONOUNCEABLE,
        ErrorCode.E2001_REFERENCE_TOO_SHORT,
        ErrorCode.E2002_REFERENCE_MISSING,
        ErrorCode.E2003_SAMPLE_RATE_MISMATCH,
    }
)


@dataclass
class TtsError(Exception):
    """带业务错误码的结构化异常。"""

    code: str
    message: str
    fatal: bool = True
    context: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "fatal": self.fatal,
            "context": self.context,
        }


def make_skip_warning(code: str, glyph: str, index: int, sentence_index: int,
                      level: str, reason: str) -> dict[str, Any]:
    """构造非致命的跳过/告警记录（同时进入 warnings 与句子级 skipped）。"""
    return {
        "code": code,
        "fatal": False,
        "glyph": glyph,
        "index": index,
        "sentence_index": sentence_index,
        "level": level,
        "reason": reason,
    }
