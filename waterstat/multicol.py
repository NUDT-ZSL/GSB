"""强相关列对的多列统计对象（Multi-Column Statistics）。

对象内容：
- 类别主列 A 的确定性字典序取值表（压缩编码为字典序秩）；
- 第二列 B 的桶边界（数值列按整数月边界/等宽；类别列按字典序切桶）与每桶行数；
- 联合频度 `joint_freq`：按 (A 字典序秩, B 桶号/类别秩) 确定性排序的稀疏条目；
- 内存预算：按确定性紧凑编码核算字节数，超预算时按可复现规则把低频联合单元
  逐格打包合并为近似桶 `approx_groups`，被合并单元从精确联合频度中移除并标记；
- 选择率：精确联合频度求和 + 桶内线性插值；近似桶部分退回单列直方图并施加
  相关性修正系数；完全未覆盖时整对回退。

版本号 version 由构建阶段指定；选择性重建时 affected pair 版本 +1，其余对象原样保留。
"""

from __future__ import annotations

import bisect
import json
import sqlite3
from typing import Any

from .config import COLUMN_BATCH, NUMERIC_COLUMNS, StatsProfile
from .predicate import range_partition_ids


def pair_id_of(col_a: str, col_b: str) -> str:
    return f"{col_a}__{col_b}"


def json_bytes(payload: Any) -> int:
    return len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )


def make_integer_bucket_edges(
    min_value: int, max_value: int, bucket_count: int
) -> list[int]:
    """把整数取值区间 [min_value, max_value] 尽量均分进 k 个连续桶。

    返回长度 k+1 的整数边界 edges；桶 j 覆盖整数 m 满足 edges[j] <= m < edges[j+1]，
    最后一个桶右端为 max_value+1（闭区间语义）。
    """
    span = max_value - min_value + 1
    k = max(1, min(bucket_count, span))
    base = span // k
    remainder = span % k
    edges = [min_value]
    cursor = min_value
    for j in range(k):
        size = base + (1 if j < remainder else 0)
        cursor += size
        edges.append(cursor)
    return edges


def integer_bucket_index(edges: list[int], value: int) -> int:
    """整数取值落在哪个桶（与 make_integer_bucket_edges 的半开约定一致）。"""
    idx = bisect.bisect_right(edges, value) - 1
    return max(0, min(len(edges) - 2, idx))


def _numeric_bucket_metadata(
    column: str,
    value_freq: dict[int, int],
    profile: StatsProfile,
    year: int,
) -> tuple[list[dict[str, Any]], list[float], list[int]]:
    values = sorted(value_freq)
    min_value, max_value = values[0], values[-1]
    if column == COLUMN_BATCH:
        edges_int = make_integer_bucket_edges(
            int(min_value), int(max_value), profile.numeric_bucket_count
        )
        edges: list[float] = [float(e) for e in edges_int]
        buckets: list[dict[str, Any]] = []
        for j in range(len(edges_int) - 1):
            month_values = list(range(edges_int[j], edges_int[j + 1]))
            row_count = sum(value_freq.get(m, 0) for m in month_values)
            buckets.append(
                {
                    "bucket_index": j,
                    "edge_lo": float(edges_int[j]),
                    "edge_hi": float(edges_int[j + 1]),
                    "span": float(edges_int[j + 1] - edges_int[j]),
                    "month_values": month_values,
                    "partition_ids": [
                        f"P{year}-{m:02d}" for m in month_values if 1 <= m <= 12
                    ],
                    "row_count": int(row_count),
                    "boundary_label": f"[{edges_int[j]},{edges_int[j + 1]})",
                }
            )
        return buckets, edges, edges_int

    lo, hi = float(min_value), float(max_value)
    k = profile.numeric_bucket_count
    edges = [lo + (hi - lo) * j / k for j in range(k + 1)]
    edges[-1] = hi + 1e-9
    buckets = []
    for j in range(k):
        row_count = sum(
            c
            for v, c in value_freq.items()
            if edges[j] <= float(v) < edges[j + 1]
        )
        buckets.append(
            {
                "bucket_index": j,
                "edge_lo": edges[j],
                "edge_hi": edges[j + 1],
                "span": edges[j + 1] - edges[j],
                "row_count": int(row_count),
                "boundary_label": f"[{round(edges[j], 2)},{round(edges[j + 1], 2)})",
            }
        )
    return buckets, edges, [int(round(e)) for e in edges]


def _categorical_bucket_metadata(
    cat_b: list[str], marg_b: dict[str, int], bucket_count: int
) -> list[dict[str, Any]]:
    """对类别列 B 的字典序取值做确定性连续切桶，记录边界与每桶行数。"""
    total_levels = len(cat_b)
    k = max(1, min(bucket_count, total_levels))
    base = total_levels // k
    remainder = total_levels % k
    buckets: list[dict[str, Any]] = []
    start = 0
    for j in range(k):
        size = base + (1 if j < remainder else 0)
        end = start + size
        members = cat_b[start:end]
        buckets.append(
            {
                "bucket_index": j,
                "edge_lo": float(start),
                "edge_hi": float(end),
                "span": float(size),
                "boundary_lo_code": members[0],
                "boundary_hi_code": members[-1],
                "category_rank_range": [start, end],
                "member_count": len(members),
                "row_count": int(sum(marg_b.get(code, 0) for code in members)),
                "boundary_label": f"{members[0]}..{members[-1]}",
            }
        )
        start = end
    return buckets


MERGE_RULE = (
    "cells with count <= rare_cell_count_threshold are sorted by "
    "(count ascending, category-A lexicographic rank ascending, key ascending) "
    "and merged cell-by-cell into approx groups of at most merge_group_max_members; "
    "the compact encoded byte size is recomputed after each merge and merging stops "
    "once memory_budget_bytes is met; merged cells are removed from exact joint_freq "
    "and recorded in approx_groups with member keys and total row count. "
    "The order and packing are fully deterministic and reproducible."
)


def compact_core_bytes(stats: dict[str, Any]) -> int:
    """按确定性紧凑编码核算联合统计核心的内存字节数（预算口径）。"""
    if stats.get("b_mode") == "numeric":
        key_mod = len(stats.get("buckets", [])) or 1
    else:
        key_mod = len(stats.get("categories_b") or []) or 1
    compact_buckets = [
        [float(b["edge_lo"]), float(b["edge_hi"]), int(b.get("row_count", 0))]
        for b in stats.get("buckets", [])
    ]
    compact_approx = [
        [
            group.get("approx_id", f"APX-{i + 1:03d}"),
            [int(member[0]) * key_mod + int(member[1]) for member in group["members"]],
            int(group["row_count"]),
        ]
        for i, group in enumerate(stats.get("approx_groups", []))
    ]
    core = {
        "a": stats.get("categories_a", []),
        "c": stats.get("categories_b"),
        "b": compact_buckets,
        "f": stats.get("joint_freq", []),
        "x": compact_approx,
    }
    return json_bytes(core)


def _merge_cells_into_approx(
    stats: dict[str, Any],
    cells_sorted: list[tuple[int, int, int]],
    max_members: int,
    budget: int,
) -> int:
    """按确定性顺序逐格合并，直到紧凑字节达标或单元用尽；返回合并单元数。"""
    merged_count = 0
    groups = list(stats.get("approx_groups", []))
    current: dict[str, Any] | None = None
    for ra, key, count in cells_sorted:
        if compact_core_bytes(stats) <= budget:
            break
        if current is None or current["member_count"] >= max_members:
            current = {
                "approx_id": f"APX-{len(groups) + 1:03d}",
                "members": [],
                "row_count": 0,
                "member_count": 0,
                "rule_id": "low_freq_packed_deterministic",
            }
            groups.append(current)
            stats["approx_groups"] = groups
        stats["joint_freq"] = [
            entry
            for entry in stats["joint_freq"]
            if not (int(entry[0]) == ra and int(entry[1]) == key)
        ]
        current["members"].append([int(ra), int(key)])
        current["row_count"] += int(count)
        current["member_count"] += 1
        merged_count += 1
    return merged_count


def _apply_budget_merge(stats: dict[str, Any], profile: StatsProfile) -> dict[str, Any]:
    """超预算时按可复现规则合并低频联合单元为近似桶。"""
    budget = profile.memory_budget_bytes
    initial_bytes = compact_core_bytes(stats)
    stats["memory"] = {
        "budget_bytes": budget,
        "encoded_bytes": initial_bytes,
        "exact_cells_before_merge": len(stats["joint_freq"]),
        "merged_cells": 0,
        "approx_groups": 0,
    }
    if budget is None or initial_bytes <= budget:
        stats["memory"]["encoded_bytes_after"] = initial_bytes
        stats["memory"]["budget_satisfied"] = True
        return stats

    rare_threshold = profile.rare_cell_count_threshold
    max_members = profile.merge_group_max_members
    all_cells = [tuple(entry) for entry in stats["joint_freq"]]
    if rare_threshold and rare_threshold > 0:
        candidates = [cell for cell in all_cells if cell[2] <= rare_threshold]
    else:
        candidates = list(all_cells)
    candidates.sort(key=lambda cell: (cell[2], cell[0], cell[1]))

    # 只合并低频候选单元；候选用尽仍超预算时保留其余精确单元，
    # 并在 memory.budget_satisfied 中如实标记（不合并高频联合取值）。
    merged_total = _merge_cells_into_approx(stats, candidates, max_members, budget)

    stats["memory"].update(
        {
            "encoded_bytes_after": compact_core_bytes(stats),
            "merged_cells": merged_total,
            "approx_groups": len(stats["approx_groups"]),
            "budget_satisfied": compact_core_bytes(stats) <= budget,
            "candidate_cells": len(candidates),
        }
    )
    return stats


def build_pair_stats(
    conn: sqlite3.Connection,
    col_a: str,
    col_b: str,
    *,
    corr_value: float,
    profile: StatsProfile,
    version: int,
    seed: int,
    year: int = 2024,
) -> dict[str, Any]:
    """为一个强相关列对构建多列统计对象。"""
    a_numeric = col_a in NUMERIC_COLUMNS
    b_numeric = col_b in NUMERIC_COLUMNS

    if a_numeric and not b_numeric:
        cat_col, other_col = col_b, col_a
        b_mode = "numeric"
    elif not a_numeric and b_numeric:
        cat_col, other_col = col_a, col_b
        b_mode = "numeric"
    else:
        cat_col, other_col = col_a, col_b
        b_mode = "categorical"

    n_rows = int(conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0])
    cat_a_list = [
        str(row[0])
        for row in conn.execute(
            f"SELECT DISTINCT {cat_col} AS v FROM readings ORDER BY v"
        ).fetchall()
    ]
    cat_a_rank = {value: i for i, value in enumerate(cat_a_list)}

    stats: dict[str, Any] = {
        "stats_id": f"ST-{pair_id_of(col_a, col_b)}-v{version}",
        "pair_id": pair_id_of(col_a, col_b),
        "columns": {"a_primary": cat_col, "b_other": other_col},
        "column_order": [col_a, col_b],
        "b_mode": b_mode,
        "version": version,
        "seed": seed,
        "year": year,
        "n_rows": n_rows,
        "corr_value": round(float(corr_value), 6),
        "corr_method": None,
        "profile": profile.to_dict(),
        "merge_rule": MERGE_RULE,
        "categories_a": cat_a_list,
        "categories_b": None,
        "buckets": [],
        "joint_freq": [],
        "approx_groups": [],
    }

    if b_mode == "numeric":
        value_freq_rows = conn.execute(
            f"SELECT {other_col} AS v, COUNT(*) AS c "
            f"FROM readings GROUP BY {other_col}"
        ).fetchall()
        value_freq = {int(row["v"]): int(row["c"]) for row in value_freq_rows}
        buckets, _edges, edges_int = _numeric_bucket_metadata(
            other_col, value_freq, profile, year
        )
        stats["buckets"] = buckets
        integer_edges = [int(e) for e in edges_int]

        joint_counts: dict[tuple[int, int], int] = {}
        cursor = conn.execute(
            f"SELECT {cat_col} AS a, {other_col} AS b, COUNT(*) AS c "
            f"FROM readings GROUP BY {cat_col}, {other_col}"
        )
        while True:
            batch = cursor.fetchmany(4096)
            if not batch:
                break
            for row in batch:
                ra = cat_a_rank[str(row["a"])]
                raw_b = int(row["b"])
                if other_col == COLUMN_BATCH:
                    bj = integer_bucket_index(integer_edges, raw_b)
                else:
                    bj = _continuous_bucket_index(buckets, float(raw_b))
                key = (ra, bj)
                joint_counts[key] = joint_counts.get(key, 0) + int(row["c"])

        stats["joint_freq"] = [
            [ra, key, count]
            for (ra, key), count in sorted(
                joint_counts.items(), key=lambda item: (item[0][0], item[0][1])
            )
        ]
    else:
        cat_b_list = [
            str(row[0])
            for row in conn.execute(
                f"SELECT DISTINCT {other_col} AS v FROM readings ORDER BY v"
            ).fetchall()
        ]
        cat_b_rank = {value: i for i, value in enumerate(cat_b_list)}
        marg_b = {
            str(row["v"]): int(row["c"])
            for row in conn.execute(
                f"SELECT {other_col} AS v, COUNT(*) AS c "
                f"FROM readings GROUP BY {other_col}"
            ).fetchall()
        }
        stats["categories_b"] = cat_b_list
        stats["buckets"] = _categorical_bucket_metadata(
            cat_b_list, marg_b, profile.numeric_bucket_count
        )
        joint_counts: dict[tuple[int, int], int] = {}
        cursor = conn.execute(
            f"SELECT {cat_col} AS a, {other_col} AS b, COUNT(*) AS c "
            f"FROM readings GROUP BY {cat_col}, {other_col}"
        )
        while True:
            batch = cursor.fetchmany(4096)
            if not batch:
                break
            for row in batch:
                ra = cat_a_rank[str(row["a"])]
                rb = cat_b_rank[str(row["b"])]
                key = (ra, rb)
                joint_counts[key] = joint_counts.get(key, 0) + int(row["c"])
        stats["joint_freq"] = [
            [ra, rb, count]
            for (ra, rb), count in sorted(
                joint_counts.items(), key=lambda item: (item[0][0], item[0][1])
            )
        ]

    stats = _apply_budget_merge(stats, profile)
    return stats


def _continuous_bucket_index(buckets: list[dict[str, Any]], value: float) -> int:
    for bucket in buckets:
        if bucket["edge_lo"] <= value < bucket["edge_hi"]:
            return int(bucket["bucket_index"])
    return len(buckets) - 1


def index_stats(stats: dict[str, Any]) -> dict[str, Any]:
    """构建查询用索引：类别秩、精确联合单元、近似成员集合。"""
    cat_rank = {value: i for i, value in enumerate(stats["categories_a"])}
    joint_map: dict[tuple[int, int], int] = {}
    for entry in stats.get("joint_freq", []):
        joint_map[(int(entry[0]), int(entry[1]))] = int(entry[2])
    approx_members: set[tuple[int, int]] = set()
    for group in stats.get("approx_groups", []):
        for member in group["members"]:
            approx_members.add((int(member[0]), int(member[1])))
    return {
        "cat_rank": cat_rank,
        "joint_map": joint_map,
        "approx_members": approx_members,
    }


def _fallback_pair_rows(
    cat_freq_count: int,
    batch_rows_overlap: int,
    n_rows: int,
    ccf: float,
) -> float:
    """单列独立性乘积 × 相关性修正系数后的估计行数。"""
    if not n_rows:
        return 0.0
    return cat_freq_count * batch_rows_overlap / n_rows * ccf


def _fallback_result(
    base_trace: dict[str, Any],
    *,
    reason: str,
    cat_value: str,
    lo: int,
    hi: int,
    histograms: dict[str, Any] | None,
    n_rows: int,
    year: int,
    ccf: float,
    approx_hits: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """未覆盖/近似覆盖时退回单列直方图，并施加相关性修正系数。"""
    cat_col = base_trace["columns"]["a_primary"]
    p_cat = 0.0
    p_batch = 0.0
    batch_rows = 0
    if histograms is not None:
        cat_freq = histograms["categorical"].get(cat_col, {})
        p_cat = cat_freq.get(cat_value, 0) / histograms["n_rows"]
        batch_info = histograms["numeric"][COLUMN_BATCH]
        freq = {int(k): v for k, v in batch_info["value_frequencies"].items()}
        batch_rows = sum(c for b, c in freq.items() if lo <= b <= hi)
        p_batch = batch_rows / histograms["n_rows"]
    raw_independent = p_cat * p_batch
    corrected = min(1.0, raw_independent * ccf)
    return {
        **base_trace,
        "mode": "fallback_correlation_corrected",
        "pair_sel": corrected,
        "pair_rows_est": corrected * n_rows,
        "hit_partitions": range_partition_ids(lo, hi, year),
        "approx_hits": approx_hits or [],
        "interpolation_trace": [],
        "exact_joint_rows": 0.0,
        "approx_fallback_rows": round(corrected * n_rows, 4),
        "fallback": {
            "reason": reason,
            "p_category_eq": p_cat,
            "p_batch_range": p_batch,
            "batch_range_rows_single_col": batch_rows,
            "independent_product": raw_independent,
            "correlation_correction_factor": ccf,
            "corrected_sel": corrected,
        },
    }


def evaluate_pair_range(
    stats: dict[str, Any],
    cat_value: str,
    lo: int,
    hi: int,
    histograms: dict[str, Any] | None = None,
    year: int = 2024,
) -> dict[str, Any]:
    """估算 `A = cat_value AND B BETWEEN lo AND hi` 的联合选择率。

    混合口径：精确联合单元走联合频度+桶内插值；近似桶覆盖部分退回单列直方图
    并施加 CCF；类别未覆盖或相交桶全部近似且无精确单元时整对回退。
    """
    n_rows = int(stats["n_rows"])
    cat_col = stats["columns"]["a_primary"]
    index = index_stats(stats)
    cat_rank = index["cat_rank"]
    joint_map = index["joint_map"]
    approx_members = index["approx_members"]
    corr_value = float(stats.get("corr_value", 0.0))
    corr_gain = float(stats["profile"].get("corr_gain", 0.5))
    # 相关性修正系数：强相关列对的联合分布相对单列独立性更集中
    # （本场景为住户编码与抄表批次高度偏斜），回退到单列乘积时按关联
    # 强度收缩；下限 0.1 避免把估计压成 0。公式确定性、可复现。
    ccf = max(0.1, 1.0 - corr_gain * corr_value)
    cat_freq_count = 0
    batch_value_freq: dict[int, int] = {}
    if histograms is not None:
        cat_freq_count = int(
            histograms["categorical"].get(cat_col, {}).get(cat_value, 0)
        )
        batch_value_freq = {
            int(k): v
            for k, v in histograms["numeric"]["batch_no"][
                "value_frequencies"
            ].items()
        }

    base_trace = {
        "stats_id": stats["stats_id"],
        "pair_id": stats["pair_id"],
        "version": stats["version"],
        "columns": stats["columns"],
        "corr_value": corr_value,
        "correlation_correction_factor": round(ccf, 6),
    }

    if cat_value not in cat_rank:
        return _fallback_result(
            base_trace,
            reason="category_value_uncovered",
            cat_value=cat_value,
            lo=lo,
            hi=hi,
            histograms=histograms,
            n_rows=n_rows,
            year=year,
            ccf=ccf,
        )
    ra = cat_rank[cat_value]

    p_lo, p_hi = float(lo), float(hi) + 1.0
    interpolation_trace: list[dict[str, Any]] = []
    approx_hits: list[dict[str, Any]] = []
    exact_rows = 0.0
    approx_rows = 0.0
    hit_partitions: list[str] = []
    any_partial = False
    any_exact_cell = False

    for bucket in stats["buckets"]:
        e_lo = float(bucket["edge_lo"])
        e_hi = float(bucket["edge_hi"])
        overlap = max(0.0, min(p_hi, e_hi) - max(p_lo, e_lo))
        if overlap <= 0.0:
            continue
        span = float(bucket["span"])
        factor = overlap / span if span > 0 else 1.0
        factor = min(1.0, max(0.0, factor))
        if 0.0 < factor < 1.0:
            any_partial = True
        key = int(bucket["bucket_index"]) if stats["b_mode"] == "numeric" else None
        if key is None:
            continue

        if (ra, key) in approx_members:
            overlap_months = [
                int(m)
                for m in bucket.get("month_values", [])
                if lo <= int(m) <= hi
            ]
            batch_rows_overlap = sum(
                batch_value_freq.get(m, 0) for m in overlap_months
            )
            approx_contrib = _fallback_pair_rows(
                cat_freq_count, batch_rows_overlap, n_rows, ccf
            )
            approx_rows += approx_contrib
            approx_hits.append(
                {
                    "cat_rank": ra,
                    "bucket_index": key,
                    "bucket_label": bucket.get("boundary_label"),
                    "overlap_months": overlap_months,
                    "single_col_batch_rows": batch_rows_overlap,
                    "ccf": round(ccf, 6),
                    "approx_contribution_rows": round(approx_contrib, 4),
                }
            )
            for pid, month in zip(
                bucket.get("partition_ids", []), bucket.get("month_values", [])
            ):
                if lo <= int(month) <= hi and pid not in hit_partitions:
                    hit_partitions.append(pid)
            interpolation_trace.append(
                {
                    "bucket_index": key,
                    "bucket_label": bucket.get("boundary_label"),
                    "stored_count": None,
                    "overlap_factor": round(factor, 6),
                    "contribution_rows": round(approx_contrib, 4),
                    "path": "approx_single_col_ccf",
                }
            )
            continue

        count = joint_map.get((ra, key), 0)
        contribution = count * factor
        exact_rows += contribution
        if count > 0:
            any_exact_cell = True
        if count > 0 and contribution > 1e-9:
            for pid, month in zip(
                bucket.get("partition_ids", []), bucket.get("month_values", [])
            ):
                if lo <= int(month) <= hi and pid not in hit_partitions:
                    hit_partitions.append(pid)
        interpolation_trace.append(
            {
                "bucket_index": key,
                "bucket_label": bucket.get("boundary_label"),
                "stored_count": count,
                "overlap_factor": round(factor, 6),
                "contribution_rows": round(contribution, 4),
                "path": "joint_freq_interpolation",
            }
        )

    pair_rows = exact_rows + approx_rows

    if approx_hits and not any_exact_cell and exact_rows <= 1e-9:
        result = _fallback_result(
            base_trace,
            reason="approx_bucket_covered",
            cat_value=cat_value,
            lo=lo,
            hi=hi,
            histograms=histograms,
            n_rows=n_rows,
            year=year,
            ccf=ccf,
            approx_hits=approx_hits,
        )
        result["interpolation_trace"] = interpolation_trace
        result["pair_rows_est"] = pair_rows
        result["pair_sel"] = pair_rows / n_rows if n_rows else 0.0
        result["hit_partitions"] = sorted(hit_partitions) or result["hit_partitions"]
        result["exact_joint_rows"] = round(exact_rows, 4)
        result["approx_fallback_rows"] = round(approx_rows, 4)
        return result

    pair_sel = pair_rows / n_rows if n_rows else 0.0
    if approx_hits:
        mode = "joint_with_approx_fallback"
    elif any_partial:
        mode = "joint_interpolated"
    else:
        mode = "joint_exact"
    return {
        **base_trace,
        "mode": mode,
        "pair_sel": pair_sel,
        "pair_rows_est": pair_rows,
        "exact_joint_rows": round(exact_rows, 4),
        "approx_fallback_rows": round(approx_rows, 4),
        "hit_partitions": sorted(hit_partitions),
        "approx_hits": approx_hits,
        "interpolation_trace": interpolation_trace,
        "fallback": None,
    }


def registry_to_payload(registry: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "object_type": "multi_column_stats_registry",
        "count": len(registry),
        "stats_objects": [registry[pair_id] for pair_id in sorted(registry)],
    }


def load_registry(path: str | Path) -> dict[str, dict[str, Any]]:
    from pathlib import Path

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    objects = payload["stats_objects"] if "stats_objects" in payload else payload
    return {obj["pair_id"]: obj for obj in objects}
