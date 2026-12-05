"""阶段 4：NumPy 加权聚合内核。

对有效更新集合 U={(v_i, w_i)} 计算样本权重加权平均：
    W = Σ w_i ;  v_bar = Σ w_i * v_i / W

当有效集合为空或 W <= 0 时，返回显式 empty 结果（vector=None），
绝不返回零向量冒充聚合结果。
"""

from __future__ import annotations

import numpy as np

from .model import AggregateResult


def weighted_aggregate(
    round_idx: int,
    stage: str,
    updates: list[tuple[str, list[float], int]],
) -> AggregateResult:
    """updates 元素为 (station_id, vector, sample_weight)。"""
    valid = [(sid, vec, int(w)) for sid, vec, w in updates if vec is not None]
    total_weight = sum(w for _, _, w in valid)

    if not valid:
        return AggregateResult(
            round_idx=round_idx, stage=stage, empty=True,
            empty_reason="no_effective_updates",
            total_weight=0, contributing_station_ids=[], vector=None,
        )
    if total_weight <= 0:
        return AggregateResult(
            round_idx=round_idx, stage=stage, empty=True,
            empty_reason="zero_total_weight",
            total_weight=total_weight,
            contributing_station_ids=[sid for sid, _, _ in valid],
            vector=None,
        )

    matrix = np.asarray([vec for _, vec, _ in valid], dtype=np.float64)
    weights = np.asarray([w for _, _, w in valid], dtype=np.float64)
    aggregated = (matrix * weights[:, None]).sum(axis=0) / weights.sum()
    return AggregateResult(
        round_idx=round_idx,
        stage=stage,
        empty=False,
        empty_reason=None,
        total_weight=int(total_weight),
        contributing_station_ids=[sid for sid, _, _ in valid],
        vector=[float(x) for x in aggregated.tolist()],
    )


def vector_norm(vector: list[float]) -> float:
    return float(np.linalg.norm(np.asarray(vector, dtype=np.float64)))
