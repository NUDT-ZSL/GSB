"""带可区分错误码的输入与流水线异常。"""

from __future__ import annotations


class DairyLabError(Exception):
    """工具包基础异常。"""

    code = "LAB_ERROR"
    exit_code = 1

    def __init__(self, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


class ConfigError(DairyLabError):
    code = "CONFIG_ERROR"
    exit_code = 3


class InputAlignmentError(DairyLabError):
    """批次输入对齐失败；不同 code 对应可区分的输入错误类型。"""

    code = "INPUT_ALIGNMENT_ERROR"
    exit_code = 2


class MissingInputError(InputAlignmentError):
    code = "MISSING_INPUT"


class SampleRateMismatchError(InputAlignmentError):
    """采样率不一致（录音之间、曲线时间轴或与配置声明不符）。"""

    code = "SAMPLE_RATE_MISMATCH"


class FrameLengthMismatchError(InputAlignmentError):
    """帧长/样本帧数不一致（通道间序列长度或 STFT 帧参数冲突）。"""

    code = "FRAME_LENGTH_MISMATCH"


class ChannelMismatchError(InputAlignmentError):
    code = "CHANNEL_MISMATCH"


class TimeBaseMismatchError(InputAlignmentError):
    code = "TIME_BASE_MISMATCH"


class VerificationError(DairyLabError):
    code = "VERIFICATION_FAILED"
    exit_code = 4
