"""合并结果的逐对象、逐字段顺序无关比对。"""

from __future__ import annotations

from typing import Any

from .schema import canonical_json

MISSING = object()


def field_matrix(result: dict[str, Any]) -> dict[tuple[str, str, str], Any]:
    """提取 ``(样地, 物种, 字段) -> 合并值`` 的扁平矩阵。"""
    matrix: dict[tuple[str, str, str], Any] = {}
    for record in result.get("merged_records", []):
        for field_name, value in record.get("values", {}).items():
            matrix[(record["plot_id"], record["species_id"], field_name)] = value
    return matrix


def first_field_difference(
    left: dict[str, Any] | dict[tuple[str, str, str], Any],
    right: dict[str, Any] | dict[tuple[str, str, str], Any],
) -> dict[str, Any] | None:
    """按样地、物种、字段名排序后返回第一个不一致字段。"""
    left_matrix = left if "merged_records" not in left else field_matrix(left)  # type: ignore[arg-type]
    right_matrix = right if "merged_records" not in right else field_matrix(right)  # type: ignore[arg-type]
    keys = sorted(set(left_matrix) | set(right_matrix))
    for plot_id, species_id, field_name in keys:
        left_value = left_matrix.get((plot_id, species_id, field_name), MISSING)
        right_value = right_matrix.get((plot_id, species_id, field_name), MISSING)
        if left_value != right_value:
            return {
                "plot_id": plot_id,
                "species_id": species_id,
                "field_name": field_name,
                "left_value": None if left_value is MISSING else left_value,
                "right_value": None if right_value is MISSING else right_value,
                "left_present": left_value is not MISSING,
                "right_present": right_value is not MISSING,
            }
    return None


def conflict_signature(result: dict[str, Any]) -> list[tuple[Any, ...]]:
    """提取冲突清单的稳定业务签名，忽略重放顺序相关的审计上下文。"""
    signature: list[tuple[Any, ...]] = []
    for conflict in sorted(
        result.get("field_conflicts", []),
        key=lambda item: (item["plot_id"], item["species_id"], item["field_name"]),
    ):
        candidates = tuple(
            sorted(
                (
                    canonical_json(candidate.get("value")),
                    candidate.get("site_id"),
                    candidate.get("entry_id"),
                    str(candidate.get("logical_time")),
                    canonical_json(candidate.get("version_vector") or {}),
                )
                for candidate in conflict.get("candidates", [])
            )
        )
        signature.append(
            (
                conflict["plot_id"],
                conflict["species_id"],
                conflict["field_name"],
                conflict.get("status"),
                candidates,
            )
        )
    return signature


def compare_order_runs(runs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """比对多个重放顺序；返回每个非基准顺序的首个字段差异。"""
    names = list(runs)
    baseline_name = names[0]
    baseline = runs[baseline_name]
    report: dict[str, Any] = {"baseline_order": baseline_name, "identical": True, "orders": {}}
    for order_name, result in runs.items():
        if order_name == baseline_name:
            report["orders"][order_name] = {"identical": True, "first_difference": None}
            continue
        difference = first_field_difference(baseline, result)
        conflicts_equal = conflict_signature(baseline) == conflict_signature(result)
        order_report = {
            "identical": difference is None and conflicts_equal,
            "first_difference": difference,
            "conflict_signature_identical": conflicts_equal,
        }
        report["orders"][order_name] = order_report
        if not order_report["identical"]:
            report["identical"] = False
    return report
