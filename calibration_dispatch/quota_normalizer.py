"""配额声明归一器。

把多份仪器配额声明（可能使用不同权重刻度、不同块数单位）归一为统一的
租户模型：

- 权重统一为正整数 ``normalized_weight``；
- 保障/上限统一换算为块数 ``guarantee_blocks / cap_blocks``；
- 校验 ``weight > 0`` 且为整数刻度可精确归一、``guarantee <= cap``；
- 违反约束的声明按声明自带的修正规则裁剪，进入 ``corrections`` 清单，
  记录原值、修正值与所依据约束；未修正声明原样保留（原始文件不改动）。

同一仪器可有多份带 ``valid_from_round`` 的声明版本，调度器按逻辑轮次
选取当前生效版本。
"""

from __future__ import annotations

from typing import Any


BLOCK_UNIT_FACTORS = {
    # 以“块”为基准单位
    "blocks": 1,
    "block": 1,
    "块": 1,
    # 一个条带 = stripe_width_blocks 个块（由调用方注入宽度）
    "stripes": None,  # 运行时按 stripe_width_blocks 填充
    "stripe": None,
    "条带": None,
    # 字节类单位按 block_size_bytes 换算为块
    "kib": None,
    "kibibyte": None,
    "mib": None,
    "mebibyte": None,
    "kb": None,
    "mb": None,
}


class QuotaValidationError(ValueError):
    """声明无法按任何规则归一（保留给结构性错误）。"""


def _unit_to_blocks(value: float, unit: str, stripe_width: int, block_bytes: int) -> int:
    """把带单位的配额值换算为整数块数；要求换算结果为整数。"""
    unit_key = str(unit).strip().lower()
    if unit_key in ("blocks", "block", "块"):
        factor: float = 1.0
    elif unit_key in ("stripes", "stripe", "条带"):
        factor = float(stripe_width)
    elif unit_key in ("kib", "kibibyte"):
        factor = 1024.0 / block_bytes
    elif unit_key in ("mib", "mebibyte"):
        factor = 1024.0 * 1024.0 / block_bytes
    elif unit_key == "kb":
        factor = 1000.0 / block_bytes
    elif unit_key == "mb":
        factor = 1000.0 * 1000.0 / block_bytes
    else:
        raise QuotaValidationError(f"unknown block unit: {unit!r}")
    blocks = value * factor
    if abs(blocks - round(blocks)) > 1e-9:
        raise QuotaValidationError(
            f"unit conversion {value} {unit} -> {blocks} blocks is not integral"
        )
    return int(round(blocks))


def _normalize_weight(raw_weight: Any, weight_scale: Any) -> tuple[int, dict[str, Any] | None]:
    """把权重按 ``weight_scale`` 刻度归一为正整数。

    返回 ``(canonical_weight, correction_or_none)``。刻度换算必须精确得到
    整数；否则按 ``round_then_clamp_positive`` 规则修正。
    """
    scale = int(weight_scale) if weight_scale is not None else 1
    if scale <= 0:
        scale = 1
    if isinstance(raw_weight, bool):
        raw_value: float = int(raw_weight)
    elif isinstance(raw_weight, (int, float)):
        raw_value = float(raw_weight)
    else:
        raw_value = float(str(raw_weight).strip())

    quotient = raw_value / scale
    exact_integer = abs(quotient - round(quotient)) < 1e-9
    if exact_integer:
        canonical = int(round(quotient))
        if canonical >= 1:
            return canonical, None
        corrected = 1
        return corrected, {
            "field": "weight",
            "original": {"value": raw_weight, "weight_scale": weight_scale},
            "corrected": corrected,
            "constraint": "权重必须为正整数（归一后 weight >= 1）",
            "rule": "clamp_positive_integer",
        }
    # 非整数刻度结果：四舍五入后再裁剪到至少 1
    corrected = max(1, int(round(quotient)))
    return corrected, {
        "field": "weight",
        "original": {"value": raw_weight, "weight_scale": weight_scale},
        "corrected": corrected,
        "constraint": "权重按刻度归一后必须为正整数",
        "rule": "round_half_up_then_clamp_positive",
    }


def normalize_declaration(
    declaration: dict[str, Any],
    stripe_width_blocks: int,
    block_size_bytes: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """归一单份声明，返回 ``(tenant_version, corrections)``。

    修正规则取自声明的 ``correction_policy``（缺省使用内置裁剪规则）。
    """
    corrections: list[dict[str, Any]] = []
    declaration_id = str(declaration.get("declaration_id") or f"Q-{declaration.get('instrument_id')}")
    instrument_id = str(declaration["instrument_id"])
    policy = declaration.get("correction_policy") or {}

    weight, weight_correction = _normalize_weight(
        declaration.get("weight", 1), declaration.get("weight_scale", 1)
    )
    if weight_correction is not None:
        weight_correction["declaration_id"] = declaration_id
        weight_correction["instrument_id"] = instrument_id
        if policy.get("weight_violation"):
            weight_correction["rule"] = str(policy["weight_violation"])
        corrections.append(weight_correction)

    guarantee_spec = declaration["guarantee"]
    cap_spec = declaration["cap"]
    guarantee_blocks = _unit_to_blocks(
        guarantee_spec["value"], guarantee_spec.get("unit", "blocks"),
        stripe_width_blocks, block_size_bytes,
    )
    cap_blocks = _unit_to_blocks(
        cap_spec["value"], cap_spec.get("unit", "blocks"),
        stripe_width_blocks, block_size_bytes,
    )

    if guarantee_blocks < 0:
        original = guarantee_blocks
        guarantee_blocks = 0
        corrections.append(
            {
                "declaration_id": declaration_id,
                "instrument_id": instrument_id,
                "field": "guarantee",
                "original": {"value": guarantee_spec["value"], "unit": guarantee_spec.get("unit", "blocks"),
                              "blocks": original},
                "corrected": {"value": 0, "unit": "blocks"},
                "constraint": "保障份额不得为负",
                "rule": str(policy.get("negative_guarantee", "clamp_guarantee_to_zero")),
            }
        )

    if guarantee_blocks > cap_blocks:
        corrections.append(
            {
                "declaration_id": declaration_id,
                "instrument_id": instrument_id,
                "field": "guarantee",
                "original": {
                    "value": guarantee_spec["value"],
                    "unit": guarantee_spec.get("unit", "blocks"),
                    "blocks": guarantee_blocks,
                },
                "corrected": {"value": cap_blocks, "unit": "blocks"},
                "constraint": f"保障份额 {guarantee_blocks} 块不得超过上限 {cap_blocks} 块",
                "rule": str(policy.get("guarantee_over_cap", "clamp_guarantee_to_cap")),
            }
        )
        guarantee_blocks = cap_blocks

    version = {
        "declaration_id": declaration_id,
        "instrument_id": instrument_id,
        "valid_from_round": int(declaration.get("valid_from_round", 1)),
        "declared_at_logical_round": int(declaration.get("declared_at_logical_round", 1)),
        "weight_raw": declaration.get("weight", 1),
        "weight_scale": int(declaration.get("weight_scale", 1)),
        "normalized_weight": int(weight),
        "guarantee_blocks": int(guarantee_blocks),
        "cap_blocks": int(cap_blocks),
        "units_trace": {
            "guarantee_original": guarantee_spec,
            "cap_original": cap_spec,
            "stripe_width_blocks": stripe_width_blocks,
            "block_size_bytes": block_size_bytes,
        },
        "corrected_fields": [c["field"] for c in corrections if c["declaration_id"] == declaration_id],
    }
    return version, corrections


def normalize_declarations(
    declarations: list[dict[str, Any]],
    stripe_width_blocks: int,
    block_size_bytes: int,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """归一全部声明。

    返回 ``(tenant_versions, corrections)``：
    ``tenant_versions`` 按仪器编号分组、按 ``valid_from_round`` 升序的版本列表。
    """
    tenant_versions: dict[str, list[dict[str, Any]]] = {}
    corrections: list[dict[str, Any]] = []
    for declaration in declarations:
        version, decl_corrections = normalize_declaration(
            declaration, stripe_width_blocks, block_size_bytes
        )
        tenant_versions.setdefault(version["instrument_id"], []).append(version)
        corrections.extend(decl_corrections)
    for versions in tenant_versions.values():
        versions.sort(key=lambda v: (v["valid_from_round"], v["declared_at_logical_round"], v["declaration_id"]))
    corrections.sort(key=lambda c: (c["instrument_id"], c["declaration_id"], c["field"]))
    return tenant_versions, corrections


def tenant_at_round(
    tenant_versions: dict[str, list[dict[str, Any]]], instrument_id: str, round_no: int
) -> dict[str, Any] | None:
    """选取某仪器在指定逻辑轮次生效的最新归一版本。"""
    versions = tenant_versions.get(instrument_id)
    if not versions:
        return None
    active = [v for v in versions if v["valid_from_round"] <= round_no]
    if not active:
        return None
    return active[-1]
