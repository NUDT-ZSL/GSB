"""按 apiVersion 解析 Pod 模板并整形容器级资源请求。"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP

from .config import Rules, VersionRule, validate_workload_schema
from .units import (
    INTERNAL_UNIT,
    MANIFEST_KEY,
    RESOURCE_ORDER,
    InvalidQuantityError,
    UnitError,
    parse_quantity,
)

# 稳定业务错误码
E_UNIT = "E_UNIT"
E_INVALID = "E_INVALID"
E_MISSING = "E_MISSING"

# 变更类型
CHANGE_UNIT_CONVERSION = "unit_conversion"
CHANGE_DEFAULT_FILL = "default_fill"
CHANGE_OVERAGE_CLAMPED = "overage_clamped"

RESOURCE_LABEL = {
    "cpu": "cpu",
    "memory": "memory",
    "ephemeral_storage": "ephemeral-storage",
}


@dataclass(frozen=True)
class BusinessError:
    workload_id: str
    api_version: str
    kind: str
    code: str
    field_path: str
    message: str

    def as_dict(self) -> dict:
        return {
            "workload_id": self.workload_id,
            "apiVersion": self.api_version,
            "kind": self.kind,
            "error_code": self.code,
            "field_path": self.field_path,
            "message": self.message,
        }


@dataclass
class FieldRecord:
    resource: str
    manifest_key: str
    field_path: str
    raw_value: str | None
    requested: int
    effective: int
    unit: str
    change_type: str
    source: str
    change_reason: str
    defaulted: bool
    supported_by_version: bool
    overage_level: int | None = None
    overage_reason: str | None = None

    def provenance(self) -> dict:
        return {
            "manifest_key": self.manifest_key,
            "field_path": self.field_path,
            "raw_value": self.raw_value,
            "source": self.source,
            "change_type": self.change_type,
            "change_reason": self.change_reason,
            "defaulted": self.defaulted,
            "supported_by_version": self.supported_by_version,
        }


@dataclass
class ContainerRecord:
    container_name: str
    container_index: int
    fields: dict[str, FieldRecord] = field(default_factory=dict)

    @property
    def overage_count(self) -> int:
        return sum(1 for item in self.fields.values() if item.overage_level is not None)


@dataclass
class NormalizedWorkload:
    workload_id: str
    name: str
    api_version: str
    kind: str
    equivalence_group: str | None
    containers: list[ContainerRecord]


def _walk(obj: dict, path: tuple[str, ...]) -> object | None:
    current: object = obj
    for part in path:
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _container_base_path(rule: VersionRule, index: int) -> str:
    return f"{'.'.join(rule.pod_spec_path)}.containers[{index}]"


def _overage_assessment(
    resource: str, requested: int, limit: int, rules: Rules
) -> tuple[int | None, str | None, int]:
    """返回（超额等级、原因文本、截取后的有效值）。"""
    ratio = Decimal(requested) / Decimal(limit)
    matched_level: int | None = None
    matched_multiplier: Decimal | None = None
    for level_rule in rules.overage_levels:
        if ratio >= level_rule.multiplier:
            matched_level = level_rule.level
            matched_multiplier = level_rule.multiplier

    if matched_level is None:
        return None, None, requested

    ratio_text = ratio.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    reason = (
        f"{RESOURCE_LABEL[resource]} 请求 {requested} {INTERNAL_UNIT[resource]} "
        f"超过上限 {limit} {INTERNAL_UNIT[resource]}，比值 {ratio_text}，"
        f"达到 {matched_multiplier} 倍阈值，超额等级 L{matched_level}，已截取至上限"
    )
    return matched_level, reason, limit


def _default_field(
    resource: str,
    field_path: str,
    rules: Rules,
    rule: VersionRule,
) -> FieldRecord:
    default_value = rules.defaults[resource]
    supported = resource in rule.resources_supported
    if supported:
        reason = "字段缺失，按整形规则配置的默认值填充"
    else:
        reason = (
            f"apiVersion {rule.api_version} 不支持 {MANIFEST_KEY[resource]}，"
            "按全局默认值兜底填充，语义差异已记录到版本兼容报告"
        )
    return FieldRecord(
        resource=resource,
        manifest_key=MANIFEST_KEY[resource],
        field_path=field_path,
        raw_value=None,
        requested=default_value,
        effective=default_value,
        unit=INTERNAL_UNIT[resource],
        change_type=CHANGE_DEFAULT_FILL,
        source=rules.default_source[resource],
        change_reason=reason,
        defaulted=True,
        supported_by_version=supported,
    )


def parse_workload(workload: dict, rules: Rules) -> tuple[NormalizedWorkload | None, list[BusinessError]]:
    """解析单个工作负载，返回整形结果与该工作负载下的稳定业务错误。"""
    errors: list[BusinessError] = []

    try:
        validate_workload_schema(workload)
    except Exception as exc:  # jsonschema.ValidationError 等结构问题统一归 E_INVALID
        name = (workload.get("metadata") or {}).get("name", "<unknown>")
        errors.append(
            BusinessError(
                workload_id=name,
                api_version=str(workload.get("apiVersion", "")),
                kind=str(workload.get("kind", "")),
                code=E_INVALID,
                field_path="$." + ".".join(str(part) for part in getattr(exc, "absolute_path", [])),
                message=f"清单结构校验失败: {exc.message}",
            )
        )
        return None, errors

    api_version = workload["apiVersion"]
    kind = workload["kind"]
    workload_id = workload["metadata"]["name"]
    equivalence_group = (workload.get("metadata", {}).get("labels") or {}).get(
        "build-equivalence-group"
    )

    rule = rules.version_rule(api_version, kind)
    if rule is None:
        errors.append(
            BusinessError(
                workload_id=workload_id,
                api_version=api_version,
                kind=kind,
                code=E_INVALID,
                field_path="$.apiVersion",
                message=f"无匹配的解析规则: apiVersion={api_version}, kind={kind}",
            )
        )
        return None, errors

    pod_spec = _walk(workload, rule.pod_spec_path)
    if not isinstance(pod_spec, dict):
        errors.append(
            BusinessError(
                workload_id=workload_id,
                api_version=api_version,
                kind=kind,
                code=E_MISSING,
                field_path=".".join(rule.pod_spec_path),
                message="Pod 模板规格缺失，无法定位 Pod spec",
            )
        )
        return None, errors

    containers = pod_spec.get("containers")
    if not isinstance(containers, list) or not containers:
        errors.append(
            BusinessError(
                workload_id=workload_id,
                api_version=api_version,
                kind=kind,
                code=E_MISSING,
                field_path=f"{'.'.join(rule.pod_spec_path)}.containers",
                message="Pod 模板缺少容器定义",
            )
        )
        return None, errors

    normalized = NormalizedWorkload(
        workload_id=workload_id,
        name=workload_id,
        api_version=api_version,
        kind=kind,
        equivalence_group=equivalence_group,
        containers=[],
    )

    for index, container in enumerate(containers):
        base_path = _container_base_path(rule, index)
        container_name = container.get("name") or f"container-{index}"
        record = ContainerRecord(container_name=container_name, container_index=index)
        resources = container.get("resources")
        requests = resources.get("requests") if isinstance(resources, dict) else None

        if not isinstance(requests, dict):
            errors.append(
                BusinessError(
                    workload_id=workload_id,
                    api_version=api_version,
                    kind=kind,
                    code=E_MISSING,
                    field_path=f"{base_path}.resources.requests",
                    message="容器定义缺失 resources.requests 资源段",
                )
            )
            continue

        for resource in RESOURCE_ORDER:
            manifest_key = MANIFEST_KEY[resource]
            field_path = f"{base_path}.resources.requests.{manifest_key}"
            raw_value = requests.get(manifest_key)

            if raw_value is None:
                record.fields[resource] = _default_field(resource, field_path, rules, rule)
                continue

            try:
                requested = parse_quantity(resource, raw_value)
            except UnitError as exc:
                errors.append(
                    BusinessError(
                        workload_id=workload_id,
                        api_version=api_version,
                        kind=kind,
                        code=E_UNIT,
                        field_path=field_path,
                        message=str(exc),
                    )
                )
                continue
            except InvalidQuantityError as exc:
                errors.append(
                    BusinessError(
                        workload_id=workload_id,
                        api_version=api_version,
                        kind=kind,
                        code=E_INVALID,
                        field_path=field_path,
                        message=str(exc),
                    )
                )
                continue

            level, reason, effective = _overage_assessment(
                resource, requested, rules.limits[resource], rules
            )
            change_type = (
                CHANGE_OVERAGE_CLAMPED if level is not None else CHANGE_UNIT_CONVERSION
            )
            if level is not None:
                change_reason = reason
            else:
                change_reason = (
                    f"单位换算为内部模型 {INTERNAL_UNIT[resource]}，未超过上限"
                )
            record.fields[resource] = FieldRecord(
                resource=resource,
                manifest_key=manifest_key,
                field_path=field_path,
                raw_value=str(raw_value),
                requested=requested,
                effective=effective,
                unit=INTERNAL_UNIT[resource],
                change_type=change_type,
                source=field_path,
                change_reason=change_reason,
                defaulted=False,
                supported_by_version=resource in rule.resources_supported,
                overage_level=level,
                overage_reason=reason,
            )

        normalized.containers.append(record)

    if errors:
        return None, errors
    return normalized, []


def parse_all(
    workloads: list[dict], rules: Rules
) -> tuple[list[NormalizedWorkload], list[BusinessError]]:
    """批量解析，输入顺序即输出顺序，保证可重复运行稳定。"""
    normalized: list[NormalizedWorkload] = []
    errors: list[BusinessError] = []
    for workload in workloads:
        result, workload_errors = parse_workload(workload, rules)
        errors.extend(workload_errors)
        if result is not None:
            normalized.append(result)
    return normalized, errors
