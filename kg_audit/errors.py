"""Stable business error codes used by the audit pipeline."""

from __future__ import annotations

import json
from dataclasses import dataclass, field as dataclass_field
from typing import Any


ERROR_CATALOG: dict[str, str] = {
    "E1001": "实体类型未在本体声明",
    "E1002": "关系定义域缺失",
    "E1003": "置信度越界",
    "E1004": "候选引用不存在实体",
    "E1005": "来源证据缺失",
    "E1006": "必填字段缺失",
    "E1007": "关系未在本体声明",
    "E1008": "实体类型不满足关系定义域或值域",
    "E1009": "关系值域缺失",
    "E1010": "实体类型未知",
    "E1011": "输入文件不可读或格式不支持",
    "E1012": "JSON 记录结构不合法",
    "E1013": "本体定义不合法",
}


class AuditInputError(ValueError):
    """Raised only for unrecoverable input such as an unreadable ontology."""

    def __init__(self, code: str, message: str, **context: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.context = context


@dataclass
class AuditError:
    code: str
    message: str
    record_type: str
    record_index: int | None = None
    field: str | None = None
    record: Any = None
    detail: dict[str, Any] = dataclass_field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "code_name": ERROR_CATALOG.get(self.code, "UNKNOWN_ERROR"),
            "message": self.message,
            "record_type": self.record_type,
        }
        if self.record_index is not None:
            payload["record_index"] = self.record_index
        if self.field is not None:
            payload["field"] = self.field
        if self.record is not None:
            payload["record"] = self.record
        if self.detail:
            payload["detail"] = self.detail
        return payload


class ErrorCollector:
    def __init__(self) -> None:
        self.items: list[AuditError] = []

    def add(
        self,
        code: str,
        message: str,
        record_type: str,
        *,
        record_index: int | None = None,
        field_name: str | None = None,
        record: Any = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self.items.append(
            AuditError(
                code=code,
                message=message,
                record_type=record_type,
                record_index=record_index,
                field=field_name,
                record=record,
                detail=detail or {},
            )
        )

    def extend(self, errors: list[AuditError]) -> None:
        self.items.extend(errors)

    def to_dict(self) -> dict[str, Any]:
        unique_items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in self.items:
            payload = item.to_dict()
            marker = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            if marker in seen:
                continue
            seen.add(marker)
            unique_items.append(payload)
        return {
            "catalog": ERROR_CATALOG,
            "count": len(unique_items),
            "raw_occurrences": len(self.items),
            "items": unique_items,
        }
