"""Deterministic JSON loaders and schema validation."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from .constants import SCHEMA_VERSION
from .errors import SchemaError


def _load_json(path: str | Path) -> Any:
    source = Path(path)
    try:
        with source.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise SchemaError(
            f"数据文件不存在：{source}",
            details={"path": str(source)},
        ) from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SchemaError(
            f"数据文件无法读取或不是合法 JSON：{source}",
            details={"path": str(source), "exception": type(exc).__name__},
        ) from exc


def _require_fields(
    obj: dict[str, Any],
    required: tuple[str, ...],
    *,
    context: str,
) -> None:
    missing = [name for name in required if name not in obj]
    if missing:
        raise SchemaError(
            f"{context} 缺少字段",
            details={"context": context, "missing": missing},
        )


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_vector(
    values: Any,
    *,
    context: str,
    expected_size: int | None,
) -> int:
    if not isinstance(values, list) or not values:
        raise SchemaError(
            f"{context} 必须是非空数组",
            details={"context": context},
        )
    size = len(values)
    if expected_size is not None and size != expected_size:
        raise SchemaError(
            f"{context} 维度不一致",
            details={
                "context": context,
                "expected": expected_size,
                "actual": size,
            },
        )
    for index, value in enumerate(values):
        if not _is_number(value) or not math.isfinite(float(value)):
            raise SchemaError(
                f"{context} 第 {index} 项不是有限数值",
                details={"context": context, "index": index},
            )
    return size


def validate_catalog(catalog: Any) -> dict[str, Any]:
    if not isinstance(catalog, dict):
        raise SchemaError("图册根对象必须是 JSON 对象")
    _require_fields(
        catalog,
        ("schema_version", "models", "categories", "appearance_dimensions", "accessories"),
        context="catalog",
    )
    if not str(catalog["schema_version"]).startswith(SCHEMA_VERSION):
        raise SchemaError(
            "图册 schema_version 不受支持",
            details={"schema_version": catalog["schema_version"]},
        )
    models = catalog["models"]
    categories = catalog["categories"]
    dimensions = catalog["appearance_dimensions"]
    accessories = catalog["accessories"]
    if not isinstance(models, dict) or not models:
        raise SchemaError("图册 models 必须是非空对象")
    if not isinstance(categories, dict) or not categories:
        raise SchemaError("图册 categories 必须是非空对象")
    for model_code, model_info in models.items():
        if not isinstance(model_code, str) or not model_code:
            raise SchemaError("图册 models 的机型代号必须是非空字符串")
        if not isinstance(model_info, dict):
            raise SchemaError(
                "图册机型条目必须是对象",
                details={"model_code": model_code},
            )
        _require_fields(
            model_info,
            ("aliases",),
            context=f"catalog.models[{model_code}]",
        )
        aliases = model_info["aliases"]
        if not isinstance(aliases, list) or not aliases:
            raise SchemaError(
                "图册机型别名必须是非空数组",
                details={"model_code": model_code},
            )
        if not all(isinstance(alias, str) and alias for alias in aliases):
            raise SchemaError(
                "图册机型别名必须是非空字符串",
                details={"model_code": model_code},
            )
    for category_code, category_info in categories.items():
        if not isinstance(category_code, str) or not category_code:
            raise SchemaError("图册部件类别代号必须是非空字符串")
        if not isinstance(category_info, dict):
            raise SchemaError(
                "图册部件类别条目必须是对象",
                details={"category_code": category_code},
            )
        _require_fields(
            category_info,
            ("name", "aliases"),
            context=f"catalog.categories[{category_code}]",
        )
        if not isinstance(category_info["name"], str) or not category_info["name"]:
            raise SchemaError(
                "图册部件类别名称必须是非空字符串",
                details={"category_code": category_code},
            )
        aliases = category_info["aliases"]
        if not isinstance(aliases, list) or not aliases:
            raise SchemaError(
                "图册部件类别别名必须是非空数组",
                details={"category_code": category_code},
            )
        if not all(isinstance(alias, str) and alias for alias in aliases):
            raise SchemaError(
                "图册部件类别别名必须是非空字符串",
                details={"category_code": category_code},
            )
    if not isinstance(dimensions, dict):
        raise SchemaError("图册 appearance_dimensions 必须是对象")
    _require_fields(
        dimensions,
        ("color_histogram", "shape_signature"),
        context="catalog.appearance_dimensions",
    )
    hist_dim = dimensions["color_histogram"]
    shape_dim = dimensions["shape_signature"]
    if not isinstance(hist_dim, int) or hist_dim <= 0:
        raise SchemaError("颜色直方图维度必须是正整数")
    if not isinstance(shape_dim, int) or shape_dim <= 0:
        raise SchemaError("形状签名维度必须是正整数")
    if not isinstance(accessories, list) or not accessories:
        raise SchemaError("图册 accessories 必须是非空数组")

    seen_ids: set[str] = set()
    for index, accessory in enumerate(accessories):
        context = f"catalog.accessories[{index}]"
        if not isinstance(accessory, dict):
            raise SchemaError(f"{context} 必须是对象")
        _require_fields(
            accessory,
            (
                "accessory_id",
                "name",
                "model_codes",
                "category_code",
                "keywords",
                "appearance",
            ),
            context=context,
        )
        accessory_id = accessory["accessory_id"]
        if not isinstance(accessory_id, str) or not accessory_id:
            raise SchemaError(f"{context}.accessory_id 必须是非空字符串")
        if accessory_id in seen_ids:
            raise SchemaError(
                "图册配件标识重复",
                details={"accessory_id": accessory_id},
            )
        seen_ids.add(accessory_id)
        if not isinstance(accessory["name"], str) or not accessory["name"]:
            raise SchemaError(f"{context}.name 必须是非空字符串")
        if not isinstance(accessory["model_codes"], list):
            raise SchemaError(f"{context}.model_codes 必须是数组")
        for model_code in accessory["model_codes"]:
            if not isinstance(model_code, str) or model_code not in models:
                raise SchemaError(
                    "图册配件引用悬空机型",
                    details={"accessory_id": accessory_id, "model_code": model_code},
                )
        category_code = accessory["category_code"]
        if not isinstance(category_code, str) or category_code not in categories:
            raise SchemaError(
                "图册配件引用悬空部件类别",
                details={"accessory_id": accessory_id, "category_code": category_code},
            )
        if not isinstance(accessory["keywords"], list):
            raise SchemaError(f"{context}.keywords 必须是数组")
        if not all(isinstance(item, str) and item for item in accessory["keywords"]):
            raise SchemaError(f"{context}.keywords 必须是非空字符串数组")
        appearance = accessory["appearance"]
        if not isinstance(appearance, dict):
            raise SchemaError(f"{context}.appearance 必须是对象")
        _require_fields(
            appearance,
            ("color_histogram", "shape_signature"),
            context=f"{context}.appearance",
        )
        _validate_vector(
            appearance["color_histogram"],
            context=f"{context}.appearance.color_histogram",
            expected_size=hist_dim,
        )
        _validate_vector(
            appearance["shape_signature"],
            context=f"{context}.appearance.shape_signature",
            expected_size=shape_dim,
        )
    return catalog


def load_catalog(path: str | Path) -> dict[str, Any]:
    return validate_catalog(_load_json(path))


def validate_snapshot(snapshot: Any, catalog: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        raise SchemaError("适配关系表快照根对象必须是 JSON 对象")
    _require_fields(
        snapshot,
        ("snapshot_version", "relations"),
        context="snapshot",
    )
    version = snapshot["snapshot_version"]
    if not isinstance(version, str) or not version:
        raise SchemaError("snapshot_version 必须是非空字符串")
    relations = snapshot["relations"]
    if not isinstance(relations, list) or not relations:
        raise SchemaError("快照 relations 必须是非空数组")

    model_codes = set(catalog["models"])
    category_codes = set(catalog["categories"])
    accessory_ids = {
        accessory["accessory_id"] for accessory in catalog["accessories"]
    }
    seen_relation_ids: set[str] = set()
    for index, relation in enumerate(relations):
        context = f"snapshot.relations[{index}]"
        if not isinstance(relation, dict):
            raise SchemaError(f"{context} 必须是对象")
        _require_fields(
            relation,
            (
                "relation_id",
                "model_code",
                "category_code",
                "accessory_id",
                "version_min",
                "version_max",
            ),
            context=context,
        )
        relation_id = relation["relation_id"]
        if not isinstance(relation_id, str) or not relation_id:
            raise SchemaError(f"{context}.relation_id 必须是非空字符串")
        if relation_id in seen_relation_ids:
            raise SchemaError(
                "适配记录标识重复",
                details={"relation_id": relation_id},
            )
        seen_relation_ids.add(relation_id)
        if relation["model_code"] not in model_codes:
            raise SchemaError(
                "适配记录引用悬空机型",
                details={
                    "relation_id": relation_id,
                    "model_code": relation["model_code"],
                },
            )
        if relation["category_code"] not in category_codes:
            raise SchemaError(
                "适配记录引用悬空部件类别",
                details={
                    "relation_id": relation_id,
                    "category_code": relation["category_code"],
                },
            )
        if relation["accessory_id"] not in accessory_ids:
            raise SchemaError(
                "适配记录引用悬空配件",
                details={
                    "relation_id": relation_id,
                    "accessory_id": relation["accessory_id"],
                },
            )
        for field_name in ("version_min", "version_max"):
            value = relation[field_name]
            if not _is_number(value) or not math.isfinite(float(value)):
                raise SchemaError(
                    f"{context}.{field_name} 必须是有限数值",
                    details={"relation_id": relation_id, "field": field_name},
                )
        if float(relation["version_min"]) > float(relation["version_max"]):
            raise SchemaError(
                "适配记录版本区间下界大于上界",
                details={"relation_id": relation_id},
            )
    return snapshot


def load_snapshot(path: str | Path, catalog: dict[str, Any]) -> dict[str, Any]:
    return validate_snapshot(_load_json(path), catalog)


def snapshot_fingerprint(snapshot: dict[str, Any]) -> str:
    payload = {
        "snapshot_version": snapshot.get("snapshot_version"),
        "relations": snapshot.get("relations", []),
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_appearance(
    appearance: Any,
    *,
    expected_hist_dim: int | None = None,
    expected_shape_dim: int | None = None,
) -> dict[str, list[float]]:
    if not isinstance(appearance, dict):
        raise SchemaError("外观签名必须是对象")
    _require_fields(
        appearance,
        ("color_histogram", "shape_signature"),
        context="appearance",
    )
    hist = _validate_vector(
        appearance["color_histogram"],
        context="appearance.color_histogram",
        expected_size=expected_hist_dim,
    )
    shape = _validate_vector(
        appearance["shape_signature"],
        context="appearance.shape_signature",
        expected_size=expected_shape_dim,
    )
    # Keep the local names useful in tracebacks for callers that log dimensions.
    return {
        "color_histogram": [float(value) for value in appearance["color_histogram"]],
        "shape_signature": [float(value) for value in appearance["shape_signature"]],
    }


def load_work_orders(path: str | Path) -> list[dict[str, Any]]:
    payload = _load_json(path)
    if isinstance(payload, dict):
        orders = payload.get("orders")
    else:
        orders = payload
    if not isinstance(orders, list) or not orders:
        raise SchemaError("工单文件必须包含非空 orders 数组")
    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, order in enumerate(orders):
        context = f"work_orders[{index}]"
        if not isinstance(order, dict):
            raise SchemaError(f"{context} 必须是对象")
        _require_fields(order, ("order_id", "description"), context=context)
        order_id = order["order_id"]
        if not isinstance(order_id, str) or not order_id:
            raise SchemaError(f"{context}.order_id 必须是非空字符串")
        if order_id in seen_ids:
            raise SchemaError("工单标识重复", details={"order_id": order_id})
        seen_ids.add(order_id)
        if not isinstance(order["description"], str):
            raise SchemaError(f"{context}.description 必须是字符串")
        normalized.append(order)
    return normalized


def load_relevance_samples(path: str | Path) -> list[dict[str, Any]]:
    payload = _load_json(path)
    if isinstance(payload, dict):
        samples = payload.get("samples")
    else:
        samples = payload
    if not isinstance(samples, list) or not samples:
        raise SchemaError("相关性样本文件必须包含非空 samples 数组")
    for index, sample in enumerate(samples):
        if not isinstance(sample, dict):
            raise SchemaError(f"relevance.samples[{index}] 必须是对象")
        _require_fields(
            sample,
            ("sample_id", "order_id", "expected"),
            context=f"relevance.samples[{index}]",
        )
        if not isinstance(sample["expected"], dict):
            raise SchemaError(f"relevance.samples[{index}].expected 必须是对象")
    return samples
