"""业务错误码与进程退出码。

所有面向研究员的异常输入都抛出 ``KernelError`` 子类，CLI 捕获后输出
``{"ok": false, "error": {...}}`` 并以对应的整数退出码结束，
且不会写出任何半成品结果文件。
"""

from __future__ import annotations


class ExitCode:
    OK = 0
    USAGE = 1
    UNKNOWN_JOB = 2
    UNKNOWN_SKILL = 3
    CYCLE_UNBREAKABLE = 4
    DATA_INVALID = 5
    SNAPSHOT_MISSING = 6
    INTERNAL = 7


class BusinessCode:
    UNKNOWN_JOB = "E_UNKNOWN_JOB"
    UNKNOWN_SKILL = "E_UNKNOWN_SKILL"
    CYCLE_UNBREAKABLE = "E_CYCLE_UNBREAKABLE"
    DATA_INVALID = "E_DATA_INVALID"
    SNAPSHOT_MISSING = "E_SNAPSHOT_MISSING"
    USAGE = "E_USAGE"
    INTERNAL = "E_INTERNAL"


class KernelError(Exception):
    """内核业务异常基类。"""

    code: str = BusinessCode.INTERNAL
    exit_code: int = ExitCode.INTERNAL

    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "exit_code": self.exit_code,
                "message": self.message,
                "details": self.details,
            },
        }


class UnknownJobError(KernelError):
    code = BusinessCode.UNKNOWN_JOB
    exit_code = ExitCode.UNKNOWN_JOB


class UnknownSkillError(KernelError):
    code = BusinessCode.UNKNOWN_SKILL
    exit_code = ExitCode.UNKNOWN_SKILL


class CycleUnbreakableError(KernelError):
    code = BusinessCode.CYCLE_UNBREAKABLE
    exit_code = ExitCode.CYCLE_UNBREAKABLE


class DataInvalidError(KernelError):
    code = BusinessCode.DATA_INVALID
    exit_code = ExitCode.DATA_INVALID


class SnapshotMissingError(KernelError):
    code = BusinessCode.SNAPSHOT_MISSING
    exit_code = ExitCode.SNAPSHOT_MISSING
