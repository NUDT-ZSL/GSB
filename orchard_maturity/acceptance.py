"""验收自检：用生成器内嵌真值核对传播排序、伪标签精度、边界剔除与基线收益。"""

from __future__ import annotations

from typing import Any

import numpy as np

from .classifier import accuracy_on
from .data import prepare_dataset, stratified_holdout
from .errors import AcceptanceFailedError
from .pipeline import execute_pipeline
from .storage import ResultStore, utc_now_iso, write_json


def spearman_correlation(x: np.ndarray, y: np.ndarray) -> float:
    """带 ties 平均秩的 Spearman 秩相关（仅依赖 NumPy）。"""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)

    def average_ranks(values: np.ndarray) -> np.ndarray:
        order = np.argsort(values, kind="mergesort")
        ranks = np.empty(values.size, dtype=float)
        sorted_values = values[order]
        start = 0
        while start < values.size:
            end = start + 1
            while end < values.size and sorted_values[end] == sorted_values[start]:
                end += 1
            ranks[order[start:end]] = (start + end - 1) / 2.0 + 1.0
            start = end
        return ranks

    rx = average_ranks(x)
    ry = average_ranks(y)
    rx_c = rx - rx.mean()
    ry_c = ry - ry.mean()
    denom = float(np.sqrt((rx_c ** 2).sum() * (ry_c ** 2).sum()))
    if denom == 0:
        return 0.0
    return float((rx_c * ry_c).sum() / denom)


def _check(name: str, passed: bool, value: Any, threshold: Any, description: str,
           critical: bool = True) -> dict[str, Any]:
    return {
        "check": name,
        "passed": bool(passed),
        "critical": critical,
        "value": value,
        "threshold": threshold,
        "description": description,
    }


def run_acceptance(cfg: dict[str, Any], store: ResultStore | None = None) -> dict[str, Any]:
    acc_cfg = cfg.get("acceptance", {})
    if store is None:
        store = ResultStore(cfg["output"]["results_dir"])
    report_dir = store.acceptance_dir / "latest"
    report_dir.mkdir(parents=True, exist_ok=True)

    cleaned = prepare_dataset(cfg)
    outcome = execute_pipeline(
        cleaned, cfg,
        artifact_dir=report_dir / "business_run",
        run_id="acceptance_business_run",
    )

    checks: list[dict[str, Any]] = []

    rho = spearman_correlation(cleaned.ripeness, outcome.prop.expected_class_index)
    rho_min = float(acc_cfg.get("rank_spearman_min", 0.85))
    checks.append(_check(
        "propagation_score_rank_vs_truth",
        rho >= rho_min, value=round(rho, 6), threshold=f">= {rho_min}",
        description="传播期望成熟度序号与生成器连续成熟度潜变量的 Spearman 秩相关",
    ))

    prop_acc = float(np.mean(outcome.prop.top1 == cleaned.labels))
    prop_acc_min = float(acc_cfg.get("prop_accuracy_min", 0.80))
    checks.append(_check(
        "propagation_argmax_accuracy_vs_truth",
        prop_acc >= prop_acc_min, value=round(prop_acc, 6), threshold=f">= {prop_acc_min}",
        description="传播 argmax 类别与内嵌真值一致的比例（全部分块，仅用于验收核对）",
    ))

    accepted = outcome.accepted_records
    if accepted:
        correct = sum(
            1 for rec in accepted
            if int(cleaned.labels[rec["chunk_index"]]) == int(rec["pseudo_label"])
        )
        precision = correct / len(accepted)
    else:
        correct, precision = 0, 0.0
    precision_min = float(acc_cfg.get("pseudo_precision_min", 0.90))
    checks.append(_check(
        "pseudo_label_precision_vs_truth",
        precision >= precision_min and len(accepted) >= 30,
        value={"accepted": len(accepted), "correct": correct, "precision": round(precision, 6)},
        threshold=f"precision >= {precision_min} 且采纳数 >= 30",
        description="逐轮采纳伪标签类别与内嵌真值的准确率（伪标签纯度）",
    ))

    width = float(acc_cfg.get("boundary_band_width", cfg["generator"]["boundary_width"]))
    t1, t2 = cleaned.thresholds
    boundary_truth_mask = (
        np.minimum(np.abs(cleaned.ripeness - t1), np.abs(cleaned.ripeness - t2)) < width
    )
    pool_set = set(int(i) for i in outcome.pool_idx)
    boundary_pool_idx = [
        i for i in np.where(boundary_truth_mask)[0] if i in pool_set
    ]
    ever_accepted = {rec["chunk_index"] for rec in accepted}
    boundary_rejected = [i for i in boundary_pool_idx if i not in ever_accepted]
    reject_rate = (len(boundary_rejected) / len(boundary_pool_idx)) if boundary_pool_idx else 0.0
    reject_min = float(acc_cfg.get("boundary_reject_rate_min", 0.70))
    low_conf_rule_hits = sum(
        1 for rp in outcome.rounds for rec in rp["rejected"]
        if rec["chunk_index"] in set(boundary_pool_idx)
        and rec["rule"] in {"REJECT_LOW_PROP_CONFIDENCE",
                            "REJECT_LOW_CONFIDENCE_AND_HIGH_DISAGREEMENT",
                            "REJECT_BOUNDARY_LOW_PROP_CONFIDENCE",
                            "REJECT_BOUNDARY_LOW_CONF_AND_HIGH_DISAGREE"}
    )
    checks.append(_check(
        "boundary_samples_low_confidence_rejection",
        reject_rate >= reject_min,
        value={
            "true_boundary_in_pool": len(boundary_pool_idx),
            "never_accepted": len(boundary_rejected),
            "rejection_rate": round(reject_rate, 6),
            "boundary_band_width": width,
            "low_conf_rule_reject_records": low_conf_rule_hits,
        },
        threshold=f"边界样本最终剔除率 >= {reject_min}",
        description="潜变量落在阈值附近的边界分块应主要被低置信/高分歧规则剔除",
    ))

    holdout_idx = stratified_holdout(
        cleaned.labels,
        float(cfg["experiment"]["holdout_ratio"]),
        int(cfg["experiment"]["experiment_seed"]) + 7,
    )
    held_outcome = execute_pipeline(
        cleaned, cfg,
        artifact_dir=report_dir / "heldout_run",
        holdout_idx=holdout_idx,
        run_id="acceptance_heldout_run",
    )
    baseline_acc = accuracy_on(held_outcome.seed_clf,
                               cleaned.features[holdout_idx], cleaned.labels[holdout_idx])
    pseudo_acc = accuracy_on(held_outcome.final_clf,
                             cleaned.features[holdout_idx], cleaned.labels[holdout_idx])
    gain = pseudo_acc - baseline_acc
    gain_min = float(acc_cfg.get("gain_min", 0.0))
    checks.append(_check(
        "pseudo_label_gain_over_seed_baseline",
        gain >= gain_min,
        value={
            "baseline_seed_only_accuracy": round(baseline_acc, 6),
            "pseudo_augmented_accuracy": round(pseudo_acc, 6),
            "gain": round(gain, 6),
            "holdout_size": int(holdout_idx.size),
            "accepted_pseudo": held_outcome.accepted_count,
        },
        threshold=f"gain >= {gain_min}",
        description="同一样本同一留出集上，伪标签增强分类器相对仅种子基线的准确率收益",
    ))

    critical_failed = [c for c in checks if c["critical"] and not c["passed"]]
    report = {
        "generated_at": utc_now_iso(),
        "generator_seed": int(cfg["generator"]["seed"]),
        "config_key_snapshot": {
            "seed_ratio": float(cfg["seeds"]["ratio"]),
            "propagation_tol": float(cfg["propagation"]["tol"]),
            "propagation_max_iter": int(cfg["propagation"]["max_iter"]),
            "pseudo_rounds": int(cfg["pseudo"]["rounds"]),
            "conf_min": float(cfg["pseudo"]["conf_min"]),
            "disagree_max": float(cfg["pseudo"]["disagree_max"]),
        },
        "all_passed": not critical_failed,
        "failed_checks": [c["check"] for c in critical_failed],
        "checks": checks,
        "headline_metrics": {
            "prop_spearman_rho": round(rho, 6),
            "prop_accuracy": round(prop_acc, 6),
            "pseudo_precision": round(precision, 6),
            "boundary_rejection_rate": round(reject_rate, 6),
            "baseline_accuracy": round(baseline_acc, 6),
            "pseudo_accuracy": round(pseudo_acc, 6),
            "gain": round(gain, 6),
        },
    }
    write_json(report_dir / "acceptance_report.json", report)
    write_json(store.acceptance_dir / "acceptance_report.json", report)
    if critical_failed:
        raise AcceptanceFailedError(
            "验收自检未通过: " + ", ".join(c["check"] for c in critical_failed),
            details={"failed_checks": [c["check"] for c in critical_failed],
                     "report": str(store.acceptance_dir / "acceptance_report.json")},
        )
    return report


def format_acceptance_report(report: dict[str, Any]) -> str:
    lines = ["验收自检结果", "=" * 60]
    for check in report["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        lines.append(f"[{mark}] {check['check']}")
        lines.append(f"       {check['description']}")
        lines.append(f"       value={check['value']} threshold={check['threshold']}")
    lines.append("-" * 60)
    lines.append(f"总体: {'全部通过' if report['all_passed'] else '存在未通过项'}")
    return "\n".join(lines)
