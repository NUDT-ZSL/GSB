"""候选资源得分构成与覆盖约束排序。

总分由三项可追溯贡献相加（热度为惩罚项）：
    score = w_topic * 关联强度 A
          + w_prof * 熟练度-难度匹配 fit(P, D)
          - w_heat * 切分点前热度归一值 H
覆盖约束以确定性的字典序主键实现：先按“命中遗漏步骤的覆盖优先级”分层，
层内按综合得分降序，最后以 resource_id 升序兜底，保证任何环境下顺序可复现。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .associations import resource_exposure_counts
from .timeutil import parse_ts


def assign_heat_tiers(
    resource_ids: list[str],
    full_counts: dict[str, int],
    config: Any,
) -> dict[str, str]:
    """按全量曝光计数的分位数划分 hot / mid / long_tail（确定性）。"""
    values = np.array([float(full_counts.get(rid, 0)) for rid in resource_ids], dtype=float)
    if values.size == 0:
        return {}
    q_hot = float(np.quantile(values, config.heat_hot_quantile))
    q_tail = float(np.quantile(values, config.heat_long_tail_quantile))
    tiers: dict[str, str] = {}
    for rid, count in zip(resource_ids, values):
        count = float(count)
        if q_hot > q_tail:
            if count >= q_hot and count > 0:
                tiers[rid] = "hot"
            elif count <= q_tail:
                tiers[rid] = "long_tail"
            else:
                tiers[rid] = "mid"
        else:
            tiers[rid] = "long_tail" if count == 0 else "mid"
    return tiers


def heat_normalization(
    resource_ids: list[str],
    cut_counts: dict[str, int],
) -> dict[str, float]:
    """log1p 热度在全部候选资源范围内 min-max 归一到 [0,1]。"""
    logged = {rid: math.log1p(int(cut_counts.get(rid, 0))) for rid in resource_ids}
    maximum = max(logged.values(), default=0.0)
    if maximum <= 0:
        return {rid: 0.0 for rid in resource_ids}
    return {rid: logged[rid] / maximum for rid in resource_ids}


def compute_proficiency(
    sample: dict[str, Any],
    data: dict[str, Any],
    config: Any,
) -> tuple[float, dict[str, Any]]:
    """学员在该技能点的历史熟练度。

    采用步骤权重的完成率（关键步骤权重更高），对留一训练视图中的尝试取均值；
    冷启动或留一后无该技能历史时返回中性先验 prof_cold_default。
    """
    skill = next(s for s in data["skills"] if s["skill_id"] == sample["skill_id"])
    step_weights = {
        step["step_id"]: (config.prof_critical_weight if step.get("critical") else 1.0)
        for step in skill["steps"]
    }
    total_weight = sum(step_weights.values())
    holdout_id = sample.get("holdout_record_id") or ""
    train_records = [
        p for p in data["practices"]
        if p["student_id"] == sample["student_id"]
        and p["skill_id"] == sample["skill_id"]
        and p["record_id"] != holdout_id
    ]
    if sample["track"] == "cold_default" or not train_records:
        return float(config.prof_cold_default), {
            "value": float(config.prof_cold_default),
            "training_attempts": 0,
            "basis": "冷启动/留一后无该技能练习历史，采用中性熟练度先验 0.50",
        }
    ratios: list[float] = []
    for record in train_records:
        completed = set(record["completed_steps"])
        earned = sum(weight for step_id, weight in step_weights.items() if step_id in completed)
        ratios.append(earned / total_weight if total_weight else 0.0)
    proficiency = float(sum(ratios) / len(ratios))
    return proficiency, {
        "value": round(proficiency, 6),
        "training_attempts": len(train_records),
        "basis": (
            f"留一训练视图 {len(train_records)} 次练习的步骤加权完成率均值"
            f"（关键步骤权重 {config.prof_critical_weight:g}）"
        ),
    }


def rank_candidates(
    sample: dict[str, Any],
    data: dict[str, Any],
    config: Any,
    heat_tiers: dict[str, str],
) -> dict[str, Any]:
    """对单个 (学员, 遗漏技能点) 生成带得分构成与覆盖约束审计的排序。"""
    skill_id = sample["skill_id"]
    skill = next(s for s in data["skills"] if s["skill_id"] == skill_id)
    step_order = {step["step_id"]: index for index, step in enumerate(skill["steps"])}
    critical_ids = {step["step_id"] for step in skill["steps"] if step.get("critical")}
    target_steps = list(sample["target_steps"])
    target_set = set(target_steps)
    critical_target = critical_ids & target_set

    cut_ts = parse_ts(sample["split_ts"])
    cut_counts = resource_exposure_counts(data["exposures"], cut_ts=cut_ts)
    all_resource_ids = [resource["resource_id"] for resource in data["resources"]]
    heat_norm = heat_normalization(all_resource_ids, cut_counts)
    proficiency, prof_info = compute_proficiency(sample, data, config)

    candidates = [resource for resource in data["resources"] if skill_id in resource["links"]]
    rows: list[dict[str, Any]] = []
    for resource in candidates:
        rid = resource["resource_id"]
        association = float(resource["links"][skill_id])
        difficulty = float(resource["difficulty"])
        prof_fit = 1.0 - abs(proficiency - difficulty)
        heat_count = int(cut_counts.get(rid, 0))
        heat_value = float(heat_norm.get(rid, 0.0))

        topic_contribution = config.w_topic * association
        prof_contribution = config.w_prof * prof_fit
        heat_penalty = config.w_heat * heat_value
        heat_contribution = -heat_penalty
        score = topic_contribution + prof_contribution + heat_contribution

        skill_covers = [step for step in resource["covers_steps"] if step in step_order]
        hits = sorted(set(skill_covers) & target_set, key=lambda sid: step_order[sid])
        critical_hit = bool(critical_target and (set(skill_covers) & critical_target))
        step_hit_count = len(hits)
        coverage_priority = 2 if critical_hit else (1 if step_hit_count > 0 else 0)

        rows.append({
            "resource_id": rid,
            "title": resource["title"],
            "resource_type": resource["resource_type"],
            "assoc_strength": round(association, 6),
            "difficulty": round(difficulty, 6),
            "proficiency": round(proficiency, 6),
            "prof_fit": round(prof_fit, 6),
            "topic_contribution": round(topic_contribution, 6),
            "prof_contribution": round(prof_contribution, 6),
            "heat_count_cut": heat_count,
            "heat_norm": round(heat_value, 6),
            "heat_penalty": round(heat_penalty, 6),
            "heat_contribution": round(heat_contribution, 6),
            "score": round(score, 6),
            "coverage_priority": coverage_priority,
            "step_hit_count": step_hit_count,
            "critical_hit": critical_hit,
            "step_hits": hits,
            "heat_tier": heat_tiers.get(rid, "unknown"),
        })

    rows.sort(key=lambda row: (-row["coverage_priority"], -row["score"], row["resource_id"]))
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
        row["in_recommended"] = rank <= config.recommend_size

    top_rows = rows[: config.recommend_size]
    top_ids = [row["resource_id"] for row in top_rows]
    priority2_ids = [row["resource_id"] for row in rows if row["coverage_priority"] == 2]
    priority1_ids = [row["resource_id"] for row in rows if row["coverage_priority"] == 1]

    def covers_union(ids: list[str]) -> set[str]:
        union: set[str] = set()
        for rid in ids:
            resource = data["resource_by_id"].get(rid)
            if resource is not None:
                union.update(step for step in resource["covers_steps"] if step in step_order)
        return union

    pool_covered = covers_union([row["resource_id"] for row in rows])
    top_covered = covers_union(top_ids)
    pool_gap = sorted(target_set - pool_covered, key=lambda sid: step_order[sid])
    top_gap = sorted(target_set - top_covered, key=lambda sid: step_order[sid])
    constraint_satisfied = bool(top_rows) and any(
        row["coverage_priority"] >= 1 for row in top_rows
    ) and (not priority2_ids or any(row["coverage_priority"] == 2 for row in top_rows))

    constraint = {
        "rule": "coverage_priority(关键步骤命中=2 > 命中任意遗漏步骤=1 > 未命中=0) 优先，层内按得分降序，resource_id 升序兜底",
        "target_steps": target_steps,
        "critical_step_ids": sorted(critical_ids),
        "priority2_critical_hit_ids": priority2_ids,
        "priority1_step_hit_ids": priority1_ids,
        "candidate_count": len(rows),
        "recommend_size": config.recommend_size,
        "top_k_ids": top_ids,
        "constraint_satisfied": constraint_satisfied,
        "pool_gap_steps": pool_gap,
        "topk_gap_steps": top_gap,
    }
    return {
        "sample_id": sample["sample_id"],
        "student_id": sample["student_id"],
        "skill_id": skill_id,
        "skill_name": skill["name"],
        "proficiency_info": prof_info,
        "proficiency": round(proficiency, 6),
        "ranking": rows,
        "constraint": constraint,
    }
