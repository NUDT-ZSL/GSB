"""独立真值参考实现。

刻意只使用 Python 标准库（math/sorted），不导入 NumPy 与引擎代码，
作为验收时的“内嵌分数真值” oracle：对同一 canonical case 独立重算
统计量、归一化、贡献分量、融合分、复合排序、排名差值与截断裁决。
"""
from __future__ import annotations

import math
from typing import Any


def format_score(value: float, digits: int = 10) -> str:
    if value is None:
        return "-"
    return f"{float(value):.{digits}f}".rstrip("0").rstrip(".")


def reference_case(case: dict) -> dict[str, Any]:
    metrics: list[str] = list(case["metrics"])
    ids: list[str] = list(
        case.get("candidate_ids")
        or [candidate["candidate_id"] for candidate in case["candidates"]]
    )
    n = len(ids)
    k = int(case["k"])
    weights: dict[str, float] = dict(case["weights"])

    stats: dict[str, dict] = {}
    normalized: list[list[float]] = [[0.0 for _ in metrics] for _ in range(n)]
    for j, metric in enumerate(metrics):
        values = [float(v) for v in case["scores"][metric]]
        low = min(values)
        high = max(values)
        span = high - low
        mean = math.fsum(values) / n
        variance_pop = math.fsum((x - mean) ** 2 for x in values) / n
        variance_sample = math.fsum((x - mean) ** 2 for x in values) / (n - 1) if n > 1 else 0.0
        degenerate = low == high
        stats[metric] = {
            "min": low,
            "max": high,
            "mean": mean,
            "range": span,
            "std": math.sqrt(variance_pop),
            "std_sample": math.sqrt(variance_sample),
            "degenerate": degenerate,
            "count": n,
        }
        for i, value in enumerate(values):
            normalized[i][j] = 0.5 if degenerate else (value - low) / span

    entries: list[dict] = []
    for i, candidate_id in enumerate(ids):
        contributions = {
            metric: float(weights[metric]) * normalized[i][j]
            for j, metric in enumerate(metrics)
        }
        fused = math.fsum(contributions.values())
        entries.append(
            {
                "candidate_id": candidate_id,
                "input_index": i,
                "normalized": {metric: normalized[i][j] for j, metric in enumerate(metrics)},
                "contributions": contributions,
                "fused_score": fused,
            }
        )

    order = sorted(range(n), key=lambda i: (-entries[i]["fused_score"], ids[i]))
    order_ids = [ids[i] for i in order]

    ranked: list[dict] = []
    for rank, index in enumerate(order, start=1):
        entry = entries[index]
        previous_fused = entries[order[rank - 2]]["fused_score"] if rank >= 2 else None
        ranked.append(
            {
                "rank": rank,
                "candidate_id": entry["candidate_id"],
                "input_index": entry["input_index"],
                "fused_score": entry["fused_score"],
                "delta_from_previous": (
                    None if previous_fused is None else previous_fused - entry["fused_score"]
                ),
                "normalized": entry["normalized"],
                "contributions": entry["contributions"],
            }
        )

    cutoff_score = entries[order[k - 1]]["fused_score"]
    rank_of = {candidate_id: rank for rank, candidate_id in enumerate(order_ids, start=1)}
    tie_group_ids = [
        ids[index] for index in order if entries[index]["fused_score"] == cutoff_score
    ]
    selected_ids = order_ids[:k]
    boundary_ids = [cid for cid in tie_group_ids if rank_of[cid] > k]
    selected_tie_count = sum(1 for cid in tie_group_ids if rank_of[cid] <= k)

    if boundary_ids:
        conflict_level = "tie_truncation"
    elif len(tie_group_ids) > 1:
        conflict_level = "tie_selected_only"
    else:
        conflict_level = "no_tie"

    gap_k_k1 = (
        cutoff_score - entries[order[k]]["fused_score"] if k < n else None
    )

    return {
        "case_id": case.get("case_id"),
        "k": k,
        "candidate_count": n,
        "stats": stats,
        "ranked": ranked,
        "order_ids": order_ids,
        "cutoff_rank": k,
        "cutoff_candidate_id": order_ids[k - 1],
        "cutoff_score": cutoff_score,
        "gap_between_k_and_k1": gap_k_k1,
        "tie_group_ids": tie_group_ids,
        "tie_group_size": len(tie_group_ids),
        "selected_tie_count": selected_tie_count,
        "selected_ids": selected_ids,
        "boundary_ids": boundary_ids,
        "conflict_level": conflict_level,
    }
