"""基础配比与调整配比的对比、置信说明与推荐报告。"""

from __future__ import annotations

import numpy as np


def _final_validation(evidence: dict) -> dict:
    return evidence["stage_evidence"][-1]["validation"]


def _paired_bootstrap_ci(
    base_losses: np.ndarray,
    adj_losses: np.ndarray,
    rng: np.random.Generator,
    bootstrap_samples: int,
) -> dict:
    """对同序验证样本重采样，估计 (调整-基础) 损失差的 95% 置信区间。"""
    paired_count = min(len(base_losses), len(adj_losses))
    base_losses = base_losses[:paired_count]
    adj_losses = adj_losses[:paired_count]
    boot_deltas = np.empty(bootstrap_samples, dtype=np.float64)
    for index in range(bootstrap_samples):
        pick = rng.integers(0, paired_count, size=paired_count)
        boot_deltas[index] = adj_losses[pick].mean() - base_losses[pick].mean()
    lower, upper = np.percentile(boot_deltas, [2.5, 97.5])
    return {"lower_95": float(lower), "upper_95": float(upper), "paired_n": paired_count}


def compare_runs(baseline: dict, adjusted: dict, seed: int,
                 bootstrap_samples: int = 2000,
                 general_cost_tolerance: float = 0.2) -> dict:
    """比较同种子同总步数下两方案的最终阶段验证指标。"""
    base_val = _final_validation(baseline)
    adj_val = _final_validation(adjusted)
    domains = sorted(base_val)
    rng = np.random.default_rng(seed)

    rows = []
    for domain in domains:
        base = base_val[domain]
        adj = adj_val[domain]
        base_loss = base.get("val_loss")
        adj_loss = adj.get("val_loss")
        delta = adj_loss - base_loss if base_loss is not None and adj_loss is not None else None
        ci = None
        if delta is not None:
            ci = _paired_bootstrap_ci(
                np.asarray(base["per_example_losses"], dtype=np.float64),
                np.asarray(adj["per_example_losses"], dtype=np.float64),
                rng,
                bootstrap_samples,
            )
        rows.append(
            {
                "domain": domain,
                "baseline_val_loss": base_loss,
                "adjusted_val_loss": adj_loss,
                "loss_delta_adjusted_minus_baseline": delta,
                "bootstrap_95_ci": ci,
                "baseline_term_recall_at_5": base.get("term_recall_at_5"),
                "adjusted_term_recall_at_5": adj.get("term_recall_at_5"),
                "recall_delta": (
                    None
                    if base.get("term_recall_at_5") is None
                    or adj.get("term_recall_at_5") is None
                    else adj["term_recall_at_5"] - base["term_recall_at_5"]
                ),
                "baseline_distinct_coverage": base.get("distinct_term_coverage"),
                "adjusted_distinct_coverage": adj.get("distinct_term_coverage"),
            }
        )

    term_rows = [
        row for row in rows
        if row["loss_delta_adjusted_minus_baseline"] is not None
        and row["baseline_term_recall_at_5"] is not None
    ]
    mean_term_delta = (
        float(np.mean([row["loss_delta_adjusted_minus_baseline"] for row in term_rows]))
        if term_rows else None
    )
    general_row = next(
        (row for row in rows if row["baseline_term_recall_at_5"] is None), None
    )
    recommend = _recommendation(
        term_rows, general_row, mean_term_delta, general_cost_tolerance
    )
    return {
        "seed": seed,
        "bootstrap_samples": bootstrap_samples,
        "general_cost_tolerance": general_cost_tolerance,
        "baseline_final_train_loss": baseline["final_train_loss"],
        "adjusted_final_train_loss": adjusted["final_train_loss"],
        "domain_comparison": rows,
        "mean_term_domain_loss_delta": mean_term_delta,
        "recommendation": recommend,
    }


def _recommendation(term_rows, general_row, mean_term_delta, tolerance) -> dict:
    every_term_loss_improved = bool(term_rows) and all(
        row["loss_delta_adjusted_minus_baseline"] < 0 for row in term_rows
    )
    term_loss_improved = bool(term_rows) and mean_term_delta < 0
    recall_deltas = [
        row["recall_delta"] for row in term_rows if row["recall_delta"] is not None
    ]
    recall_improved = bool(recall_deltas) and max(recall_deltas) > 0
    general_delta = (
        None
        if general_row is None
        or general_row["loss_delta_adjusted_minus_baseline"] is None
        else general_row["loss_delta_adjusted_minus_baseline"]
    )
    general_ok = (
        general_delta is None or general_delta < tolerance
    )
    if term_loss_improved and recall_improved and general_ok:
        choice = "adjusted"
        rationale = (
            "调整配比上采样术语/技术源后，专业领域平均验证损失下降且至少一个领域术语召回提升，"
            f"通用源下采样的验证损失代价 {general_delta} 小于容差 {tolerance}。"
        )
    else:
        choice = "baseline"
        rationale = "调整配比未同时满足专业增益与通用稳定性条件，保留基础配比更稳妥。"
    tradeoff = (
        "上采样受单源 max_epochs 上限约束，触顶来源会让出缺口由其他来源再分配；"
        "下采样通用网页可压缩冗余 token，但保留最低份额以维持通用表示。"
    )
    return {
        "recommended_mixture": choice,
        "rationale": rationale,
        "tradeoff_note": tradeoff,
        "mean_term_domain_loss_delta": mean_term_delta,
        "general_loss_delta": general_delta,
        "term_loss_improved": term_loss_improved,
        "every_term_domain_loss_improved": every_term_loss_improved,
        "recall_improved": recall_improved,
        "general_within_tolerance": general_ok,
    }
