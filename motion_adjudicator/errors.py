"""业务异常与退出码。"""

from __future__ import annotations


class AdjudicatorError(Exception):
    """带业务错误码的可预期错误。"""

    def __init__(self, message: str, code: str = "E_RUNTIME", exit_code: int = 1):
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code


class ConfigError(AdjudicatorError):
    """注入配置缺项或参数界限非法，统一以 E_CONFIG 报告。"""

    def __init__(self, message: str):
        super().__init__(message, code="E_CONFIG", exit_code=2)


class InputError(AdjudicatorError):
    """事件流或案例文件无法解析。"""

    def __init__(self, message: str):
        super().__init__(message, code="E_INPUT", exit_code=3)
