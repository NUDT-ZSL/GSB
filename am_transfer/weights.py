"""需求 3：密度比样本权重表、前 15% 分位裁剪、极端权重上界、改动台账与批次权重分布。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import config as C
from .dataset import Dataset


@dataclass
class WeightResult:
    target_batch: str
    equipment_state: str
    source_sample_ids: list[str]
    source_batch_ids: list[str]
    global_rows: np.ndarray
    raw_weight: np.ndarray
    q85_quantile: float
    q_clip_value: float
    top_k: int
    cap_value: float
    clipped_weight: np.ndarray
    weight: np.ndarray
    changed: np.ndarray
    clip_rules: list[str]
    cap_hits: np.ndarray
    log_contrib: np.ndarray
    top_feature: list[str]
    top_factor: list[str]
    top_contrib: np.ndarray


def build_weights(ds: Dataset, density_result: dict) -> WeightResult:
    target = density_result["target_batch"]
    ref_pos: np.ndarray = density_result["ref_pos"]
    log_contrib = density_result["log_contrib_ref"]
    n = ref_pos.size

    # 样本联合密度比（各维边际密度比乘积，等价于对数贡献求和）。
    raw_log_w = log_contrib.sum(axis=1)
    raw_weight = np.exp(raw_log_w)

    # 前至少 15% 的分位裁剪：显式取最高 top_k=ceil(0.15n) 个位置，
    # 裁剪阈值为剩余样本中的最大权重（≈第 85 百分位顺序统计量）。
    top_k = int(np.ceil(C.CLIP_TOP_FRAC * n))
    order_asc = np.argsort(raw_weight, kind="stable")
    q_clip_value = float(raw_weight[order_asc[n - top_k - 1]])
    q85_quantile = float(np.quantile(raw_weight, 0.85))

    w_after_q = raw_weight.copy()
    top_positions = order_asc[n - top_k:]
    w_after_q[top_positions] = q_clip_value

    # 极端权重绝对上界约束。
    cap_value = float(C.WEIGHT_CAP)
    cap_hits = w_after_q > cap_value + 1e-12
    clipped_weight = np.minimum(w_after_q, cap_value)

    changed = clipped_weight < raw_weight - 1e-12
    clip_rules: list[str] = []
    for i in range(n):
        q_changed = raw_weight[i] > q_clip_value + 1e-12
        cap_changed = w_after_q[i] > cap_value + 1e-12
        if q_changed and cap_changed:
            rule = "quantile_clip+upper_cap"
        elif q_changed:
            rule = "quantile_clip_top15pct"
        elif cap_changed:
            rule = "upper_cap"
        else:
            rule = "none"
        clip_rules.append(rule)

    # 训练用权重归一化到均值 1（对树模型拟合尺度无影响，便于跨批次比较）。
    weight = clipped_weight / clipped_weight.mean()

    top_j = np.argmax(log_contrib, axis=1)
    top_feature = [ds.feature_names[j] for j in top_j]
    top_factor = [C.FEATURE_FACTOR[name] for name in top_feature]
    top_contrib = log_contrib[np.arange(n), top_j]

    meta = next(m for m in ds.batch_meta if m["batch_id"] == target)
    return WeightResult(
        target_batch=target,
        equipment_state=meta["equipment_state"],
        source_sample_ids=[ds.sample_ids[int(i)] for i in ref_pos],
        source_batch_ids=[ds.batch_ids[int(i)] for i in ref_pos],
        global_rows=np.asarray(ref_pos, dtype=int),
        raw_weight=raw_weight,
        q85_quantile=q85_quantile,
        q_clip_value=q_clip_value,
        top_k=top_k,
        cap_value=cap_value,
        clipped_weight=clipped_weight,
        weight=weight,
        changed=changed,
        clip_rules=clip_rules,
        cap_hits=cap_hits,
        log_contrib=log_contrib,
        top_feature=top_feature,
        top_factor=top_factor,
        top_contrib=top_contrib,
    )


def effective_sample_size(w: np.ndarray) -> float:
    w = np.asarray(w, dtype=float)
    return float((w.sum() ** 2) / max((w ** 2).sum(), 1e-12))


def weight_table_rows(wr: WeightResult) -> list[dict]:
    rows = []
    for i in range(wr.raw_weight.size):
        rows.append({
            "target_batch": wr.target_batch,
            "equipment_state": wr.equipment_state,
            "table_row": i + 1,
            "dataset_row": int(wr.global_rows[i]) + 1,
            "source_batch": wr.source_batch_ids[i],
            "sample_id": wr.source_sample_ids[i],
            "raw_weight": round(float(wr.raw_weight[i]), 6),
            "q85_quantile": round(wr.q85_quantile, 6),
            "quantile_clip_value": round(wr.q_clip_value, 6),
            "upper_cap": wr.cap_value,
            "clipped_weight": round(float(wr.clipped_weight[i]), 6),
            "weight_used_for_training": round(float(wr.weight[i]), 6),
            "was_clipped": int(bool(wr.changed[i])),
            "clip_rule": wr.clip_rules[i],
            "cap_hit": int(bool(wr.cap_hits[i])),
            "top_reason_feature": wr.top_feature[i],
            "top_reason_factor": wr.top_factor[i],
            "top_log_ratio_contrib": round(float(wr.top_contrib[i]), 5),
        })
    return rows


def clip_change_rows(wr: WeightResult) -> list[dict]:
    rows = []
    for i in np.where(wr.changed)[0]:
        rows.append({
            "target_batch": wr.target_batch,
            "equipment_state": wr.equipment_state,
            "change_position_table_row": int(i + 1),
            "change_position_dataset_row": int(wr.global_rows[i]) + 1,
            "source_batch": wr.source_batch_ids[i],
            "sample_id": wr.source_sample_ids[i],
            "raw_weight_before": round(float(wr.raw_weight[i]), 6),
            "quantile_clip_value": round(wr.q_clip_value, 6),
            "upper_cap": wr.cap_value,
            "clipped_weight_after": round(float(wr.clipped_weight[i]), 6),
            "training_weight_after_normalize": round(float(wr.weight[i]), 6),
            "clip_rule": wr.clip_rules[i],
            "top_reason_feature": wr.top_feature[i],
            "top_reason_factor": wr.top_factor[i],
        })
    return rows


def reason_rows(wr: WeightResult) -> list[dict]:
    rows = []
    for i in range(wr.raw_weight.size):
        for j, name in enumerate(C.FEATURE_NAMES):
            rows.append({
                "target_batch": wr.target_batch,
                "sample_id": wr.source_sample_ids[i],
                "source_batch": wr.source_batch_ids[i],
                "feature": name,
                "feature_cn": C.FEATURE_CN[name],
                "process_factor": C.FEATURE_FACTOR[name],
                "log_ratio_contribution": round(float(wr.log_contrib[i, j]), 5),
                "ratio_contribution": round(float(np.exp(wr.log_contrib[i, j])), 5),
            })
    return rows


def distribution_row(wr: WeightResult) -> dict:
    raw = wr.raw_weight
    final = wr.weight
    ess_raw = effective_sample_size(raw)
    ess_final = effective_sample_size(wr.clipped_weight)
    return {
        "target_batch": wr.target_batch,
        "equipment_state": wr.equipment_state,
        "n_source_samples": raw.size,
        "raw_mean": round(float(raw.mean()), 5),
        "raw_std": round(float(raw.std(ddof=0)), 5),
        "raw_min": round(float(raw.min()), 5),
        "raw_p05": round(float(np.quantile(raw, 0.05)), 5),
        "raw_p50": round(float(np.quantile(raw, 0.50)), 5),
        "raw_p85": round(float(np.quantile(raw, 0.85)), 5),
        "raw_p95": round(float(np.quantile(raw, 0.95)), 5),
        "raw_max": round(float(raw.max()), 5),
        "q_clip_value": round(wr.q_clip_value, 5),
        "top_k_clipped": wr.top_k,
        "upper_cap": wr.cap_value,
        "clipped_mean": round(float(wr.clipped_weight.mean()), 5),
        "clipped_std": round(float(wr.clipped_weight.std(ddof=0)), 5),
        "final_weight_mean": round(float(final.mean()), 5),
        "final_weight_std": round(float(final.std(ddof=0)), 5),
        "final_weight_min": round(float(final.min()), 5),
        "final_weight_max": round(float(final.max()), 5),
        "max_to_median_raw": round(float(raw.max() / max(np.median(raw), 1e-9)), 4),
        "ess_raw": round(ess_raw, 2),
        "ess_clipped": round(ess_final, 2),
        "ess_ratio_clipped": round(ess_final / raw.size, 4),
        "clip_changed_count": int(wr.changed.sum()),
        "clip_changed_fraction": round(float(wr.changed.mean()), 4),
        "cap_hit_count": int(wr.cap_hits.sum()),
    }
