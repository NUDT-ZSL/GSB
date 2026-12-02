"""统一错误码与异常定义。

处理台对单帧/单事件的失败不直接崩溃，而是把 :class:`PipelineError`
收集到结果对象的 ``errors`` 列表中；严格模式（单元测试）下可直接抛出。
"""

from __future__ import annotations

from dataclasses import dataclass


E_FLAT = "E_FLAT"
E_REG = "E_REG"
E_SEQ = "E_SEQ"


@dataclass(frozen=True)
class PipelineError(Exception):
    """单个处理失败记录，可序列化进核验报告。"""

    code: str
    frame_id: str
    message: str
    value: float | None = None

    def __str__(self) -> str:  # pragma: no cover - 仅用于日志
        extra = "" if self.value is None else f" value={self.value:.6f}"
        return f"[{self.code}] frame={self.frame_id}{extra} {self.message}"

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "frame_id": self.frame_id,
            "message": self.message,
            "value": None if self.value is None else round(float(self.value), 6),
        }


class FlatFieldError(PipelineError):
    def __init__(self, frame_id: str, residual: float, threshold: float):
        super().__init__(
            E_FLAT, frame_id,
            f"暗角残余 {residual:.6f} 超过阈值 {threshold:.6f}",
            float(residual),
        )
        self.threshold = float(threshold)


class RegistrationError(PipelineError):
    def __init__(self, frame_id: str, shift_y: float, shift_x: float,
                 max_range: float):
        super().__init__(
            E_REG, frame_id,
            f"估计位移 ({shift_y:.3f},{shift_x:.3f}) 超出最大搜索范围 {max_range:.1f}",
            float(max(abs(shift_y), abs(shift_x))),
        )
        self.shift_y = float(shift_y)
        self.shift_x = float(shift_x)
        self.max_range = float(max_range)


class SequenceError(PipelineError):
    def __init__(self, frame_id: str, reason: str):
        super().__init__(E_SEQ, frame_id, reason)
        self.reason = reason
