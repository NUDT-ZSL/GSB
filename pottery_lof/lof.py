"""Group-wise k-NN, reachability distance, local reachability density and LOF.

For every shard the module keeps the full auditable neighborhood evidence:
neighbor ids, raw distances, reachability distances, neighbor LRD and the
per-neighbor density ratio ``lrd(neighbor) / lrd(self)`` whose mean is the
LOF score (requirement 2).  A single shard failing numerically is quarantined
as an anomaly without touching the rest of its group (requirement 8).
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .distances import deterministic_neighbor_order, mixed_distance_matrix
from .encoding import FeatureBundle
from .errors import Code


@dataclass
class GroupLofResult:
    group_key: str
    positions: list[int]
    k_requested: int
    k_effective: int
    evidence: list[dict[str, Any]] = field(default_factory=list)
    anomalies: list[dict[str, Any]] = field(default_factory=list)
    lof_by_pos: dict[int, float] = field(default_factory=dict)
    nn_distance_by_pos: dict[int, float] = field(default_factory=dict)


def _anomaly(bundle: FeatureBundle, pos: int, code: str, reason: str) -> dict[str, Any]:
    return {
        "raw_id": bundle.row_ids[pos],
        "line": bundle.row_lines[pos],
        "group": bundle.group_keys[pos],
        "code": code,
        "reason": reason,
    }


def compute_group_lof(
    group_key: str,
    positions: list[int],
    bundle: FeatureBundle,
    params: dict[str, Any],
) -> GroupLofResult:
    k_requested = int(params["k"])
    distance_cfg = params.get("distance", {})
    eps = float(distance_cfg.get("eps", 1e-12))

    result = GroupLofResult(
        group_key=group_key,
        positions=list(positions),
        k_requested=k_requested,
        k_effective=0,
    )
    n_group = len(positions)

    if n_group < 2:
        for pos in positions:
            result.anomalies.append(
                _anomaly(
                    bundle,
                    pos,
                    Code.NO_NEIGHBORS,
                    f"组 [{group_key}] 仅 {n_group} 个陶片，无法构造 k 近邻",
                )
            )
        return result

    k_effective = max(1, min(k_requested, n_group - 1))
    result.k_effective = k_effective

    try:
        sub_matrix = bundle.matrix[np.asarray(positions, dtype=int)]
        column_kinds = [col["kind"] for col in bundle.columns]
        dist = mixed_distance_matrix(
            sub_matrix,
            column_kinds,
            categorical_weight=float(distance_cfg.get("categorical_weight", 1.0)),
            numeric_weight=float(distance_cfg.get("numeric_weight", 1.0)),
            metric=str(distance_cfg.get("metric", "mixed_weighted")),
        )
        np.fill_diagonal(dist, np.inf)

        knn = np.zeros((n_group, k_effective), dtype=np.int64)
        for i in range(n_group):
            knn[i] = deterministic_neighbor_order(dist[i], k_effective)

        k_dist = dist[np.arange(n_group), knn[:, -1]]
        reach = np.zeros((n_group, k_effective), dtype=np.float64)
        for i in range(n_group):
            for m in range(k_effective):
                neighbor = int(knn[i, m])
                reach[i, m] = max(float(k_dist[neighbor]), float(dist[i, neighbor]))

        reach_sum = reach.sum(axis=1)
        lrd = k_effective / (reach_sum + eps)

        for i in range(n_group):
            pos = positions[i]
            shard_id = bundle.row_ids[pos]
            try:
                lof_value = float(np.mean([lrd[int(knn[i, m])] / (lrd[i] + eps) for m in range(k_effective)]))
                if not (np.isfinite(lrd[i]) and np.isfinite(lof_value) and np.all(np.isfinite(reach[i]))):
                    result.anomalies.append(
                        _anomaly(bundle, pos, Code.SHARD_ANOMALY, "LOF 计算结果非有限值，隔离该陶片")
                    )
                    continue

                neighbors_evidence = []
                ratios = []
                for m in range(k_effective):
                    j = int(knn[i, m])
                    neighbor_pos = positions[j]
                    ratio = float(lrd[j] / (lrd[i] + eps))
                    ratios.append(ratio)
                    neighbors_evidence.append(
                        {
                            "rank": m + 1,
                            "neighbor_id": bundle.row_ids[neighbor_pos],
                            "neighbor_line": bundle.row_lines[neighbor_pos],
                            "neighbor_group": bundle.group_keys[neighbor_pos],
                            "distance": float(dist[i, j]),
                            "reach_distance": float(reach[i, m]),
                            "neighbor_lrd": float(lrd[j]),
                            "density_ratio": ratio,
                        }
                    )

                evidence = {
                    "shard_id": shard_id,
                    "line": bundle.row_lines[pos],
                    "group": group_key,
                    "vessel_label": bundle.vessel_labels[pos],
                    "group_size": n_group,
                    "k_requested": k_requested,
                    "k": k_effective,
                    "nearest_distance": float(dist[i, int(knn[i, 0])]),
                    "k_distance": float(k_dist[i]),
                    "lrd": float(lrd[i]),
                    "lof": lof_value,
                    "lof_ratio_mean_check": float(np.mean(ratios)),
                    "neighbors": neighbors_evidence,
                }
                result.evidence.append(evidence)
                result.lof_by_pos[pos] = lof_value
                result.nn_distance_by_pos[pos] = evidence["nearest_distance"]
            except Exception as exc:  # noqa: BLE001 - isolate one shard
                result.anomalies.append(
                    _anomaly(bundle, pos, Code.SHARD_ANOMALY, f"该陶片 LOF 计算异常: {type(exc).__name__}: {exc}")
                )
    except Exception as exc:  # noqa: BLE001 - group-level fallback
        for pos in positions:
            result.anomalies.append(
                _anomaly(bundle, pos, Code.GROUP_FAILED, f"组 [{group_key}] 计算失败: {type(exc).__name__}: {exc}")
            )

    return result
