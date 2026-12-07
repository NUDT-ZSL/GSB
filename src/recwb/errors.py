"""业务错误码定义与隔离记录结构。"""

from __future__ import annotations

import json
from typing import Any


ERROR_CODES: dict[str, str] = {
    "E1001": "记录字段缺失或格式错误",
    "E1002": "事件时间戳无法解析",
    "E1003": "事件时间戳超出样本有效边界",
    "E1004": "时间倒序记录（同主体文件顺序中早于上一条事件）",
    "E2001": "未知技能点标识（资源标注与练习记录不一致）",
    "E2002": "未知步骤标识（步骤不属于该技能点）",
    "E2003": "未知资源标识（曝光日志引用了资源目录中不存在的资源）",
}


def code_name(code: str) -> str:
    return ERROR_CODES.get(code, "未分类业务错误")


def make_quarantine(
    code: str,
    source_file: str,
    row_number: int,
    raw: dict[str, Any],
    reason: str,
    record_id: str = "",
) -> dict[str, Any]:
    """构造一条隔离记录；row_number 为 CSV 数据行号（从 1 开始，不含表头）。"""
    return {
        "code": code,
        "code_name": code_name(code),
        "source_file": source_file,
        "row_number": row_number,
        "record_id": record_id or str(raw.get("record_id") or raw.get("event_id") or ""),
        "reason": reason,
        "raw_json": json.dumps(raw, ensure_ascii=False, sort_keys=True),
    }
