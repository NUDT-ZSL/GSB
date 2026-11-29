"""Input normalization and non-fatal configuration validation."""

from __future__ import annotations

import copy
import json
import math
from typing import Any

from .constants import (
    ALLOWED_ENCODINGS,
    DEFAULT_COMPRESSION_LEVELS,
    ENCODING_ORDER,
    ERROR_CODES,
    INTERFACE_TYPES,
    SCHEMA_VERSION,
)

_ENCODING_SORT = {encoding: index for index, encoding in enumerate(ENCODING_ORDER)}
_PATCH_KEYS = {
    "schema_version",
    "name",
    "description",
    "channel_weights",
    "interface_encodings",
    "interface_fallback",
}


def _safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    try:
        json.dumps(value, ensure_ascii=False, sort_keys=True)
        return value
    except (TypeError, ValueError):
        return repr(value)


def error_record(
    code: str,
    entity_type: str,
    entity_id: str,
    field: str,
    message: str,
    value: Any = None,
) -> dict[str, Any]:
    record = {
        "code": code,
        "title": ERROR_CODES.get(code, "配置错误"),
        "severity": "error",
        "entity_type": entity_type,
        "entity_id": entity_id,
        "field": field,
        "message": message,
    }
    if value is not None:
        record["value"] = _safe_value(value)
    return record


def sort_and_dedupe_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for item in errors:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True)
        unique[key] = item
    return [
        unique[key]
        for key in sorted(
            unique,
            key=lambda raw: (
                unique[raw].get("code", ""),
                unique[raw].get("entity_type", ""),
                unique[raw].get("entity_id", ""),
                unique[raw].get("field", ""),
                unique[raw].get("message", ""),
                raw,
            ),
        )
    ]


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    return default


def _normalize_encodings(
    value: Any,
    entity_type: str,
    entity_id: str,
    field: str,
    errors: list[dict[str, Any]],
    empty_code: str,
) -> list[str]:
    if not isinstance(value, list):
        errors.append(
            error_record(
                "CFG-010",
                entity_type,
                entity_id,
                field,
                "内容编码声明必须为数组",
                value,
            )
        )
        value = []
    valid: list[str] = []
    for index, encoding in enumerate(value):
        if not isinstance(encoding, str) or encoding not in ALLOWED_ENCODINGS:
            errors.append(
                error_record(
                    "CFG-001",
                    entity_type,
                    entity_id,
                    f"{field}[{index}]",
                    "非法内容编码标识；仅允许 br、deflate、gzip、identity",
                    encoding,
                )
            )
            continue
        valid.append(encoding)
    normalized = sorted(set(valid), key=lambda enc: (_ENCODING_SORT[enc], enc))
    if not normalized:
        errors.append(
            error_record(
                empty_code,
                entity_type,
                entity_id,
                field,
                "内容编码声明不得为空",
                value,
            )
        )
    return normalized


def _normalize_weight(
    value: Any,
    entity_type: str,
    entity_id: str,
    field: str,
    errors: list[dict[str, Any]],
) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(
            error_record(
                "CFG-007",
                entity_type,
                entity_id,
                field,
                "偏好权重必须为非负数值",
                value,
            )
        )
        return None
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if value < 0 or not finite:
        errors.append(
            error_record(
                "CFG-007",
                entity_type,
                entity_id,
                field,
                "偏好权重必须为有限非负数",
                value,
            )
        )
        return None
    return value


def _normalize_compression_level(
    encoding: str,
    value: Any,
    instance_id: str,
    interface_type: str,
    errors: list[dict[str, Any]],
) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        errors.append(
            error_record(
                "CFG-006",
                "interface",
                f"{instance_id}/{interface_type}",
                f"compression_levels.{encoding}",
                "压缩级别必须为整数",
                value,
            )
        )
        return None
    lower = 0 if encoding in {"gzip", "deflate"} else 1
    if not lower <= value <= 9:
        errors.append(
            error_record(
                "CFG-006",
                "interface",
                f"{instance_id}/{interface_type}",
                f"compression_levels.{encoding}",
                f"压缩级别超出范围 {lower}..9",
                value,
            )
        )
        return None
    return value


def apply_strategy_patch(
    document: dict[str, Any], patch: dict[str, Any] | None
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Apply a strategy patch to a deep copy of ``document``.

    Channel weight patches update only encodings already declared by each
    client in the channel. Interface encoding patches replace the declared
    available-encoding list. Interface fallback patches replace the boolean.
    """

    result = copy.deepcopy(document)
    errors: list[dict[str, Any]] = []
    if patch is None:
        return result, errors
    if not isinstance(patch, dict):
        errors.append(
            error_record(
                "CFG-012",
                "strategy_patch",
                "patch",
                "$",
                "策略参数文件必须是 JSON 对象",
                patch,
            )
        )
        return result, errors

    unknown = sorted(set(patch) - _PATCH_KEYS)
    for key in unknown:
        errors.append(
            error_record(
                "CFG-014",
                "strategy_patch",
                "patch",
                key,
                "策略参数含未知字段",
                patch.get(key),
            )
        )

    raw_channels = result.get("channels", [])
    if not isinstance(raw_channels, list):
        raw_channels = []
    channels = {
        item.get("id"): item
        for item in raw_channels
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    channel_weights = patch.get("channel_weights", {})
    if not isinstance(channel_weights, dict):
        errors.append(
            error_record(
                "CFG-012",
                "strategy_patch",
                "patch",
                "channel_weights",
                "channel_weights 必须为对象",
                channel_weights,
            )
        )
    else:
        for channel_id in sorted(channel_weights):
            override = channel_weights[channel_id]
            if channel_id not in channels:
                errors.append(
                    error_record(
                        "CFG-013",
                        "strategy_patch",
                        channel_id,
                        f"channel_weights.{channel_id}",
                        "渠道不存在",
                        channel_id,
                    )
                )
                continue
            if not isinstance(override, dict):
                errors.append(
                    error_record(
                        "CFG-012",
                        "strategy_patch",
                        channel_id,
                        f"channel_weights.{channel_id}",
                        "渠道权重覆盖必须为对象",
                        override,
                    )
                )
                continue
            cleaned: dict[str, int | float] = {}
            for encoding in sorted(override):
                if encoding not in ALLOWED_ENCODINGS:
                    errors.append(
                        error_record(
                            "CFG-001",
                            "strategy_patch",
                            channel_id,
                            f"channel_weights.{channel_id}.{encoding}",
                            "非法内容编码标识；仅允许 br、deflate、gzip、identity",
                            encoding,
                        )
                    )
                    continue
                weight = _normalize_weight(
                    override[encoding],
                    "strategy_patch",
                    channel_id,
                    f"channel_weights.{channel_id}.{encoding}",
                    errors,
                )
                if weight is not None:
                    cleaned[encoding] = weight
            raw_clients = channels[channel_id].get("clients", [])
            if not isinstance(raw_clients, list):
                raw_clients = []
            for client in raw_clients:
                if not isinstance(client, dict):
                    continue
                decodable = client.get("decodable_encodings", [])
                if not isinstance(decodable, list):
                    continue
                weights = client.get("preference_weights")
                if not isinstance(weights, dict):
                    weights = {}
                    client["preference_weights"] = weights
                for encoding, weight in cleaned.items():
                    if encoding in decodable:
                        weights[encoding] = weight

    raw_instances = result.get("upstream_instances", [])
    if not isinstance(raw_instances, list):
        raw_instances = []
    instances = {
        item.get("id"): item
        for item in raw_instances
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    encoding_patch = patch.get("interface_encodings", {})
    if not isinstance(encoding_patch, dict):
        errors.append(
            error_record(
                "CFG-012",
                "strategy_patch",
                "patch",
                "interface_encodings",
                "interface_encodings 必须为对象",
                encoding_patch,
            )
        )
    else:
        for instance_id in sorted(encoding_patch):
            per_interface = encoding_patch[instance_id]
            if instance_id not in instances:
                errors.append(
                    error_record(
                        "CFG-013",
                        "strategy_patch",
                        instance_id,
                        f"interface_encodings.{instance_id}",
                        "上游实例不存在",
                        instance_id,
                    )
                )
                continue
            if not isinstance(per_interface, dict):
                errors.append(
                    error_record(
                        "CFG-012",
                        "strategy_patch",
                        instance_id,
                        f"interface_encodings.{instance_id}",
                        "实例接口覆盖必须为对象",
                        per_interface,
                    )
                )
                continue
            interfaces = instances[instance_id].get("interfaces", {})
            if not isinstance(interfaces, dict):
                continue
            for interface_type in sorted(per_interface):
                if interface_type not in interfaces:
                    errors.append(
                        error_record(
                            "CFG-013",
                            "strategy_patch",
                            f"{instance_id}/{interface_type}",
                            f"interface_encodings.{instance_id}.{interface_type}",
                            "实例接口不存在",
                            interface_type,
                        )
                    )
                    continue
                if not isinstance(interfaces[interface_type], dict):
                    errors.append(
                        error_record(
                            "CFG-010",
                            "strategy_patch",
                            f"{instance_id}/{interface_type}",
                            f"interface_encodings.{instance_id}.{interface_type}",
                            "实例接口策略必须为对象",
                            interfaces[interface_type],
                        )
                    )
                    continue
                interfaces[interface_type]["available_encodings"] = copy.deepcopy(
                    per_interface[interface_type]
                )

    fallback_patch = patch.get("interface_fallback", {})
    if not isinstance(fallback_patch, dict):
        errors.append(
            error_record(
                "CFG-012",
                "strategy_patch",
                "patch",
                "interface_fallback",
                "interface_fallback 必须为对象",
                fallback_patch,
            )
        )
    else:
        for instance_id in sorted(fallback_patch):
            per_interface = fallback_patch[instance_id]
            if instance_id not in instances:
                errors.append(
                    error_record(
                        "CFG-013",
                        "strategy_patch",
                        instance_id,
                        f"interface_fallback.{instance_id}",
                        "上游实例不存在",
                        instance_id,
                    )
                )
                continue
            if not isinstance(per_interface, dict):
                errors.append(
                    error_record(
                        "CFG-012",
                        "strategy_patch",
                        instance_id,
                        f"interface_fallback.{instance_id}",
                        "实例回退策略覆盖必须为对象",
                        per_interface,
                    )
                )
                continue
            interfaces = instances[instance_id].get("interfaces", {})
            if not isinstance(interfaces, dict):
                continue
            for interface_type in sorted(per_interface):
                if interface_type not in interfaces:
                    errors.append(
                        error_record(
                            "CFG-013",
                            "strategy_patch",
                            f"{instance_id}/{interface_type}",
                            f"interface_fallback.{instance_id}.{interface_type}",
                            "实例接口不存在",
                            interface_type,
                        )
                    )
                    continue
                if not isinstance(interfaces[interface_type], dict):
                    errors.append(
                        error_record(
                            "CFG-010",
                            "strategy_patch",
                            f"{instance_id}/{interface_type}",
                            f"interface_fallback.{instance_id}.{interface_type}",
                            "实例接口策略必须为对象",
                            interfaces[interface_type],
                        )
                    )
                    continue
                if not isinstance(per_interface[interface_type], bool):
                    errors.append(
                        error_record(
                            "CFG-012",
                            "strategy_patch",
                            f"{instance_id}/{interface_type}",
                            f"interface_fallback.{instance_id}.{interface_type}",
                            "明文回退策略必须为布尔值",
                            per_interface[interface_type],
                        )
                    )
                    continue
                interfaces[interface_type][
                    "allow_plaintext_fallback"
                ] = per_interface[interface_type]

    return result, errors


class DonationModel:
    """Normalized, deterministic view of a donation preflight document."""

    def __init__(
        self,
        document: dict[str, Any],
        strategy: dict[str, Any] | None = None,
        strategy_name: str = "",
    ) -> None:
        self.strategy_name = strategy_name
        self.strategy_patch = copy.deepcopy(strategy) if strategy is not None else {}
        if not isinstance(document, dict):
            document = {}
        self.raw_document, patch_errors = apply_strategy_patch(document, strategy)
        self.errors: list[dict[str, Any]] = list(patch_errors)
        self.channels: dict[str, dict[str, Any]] = {}
        self.clients: dict[str, dict[str, Any]] = {}
        self.instances: dict[str, dict[str, Any]] = {}
        self.requests: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self._build_indexes()
        self._validate_references()
        self.errors = sort_and_dedupe_errors(self.errors)

    def _build_indexes(self) -> None:
        self._build_channels()
        self._build_instances()
        self._build_requests()
        self._build_events()

    def _build_channels(self) -> None:
        raw_channels = self.raw_document.get("channels", [])
        if not isinstance(raw_channels, list):
            self.errors.append(
                error_record(
                    "CFG-010",
                    "document",
                    "channels",
                    "channels",
                    "channels 必须为数组",
                    raw_channels,
                )
            )
            return
        for channel_index, raw_channel in enumerate(raw_channels):
            if not isinstance(raw_channel, dict):
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "channel",
                        f"index:{channel_index}",
                        "$",
                        "渠道条目必须为对象",
                        raw_channel,
                    )
                )
                continue
            channel_id = raw_channel.get("id")
            if not isinstance(channel_id, str) or not channel_id:
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "channel",
                        f"index:{channel_index}",
                        "id",
                        "渠道 id 必须为非空字符串",
                        channel_id,
                    )
                )
                continue
            if channel_id in self.channels:
                self.errors.append(
                    error_record(
                        "CFG-004",
                        "channel",
                        channel_id,
                        "id",
                        "渠道 id 重复",
                        channel_id,
                    )
                )
                continue
            channel = {
                "id": channel_id,
                "name": str(raw_channel.get("name", channel_id)),
                "clients": [],
            }
            raw_clients = raw_channel.get("clients", [])
            if not isinstance(raw_clients, list):
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "channel",
                        channel_id,
                        "clients",
                        "clients 必须为数组",
                        raw_clients,
                    )
                )
                raw_clients = []
            for client_index, raw_client in enumerate(raw_clients):
                if not isinstance(raw_client, dict):
                    self.errors.append(
                        error_record(
                            "CFG-010",
                            "client",
                            f"{channel_id}/index:{client_index}",
                            "$",
                            "客户端条目必须为对象",
                            raw_client,
                        )
                    )
                    continue
                client_id = raw_client.get("id")
                if not isinstance(client_id, str) or not client_id:
                    self.errors.append(
                        error_record(
                            "CFG-010",
                            "client",
                            f"{channel_id}/index:{client_index}",
                            "id",
                            "客户端 id 必须为非空字符串",
                            client_id,
                        )
                    )
                    continue
                if client_id in self.clients:
                    self.errors.append(
                        error_record(
                            "CFG-004",
                            "client",
                            client_id,
                            "id",
                            "客户端 id 重复",
                            client_id,
                        )
                    )
                    continue
                decodable = _normalize_encodings(
                    raw_client.get("decodable_encodings"),
                    "client",
                    client_id,
                    "decodable_encodings",
                    self.errors,
                    "CFG-009",
                )
                raw_weights = raw_client.get("preference_weights", {})
                if not isinstance(raw_weights, dict):
                    self.errors.append(
                        error_record(
                            "CFG-010",
                            "client",
                            client_id,
                            "preference_weights",
                            "preference_weights 必须为对象",
                            raw_weights,
                        )
                    )
                    raw_weights = {}
                weights: dict[str, int | float] = {}
                for encoding in decodable:
                    weight = _normalize_weight(
                        raw_weights.get(encoding, 0),
                        "client",
                        client_id,
                        f"preference_weights.{encoding}",
                        self.errors,
                    )
                    if weight is not None:
                        weights[encoding] = weight
                client = {
                    "id": client_id,
                    "channel_id": channel_id,
                    "decodable_encodings": decodable,
                    "preference_weights": weights,
                }
                self.clients[client_id] = client
                channel["clients"].append(client)
            self.channels[channel_id] = channel

    def _build_instances(self) -> None:
        raw_instances = self.raw_document.get("upstream_instances", [])
        if not isinstance(raw_instances, list):
            self.errors.append(
                error_record(
                    "CFG-010",
                    "document",
                    "upstream_instances",
                    "upstream_instances",
                    "upstream_instances 必须为数组",
                    raw_instances,
                )
            )
            return
        for instance_index, raw_instance in enumerate(raw_instances):
            if not isinstance(raw_instance, dict):
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "instance",
                        f"index:{instance_index}",
                        "$",
                        "上游实例条目必须为对象",
                        raw_instance,
                    )
                )
                continue
            instance_id = raw_instance.get("id")
            if not isinstance(instance_id, str) or not instance_id:
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "instance",
                        f"index:{instance_index}",
                        "id",
                        "上游实例 id 必须为非空字符串",
                        instance_id,
                    )
                )
                continue
            if instance_id in self.instances:
                self.errors.append(
                    error_record(
                        "CFG-004",
                        "instance",
                        instance_id,
                        "id",
                        "上游实例 id 重复",
                        instance_id,
                    )
                )
                continue
            raw_backups = raw_instance.get("backup_instance_ids", [])
            if not isinstance(raw_backups, list):
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "instance",
                        instance_id,
                        "backup_instance_ids",
                        "backup_instance_ids 必须为数组",
                        raw_backups,
                    )
                )
                raw_backups = []
            backups = sorted(
                {
                    item
                    for item in raw_backups
                    if isinstance(item, str) and bool(item)
                }
            )
            raw_interfaces = raw_instance.get("interfaces", {})
            if not isinstance(raw_interfaces, dict):
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "instance",
                        instance_id,
                        "interfaces",
                        "interfaces 必须为对象",
                        raw_interfaces,
                    )
                )
                raw_interfaces = {}
            interfaces: dict[str, dict[str, Any]] = {}
            for interface_type in sorted(raw_interfaces):
                raw_policy = raw_interfaces[interface_type]
                if not isinstance(interface_type, str) or not interface_type:
                    continue
                if not isinstance(raw_policy, dict):
                    self.errors.append(
                        error_record(
                            "CFG-010",
                            "interface",
                            f"{instance_id}/{interface_type}",
                            "$",
                            "接口策略必须为对象",
                            raw_policy,
                        )
                    )
                    raw_policy = {}
                available = _normalize_encodings(
                    raw_policy.get("available_encodings"),
                    "interface",
                    f"{instance_id}/{interface_type}",
                    "available_encodings",
                    self.errors,
                    "CFG-002",
                )
                raw_levels = raw_policy.get("compression_levels", {})
                if not isinstance(raw_levels, dict):
                    self.errors.append(
                        error_record(
                            "CFG-010",
                            "interface",
                            f"{instance_id}/{interface_type}",
                            "compression_levels",
                            "compression_levels 必须为对象",
                            raw_levels,
                        )
                    )
                    raw_levels = {}
                levels: dict[str, int] = {}
                for encoding in sorted(raw_levels):
                    if encoding not in ALLOWED_ENCODINGS:
                        self.errors.append(
                            error_record(
                                "CFG-001",
                                "interface",
                                f"{instance_id}/{interface_type}",
                                f"compression_levels.{encoding}",
                                "非法内容编码标识；仅允许 br、deflate、gzip、identity",
                                encoding,
                            )
                        )
                        continue
                    if encoding == "identity":
                        continue
                    level = _normalize_compression_level(
                        encoding,
                        raw_levels[encoding],
                        instance_id,
                        interface_type,
                        self.errors,
                    )
                    if level is not None:
                        levels[encoding] = level
                fallback = raw_policy.get("allow_plaintext_fallback", False)
                if not isinstance(fallback, bool):
                    self.errors.append(
                        error_record(
                            "CFG-010",
                            "interface",
                            f"{instance_id}/{interface_type}",
                            "allow_plaintext_fallback",
                            "明文回退策略必须为布尔值",
                            fallback,
                        )
                    )
                    fallback = False
                interfaces[interface_type] = {
                    "available_encodings": available,
                    "compression_levels": levels,
                    "allow_plaintext_fallback": fallback,
                }
            self.instances[instance_id] = {
                "id": instance_id,
                "region": str(raw_instance.get("region", "")),
                "backup_instance_ids": backups,
                "interfaces": interfaces,
            }

    def _build_requests(self) -> None:
        raw_requests = self.raw_document.get("requests", [])
        if not isinstance(raw_requests, list):
            self.errors.append(
                error_record(
                    "CFG-010",
                    "document",
                    "requests",
                    "requests",
                    "requests 必须为数组",
                    raw_requests,
                )
            )
            return
        seen: set[str] = set()
        parsed: list[dict[str, Any]] = []
        for request_index, raw_request in enumerate(raw_requests):
            if not isinstance(raw_request, dict):
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "request",
                        f"index:{request_index}",
                        "$",
                        "请求条目必须为对象",
                        raw_request,
                    )
                )
                continue
            request_id = raw_request.get("id")
            if not isinstance(request_id, str) or not request_id:
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "request",
                        f"index:{request_index}",
                        "id",
                        "请求 id 必须为非空字符串",
                        request_id,
                    )
                )
                continue
            if request_id in seen:
                self.errors.append(
                    error_record(
                        "CFG-004",
                        "request",
                        request_id,
                        "id",
                        "请求 id 重复",
                        request_id,
                    )
                )
                continue
            seen.add(request_id)
            time_value = raw_request.get("time")
            if isinstance(time_value, bool) or not isinstance(time_value, int):
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "request",
                        request_id,
                        "time",
                        "逻辑时刻必须为整数",
                        time_value,
                    )
                )
                time_value = 0
            request = {
                "id": request_id,
                "time": time_value,
                "channel_id": str(raw_request.get("channel_id", "")),
                "client_id": str(raw_request.get("client_id", "")),
                "interface_type": str(raw_request.get("interface_type", "")),
                "primary_instance_id": str(
                    raw_request.get("primary_instance_id", "")
                ),
                "project_id": str(raw_request.get("project_id", "")),
                "project_title": str(raw_request.get("project_title", "")),
                "amount_cents": _as_int(raw_request.get("amount_cents"), 0),
                "payload_variant": str(raw_request.get("payload_variant", "small")),
                "memo": str(raw_request.get("memo", "")),
            }
            parsed.append(request)
        original_times = [item["time"] for item in parsed]
        if original_times != sorted(original_times):
            self.errors.append(
                error_record(
                    "CFG-011",
                    "document",
                    "requests",
                    "time",
                    "请求序列未按逻辑时刻排列；推演时将稳定排序",
                    original_times,
                )
            )
        self.requests = sorted(parsed, key=lambda item: (item["time"], item["id"]))

    def _build_events(self) -> None:
        raw_events = self.raw_document.get("events", [])
        if not isinstance(raw_events, list):
            self.errors.append(
                error_record(
                    "CFG-010",
                    "document",
                    "events",
                    "events",
                    "events 必须为数组",
                    raw_events,
                )
            )
            return
        parsed: list[dict[str, Any]] = []
        for event_index, raw_event in enumerate(raw_events):
            if not isinstance(raw_event, dict):
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "event",
                        f"index:{event_index}",
                        "$",
                        "事件条目必须为对象",
                        raw_event,
                    )
                )
                continue
            event_id = raw_event.get("id")
            if not isinstance(event_id, str) or not event_id:
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "event",
                        f"index:{event_index}",
                        "id",
                        "事件 id 必须为非空字符串",
                        event_id,
                    )
                )
                continue
            event_type = raw_event.get("type")
            if event_type not in {"instance_down", "instance_up"}:
                self.errors.append(
                    error_record(
                        "CFG-008",
                        "event",
                        event_id,
                        "type",
                        "事件类型必须为 instance_down 或 instance_up",
                        event_type,
                    )
                )
                continue
            time_value = raw_event.get("time")
            if isinstance(time_value, bool) or not isinstance(time_value, int):
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "event",
                        event_id,
                        "time",
                        "逻辑时刻必须为整数",
                        time_value,
                    )
                )
                time_value = 0
            sequence = raw_event.get("sequence", event_index)
            if isinstance(sequence, bool) or not isinstance(sequence, int):
                sequence = event_index
            instance_id = raw_event.get("instance_id")
            if not isinstance(instance_id, str) or not instance_id:
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "event",
                        event_id,
                        "instance_id",
                        "瞬断或恢复实例 id 必须为非空字符串",
                        instance_id,
                    )
                )
                continue
            event = {
                "id": event_id,
                "time": time_value,
                "sequence": sequence,
                "type": event_type,
                "instance_id": instance_id,
                "reason": str(raw_event.get("reason", "")),
                "source_index": event_index,
            }
            if instance_id not in self.instances:
                self.errors.append(
                    error_record(
                        "CFG-005",
                        "event",
                        event_id,
                        "instance_id",
                        "瞬断或恢复实例不存在",
                        instance_id,
                    )
                )
            if event_type == "instance_down":
                target = raw_event.get("failover_instance_id")
                if not isinstance(target, str) or not target:
                    self.errors.append(
                        error_record(
                            "CFG-003",
                            "event",
                            event_id,
                            "failover_instance_id",
                            "瞬断事件必须声明转投目标实例",
                            target,
                        )
                    )
                    target = ""
                event["failover_instance_id"] = target
                event["route_valid"] = True
                if target and target not in self.instances:
                    event["route_valid"] = False
                    self.errors.append(
                        error_record(
                            "CFG-003",
                            "event",
                            event_id,
                            "failover_instance_id",
                            "瞬断转投目标实例不存在",
                            target,
                        )
                    )
                elif target:
                    source = self.instances.get(instance_id)
                    if source is None:
                        event["route_valid"] = False
                    elif target not in source["backup_instance_ids"]:
                        event["route_valid"] = False
                        self.errors.append(
                            error_record(
                                "CFG-003",
                                "event",
                                event_id,
                                "failover_instance_id",
                                "瞬断转投目标不是已声明备用实例",
                                target,
                            )
                        )
            parsed.append(event)
        original_times = [item["time"] for item in parsed]
        if original_times != sorted(original_times):
            self.errors.append(
                error_record(
                    "CFG-011",
                    "document",
                    "events",
                    "time",
                    "事件序列未按逻辑时刻排列；推演时将稳定排序",
                    original_times,
                )
            )
        self.events = sorted(
            parsed,
            key=lambda item: (item["time"], item["sequence"], item["id"]),
        )

    def _validate_references(self) -> None:
        for request in self.requests:
            request_id = request["id"]
            channel_id = request["channel_id"]
            client_id = request["client_id"]
            instance_id = request["primary_instance_id"]
            interface_type = request["interface_type"]
            if channel_id not in self.channels:
                self.errors.append(
                    error_record(
                        "CFG-005",
                        "request",
                        request_id,
                        "channel_id",
                        "请求引用的渠道不存在",
                        channel_id,
                    )
                )
            if client_id not in self.clients:
                self.errors.append(
                    error_record(
                        "CFG-005",
                        "request",
                        request_id,
                        "client_id",
                        "请求引用的客户端不存在",
                        client_id,
                    )
                )
            elif (
                channel_id in self.channels
                and self.clients[client_id]["channel_id"] != channel_id
            ):
                self.errors.append(
                    error_record(
                        "CFG-005",
                        "request",
                        request_id,
                        "client_id",
                        "客户端不属于请求声明的渠道",
                        client_id,
                    )
                )
            if instance_id not in self.instances:
                self.errors.append(
                    error_record(
                        "CFG-005",
                        "request",
                        request_id,
                        "primary_instance_id",
                        "请求引用的上游实例不存在",
                        instance_id,
                    )
                )
            if interface_type not in INTERFACE_TYPES:
                self.errors.append(
                    error_record(
                        "CFG-010",
                        "request",
                        request_id,
                        "interface_type",
                        "接口类型必须为 donation_submit 或 project_query",
                        interface_type,
                    )
                )

    def interface_policy(
        self, instance_id: str, interface_type: str
    ) -> dict[str, Any] | None:
        instance = self.instances.get(instance_id)
        if not instance:
            return None
        return instance["interfaces"].get(interface_type)

    def client_weights(self, client_id: str) -> dict[str, int | float]:
        client = self.clients.get(client_id)
        return dict(client["preference_weights"]) if client else {}

    def client_encodings(self, client_id: str) -> list[str]:
        client = self.clients.get(client_id)
        return list(client["decodable_encodings"]) if client else []

    def default_level(self, encoding: str) -> int:
        return DEFAULT_COMPRESSION_LEVELS.get(encoding, 0)

    def channel_weight_signature(self) -> dict[str, Any]:
        return {
            channel_id: {
                client["id"]: dict(client["preference_weights"])
                for client in channel["clients"]
            }
            for channel_id, channel in self.channels.items()
        }

    def interface_signature(self) -> dict[str, Any]:
        signature: dict[str, Any] = {}
        for instance_id, instance in self.instances.items():
            for interface_type, policy in instance["interfaces"].items():
                key = f"{instance_id}/{interface_type}"
                signature[key] = {
                    "instance_id": instance_id,
                    "interface_type": interface_type,
                    "available_encodings": list(policy["available_encodings"]),
                    "compression_levels": dict(policy["compression_levels"]),
                    "allow_plaintext_fallback": policy["allow_plaintext_fallback"],
                }
        return signature


def build_model(
    document: dict[str, Any],
    strategy: dict[str, Any] | None = None,
    strategy_name: str = "",
) -> DonationModel:
    return DonationModel(document, strategy=strategy, strategy_name=strategy_name)


def empty_document() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "channels": [],
        "upstream_instances": [],
        "requests": [],
        "events": [],
    }
