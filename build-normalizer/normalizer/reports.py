"""整形结果的四类输出视图：归一化、超额、差异、跨版本兼容。"""

from __future__ import annotations

from .parser import (
    BusinessError,
    FieldRecord,
    NormalizedWorkload,
)
from .units import INTERNAL_UNIT, RESOURCE_ORDER


def _requested_model(workload: NormalizedWorkload) -> dict[str, dict[str, int]]:
    """以请求值（截取前）构造内部模型，用于跨版本等价判定。"""
    model: dict[str, dict[str, int]] = {}
    for container in workload.containers:
        model[container.container_name] = {
            resource: container.fields[resource].requested for resource in RESOURCE_ORDER
        }
    return model


def build_normalized(workloads: list[NormalizedWorkload]) -> list[dict]:
    """调度器直接消费的规范化请求清单（有效值 = 超额截取后）。"""
    output: list[dict] = []
    for workload in workloads:
        containers: list[dict] = []
        for container in workload.containers:
            requests = {}
            provenance = {}
            for resource in RESOURCE_ORDER:
                field = container.fields[resource]
                requests[resource] = {
                    "value": field.effective,
                    "unit": field.unit,
                    "requested_value": field.requested,
                }
                provenance[resource] = field.provenance()
            containers.append(
                {
                    "container_name": container.container_name,
                    "container_index": container.container_index,
                    "requests": requests,
                    "field_provenance": provenance,
                    "overage_count": container.overage_count,
                }
            )
        output.append(
            {
                "workload_id": workload.workload_id,
                "name": workload.name,
                "apiVersion": workload.api_version,
                "kind": workload.kind,
                "equivalence_group": workload.equivalence_group,
                "containers": containers,
            }
        )
    return output


def build_overage_markers(workloads: list[NormalizedWorkload]) -> list[dict]:
    """逐容器逐维度的超额标记清单。"""
    markers: list[dict] = []
    for workload in workloads:
        for container in workload.containers:
            for resource in RESOURCE_ORDER:
                field = container.fields[resource]
                if field.overage_level is None:
                    continue
                markers.append(
                    {
                        "workload_id": workload.workload_id,
                        "apiVersion": workload.api_version,
                        "container_name": container.container_name,
                        "container_index": container.container_index,
                        "resource": resource,
                        "field_path": field.field_path,
                        "requested_value": field.requested,
                        "unit": field.unit,
                        "overage_level": field.overage_level,
                        "clamped_value": field.effective,
                        "reason": field.overage_reason,
                    }
                )
    return markers


def build_diff(workloads: list[NormalizedWorkload]) -> list[dict]:
    """逐字段的整形前后差异清单，遍历顺序固定，无顺序抖动。"""
    diffs: list[dict] = []
    for workload in workloads:
        for container in workload.containers:
            for resource in RESOURCE_ORDER:
                field = container.fields[resource]
                old_value = None if field.raw_value is None else {
                    "raw": field.raw_value,
                    "unit_kind": "manifest",
                }
                new_value = {
                    "requested_value": field.requested,
                    "effective_value": field.effective,
                    "unit": field.unit,
                }
                diffs.append(
                    {
                        "workload_id": workload.workload_id,
                        "apiVersion": workload.api_version,
                        "container_name": container.container_name,
                        "container_index": container.container_index,
                        "resource": resource,
                        "field_path": field.field_path,
                        "old_value": old_value,
                        "new_value": new_value,
                        "change_type": field.change_type,
                        "change_source": field.source,
                        "change_reason": field.change_reason,
                    }
                )
    return diffs


def build_compatibility(
    workloads: list[NormalizedWorkload], errors: list[BusinessError]
) -> dict:
    """跨版本等价声明一致性判定与语义差异说明。"""
    groups: dict[str, list[NormalizedWorkload]] = {}
    workload_to_group: dict[str, str] = {}
    for workload in workloads:
        if workload.equivalence_group:
            groups.setdefault(workload.equivalence_group, []).append(workload)
            workload_to_group[workload.workload_id] = workload.equivalence_group

    errored_workloads = sorted({error.workload_id for error in errors})
    groups_with_errors = sorted(
        {
            workload_to_group[error.workload_id]
            for error in errors
            if error.workload_id in workload_to_group
        }
    )

    reports: list[dict] = []
    for group_id in sorted(groups):
        members = sorted(groups[group_id], key=lambda item: item.workload_id)
        # 基线取支持资源维度最全（并列时取 workload_id 最小）的成员，
        # 避免旧版缺失语义的成员被当作完整基线。
        baseline = min(
            members,
            key=lambda item: (
                -sum(
                    1
                    for container in item.containers
                    for field in container.fields.values()
                    if field.supported_by_version
                ),
                item.workload_id,
            ),
        )
        baseline_model = _requested_model(baseline)
        member_reports: list[dict] = []
        group_consistent = True

        for member in members:
            member_model = _requested_model(member)
            field_differences: list[dict] = []
            for container_name in sorted(set(baseline_model) | set(member_model)):
                base_container = baseline_model.get(container_name, {})
                member_container = member_model.get(container_name, {})
                for resource in RESOURCE_ORDER:
                    base_value = base_container.get(resource)
                    member_value = member_container.get(resource)
                    if base_value == member_value:
                        continue
                    group_consistent = False
                    member_field = _find_field(member, container_name, resource)
                    if member_field is not None and not member_field.supported_by_version:
                        reason = (
                            f"apiVersion {member.api_version} 不支持 "
                            f"{member_field.manifest_key}，旧版静默缺失该语义，"
                            "整形时按默认值兜底，与等价组基线存在语义差异"
                        )
                    elif member_field is not None and member_field.defaulted:
                        reason = "字段缺失后按默认值填充，与基线声明量不一致"
                    else:
                        reason = "等价组成员声明量换算后与基线不一致"
                    field_differences.append(
                        {
                            "container_name": container_name,
                            "resource": resource,
                            "baseline_value": base_value,
                            "member_value": member_value,
                            "unit": INTERNAL_UNIT[resource],
                            "reason": reason,
                        }
                    )

            consistent = not field_differences
            member_reports.append(
                {
                    "workload_id": member.workload_id,
                    "apiVersion": member.api_version,
                    "kind": member.kind,
                    "internal_model": member_model,
                    "consistent_with_baseline": consistent,
                    "field_differences": field_differences,
                }
            )

        reports.append(
            {
                "equivalence_group": group_id,
                "baseline_workload_id": baseline.workload_id,
                "status": (
                    "errored"
                    if group_id in groups_with_errors
                    else "consistent" if group_consistent else "semantic_difference"
                ),
                "members": member_reports,
            }
        )

    return {
        "errored_workloads": errored_workloads,
        "group_count": len(reports),
        "groups": reports,
    }


def _find_field(
    workload: NormalizedWorkload, container_name: str, resource: str
) -> FieldRecord | None:
    for container in workload.containers:
        if container.container_name == container_name:
            return container.fields.get(resource)
    return None
