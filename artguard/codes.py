"""统一业务码、中文说明与进程退出码约定。"""
from __future__ import annotations

from typing import Any


class BusinessError(Exception):
    """携带业务码与中文说明的领域异常。"""

    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        http_status: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.http_status = http_status

    def to_envelope(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            },
        }


# 业务码
E_MISSING_FILE = "E_MISSING_FILE"
E_BAD_CONFIG = "E_BAD_CONFIG"
E_BAD_REQUEST = "E_BAD_REQUEST"
E_POSE = "E_POSE"
E_KEYPOINT = "E_KEYPOINT"
E_DELTA = "E_DELTA"
E_RECORD_VERSION = "E_RECORD_VERSION"
E_INTERNAL = "E_INTERNAL"

CODE_MESSAGES: dict[str, str] = {
    E_MISSING_FILE: "巡检目录缺少必需文件或照片",
    E_BAD_CONFIG: "运行配置错误",
    E_BAD_REQUEST: "请求参数无效",
    E_POSE: "相机位姿估计失败（匹配不足或几何退化）",
    E_KEYPOINT: "关键点或部件范围不存在、越界",
    E_DELTA: "局部重算与全量重算偏差不一致",
    E_RECORD_VERSION: "记录格式版本不兼容",
    E_INTERNAL: "处理内核内部错误",
}

# 进程退出码：0 正常结束；2 仅用于配置/参数错误；1 为运行期业务失败。
EXIT_OK = 0
EXIT_RUNTIME = 1
EXIT_CONFIG = 2


def chinese_message(code: str) -> str:
    return CODE_MESSAGES.get(code, "未知业务错误")
