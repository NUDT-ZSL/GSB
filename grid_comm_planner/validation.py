"""Whole-project reference-integrity validation."""

from __future__ import annotations

from typing import Any

from .errors import ProjectValidationError, issue, sort_issues
from .model import (
    complete_thresholds,
    default_health_thresholds,
    event_path_id,
    event_time,
    event_type,
    flow_bandwidth,
    flow_candidate_path_ids,
    flow_five_tuple,
    flow_max_latency,
    flow_priority,
    flow_time,
    flow_type,
    merge_thresholds,
    normalized_device_type,
    path_capacity,
    path_destination_station,
    path_first_hop,
    path_operator,
    path_samples,
    path_source_station,
    raw_path_thresholds,
    record_id,
    records_from,
)
from .util import is_number


def _id_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _duplicate_issues(
    records: list[tuple[str | None, int, str]],
    *,
    kind: str,
    station_id: Any = None,
    path_id: Any = None,
    flow_id: Any = None,
    event_id: Any = None,
) -> list:
    issues = []
    seen: dict[str, int] = {}
    for identifier, index, collection_name in records:
        if identifier is None:
            continue
        if identifier in seen:
            issues.append(
                issue(
                    "E_DUPLICATE_ID",
                    f"{collection_name}[{index}].id",
                    f"{kind}标识 {identifier!r} 重复（首次出现于索引 {seen[identifier]}）",
                    station_id=station_id,
                    path_id=path_id,
                    flow_id=flow_id,
                    event_id=event_id,
                )
            )
        else:
            seen[identifier] = index
    return issues


def validate_project(project: Any) -> dict[str, Any]:
    """Return a deterministic validation report; never partially accepts a project."""
    if not isinstance(project, dict):
        errors = [issue("E_PROJECT_OBJECT", "$", "工程根节点必须是 JSON 对象").as_dict()]
        return {"valid": False, "rejected": True, "error_count": 1, "errors": errors}

    issues = []

    office_records = records_from(project.get("supply_offices"), ("id", "office_id"))
    offices: dict[str, dict[str, Any]] = {}
    office_dupes = []
    for index, record in enumerate(office_records):
        office_id = _id_text(record_id(record, "id", "office_id", "supply_office_id"))
        office_dupes.append((office_id, index, "supply_offices"))
        if office_id is None:
            issues.append(
                issue("E_REQUIRED_FIELD", f"supply_offices[{index}].id", "供电所缺少标识")
            )
        else:
            record["id"] = office_id
            offices[office_id] = record
    issues.extend(
        _duplicate_issues(office_dupes, kind="供电所", station_id=None)
    )

    operator_records = records_from(project.get("operators"), ("id", "operator_id", "code"))
    operators: dict[str, dict[str, Any]] = {}
    operator_dupes = []
    for index, record in enumerate(operator_records):
        operator_id = _id_text(record_id(record, "id", "operator_id", "code"))
        operator_dupes.append((operator_id, index, "operators"))
        if operator_id is None:
            issues.append(
                issue("E_REQUIRED_FIELD", f"operators[{index}].id", "运营商缺少标识")
            )
        else:
            operators[operator_id] = record
    issues.extend(_duplicate_issues(operator_dupes, kind="运营商"))

    station_records = records_from(project.get("stations"), ("id", "station_id"))
    stations: dict[str, dict[str, Any]] = {}
    station_dupes = []
    for index, record in enumerate(station_records):
        station_id = _id_text(record_id(record, "id", "station_id"))
        station_dupes.append((station_id, index, "stations"))
        if station_id is None:
            issues.append(issue("E_REQUIRED_FIELD", f"stations[{index}].id", "站点缺少标识"))
            continue
        record["id"] = station_id
        if station_id in stations:
            continue
        stations[station_id] = record
        office_id = _id_text(
            record.get("supply_office_id")
            or record.get("office_id")
            or record.get("supply_office")
        )
        if office_id is None:
            issues.append(
                issue(
                    "E_REQUIRED_FIELD",
                    f"stations[{index}].supply_office_id",
                    "站点缺少所属供电所",
                    station_id=station_id,
                )
            )
        elif office_records and office_id not in offices:
            issues.append(
                issue(
                    "E_STATION_UNKNOWN_OFFICE",
                    f"stations[{index}].supply_office_id",
                    f"站点 {station_id!r} 引用了未声明的供电所 {office_id!r}",
                    station_id=station_id,
                )
            )
    issues.extend(_duplicate_issues(station_dupes, kind="站点"))

    devices: dict[str, dict[str, Any]] = {}
    device_dupes = []
    device_index = 0

    def check_device(
        device: dict[str, Any],
        device_field_path: str,
        station_id: Any,
    ) -> None:
        nonlocal device_index
        identifier = _id_text(record_id(device, "id", "device_id"))
        device_dupes.append((identifier, device_index, "devices"))
        device_index += 1
        if identifier is None:
            issues.append(
                issue(
                    "E_REQUIRED_FIELD",
                    f"{device_field_path}.id",
                    "计量装置缺少标识",
                    station_id=station_id,
                )
            )
            return
        if identifier in devices:
            return
        device["id"] = identifier
        devices[identifier] = device
        raw_type = device.get("device_type") or device.get("type") or device.get("kind")
        device_type_value = normalized_device_type(raw_type)
        if raw_type is None:
            issues.append(
                issue(
                    "E_REQUIRED_FIELD",
                    f"{device_field_path}.device_type",
                    f"计量装置 {identifier!r} 缺少类型",
                    station_id=station_id,
                )
            )
        elif device_type_value is None:
            issues.append(
                issue(
                    "E_DEVICE_TYPE_INVALID",
                    f"{device_field_path}.device_type",
                    f"计量装置 {identifier!r} 的类型 {raw_type!r} 不受支持",
                    station_id=station_id,
                )
            )
        device_station_id = _id_text(
            station_id
            if station_id is not None
            else device.get("station_id") or device.get("belongs_to_station_id")
        )
        if device_station_id is None:
            issues.append(
                issue(
                    "E_REQUIRED_FIELD",
                    f"{device_field_path}.station_id",
                    f"计量装置 {identifier!r} 缺少所属站点",
                )
            )
        elif device_station_id not in stations:
            issues.append(
                issue(
                    "E_DEVICE_UNKNOWN_STATION",
                    f"{device_field_path}.station_id",
                    f"计量装置 {identifier!r} 引用了未声明的站点 {device_station_id!r}",
                    station_id=device_station_id,
                )
            )
        device["station_id"] = device_station_id
        device["device_type"] = device_type_value

    for station_index, station in enumerate(station_records):
        station_id = _id_text(record_id(station, "id", "station_id"))
        for nested_key in ("devices", "meters", "terminals"):
            for nested_index, device in enumerate(
                records_from(station.get(nested_key), ("id", "device_id"))
            ):
                check_device(
                    device,
                    f"stations[{station_index}].{nested_key}[{nested_index}]",
                    station_id,
                )
    for top_index, device in enumerate(
        records_from(project.get("devices"), ("id", "device_id"))
    ):
        check_device(device, f"devices[{top_index}]", None)
    issues.extend(_duplicate_issues(device_dupes, kind="计量装置"))

    default_thresholds = default_health_thresholds(project)
    path_records = records_from(
        project.get("paths") or project.get("candidate_paths"), ("id", "path_id")
    )
    paths: dict[str, dict[str, Any]] = {}
    path_dupes = []
    for index, record in enumerate(path_records):
        path_id = _id_text(record_id(record, "id", "path_id"))
        path_dupes.append((path_id, index, "paths"))
        if path_id is None:
            issues.append(issue("E_REQUIRED_FIELD", f"paths[{index}].id", "候选路径缺少标识"))
            continue
        record["id"] = path_id
        if path_id in paths:
            continue
        paths[path_id] = record

        source_id = _id_text(path_source_station(record))
        destination_id = _id_text(path_destination_station(record))
        if source_id is None or source_id not in stations:
            issues.append(
                issue(
                    "E_PATH_ENDPOINT_UNKNOWN",
                    f"paths[{index}].source_station_id",
                    f"候选路径 {path_id!r} 的源端点 {source_id!r} 不存在",
                    station_id=source_id,
                    path_id=path_id,
                )
            )
        if destination_id is None or destination_id not in stations:
            issues.append(
                issue(
                    "E_PATH_ENDPOINT_UNKNOWN",
                    f"paths[{index}].destination_station_id",
                    f"候选路径 {path_id!r} 的宿端点 {destination_id!r} 不存在",
                    station_id=destination_id,
                    path_id=path_id,
                )
            )
        operator_id = _id_text(path_operator(record))
        if operator_id is None:
            issues.append(
                issue(
                    "E_REQUIRED_FIELD",
                    f"paths[{index}].operator",
                    f"候选路径 {path_id!r} 缺少运营商",
                    station_id=source_id,
                    path_id=path_id,
                )
            )
        elif operator_records and operator_id not in operators:
            issues.append(
                issue(
                    "E_PATH_OPERATOR_UNKNOWN",
                    f"paths[{index}].operator",
                    f"候选路径 {path_id!r} 引用了未声明的运营商 {operator_id!r}",
                    station_id=source_id,
                    path_id=path_id,
                )
            )
        first_hop = _id_text(path_first_hop(record))
        if first_hop is None:
            issues.append(
                issue(
                    "E_PATH_FIRST_HOP_MISSING",
                    f"paths[{index}].first_hop",
                    f"候选路径 {path_id!r} 缺少首跳标识",
                    station_id=source_id,
                    path_id=path_id,
                )
            )
        capacity = path_capacity(record)
        if capacity is not None and capacity <= 0:
            issues.append(
                issue(
                    "E_PATH_CAPACITY_INVALID",
                    f"paths[{index}].capacity_mbps",
                    f"候选路径 {path_id!r} 的容量必须大于 0",
                    station_id=source_id,
                    path_id=path_id,
                )
            )

        effective_thresholds = merge_thresholds(
            default_thresholds, raw_path_thresholds(record)
        )
        thresholds, threshold_errors = complete_thresholds(effective_thresholds)
        if thresholds is None:
            for threshold_key in threshold_errors:
                normalized_aliases = {
                    "max_latency_ms": "max_latency_ms",
                    "max_loss_pct": "max_loss_pct",
                    "min_bandwidth_mbps": "min_bandwidth_mbps",
                }
                if threshold_key in normalized_aliases:
                    code = "E_HEALTH_THRESHOLD_MISSING"
                    message = (
                        f"候选路径 {path_id!r} 缺少健康度阈值 {threshold_key}"
                    )
                else:
                    code = "E_HEALTH_THRESHOLD_INVALID"
                    message = (
                        f"候选路径 {path_id!r} 的健康度阈值 {threshold_key} 无效"
                    )
                issues.append(
                    issue(
                        code,
                        f"paths[{index}].health_thresholds.{threshold_key}",
                        message,
                        station_id=source_id,
                        path_id=path_id,
                    )
                )

        samples = path_samples(record)
        if not samples:
            issues.append(
                issue(
                    "E_PATH_SAMPLES_MISSING",
                    f"paths[{index}].samples",
                    f"候选路径 {path_id!r} 没有探测采样",
                    station_id=source_id,
                    path_id=path_id,
                )
            )
        for sample_index, sample in enumerate(samples):
            for field_name in (
                "time",
                "latency_ms",
                "loss_pct",
                "available_bandwidth_mbps",
            ):
                value = sample.get(field_name)
                if not is_number(value):
                    issues.append(
                        issue(
                            "E_PATH_SAMPLE_INVALID",
                            f"paths[{index}].samples[{sample_index}].{field_name}",
                            f"候选路径 {path_id!r} 的采样字段 {field_name} 不是有限数值",
                            station_id=source_id,
                            path_id=path_id,
                        )
                    )
                elif field_name != "time" and float(value) < 0:
                    issues.append(
                        issue(
                            "E_PATH_SAMPLE_INVALID",
                            f"paths[{index}].samples[{sample_index}].{field_name}",
                            f"候选路径 {path_id!r} 的采样字段 {field_name} 不能为负",
                            station_id=source_id,
                            path_id=path_id,
                        )
                    )
    issues.extend(_duplicate_issues(path_dupes, kind="候选路径"))

    flow_records = records_from(
        project.get("business_flows") or project.get("flows"), ("id", "flow_id")
    )
    if not station_records:
        issues.append(
            issue("E_REQUIRED_FIELD", "stations", "工程至少需要一个站点")
        )
    if not path_records:
        issues.append(
            issue("E_REQUIRED_FIELD", "paths", "工程至少需要一条候选路径")
        )
    if not flow_records:
        issues.append(
            issue("E_REQUIRED_FIELD", "business_flows", "工程至少需要一条业务流")
        )
    flows: dict[str, dict[str, Any]] = {}
    flow_dupes = []
    for index, record in enumerate(flow_records):
        flow_id = _id_text(record_id(record, "id", "flow_id"))
        flow_dupes.append((flow_id, index, "business_flows"))
        if flow_id is None:
            issues.append(issue("E_REQUIRED_FIELD", f"business_flows[{index}].id", "业务流缺少标识"))
            continue
        record["id"] = flow_id
        if flow_id in flows:
            continue
        flows[flow_id] = record
        five = flow_five_tuple(record)
        source_station = _id_text(five.get("source_station_id"))
        destination_station = _id_text(five.get("destination_station_id"))
        source_device = _id_text(five.get("source_device_id"))
        destination_device = _id_text(five.get("destination_device_id"))
        for label, value, field_path in (
            ("源站点", source_station, f"business_flows[{index}].five_tuple.source_station_id"),
            (
                "宿站点",
                destination_station,
                f"business_flows[{index}].five_tuple.destination_station_id",
            ),
        ):
            if value is None:
                issues.append(
                    issue(
                        "E_REQUIRED_FIELD",
                        field_path,
                        f"业务流 {flow_id!r} 缺{label}",
                        flow_id=flow_id,
                    )
                )
            elif value not in stations:
                issues.append(
                    issue(
                        "E_FLOW_STATION_UNKNOWN",
                        field_path,
                        f"业务流 {flow_id!r} 引用了未声明的{label} {value!r}",
                        station_id=value,
                        flow_id=flow_id,
                    )
                )
        for label, value, station_value, field_path in (
            (
                "源计量装置",
                source_device,
                source_station,
                f"business_flows[{index}].five_tuple.source_device_id",
            ),
            (
                "宿计量装置",
                destination_device,
                destination_station,
                f"business_flows[{index}].five_tuple.destination_device_id",
            ),
        ):
            if value is None:
                issues.append(
                    issue(
                        "E_REQUIRED_FIELD",
                        field_path,
                        f"业务流 {flow_id!r} 缺{label}",
                        station_id=station_value,
                        flow_id=flow_id,
                    )
                )
            elif value not in devices:
                issues.append(
                    issue(
                        "E_FLOW_DEVICE_UNKNOWN",
                        field_path,
                        f"业务流 {flow_id!r} 引用了未声明的{label} {value!r}",
                        station_id=station_value,
                        flow_id=flow_id,
                    )
                )
            elif device_station := _id_text(devices[value].get("station_id")):
                if station_value is not None and device_station != station_value:
                    issues.append(
                        issue(
                            "E_FLOW_DEVICE_STATION_MISMATCH",
                            field_path,
                            f"业务流 {flow_id!r} 的{label} {value!r} 不属于站点 {station_value!r}",
                            station_id=station_value,
                            flow_id=flow_id,
                        )
                    )
        service = _id_text(five.get("service"))
        if service is None:
            issues.append(
                issue(
                    "E_REQUIRED_FIELD",
                    f"business_flows[{index}].five_tuple.service",
                    f"业务流 {flow_id!r} 缺少五元组业务类型",
                    station_id=source_station,
                    flow_id=flow_id,
                )
            )
        raw_priority = record.get("priority") or record.get("priority_level") or record.get("rank")
        if raw_priority is None or flow_priority(record) is None:
            issues.append(
                issue(
                    "E_FLOW_PRIORITY_INVALID",
                    f"business_flows[{index}].priority",
                    f"业务流 {flow_id!r} 的优先级无效",
                    station_id=source_station,
                    flow_id=flow_id,
                )
            )
        if flow_type(record) is None:
            issues.append(
                issue(
                    "E_FLOW_TYPE_INVALID",
                    f"business_flows[{index}].flow_type",
                    f"业务流 {flow_id!r} 的业务类型无效",
                    station_id=source_station,
                    flow_id=flow_id,
                )
            )
        bandwidth = flow_bandwidth(record)
        if bandwidth is None or bandwidth <= 0:
            issues.append(
                issue(
                    "E_REQUIRED_FIELD",
                    f"business_flows[{index}].bandwidth_mbps",
                    f"业务流 {flow_id!r} 的带宽需求必须大于 0",
                    station_id=source_station,
                    flow_id=flow_id,
                )
            )
        max_latency = flow_max_latency(record)
        if max_latency is None or max_latency <= 0:
            issues.append(
                issue(
                    "E_REQUIRED_FIELD",
                    f"business_flows[{index}].max_latency_ms",
                    f"业务流 {flow_id!r} 的最大时延约束必须大于 0",
                    station_id=source_station,
                    flow_id=flow_id,
                )
            )
        start_time = flow_time(record, "start")
        end_time = flow_time(record, "end")
        if start_time is not None and not is_number(start_time):
            issues.append(
                issue(
                    "E_FLOW_TIME_INVALID",
                    f"business_flows[{index}].start_time",
                    f"业务流 {flow_id!r} 的起始时刻无效",
                    station_id=source_station,
                    flow_id=flow_id,
                )
            )
        if end_time is not None and not is_number(end_time):
            issues.append(
                issue(
                    "E_FLOW_TIME_INVALID",
                    f"business_flows[{index}].end_time",
                    f"业务流 {flow_id!r} 的结束时刻无效",
                    station_id=source_station,
                    flow_id=flow_id,
                )
            )
        if start_time is not None and end_time is not None and end_time < start_time:
            issues.append(
                issue(
                    "E_FLOW_TIME_INVALID",
                    f"business_flows[{index}].end_time",
                    f"业务流 {flow_id!r} 的结束时刻早于起始时刻",
                    station_id=source_station,
                    flow_id=flow_id,
                )
            )
        candidate_ids = flow_candidate_path_ids(record)
        if not candidate_ids:
            issues.append(
                issue(
                    "E_REQUIRED_FIELD",
                    f"business_flows[{index}].candidate_path_ids",
                    f"业务流 {flow_id!r} 没有候选路径",
                    station_id=source_station,
                    flow_id=flow_id,
                )
            )
        for candidate_index, candidate_id in enumerate(candidate_ids):
            candidate_id = _id_text(candidate_id)
            if candidate_id is None or candidate_id not in paths:
                issues.append(
                    issue(
                        "E_FLOW_PATH_UNKNOWN",
                        f"business_flows[{index}].candidate_path_ids[{candidate_index}]",
                        f"业务流 {flow_id!r} 引用了未声明的路径 {candidate_id!r}",
                        station_id=source_station,
                        path_id=candidate_id,
                        flow_id=flow_id,
                    )
                )
    issues.extend(_duplicate_issues(flow_dupes, kind="业务流"))

    event_records = records_from(
        project.get("events") or project.get("link_events"), ("id", "event_id")
    )
    event_dupes = []
    for index, record in enumerate(event_records):
        event_id = _id_text(record_id(record, "id", "event_id"))
        event_dupes.append((event_id, index, "events"))
        time_value = event_time(record)
        if time_value is None:
            issues.append(
                issue(
                    "E_EVENT_TIME_INVALID",
                    f"events[{index}].time",
                    "链路事件缺少有效逻辑时刻",
                    event_id=event_id,
                )
            )
        path_id = _id_text(event_path_id(record))
        if path_id is None or path_id not in paths:
            issues.append(
                issue(
                    "E_EVENT_PATH_UNKNOWN",
                    f"events[{index}].path_id",
                    f"链路事件引用了未声明的路径 {path_id!r}",
                    path_id=path_id,
                    event_id=event_id,
                )
            )
        if event_type(record) is None:
            issues.append(
                issue(
                    "E_EVENT_TYPE_INVALID",
                    f"events[{index}].type",
                    "链路事件类型无效",
                    path_id=path_id,
                    event_id=event_id,
                )
            )
    issues.extend(_duplicate_issues(event_dupes, kind="链路事件"))

    simulation = project.get("simulation") if isinstance(project.get("simulation"), dict) else {}
    raw_times = simulation.get("times") or simulation.get("logical_times")
    if raw_times is not None:
        if not isinstance(raw_times, (list, tuple)) or not raw_times:
            issues.append(
                issue(
                    "E_SIMULATION_TIME_INVALID",
                    "simulation.times",
                    "逻辑时刻序列必须是非空数组",
                )
            )
        else:
            for time_index, value in enumerate(raw_times):
                if not is_number(value):
                    issues.append(
                        issue(
                            "E_SIMULATION_TIME_INVALID",
                            f"simulation.times[{time_index}]",
                            "逻辑时刻必须是有限数值",
                        )
                    )

    errors = sort_issues(issues)
    return {
        "valid": not errors,
        "rejected": bool(errors),
        "error_count": len(errors),
        "errors": errors,
    }


def require_valid(project: Any) -> dict[str, Any]:
    report = validate_project(project)
    if not report["valid"]:
        raise ProjectValidationError(report["errors"])
    return report
