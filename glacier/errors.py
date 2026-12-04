"""统一的可读诊断与整数退出码。"""

from __future__ import annotations

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_BAD_SEED = 3
EXIT_BAD_INDEX = 4
EXIT_STATE = 5
EXIT_CHECK_FAILED = 6


class CliError(Exception):
    """业务可预期错误：携带整数退出码与可读消息。"""

    exit_code = EXIT_STATE

    def __init__(self, message: str, exit_code: int | None = None):
        super().__init__(message)
        self.message = message
        if exit_code is not None:
            self.exit_code = exit_code


class BadSeedError(CliError):
    """种子非法（非非负整数或越界）。"""

    exit_code = EXIT_BAD_SEED


class BadIndexDeclError(CliError):
    """候选复合索引声明非法（JSON/结构/列名/重复等）。"""

    exit_code = EXIT_BAD_INDEX


class StateError(CliError):
    """阶段顺序或数据状态不满足（例如未生成就裁决）。"""

    exit_code = EXIT_STATE


class VerificationFailure(CliError):
    """顺序扫描核对或重估一致性断言失败。"""

    exit_code = EXIT_CHECK_FAILED
