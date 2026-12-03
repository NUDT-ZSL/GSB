"""业务错误码与统一异常类型。"""

from __future__ import annotations

from typing import Any


class BusinessError(Exception):
    """可预期的业务拒绝错误，携带稳定错误码与结构化细节。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details: dict[str, Any] = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"status": "rejected", "error_code": self.code, "message": self.message,
                "details": self.details}


# 配置类错误码（需求 8：非法配置或字段缺失以业务错误码拒绝）
E_CONFIG_NOT_FOUND = "E_CONFIG_NOT_FOUND"          # 配置文件不存在
E_CONFIG_PARSE = "E_CONFIG_PARSE"                  # JSON 语法错误
E_CONFIG_NOT_OBJECT = "E_CONFIG_NOT_OBJECT"        # 顶层不是 JSON 对象
E_CONFIG_MISSING_FIELD = "E_CONFIG_MISSING_FIELD"  # 必填字段缺失或为 null
E_CONFIG_INVALID_TYPE = "E_CONFIG_INVALID_TYPE"    # 字段类型不符
E_CONFIG_INVALID_VALUE = "E_CONFIG_INVALID_VALUE"  # 取值越界/枚举非法/组合冲突
E_RUN_NOT_FOUND = "E_RUN_NOT_FOUND"                # 指定运行记录不存在
E_INTERNAL = "E_INTERNAL"                          # 未预期内部错误


CONFIG_ERROR_CODES = {
    E_CONFIG_NOT_FOUND,
    E_CONFIG_PARSE,
    E_CONFIG_NOT_OBJECT,
    E_CONFIG_MISSING_FIELD,
    E_CONFIG_INVALID_TYPE,
    E_CONFIG_INVALID_VALUE,
}
