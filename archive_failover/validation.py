from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .capacity import normalize_capacity, validate_monitoring
from .common import (
    DEFAULT_CAPACITY_PATH,
    DEFAULT_POLICY_PATH,
    FLOAT_EPS,
    is_number,
    load_json,
    parse_timestamp,
    resolve_input_path,
)

REQUIRED_EVENT_FIELDS = ("region_id", "fault_started_at", "inbound_query_qps", "index_entries")
REQUIRED_CATEGORY_CODES = ("title_search", "document_number_exact")


def load_bundle(
    scenario_path: str | Path,
    capacity_path: str | Path | None = None,
    policy_path: str | Path | None = None,
) -> dict[str, Any]:
    scenario_file = Path(scenario_path).resolve()
    scenario = load_json(scenario_file)
    base_dir = scenario_file.parent

    capacity_file = (
        Path(capacity_path).resolve()
        if capacity_path
        else resolve_input_path(base_dir, scenario.get("capacity_file"), DEFAULT_CAPACITY_PATH)
    )
    policy_file = (
        Path(policy_path).resolve()
        if policy_path
        else resolve_input_path(base_dir, scenario.get("policy_file"), DEFAULT_POLICY_PATH)
    )

    capacity_document = load_json(capacity_file)
    policy_document = load_json(policy_file)
    capacity = normalize_capacity(capacity_document)

    if not isinstance(policy_document.get("safe_load_ratio"), (int, float)) or isinstance(
        policy_document.get("safe_load_ratio"), bool
    ):
        raise ValueError("策略文件缺少数字类型 safe_load_ratio")

    return {
        "scenario_path": scenario_file,
        "scenario": scenario,
        "capacity_path": capacity_file,
        "policy_path": policy_file,
        "capacity_document": capacity_document,
        "policy_document": policy_document,
        "capacity": capacity,
    }


def validate_event(bundle: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str], list[str]]:
    scenario = bundle["scenario"]
    capacity = bundle["capacity"]
    errors: list[str] = []
    warnings: list[str] = []
    event = scenario.get("event")

    if not isinstance(event, dict):
        return None, ["情境文件缺少 event 对象"], warnings

    normalized_event = copy.deepcopy(event)

    for field_name in REQUIRED_EVENT_FIELDS:
        value = event.get(field_name)
        if value is None or (isinstance(value, str) and not value.strip()):
            errors.append(f"缺少必填事件字段 event.{field_name}")

    fault_at = None
    alert_at = None
    evaluation_at = None

    if isinstance(event.get("fault_started_at"), str):
        try:
            fault_at = parse_timestamp(event["fault_started_at"], "event.fault_started_at")
            normalized_event["fault_started_at_dt"] = fault_at.isoformat()
        except Exception as exc:  # noqa: BLE001 - need collect all validation reasons
            errors.append(str(exc))
    elif "fault_started_at" in event:
        errors.append("event.fault_started_at 必须是 ISO 时间字符串")

    if isinstance(event.get("alert_raised_at"), str):
        try:
            alert_at = parse_timestamp(event["alert_raised_at"], "event.alert_raised_at")
            normalized_event["alert_raised_at_dt"] = alert_at.isoformat()
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))

    if isinstance(event.get("evaluation_at"), str):
        try:
            evaluation_at = parse_timestamp(event["evaluation_at"], "event.evaluation_at")
            normalized_event["evaluation_at_dt"] = evaluation_at.isoformat()
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))

    if fault_at is not None and alert_at is not None and alert_at < fault_at:
        errors.append("时刻不单调：alert_raised_at 早于 fault_started_at")
    if fault_at is not None and evaluation_at is not None and evaluation_at < fault_at:
        errors.append("时刻不单调：evaluation_at 早于 fault_started_at")

    qps = event.get("inbound_query_qps")
    if "inbound_query_qps" in event:
        if not is_number(qps) or float(qps) < 0:
            errors.append("event.inbound_query_qps 必须是非负数字")
            qps = None
        else:
            normalized_event["inbound_query_qps"] = float(qps)
            qps = float(qps)

    entries = event.get("index_entries")
    if "index_entries" in event:
        if not is_number(entries) or float(entries) < 0:
            errors.append("event.index_entries 必须是非负数字")
        else:
            normalized_event["index_entries"] = float(entries)

    region_id = event.get("region_id")
    region = None
    if isinstance(region_id, str) and region_id.strip():
        region_id = region_id.strip()
        normalized_event["region_id"] = region_id
        region = capacity["regions_by_id"].get(region_id)
        if region is None:
            known = "、".join(capacity["region_order"])
            errors.append(f"事件区域 {region_id!r} 不在副本清单中；已知区域: {known}")

    if (
        region is not None
        and is_number(entries)
        and abs(float(entries) - float(region["index_entries"])) > FLOAT_EPS
    ):
        warnings.append(
            f"事件记录主区条目数 {float(entries):g} 与容量档案 "
            f"{region['index_entries']:g} 不一致，已保留两份口径"
        )

    peak = event.get("historical_peak_qps")
    if peak is None and region is not None:
        peak = region.get("historical_peak_qps")
    if qps is not None and is_number(peak):
        peak_value = float(peak)
        normalized_event["historical_peak_qps"] = peak_value
        if qps > peak_value + FLOAT_EPS:
            errors.append(
                f"主区 QPS {qps:g} 超过其历史峰值 {peak_value:g}，事件不可用"
            )
    elif qps is not None and peak is None:
        warnings.append("未提供主区历史峰值，无法执行 QPS 峰值上限校验")

    categories = event.get("request_categories")
    normalized_categories: list[dict[str, Any]] = []
    if not isinstance(categories, list) or not categories:
        errors.append("缺少 event.request_categories，无法按题名检索与文号精确检索拆分")
    else:
        seen_codes: set[str] = set()
        category_qps_sum = 0.0
        for index, category in enumerate(categories):
            if not isinstance(category, dict):
                errors.append(f"request_categories[{index}] 不是对象")
                continue
            code = category.get("code")
            name = category.get("name")
            category_qps = category.get("qps")
            normal_scan = category.get("normal_avg_scan_entries")
            read_only_scan = category.get("read_only_scan_entries")
            if not isinstance(code, str) or not code.strip():
                errors.append(f"request_categories[{index}] 缺少 code")
            elif code in seen_codes:
                errors.append(f"请求类别编码重复: {code}")
            else:
                seen_codes.add(code)
            if not isinstance(name, str) or not name.strip():
                errors.append(f"请求类别 {code or index} 缺少 name")
            if not is_number(category_qps) or float(category_qps) < 0:
                errors.append(f"请求类别 {code or index} 的 qps 必须是非负数字")
            else:
                category_qps = float(category_qps)
                category_qps_sum += category_qps
            for field_name, scan_value in (
                ("normal_avg_scan_entries", normal_scan),
                ("read_only_scan_entries", read_only_scan),
            ):
                if not is_number(scan_value) or float(scan_value) <= 0:
                    errors.append(
                        f"请求类别 {code or index} 的 {field_name} 必须是正数"
                    )
            if is_number(category_qps) and is_number(normal_scan) and is_number(read_only_scan):
                normalized_categories.append(
                    {
                        "code": code,
                        "name": name,
                        "qps": float(category_qps),
                        "normal_avg_scan_entries": float(normal_scan),
                        "read_only_scan_entries": float(read_only_scan),
                        "degradable": bool(category.get("degradable", True)),
                    }
                )

        missing_codes = [code for code in REQUIRED_CATEGORY_CODES if code not in seen_codes]
        if missing_codes:
            errors.append(f"请求类别缺少必需类型: {', '.join(missing_codes)}")
        if qps is not None and abs(category_qps_sum - qps) > max(FLOAT_EPS, qps * 1e-9):
            errors.append(
                f"两类请求 QPS 之和 {category_qps_sum:g} 与事件主区 QPS {qps:g} 不一致"
            )
        normalized_event["request_categories"] = normalized_categories

    monitoring = scenario.get("monitoring")
    try:
        validate_monitoring(monitoring, set(capacity["region_order"]))
    except Exception as exc:  # noqa: BLE001 - validation result must carry reason
        errors.append(str(exc))

    if evaluation_at is None and isinstance(monitoring, dict):
        try:
            evaluation_at = parse_timestamp(
                monitoring.get("current_observed_at"), "monitoring.current_observed_at"
            )
        except Exception:  # noqa: BLE001
            evaluation_at = None
    if evaluation_at is None and fault_at is not None:
        evaluation_at = fault_at
    normalized_event["_evaluation_at"] = evaluation_at.isoformat() if evaluation_at else None

    if errors:
        return None, errors, warnings
    return normalized_event, [], warnings


def effective_policy(policy_document: dict[str, Any], safe_water_override: float | None = None) -> dict[str, Any]:
    policy = copy.deepcopy(policy_document)
    if safe_water_override is not None:
        if not is_number(safe_water_override):
            raise ValueError("临时安全水位必须是数字")
        value = float(safe_water_override)
        if not 0 < value <= 2:
            raise ValueError("临时安全水位必须位于 (0, 2] 之间")
        policy["safe_load_ratio"] = value
        policy["_safe_water_override"] = {
            "requested_value": value,
            "source": "command_line_or_interactive_override",
            "base_safe_load_ratio": float(policy_document["safe_load_ratio"]),
        }
    return policy
