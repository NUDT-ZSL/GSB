"""归一化业务错误码与错误摘要。"""

from __future__ import annotations

import json
from typing import Any


class EvalError(Exception):
    """所有可预期的装载 / 校验 / 推演错误。

    code 使用 E_xxx 业务码；details 为可定位的结构化字段列表。
    """

    def __init__(self, code: str, message: str, details: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or []

    def summary(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            },
        }

    def to_json(self) -> str:
        return json.dumps(self.summary(), ensure_ascii=False, indent=2, sort_keys=False)


# 业务错误码集中定义，便于外部核对。
E_IO = "E_IO"                      # 文件缺失 / 不可读 / JSON 解析失败
E_SCHEMA = "E_SCHEMA"              # 字段缺失、类型错误、枚举非法
E_REF_TERMINAL = "E_REF_TERMINAL"  # 终端引用不存在
E_REF_CHANNEL = "E_REF_CHANNEL"    # 通道引用不存在
E_REF_EXHIBIT = "E_REF_EXHIBIT"    # 展项引用不存在
E_CYCLE_TOPO = "E_CYCLE_TOPO"      # 依赖拓扑存在环
E_EVENT_ORDER = "E_EVENT_ORDER"    # 事件时刻未严格单调
E_EVENT_REF = "E_EVENT_REF"        # 事件引用了不存在的实体
E_ROLLBACK_CYCLE = "E_ROLLBACK_CYCLE"  # 回滚步骤依赖存在环
E_POLICY = "E_POLICY"              # 策略阈值非法
E_INTERNAL = "E_INTERNAL"           # 未预期内部错误


def detail(location: str, field: str, value: Any, reason: str) -> dict[str, Any]:
    return {"location": location, "field": field, "value": value, "reason": reason}
