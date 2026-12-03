"""业务错误码与整数退出码定义。"""

from __future__ import annotations

import sys

EXIT_OK = 0
EXIT_INPUT = 2  # E_INPUT：输入字段缺失或维度不符
EXIT_VERIFY = 3  # 核验未通过（自检模式使用）


class InputError(Exception):
    """输入校验失败，携带出错字段名，主入口以 E_INPUT 输出。"""

    def __init__(self, field: str, message: str):
        super().__init__(f"{field}: {message}")
        self.field = field
        self.message = message


def report_input_error(err: InputError) -> int:
    sys.stderr.write(f"E_INPUT field={err.field} error={err.message}\n")
    return EXIT_INPUT
