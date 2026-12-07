"""业务错误码与带退出码的异常类型。"""
from __future__ import annotations


class MotionReplayError(Exception):
    """流水线业务错误基类；CLI 捕获后输出结构化 JSON 错误与退出码。"""

    error_code = "E_MOTION_REPLAY"
    exit_code = 1

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict:
        return {
            "ok": False,
            "error_code": self.error_code,
            "message": self.message,
            "details": self.details,
        }


class InputLoadError(MotionReplayError):
    error_code = "E_INPUT_LOAD"
    exit_code = 2


class SnapshotHashMismatch(MotionReplayError):
    """快照引用的骨架拓扑或动作文本哈希与当前输入不符，拒绝重跑（要求 6）。"""

    error_code = "E_SNAPSHOT_INPUT_HASH_MISMATCH"
    exit_code = 3


class SnapshotNotFound(MotionReplayError):
    error_code = "E_SNAPSHOT_NOT_FOUND"
    exit_code = 4


class RecordNotFound(MotionReplayError):
    error_code = "E_RECORD_NOT_FOUND"
    exit_code = 5


class ValidationError(MotionReplayError):
    error_code = "E_VALIDATION"
    exit_code = 6
