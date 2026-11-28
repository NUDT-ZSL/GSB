"""Validation error types and stable error record construction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


ERROR_CODES = {
    "E_PROJECT_OBJECT": "工程根节点必须是 JSON 对象",
    "E_DUPLICATE_ID": "标识重复",
    "E_REQUIRED_FIELD": "必填字段缺失",
    "E_STATION_UNKNOWN_OFFICE": "站点引用了未声明的供电所",
    "E_DEVICE_UNKNOWN_STATION": "计量装置引用了未声明的站点",
    "E_DEVICE_TYPE_INVALID": "计量装置类型不受支持",
    "E_PATH_ENDPOINT_UNKNOWN": "候选路径端点不存在",
    "E_PATH_OPERATOR_UNKNOWN": "候选路径运营商未声明",
    "E_PATH_FIRST_HOP_MISSING": "候选路径缺少首跳标识",
    "E_PATH_CAPACITY_INVALID": "候选路径容量无效",
    "E_PATH_SAMPLES_MISSING": "候选路径缺少探测采样",
    "E_PATH_SAMPLE_INVALID": "候选路径探测采样无效",
    "E_FLOW_STATION_UNKNOWN": "业务流引用了未声明的站点",
    "E_FLOW_DEVICE_UNKNOWN": "业务流引用了未声明的计量装置",
    "E_FLOW_DEVICE_STATION_MISMATCH": "业务流装置与站点不匹配",
    "E_FLOW_PRIORITY_INVALID": "业务流优先级无效",
    "E_FLOW_TYPE_INVALID": "业务流类型无效",
    "E_FLOW_PATH_UNKNOWN": "业务流引用了未声明的候选路径",
    "E_FLOW_TIME_INVALID": "业务流起止时刻无效",
    "E_HEALTH_THRESHOLD_MISSING": "缺少健康度阈值",
    "E_HEALTH_THRESHOLD_INVALID": "健康度阈值无效",
    "E_EVENT_PATH_UNKNOWN": "链路事件引用了未声明的路径",
    "E_EVENT_TIME_INVALID": "链路事件时刻无效",
    "E_EVENT_TYPE_INVALID": "链路事件类型无效",
    "E_SIMULATION_TIME_INVALID": "逻辑时刻序列无效",
    "E_PATCH_INVALID": "参数补丁无效",
    "E_BASELINE_MISMATCH": "基线计划与原始工程不匹配",
}


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    field_path: str
    message: str
    station_id: Any = None
    path_id: Any = None
    flow_id: Any = None
    event_id: Any = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "field_path": self.field_path,
            "message": self.message,
            "station_id": self.station_id,
            "path_id": self.path_id,
            "flow_id": self.flow_id,
            "event_id": self.event_id,
        }


class ProjectValidationError(ValueError):
    """Raised when all validation errors must reject the complete project."""

    def __init__(self, errors: list[dict[str, Any]]):
        self.errors = errors
        first = errors[0]["message"] if errors else "工程校验失败"
        super().__init__(f"{first}（共 {len(errors)} 项错误）")

    def as_dict(self) -> dict[str, Any]:
        return {
            "valid": False,
            "rejected": True,
            "error_count": len(self.errors),
            "errors": self.errors,
        }


def issue(
    code: str,
    field_path: str,
    message: str | None = None,
    *,
    station_id: Any = None,
    path_id: Any = None,
    flow_id: Any = None,
    event_id: Any = None,
) -> ValidationIssue:
    return ValidationIssue(
        code=code,
        field_path=field_path,
        message=message or ERROR_CODES.get(code, code),
        station_id=station_id,
        path_id=path_id,
        flow_id=flow_id,
        event_id=event_id,
    )


def sort_issues(issues: list[ValidationIssue]) -> list[dict[str, Any]]:
    ordered = sorted(
        issues,
        key=lambda item: (
            item.code,
            item.field_path,
            "" if item.station_id is None else str(item.station_id),
            "" if item.path_id is None else str(item.path_id),
            "" if item.flow_id is None else str(item.flow_id),
            "" if item.event_id is None else str(item.event_id),
        ),
    )
    return [item.as_dict() for item in ordered]
