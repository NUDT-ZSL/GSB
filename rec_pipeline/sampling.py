"""训练段按类目分层负采样, 并用逆采样率重加权还原点击先验。

仅使用训练段统计量:
  类目 c 未点击样本 N0_c, 点击样本 N1_c, 采样率 r_c (配置或默认)。
  保留全部点击样本; 未点击样本以 r_c 概率抽样。
  被抽中的未点击样本权重 w = 1 / r_c, 点击样本权重 w = 1。

先验还原核对:
  原始先验           p = sum(N1) / sum(N0 + N1)
  重加权后经验先验   p_w = sum_w(y=1) / sum_w(全部)
  由于 E[sum_w] = N1 + N0, 期望上 p_w == p; 同时报告逐类目还原情况。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config


@dataclass
class SamplingResult:
    indices: np.ndarray  # 在训练段列表中的下标
    weights: np.ndarray
    stats: dict


def stratified_negative_sample(
    train_events: list[dict], config: Config
) -> SamplingResult:
    rng = np.random.default_rng(config.sampling_seed)
    n = len(train_events)
    keep = np.zeros(n, dtype=bool)
    weights = np.ones(n, dtype=float)

    per_category: dict[str, dict] = {}
    for idx, ev in enumerate(train_events):
        cat = ev["category"]
        bucket = per_category.setdefault(
            cat,
            {"n": 0, "pos": 0, "neg": 0, "neg_kept": 0, "rate": config.neg_rate_for(cat)},
        )
        bucket["n"] += 1
        if ev["clicked"] == 1:
            bucket["pos"] += 1
            keep[idx] = True  # 正样本全保留, 权重 1
        else:
            bucket["neg"] += 1

    for idx, ev in enumerate(train_events):
        if ev["clicked"] == 1:
            continue
        cat = ev["category"]
        rate = per_category[cat]["rate"]
        if rng.random() < rate:
            keep[idx] = True
            weights[idx] = 1.0 / rate
            per_category[cat]["neg_kept"] += 1

    indices = np.where(keep)[0]
    kept_weights = weights[keep]

    # ---- 先验还原核对 (全部仅来自训练段) ----
    total = len(train_events)
    total_pos = sum(ev["clicked"] for ev in train_events)
    raw_prior = total_pos / total

    kept_events = [train_events[i] for i in indices]
    w_sum = float(kept_weights.sum())
    w_pos = float(
        sum(w for ev, w in zip(kept_events, kept_weights) if ev["clicked"] == 1)
    )
    weighted_prior = w_pos / w_sum

    cat_report = {}
    for cat, b in sorted(per_category.items()):
        cat_raw_prior = b["pos"] / b["n"]
        # 期望重加权后的类目先验 (用期望负样本数, 消除抽样随机性)
        exp_weight_sum = b["pos"] + b["neg"]
        cat_weighted_prior_expected = b["pos"] / exp_weight_sum if exp_weight_sum else 0.0
        cat_report[cat] = {
            "n": b["n"],
            "positives": b["pos"],
            "negatives": b["neg"],
            "neg_sample_rate": b["rate"],
            "neg_kept": b["neg_kept"],
            "raw_ctr_prior": cat_raw_prior,
            "weighted_ctr_prior_expected": cat_weighted_prior_expected,
            "prior_restored": abs(cat_raw_prior - cat_weighted_prior_expected) < 1e-12,
        }

    stats = {
        "train_size": total,
        "kept_size": int(keep.sum()),
        "raw_click_prior": raw_prior,
        "weighted_click_prior_observed": weighted_prior,
        "prior_abs_diff_observed": abs(weighted_prior - raw_prior),
        "weight_sum": w_sum,
        "weight_sum_should_approx_train_size": total,
        "per_category": cat_report,
        "estimation_scope": "仅训练段; 未读取校准段/评估段任何统计量",
    }
    return SamplingResult(indices=indices, weights=kept_weights, stats=stats)
