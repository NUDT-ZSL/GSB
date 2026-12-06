"""业务错误码与带冲突位置的异常类型。

所有面向巡检员的拒绝都使用 :class:`BusinessError`，携带稳定错误码、
人类可读原因以及具体冲突位置（配置字段 / WAV 头 / 频带边界），
上层 CLI 会以结构化 JSON 输出，绝不静默截断。
"""

from __future__ import annotations

from typing import Any


class ErrorCode:
    MANIFEST_SCHEMA = "E_MANIFEST_SCHEMA"
    MANIFEST_NOT_FOUND = "E_MANIFEST_NOT_FOUND"
    AUDIO_NOT_FOUND = "E_AUDIO_NOT_FOUND"
    PCM_NOT_INTEGER = "E_PCM_NOT_INTEGER"
    PCM_WIDTH_MISMATCH = "E_PCM_WIDTH_MISMATCH"
    PCM_WIDTH_UNSUPPORTED = "E_PCM_WIDTH_UNSUPPORTED"
    SR_MISMATCH = "E_SR_MISMATCH"
    CHANNEL_MISMATCH = "E_CHANNEL_MISMATCH"
    CHANNEL_NOT_MONO = "E_CHANNEL_NOT_MONO"
    FRAME_PARAM_INVALID = "E_FRAME_PARAM_INVALID"
    FRAME_DIVISIBILITY = "E_FRAME_DIVISIBILITY"
    FREQ_SCALE_CONFLICT = "E_FREQ_SCALE_CONFLICT"
    RATE_RATIO_CONFLICT = "E_RATE_RATIO_CONFLICT"
    BAND_BOUNDARY_OUT_OF_RANGE = "E_BAND_BOUNDARY_OUT_OF_RANGE"
    BAND_EDGE_NOT_ON_GRID = "E_BAND_EDGE_NOT_ON_GRID"
    BAND_OVERLAP = "E_BAND_OVERLAP"
    COLA_FAIL = "E_COLA_FAIL"
    REFERENCE_ALIGNMENT = "E_REFERENCE_ALIGNMENT"
    BATCH_NOT_FOUND = "E_BATCH_NOT_FOUND"
    RECORDING_NOT_IN_BATCH = "E_RECORDING_NOT_IN_BATCH"
    DETERMINISM_MISMATCH = "E_DETERMINISM_MISMATCH"
    ACCEPTANCE_FAILED = "E_ACCEPTANCE_FAILED"


class BusinessError(Exception):
    """携带业务错误码与冲突位置的拒绝异常。"""

    def __init__(
        self,
        code: str,
        message: str,
        location: str | None = None,
        expected: Any = None,
        actual: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.location = location
        self.expected = expected
        self.actual = actual

    def to_dict(self) -> dict[str, Any]:
        return {
            "error_code": self.code,
            "message": self.message,
            "location": self.location,
            "expected": self.expected,
            "actual": self.actual,
        }


def fail(
    code: str,
    message: str,
    location: str | None = None,
    expected: Any = None,
    actual: Any = None,
) -> None:
    raise BusinessError(code, message, location=location, expected=expected, actual=actual)
