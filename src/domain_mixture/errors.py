"""业务错误码与可读错误说明。

输入校验失败时抛出 :class:`MixtureError`，CLI 捕获后以对应
业务错误码退出，且不会进入训练阶段。
"""

from __future__ import annotations


class ErrorCode:
    DOMAIN_MISSING = "E1001"
    TARGET_NOT_NORMALIZED = "E1002"
    ZERO_TOKEN_SOURCE = "E1003"
    EMPTY_CORPUS = "E1004"
    INVALID_SOURCE_RECORD = "E1005"
    TARGET_DOMAIN_MISMATCH = "E1006"


class MixtureError(Exception):
    """携带业务错误码的校验异常。"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"[{code}] {message}")

    def to_dict(self) -> dict:
        return {"error_code": self.code, "message": self.message}
