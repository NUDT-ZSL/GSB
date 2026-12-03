"""块大小 x 缩放粒度组合重跑、访存统计、对比表与可复算推荐。"""

from __future__ import annotations
from pathlib import Path
from typing import Any

import numpy as np

from .runner import ComboResult, run_combo
from .store import save_npy, write_csv, write_json


TABLE_COLUMNS = [
    "sweep_order", "combo_id", "granularity", "block_size",
    "max_abs_err", "mean_abs_err", "rmse", "rank_position_mae",
    "top1_agreement", "top1_mismatches",
    "n_over_tol_elements", "n_artifacts_over_tol",
    "saturation_events", "saturation_truncation_real_max",
    "n_scale_groups", "n_scale_pairs",
    "gemm_calls", "tiles_executed",
    "feature_code_bytes_read", "weight_code_bytes_read",
    "accumulator_bytes_touched", "logical_bytes_total",
    "elapsed_ms", "recommend_cost",
]


def run_sweep(cfg: dict[str, Any], data, fp_scores: np.ndarray,
              combo_dir) -> tuple[list[ComboResult], list[dict[str, Any]]]:
    """按配置候选笛卡尔积重跑量化路径，并把每个组合产物写入 combo_dir。"""
    combos: list[ComboResult] = []
    rows: list[dict[str, Any]] = []
    order_index = 0
    for granularity in cfg["scale_granularities"]:
        for block_size in cfg["block_size_candidates"]:
            result = run_combo(
                cfg, data.X, data.W, data.blocks, granularity, int(block_size),
                fp_scores=fp_scores, calibration={"mode": "extrema"},
                compute_nosat=False, record_trace=True)
            combos.append(result)
            row = row_from_result(result)
            row["sweep_order"] = order_index
            order_index += 1
            rows.append(row)
            save_combo_artifacts(Path(combo_dir) / result.combo_id, result)
    costs = recommendation_costs(rows, cfg)
    for row, cost in zip(rows, costs):
        row["recommend_cost"] = cost
    return combos, rows


def row_from_result(result: ComboResult) -> dict[str, Any]:
    m = result.metrics
    st = m.get("trace_stats", {})
    return {
        "combo_id": result.combo_id,
        "granularity": result.granularity,
        "block_size": result.block_size,
        "max_abs_err": round(float(m.get("max_abs_err", np.nan)), 9),
        "mean_abs_err": round(float(m.get("mean_abs_err", np.nan)), 9),
        "rmse": round(float(m.get("rmse", np.nan)), 9),
        "rank_position_mae": round(float(m.get("rank_position_mae", np.nan)), 6),
        "top1_agreement": round(float(m.get("top1_agreement", 0.0)), 6),
        "top1_mismatches": int(m.get("top1_mismatches", 0)),
        "n_over_tol_elements": int(m.get("n_over_tol_elements", 0)),
        "n_artifacts_over_tol": int(m.get("n_artifacts_over_tol", 0)),
        "saturation_events": int(m.get("saturation_events", 0)),
        "saturation_truncation_real_max": round(
            float(m.get("saturation_truncation_real_max", 0.0)), 9),
        "n_scale_groups": int(m.get("n_scale_groups", 0)),
        "n_scale_pairs": int(m.get("n_scale_pairs", 0)),
        "gemm_calls": int(st.get("gemm_calls", 0)),
        "tiles_executed": int(st.get("tiles_executed", 0)),
        "feature_code_bytes_read": int(st.get("feature_code_bytes_read", 0)),
        "weight_code_bytes_read": int(st.get("weight_code_bytes_read", 0)),
        "accumulator_bytes_touched": int(st.get("accumulator_bytes_touched", 0)),
        "logical_bytes_total": int(st.get("logical_bytes_total", 0)),
        "elapsed_ms": round(float(st.get("elapsed_ms", 0.0)), 4),
        "recommend_cost": None,
    }


def save_combo_artifacts(dir_path, result: ComboResult) -> None:
    d = Path(dir_path)
    d.mkdir(parents=True, exist_ok=True)
    save_npy(d / "scores_quant.npy", result.scores)
    save_npy(d / "order.npy", result.order)
    write_json(d / "metrics.json", result.metrics)
    write_json(d / "trace.json", result.trace)
    events = result.x_q.events + result.w_q.events
    write_json(d / "saturation_events.json", events)
    rankings_rows = []
    for i in range(result.order.shape[0]):
        rankings_rows.append({
            "artifact_index": i,
            "artifact_id": f"A{i + 1:03d}",
            "ranking": "|".join(f"T{int(j) + 1:02d}" for j in result.order[i]),
            "top1": f"T{int(result.order[i, 0]) + 1:02d}",
        })
    write_csv(d / "rankings.csv", rankings_rows)


def _minmax(values: list[float]) -> list[float]:
    lo, hi = min(values), max(values)
    if hi - lo <= 1e-15:
        return [0.0 for _ in values]
    return [(v - lo) / (hi - lo) for v in values]


def recommendation_costs(rows: list[dict[str, Any]], cfg: dict[str, Any]) -> list[float]:
    """可复算的加权归一化代价（越小越优）。

    四个分量：最大绝对误差(精度)、排序位置 MAE(排序)、逻辑访存字节(访存)、
    缩放参数组数(标定/表开销)。权重来自配置 recommendation_weights。
    """
    w = cfg["recommendation_weights"]
    acc = _minmax([float(r["max_abs_err"]) for r in rows])
    rank = _minmax([float(r["rank_position_mae"]) for r in rows])
    mem = _minmax([float(r["logical_bytes_total"]) for r in rows])
    scale = _minmax([float(r["n_scale_pairs"]) for r in rows])
    costs = []
    for idx in range(len(rows)):
        cost = (w["accuracy"] * acc[idx] + w["ranking"] * rank[idx]
                + w["memory"] * mem[idx] + w["scale_overhead"] * scale[idx])
        costs.append(float(cost))
    return costs


def build_recommendation(rows: list[dict[str, Any]], cfg: dict[str, Any]) -> dict[str, Any]:
    weights = cfg["recommendation_weights"]
    ordered = sorted(rows, key=lambda r: (r["recommend_cost"], r.get("sweep_order", 0)))
    winner = ordered[0]
    zero_top1 = [r["combo_id"] for r in rows
                 if r["top1_mismatches"] == 0 and r["saturation_events"] == 0]

    def basis_for(r: dict[str, Any], rank_no: int) -> str:
        best_err = min(x["max_abs_err"] for x in rows)
        best_rank_mae = min(x["rank_position_mae"] for x in rows)
        best_mem = min(x["logical_bytes_total"] for x in rows)
        bits = [
            f"最大绝对误差 {r['max_abs_err']:.4f}（全表最优 {best_err:.4f}）",
            f"Top1 一致率 {r['top1_agreement'] * 100:.1f}%（错位 {r['top1_mismatches']} 件）",
            f"排序位置 MAE {r['rank_position_mae']:.4f}（全表最优 {best_rank_mae:.4f}）",
            f"饱和截断 {r['saturation_events']} 处",
            f"逻辑访存 {r['logical_bytes_total']:,} 字节 / {r['gemm_calls']} 次整数 GEMM",
            f"缩放参数 {r['n_scale_pairs']} 组",
        ]
        if r["max_abs_err"] == best_err:
            bits.append("精度指标全表最优")
        if r["logical_bytes_total"] == best_mem:
            bits.append("访存统计为全表最低")
        return f"短名单第 {rank_no} 位（代价 {r['recommend_cost']:.4f}）：" + "；".join(bits) + "。"

    best_per_gran: dict[str, dict[str, Any]] = {}
    for r in ordered:
        best_per_gran.setdefault(r["granularity"], r)
    shortlist = sorted(best_per_gran.values(),
                       key=lambda r: (r["recommend_cost"], r.get("sweep_order", 0)))
    ranked = [
        {
            "rank": idx + 1,
            "combo_id": r["combo_id"],
            "granularity": r["granularity"],
            "block_size": r["block_size"],
            "recommend_cost": round(r["recommend_cost"], 9),
            "metrics": {k: r[k] for k in (
                "max_abs_err", "mean_abs_err", "rmse", "rank_position_mae",
                "top1_agreement", "top1_mismatches", "n_over_tol_elements",
                "saturation_events", "logical_bytes_total", "gemm_calls",
                "n_scale_pairs", "elapsed_ms")},
            "basis": basis_for(r, idx + 1),
        }
        for idx, r in enumerate(shortlist)
    ]

    quality_note = (
        f"获胜组合 Top1 错位 {winner['top1_mismatches']} 件、饱和事件 "
        f"{winner['saturation_events']} 处、超容差元素 {winner['n_over_tol_elements']} 个；"
        f"全表中 Top1 全对且无饱和的组合：{', '.join(zero_top1) if zero_top1 else '无'}。"
    )
    rationale = (
        f"推荐配置 {winner['combo_id']}：缩放粒度={winner['granularity']}，"
        f"累加块大小 block_size={winner['block_size']}，量化位宽={cfg['bit_width']}。"
        f"依据：加权归一化代价最低（{winner['recommend_cost']:.4f}，权重 "
        f"accuracy={weights['accuracy']}/ranking={weights['ranking']}/"
        f"memory={weights['memory']}/scale_overhead={weights['scale_overhead']}）；"
        f"其最大绝对误差 {winner['max_abs_err']:.4f}、Top1 一致率 "
        f"{winner['top1_agreement'] * 100:.1f}%、饱和 {winner['saturation_events']} 处、"
        f"逻辑访存 {winner['logical_bytes_total']:,} 字节。"
        "同一缩放粒度下误差不随 block_size 变化（int64 整数累加精确结合），"
        "块大小仅改变分块数、累加顺序与访存/调用统计；同代价按扫描声明顺序裁决。"
        f" {quality_note}"
    )
    if winner["granularity"] != cfg["primary"]["scale_granularity"] or \
            winner["block_size"] != cfg["primary"]["block_size"]:
        rationale += (f" 注意：当前配置 primary 为 "
                      f"{cfg['primary']['scale_granularity']}_bs{cfg['primary']['block_size']}，"
                      "与推荐不一致，建议按对比表切换。")

    return {
        "selection_rule": (
            "对 max_abs_err、rank_position_mae、logical_bytes_total、n_scale_pairs "
            "在全表做 min-max 归一化（常量维记 0），按配置权重加权求和得到 "
            "recommend_cost（越小越优）；全部组合参与排序，同代价按扫描声明顺序"
            "（粒度候选顺序 × 块大小候选顺序）裁决；再按粒度取最优形成短名单。"
            "验收脚本可由 comparison_table.csv 与配置权重独立复算。"),
        "weights": weights,
        "normalization": "min-max across all sweep rows; constant dimension -> 0",
        "zero_top1_no_saturation_combo_ids": zero_top1,
        "winner_id": winner["combo_id"],
        "winner": ranked[0] if ranked else None,
        "ranked_recommendations": ranked,
        "rationale": rationale,
    }


def write_comparison_table(path, rows: list[dict[str, Any]]) -> None:
    write_csv(path, rows, fieldnames=TABLE_COLUMNS)
