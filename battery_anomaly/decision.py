"""期望处置代价、阈值网格搜索、稳定排序与三种口径分流对比。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config

POLICIES = ("raw_fixed", "calibrated_fixed", "cost_optimal")
POLICY_LABELS = {
    "raw_fixed": "未校准概率阈值(0.5)",
    "calibrated_fixed": "校准后概率阈值(0.5)",
    "cost_optimal": "代价最优阈值",
}


def expected_cost_matrix(prob: np.ndarray, cost_fp: float = config.COST_FP,
                         cost_fn: float = config.COST_FN) -> np.ndarray:
    """返回每块电池两种动作的期望代价：[n, 2] -> (送检, 留服役)。"""
    prob = np.asarray(prob, dtype=np.float64)
    inspect = (1.0 - prob) * cost_fp
    keep = prob * cost_fn
    return np.column_stack([inspect, keep])


def threshold_grid(prob: np.ndarray) -> np.ndarray:
    """固定阈值网格：0~1 等距网格并合并去重的概率候选点。"""
    grid = np.linspace(0.0, 1.0, 201)
    candidates = np.unique(np.concatenate([grid, np.round(prob, 10), [0.0, 1.0]]))
    return np.sort(candidates)


def decisions_at(prob: np.ndarray, threshold: float) -> np.ndarray:
    """概率 >= 阈值即送检（1），否则继续服役（0）。"""
    return (np.asarray(prob) > threshold - config.PROB_EPS).astype(int)


def total_expected_cost(prob: np.ndarray, labels: np.ndarray, threshold: float,
                        cost_fp: float = config.COST_FP,
                        cost_fn: float = config.COST_FN) -> float:
    dec = decisions_at(prob, threshold)
    ec = expected_cost_matrix(prob, cost_fp, cost_fn)
    return float(np.where(dec == 1, ec[:, 0], ec[:, 1]).sum())


def confusion(labels: np.ndarray, decisions: np.ndarray) -> dict:
    tp = int(np.sum((decisions == 1) & (labels == 1)))
    fp = int(np.sum((decisions == 1) & (labels == 0)))
    fn = int(np.sum((decisions == 0) & (labels == 1)))
    tn = int(np.sum((decisions == 0) & (labels == 0)))
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn}


def realized_cost(cm: dict, cost_fp: float = config.COST_FP,
                  cost_fn: float = config.COST_FN) -> float:
    return cm["fp"] * cost_fp + cm["fn"] * cost_fn


def cost_weighted_fdr(cm: dict, cost_fp: float = config.COST_FP,
                      cost_fn: float = config.COST_FN) -> dict:
    """代价加权误检率：误检代价 / 全部错误代价；同时给出标准 FDR。"""
    fp_cost = cm["fp"] * cost_fp
    fn_cost = cm["fn"] * cost_fn
    err_cost = fp_cost + fn_cost
    predicted_pos = cm["tp"] + cm["fp"]
    return {
        "cw_fdr": float(fp_cost / err_cost) if err_cost > 0 else 0.0,
        "fdr": float(cm["fp"] / predicted_pos) if predicted_pos > 0 else 0.0,
        "fp_cost": fp_cost,
        "fn_cost": fn_cost,
    }


@dataclass
class ThresholdSearch:
    threshold: float
    expected_total_cost: float
    grid: np.ndarray
    grid_cost: np.ndarray
    confusion: dict
    realized_total_cost: float
    cw_fdr: dict


def search_optimal_threshold(prob: np.ndarray, labels: np.ndarray,
                             cost_fp: float = config.COST_FP,
                             cost_fn: float = config.COST_FN) -> ThresholdSearch:
    grid = threshold_grid(prob)
    grid_cost = np.array([total_expected_cost(prob, labels, t, cost_fp, cost_fn)
                          for t in grid])
    best = int(np.argmin(grid_cost))
    threshold = float(grid[best])
    dec = decisions_at(prob, threshold)
    cm = confusion(labels, dec)
    return ThresholdSearch(
        threshold=threshold,
        expected_total_cost=float(grid_cost[best]),
        grid=grid, grid_cost=grid_cost,
        confusion=cm,
        realized_total_cost=realized_cost(cm, cost_fp, cost_fn),
        cw_fdr=cost_weighted_fdr(cm, cost_fp, cost_fn),
    )


def stable_ranking(cell_ids: np.ndarray, calibrated_prob: np.ndarray) -> pd.DataFrame:
    """校准后概率降序；概率差 <= PROB_EPS 视为并列，按试验编号升序稳定排列。"""
    order = sorted(range(len(cell_ids)),
                   key=lambda i: (-round(float(calibrated_prob[i]), 9), cell_ids[i]))
    # 把通过 PROB_EPS 相邻判据连通的所有位置并入同一并列带。
    group_of = list(range(len(order)))

    def find(k: int) -> int:
        while group_of[k] != k:
            group_of[k] = group_of[group_of[k]]
            k = group_of[k]
        return k

    for pos in range(1, len(order)):
        prev_p = float(calibrated_prob[order[pos - 1]])
        cur_p = float(calibrated_prob[order[pos]])
        if abs(cur_p - prev_p) <= config.PROB_EPS:
            group_of[find(pos)] = find(pos - 1)
    first_position = {}
    for pos in range(len(order)):
        root = find(pos)
        first_position.setdefault(root, pos + 1)
    rank_rows = []
    for pos, i in enumerate(order, start=1):
        prob = float(calibrated_prob[i])
        rank_rows.append({
            "rank": pos,
            "tie_group_rank": first_position[find(pos - 1)],
            "cell_id": cell_ids[i],
            "calibrated_prob": prob,
        })
    return pd.DataFrame(rank_rows)


def build_policy_frame(cell_ids: np.ndarray, labels: np.ndarray,
                       raw_prob: np.ndarray, cal_prob: np.ndarray,
                       cost_search: ThresholdSearch) -> pd.DataFrame:
    thresholds = {
        "raw_fixed": config.FIXED_THRESHOLD,
        "calibrated_fixed": config.FIXED_THRESHOLD,
        "cost_optimal": cost_search.threshold,
    }
    probs = {"raw_fixed": raw_prob, "calibrated_fixed": cal_prob,
             "cost_optimal": cal_prob}
    frame = pd.DataFrame({"cell_id": cell_ids, "true_label": labels,
                          "raw_prob": raw_prob, "calibrated_prob": cal_prob})
    for policy in POLICIES:
        frame[f"{policy}_decision"] = decisions_at(probs[policy], thresholds[policy])
        frame[f"{policy}_threshold"] = thresholds[policy]
    return frame


def _change_reason(row, cost_threshold: float) -> str:
    raw_dec = row["raw_fixed_decision"]
    cal_dec = row["calibrated_fixed_decision"]
    cost_dec = row["cost_optimal_decision"]
    if raw_dec == cal_dec == cost_dec:
        return "三口径一致"
    reasons = []
    if raw_dec != cal_dec:
        reasons.append("校准偏移")
    if cal_dec != cost_dec:
        near_edge = abs(row["calibrated_prob"] - cost_threshold) <= config.PROB_EPS * 100
        reasons.append("排序临界" if near_edge else "代价权重")
    if raw_dec != cost_dec and "校准偏移" not in reasons and "代价权重" not in reasons:
        reasons.append("代价权重")
    return "+".join(reasons)


def compare_policies(policy_frame: pd.DataFrame,
                     cost_search: ThresholdSearch) -> pd.DataFrame:
    rows = []
    for _, row in policy_frame.iterrows():
        reason = _change_reason(row, cost_search.threshold)
        routing = {p: ("送检观察" if row[f"{p}_decision"] == 1 else "继续服役")
                   for p in POLICIES}
        rows.append({
            "cell_id": row["cell_id"],
            "true_label": int(row["true_label"]),
            "raw_prob": float(row["raw_prob"]),
            "calibrated_prob": float(row["calibrated_prob"]),
            "raw_fixed_routing": routing["raw_fixed"],
            "calibrated_fixed_routing": routing["calibrated_fixed"],
            "cost_optimal_routing": routing["cost_optimal"],
            "change_source": reason,
        })
    out = pd.DataFrame(rows)
    return out.sort_values("cell_id", kind="mergesort").reset_index(drop=True)


def critical_cells(policy_frame: pd.DataFrame, cost_search: ThresholdSearch) -> pd.DataFrame:
    """临界电池：校准后概率落在最优阈值附近（±0.05）或恰在阈值并列带内。"""
    t = cost_search.threshold
    mask = np.abs(policy_frame["calibrated_prob"].to_numpy() - t) <= max(0.05, config.PROB_EPS * 100)
    cols = ["cell_id", "true_label", "calibrated_prob", "cost_optimal_decision"]
    return policy_frame.loc[mask, cols].sort_values(
        "calibrated_prob", ascending=False, kind="mergesort").reset_index(drop=True)
