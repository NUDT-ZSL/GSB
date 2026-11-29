"""Validation, history aggregation, fitting and forecast primitives."""

from __future__ import annotations

import copy
import math
from collections import defaultdict
from typing import Any, Iterable


DEFAULT_SLOT_MINUTES = 180

CAPACITY_KEY_BY_KIND = {
    "lab_room": "seats",
    "compute_node": "compute_gpu_hours_per_bin",
    "storage_volume": "storage_gb_per_bin",
}

CAPACITY_KIND_LABELS = {
    "lab_room": "实验机房",
    "compute_node": "共享算力节点",
    "storage_volume": "共享实验存储卷",
}

EXPANSION_KIND_LABELS = {
    "lab_room": "座位",
    "compute_node": "GPU 小时/桶",
    "storage_volume": "GB/桶",
}


def rnd(value: float, digits: int = 6) -> float:
    """Round output numbers without exposing floating-point noise."""

    rounded = round(float(value), digits)
    return 0.0 if rounded == -0.0 else rounded


def issue(
    code: str,
    severity: str,
    message: str,
    source: str,
    path: str,
    locator: dict[str, Any],
    impact: str,
    recoverable: bool = True,
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "message": message,
        "source": source,
        "path": path,
        "locator": locator,
        "impact": impact,
        "recoverable": recoverable,
    }


def teaching_timeline(ledger: dict[str, Any]) -> tuple[list[int], list[dict[str, Any]]]:
    weeks = ledger.get("teaching_weeks", {})
    week_min = int(weeks.get("min", 1))
    week_max = int(weeks.get("max", 16))
    if week_max < week_min:
        week_min, week_max = week_max, week_min
    slots = list(ledger.get("daily_slots") or [])
    if not slots:
        slots = [
            {"id": "AM", "name": "上午", "minutes": DEFAULT_SLOT_MINUTES},
            {"id": "PM", "name": "下午", "minutes": DEFAULT_SLOT_MINUTES},
            {"id": "EVE", "name": "晚间", "minutes": DEFAULT_SLOT_MINUTES},
        ]
    return list(range(week_min, week_max + 1)), slots


def slot_lookup(ledger: dict[str, Any]) -> dict[str, dict[str, Any]]:
    _, slots = teaching_timeline(ledger)
    return {str(slot.get("id")): slot for slot in slots}


def flat_slot_index(
    week: int,
    slot_id: str,
    ledger: dict[str, Any],
) -> int:
    weeks, slots = teaching_timeline(ledger)
    slot_ids = [str(slot["id"]) for slot in slots]
    if week not in weeks:
        raise KeyError(f"teaching week {week}")
    if slot_id not in slot_ids:
        raise KeyError(f"daily slot {slot_id}")
    return weeks.index(week) * len(slot_ids) + slot_ids.index(slot_id)


def slot_from_flat_index(
    index: int,
    ledger: dict[str, Any],
) -> tuple[int, str]:
    weeks, slots = teaching_timeline(ledger)
    slot_ids = [str(slot["id"]) for slot in slots]
    week_index, slot_index = divmod(index, len(slot_ids))
    return weeks[week_index], slot_ids[slot_index]


def allocate_batch_duration(
    week: int,
    slot_id: str,
    duration_minutes: float,
    ledger: dict[str, Any],
) -> tuple[list[dict[str, Any]], float]:
    """Allocate a batch to full buckets by elapsed minutes.

    No sampling is used.  A 45-minute batch in a 180-minute bucket receives
    one quarter of the bucket's consumption; a batch crossing a bucket
    boundary is split in proportion to its overlap with each bucket.  If the
    tail extends past the configured teaching horizon, only the in-horizon
    fraction is allocated and the tail minutes are returned separately.
    """

    weeks, slots = teaching_timeline(ledger)
    slot_minutes = {
        str(slot["id"]): float(slot.get("minutes", DEFAULT_SLOT_MINUTES))
        for slot in slots
    }
    start = flat_slot_index(week, slot_id, ledger)
    remaining = float(duration_minutes)
    if remaining <= 0:
        remaining = slot_minutes.get(slot_id, DEFAULT_SLOT_MINUTES)
    allocations: list[dict[str, Any]] = []
    cursor = start
    total = remaining
    while remaining > 1e-9 and cursor < len(weeks) * len(slots):
        current_week, current_slot = slot_from_flat_index(cursor, ledger)
        bucket_minutes = slot_minutes.get(current_slot, DEFAULT_SLOT_MINUTES)
        consumed = min(remaining, bucket_minutes)
        share = consumed / bucket_minutes if bucket_minutes else 0.0
        allocations.append(
            {
                "week": current_week,
                "slot": current_slot,
                "share": share,
                "minutes": consumed,
            }
        )
        remaining -= consumed
        cursor += 1
    overflow = max(0.0, remaining)
    if total and overflow:
        # Keep consumed shares meaningful and expose the clipped fraction.
        for item in allocations:
            item["share_of_requested_duration"] = item["share"]
    return allocations, overflow


def matching_band(
    batch_size: int | float,
    bands: Iterable[dict[str, Any]],
) -> dict[str, Any] | None:
    size = float(batch_size)
    for band in bands:
        low = float(band.get("min", 0))
        high = float(band.get("max", math.inf))
        if low <= size <= high:
            return dict(band)
    return None


def linear_fit(xs: list[float], ys: list[float]) -> dict[str, Any]:
    n = len(xs)
    if n != len(ys) or n == 0:
        return {
            "intercept": 0.0,
            "slope_per_student": 0.0,
            "r2": None,
            "sample_count": n,
            "method": "no_data",
        }
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if n < 2 or sxx <= 1e-12:
        ratio = mean_y / mean_x if mean_x else 0.0
        return {
            "intercept": 0.0,
            "slope_per_student": rnd(max(0.0, ratio)),
            "r2": None,
            "sample_count": n,
            "method": "mean_ratio_insufficient_variance",
        }
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 1.0
    # A negative slope caused by noise is not physically meaningful for these
    # nonnegative demand models.  Fall back to a throughput ratio.
    if slope < 0:
        ratio = mean_y / mean_x if mean_x else 0.0
        return {
            "intercept": 0.0,
            "slope_per_student": rnd(max(0.0, ratio)),
            "r2": None,
            "sample_count": n,
            "method": "mean_ratio_negative_slope_guard",
        }
    return {
        "intercept": rnd(intercept),
        "slope_per_student": rnd(slope),
        "r2": rnd(max(0.0, min(1.0, r2))),
        "sample_count": n,
        "method": "ordinary_least_squares_no_intercept_guard",
    }


def _first_number(*values: Any) -> float | None:
    for value in values:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def _capacity_value(resource: dict[str, Any]) -> float | None:
    kind = resource.get("kind")
    key = CAPACITY_KEY_BY_KIND.get(kind)
    spec = resource.get("spec") or {}
    if key:
        value = _first_number(spec.get(key))
        if value is not None:
            return value
    aliases = {
        "lab_room": ("seats", "capacity", "seat_count"),
        "compute_node": (
            "compute_gpu_hours_per_bin",
            "gpu_hours_per_bin",
            "compute_gpu_hours",
            "capacity",
        ),
        "storage_volume": (
            "storage_gb_per_bin",
            "storage_gb",
            "capacity_gb",
            "capacity",
        ),
    }
    if kind in aliases:
        return _first_number(*(spec.get(field) for field in aliases[kind]))
    return None


def _expansion_value(resource: dict[str, Any]) -> float | None:
    kind = resource.get("kind")
    key = CAPACITY_KEY_BY_KIND.get(kind)
    expansion = resource.get("expansion_limit")
    if not isinstance(expansion, dict):
        return None
    if key:
        value = _first_number(expansion.get(key))
        if value is not None:
            return value
    aliases = {
        "lab_room": ("seats", "capacity", "seat_count"),
        "compute_node": (
            "compute_gpu_hours_per_bin",
            "gpu_hours_per_bin",
            "compute_gpu_hours",
            "capacity",
        ),
        "storage_volume": (
            "storage_gb_per_bin",
            "storage_gb",
            "capacity_gb",
            "capacity",
        ),
    }
    if kind in aliases:
        return _first_number(*(expansion.get(field) for field in aliases[kind]))
    return None


def validate_ledger(ledger: dict[str, Any]) -> dict[str, Any]:
    """Normalize the three facility kinds and report recoverable ledger faults."""

    issues: list[dict[str, Any]] = []
    raw_resources = ledger.get("resources")
    if not isinstance(raw_resources, list):
        issues.append(
            issue(
                "LEDGER_RESOURCES_INVALID",
                "error",
                "resources 必须是数组",
                "ledger",
                "resources",
                {},
                "无法构建资源清单",
                recoverable=False,
            )
        )
        raw_resources = []

    entries_by_id: dict[str, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for index, raw in enumerate(raw_resources):
        if not isinstance(raw, dict) or not raw.get("id"):
            issues.append(
                issue(
                    "RESOURCE_REQUIRED_FIELD_MISSING",
                    "error",
                    "资源条目缺少 id 或不是对象",
                    "ledger",
                    f"resources[{index}]",
                    {"entry_index": index},
                    "该条目被跳过，其他资源继续评估",
                )
            )
            continue
        entries_by_id[str(raw["id"])].append((index, raw))

    conflict_fields_by_id: dict[str, set[str]] = defaultdict(set)
    expansion_conflict_fields_by_id: dict[str, set[str]] = defaultdict(set)
    for resource_id, entries in entries_by_id.items():
        if len(entries) > 1:
            first_index, first_entry = entries[0]
            first_spec = first_entry.get("spec") or {}
            first_kind = first_entry.get("kind")
            for duplicate_index, duplicate_entry in entries[1:]:
                issues.append(
                    issue(
                        "DUPLICATE_RESOURCE_ID",
                        "warning",
                        f"资源 {resource_id} 存在重复台账条目",
                        "ledger",
                        f"resources[{duplicate_index}].id",
                        {
                            "resource_id": resource_id,
                            "entry_index": duplicate_index,
                            "first_entry_index": first_index,
                        },
                        "采用首次声明；重复条目保留审计定位",
                    )
                )
                if duplicate_entry.get("kind") != first_kind:
                    issues.append(
                        issue(
                            "RESOURCE_KIND_CONFLICT",
                            "error",
                            f"资源 {resource_id} 的 kind 与首次声明冲突",
                            "ledger",
                            f"resources[{duplicate_index}].kind",
                            {
                                "resource_id": resource_id,
                                "entry_index": duplicate_index,
                                "first_value": first_kind,
                                "conflicting_value": duplicate_entry.get("kind"),
                            },
                            "采用首次声明的 kind；条目标记为 provisional",
                        )
                    )
                duplicate_spec = duplicate_entry.get("spec") or {}
                if isinstance(first_spec, dict) and isinstance(duplicate_spec, dict):
                    all_fields = set(first_spec) | set(duplicate_spec)
                    for field in sorted(all_fields):
                        if field not in first_spec or field not in duplicate_spec:
                            continue
                        if first_spec.get(field) != duplicate_spec.get(field):
                            conflict_fields_by_id[resource_id].add(field)
                            issues.append(
                                issue(
                                    "SPEC_FIELD_CONFLICT",
                                    "error",
                                    f"资源 {resource_id} 字段 {field} 在重复台账中取值冲突",
                                    "ledger",
                                    f"resources[{duplicate_index}].spec.{field}",
                                    {
                                        "resource_id": resource_id,
                                        "entry_index": duplicate_index,
                                        "first_entry_index": first_index,
                                        "field": field,
                                        "first_value": first_spec.get(field),
                                        "conflicting_value": duplicate_spec.get(field),
                                    },
                                    "采用首次声明值；冲突资源标记为 provisional",
                                )
                            )
                first_expansion = first_entry.get("expansion_limit") or {}
                duplicate_expansion = duplicate_entry.get("expansion_limit") or {}
                if isinstance(first_expansion, dict) and isinstance(
                    duplicate_expansion, dict
                ):
                    for field in sorted(
                        set(first_expansion) & set(duplicate_expansion)
                    ):
                        if first_expansion.get(field) != duplicate_expansion.get(
                            field
                        ):
                            expansion_conflict_fields_by_id[resource_id].add(field)
                            issues.append(
                                issue(
                                    "EXPANSION_LIMIT_FIELD_CONFLICT",
                                    "error",
                                    (
                                        f"资源 {resource_id} 扩容字段 {field} "
                                        "在重复台账中取值冲突"
                                    ),
                                    "ledger",
                                    (
                                        f"resources[{duplicate_index}]."
                                        f"expansion_limit.{field}"
                                    ),
                                    {
                                        "resource_id": resource_id,
                                        "entry_index": duplicate_index,
                                        "first_entry_index": first_index,
                                        "field": field,
                                        "first_value": first_expansion.get(field),
                                        "conflicting_value": duplicate_expansion.get(
                                            field
                                        ),
                                    },
                                    "采用首次声明扩容上限；资源标记为 provisional",
                                )
                            )

    inventory: list[dict[str, Any]] = []
    resource_by_id: dict[str, dict[str, Any]] = {}
    for resource_id in sorted(entries_by_id):
        first_index, raw = entries_by_id[resource_id][0]
        kind = str(raw.get("kind", ""))
        parent_id = raw.get("parent_id")
        parent_exists = (
            parent_id is None
            or not parent_id
            or str(parent_id) in entries_by_id
        )
        expansion_missing = "expansion_limit" not in raw or raw.get(
            "expansion_limit"
        ) is None
        spec_capacity = _capacity_value(raw)
        expansion = _expansion_value(raw)
        if expansion_missing:
            issues.append(
                issue(
                    "EXPANSION_LIMIT_MISSING",
                    "error",
                    f"资源 {resource_id} 缺少 expansion_limit，按不可扩容处理",
                    "ledger",
                    f"resources[{first_index}].expansion_limit",
                    {"resource_id": resource_id, "entry_index": first_index},
                    "规格上限仍可参与评估；扩容上限按 0 处理",
                )
            )
        if not parent_exists:
            issues.append(
                issue(
                    "DANGLING_PARENT_REFERENCE",
                    "error",
                    f"资源 {resource_id} 的 parent_id={parent_id} 不存在",
                    "ledger",
                    f"resources[{first_index}].parent_id",
                    {
                        "resource_id": resource_id,
                        "entry_index": first_index,
                        "parent_id": parent_id,
                    },
                    "资源本身仍可用于容量评估，父级归属不可追溯",
                )
            )
        if kind in CAPACITY_KIND_LABELS and spec_capacity is None:
            issues.append(
                issue(
                    "RESOURCE_SPEC_MISSING",
                    "error",
                    f"资源 {resource_id} 缺少可识别的容量规格字段",
                    "ledger",
                    f"resources[{first_index}].spec",
                    {"resource_id": resource_id, "entry_index": first_index},
                    "该资源从可计算容量清单中剔除",
                )
            )

        conflict_fields = sorted(conflict_fields_by_id.get(resource_id, set()))
        expansion_conflict_fields = sorted(
            expansion_conflict_fields_by_id.get(resource_id, set())
        )
        if kind in CAPACITY_KIND_LABELS and spec_capacity is not None:
            status = (
                "provisional"
                if conflict_fields or expansion_conflict_fields
                else "usable"
            )
            if not parent_exists:
                status = "provisional"
            valid_capacity = True
        elif kind in CAPACITY_KIND_LABELS:
            status = "invalid"
            valid_capacity = False
        else:
            status = "supporting"
            valid_capacity = False

        capacity_key = CAPACITY_KEY_BY_KIND.get(kind)
        normalized = {
            "resource_id": resource_id,
            "kind": kind,
            "kind_label": CAPACITY_KIND_LABELS.get(kind, "支撑对象"),
            "name": raw.get("name", resource_id),
            "parent_id": parent_id,
            "parent_exists": parent_exists,
            "entry_index": first_index,
            "spec": copy.deepcopy(raw.get("spec") or {}),
            "expansion_limit": copy.deepcopy(raw.get("expansion_limit")),
            "capacity_key": capacity_key,
            "spec_capacity": rnd(spec_capacity) if spec_capacity is not None else None,
            "expansion_capacity": (
                rnd(max(0.0, expansion)) if expansion is not None else 0.0
            ),
            "hard_capacity": (
                rnd(max(0.0, spec_capacity) + max(0.0, expansion or 0.0))
                if spec_capacity is not None
                else None
            ),
            "expansion_limit_missing": expansion_missing,
            "spec_conflict_fields": conflict_fields,
            "expansion_conflict_fields": expansion_conflict_fields,
            "status": status,
            "valid_for_capacity": valid_capacity,
        }
        inventory.append(normalized)
        if valid_capacity:
            resource_by_id[resource_id] = normalized

    experiment_types: list[dict[str, Any]] = []
    type_by_id: dict[str, dict[str, Any]] = {}
    raw_types = ledger.get("experiment_types") or []
    if not isinstance(raw_types, list):
        issues.append(
            issue(
                "EXPERIMENT_TYPES_INVALID",
                "error",
                "experiment_types 必须是数组",
                "ledger",
                "experiment_types",
                {},
                "无法建立实验类型映射",
                recoverable=False,
            )
        )
        raw_types = []
    for index, raw in enumerate(raw_types):
        if not isinstance(raw, dict) or not raw.get("id"):
            issues.append(
                issue(
                    "EXPERIMENT_TYPE_REQUIRED_FIELD_MISSING",
                    "error",
                    "实验类型条目缺少 id",
                    "ledger",
                    f"experiment_types[{index}]",
                    {"entry_index": index},
                    "该实验类型被跳过",
                )
            )
            continue
        type_id = str(raw["id"])
        if type_id in type_by_id:
            issues.append(
                issue(
                    "DUPLICATE_EXPERIMENT_TYPE",
                    "error",
                    f"实验类型 {type_id} 重复",
                    "ledger",
                    f"experiment_types[{index}].id",
                    {"type_id": type_id, "entry_index": index},
                    "采用首次声明",
                )
            )
            continue
        route = raw.get("route") or {}
        if not isinstance(route, dict):
            route = {}
        route_problems: list[str] = []
        for key in ("compute_node_id", "storage_volume_id"):
            target = route.get(key)
            if not target or str(target) not in resource_by_id:
                route_problems.append(key)
        for key in route_problems:
            issues.append(
                issue(
                    "EXPERIMENT_ROUTE_RESOURCE_NOT_FOUND",
                    "error",
                    f"实验类型 {type_id} 的 {key} 未指向有效容量资源",
                    "ledger",
                    f"experiment_types[{index}].route.{key}",
                    {
                        "type_id": type_id,
                        "entry_index": index,
                        "route_field": key,
                        "resource_id": route.get(key),
                    },
                    "引用该类型的课程批次将跳过；其他类型继续评估",
                )
            )
        normalized_type = {
            "type_id": type_id,
            "name": raw.get("name", type_id),
            "route": copy.deepcopy(route),
            "batch_size_range": list(raw.get("batch_size_range") or [1, 999]),
            "input_ratio": _first_number(raw.get("input_ratio")),
            "base_storage_gb": _first_number(raw.get("base_storage_gb")),
            "storage_gb_per_student": _first_number(
                raw.get("storage_gb_per_student")
            ),
            "base_compute_gpu_hours": _first_number(
                raw.get("base_compute_gpu_hours")
            ),
            "compute_gpu_hours_per_student": _first_number(
                raw.get("compute_gpu_hours_per_student")
            ),
            "route_valid": not route_problems,
            "issues": [f"ROUTE_{field.upper()}_MISSING" for field in route_problems],
        }
        experiment_types.append(normalized_type)
        type_by_id[type_id] = normalized_type

    weeks, slots = teaching_timeline(ledger)
    bands = sorted(
        [
            copy.deepcopy(band)
            for band in (ledger.get("batch_size_bands") or [])
            if isinstance(band, dict) and band.get("id")
        ],
        key=lambda band: (
            float(band.get("min", 0)),
            float(band.get("max", math.inf)),
        ),
    )
    if not bands:
        bands = [
            {"id": "all", "name": "全部规模", "min": 1, "max": 10**9},
        ]

    return {
        "schema_version": 1,
        "inventory": inventory,
        "resource_by_id": resource_by_id,
        "capacity_resources": [
            item for item in inventory if item["valid_for_capacity"]
        ],
        "experiment_types": experiment_types,
        "type_by_id": type_by_id,
        "batch_size_bands": bands,
        "teaching_weeks": {"min": weeks[0], "max": weeks[-1]},
        "daily_slots": copy.deepcopy(slots),
        "issues": issues,
    }


def _validate_batch_common(
    batch: Any,
    source: str,
    path: str,
    ledger_info: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    if not isinstance(batch, dict):
        return None, [
            issue(
                "BATCH_NOT_OBJECT",
                "error",
                "批次不是对象",
                source,
                path,
                {},
                "该批次被跳过",
            )
        ]
    type_id = batch.get("type_id")
    if not type_id or str(type_id) not in ledger_info["type_by_id"]:
        issues.append(
            issue(
                "BATCH_UNKNOWN_EXPERIMENT_TYPE",
                "error",
                f"批次引用了不存在的实验类型 {type_id}",
                source,
                f"{path}.type_id",
                {"batch_id": batch.get("batch_id") or batch.get("plan_id"), "type_id": type_id},
                "该批次被跳过；其他合法批次继续评估",
            )
        )
        return None, issues
    normalized_type = ledger_info["type_by_id"][str(type_id)]
    if not normalized_type.get("route_valid"):
        issues.append(
            issue(
                "BATCH_ROUTE_RESOURCE_NOT_FOUND",
                "error",
                f"批次所属实验类型 {type_id} 的路由资源不完整",
                source,
                f"{path}.type_id",
                {"batch_id": batch.get("batch_id") or batch.get("plan_id"), "type_id": type_id},
                "该批次被跳过；其他合法批次继续评估",
            )
        )
        return None, issues
    week = _first_number(batch.get("week"))
    if week is None or int(week) != week:
        issues.append(
            issue(
                "BATCH_WEEK_INVALID",
                "error",
                "教学周缺失或不是整数",
                source,
                f"{path}.week",
                {"batch_id": batch.get("batch_id") or batch.get("plan_id")},
                "该批次被跳过",
            )
        )
        return None, issues
    week_int = int(week)
    teaching_min = ledger_info["teaching_weeks"]["min"]
    teaching_max = ledger_info["teaching_weeks"]["max"]
    if week_int < teaching_min or week_int > teaching_max:
        issues.append(
            issue(
                "BATCH_WEEK_OUT_OF_RANGE",
                "error",
                f"教学周 {week_int} 不在 {teaching_min}..{teaching_max} 内",
                source,
                f"{path}.week",
                {"batch_id": batch.get("batch_id") or batch.get("plan_id"), "week": week_int},
                "该批次被跳过；其他合法分桶继续评估",
            )
        )
        return None, issues
    slot_id = str(batch.get("slot") or "")
    slot_ids = {str(slot["id"]) for slot in ledger_info["daily_slots"]}
    if slot_id not in slot_ids:
        issues.append(
            issue(
                "BATCH_SLOT_INVALID",
                "error",
                f"每日时段 {slot_id!r} 不存在",
                source,
                f"{path}.slot",
                {"batch_id": batch.get("batch_id") or batch.get("plan_id"), "slot": slot_id},
                "该批次被跳过",
            )
        )
        return None, issues
    batch_size = _first_number(batch.get("batch_size"))
    if batch_size is None or batch_size <= 0:
        issues.append(
            issue(
                "BATCH_SIZE_INVALID",
                "error",
                "批次规模缺失或不为正数",
                source,
                f"{path}.batch_size",
                {"batch_id": batch.get("batch_id") or batch.get("plan_id")},
                "该批次被跳过",
            )
        )
        return None, issues
    duration = _first_number(batch.get("duration_minutes"))
    if duration is None:
        duration = float(
            slot_lookup_from_info(ledger_info).get(slot_id, {}).get(
                "minutes", DEFAULT_SLOT_MINUTES
            )
        )
    return {
        "batch": batch,
        "type_id": str(type_id),
        "type": normalized_type,
        "week": week_int,
        "slot": slot_id,
        "batch_size": int(batch_size) if batch_size == int(batch_size) else batch_size,
        "duration_minutes": duration,
    }, issues


def slot_lookup_from_info(
    ledger_info: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    return {
        str(slot["id"]): slot for slot in ledger_info.get("daily_slots", [])
    }


def aggregate_history(
    history: dict[str, Any],
    ledger_info: dict[str, Any],
) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    raw_batches = history.get("batches")
    if not isinstance(raw_batches, list):
        issues.append(
            issue(
                "HISTORY_BATCHES_INVALID",
                "error",
                "history.batches 必须是数组",
                "history",
                "batches",
                {},
                "无法聚合历史序列",
                recoverable=False,
            )
        )
        raw_batches = []

    accumulator: dict[tuple[int, str, str, str], dict[str, Any]] = {}
    bin_accumulator: dict[tuple[int, str], dict[str, Any]] = {}
    valid_rows: list[dict[str, Any]] = []

    for index, raw in enumerate(raw_batches):
        path = f"batches[{index}]"
        common, common_issues = _validate_batch_common(
            raw, "history", path, ledger_info
        )
        issues.extend(common_issues)
        if common is None:
            continue
        input_gb = _first_number(raw.get("input_gb"))
        output_gb = _first_number(raw.get("output_gb"))
        storage_override = _first_number(raw.get("storage_gb"))
        compute = _first_number(raw.get("compute_gpu_hours"))
        if input_gb is None or output_gb is None:
            if storage_override is None:
                issues.append(
                    issue(
                        "HISTORY_MEASUREMENT_MISSING",
                        "error",
                        "历史批次缺少 input_gb/output_gb（或 storage_gb）",
                        "history",
                        f"{path}.input_gb",
                        {"batch_id": raw.get("batch_id"), "entry_index": index},
                        "该批次被跳过",
                    )
                )
                continue
            input_gb = storage_override * (
                common["type"].get("input_ratio") or 0.5
            )
            output_gb = storage_override - input_gb
        if compute is None:
            issues.append(
                issue(
                    "HISTORY_MEASUREMENT_MISSING",
                    "error",
                    "历史批次缺少 compute_gpu_hours",
                    "history",
                    f"{path}.compute_gpu_hours",
                    {"batch_id": raw.get("batch_id"), "entry_index": index},
                    "该批次被跳过",
                )
            )
            continue
        if input_gb < 0 or output_gb < 0 or compute < 0:
            issues.append(
                issue(
                    "HISTORY_NEGATIVE_MEASUREMENT",
                    "error",
                    "历史批次数据量或算力占用为负数",
                    "history",
                    path,
                    {"batch_id": raw.get("batch_id"), "entry_index": index},
                    "该批次被跳过",
                )
            )
            continue
        storage = input_gb + output_gb
        allocations, overflow = allocate_batch_duration(
            common["week"],
            common["slot"],
            common["duration_minutes"],
            {
                "teaching_weeks": ledger_info["teaching_weeks"],
                "daily_slots": ledger_info["daily_slots"],
            },
        )
        if overflow:
            issues.append(
                issue(
                    "HISTORY_DURATION_OUT_OF_HORIZON",
                    "warning",
                    f"历史批次有 {rnd(overflow)} 分钟超出教学周期，仅聚合周期内部分",
                    "history",
                    f"{path}.duration_minutes",
                    {"batch_id": raw.get("batch_id"), "overflow_minutes": rnd(overflow)},
                    "周期内按分钟分摊；超出部分不参与拟合和分桶",
                )
            )
        band = matching_band(common["batch_size"], ledger_info["batch_size_bands"])
        band_id = str(band["id"]) if band else "unbanded"
        row = {
            **common,
            "input_gb": input_gb,
            "output_gb": output_gb,
            "storage_gb": storage,
            "compute_gpu_hours": compute,
            "band_id": band_id,
            "allocations": allocations,
        }
        valid_rows.append(row)

        for allocation in allocations:
            share = float(allocation["share"])
            key = (
                int(allocation["week"]),
                str(allocation["slot"]),
                common["type_id"],
                band_id,
            )
            state = accumulator.setdefault(
                key,
                {
                    "week": key[0],
                    "slot": key[1],
                    "type_id": key[2],
                    "type_name": common["type"].get("name", key[2]),
                    "band_id": key[3],
                    "band_name": band.get("name", key[3]) if band else "未分档",
                    "source_batch_ids": set(),
                    "allocated_batch_equivalents": 0.0,
                    "students_equivalent": 0.0,
                    "input_gb": 0.0,
                    "output_gb": 0.0,
                    "storage_gb": 0.0,
                    "compute_gpu_hours": 0.0,
                    "bin_observation_count": 0,
                    "partial_allocation_count": 0,
                },
            )
            state["source_batch_ids"].add(str(raw.get("batch_id", index)))
            state["allocated_batch_equivalents"] += share
            state["students_equivalent"] += common["batch_size"] * share
            state["input_gb"] += input_gb * share
            state["output_gb"] += output_gb * share
            state["storage_gb"] += storage * share
            state["compute_gpu_hours"] += compute * share
            state["bin_observation_count"] += 1
            if share < 0.999999:
                state["partial_allocation_count"] += 1

            bkey = (int(allocation["week"]), str(allocation["slot"]))
            bin_state = bin_accumulator.setdefault(
                bkey,
                {
                    "week": bkey[0],
                    "slot": bkey[1],
                    "source_batch_count": 0,
                    "allocated_batch_equivalents": 0.0,
                    "input_gb": 0.0,
                    "output_gb": 0.0,
                    "storage_gb": 0.0,
                    "compute_gpu_hours": 0.0,
                    "by_type": defaultdict(
                        lambda: {
                            "storage_gb": 0.0,
                            "compute_gpu_hours": 0.0,
                            "allocated_batch_equivalents": 0.0,
                        }
                    ),
                },
            )
            bin_state["source_batch_count"] += 1
            bin_state["allocated_batch_equivalents"] += share
            bin_state["input_gb"] += input_gb * share
            bin_state["output_gb"] += output_gb * share
            bin_state["storage_gb"] += storage * share
            bin_state["compute_gpu_hours"] += compute * share
            type_bin = bin_state["by_type"][common["type_id"]]
            type_bin["storage_gb"] += storage * share
            type_bin["compute_gpu_hours"] += compute * share
            type_bin["allocated_batch_equivalents"] += share

    stats: list[dict[str, Any]] = []
    for key in sorted(accumulator):
        state = accumulator[key]
        source_count = len(state["source_batch_ids"])
        allocated_equiv = state["allocated_batch_equivalents"]
        students_equiv = state["students_equivalent"]
        per_batch = {
            "input_gb": state["input_gb"] / allocated_equiv if allocated_equiv else None,
            "output_gb": state["output_gb"] / allocated_equiv if allocated_equiv else None,
            "storage_gb": state["storage_gb"] / allocated_equiv if allocated_equiv else None,
            "compute_gpu_hours": (
                state["compute_gpu_hours"] / allocated_equiv
                if allocated_equiv
                else None
            ),
        }
        per_student = {
            "input_gb": state["input_gb"] / students_equiv if students_equiv else None,
            "output_gb": state["output_gb"] / students_equiv if students_equiv else None,
            "storage_gb": (
                state["storage_gb"] / students_equiv if students_equiv else None
            ),
            "compute_gpu_hours": (
                state["compute_gpu_hours"] / students_equiv
                if students_equiv
                else None
            ),
        }
        stats.append(
            {
                "week": state["week"],
                "slot": state["slot"],
                "type_id": state["type_id"],
                "type_name": state["type_name"],
                "size_band": state["band_id"],
                "size_band_name": state["band_name"],
                "measurement": "allocated_to_bucket_by_minute_overlap",
                "source_batch_count": source_count,
                "allocated_batch_equivalents": rnd(allocated_equiv),
                "students_equivalent": rnd(students_equiv),
                "input_gb_total": rnd(state["input_gb"]),
                "output_gb_total": rnd(state["output_gb"]),
                "storage_gb_total": rnd(state["storage_gb"]),
                "compute_gpu_hours_total": rnd(state["compute_gpu_hours"]),
                "bin_observation_count": state["bin_observation_count"],
                "partial_allocation_count": state["partial_allocation_count"],
                "per_allocated_batch": {
                    key: rnd(value) if value is not None else None
                    for key, value in per_batch.items()
                },
                "per_student": {
                    key: rnd(value) if value is not None else None
                    for key, value in per_student.items()
                },
            }
        )

    bins: list[dict[str, Any]] = []
    for key in sorted(bin_accumulator):
        state = bin_accumulator[key]
        bins.append(
            {
                "week": state["week"],
                "slot": state["slot"],
                "source_batch_count": state["source_batch_count"],
                "allocated_batch_equivalents": rnd(
                    state["allocated_batch_equivalents"]
                ),
                "input_gb_total": rnd(state["input_gb"]),
                "output_gb_total": rnd(state["output_gb"]),
                "storage_gb_total": rnd(state["storage_gb"]),
                "compute_gpu_hours_total": rnd(state["compute_gpu_hours"]),
                "by_type": {
                    type_id: {
                        "storage_gb": rnd(values["storage_gb"]),
                        "compute_gpu_hours": rnd(values["compute_gpu_hours"]),
                        "allocated_batch_equivalents": rnd(
                            values["allocated_batch_equivalents"]
                        ),
                    }
                    for type_id, values in sorted(state["by_type"].items())
                },
            }
        )

    summary_accumulator: dict[tuple[str, str], dict[str, Any]] = {}
    for key, state in accumulator.items():
        summary_key = (state["type_id"], state["band_id"])
        summary_state = summary_accumulator.setdefault(
            summary_key,
            {
                "type_id": state["type_id"],
                "type_name": state["type_name"],
                "size_band": state["band_id"],
                "size_band_name": state["band_name"],
                "source_batch_ids": set(),
                "bin_keys": set(),
                "allocated_batch_equivalents": 0.0,
                "students_equivalent": 0.0,
                "input_gb": 0.0,
                "output_gb": 0.0,
                "storage_gb": 0.0,
                "compute_gpu_hours": 0.0,
                "partial_allocation_count": 0,
            },
        )
        summary_state["source_batch_ids"] |= state["source_batch_ids"]
        summary_state["bin_keys"].add((state["week"], state["slot"]))
        summary_state["allocated_batch_equivalents"] += state[
            "allocated_batch_equivalents"
        ]
        summary_state["students_equivalent"] += state["students_equivalent"]
        summary_state["input_gb"] += state["input_gb"]
        summary_state["output_gb"] += state["output_gb"]
        summary_state["storage_gb"] += state["storage_gb"]
        summary_state["compute_gpu_hours"] += state["compute_gpu_hours"]
        summary_state["partial_allocation_count"] += state[
            "partial_allocation_count"
        ]
    type_size_band_summary: list[dict[str, Any]] = []
    for summary_key in sorted(summary_accumulator):
        state = summary_accumulator[summary_key]
        allocated = state["allocated_batch_equivalents"]
        students = state["students_equivalent"]
        type_size_band_summary.append(
            {
                "type_id": state["type_id"],
                "type_name": state["type_name"],
                "size_band": state["size_band"],
                "size_band_name": state["size_band_name"],
                "source_batch_count": len(state["source_batch_ids"]),
                "bucket_count": len(state["bin_keys"]),
                "allocated_batch_equivalents": rnd(allocated),
                "students_equivalent": rnd(students),
                "input_gb_total": rnd(state["input_gb"]),
                "output_gb_total": rnd(state["output_gb"]),
                "storage_gb_total": rnd(state["storage_gb"]),
                "compute_gpu_hours_total": rnd(state["compute_gpu_hours"]),
                "partial_allocation_count": state["partial_allocation_count"],
                "per_allocated_batch": {
                    "storage_gb": (
                        rnd(state["storage_gb"] / allocated) if allocated else None
                    ),
                    "compute_gpu_hours": (
                        rnd(state["compute_gpu_hours"] / allocated)
                        if allocated
                        else None
                    ),
                },
                "per_student": {
                    "storage_gb": (
                        rnd(state["storage_gb"] / students) if students else None
                    ),
                    "compute_gpu_hours": (
                        rnd(state["compute_gpu_hours"] / students)
                        if students
                        else None
                    ),
                },
            }
        )

    models = _fit_models(valid_rows, ledger_info)
    return {
        "schema_version": 1,
        "metric_definition": {
            "storage_gb": "input_gb + output_gb",
            "compute_gpu_hours": "batch duration weighted GPU-hour occupancy",
            "bucket_key": ["teaching_week", "daily_slot"],
            "batch_size_banding": "configured inclusive size bands, using the source batch size",
            "statistics": [
                "counts and allocated batch equivalents",
                "input/output/storage totals",
                "compute GPU-hour totals",
                "per allocated batch and per student equivalents",
            ],
        },
        "edge_batch_policy": {
            "sampling": "none",
            "partial_bucket": (
                "consumption is allocated linearly by minute overlap; a short batch "
                "uses only its occupied fraction of a bucket"
            ),
            "cross_bucket": (
                "a batch crossing a slot boundary is split across buckets by exact "
                "minute overlap"
            ),
            "past_cycle_end": (
                "only the in-horizon minute fraction is used; the clipped duration is "
                "reported as HISTORY_DURATION_OUT_OF_HORIZON"
            ),
        },
        "bins": bins,
        "type_size_band_statistics": stats,
        "type_size_band_summary": type_size_band_summary,
        "models": models,
        "issues": issues,
        "valid_history_batch_count": len(valid_rows),
        "input_history_batch_count": len(raw_batches),
    }


def _fit_models(
    valid_rows: list[dict[str, Any]],
    ledger_info: dict[str, Any],
) -> list[dict[str, Any]]:
    models: list[dict[str, Any]] = []
    for type_info in ledger_info["experiment_types"]:
        type_id = type_info["type_id"]
        rows = [row for row in valid_rows if row["type_id"] == type_id]
        sizes = [float(row["batch_size"]) for row in rows]
        storage = [float(row["storage_gb"]) for row in rows]
        compute = [float(row["compute_gpu_hours"]) for row in rows]
        storage_fit = linear_fit(sizes, storage)
        compute_fit = linear_fit(sizes, compute)
        usable = bool(rows) and storage_fit["sample_count"] > 0
        models.append(
            {
                "type_id": type_id,
                "type_name": type_info.get("name", type_id),
                "feature": "batch_size",
                "targets": ["storage_gb", "compute_gpu_hours"],
                "sample_count": len(rows),
                "observed_batch_size_range": (
                    [min(sizes), max(sizes)] if sizes else None
                ),
                "storage_gb": storage_fit,
                "compute_gpu_hours": compute_fit,
                "least_squares_formula": (
                    "demand = max(0, intercept + slope_per_student * batch_size)"
                ),
                "usable": usable,
                "fallback_policy": (
                    "insufficient variance uses mean demand per student; zero history "
                    "marks the mapping unusable and excludes affected plan buckets"
                ),
            }
        )
    return models


def model_by_type(aggregation: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        model["type_id"]: model for model in aggregation.get("models", [])
    }


def predict_batch_demand(
    model: dict[str, Any],
    batch_size: float,
) -> tuple[float, float]:
    storage_fit = model.get("storage_gb") or {}
    compute_fit = model.get("compute_gpu_hours") or {}
    storage = max(
        0.0,
        float(storage_fit.get("intercept") or 0.0)
        + float(storage_fit.get("slope_per_student") or 0.0) * batch_size,
    )
    compute = max(
        0.0,
        float(compute_fit.get("intercept") or 0.0)
        + float(compute_fit.get("slope_per_student") or 0.0) * batch_size,
    )
    return storage, compute


def validate_plan(
    plan: dict[str, Any],
    ledger_info: dict[str, Any],
    models: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    raw_batches = plan.get("batches")
    if not isinstance(raw_batches, list):
        issues.append(
            issue(
                "PLAN_BATCHES_INVALID",
                "error",
                "plan.batches 必须是数组",
                "plan",
                "batches",
                {},
                "没有可评估的计划批次",
                recoverable=False,
            )
        )
        raw_batches = []
    valid: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_batches):
        path = f"batches[{index}]"
        if not isinstance(raw, dict):
            issues.append(
                issue(
                    "PLAN_BATCH_NOT_OBJECT",
                    "error",
                    "计划批次不是对象",
                    "plan",
                    path,
                    {"entry_index": index},
                    "该批次被跳过",
                )
            )
            continue
        plan_id = str(raw.get("plan_id") or "")
        if not plan_id:
            issues.append(
                issue(
                    "PLAN_ID_MISSING",
                    "error",
                    "计划批次缺少 plan_id",
                    "plan",
                    f"{path}.plan_id",
                    {"entry_index": index},
                    "该批次被跳过",
                )
            )
            continue
        if plan_id in seen_ids:
            issues.append(
                issue(
                    "PLAN_DUPLICATE_ID",
                    "error",
                    f"计划批次 {plan_id} 重复",
                    "plan",
                    f"{path}.plan_id",
                    {"plan_id": plan_id, "entry_index": index},
                    "后出现的重复批次被跳过",
                )
            )
            continue
        seen_ids.add(plan_id)
        common, common_issues = _validate_batch_common(
            raw, "plan", path, ledger_info
        )
        # Plan validation uses distinct, traceable error codes.
        for item in common_issues:
            code = item["code"]
            if code == "BATCH_UNKNOWN_EXPERIMENT_TYPE":
                item["code"] = "PLAN_UNKNOWN_EXPERIMENT_TYPE"
            elif code == "BATCH_WEEK_OUT_OF_RANGE":
                item["code"] = "PLAN_WEEK_OUT_OF_RANGE"
            elif code == "BATCH_ROUTE_RESOURCE_NOT_FOUND":
                item["code"] = "PLAN_ROUTE_RESOURCE_NOT_FOUND"
        issues.extend(common_issues)
        if common is None:
            continue
        model = models.get(common["type_id"])
        if not model or not model.get("usable"):
            issues.append(
                issue(
                    "PLAN_MODEL_UNAVAILABLE",
                    "error",
                    f"实验类型 {common['type_id']} 没有可用历史拟合模型",
                    "plan",
                    f"{path}.type_id",
                    {"plan_id": plan_id, "type_id": common["type_id"]},
                    "该批次被跳过；其他类型继续评估",
                )
            )
            continue
        size_range = common["type"].get("batch_size_range") or [1, 999]
        if len(size_range) >= 2:
            low, high = float(size_range[0]), float(size_range[1])
            if common["batch_size"] < low or common["batch_size"] > high:
                issues.append(
                    issue(
                        "PLAN_BATCH_SIZE_OUT_OF_RANGE",
                        "warning",
                        f"批次规模 {common['batch_size']} 超出实验类型建议范围 {low:g}..{high:g}",
                        "plan",
                        f"{path}.batch_size",
                        {"plan_id": plan_id, "batch_size": common["batch_size"]},
                        "仍使用历史模型外推，结果标记为外推风险",
                    )
                )
        adjustment_raw = raw.get("adjustment") or {}
        if not isinstance(adjustment_raw, dict):
            adjustment_raw = {}
        max_shift = _first_number(adjustment_raw.get("max_shift_weeks"))
        max_shift_int = max(0, int(max_shift or 0))
        allowed_slots = adjustment_raw.get("allowed_slots")
        if not isinstance(allowed_slots, list) or not allowed_slots:
            allowed_slots = [
                str(slot["id"]) for slot in ledger_info["daily_slots"]
            ]
        allowed_slots = [
            str(slot)
            for slot in allowed_slots
            if str(slot) in {str(s["id"]) for s in ledger_info["daily_slots"]}
        ]
        max_split = _first_number(adjustment_raw.get("max_split_parts"))
        max_split_int = max(1, int(max_split or 1))
        band = matching_band(common["batch_size"], ledger_info["batch_size_bands"])
        valid.append(
            {
                "plan_id": plan_id,
                "type_id": common["type_id"],
                "type": common["type"],
                "week": common["week"],
                "slot": common["slot"],
                "batch_size": common["batch_size"],
                "duration_minutes": common["duration_minutes"],
                "size_band": str(band["id"]) if band else "unbanded",
                "adjustment": {
                    "max_shift_weeks": max_shift_int,
                    "allowed_slots": allowed_slots,
                    "max_split_parts": max_split_int,
                },
                "model": model,
            }
        )
    return {
        "valid_batches": valid,
        "issues": issues,
        "input_batch_count": len(raw_batches),
        "valid_batch_count": len(valid),
        "continuing_scope": (
            "invalid plan items are skipped with structured codes; every remaining "
            "valid batch and bucket is evaluated"
        ),
    }


def _capacity_additions(
    ledger_info: dict[str, Any],
    additions: dict[str, float] | None,
) -> dict[str, float]:
    result: dict[str, float] = {}
    for resource in ledger_info["capacity_resources"]:
        resource_id = resource["resource_id"]
        requested = float((additions or {}).get(resource_id, 0.0))
        available = float(resource.get("expansion_capacity") or 0.0)
        if requested < 0:
            requested = 0.0
        result[resource_id] = min(requested, available)
    return result


def forecast_plan(
    ledger_info: dict[str, Any],
    aggregation: dict[str, Any],
    plan_validation: dict[str, Any],
    bin_filter: set[tuple[int, str]] | None = None,
    capacity_additions: dict[str, float] | None = None,
) -> dict[str, Any]:
    weeks, slots = teaching_timeline(
        {
            "teaching_weeks": ledger_info["teaching_weeks"],
            "daily_slots": ledger_info["daily_slots"],
        }
    )
    slot_order = {str(slot["id"]): index for index, slot in enumerate(slots)}
    all_bin_keys = [
        (week, str(slot["id"]))
        for week in weeks
        for slot in slots
        if bin_filter is None or (week, str(slot["id"])) in bin_filter
    ]
    bins: dict[tuple[int, str], dict[str, Any]] = {
        key: {
            "week": key[0],
            "slot": key[1],
            "batches": [],
            "resource_demand": defaultdict(float),
        }
        for key in all_bin_keys
    }
    issues: list[dict[str, Any]] = []
    additions = _capacity_additions(ledger_info, capacity_additions)
    for batch in plan_validation["valid_batches"]:
        allocations, overflow = allocate_batch_duration(
            batch["week"],
            batch["slot"],
            batch["duration_minutes"],
            {
                "teaching_weeks": ledger_info["teaching_weeks"],
                "daily_slots": ledger_info["daily_slots"],
            },
        )
        if overflow:
            issues.append(
                issue(
                    "PLAN_DURATION_OUT_OF_HORIZON",
                    "warning",
                    f"计划批次 {batch['plan_id']} 有 {rnd(overflow)} 分钟超出教学周期",
                    "plan",
                    f"plan:{batch['plan_id']}",
                    {"plan_id": batch["plan_id"], "overflow_minutes": rnd(overflow)},
                    "仅周期内分钟分摊参与需求；超出部分忽略",
                )
            )
        storage_total, compute_total = predict_batch_demand(
            batch["model"], batch["batch_size"]
        )
        route = batch["type"]["route"]
        compute_id = str(route.get("compute_node_id"))
        storage_id = str(route.get("storage_volume_id"))
        for allocation in allocations:
            key = (int(allocation["week"]), str(allocation["slot"]))
            if key not in bins:
                continue
            share = float(allocation["share"])
            bins[key]["resource_demand"][compute_id] += compute_total * share
            bins[key]["resource_demand"][storage_id] += storage_total * share
            bins[key]["batches"].append(
                {
                    "plan_id": batch["plan_id"],
                    "type_id": batch["type_id"],
                    "batch_size": batch["batch_size"],
                    "size_band": batch["size_band"],
                    "duration_minutes": batch["duration_minutes"],
                    "allocation_share": rnd(share),
                    "allocated_minutes": rnd(allocation["minutes"]),
                    "predicted_storage_gb_total": rnd(storage_total),
                    "predicted_compute_gpu_hours_total": rnd(compute_total),
                    "allocated_storage_gb": rnd(storage_total * share),
                    "allocated_compute_gpu_hours": rnd(compute_total * share),
                    "route": {
                        "compute_node_id": compute_id,
                        "storage_volume_id": storage_id,
                        "lab_room_id": route.get("lab_room_id"),
                    },
                }
            )

    forecast_bins: list[dict[str, Any]] = []
    for key in all_bin_keys:
        state = bins[key]
        resources: list[dict[str, Any]] = []
        for resource in sorted(
            ledger_info["capacity_resources"],
            key=lambda item: item["resource_id"],
        ):
            resource_id = resource["resource_id"]
            kind = resource["kind"]
            demand = state["resource_demand"].get(resource_id, 0.0)
            spec = float(resource["spec_capacity"])
            expansion = float(resource.get("expansion_capacity") or 0.0)
            added = additions.get(resource_id, 0.0)
            hard = spec + expansion + added
            margin = spec + added - demand
            deficit = max(0.0, -margin)
            hard_margin = hard - demand
            hard_deficit = max(0.0, -hard_margin)
            if deficit <= 1e-9:
                status = "OK"
                binding_constraint = None
            elif hard_deficit > 1e-9:
                status = "HARD_DEFICIT"
                binding_constraint = "expansion_limit"
            else:
                status = "SPEC_DEFICIT"
                binding_constraint = "spec_limit"
            resources.append(
                {
                    "resource_id": resource_id,
                    "kind": kind,
                    "kind_label": resource["kind_label"],
                    "name": resource["name"],
                    "parent_id": resource["parent_id"],
                    "demand": rnd(demand),
                    "spec_capacity": rnd(spec),
                    "expansion_capacity": rnd(expansion),
                    "capacity_added": rnd(added),
                    "effective_capacity": rnd(spec + added),
                    "hard_capacity": rnd(hard),
                    "margin": rnd(margin),
                    "deficit": rnd(deficit),
                    "hard_margin": rnd(hard_margin),
                    "hard_deficit": rnd(hard_deficit),
                    "status": status,
                    "binding_constraint": binding_constraint,
                    "expansion_limit_missing": resource[
                        "expansion_limit_missing"
                    ],
                }
            )
        storage_demand = sum(
            item["demand"]
            for item in resources
            if item["kind"] == "storage_volume"
        )
        compute_demand = sum(
            item["demand"]
            for item in resources
            if item["kind"] == "compute_node"
        )
        forecast_bins.append(
            {
                "week": key[0],
                "slot": key[1],
                "slot_order": slot_order[key[1]],
                "batches": sorted(state["batches"], key=lambda item: item["plan_id"]),
                "resources": resources,
                "totals": {
                    "storage_gb_demand": rnd(storage_demand),
                    "compute_gpu_hours_demand": rnd(compute_demand),
                },
            }
        )

    summary = summarize_forecast_bins(ledger_info, forecast_bins)
    return {
        "schema_version": 1,
        "bins": forecast_bins,
        "resource_summaries": summary["resource_summaries"],
        "bottleneck_events": summary["bottleneck_events"],
        "all_bottleneck_bins": summary["all_bottleneck_bins"],
        "primary_bottleneck": summary["primary_bottleneck"],
        "capacity_additions": {
            key: rnd(value) for key, value in sorted(additions.items())
        },
        "issues": issues,
    }


def summarize_forecast_bins(
    ledger_info: dict[str, Any],
    forecast_bins: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build resource summaries directly from a complete forecast bin list."""

    resource_summaries: list[dict[str, Any]] = []
    bottleneck_events: list[dict[str, Any]] = []
    all_bottleneck_cells: list[dict[str, Any]] = []
    for resource in sorted(
        ledger_info["capacity_resources"],
        key=lambda item: item["resource_id"],
    ):
        rows = [
            (entry, resource_entry)
            for entry in forecast_bins
            for resource_entry in entry["resources"]
            if resource_entry["resource_id"] == resource["resource_id"]
        ]
        peak_entry, peak_resource = max(
            rows,
            key=lambda pair: (
                pair[1]["demand"],
                -pair[0]["week"],
                -pair[0]["slot_order"],
            ),
            default=(None, None),
        )
        deficit_rows = [
            (entry, resource_entry)
            for entry, resource_entry in rows
            if resource_entry["deficit"] > 1e-9
        ]
        hard_deficit_rows = [
            (entry, resource_entry)
            for entry, resource_entry in rows
            if resource_entry["hard_deficit"] > 1e-9
        ]
        first_deficit = deficit_rows[0] if deficit_rows else None
        first_hard = hard_deficit_rows[0] if hard_deficit_rows else None
        max_deficit = max(
            (resource_entry["deficit"] for _, resource_entry in rows),
            default=0.0,
        )
        max_hard_deficit = max(
            (resource_entry["hard_deficit"] for _, resource_entry in rows),
            default=0.0,
        )
        peak = peak_resource["demand"] if peak_resource else 0.0
        spec = float(resource["spec_capacity"])
        expansion = float(resource.get("expansion_capacity") or 0.0)
        hard = spec + expansion
        if peak <= spec + 1e-9:
            constraint_verdict = "no_capacity_binding"
        elif peak <= hard + 1e-9:
            constraint_verdict = "spec_limit_binding_expansion_can_cover"
        else:
            constraint_verdict = "expansion_limit_caps_even_full_expansion"
        summary = {
            "resource_id": resource["resource_id"],
            "kind": resource["kind"],
            "kind_label": resource["kind_label"],
            "name": resource["name"],
            "parent_id": resource["parent_id"],
            "spec_capacity": rnd(spec),
            "expansion_capacity": rnd(expansion),
            "hard_capacity": rnd(hard),
            "expansion_limit_missing": resource["expansion_limit_missing"],
            "peak_demand": rnd(peak),
            "peak_bin": (
                {"week": peak_entry["week"], "slot": peak_entry["slot"]}
                if peak_entry
                else None
            ),
            "max_deficit": rnd(max_deficit),
            "max_hard_deficit": rnd(max_hard_deficit),
            "first_deficit_bin": (
                {"week": first_deficit[0]["week"], "slot": first_deficit[0]["slot"]}
                if first_deficit
                else None
            ),
            "first_hard_deficit_bin": (
                {"week": first_hard[0]["week"], "slot": first_hard[0]["slot"]}
                if first_hard
                else None
            ),
            "expected_depletion_bin": (
                {"week": first_deficit[0]["week"], "slot": first_deficit[0]["slot"]}
                if first_deficit
                else None
            ),
            "is_bottleneck": bool(deficit_rows),
            "constraint_verdict": constraint_verdict,
            "binding_constraint_at_peak": (
                None
                if peak <= spec + 1e-9
                else ("spec_limit" if peak <= hard + 1e-9 else "expansion_limit")
            ),
        }
        resource_summaries.append(summary)
        for entry, resource_entry in deficit_rows:
            cell = {
                "week": entry["week"],
                "slot": entry["slot"],
                "slot_order": entry["slot_order"],
                "resource_id": resource["resource_id"],
                "kind": resource["kind"],
                "kind_label": resource["kind_label"],
                "name": resource["name"],
                "demand": resource_entry["demand"],
                "margin": resource_entry["margin"],
                "deficit": resource_entry["deficit"],
                "status": resource_entry["status"],
                "binding_constraint": resource_entry["binding_constraint"],
                "is_first_deficit_for_resource": bool(
                    first_deficit and entry is first_deficit[0]
                ),
            }
            all_bottleneck_cells.append(cell)
            if first_deficit and entry is first_deficit[0]:
                bottleneck_events.append(dict(cell))

    all_bottleneck_cells.sort(
        key=lambda cell: (
            cell["week"],
            cell["slot_order"],
            cell["status"] != "HARD_DEFICIT",
            -cell["deficit"],
            cell["resource_id"],
        )
    )
    bottleneck_events.sort(
        key=lambda cell: (
            cell["week"],
            cell["slot_order"],
            cell["status"] != "HARD_DEFICIT",
            -cell["deficit"],
            cell["resource_id"],
        )
    )
    for sequence_index, event in enumerate(bottleneck_events, start=1):
        event["sequence"] = sequence_index
    return {
        "resource_summaries": resource_summaries,
        "bottleneck_events": bottleneck_events,
        "all_bottleneck_bins": all_bottleneck_cells,
        "primary_bottleneck": bottleneck_events[0] if bottleneck_events else None,
    }
