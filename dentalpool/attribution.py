"""Boundary overlap attribution and the max/avg ownership diff list.

Rule (task requirement 4), applied as a total deterministic ordering:

1. *Window start priority*: among every window covering a vertex, the window
   with the smallest ``start`` wins (earliest block owns the boundary vertex).
2. *Same start -> pooling type*: when candidates share the same start (for
   example duplicate block sets or synthetic multi-track cases), the pool type
   is ordered by ``config.pool_type_priority`` (default ``max`` before
   ``avg``); ``window_id`` is the final tie breaker.

The attribution is a bookkeeping view for feature merge / inspection.  Gradient
flow is intentionally NOT restricted by this ownership: requirement 6 asks
overlapping vertices to receive gradients from *all* covering windows, which
:mod:`dentalpool.gradients` implements with scatter-add.
"""

from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from .config import PoolConfig
from .pooling import AvgPoolResult, MaxPoolResult
from .windows import WindowBlock


def build_coverage_map(blocks: Sequence[WindowBlock], n_vertices: int) -> List[List[int]]:
    """``coverage[v]`` = ascending list of window ids containing vertex ``v``."""
    coverage: List[List[int]] = [[] for _ in range(n_vertices)]
    for block in blocks:
        for vertex in block.indices:
            coverage[int(vertex)].append(block.kid)
    return coverage


def resolve_ownership(
    entries: Sequence[Dict[str, Any]],
    pool_type_priority: Sequence[str] = ("max", "avg"),
) -> Dict[int, Dict[str, Any]]:
    """Resolve one final owner per vertex from candidate coverage entries.

    Each entry: ``{"vertex": int, "window_id": int, "start": int,
    "pool_type": "max"|"avg"|None}``.  Selection key is
    ``(start, pool_rank, window_id)``.
    """
    rank = {pt: i for i, pt in enumerate(pool_type_priority)}
    unknown_rank = len(pool_type_priority)
    winners: Dict[int, Dict[str, Any]] = {}
    for entry in entries:
        vertex = int(entry["vertex"])
        pool_type = entry.get("pool_type")
        key = (
            int(entry["start"]),
            rank.get(pool_type, unknown_rank) if pool_type is not None else unknown_rank,
            int(entry["window_id"]),
        )
        current = winners.get(vertex)
        if current is None or key < current["_key"]:
            winners[vertex] = {
                "vertex": vertex,
                "attributed_window": int(entry["window_id"]),
                "attributed_start": int(entry["start"]),
                "attributed_pool_type": pool_type,
                "_key": key,
            }
    result: Dict[int, Dict[str, Any]] = {}
    for vertex, winner in winners.items():
        key = winner.pop("_key")
        winner["pool_tiebreak_rank"] = int(key[1])
        result[vertex] = winner
    return result


def _same_start_pool_tie(
    vertex: int,
    blocks: Sequence[WindowBlock],
    coverage: Sequence[Sequence[int]],
    config: PoolConfig,
) -> Optional[str]:
    """Return the pool type that wins a same-start tie for ``vertex`` if any."""
    starts = [blocks[k].start for k in coverage[vertex]]
    if len(starts) != len(set(starts)):
        # Duplicate start across distinct windows: pool priority decides.
        return config.pool_type_priority[0]
    return None


def build_attribution_report(
    vertices_coords: np.ndarray,
    blocks: Sequence[WindowBlock],
    max_result: Optional[MaxPoolResult],
    avg_result: Optional[AvgPoolResult],
    config: PoolConfig,
) -> Dict[str, Any]:
    """Build the per-vertex attribution report and the max/avg diff list."""
    n_vertices = int(vertices_coords.shape[0])
    coverage = build_coverage_map(blocks, n_vertices)
    priority = list(config.pool_type_priority)
    pool_rank = {pt: i for i, pt in enumerate(priority)}

    # Candidate entries carry both pool tracks so the declared same-start
    # pool-type tie break is part of the deterministic resolution.
    entries: List[Dict[str, Any]] = []
    enabled_types = config.pool_types
    for v in range(n_vertices):
        for kid in coverage[v]:
            for pt in enabled_types:
                entries.append(
                    {"vertex": v, "window_id": kid, "start": blocks[kid].start,
                     "pool_type": pt}
                )
    ownership = resolve_ownership(entries, priority)

    # Per-vertex max response maps: vertex -> {window_id: [columns]}.
    max_response_by_vertex: Dict[int, Dict[int, List[int]]] = {
        v: {} for v in range(n_vertices)
    }
    if max_result is not None:
        for k in range(max_result.response_index.shape[0]):
            for d in range(max_result.response_index.shape[1]):
                v = int(max_result.response_index[k, d])
                max_response_by_vertex[v].setdefault(k, []).append(d)

    avg_weight_by_vertex: Dict[int, Dict[int, float]] = {
        v: {} for v in range(n_vertices)
    }
    if avg_result is not None:
        for k, member_idx in enumerate(avg_result.member_indices):
            for local, v in enumerate(member_idx):
                avg_weight_by_vertex[int(v)][k] = float(avg_result.weights[k][local])

    vertex_reports: List[Dict[str, Any]] = []
    diff_list: List[Dict[str, Any]] = []
    overlap_indices: List[int] = []
    uncovered: List[int] = []
    histogram: Dict[int, int] = {}
    same_start_ties = 0
    max_conflicts = 0

    for v in range(n_vertices):
        kids = list(coverage[v])
        count = len(kids)
        histogram[count] = histogram.get(count, 0) + 1
        if count == 0:
            uncovered.append(v)

        owner = ownership.get(v)
        attr_window = owner["attributed_window"] if owner else None
        attr_pool = owner["attributed_pool_type"] if owner else None
        tie_pool = _same_start_pool_tie(v, blocks, coverage, config)
        if tie_pool is not None and count >= 2:
            same_start_ties += 1

        covering_starts = [blocks[k].start for k in kids]
        if count == 0:
            rule_decision = "no_coverage"
        elif len(covering_starts) != len(set(covering_starts)):
            rule_decision = "same_start_pool_type"
        elif count == 1:
            rule_decision = "single_coverage"
        else:
            rule_decision = "earliest_start"

        coverages_detail = []
        for k in kids:
            block = blocks[k]
            coverages_detail.append(
                {
                    "window_id": k,
                    "start": block.start,
                    "end_exclusive": block.end,
                    "coverage_range": block.coverage_label(),
                    "count": block.count,
                    "is_tail": block.is_tail,
                    "max_response_columns": max_response_by_vertex.get(v, {}).get(k, []),
                    "avg_contribution_weight": avg_weight_by_vertex.get(v, {}).get(k),
                }
            )

        max_map = max_response_by_vertex.get(v, {})
        max_windows = sorted(max_map.keys())
        avg_map = avg_weight_by_vertex.get(v, {})
        avg_windows = sorted(avg_map.keys())

        difference_types: List[str] = []
        max_conflict = False
        if count >= 2:
            overlap_indices.append(v)
            difference_types.append("multi_window_overlap")
            if max_windows and any(k != attr_window for k in max_windows):
                max_conflict = True
                max_conflicts += 1
                difference_types.append("max_response_in_non_attributed_window")
            if len(avg_windows) >= 2:
                difference_types.append("avg_weight_shared_across_windows")
            if tie_pool is not None:
                difference_types.append("same_start_pool_type_tiebreak")

        coords = [float(x) for x in vertices_coords[v]] if vertices_coords is not None else None
        report_v = {
            "vertex": v,
            "coordinate": coords,
            "covered_windows": kids,
            "coverage_count": count,
            "coverages": coverages_detail,
            "overlap": count >= 2,
            "uncovered": count == 0,
            "attributed_window": attr_window,
            "attributed_start": blocks[attr_window].start if attr_window is not None else None,
            "attributed_pool_type": attr_pool,
            "rule_decision": rule_decision,
            "pool_tiebreak_rank": owner["pool_tiebreak_rank"] if owner else None,
            "max_pool_ownership": {
                "response_windows": max_windows,
                "response_columns_by_window": {str(k): max_map[k] for k in max_windows},
            },
            "avg_pool_ownership": {
                "member_windows": avg_windows,
                "weights_by_window": {str(k): avg_map[k] for k in avg_windows},
            },
            "difference_types": difference_types,
        }
        vertex_reports.append(report_v)

        if count >= 2:
            diff_list.append(
                {
                    "vertex": v,
                    "coverage_count": count,
                    "covered_windows": kids,
                    "unified_attributed_window": attr_window,
                    "unified_attributed_start": report_v["attributed_start"],
                    "rule_decision": report_v["rule_decision"],
                    "attributed_pool_type": attr_pool,
                    "max_pool": {
                        "response_windows": max_windows,
                        "response_columns_by_window": {
                            str(k): max_map[k] for k in max_windows
                        },
                        "independent_owner_window": max_windows[0] if max_windows else None,
                        "conflicts_with_unified_rule": max_conflict,
                    },
                    "avg_pool": {
                        "member_windows": avg_windows,
                        "weights_by_window": {str(k): avg_map[k] for k in avg_windows},
                    },
                    "difference_types": difference_types,
                    "description": _describe_diff(
                        v, kids, attr_window, max_windows, max_map, avg_windows,
                        max_conflict, tie_pool,
                    ),
                }
            )

    tail_windows = [b.to_dict() for b in blocks if b.is_tail]
    return {
        "rule": (
            "逐顶点在覆盖窗口中按 (窗口起点升序, 池化类型优先级 "
            f"{priority}, 窗口编号) 取唯一归属窗口；起点相同按池化类型裁决"
        ),
        "rule_id": config.attribution_rule,
        "pool_type_priority": priority,
        "total_vertices": n_vertices,
        "total_windows": len(blocks),
        "overlap_vertex_count": len(overlap_indices),
        "overlap_vertex_indices": overlap_indices,
        "uncovered_vertex_indices": uncovered,
        "coverage_histogram": {str(k): histogram[k] for k in sorted(histogram)},
        "same_start_pool_tie_count": same_start_ties,
        "max_response_conflict_count": max_conflicts,
        "tail_windows": tail_windows,
        "vertex_reports": vertex_reports,
        "diff_list": diff_list,
        "diff_summary": {
            "overlap_vertices": len(overlap_indices),
            "diff_entries": len(diff_list),
            "max_response_conflicts": max_conflicts,
            "avg_shared_vertices": sum(
                1 for v in vertex_reports if len(v["avg_pool_ownership"]["member_windows"]) >= 2
            ),
            "same_start_tiebreaks": same_start_ties,
            "uncovered_vertices": len(uncovered),
        },
    }


def _describe_diff(v, kids, attr_window, max_windows, max_map, avg_windows,
                   max_conflict, tie_pool) -> str:
    parts = [
        f"顶点 v{v} 被窗口 {kids} 共 {len(kids)} 个窗口覆盖；"
        f"按起点优先最终归属 W{attr_window}。"
    ]
    if max_windows:
        detail = "; ".join(
            f"W{k} 为特征列 {max_map[k]} 的最大响应窗口" for k in max_windows
        )
        parts.append(f"最大池化独立响应：{detail}。")
        if max_conflict:
            parts.append(
                "若最大池化按窗口独立归属并覆盖回写，该顶点会被非最早起点窗口的"
                "响应结果接管，边界轮廓发生偏移。"
            )
    else:
        parts.append("该顶点在所有特征列上均不是任何窗口的最大响应顶点。")
    parts.append(
        f"平均池化在 {avg_windows} 个窗口中各持有一份贡献权重，"
        "梯度/特征按权重累加而非互相覆盖。"
    )
    if tie_pool is not None:
        parts.append("存在同起点候选，按池化类型优先级裁决。")
    return "".join(parts)
