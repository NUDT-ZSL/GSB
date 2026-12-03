"""阶段模板距离、局部密度离群度与醒发判级。"""

import numpy as np

from . import config as cfg


def masked_distance(a_vector, b_vector):
    """两个可能含 NaN 的向量在公共有效维度上的归一化欧氏距离。"""
    valid = ~(np.isnan(a_vector) | np.isnan(b_vector))
    if valid.sum() == 0:
        return np.nan
    delta = a_vector[valid] - b_vector[valid]
    return float(np.sqrt(np.dot(delta, delta) / valid.sum()))


def build_stage_templates(fused, stage_names, eligible_mask):
    """用可对齐、非矛盾且两路齐全的已标注批次构建阶段模板。"""
    templates = np.full(
        (len(cfg.STAGES), fused.shape[1]), np.nan, dtype=np.float64
    )
    for stage_index, stage_name in enumerate(cfg.STAGES):
        members = [
            index
            for index, name in enumerate(stage_names)
            if name == stage_name and eligible_mask[index]
        ]
        if not members:
            raise RuntimeError(f"阶段 {stage_name} 没有可用于建模板的批次")
        block = fused[members]
        with np.errstate(invalid="ignore"):
            templates[stage_index] = np.nanmean(block, axis=0)
    return templates


def template_distances(fused, templates):
    n_batches = fused.shape[0]
    n_stages = templates.shape[0]
    distances = np.full((n_batches, n_stages), np.nan, dtype=np.float64)
    for index in range(n_batches):
        for stage_index in range(n_stages):
            distances[index, stage_index] = masked_distance(
                fused[index], templates[stage_index]
            )
    return distances


def local_outlier_scores(fused, k=cfg.DEFAULT_LOCAL_K):
    """局部密度离群度：到最近 k 个邻居的掩码距离均值（越大越离群）。"""
    n_batches = fused.shape[0]
    scores = np.zeros(n_batches, dtype=np.float64)
    for index in range(n_batches):
        distances = np.array([
            masked_distance(fused[index], fused[other])
            for other in range(n_batches)
            if other != index
        ])
        usable_k = min(k, len(distances))
        scores[index] = float(np.sort(distances)[:usable_k].mean())
    span = scores.max() - scores.min()
    if span > 1e-12:
        normalized = (scores - scores.min()) / span
    else:
        normalized = np.zeros_like(scores)
    return normalized


def classify_surface(texture_summaries, ledger):
    """依据纹理通道数值摘要判定表面状态（无纹理视图时标记 unknown）。"""
    strengths = np.array([
        summary["texture_strength"]
        if summary is not None
        else np.nan
        for summary in texture_summaries
    ])
    correlations = np.array([
        summary["correlation_mean"]
        if summary is not None
        else np.nan
        for summary in texture_summaries
    ])
    changes = np.array([
        summary["texture_change"]
        if summary is not None
        else np.nan
        for summary in texture_summaries
    ])

    def quantile(values, q):
        return float(np.nanquantile(values, q))

    high_strength = quantile(strengths, 0.75)
    low_strength = quantile(strengths, 0.30)
    low_correlation = quantile(correlations, 0.30)
    high_change = quantile(changes, 0.80)

    results = []
    for index, summary in enumerate(texture_summaries):
        if summary is None or not ledger[index]["texture_present"]:
            results.append("unknown")
            continue
        strength = summary["texture_strength"]
        correlation = summary["correlation_mean"]
        change = summary["texture_change"]
        if strength >= high_strength and change >= high_change:
            results.append("bubbly")
        elif strength <= low_strength and correlation <= low_correlation:
            results.append("collapsed")
        elif correlation <= low_correlation and strength >= low_strength:
            results.append("sticky")
        else:
            results.append("normal")
    return results


def grade_batches(fused, templates, consistency_scores, disagreement,
                  texture_summaries, ledger):
    """综合模板距离、密度离群度与一致性得分完成判级。"""
    distances = template_distances(fused, templates)
    outlier_scores = local_outlier_scores(fused)
    surface_states = classify_surface(texture_summaries, ledger)

    results = []
    for index in range(fused.shape[0]):
        distance_row = distances[index]
        valid = ~np.isnan(distance_row)
        ordered = np.argsort(np.where(valid, distance_row, np.inf))
        stage_index = int(ordered[0])
        best = float(distance_row[stage_index])
        runner_up = float(distance_row[ordered[1]])
        margin = (
            (runner_up - best) / max(runner_up, 1e-12)
            if np.isfinite(runner_up) else 0.0
        )

        confidence = float(np.clip(
            0.55
            + 0.30 * margin
            - 0.20 * float(outlier_scores[index])
            - 0.20 * (1.0 - float(consistency_scores[index])),
            0.05, 0.99,
        ))

        if disagreement[index] or outlier_scores[index] >= 0.75:
            surface_note = "needs_review"
        else:
            surface_note = surface_states[index]

        results.append({
            "batch_id": ledger[index]["batch_id"],
            "predicted_stage": cfg.STAGES[stage_index],
            "predicted_stage_index": stage_index,
            "surface_state": surface_note,
            "confidence": confidence,
            "evidence": {
                "template_distances": {
                    cfg.STAGES[slot]: float(distance_row[slot])
                    for slot in range(len(cfg.STAGES))
                },
                "local_density_outlier": float(outlier_scores[index]),
                "consistency_score": float(consistency_scores[index]),
            },
            "template_distance_margin": float(margin),
        })
    return results, distances, outlier_scores
