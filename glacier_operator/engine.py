"""融合裁决引擎。

统一约定（全量路径与分块路径共用，不随权重和是否为 1 分支）：
- 归一化: norm_m_i = (x_m_i - min_m) / (max_m - min_m)；极差为 0 时 norm = 0.5。
- 贡献分量: contrib_m_i = weight_m * norm_m_i（权重不做归一化重缩放）。
- 融合分数: fused_i = sum_m contrib_m_i（math.fsum 顺序求和，可逐分量精确还原）。
  权重和 W 仅作为元数据记录；W=1 与 W!=1 时融合分只差全局常数倍 W，
  排序、并列关系与截断名单完全一致。
- 复合排序键: (-fused_i, candidate_id)；候选标识全局唯一，键为全序。
"""
from __future__ import annotations

import heapq
import math
from typing import Any, Iterator

import numpy as np

from .oracle import format_score

FUSION_CONVENTION = (
    "norm=(x-min)/(max-min)，零极差路归一化为0.5；"
    "contribution=weight*norm；fused=sum(contribution)（权重不按权重和重缩放）；"
    "排序键=(-fused, candidate_id字典序)"
)

CONFLICT_LABELS = {
    "no_tie": "无并列",
    "tie_selected_only": "并列但均入选",
    "tie_truncation": "并列截断",
}


# ---------------------------------------------------------------------------
# 归一化与融合
# ---------------------------------------------------------------------------

def raw_matrix(case: dict, indices: slice | range | None = None) -> np.ndarray:
    metrics = case["metrics"]
    if indices is None:
        columns = [case["scores"][metric] for metric in metrics]
    else:
        columns = [case["scores"][metric][indices] for metric in metrics]
    return np.asarray(columns, dtype=np.float64).T


def compute_channel_stats(raw: np.ndarray) -> dict[str, dict]:
    stats: dict[str, dict] = {}
    for column_index in range(raw.shape[1]):
        column = raw[:, column_index]
        low = float(column.min())
        high = float(column.max())
        mean = float(column.mean())
        stats[f"__col_{column_index}__"] = {
            "min": low,
            "max": high,
            "mean": mean,
            "std": float(column.std(ddof=0)),
            "std_sample": float(column.std(ddof=1)) if column.size > 1 else 0.0,
            "range": high - low,
            "degenerate": low == high,
            "count": int(column.size),
        }
    return stats


def stats_for_metrics(case: dict, raw: np.ndarray) -> dict[str, dict]:
    column_stats = compute_channel_stats(raw)
    return {
        metric: column_stats[f"__col_{index}__"]
        for index, metric in enumerate(case["metrics"])
    }


def apply_normalization(raw: np.ndarray, metrics: list[str], stats: dict[str, dict]) -> np.ndarray:
    normalized = np.zeros_like(raw, dtype=np.float64)
    for column_index, metric in enumerate(metrics):
        channel = stats[metric]
        if channel["degenerate"]:
            normalized[:, column_index] = 0.5
        else:
            normalized[:, column_index] = (raw[:, column_index] - channel["min"]) / channel["range"]
    return normalized


def build_records(
    case: dict,
    raw: np.ndarray,
    normalized: np.ndarray,
    stats: dict[str, dict],
    start_index: int = 0,
    chunk_index: int | None = None,
) -> list[dict[str, Any]]:
    metrics = case["metrics"]
    records: list[dict[str, Any]] = []
    for row_offset in range(raw.shape[0]):
        input_index = start_index + row_offset
        candidate = case["candidates"][input_index]
        candidate_id = case["candidate_ids"][input_index]
        norm_values = {
            metric: float(normalized[row_offset, column_index])
            for column_index, metric in enumerate(metrics)
        }
        contributions = {
            metric: float(case["weights"][metric]) * norm_values[metric]
            for metric in metrics
        }
        fused = math.fsum(contributions[metric] for metric in metrics)
        records.append(
            {
                "case_id": case["case_id"],
                "candidate_id": candidate_id,
                "input_index": input_index,
                "chunk_index": chunk_index,
                "region": candidate.get("region", ""),
                "time_pair": candidate.get("time_pair", ""),
                "boundary_feature": candidate.get("boundary_feature", ""),
                "raw_scores": {
                    metric: float(raw[row_offset, column_index])
                    for column_index, metric in enumerate(metrics)
                },
                "normalized": norm_values,
                "weights": {metric: float(case["weights"][metric]) for metric in metrics},
                "contributions": contributions,
                "fused_score": fused,
                "rank": None,
                "delta_from_previous": None,
                "in_tie_zone": False,
                "tie_role": "not_in_tie",
                "is_selected": False,
                "is_boundary": False,
                "normalization_degenerate": {
                    metric: bool(stats[metric]["degenerate"]) for metric in metrics
                },
            }
        )
    return records


def composite_key(record: dict[str, Any]) -> tuple[float, str]:
    return (-float(record["fused_score"]), str(record["candidate_id"]))


def sort_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """稳定排序；复合键含唯一标识，因此并列分数下顺序由 id 字典序唯一确定。"""
    return sorted(records, key=composite_key)


# ---------------------------------------------------------------------------
# 截断裁决
# ---------------------------------------------------------------------------

def _brief(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "rank": record["rank"],
        "candidate_id": record["candidate_id"],
        "fused_score": record["fused_score"],
        "delta_from_previous": record["delta_from_previous"],
        "tie_role": record["tie_role"],
        "chunk_index": record["chunk_index"],
    }


def build_reason(decision: dict[str, Any]) -> str:
    k = decision["k"]
    anchor = decision["cutoff_candidate_id"]
    cutoff_text = format_score(decision["cutoff_score"], 12)
    tie_size = decision["tie_group_size"]
    tie_ids = decision["tie_group_ids"]
    selected_tie = decision["selected_tie_count"]
    boundary_ids = decision["boundary_candidate_ids"]
    gap = decision["gap_between_k_and_k1"]

    parts = [
        f"截断位置 K={k}：第{k}名锚点候选 {anchor}，融合分数 {cutoff_text}。"
    ]
    if tie_size == 1:
        gap_text = format_score(gap, 12) if gap is not None else "K 已等于候选总数，无 K+1 位"
        parts.append(
            f"与第 K 位融合分数相等的并列候选共 1 个（即锚点自身），K 与 K+1 位分数差为 {gap_text}，"
            "不存在并列截断，前 K 名按复合排序键直接入选；排序仍遵循复合键"
            "（融合分数降序、候选标识字典序升序），若后续出现同分一律以 candidate_id 字典序定先后。"
        )
    else:
        parts.append(
            f"识别到与第 K 位融合分数相等的并列候选共 {tie_size} 个：{', '.join(tie_ids)}。"
        )
        parts.append(
            "取舍规则：对并列候选统一使用复合排序键（融合分数降序、候选标识字典序升序）裁决，"
            "不参考原始输入顺序、候选位置或分块边界。"
        )
        parts.append(
            f"按该规则，字典序靠前的 {selected_tie} 个并列候选随前 K 名入选"
            f"（其中第 K 位为 {anchor}）。"
        )
        if boundary_ids:
            parts.append(
                f"其余 {len(boundary_ids)} 个并列候选（{', '.join(boundary_ids)}）在第 K/K+1 截断处落选，"
                "列入边界候选清单供分析员复核。"
            )
        else:
            parts.append("全部并列候选均落在前 K 名之内，无候选因并列被截断，边界候选清单为空。")
    parts.append("该裁决在重复执行与任意分块大小下顺序与名单逐项一致。")
    return "".join(parts)


def adjudicate(ordered: list[dict[str, Any]], k: int) -> dict[str, Any]:
    candidate_count = len(ordered)
    for position, record in enumerate(ordered):
        record["rank"] = position + 1
        record["delta_from_previous"] = (
            None if position == 0 else ordered[position - 1]["fused_score"] - record["fused_score"]
        )

    cutoff_record = ordered[k - 1]
    cutoff_score = cutoff_record["fused_score"]
    tie_records = [record for record in ordered if record["fused_score"] == cutoff_score]
    tie_ids = [record["candidate_id"] for record in tie_records]
    tie_id_set = set(tie_ids)

    selected_records = ordered[:k]
    selected_ids = [record["candidate_id"] for record in selected_records]

    for record in ordered:
        record["is_selected"] = record["rank"] <= k
        record["in_tie_zone"] = record["candidate_id"] in tie_id_set
        if record["candidate_id"] == cutoff_record["candidate_id"]:
            record["tie_role"] = "anchor"
        elif record["in_tie_zone"] and record["rank"] <= k:
            record["tie_role"] = "selected_tie"
        elif record["in_tie_zone"]:
            record["tie_role"] = "boundary_excluded"
        else:
            record["tie_role"] = "not_in_tie"
        record["is_boundary"] = record["tie_role"] == "boundary_excluded"

    boundary_records = [record for record in tie_records if record["rank"] > k]
    boundary_ids = [record["candidate_id"] for record in boundary_records]
    selected_tie_count = sum(1 for record in tie_records if record["rank"] <= k)

    if boundary_ids:
        conflict_level = "tie_truncation"
    elif len(tie_records) > 1:
        conflict_level = "tie_selected_only"
    else:
        conflict_level = "no_tie"

    gap_k_k1 = cutoff_score - ordered[k]["fused_score"] if k < candidate_count else None

    decision = {
        "case_id": ordered[0]["case_id"] if ordered else None,
        "k": k,
        "candidate_count": candidate_count,
        "cutoff_rank": k,
        "cutoff_candidate_id": cutoff_record["candidate_id"],
        "cutoff_score": cutoff_score,
        "gap_between_k_and_k1": gap_k_k1,
        "tie_group_size": len(tie_records),
        "tie_group_ids": tie_ids,
        "tie_group": [_brief(record) for record in tie_records],
        "selected_tie_count": selected_tie_count,
        "selected_ids": selected_ids,
        "selected": [_brief(record) for record in selected_records],
        "boundary_candidate_ids": boundary_ids,
        "boundary_candidates": [_brief(record) for record in boundary_records],
        "conflict_level": conflict_level,
        "conflict_label": CONFLICT_LABELS[conflict_level],
        "rule": "复合排序键=(融合分数降序, 候选标识字典序升序)；并列分数以 candidate_id 字典序定序，"
        "排序稳定，与重复执行、输入顺序及分块切分无关。",
    }
    decision["reason"] = build_reason(decision)
    return decision


# ---------------------------------------------------------------------------
# 全量路径
# ---------------------------------------------------------------------------

def run_full(case: dict) -> dict[str, Any]:
    raw = raw_matrix(case)
    stats = stats_for_metrics(case, raw)
    normalized = apply_normalization(raw, case["metrics"], stats)
    records = build_records(case, raw, normalized, stats)
    ordered = sort_records(records)
    decision = adjudicate(ordered, int(case["k"]))
    return {
        "path": "full",
        "case_id": case["case_id"],
        "stats": stats,
        "records": ordered,
        "decision": decision,
    }


# ---------------------------------------------------------------------------
# 分块路径：统计收集 -> 全局统计合并 -> 块内归一化/排序/TopK 预选 -> 跨块归并
# ---------------------------------------------------------------------------

def _kway_merge(streams: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """对若干已按复合键升序的块内序列做堆归并，输出全局复合序。"""
    heap: list[tuple[tuple[float, str], int, dict[str, Any], Iterator[dict[str, Any]]]] = []
    iterators = [iter(stream) for stream in streams if stream]
    for stream_index, iterator in enumerate(iterators):
        try:
            first = next(iterator)
        except StopIteration:
            continue
        heapq.heappush(heap, (composite_key(first), stream_index, first, iterator))
    merged: list[dict[str, Any]] = []
    while heap:
        key, stream_index, record, iterator = heapq.heappop(heap)
        merged.append(record)
        try:
            nxt = next(iterator)
        except StopIteration:
            continue
        heapq.heappush(heap, (composite_key(nxt), stream_index, nxt, iterator))
    return merged


def run_chunked(case: dict, chunk_size: int | None = None) -> dict[str, Any]:
    chunk_capacity = int(chunk_size if chunk_size is not None else case["chunk_size"])
    if chunk_capacity < 1:
        raise ValueError(f"chunk_size 必须为正整数，收到 {chunk_capacity}")
    n = len(case["candidate_ids"])
    k = int(case["k"])
    metrics = case["metrics"]
    bounds = [(start, min(start + chunk_capacity, n)) for start in range(0, n, chunk_capacity)]

    chunk_raws: list[np.ndarray] = []
    chunk_infos: list[dict[str, Any]] = []
    merged_low = {metric: math.inf for metric in metrics}
    merged_high = {metric: -math.inf for metric in metrics}
    merged_sum: dict[str, list[float]] = {metric: [] for metric in metrics}
    merged_sumsq: dict[str, list[float]] = {metric: [] for metric in metrics}

    for chunk_index, (start, end) in enumerate(bounds):
        raw_chunk = raw_matrix(case, indices=slice(start, end))
        chunk_raws.append(raw_chunk)
        chunk_stats = stats_for_metrics(case, raw_chunk)
        chunk_ids = case["candidate_ids"][start:end]
        for column_index, metric in enumerate(metrics):
            column = raw_chunk[:, column_index]
            merged_low[metric] = min(merged_low[metric], float(column.min()))
            merged_high[metric] = max(merged_high[metric], float(column.max()))
            merged_sum[metric].append(float(column.sum()))
            merged_sumsq[metric].append(float((column * column).sum()))
        chunk_infos.append(
            {
                "chunk_index": chunk_index,
                "start_index": start,
                "end_index": end,
                "size": end - start,
                "candidate_ids": chunk_ids,
                "channel_stats": chunk_stats,
            }
        )

    global_stats: dict[str, dict] = {}
    for metric in metrics:
        low = float(merged_low[metric])
        high = float(merged_high[metric])
        total_sum = math.fsum(merged_sum[metric])
        total_sumsq = math.fsum(merged_sumsq[metric])
        mean = total_sum / n
        variance = max(0.0, total_sumsq / n - mean * mean)
        global_stats[metric] = {
            "min": low,
            "max": high,
            "mean": mean,
            "std": math.sqrt(variance),
            "range": high - low,
            "degenerate": low == high,
            "count": n,
            "std_merge_method": "sum/sumsq 跨块合并",
        }

    chunk_streams: list[list[dict[str, Any]]] = []
    block_topk_records: list[list[dict[str, Any]]] = []
    for chunk_index, (start, end) in enumerate(bounds):
        raw_chunk = chunk_raws[chunk_index]
        normalized_chunk = apply_normalization(raw_chunk, metrics, global_stats)
        records = build_records(
            case,
            raw_chunk,
            normalized_chunk,
            global_stats,
            start_index=start,
            chunk_index=chunk_index,
        )
        ordered_chunk = sort_records(records)
        chunk_streams.append(ordered_chunk)
        topk = ordered_chunk[:k]
        block_topk_records.append(topk)
        chunk_infos[chunk_index]["block_topk_ids"] = [record["candidate_id"] for record in topk]
        chunk_infos[chunk_index]["block_topk_size"] = len(topk)

    global_ordered = _kway_merge(chunk_streams)
    preselected_merge = _kway_merge(block_topk_records)
    preselected_topk_ids = [record["candidate_id"] for record in preselected_merge[:k]]

    decision = adjudicate(global_ordered, k)
    chunk_trace = {
        "chunk_size": chunk_capacity,
        "candidate_count": n,
        "chunk_count": len(bounds),
        "chunks": chunk_infos,
        "stats_merge": {
            metric: {
                "min": global_stats[metric]["min"],
                "max": global_stats[metric]["max"],
                "range": global_stats[metric]["range"],
                "std_merged": global_stats[metric]["std"],
                "degenerate": global_stats[metric]["degenerate"],
            }
            for metric in metrics
        },
        "block_topk_preselection": [
            {"chunk_index": info["chunk_index"], "topk_ids": info["block_topk_ids"]}
            for info in chunk_infos
        ],
        "cross_block_merge": "heap k-way merge by composite key (-fused, candidate_id)",
        "preselected_global_topk_ids": preselected_topk_ids,
        "preselection_matches_global_topk": preselected_topk_ids == decision["selected_ids"],
    }
    return {
        "path": "chunked",
        "case_id": case["case_id"],
        "chunk_size": chunk_capacity,
        "stats": global_stats,
        "records": global_ordered,
        "decision": decision,
        "chunk_trace": chunk_trace,
    }


# ---------------------------------------------------------------------------
# 全量/分块一致性比对
# ---------------------------------------------------------------------------

def compare_paths(full: dict[str, Any], chunked: dict[str, Any]) -> dict[str, Any]:
    full_order = [record["candidate_id"] for record in full["records"]]
    chunk_order = [record["candidate_id"] for record in chunked["records"]]
    full_by_id = {record["candidate_id"]: record for record in full["records"]}
    chunk_by_id = {record["candidate_id"]: record for record in chunked["records"]}

    fused_diff = 0.0
    norm_diff = 0.0
    contrib_diff = 0.0
    delta_mismatches: list[str] = []
    for cid in full_order:
        left = full_by_id[cid]
        right = chunk_by_id[cid]
        fused_diff = max(fused_diff, abs(left["fused_score"] - right["fused_score"]))
        for metric in left["normalized"]:
            norm_diff = max(norm_diff, abs(left["normalized"][metric] - right["normalized"][metric]))
            contrib_diff = max(
                contrib_diff,
                abs(left["contributions"][metric] - right["contributions"][metric]),
            )
        left_delta = left["delta_from_previous"]
        right_delta = right["delta_from_previous"]
        if (left_delta is None) != (right_delta is None) or (
            left_delta is not None and abs(left_delta - right_delta) > 1e-15
        ):
            delta_mismatches.append(cid)

    checks = {
        "ranking_order_match": full_order == chunk_order,
        "selected_list_match": full["decision"]["selected_ids"] == chunked["decision"]["selected_ids"],
        "boundary_list_match": full["decision"]["boundary_candidate_ids"]
        == chunked["decision"]["boundary_candidate_ids"],
        "tie_group_match": full["decision"]["tie_group_ids"] == chunked["decision"]["tie_group_ids"],
        "reason_match": full["decision"]["reason"] == chunked["decision"]["reason"],
        "rank_numbers_match": [record["rank"] for record in full["records"]]
        == [record["rank"] for record in chunked["records"]],
        "delta_values_match": not delta_mismatches,
        "preselection_consistent": bool(chunked["chunk_trace"]["preselection_matches_global_topk"]),
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "max_abs_diff": {
            "fused": fused_diff,
            "normalized": norm_diff,
            "contributions": contrib_diff,
        },
        "delta_mismatch_ids": delta_mismatches,
    }
