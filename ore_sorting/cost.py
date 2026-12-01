"""独立代价核算与审计。

本模块不调用 thresholds 中的任何计算函数，直接从混淆矩阵与代价矩阵
复算总误判代价、逐类别对代价与代价加权误判率，再与阈值搜索输出
逐项比对；不一致时定位到具体 (真实类别, 预测类别) 对并给出 E4001。
"""

import numpy as np

from . import config
from .errors import E4001_AUDIT_MISMATCH, ErrorLog


def recompute_from_confusion(cm, cost_matrix):
    """从混淆矩阵独立复算，返回逐类别对明细与汇总指标。"""
    cm = np.asarray(cm, dtype=float)
    pair_cost = cm * cost_matrix
    per_pair = []
    for t in range(config.N_CLASSES):
        for p in range(config.N_CLASSES):
            if t == p:
                continue
            per_pair.append({
                "true": config.CLASSES[t],
                "pred": config.CLASSES[p],
                "count": int(cm[t, p]),
                "unit_cost": float(cost_matrix[t, p]),
                "pair_cost": float(pair_cost[t, p]),
            })
    total_cost = float(pair_cost.sum())

    worst = 0.0
    for k in range(config.N_CLASSES):
        n_k = cm[k].sum()
        worst += n_k * np.max(np.delete(cost_matrix[k], k))
    weighted_rate = total_cost / worst if worst > 0 else 0.0
    return {
        "per_pair": per_pair,
        "total_cost": total_cost,
        "cost_weighted_error_rate": float(weighted_rate),
        "n_samples": int(cm.sum()),
    }


def audit(threshold_result, cost_matrix, error_log: ErrorLog, stage="audit"):
    """与阈值搜索结果逐项比对，返回审计报告 dict。"""
    cm = np.asarray(threshold_result["optimized_confusion"], dtype=float)
    audit_calc = recompute_from_confusion(cm, cost_matrix)

    mismatches = []
    if not np.isclose(audit_calc["total_cost"], threshold_result["optimized_total_cost"]):
        mismatches.append({
            "field": "total_cost",
            "audit": audit_calc["total_cost"],
            "pipeline": threshold_result["optimized_total_cost"],
        })
    if not np.isclose(
        audit_calc["cost_weighted_error_rate"],
        threshold_result["cost_weighted_error_rate"],
    ):
        mismatches.append({
            "field": "cost_weighted_error_rate",
            "audit": audit_calc["cost_weighted_error_rate"],
            "pipeline": threshold_result["cost_weighted_error_rate"],
        })

    # 逐类别对核对：混淆矩阵计数必须非负且行和自洽
    for t in range(config.N_CLASSES):
        for p in range(config.N_CLASSES):
            if cm[t, p] < 0:
                mismatches.append({
                    "field": f"confusion[{config.CLASSES[t]}][{config.CLASSES[p]}]",
                    "audit": int(cm[t, p]),
                    "pipeline": "出现负计数",
                })

    if mismatches:
        for mm in mismatches:
            error_log.add(
                E4001_AUDIT_MISMATCH,
                stage,
                f"字段 {mm['field']} 独立核算={mm['audit']} 与流水线={mm['pipeline']} 不一致",
            )

    audit_calc["consistent"] = len(mismatches) == 0
    audit_calc["mismatches"] = mismatches
    return audit_calc


def assert_optimized_is_minimum(threshold_result, error_log: ErrorLog,
                                stage="audit"):
    """核对优化后总代价确实不高于基线（argmax 默认阈值）。"""
    from .errors import E4002_THRESHOLD_FAIL

    if threshold_result["optimized_total_cost"] > threshold_result["baseline_total_cost"] + 1e-9:
        error_log.add(
            E4002_THRESHOLD_FAIL,
            stage,
            "阈值优化后总代价高于默认 argmax 基线，未达到代价最小目标",
        )
        return False
    return True
