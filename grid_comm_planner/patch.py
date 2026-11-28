"""Project parameter patch application."""

from __future__ import annotations

import re
from typing import Any

from .errors import ProjectValidationError, issue
from .util import clone, deep_merge


POLICY_KEYS = {
    "score_weights",
    "weights",
    "backup_rule",
    "backup_rules",
    "stability_window",
    "flap_window",
    "flap_switch_threshold",
    "failback_enabled",
    "failback_stable_ticks",
    "balance_weight",
    "sla_tick_seconds",
    "logical_tick_seconds",
}

PATCH_META_KEYS = {
    "description",
    "name",
    "reason",
    "affected_flow_ids",
    "force_affected_flow_ids",
}


def _patch_error(message: str, field_path: str = "$.patch") -> ProjectValidationError:
    return ProjectValidationError(
        [
            issue(
                "E_PATCH_INVALID",
                field_path,
                message,
            ).as_dict()
        ]
    )


def _record_id(record: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = record.get(key)
        if value is not None:
            return str(value)
    return None


def _merge_records(
    current: Any,
    updates: Any,
    *,
    id_keys: tuple[str, ...],
    field_path: str,
) -> list[dict[str, Any]]:
    records = []
    if isinstance(current, dict):
        for key, value in current.items():
            if isinstance(value, dict):
                record = clone(value)
                if _record_id(record, id_keys) is None:
                    record["id"] = key
                records.append(record)
    elif isinstance(current, list):
        records = [clone(item) for item in current if isinstance(item, dict)]
    else:
        records = []

    if isinstance(updates, dict):
        updates = [
            {"id": key, **clone(value)}
            if isinstance(value, dict)
            else {"id": key, "value": clone(value)}
            for key, value in updates.items()
        ]
    if not isinstance(updates, list):
        raise _patch_error(f"{field_path} 必须是对象或数组", field_path)

    index = {_record_id(record, id_keys): index for index, record in enumerate(records)}
    for update_index, update in enumerate(updates):
        if not isinstance(update, dict):
            raise _patch_error(
                f"{field_path}[{update_index}] 必须是对象",
                f"{field_path}[{update_index}]",
            )
        identifier = _record_id(update, id_keys)
        if identifier is None:
            raise _patch_error(
                f"{field_path}[{update_index}] 缺少标识",
                f"{field_path}[{update_index}].id",
            )
        if identifier not in index:
            raise _patch_error(
                f"{field_path} 中不存在标识 {identifier!r}",
                f"{field_path}[{update_index}].id",
            )
        records[index[identifier]] = deep_merge(records[index[identifier]], update)
    return records


_PATH_TOKEN = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


def _parse_field_path(field_path: str) -> list[str | int]:
    return [
        int(index) if index != "" else token
        for token, index in _PATH_TOKEN.findall(field_path)
        if token != "" or index != ""
    ]


def _set_path(document: Any, field_path: str, value: Any) -> None:
    parts = _parse_field_path(field_path)
    if not parts:
        raise _patch_error("set 操作的 field_path 不能为空", field_path)
    cursor = document
    for part in parts[:-1]:
        if isinstance(part, int):
            if not isinstance(cursor, list) or part >= len(cursor):
                raise _patch_error(f"field_path {field_path!r} 的数组索引不存在", field_path)
            cursor = cursor[part]
        else:
            if not isinstance(cursor, dict):
                raise _patch_error(f"field_path {field_path!r} 无法写入对象", field_path)
            if part not in cursor:
                cursor[part] = {}
            cursor = cursor[part]
    final = parts[-1]
    if isinstance(final, int):
        if not isinstance(cursor, list) or final >= len(cursor):
            raise _patch_error(f"field_path {field_path!r} 的数组索引不存在", field_path)
        cursor[final] = clone(value)
    else:
        if not isinstance(cursor, dict):
            raise _patch_error(f"field_path {field_path!r} 无法写入对象", field_path)
        cursor[final] = clone(value)


def apply_project_patch(project: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(project, dict):
        raise _patch_error("原始工程必须是 JSON 对象")
    if not isinstance(patch, dict):
        raise _patch_error("补丁必须是 JSON 对象")
    patched = clone(project)
    patched.setdefault("policy", {})
    if not isinstance(patched["policy"], dict):
        raise _patch_error("原始工程 policy 必须是对象", "policy")

    policy_patch = {}
    for key, value in patch.items():
        if key in PATCH_META_KEYS:
            continue
        if key in POLICY_KEYS:
            policy_patch[key] = clone(value)
    if isinstance(patch.get("policy"), dict):
        policy_patch = deep_merge(policy_patch, patch["policy"])
    if isinstance(patch.get("policy_patch"), dict):
        policy_patch = deep_merge(policy_patch, patch["policy_patch"])
    if patch.get("default_health_thresholds") is not None:
        policy_patch["default_health_thresholds"] = clone(
            patch["default_health_thresholds"]
        )
    if patch.get("health_thresholds") is not None:
        policy_patch["default_health_thresholds"] = clone(
            patch["health_thresholds"]
        )
    if policy_patch:
        patched["policy"] = deep_merge(patched["policy"], policy_patch)

    if "path_health_thresholds" in patch:
        updates = patch["path_health_thresholds"]
        if not isinstance(updates, dict):
            raise _patch_error(
                "path_health_thresholds 必须是以路径标识为键的对象",
                "path_health_thresholds",
            )
        patched["paths"] = _merge_records(
            patched.get("paths"),
            {
                path_id: {"health_thresholds": thresholds}
                for path_id, thresholds in updates.items()
            },
            id_keys=("id", "path_id"),
            field_path="paths",
        )

    for patch_key, collection_key, id_keys in (
        ("paths", "paths", ("id", "path_id")),
        ("path_overrides", "paths", ("id", "path_id")),
        ("business_flows", "business_flows", ("id", "flow_id")),
        ("flows", "business_flows", ("id", "flow_id")),
        ("flow_overrides", "business_flows", ("id", "flow_id")),
        ("events", "events", ("id", "event_id")),
        ("operators", "operators", ("id", "operator_id", "code")),
        ("supply_offices", "supply_offices", ("id", "office_id")),
        ("stations", "stations", ("id", "station_id")),
    ):
        if patch_key not in patch:
            continue
        if collection_key not in patched and collection_key == "business_flows":
            patched[collection_key] = []
        patched[collection_key] = _merge_records(
            patched.get(collection_key),
            patch[patch_key],
            id_keys=id_keys,
            field_path=collection_key,
        )

    if "set" in patch:
        operations = patch["set"]
        if not isinstance(operations, list):
            raise _patch_error("set 必须是数组", "set")
        for index, operation in enumerate(operations):
            if not isinstance(operation, dict):
                raise _patch_error(f"set[{index}] 必须是对象", f"set[{index}]")
            field_path = operation.get("field_path") or operation.get("path")
            if not isinstance(field_path, str) or "value" not in operation:
                raise _patch_error(
                    f"set[{index}] 必须包含 field_path 与 value",
                    f"set[{index}]",
                )
            _set_path(patched, field_path, operation["value"])

    if "simulation" in patch:
        if not isinstance(patch["simulation"], dict):
            raise _patch_error("simulation 必须是对象", "simulation")
        patched["simulation"] = deep_merge(
            patched.get("simulation") or {}, patch["simulation"]
        )
    if "times" in patch:
        patched.setdefault("simulation", {})["times"] = clone(patch["times"])
    return patched
