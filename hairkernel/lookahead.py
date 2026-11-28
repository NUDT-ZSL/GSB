"""操作序列未完成时的前瞻推演与参数允许区间。

对当前状态施加全部剩余操作，先得到“按现状继续做”的预测终态；对其中
未达标维度，定位仍可调整的剩余指令并反解参数闭区间。已经可达时只给
可达结论，不罗列区间（要求 5）。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, List, Optional, Sequence

from .engine import apply_operation
from .matching import (
    evaluate_all_strands,
    overall_contour,
)
from .models import (
    OP_CUT,
    OP_DYE,
    OP_PERM,
    Operation,
    Project,
    Strand,
)


def _is_valid(operation: Operation, strand_ids: Sequence[str]) -> bool:
    """轻量校验，用于前瞻时识别会被引擎拒绝的越界指令。"""

    if operation.strand_id not in strand_ids:
        return False
    if operation.kind == OP_CUT:
        return operation.cut_amount_mm >= 0
    if operation.kind == OP_PERM:
        return operation.target_radius_mm >= 0
    if operation.kind == OP_DYE:
        return all(0 <= channel <= 255 for channel in operation.color)
    return False


def simulate(strands: Sequence[Strand], operations: Sequence[Operation]) -> List[Strand]:
    """从给定状态推演一段操作后的发丝状态。"""

    current = list(strands)
    for operation in operations:
        current = apply_operation(current, operation)
    return current


def _failed_dimensions(evaluation: Dict[str, Any]) -> List[str]:
    return [
        name
        for name, detail in evaluation["dimensions"].items()
        if not detail["passed"]
    ]


def _last_operation(
    operations: Sequence[Operation], strand_id: str, kind: str
) -> Optional[Operation]:
    matches = [
        operation
        for operation in operations
        if operation.strand_id == strand_id and operation.kind == kind
    ]
    return matches[-1] if matches else None


def _state_before_operation(
    strands: Sequence[Strand],
    operations: Sequence[Operation],
    target_index: int,
) -> List[Strand]:
    """计算剩余序列中某条操作执行前的状态。"""

    current = list(strands)
    for operation in operations:
        if operation.index == target_index:
            return current
        current = apply_operation(current, operation)
    return current


def _adjustment_for_dimension(
    project: Project,
    current_strands: Sequence[Strand],
    remaining: Sequence[Operation],
    strand_id: str,
    dimension: str,
    evaluation: Dict[str, Any],
) -> Dict[str, Any]:
    """为单个未达标维度反解剩余操作的参数允许闭区间。"""

    detail = evaluation["dimensions"][dimension]

    if dimension == "length_mm":
        last_cut = _last_operation(remaining, strand_id, OP_CUT)
        if last_cut is None:
            return {
                "strand_id": strand_id,
                "dimension": dimension,
                "status": "no_remaining_operation",
                "message": "剩余操作中没有该发丝的剪发指令，需回退并修改已执行步骤",
                "actual": detail["actual"],
                "target": detail["target"],
                "allowed_interval": None,
                "op_index": None,
            }
        before = _state_before_operation(current_strands, remaining, last_cut.index)
        before_length = next(
            strand.length_mm for strand in before if strand.id == strand_id
        )
        lower_cut = max(0, before_length - detail["upper_bound"])
        upper_cut = max(0, before_length - detail["lower_bound"])
        return {
            "strand_id": strand_id,
            "dimension": dimension,
            "status": "adjustable",
            "op_index": last_cut.index,
            "current_param": last_cut.cut_amount_mm,
            "param_name": "cut_amount_mm",
            "allowed_interval": [lower_cut, upper_cut],
            "actual": detail["actual"],
            "target": detail["target"],
        }

    if dimension == "curl_radius_mm":
        last_perm = _last_operation(remaining, strand_id, OP_PERM)
        if last_perm is None:
            return {
                "strand_id": strand_id,
                "dimension": dimension,
                "status": "no_remaining_operation",
                "message": "剩余操作中没有该发丝的烫发指令，需回退并修改已执行步骤",
                "actual": detail["actual"],
                "target": detail["target"],
                "allowed_interval": None,
                "op_index": None,
            }
        return {
            "strand_id": strand_id,
            "dimension": dimension,
            "status": "adjustable",
            "op_index": last_perm.index,
            "current_param": last_perm.target_radius_mm,
            "param_name": "target_radius_mm",
            "allowed_interval": [detail["lower_bound"], detail["upper_bound"]],
            "actual": detail["actual"],
            "target": detail["target"],
        }

    last_dye = _last_operation(remaining, strand_id, OP_DYE)
    if last_dye is None:
        return {
            "strand_id": strand_id,
            "dimension": dimension,
            "status": "no_remaining_operation",
            "message": "剩余操作中没有该发丝的染发指令，需回退并修改已执行步骤",
            "actual": detail["actual"],
            "target": detail["target"],
            "allowed_interval": None,
            "op_index": None,
        }
    return {
        "strand_id": strand_id,
        "dimension": dimension,
        "status": "adjustable",
        "op_index": last_dye.index,
        "current_param": list(last_dye.color),
        "param_name": "color",
        "allowed_interval": [
            [detail["lower_bound"][channel], detail["upper_bound"][channel]]
            for channel in range(3)
        ],
        "actual": detail["actual"],
        "target": detail["target"],
    }


def _apply_adjustments(
    operations: Sequence[Operation], adjustments: Sequence[Dict[str, Any]]
) -> List[Operation]:
    """按允许区间下界（最保守修改）生成一份修正操作序列。"""

    by_index: Dict[int, Dict[str, Any]] = {}
    for adjustment in adjustments:
        if adjustment["status"] != "adjustable":
            continue
        by_index[adjustment["op_index"]] = adjustment

    corrected: List[Operation] = []
    for operation in operations:
        adjustment = by_index.get(operation.index)
        if adjustment is None:
            corrected.append(operation)
            continue
        interval = adjustment["allowed_interval"]
        if operation.kind == OP_CUT:
            corrected.append(replace(operation, cut_amount_mm=int(interval[0])))
        elif operation.kind == OP_PERM:
            corrected.append(replace(operation, target_radius_mm=int(interval[0])))
        else:
            corrected.append(
                replace(operation, color=[int(pair[0]) for pair in interval])
            )
    return corrected


def lookahead(
    project: Project,
    current_strands: Sequence[Strand],
    executed_count: int,
) -> Dict[str, Any]:
    """前瞻剩余操作，判断最终可达性并给出必要的参数区间。"""

    remaining = list(project.operations[executed_count:])
    strand_ids = [strand.id for strand in current_strands]
    valid_remaining = [
        operation for operation in remaining if _is_valid(operation, strand_ids)
    ]
    invalid_remaining = [
        operation for operation in remaining if not _is_valid(operation, strand_ids)
    ]
    projected = simulate(current_strands, valid_remaining)
    projected_checks = evaluate_all_strands(projected, project.target)
    failed = [item for item in projected_checks if not item["passed"]]

    contour = overall_contour(project, projected)
    contour_reachable = (
        contour["area_within_tolerance"] and contour["offset_within_tolerance"]
    )
    reachable = not failed and contour_reachable

    result: Dict[str, Any] = {
        "executed_count": executed_count,
        "remaining_op_indices": [operation.index for operation in remaining],
        "valid_remaining_op_indices": [
            operation.index for operation in valid_remaining
        ],
        "rejected_remaining_op_indices": [
            operation.index for operation in invalid_remaining
        ],
        "reachable": reachable,
        "projected_failed_strands": [
            {
                "strand_id": item["strand_id"],
                "name": item["name"],
                "failed_dimensions": _failed_dimensions(item),
            }
            for item in failed
        ],
        "projected_contour": {
            "area_difference_mm2": contour["area_difference_mm2"],
            "max_point_offset_mm": contour["max_point_offset_mm"],
            "within_tolerance": contour_reachable,
        },
    }

    if reachable:
        result["conclusion"] = "按当前剩余操作可达成目标发型，无需调整参数"
        result["adjustments"] = []
        result["corrected_plan"] = []
        result["corrected_plan_verifies"] = True
        return result

    adjustments: List[Dict[str, Any]] = []
    for item in failed:
        for dimension in _failed_dimensions(item):
            adjustments.append(
                _adjustment_for_dimension(
                    project,
                    current_strands,
                    remaining,
                    item["strand_id"],
                    dimension,
                    item,
                )
            )

    adjustable = [item for item in adjustments if item["status"] == "adjustable"]
    blocked = [item for item in adjustments if item["status"] != "adjustable"]
    corrected_operations = _apply_adjustments(valid_remaining, adjustable)
    corrected_state = simulate(current_strands, corrected_operations)
    corrected_checks = evaluate_all_strands(corrected_state, project.target)
    corrected_contour = overall_contour(project, corrected_state)
    corrected_ok = (
        all(item["passed"] for item in corrected_checks)
        and corrected_contour["area_within_tolerance"]
        and corrected_contour["offset_within_tolerance"]
        and not blocked
    )

    result["conclusion"] = (
        "按当前剩余操作无法达成目标发型，需按下述区间调整；"
        "存在无法仅靠剩余操作修复的维度时还需回退已执行步骤"
    )
    result["adjustments"] = adjustments
    result["blocked_dimensions"] = blocked
    result["corrected_plan"] = [
        operation.to_dict() for operation in corrected_operations
    ]
    result["corrected_plan_verifies"] = corrected_ok
    return result
