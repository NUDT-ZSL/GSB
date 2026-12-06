"""Deterministic loaders and validation for telemetry, events, and roles."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from .constants import (
    DEFAULT_DEVIATION_THRESHOLD,
    EVENT_TYPE_ALIASES,
    METRICS,
)
from .models import (
    EventRecord,
    LoadIssue,
    LoadResult,
    RoleDefinition,
    Series,
    TelemetryPoint,
    TelemetryRecord,
)
from .util import is_int, is_number, read_json


def _first_present(mapping: dict[str, Any], names: Iterable[str]) -> tuple[str | None, Any]:
    for name in names:
        if name in mapping:
            return name, mapping[name]
    return None, None


def _extract_list(
    payload: Any,
    keys: Iterable[str],
    collection_path: str,
    issues: list[LoadIssue],
) -> list[Any] | None:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in keys:
            if key in payload:
                value = payload[key]
                if isinstance(value, list):
                    return value
                issues.append(
                    LoadIssue(
                        path=f"{collection_path}.{key}",
                        code="collection_not_list",
                        message=f"字段 {key} 必须是数组",
                    )
                )
                return None
        issues.append(
            LoadIssue(
                path=collection_path,
                code="collection_missing",
                message=f"未找到数组字段，接受字段名: {', '.join(keys)}",
            )
        )
        return None
    issues.append(
        LoadIssue(
            path=collection_path,
            code="root_shape",
            message="根节点必须是数组或包含记录数组的对象",
        )
    )
    return None


def _parse_roles(payload: Any, issues: list[LoadIssue]) -> dict[str, RoleDefinition]:
    roles_rows = _extract_list(
        payload,
        ("roles", "role_definitions", "roleDefinitions", "records", "items", "data"),
        "roles",
        issues,
    )
    if roles_rows is None:
        return {}

    default_threshold = DEFAULT_DEVIATION_THRESHOLD
    if isinstance(payload, dict):
        _, top_threshold = _first_present(
            payload, ("deviation_threshold", "deviationThreshold", "threshold")
        )
        if top_threshold is not None:
            if is_number(top_threshold) and float(top_threshold) >= 0:
                default_threshold = float(top_threshold)
            else:
                issues.append(
                    LoadIssue(
                        path="roles.deviation_threshold",
                        code="invalid_default_threshold",
                        message="默认偏离度阈值必须是有限非负数",
                    )
                )

    roles: dict[str, RoleDefinition] = {}
    declared_instances: dict[str, tuple[int, str]] = {}

    for index, row in enumerate(roles_rows):
        row_path = f"roles[{index}]"
        if not isinstance(row, dict):
            issues.append(
                LoadIssue(
                    path=row_path,
                    code="role_row_shape",
                    message="角色声明必须是对象",
                )
            )
            continue

        _, raw_role = _first_present(row, ("role", "name", "role_id", "id"))
        if not isinstance(raw_role, str) or not raw_role.strip():
            issues.append(
                LoadIssue(
                    path=f"{row_path}.role",
                    code="invalid_role",
                    message="角色标识必须是非空字符串",
                )
            )
            continue
        role = raw_role.strip()
        if role in roles:
            issues.append(
                LoadIssue(
                    path=f"{row_path}.role",
                    code="duplicate_role",
                    message=f"角色 {role!r} 重复声明",
                    role=role,
                )
            )
            continue

        _, raw_instances = _first_present(
            row,
            ("instances", "instance_ids", "instanceIds", "members", "member_instances"),
        )
        if not isinstance(raw_instances, list):
            issues.append(
                LoadIssue(
                    path=f"{row_path}.instances",
                    code="invalid_instances",
                    message="角色实例清单必须是数组",
                    role=role,
                )
            )
            continue

        instance_list: list[str] = []
        seen_in_role: set[str] = set()
        valid_instances = True
        for member_index, raw_instance in enumerate(raw_instances):
            member_path = f"{row_path}.instances[{member_index}]"
            if not isinstance(raw_instance, str) or not raw_instance.strip():
                issues.append(
                    LoadIssue(
                        path=member_path,
                        code="invalid_instance_id",
                        message="实例标识必须是非空字符串",
                        role=role,
                    )
                )
                valid_instances = False
                continue
            instance_id = raw_instance.strip()
            if instance_id in seen_in_role:
                issues.append(
                    LoadIssue(
                        path=member_path,
                        code="duplicate_role_instance",
                        message=f"实例 {instance_id!r} 在同一角色中重复出现",
                        instance_id=instance_id,
                        role=role,
                    )
                )
                valid_instances = False
                continue
            if instance_id in declared_instances:
                prior_index, prior_role = declared_instances[instance_id]
                issues.append(
                    LoadIssue(
                        path=member_path,
                        code="conflicting_instance_role",
                        message=(
                            f"实例 {instance_id!r} 已由 roles[{prior_index}] 声明为 "
                            f"{prior_role!r}，当前又声明为 {role!r}"
                        ),
                        instance_id=instance_id,
                        role=role,
                    )
                )
                valid_instances = False
                continue
            seen_in_role.add(instance_id)
            declared_instances[instance_id] = (index, role)
            instance_list.append(instance_id)

        _, raw_threshold = _first_present(
            row, ("deviation_threshold", "deviationThreshold", "threshold")
        )
        if raw_threshold is None:
            threshold = default_threshold
        elif is_number(raw_threshold) and float(raw_threshold) >= 0:
            threshold = float(raw_threshold)
        else:
            issues.append(
                LoadIssue(
                    path=f"{row_path}.deviation_threshold",
                    code="invalid_threshold",
                    message="偏离度阈值必须是有限非负数",
                    role=role,
                )
            )
            valid_instances = False
            threshold = default_threshold

        quotas: dict[str, int] = {}
        quota_sources = (
            ("quotas",),
            ("quota_by_metric", "quotaByMetric"),
            ("capacity", "capacity_upper", "capacityUpper"),
            ("quota",),
        )
        quota_path = f"{row_path}.quotas"
        quota_found = False
        for names in quota_sources:
            source_name, raw_quota = _first_present(row, names)
            if source_name is None:
                continue
            quota_found = True
            source_path = f"{row_path}.{source_name}"
            if isinstance(raw_quota, dict):
                quota_path = source_path
                for metric, value in raw_quota.items():
                    metric_name = str(metric).lower()
                    if metric_name not in METRICS:
                        issues.append(
                            LoadIssue(
                                path=f"{source_path}.{metric}",
                                code="unknown_quota_metric",
                                message=f"配额度量 {metric!r} 不属于 {METRICS}",
                                role=role,
                                metric=metric_name,
                                instance_ids=tuple(instance_list),
                            )
                        )
                        valid_instances = False
                        continue
                    if not is_int(value) or int(value) <= 0:
                        issues.append(
                            LoadIssue(
                                path=f"{source_path}.{metric}",
                                code="invalid_quota",
                                message="容量配额必须是正整数",
                                role=role,
                                metric=metric_name,
                                instance_ids=tuple(instance_list),
                            )
                        )
                        valid_instances = False
                        continue
                    quotas[metric_name] = int(value)
            elif is_int(raw_quota) and int(raw_quota) > 0:
                quotas = {"memory": int(raw_quota), "connections": int(raw_quota)}
            else:
                issues.append(
                    LoadIssue(
                        path=source_path,
                        code="invalid_quota",
                        message="容量配额必须是正整数或按度量声明的正整数对象",
                        role=role,
                        instance_ids=tuple(instance_list),
                    )
                )
                valid_instances = False
            break

        if not quota_found:
            issues.append(
                LoadIssue(
                    path=f"{row_path}.quotas",
                    code="missing_quota",
                    message="角色声明缺少容量配额",
                    role=role,
                    instance_ids=tuple(instance_list),
                )
            )
            valid_instances = False

        if not valid_instances:
            continue

        roles[role] = RoleDefinition(
            role=role,
            instances=tuple(instance_list),
            quotas=quotas,
            deviation_threshold=threshold,
            source_index=index,
        )

    return roles


def _parse_telemetry(
    payload: Any,
    roles: dict[str, RoleDefinition],
    issues: list[LoadIssue],
) -> tuple[list[TelemetryRecord], list[Series]]:
    rows = _extract_list(
        payload,
        ("telemetry", "records", "samples", "items", "data"),
        "telemetry",
        issues,
    )
    if rows is None:
        return [], []

    instance_roles = {
        instance_id: role.role
        for role in roles.values()
        for instance_id in role.instances
    }
    records: list[TelemetryRecord] = []
    for index, row in enumerate(rows):
        row_path = f"telemetry[{index}]"
        if not isinstance(row, dict):
            issues.append(
                LoadIssue(
                    path=row_path,
                    code="telemetry_row_shape",
                    message="遥测记录必须是对象",
                )
            )
            continue

        _, raw_instance = _first_present(
            row, ("instance_id", "instanceId", "instance", "id")
        )
        _, raw_role = _first_present(row, ("role", "instance_role", "instanceRole"))
        _, raw_metric = _first_present(row, ("metric", "metric_type", "metricType"))
        _, raw_timestamp = _first_present(
            row, ("timestamp", "sample_time", "sampleTime", "time")
        )
        _, raw_value = _first_present(row, ("value", "metric_value", "metricValue"))

        instance_id: str | None = None
        role: str | None = None
        metric: str | None = None

        if not isinstance(raw_instance, str) or not raw_instance.strip():
            issues.append(
                LoadIssue(
                    path=f"{row_path}.instance_id",
                    code="invalid_instance_id",
                    message="实例标识必须是非空字符串",
                )
            )
            continue
        instance_id = raw_instance.strip()

        if not isinstance(raw_role, str) or not raw_role.strip():
            issues.append(
                LoadIssue(
                    path=f"{row_path}.role",
                    code="invalid_role",
                    message="角色必须是非空字符串",
                    instance_id=instance_id,
                )
            )
            continue
        role = raw_role.strip()

        if not isinstance(raw_metric, str) or raw_metric.strip().lower() not in METRICS:
            issues.append(
                LoadIssue(
                    path=f"{row_path}.metric",
                    code="invalid_metric",
                    message=f"度量类型必须属于 {METRICS}",
                    instance_id=instance_id,
                    role=role,
                )
            )
            continue
        metric = raw_metric.strip().lower()

        if not is_int(raw_timestamp):
            issues.append(
                LoadIssue(
                    path=f"{row_path}.timestamp",
                    code="invalid_timestamp",
                    message="采样时刻必须是整数",
                    instance_id=instance_id,
                    role=role,
                    metric=metric,
                )
            )
            continue
        timestamp = int(raw_timestamp)

        if not is_int(raw_value):
            issues.append(
                LoadIssue(
                    path=f"{row_path}.value",
                    code="invalid_value",
                    message="度量值必须是整数",
                    instance_id=instance_id,
                    role=role,
                    metric=metric,
                )
            )
            continue
        value = int(raw_value)

        declared_role = instance_roles.get(instance_id)
        if declared_role is None:
            issues.append(
                LoadIssue(
                    path=f"{row_path}.instance_id",
                    code="unknown_instance",
                    message=f"实例 {instance_id!r} 无法在角色声明中解析到角色",
                    instance_id=instance_id,
                    role=role,
                    metric=metric,
                )
            )
            continue
        if declared_role != role:
            issues.append(
                LoadIssue(
                    path=f"{row_path}.role",
                    code="role_conflict",
                    message=(
                        f"实例 {instance_id!r} 在角色声明中属于 {declared_role!r}，"
                        f"遥测记录声明为 {role!r}"
                    ),
                    instance_id=instance_id,
                    role=role,
                    metric=metric,
                )
            )
            continue
        records.append(
            TelemetryRecord(
                instance_id=instance_id,
                role=role,
                metric=metric,
                timestamp=timestamp,
                value=value,
                source_index=index,
            )
        )

    grouped: dict[tuple[str, str, str], list[TelemetryRecord]] = defaultdict(list)
    for record in records:
        grouped[(record.instance_id, record.role, record.metric)].append(record)

    series: list[Series] = []
    invalid_series: set[tuple[str, str, str]] = set()
    for key, grouped_records in grouped.items():
        instance_id, role, metric = key
        ordered = sorted(grouped_records, key=lambda item: (item.timestamp, item.source_index))
        previous: TelemetryRecord | None = None
        for record in ordered:
            if previous is not None and record.timestamp == previous.timestamp:
                issues.append(
                    LoadIssue(
                        path=f"telemetry[{record.source_index}].timestamp",
                        code="duplicate_timestamp",
                        message=(
                            f"实例 {instance_id!r} 的 {metric} 序列存在重复采样时刻 "
                            f"{record.timestamp}（另见 telemetry[{previous.source_index}]）"
                        ),
                        instance_id=instance_id,
                        role=role,
                        metric=metric,
                    )
                )
                invalid_series.add(key)
            previous = record
        if key in invalid_series:
            continue
        quota = roles[role].quotas.get(metric)
        if quota is None:
            issues.append(
                LoadIssue(
                    path=f"roles[{roles[role].source_index}].quotas.{metric}",
                    code="missing_metric_quota",
                    message=(
                        f"角色 {role!r} 未为度量 {metric!r} 声明容量配额；"
                        f"实例 {instance_id!r} 无法执行耗尽外推"
                    ),
                    instance_id=instance_id,
                    role=role,
                    metric=metric,
                )
            )
        series.append(
            Series(
                instance_id=instance_id,
                role=role,
                metric=metric,
                points=[
                    TelemetryPoint(timestamp=record.timestamp, value=record.value)
                    for record in ordered
                ],
                quota=quota,
                deviation_threshold=roles[role].deviation_threshold,
            )
        )

    series.sort(key=lambda item: (item.role, item.metric, item.instance_id))
    return records, series


def _parse_events(
    payload: Any,
    roles: dict[str, RoleDefinition],
    issues: list[LoadIssue],
) -> list[EventRecord]:
    rows = _extract_list(
        payload,
        ("events", "event_records", "eventRecords", "items", "data"),
        "events",
        issues,
    )
    if rows is None:
        return []

    known_instances = {
        instance_id
        for role in roles.values()
        for instance_id in role.instances
    }
    events: list[EventRecord] = []
    seen_ids: dict[str, int] = {}
    for index, row in enumerate(rows):
        row_path = f"events[{index}]"
        if not isinstance(row, dict):
            issues.append(
                LoadIssue(
                    path=row_path,
                    code="event_row_shape",
                    message="事件记录必须是对象",
                )
            )
            continue

        _, raw_event_id = _first_present(row, ("event_id", "eventId", "id"))
        _, raw_type = _first_present(
            row, ("event_type", "eventType", "type", "kind")
        )
        _, raw_time = _first_present(
            row, ("logical_time", "logicalTime", "timestamp", "time")
        )
        _, raw_instances = _first_present(
            row,
            (
                "instances",
                "affected_instances",
                "affectedInstances",
                "instance_ids",
                "instanceIds",
            ),
        )

        event_id: str | None = None
        if not isinstance(raw_event_id, str) or not raw_event_id.strip():
            issues.append(
                LoadIssue(
                    path=f"{row_path}.event_id",
                    code="invalid_event_id",
                    message="事件标识必须是非空字符串",
                )
            )
            continue
        event_id = raw_event_id.strip()
        if event_id in seen_ids:
            issues.append(
                LoadIssue(
                    path=f"{row_path}.event_id",
                    code="duplicate_event_id",
                    message=(
                        f"事件标识 {event_id!r} 重复，另见 events[{seen_ids[event_id]}]"
                    ),
                )
            )
            continue
        seen_ids[event_id] = index

        if not isinstance(raw_type, str) or not raw_type.strip():
            issues.append(
                LoadIssue(
                    path=f"{row_path}.event_type",
                    code="invalid_event_type",
                    message="事件类型必须是非空字符串",
                )
            )
            continue
        original_type = raw_type.strip()
        canonical_type = EVENT_TYPE_ALIASES.get(original_type.lower())
        if canonical_type is None:
            issues.append(
                LoadIssue(
                    path=f"{row_path}.event_type",
                    code="unsupported_event_type",
                    message=(
                        f"事件类型 {original_type!r} 不受支持；"
                        f"接受 {sorted(set(EVENT_TYPE_ALIASES.values()))}"
                    ),
                )
            )
            continue

        if not is_int(raw_time):
            issues.append(
                LoadIssue(
                    path=f"{row_path}.logical_time",
                    code="invalid_logical_time",
                    message="事件逻辑时刻必须是整数",
                )
            )
            continue
        logical_time = int(raw_time)

        if not isinstance(raw_instances, list):
            issues.append(
                LoadIssue(
                    path=f"{row_path}.instances",
                    code="invalid_event_instances",
                    message="关联实例列表必须是数组",
                )
            )
            continue
        affected: list[str] = []
        seen_affected: set[str] = set()
        valid_event = True
        for member_index, raw_instance in enumerate(raw_instances):
            member_path = f"{row_path}.instances[{member_index}]"
            if not isinstance(raw_instance, str) or not raw_instance.strip():
                issues.append(
                    LoadIssue(
                        path=member_path,
                        code="invalid_event_instance",
                        message="关联实例标识必须是非空字符串",
                    )
                )
                valid_event = False
                continue
            instance_id = raw_instance.strip()
            if instance_id in seen_affected:
                issues.append(
                    LoadIssue(
                        path=member_path,
                        code="duplicate_event_instance",
                        message=f"事件中的实例 {instance_id!r} 重复",
                        instance_id=instance_id,
                    )
                )
                valid_event = False
                continue
            seen_affected.add(instance_id)
            affected.append(instance_id)
            if instance_id not in known_instances:
                issues.append(
                    LoadIssue(
                        path=member_path,
                        code="unknown_event_instance",
                        message=(
                            f"事件 {event_id!r} 引用的实例 {instance_id!r} "
                            "未出现在角色声明中"
                        ),
                        severity="warning",
                        instance_id=instance_id,
                    )
                )
        if not valid_event:
            continue
        events.append(
            EventRecord(
                event_id=event_id,
                event_type=canonical_type,
                original_event_type=original_type,
                logical_time=logical_time,
                instances=tuple(affected),
                source_index=index,
            )
        )

    events.sort(key=lambda item: (item.logical_time, item.event_id))
    return events


def load_payloads(
    telemetry_payload: Any,
    events_payload: Any,
    roles_payload: Any,
) -> LoadResult:
    """Validate in-memory JSON payloads and build canonical grouped series."""
    issues: list[LoadIssue] = []
    roles = _parse_roles(roles_payload, issues)
    records, series = _parse_telemetry(telemetry_payload, roles, issues)
    events = _parse_events(events_payload, roles, issues)
    return LoadResult(
        series=series,
        roles=roles,
        events=events,
        issues=issues,
        telemetry_record_count=len(records),
    )


def _read_payload(path: str | Path, label: str, issues: list[LoadIssue]) -> Any:
    try:
        return read_json(path)
    except FileNotFoundError:
        issues.append(
            LoadIssue(
                path=str(path),
                code="file_not_found",
                message=f"{label} 文件不存在",
            )
        )
    except (OSError, UnicodeError) as exc:
        issues.append(
            LoadIssue(
                path=str(path),
                code="file_read_error",
                message=f"{label} 文件读取失败: {exc}",
            )
        )
    except ValueError as exc:
        issues.append(
            LoadIssue(
                path=str(path),
                code="json_parse_error",
                message=f"{label} JSON 解析失败: {exc}",
            )
        )
    return None


def load_bundle(
    telemetry_path: str | Path,
    events_path: str | Path,
    roles_path: str | Path,
) -> LoadResult:
    """Read the three canonical JSON inputs and validate them."""
    issues: list[LoadIssue] = []
    roles_payload = _read_payload(roles_path, "角色声明", issues)
    telemetry_payload = _read_payload(telemetry_path, "遥测", issues)
    events_payload = _read_payload(events_path, "事件", issues)

    if roles_payload is None:
        roles = {}
        # Still report telemetry shape errors, but do not cascade unknown-role
        # errors for every record when the role file itself is unreadable.
        if telemetry_payload is None:
            return LoadResult(issues=issues)
        return LoadResult(issues=issues)

    roles = _parse_roles(roles_payload, issues)
    if telemetry_payload is None:
        series: list[Series] = []
        records: list[TelemetryRecord] = []
    else:
        records, series = _parse_telemetry(telemetry_payload, roles, issues)
    events = (
        []
        if events_payload is None
        else _parse_events(events_payload, roles, issues)
    )
    return LoadResult(
        series=series,
        roles=roles,
        events=events,
        issues=issues,
        telemetry_record_count=len(records),
    )

