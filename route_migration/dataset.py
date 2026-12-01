from __future__ import annotations

from typing import Any

from .common import BusinessError, read_json, read_jsonl
from .config import TIERS, Workspace, load_config, validate_config


def load_dataset(workspace: Workspace) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    config = load_config(workspace)
    if not workspace.resources_path.exists():
        raise BusinessError(
            "E_INPUT_RESOURCES",
            "缺少资源清单，请先运行 python3 main.py generate",
            {"path": str(workspace.resources_path)},
        )
    if not workspace.events_path.exists():
        raise BusinessError(
            "E_INPUT_EVENTS",
            "缺少事件流，请先运行 python3 main.py generate",
            {"path": str(workspace.events_path)},
        )
    resources = read_json(workspace.resources_path)
    events = read_jsonl(workspace.events_path)
    validate_dataset(config, resources, events)
    return config, resources, events


def validate_dataset(
    config: dict[str, Any],
    resources: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> None:
    validate_config(config)
    if not isinstance(resources, list) or not resources:
        raise BusinessError("E_INPUT_RESOURCES", "资源清单必须是非空数组")
    if not isinstance(events, list) or not events:
        raise BusinessError("E_INPUT_EVENTS", "事件流必须是非空 JSONL 数组")

    resource_ids: set[str] = set()
    for index, resource in enumerate(resources, start=1):
        if not isinstance(resource, dict):
            raise BusinessError("E_INPUT_RESOURCE_FORMAT", f"第 {index} 个资源不是对象")
        resource_id = resource.get("resource_id")
        if not isinstance(resource_id, str) or not resource_id:
            raise BusinessError(
                "E_INPUT_RESOURCE_ID",
                f"第 {index} 个资源缺少合法 resource_id",
                {"index": index},
            )
        if resource_id in resource_ids:
            raise BusinessError(
                "E_INPUT_RESOURCE_DUPLICATE",
                "资源标识重复",
                {"resource_id": resource_id},
            )
        resource_ids.add(resource_id)
        size = resource.get("size_bytes")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise BusinessError(
                "E_INPUT_RESOURCE_SIZE",
                "资源大小必须是正整数字节数",
                {"resource_id": resource_id, "size_bytes": size},
            )
        if not isinstance(resource.get("resource_type"), str) or not resource["resource_type"]:
            raise BusinessError(
                "E_INPUT_RESOURCE_TYPE",
                "资源类型不能为空",
                {"resource_id": resource_id},
            )
        tier = resource.get("tier")
        if tier not in TIERS:
            raise BusinessError(
                "E_INPUT_TIER_UNKNOWN",
                "资源当前层级必须是 edge、regional 或 archive",
                {"resource_id": resource_id, "tier": tier},
            )
        created_at = resource.get("created_at_ms")
        if not isinstance(created_at, int) or isinstance(created_at, bool) or created_at <= 0:
            raise BusinessError(
                "E_INPUT_CREATED_AT",
                "资源创建时间必须是正整数毫秒时间戳",
                {"resource_id": resource_id, "created_at_ms": created_at},
            )

    event_ids: set[str] = set()
    required_event_fields = ("event_id", "resource_id", "timestamp_ms", "region", "request_type")
    for line_number, event in enumerate(events, start=1):
        for field in required_event_fields:
            if field not in event:
                raise BusinessError(
                    "E_INPUT_EVENT_FIELD",
                    f"第 {line_number} 条事件缺少字段 {field}",
                    {"line": line_number},
                )
        event_id = event["event_id"]
        if not isinstance(event_id, str) or not event_id:
            raise BusinessError(
                "E_INPUT_EVENT_ID",
                "事件标识不能为空",
                {"line": line_number},
            )
        if event_id in event_ids:
            raise BusinessError(
                "E_INPUT_EVENT_DUPLICATE",
                "事件标识重复",
                {"event_id": event_id},
            )
        event_ids.add(event_id)
        if event["resource_id"] not in resource_ids:
            raise BusinessError(
                "E_INPUT_EVENT_RESOURCE_UNKNOWN",
                "事件引用了资源清单中不存在的资源",
                {
                    "event_id": event_id,
                    "resource_id": event["resource_id"],
                    "line": line_number,
                },
            )
        timestamp = event["timestamp_ms"]
        if not isinstance(timestamp, int) or isinstance(timestamp, bool) or timestamp <= 0:
            raise BusinessError(
                "E_INPUT_EVENT_TIMESTAMP",
                "事件毫秒时间戳必须是正整数",
                {"event_id": event_id, "timestamp_ms": timestamp},
            )
        if not isinstance(event["region"], str) or not event["region"]:
            raise BusinessError(
                "E_INPUT_EVENT_REGION",
                "终端区域不能为空",
                {"event_id": event_id},
            )
        if not isinstance(event["request_type"], str) or not event["request_type"]:
            raise BusinessError(
                "E_INPUT_EVENT_TYPE",
                "请求类型不能为空",
                {"event_id": event_id},
            )
