"""计权账目、参数偏差与加权统计量的确定性计算。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .dataset import PhenologyDataset
from .engine import EpochResult
from .model import flatten_params, scalar_param_ids


@dataclass
class AccountingAudit:
    declared_total: int
    counted_total: int
    matched: int
    num_samples: int
    match_ratio: float
    double_counted: list[int]      # 实际次数 > 声明权重
    never_counted: list[int]       # 实际次数 = 0
    mismatched: list[int]
    high_weight_mismatches: list[int]


@dataclass
class ParamAudit:
    num_params: int
    within_tol: int
    within_ratio: float
    first_violation: str           # 标量参数标识；无越界为 ""
    max_relative_diff: float
    diffs: np.ndarray              # 逐标量相对偏差（供留存与复跑比对）


def audit_accounting(
    ds: PhenologyDataset, tier: str, result: EpochResult
) -> AccountingAudit:
    declared = ds.weights[tier]
    counted = np.zeros(ds.num_samples, dtype=np.int64)
    for sample_id, count in result.account_counts.items():
        counted[sample_id] = count

    diff = counted - declared
    double = ds.sample_ids[diff > 0].tolist()
    never = ds.sample_ids[counted == 0].tolist()
    mismatched = ds.sample_ids[diff != 0].tolist()
    matched = int(np.sum(diff == 0))

    high_mask = declared >= ds.cfg.high_weight_threshold
    high_mismatch = ds.sample_ids[(diff != 0) & high_mask].tolist()

    return AccountingAudit(
        declared_total=int(declared.sum()),
        counted_total=int(counted.sum()),
        matched=matched,
        num_samples=ds.num_samples,
        match_ratio=matched / ds.num_samples,
        double_counted=double,
        never_counted=never,
        mismatched=mismatched,
        high_weight_mismatches=high_mismatch,
    )


def relative_param_diffs(
    reference: dict[str, np.ndarray],
    candidate: dict[str, np.ndarray],
    cfg,
) -> tuple[np.ndarray, list[str]]:
    ref_flat = flatten_params(reference)
    cand_flat = flatten_params(candidate)
    denom = np.maximum(np.abs(ref_flat), 1e-12)
    diffs = np.abs(cand_flat - ref_flat) / denom
    return diffs, scalar_param_ids(cfg)


def audit_params(
    reference: dict[str, np.ndarray],
    candidate: dict[str, np.ndarray],
    cfg,
) -> ParamAudit:
    diffs, param_ids = relative_param_diffs(reference, candidate, cfg)
    within_mask = diffs <= cfg.param_rel_tol
    violations = np.flatnonzero(~within_mask)
    first = param_ids[int(violations[0])] if violations.size else ""
    return ParamAudit(
        num_params=diffs.size,
        within_tol=int(within_mask.sum()),
        within_ratio=float(within_mask.mean()),
        first_violation=first,
        max_relative_diff=float(diffs.max()),
        diffs=diffs,
    )


def weighted_statistics(ds: PhenologyDataset, tier: str) -> dict[str, float]:
    """按声明权重对该轮所有出现次数计算的加权统计量（真值口径）。"""
    weights = ds.weights[tier].astype(np.float64)
    total_weight = weights.sum()
    # 逐特征均值：对每个样本输入的有效步均值再按权重聚合
    effective = ds.valid_masks.sum(axis=1, keepdims=True)
    step_mean = (ds.inputs * ds.valid_masks[..., None]).sum(axis=1) / np.maximum(
        effective, 1.0
    )
    feature_mean = (step_mean * weights[:, None]).sum(axis=0) / total_weight
    label_dist = np.zeros(ds.cfg.num_classes, dtype=np.float64)
    for cls in range(ds.cfg.num_classes):
        label_dist[cls] = weights[ds.labels == cls].sum() / total_weight
    rare_share = weights[ds.is_rare].sum() / total_weight
    stats = {
        "weight_total": float(total_weight),
        "rare_weight_share": float(rare_share),
        "label_entropy": float(-(label_dist * np.log(label_dist + 1e-300)).sum()),
    }
    for idx, value in enumerate(feature_mean):
        stats[f"feature_mean_{idx}"] = float(value)
    for cls, value in enumerate(label_dist):
        stats[f"label_share_{cls}"] = float(value)
    return stats


def compare_statistics(
    reference_stats: dict[str, float],
    candidate_stats: dict[str, float],
) -> dict[str, float]:
    keys = sorted(reference_stats)
    return {key: abs(candidate_stats[key] - reference_stats[key]) for key in keys}


def weighted_statistics_from_account(
    ds: PhenologyDataset, tier: str, account_counts: dict[int, int]
) -> dict[str, float]:
    """按恢复轮“实际落账次数”重算加权统计量。

    与 weighted_statistics 的声明权重口径相对：若恢复路径出现重复计入或
    丢失，这里的有效权重向量会偏离声明值，统计量偏差随之暴露。
    """
    effective = np.zeros(ds.num_samples, dtype=np.float64)
    for sample_id, count in account_counts.items():
        effective[sample_id] = count
    total_weight = effective.sum()
    valid_steps = ds.valid_masks.sum(axis=1, keepdims=True)
    step_mean = (ds.inputs * ds.valid_masks[..., None]).sum(axis=1) / np.maximum(
        valid_steps, 1.0
    )
    feature_mean = (step_mean * effective[:, None]).sum(axis=0) / max(
        total_weight, 1.0
    )
    label_dist = np.zeros(ds.cfg.num_classes, dtype=np.float64)
    for cls in range(ds.cfg.num_classes):
        label_dist[cls] = effective[ds.labels == cls].sum() / max(
            total_weight, 1.0
        )
    rare_share = effective[ds.is_rare].sum() / max(total_weight, 1.0)
    stats = {
        "weight_total": float(total_weight),
        "rare_weight_share": float(rare_share),
        "label_entropy": float(-(label_dist * np.log(label_dist + 1e-300)).sum()),
    }
    for idx, value in enumerate(feature_mean):
        stats[f"feature_mean_{idx}"] = float(value)
    for cls, value in enumerate(label_dist):
        stats[f"label_share_{cls}"] = float(value)
    return stats
