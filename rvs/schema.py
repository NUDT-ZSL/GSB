"""清单与更新配置的字段校验、规范化与摘要计算。"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any

OBJECT_ID_ALIASES = ("objectId", "id", "object_id")
NAME_FIELD = "name"
PARAMS_FIELD = "monitoringParameters"
VERSION_FIELD = "resourceVersion"


class ManifestValidationError(Exception):
    """整批清单校验失败；``errors`` 中每条都可定位到对象下标与字段。"""

    def __init__(self, errors: list[dict[str, Any]]):
        self.errors = errors
        super().__init__(f"清单校验失败，共 {len(errors)} 处错误")


class ConfigValidationError(Exception):
    """更新请求中的配置内容不合法。"""


def is_positive_int(value: Any) -> bool:
    """严格正整数：拒绝 bool、float（即使 1.0）、字符串与 None。"""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _extract_object_id(item: dict[str, Any]) -> Any:
    for key in OBJECT_ID_ALIASES:
        if key in item:
            return item[key]
    return None


def validate_parameters(params: Any, *, field_path: str = PARAMS_FIELD) -> dict[str, dict[str, Any]]:
    """校验监测参数映射，返回规范化后的参数 dict。

    每个参数可以是 ``{"value": 4.5, "unit": "mm/s", "label": "..."}``
    或裸数值 ``4.5``（规范化为 ``{"value": 4.5}``）。
    """
    if not isinstance(params, dict):
        raise ConfigValidationError(f"{field_path} 必须是对象（参数名 -> 参数定义）")
    if not params:
        raise ConfigValidationError(f"{field_path} 至少包含一个监测参数")
    normalized: dict[str, dict[str, Any]] = {}
    for param_name, spec in params.items():
        if not isinstance(param_name, str) or not param_name.strip():
            raise ConfigValidationError(f"{field_path} 的参数名必须是非空字符串")
        if _finite_number(spec):
            normalized[param_name] = {"value": spec}
            continue
        if not isinstance(spec, dict):
            raise ConfigValidationError(
                f"{field_path}.{param_name} 必须是数值或包含 value 的参数对象"
            )
        if "value" not in spec:
            raise ConfigValidationError(f"{field_path}.{param_name}.value 缺失")
        if not _finite_number(spec["value"]):
            raise ConfigValidationError(
                f"{field_path}.{param_name}.value 必须是有限数值，收到 {spec['value']!r}"
            )
        entry: dict[str, Any] = {"value": spec["value"]}
        if "unit" in spec and spec["unit"] is not None:
            if not isinstance(spec["unit"], str):
                raise ConfigValidationError(f"{field_path}.{param_name}.unit 必须是字符串")
            entry["unit"] = spec["unit"]
        if "label" in spec and spec["label"] is not None:
            if not isinstance(spec["label"], str):
                raise ConfigValidationError(f"{field_path}.{param_name}.label 必须是字符串")
            entry["label"] = spec["label"]
        normalized[param_name] = entry
    return normalized


def validate_manifest_document(document: Any) -> list[dict[str, Any]]:
    """校验导入清单文档，返回规范化对象列表。

    支持三种形态：裸数组、``{"objects": [...]}``、``{"manifest": [...]}``。
    任何对象/字段错误或批次内重复 objectId 都会抛出
    :class:`ManifestValidationError`，调用方必须整批拒绝、不建立任何基线。
    """
    if isinstance(document, list):
        items: Any = document
    elif isinstance(document, dict):
        items = None
        for key in ("objects", "manifest", "items", "resources"):
            if key in document:
                items = document[key]
                break
        if items is None:
            raise ManifestValidationError(
                [
                    {
                        "index": None,
                        "objectId": None,
                        "field": "manifest",
                        "reason": "清单必须是 JSON 数组，或包含 objects/manifest 数组字段的对象",
                    }
                ]
            )
    else:
        raise ManifestValidationError(
            [
                {
                    "index": None,
                    "objectId": None,
                    "field": "manifest",
                    "reason": f"清单根节点必须是 JSON 数组或对象，收到 {type(document).__name__}",
                }
            ]
        )

    if not isinstance(items, list):
        raise ManifestValidationError(
            [{"index": None, "objectId": None, "field": "objects", "reason": "对象列表必须是数组"}]
        )
    if not items:
        raise ManifestValidationError(
            [{"index": None, "objectId": None, "field": "objects", "reason": "清单不能为空"}]
        )

    errors: list[dict[str, Any]] = []
    normalized: list[dict[str, Any]] = []
    seen_ids: dict[str, int] = {}

    for index, raw_item in enumerate(items):
        item_errors: list[dict[str, Any]] = []
        locator_id: Any = None
        if isinstance(raw_item, dict):
            locator_id = _extract_object_id(raw_item)
        if locator_id is not None and isinstance(locator_id, str):
            locator_id = locator_id.strip() or locator_id

        def add_error(field: str, reason: str, value: Any = None) -> None:
            item_errors.append(
                {
                    "index": index,
                    "objectId": locator_id if isinstance(locator_id, str) else None,
                    "field": field,
                    "value": value,
                    "reason": reason,
                }
            )

        if not isinstance(raw_item, dict):
            add_error("object", f"第 {index + 1} 个清单条目必须是 JSON 对象，收到 {type(raw_item).__name__}")
            errors.extend(item_errors)
            continue

        object_id = _extract_object_id(raw_item)
        clean_id: str | None = None
        if not isinstance(object_id, str) or not object_id.strip():
            add_error(OBJECT_ID_ALIASES[0], "对象标识 objectId 必须是非空字符串", object_id)
        else:
            clean_id = object_id.strip()
            object_id = clean_id
            locator_id = clean_id
            if object_id in seen_ids:
                add_error(
                    OBJECT_ID_ALIASES[0],
                    f"对象标识 {object_id!r} 在清单中重复出现（首次出现在第 {seen_ids[object_id] + 1} 项）",
                    object_id,
                )
            else:
                seen_ids[object_id] = index

        clean_name: str | None = None
        name = raw_item.get(NAME_FIELD)
        if not isinstance(name, str) or not name.strip():
            add_error(NAME_FIELD, "名称 name 必须是非空字符串", name)
        else:
            clean_name = name.strip()

        params = raw_item.get(PARAMS_FIELD)
        normalized_params: dict[str, dict[str, Any]] | None = None
        try:
            normalized_params = validate_parameters(params)
        except ConfigValidationError as exc:
            add_error(PARAMS_FIELD, str(exc), params)

        version = raw_item.get(VERSION_FIELD)
        clean_version: int | None = None
        if is_positive_int(version):
            clean_version = version
        else:
            add_error(
                VERSION_FIELD,
                "初始 resourceVersion 必须是正整数（不得为 0、负数、小数、字符串或布尔值）",
                version,
            )

        errors.extend(item_errors)
        if not item_errors and clean_id is not None and clean_name is not None and normalized_params is not None and clean_version is not None:
            normalized.append(
                {
                    "objectId": clean_id,
                    "name": clean_name,
                    "monitoringParameters": normalized_params,
                    "resourceVersion": clean_version,
                }
            )

    if errors:
        raise ManifestValidationError(errors)
    return normalized


def normalize_update_config(payload: Any, existing: dict[str, Any]) -> dict[str, Any]:
    """把更新请求中的 config/content 规范化为 ``{"name", "monitoringParameters"}``。

    支持：
    - ``{"name": ..., "monitoringParameters": {...}}`` 完整配置；
    - ``{"monitoringParameters": {...}}``（名称沿用当前对象）；
    - 直接给出参数映射 ``{"vibrationThreshold": {...}, ...}``。
    """
    if not isinstance(payload, dict):
        raise ConfigValidationError("config 必须是 JSON 对象")

    name: str | None = None
    if NAME_FIELD in payload and payload[NAME_FIELD] is not None:
        candidate = payload[NAME_FIELD]
        if not isinstance(candidate, str) or not candidate.strip():
            raise ConfigValidationError("config.name 必须是非空字符串")
        name = candidate.strip()

    params_payload: Any = None
    for key in ("monitoringParameters", "parameters", "params"):
        if key in payload:
            params_payload = payload[key]
            break

    if params_payload is None:
        # 形如 {参数名: 参数定义} 的裸参数映射
        known_wrapper_keys = {NAME_FIELD, "objectId", "id", "resourceVersion"}
        candidate_map = {k: v for k, v in payload.items() if k not in known_wrapper_keys}
        if candidate_map and all(
            _finite_number(v) or (isinstance(v, dict) and "value" in v) for v in candidate_map.values()
        ):
            params_payload = candidate_map
        else:
            raise ConfigValidationError(
                "config 必须包含 monitoringParameters（监测参数映射）"
            )

    parameters = validate_parameters(params_payload)
    return {"name": name or existing["name"], "monitoringParameters": parameters}


def canonical_fingerprint(name: str, parameters: dict[str, Any]) -> str:
    """配置内容的稳定指纹（SHA-256，规范化 JSON）。"""
    canonical = json.dumps(
        {"name": name, "monitoringParameters": parameters},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"sha256:{digest[:16]}"


def config_summary(record: dict[str, Any]) -> dict[str, Any]:
    """返回更新响应中的配置摘要。"""
    parameters = record["monitoringParameters"]
    headline: dict[str, Any] = {}
    for key in ("vibrationThreshold", "bearingTemperatureThreshold", "pressureThreshold"):
        spec = parameters.get(key)
        if isinstance(spec, dict) and "value" in spec:
            headline[key] = spec["value"]
        elif _finite_number(spec):
            headline[key] = spec
    return {
        "objectId": record["objectId"],
        "name": record["name"],
        "parameterCount": len(parameters),
        "headlineValues": headline,
        "fingerprint": canonical_fingerprint(record["name"], parameters),
    }


def deep_copy_config(config: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(config)
