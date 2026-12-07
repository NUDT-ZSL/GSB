"""为全部评价样本生成可追溯的推荐证据。"""

from __future__ import annotations

from typing import Any

from .scoring import assign_heat_tiers, rank_candidates


def build_recommendations(
    data: dict[str, Any],
    samples: list[dict[str, Any]],
    config: Any,
) -> tuple[list[dict[str, Any]], dict[str, str], dict[str, int]]:
    """返回 (证据列表, 资源热度分层, 全量曝光计数)。"""
    resource_ids = [resource["resource_id"] for resource in data["resources"]]
    full_counts: dict[str, int] = {}
    for event in data["exposures"]:
        full_counts[event["resource_id"]] = full_counts.get(event["resource_id"], 0) + 1
    heat_tiers = assign_heat_tiers(resource_ids, full_counts, config)

    step_names: dict[str, str] = {}
    for skill in data["skills"]:
        for step in skill["steps"]:
            step_names[step["step_id"]] = step["name"]

    evidence_list: list[dict[str, Any]] = []
    for sample in samples:
        result = rank_candidates(sample, data, config, heat_tiers)
        target_text = "、".join(
            f"{sid}({step_names.get(sid, sid)})" for sid in sample["target_steps"]
        )
        for row in result["ranking"]:
            hit_text = "、".join(
                f"{sid}({step_names.get(sid, sid)})" for sid in row["step_hits"]
            ) or "无"
            row["rationale"] = (
                f"主题贡献={row['topic_contribution']:.3f}"
                f"（关联强度 {row['assoc_strength']:.2f}×权重 {config.w_topic:g}）；"
                f"熟练度贡献={row['prof_contribution']:.3f}"
                f"（学员熟练度 {result['proficiency']:.2f} 与资源难度 {row['difficulty']:.2f} "
                f"匹配度 {row['prof_fit']:.2f}×权重 {config.w_prof:g}）；"
                f"热度惩罚={row['heat_penalty']:.3f}"
                f"（切分前曝光 {row['heat_count_cut']} 次，归一热度 {row['heat_norm']:.3f}"
                f"×权重 {config.w_heat:g}，贡献为 -{row['heat_penalty']:.3f}）；"
                f"覆盖优先级={row['coverage_priority']}，命中遗漏步骤：{hit_text}；"
                f"综合得分={row['score']:.3f}。"
            )
        top = result["constraint"]["top_k_ids"]
        if result["constraint"]["constraint_satisfied"]:
            basis = (
                f"目标遗漏步骤为 {target_text}；覆盖约束将命中遗漏步骤的资源优先保留，"
                f"推荐 Top{config.recommend_size} 为 {top}。"
            )
        else:
            basis = (
                f"目标遗漏步骤为 {target_text}；候选池中缺少能命中遗漏步骤的资源，"
                f"覆盖约束未满足，池内缺口步骤：{result['constraint']['pool_gap_steps']}。"
            )
        evidence = {
            "sample": sample,
            "skill_name": result["skill_name"],
            "proficiency": result["proficiency"],
            "proficiency_info": result["proficiency_info"],
            "constraint": result["constraint"],
            "ranking": result["ranking"],
            "recommendation_basis": basis,
        }
        evidence_list.append(evidence)
    return evidence_list, heat_tiers, full_counts
